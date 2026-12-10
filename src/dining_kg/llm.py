"""The only place where a language model is called.

Two single-shot functions (no tools, no loops, no agent state):
  extract_menu(name, description, unresolved)  -> ingredients / allergens / term mapping
  parse_query(text)                            -> intent JSON

Every call is content-addressed (model + full request) and stored in SQLite, so
a repeated call returns the stored answer: the model is asked about each unique
input at most once, and replays are bit-for-bit identical.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import ssl
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import certifi

from . import ontology as O

# deployment -> (resource, extra request params, USD per 1M input tokens, per 1M output tokens)
# Prices: Azure Retail Prices API (prices.azure.com), Global Standard, read 2026-12-10.
# None = not listed in the API on that date.
MODELS = {
    "gpt-5.4":          ("LEXAI", {"reasoning_effort": "none"}, 2.50, 15.00),
    "gpt-5.4-mini":     ("LEXAI", {"reasoning_effort": "none"}, 0.75, 4.50),
    "gpt-5-mini":       ("IVIA",  {"reasoning_effort": "minimal"}, 0.25, 2.00),
    "gpt-4o-2024-11-20": ("LEXAI", {"temperature": 0}, 2.50, 10.00),
    "gpt-oss-120b":     ("LEXAI", {"temperature": 0, "reasoning_effort": "low", "_no_json_mode": True}, 0.15, 0.60),
    "DeepSeek-V4-Pro":  ("LEXAI", {"temperature": 0}, None, None),
    "Mistral-Large-3":  ("LEXAI", {"temperature": 0, "_max_tokens_key": "max_tokens"}, 0.50, 1.50),
    # grok-4.7 always reasons ("none" is rejected); "minimal" roughly halves the reasoning.
    # Too slow for requests, so it is measured on menu lines only (offline ingest, asked once per line).
    "grok-4.7":         ("LEXAI", {"temperature": 0, "reasoning_effort": "minimal", "_menu_only": True}, 2.00, 6.00),
    "grok-4.7@default-reasoning": ("LEXAI", {"temperature": 0, "_menu_only": True, "_deployment": "grok-4.7"},
                                   None, None),   # first run; reasoning tokens were not recorded, so no cost
    "grok-4-1-fast-non-reasoning": ("IVIA", {"temperature": 0}, 0.20, 0.50),
    "grok-4-20-non-reasoning":     ("IVIA", {"temperature": 0}, 1.25, 2.50),
}


def load_env(path: str | Path = ".env") -> None:
    p = Path(path)
    if p.exists():
        for line in p.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def extract_json(text: str):
    """First balanced JSON object in the text, or None."""
    start = text.find("{")
    while start >= 0:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(text)):
            c = text[i]
            if in_str:
                esc = (c == "\\") and not esc
                if c == '"' and not esc:
                    in_str = False
                continue
            if c == '"':
                in_str = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:i + 1])
                    except ValueError:
                        break
        start = text.find("{", start + 1)
    return None


class LLM:
    def __init__(self, cache_path: str | Path = ".cache/llm.sqlite", timeout: int = 90):
        load_env()
        Path(cache_path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(cache_path, check_same_thread=False)
        self.db.execute("create table if not exists call (k text primary key, model text, content text, "
                        "prompt_tokens int, completion_tokens int, latency_ms real, error text)")
        self.lock = threading.Lock()
        self.timeout = timeout
        self.ssl = ssl.create_default_context(cafile=certifi.where())

    def chat(self, model: str, system: str, user: str, max_tokens: int = 600) -> dict:
        """-> {content, prompt_tokens, completion_tokens, latency_ms, error, cached}"""
        resource, extra, _, _ = MODELS[model]
        body = {"model": extra.get("_deployment", model), "messages": [{"role": "system", "content": system},
                                              {"role": "user", "content": user}]}
        body[extra.get("_max_tokens_key", "max_completion_tokens")] = max_tokens
        if not extra.get("_no_json_mode"):
            body["response_format"] = {"type": "json_object"}
        body.update({k: v for k, v in extra.items() if not k.startswith("_")})
        payload = json.dumps(body, sort_keys=True)
        key = hashlib.sha256(payload.encode()).hexdigest()
        with self.lock:
            row = self.db.execute("select content, prompt_tokens, completion_tokens, latency_ms, error "
                                  "from call where k=?", (key,)).fetchone()
        if row and not row[4]:
            return dict(zip(("content", "prompt_tokens", "completion_tokens", "latency_ms", "error"), row),
                        cached=True)
        url = os.environ[f"AZURE_{resource}_ENDPOINT"].rstrip("/") + "/openai/v1/chat/completions"
        req = urllib.request.Request(url, payload.encode(), {
            "api-key": os.environ[f"AZURE_{resource}_KEY"], "content-type": "application/json"})
        out = {"content": "", "prompt_tokens": 0, "completion_tokens": 0, "latency_ms": 0.0, "error": None}
        for attempt in range(5):
            t0 = time.perf_counter()
            try:
                with urllib.request.urlopen(req, timeout=self.timeout, context=self.ssl) as r:
                    j = json.loads(r.read())
                out["latency_ms"] = (time.perf_counter() - t0) * 1000
                out["content"] = j["choices"][0]["message"].get("content") or ""
                out["prompt_tokens"] = j.get("usage", {}).get("prompt_tokens", 0)
                usage = j.get("usage", {})
                out["completion_tokens"] = usage.get("completion_tokens", 0)
                # some providers report reasoning tokens outside completion_tokens; they are billed as output
                billed = usage.get("total_tokens", 0) - out["prompt_tokens"]
                if billed > out["completion_tokens"]:
                    out["completion_tokens"] = billed
                out["error"] = None
                break
            except urllib.error.HTTPError as e:
                out["error"] = f"http {e.code}: {e.read()[:200].decode(errors='replace')}"
                if e.code not in (408, 429, 500, 502, 503, 504):
                    break
                time.sleep(2 ** attempt)
            except Exception as e:  # timeouts, resets
                out["error"] = f"{type(e).__name__}: {e}"
                time.sleep(2 ** attempt)
        with self.lock:
            self.db.execute("insert or replace into call values (?,?,?,?,?,?,?)",
                            (key, model, out["content"], out["prompt_tokens"], out["completion_tokens"],
                             out["latency_ms"], out["error"]))
            self.db.commit()
        return dict(out, cached=False)

    def map(self, fn, items, workers: int = 12) -> list:
        with ThreadPoolExecutor(workers) as ex:
            return list(ex.map(fn, items))


# ---------------------------------------------------------------------------
# Task 1: menu line -> ingredients and allergens
# ---------------------------------------------------------------------------
def menu_system_prompt(onto: O.Ontology, regime: str | None = None) -> str:
    """regime None = the base prompt (EU-14). "JP" adds buckwheat and says the menu may not be in English."""
    base = _menu_prompt(onto)
    if regime == "JP":
        base = base.replace(f"from exactly this list: {', '.join(O.ALLERGENS)}.",
                            f"from exactly this list: {', '.join(O.ALLERGENS)}, buckwheat.")
        base += ("\n\nThe menu item may be written in Japanese. Ids stay as given above. "
                 "\"buckwheat\" is soba (そば) and anything made with buckwheat flour.")
    return base


def _menu_prompt(onto: O.Ontology) -> str:
    ids = ", ".join(sorted(onto.ingredients))
    return f"""You extract food-safety facts from one restaurant menu item. The answer feeds an allergen filter, so a missed allergen can hurt someone; an extra one only hides a dish.

Return one JSON object and nothing else:
{{"ingredients": [...], "allergens": [...], "terms": {{...}}, "confident": true}}

ingredients: every ingredient the dish contains, as ids from the vocabulary below. Include what is written AND what the dish contains by its standard recipe even when the menu does not list it (a Caesar salad has anchovy, egg and parmesan in the dressing; pad thai has peanut, egg and fish sauce). Map each mention to the closest id (guanciale -> bacon, gambas -> shrimp). Skip things with no fitting id.
allergens: every allergen present, directly or inside a component, from exactly this list: {", ".join(O.ALLERGENS)}. "gluten" covers wheat, barley, rye and anything made from them; "tree_nut" excludes peanut; "crustacean" is shrimp, crab, lobster; "mollusc" is clam, mussel, oyster, scallop, squid, octopus; "sulfite" is wine, vinegar, dried fruit.
terms: for each string in "unresolved_terms" of the input, the ingredient id it means, or null if it is not an ingredient or you are not sure.
confident: false if you do not recognise the dish or cannot tell what is in it. Do not guess.

Ingredient vocabulary: {ids}"""


def menu_user_prompt(name: str, description: str, unresolved) -> str:
    return json.dumps({"name": name, "description": description, "unresolved_terms": list(unresolved)},
                      ensure_ascii=False)


def read_menu_answer(onto: O.Ontology, content: str) -> dict | None:
    """Validate the model answer against the closed vocabulary. None = unusable."""
    j = extract_json(content or "")
    if not isinstance(j, dict) or not isinstance(j.get("ingredients"), list):
        return None
    ings = [i for i in j["ingredients"] if isinstance(i, str) and i in onto.ingredients]
    allergens = [a for a in (j.get("allergens") or []) if a in O.BIT]
    terms = {k: v for k, v in (j.get("terms") or {}).items()
             if isinstance(k, str) and isinstance(v, str) and v in onto.ingredients} \
        if isinstance(j.get("terms"), dict) else {}
    return {"ingredients": ings, "allergens": allergens, "terms": terms,
            "confident": j.get("confident") is not False,
            "mask": onto.mask(ings) | O.allergens_to_mask(allergens)}


# ---------------------------------------------------------------------------
# Task 2: free-text request -> intent
# ---------------------------------------------------------------------------
def query_system_prompt(onto: O.Ontology) -> str:
    wants = ", ".join(sorted(i for i in onto.ingredients if not i.endswith("_any")))
    return f"""You turn a diner's message into search filters. Return one JSON object and nothing else:
{{"cuisines": [], "exclude_cuisines": [], "exclude_allergens": [], "diets": [], "max_price": null, "radius_km": null, "want": [], "sort": null}}

cuisines / exclude_cuisines: from {", ".join(O.CUISINES)}. Map venue types to the cuisine (trattoria -> italian, izakaya -> japanese, taqueria -> mexican, bistro -> french, diner -> american, oyster bar -> seafood, plant-based kitchen -> vegan).
exclude_allergens: from {", ".join(O.ALLERGENS)}. Include an allergen when anyone at the table must avoid it. "nuts" means both peanut and tree_nut. "shellfish" means both crustacean and mollusc. Celiac means gluten. Lactose intolerant means milk. Dairy means milk. Wheat means gluten. A food someone likes or says is fine is NOT an exclusion.
diets: from vegan, vegetarian, pescatarian. No meat and no fish is vegetarian; fish but no meat is pescatarian; no animal products is vegan. "vegan restaurant/place" is a cuisine, not a diet.
max_price: per-person budget in USD as a number, else null.
radius_km: search radius in kilometres as a number with one decimal, else null. 1 mile = 1.609 km (half a mile = 0.8, a couple of miles = 3.2).
want: ingredient ids the diner asks for, from: {wants}
sort: "distance" if they want the nearest, "rating" if they want the best rated, else null.
Leave a field empty or null when the message says nothing about it."""


INTENT_LIST_FIELDS = ("cuisines", "exclude_cuisines", "exclude_allergens", "diets", "want")


def read_query_answer(onto: O.Ontology, content: str) -> dict | None:
    j = extract_json(content or "")
    if not isinstance(j, dict):
        return None
    allowed = {"cuisines": set(O.CUISINES), "exclude_cuisines": set(O.CUISINES),
               "exclude_allergens": set(O.ALLERGENS), "diets": {"vegan", "vegetarian", "pescatarian"},
               "want": set(onto.ingredients)}
    out = {}
    for f in INTENT_LIST_FIELDS:
        v = j.get(f) or []
        if not isinstance(v, list):
            return None
        out[f] = sorted({x for x in v if isinstance(x, str) and x in allowed[f]})
    for f in ("max_price", "radius_km"):
        v = j.get(f)
        out[f] = round(float(v), 1) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
    if out["max_price"] is not None:
        out["max_price"] = int(out["max_price"]) if out["max_price"] == int(out["max_price"]) else out["max_price"]
    out["sort"] = j.get("sort") if j.get("sort") in ("distance", "rating") else None
    return out


def cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float | None:
    _, _, pin, pout = MODELS[model]
    if pin is None:
        return None
    return (prompt_tokens * pin + completion_tokens * pout) / 1e6


REQUEST_MODELS = [m for m, cfg in MODELS.items() if not cfg[1].get("_menu_only")]
