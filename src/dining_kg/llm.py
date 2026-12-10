"""The only place where a language model is called.

Three single-shot functions (no tools, no loops, no agent state):
  extract_menu(name, description, unresolved)  -> ingredients / allergens / term mapping
  parse_query(text)                            -> intent JSON
  read_hours(text)                             -> weekly timetable, gaps allowed

Every call is content-addressed (model + full request) and stored in SQLite, so
a repeated call returns the stored answer and replays are bit-for-bit identical.

Menu answers have a second, longer-lived store keyed by the menu line itself
(``LLM.menu``): the instruction lists the whole ingredient vocabulary, so the
request text changes whenever the vocabulary grows, and a cache keyed on the
request alone would forget every line each time one ingredient is added.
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
    # "Azure Deepseek Models", meters "V4 Pro Inp/Outp glbl Tokens" (the meter names do not contain "DeepSeek")
    "DeepSeek-V4-Pro":  ("LEXAI", {"temperature": 0}, 1.74, 3.48),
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
        self.db.execute("create table if not exists menu_answer (k text primary key, model text, vocab text, "
                        "content text, prompt_tokens int, completion_tokens int, latency_ms real)")
        self.lock = threading.Lock()
        self.timeout = timeout
        self.ssl = ssl.create_default_context(cafile=certifi.where())

    def chat(self, model: str, system: str, user: str, max_tokens: int = 600, messages: list | None = None) -> dict:
        """-> {content, prompt_tokens, completion_tokens, latency_ms, error, cached}
        messages: a whole conversation instead of system + user (used only by the A/B test's SQL agent)."""
        resource, extra, _, _ = MODELS[model]
        body = {"model": extra.get("_deployment", model),
                "messages": messages or [{"role": "system", "content": system}, {"role": "user", "content": user}]}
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
        for attempt in range(8):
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
                # a rate limit is per minute: waiting a few seconds is not enough for long prompts
                time.sleep(min(60, 10 * (attempt + 1)) if e.code == 429 else 2 ** attempt)
            except Exception as e:  # timeouts, resets
                out["error"] = f"{type(e).__name__}: {e}"
                time.sleep(min(30, 2 ** attempt))
        with self.lock:
            self.db.execute("insert or replace into call values (?,?,?,?,?,?,?)",
                            (key, model, out["content"], out["prompt_tokens"], out["completion_tokens"],
                             out["latency_ms"], out["error"]))
            self.db.commit()
        return dict(out, cached=False)

    # ---- menu lines: asked once per line, kept across vocabulary changes ------------
    @staticmethod
    def _menu_key(model: str, regime, user: str) -> str:
        public = {k: v for k, v in MODELS[model][1].items() if not k.startswith("_")}
        return hashlib.sha256(json.dumps([MENU_PROMPT_VERSION, model, public, regime, user], sort_keys=True).encode()).hexdigest()

    def menu_get(self, model: str, onto: O.Ontology, name: str, description: str, unresolved, regime: str | None = None):
        """Stored answer for this line, or None if there is none or asking again could improve it."""
        k = self._menu_key(model, regime, menu_user_prompt(name, description, unresolved))
        with self.lock:
            row = self.db.execute("select vocab, content, prompt_tokens, completion_tokens, latency_ms "
                                  "from menu_answer where k=?", (k,)).fetchone()
        if not row:
            return None
        ans, vocab = read_menu_answer(onto, row[1]), vocab_id(onto)
        if row[0] != vocab and _may_improve(onto, row[1], ans, unresolved):
            return None
        return ({"content": row[1], "prompt_tokens": row[2], "completion_tokens": row[3], "latency_ms": row[4],
                 "error": None, "cached": True, "vocab_changed": row[0] != vocab}, ans)

    def menu_put(self, model: str, onto: O.Ontology, name: str, description: str, unresolved, regime, r: dict) -> None:
        k = self._menu_key(model, regime, menu_user_prompt(name, description, unresolved))
        with self.lock:
            self.db.execute("insert or replace into menu_answer values (?,?,?,?,?,?,?)",
                            (k, model, vocab_id(onto), r["content"], r["prompt_tokens"], r["completion_tokens"], r["latency_ms"]))
            self.db.commit()

    def menu(self, model: str, onto: O.Ontology, name: str, description: str, unresolved, regime: str | None = None):
        """-> (call record, validated answer or None).

        Stored under (prompt version, model settings, regime, the line). When the vocabulary has
        changed since the answer was stored, the answer is kept unless the change could improve it:
        the model was not confident, left an unresolved term unmapped, or used an id that no longer
        exists. The ``allergens`` list of an answer does not depend on the vocabulary at all."""
        system, user = menu_system_prompt(onto, regime), menu_user_prompt(name, description, unresolved)
        hit = self.menu_get(model, onto, name, description, unresolved, regime)
        if hit and not _cut_short(*hit):
            return hit
        r = hit[0] if hit else self.chat(model, system, user, MENU_MAX_TOKENS)
        if r["error"]:
            return r, None
        ans = read_menu_answer(onto, r["content"])
        if _cut_short(r, ans):
            # A long ingredient list (or the model's own reasoning) used up the output limit and the
            # JSON was cut off. Ask once more with room to finish; both calls are paid for.
            r2 = self.chat(model, system, user, MENU_RETRY_TOKENS)
            if not r2["error"]:
                r = dict(r2, prompt_tokens=r["prompt_tokens"] + r2["prompt_tokens"],
                         completion_tokens=r["completion_tokens"] + r2["completion_tokens"],
                         latency_ms=r["latency_ms"] + r2["latency_ms"], retried=True)
                ans = read_menu_answer(onto, r["content"])
        self.menu_put(model, onto, name, description, unresolved, regime, r)
        return r, ans

    def menu_batch(self, model: str, onto: O.Ontology, items, regime: str | None = None, store: bool = False) -> list:
        """Several lines in one call: the instruction (about 1,000 tokens) is paid once per call.

        items: [(name, description, unresolved)] -> [(call record with tokens split evenly, answer or None)].
        None = the model returned no usable result for that item; the caller asks again one by one."""
        n = len(items)
        user = json.dumps({"items": [{"id": i, "name": a, "description": b, "unresolved_terms": list(c)}
                                     for i, (a, b, c) in enumerate(items)]}, ensure_ascii=False)
        r = self.chat(model, menu_batch_system_prompt(onto, regime), user, max_tokens=400 + 220 * n)
        got = {}
        j = extract_json(r["content"] or "") if not r["error"] else None
        if isinstance(j, dict) and isinstance(j.get("results"), list):
            for x in j["results"]:
                if isinstance(x, dict) and isinstance(x.get("id"), int):
                    got.setdefault(x["id"], x)
        share = dict(r, prompt_tokens=r["prompt_tokens"] / n, completion_tokens=r["completion_tokens"] / n)
        out = []
        for i, (name, description, unresolved) in enumerate(items):
            ans = _read_menu_obj(onto, got.get(i))
            if store and ans is not None:      # keep it per line, so that the next batch never has to contain it
                self.menu_put(model, onto, name, description, unresolved, regime,
                              dict(share, content=json.dumps(got[i], ensure_ascii=False)))
            out.append((share, ans))
        return out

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


def menu_resolver(llm: "LLM", onto: O.Ontology, model: str, workers: int = 12, batch: int = 20, regime: str | None = None):
    """The model stage of ingest: parsed lines -> {line key: answer or None}.

    Lines are sent several per call only when the model's job is reading: the parser already knows
    the dish (the recipe comes from the gazetteer) or the line prints an ingredient list. Measured:
    0 % missed allergens there at 1, 10 and 20 lines per call, at about a third of the cost. Lines
    whose recipe the model has to supply go one per call: batching doubled the misses there.
    ``resolve.stats`` counts lines, calls and tokens actually spent (stored answers cost nothing)."""
    stats = {"lines": 0, "stored": 0, "batched_lines": 0, "calls": 0, "prompt_tokens": 0.0, "completion_tokens": 0.0}

    def spent(r, calls=1.0):
        stats["calls"] += calls; stats["prompt_tokens"] += r["prompt_tokens"]; stats["completion_tokens"] += r["completion_tokens"]

    def solo(p):
        r, ans = llm.menu(model, onto, p.name, p.description, p.unresolved, regime)
        return p, r, ans

    def group(ps):
        outs = llm.menu_batch(model, onto, [(p.name, p.description, p.unresolved) for p in ps], regime, store=True)
        return [(p, r, ans) for p, (r, ans) in zip(ps, outs)]

    def resolve(parsed_lines):
        out, one, many = {}, [], []
        for p in parsed_lines:
            stats["lines"] += 1
            hit = llm.menu_get(model, onto, p.name, p.description, p.unresolved, regime)
            if hit:
                stats["stored"] += 1
                out[p.key] = hit[1]
            elif batch > 1 and (p.gazetteer or p.listed):
                many.append(p)
            else:
                one.append(p)
        chunks = [many[i:i + batch] for i in range(0, len(many), batch)]
        for chunk in llm.map(group, chunks, max(2, workers // 2)):
            for p, r, ans in chunk:
                stats["batched_lines"] += 1
                spent(r, 1 / len(chunk))
                if ans is None:
                    one.append(p)          # the batch lost it: ask for it alone
                else:
                    out[p.key] = ans
        for p, r, ans in llm.map(solo, one, workers):
            spent(r)
            out[p.key] = ans
        return out
    resolve.stats = stats
    return resolve


MENU_MAX_TOKENS, MENU_RETRY_TOKENS = 600, 2400


def _cut_short(r: dict, ans) -> bool:
    """The answer is unusable and the call stopped at the output limit (not yet asked again)."""
    return ans is None and not r.get("error") and MENU_MAX_TOKENS <= r["completion_tokens"] < MENU_MAX_TOKENS + 50


MENU_PROMPT_VERSION = "menu-1"      # bump when the instruction text changes its meaning


def vocab_id(onto: O.Ontology) -> str:
    return hashlib.sha256(",".join(sorted(onto.ingredients)).encode()).hexdigest()[:12]


def _may_improve(onto: O.Ontology, content: str, ans: dict | None, unresolved) -> bool:
    """Could asking again with the current vocabulary give a better answer than the stored one?"""
    if ans is None or not ans["confident"]:
        return True
    if any(t not in ans["terms"] for t in unresolved):
        return True
    raw = (extract_json(content) or {}).get("ingredients") or []
    return any(i not in onto.ingredients for i in raw if isinstance(i, str))


def menu_batch_system_prompt(onto: O.Ontology, regime: str | None = None) -> str:
    base = menu_system_prompt(onto, regime)
    one = "You extract food-safety facts from one restaurant menu item."
    shape = 'Return one JSON object and nothing else:\n{"ingredients": [...], "allergens": [...], "terms": {...}, "confident": true}'
    assert one in base and shape in base
    base = base.replace(one, 'You extract food-safety facts from restaurant menu items. The input is a JSON object '
                             '{"items": [...]}; each item has an "id" and is judged on its own, as if it were the only one.')
    return base.replace(shape, 'Return one JSON object and nothing else, with exactly one result per input item, in the '
                               'same order and with the same "id":\n{"results": [{"id": 0, "ingredients": [...], '
                               '"allergens": [...], "terms": {...}, "confident": true}, ...]}')


def menu_user_prompt(name: str, description: str, unresolved) -> str:
    return json.dumps({"name": name, "description": description, "unresolved_terms": list(unresolved)},
                      ensure_ascii=False)


def read_menu_answer(onto: O.Ontology, content: str) -> dict | None:
    """Validate the model answer against the closed vocabulary. None = unusable."""
    return _read_menu_obj(onto, extract_json(content or ""))


def _read_menu_obj(onto: O.Ontology, j) -> dict | None:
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


HOURS_SYSTEM = """You turn a restaurant's opening-hours text into a weekly timetable. Return one JSON object and nothing else:
{"mon": D, "tue": D, "wed": D, "thu": D, "fri": D, "sat": D, "sun": D}
D is "closed", "unknown", or a list of service periods: [{"open": "HH:MM", "close": "HH:MM", "certain": true}]

- Times are 24-hour. A period that ends after midnight stays on the day it starts ("17:00" to "01:00"). Midnight as a closing time is "00:00". A split day (lunch and dinner) is two periods.
- State only what the text states. Use null for an opening or closing time the text does not give ("until late", "from 5" with no closing time, "later on weekends"). Never fill in a typical time.
- A bare hour takes the reading that fits a restaurant: "dinner from 5" is 17:00, "closes at 10" is 22:00, "lunch from 11" is 11:00.
- "certain" is false when the text does not make clear that the restaurant opens on that particular day ("most nights", "six days a week" without naming the closed day, "hours vary").
- "closed": the text says the restaurant is closed that day, or it names the days it opens and this day is not among them ("Tuesday through Sunday" means Monday is closed).
- "unknown": the text says nothing usable about that day.
- "weekend" and "weekends" without the days named are ambiguous (Friday night? Sunday?). For Friday, Saturday and Sunday keep only what holds under every reading and use null for the rest. "Weekdays" covers Monday to Thursday for certain; Friday follows the same rule.
- A time is "HH:MM" or null, nothing else. Never write "00:00" for an opening time the text does not give.
- Text that is not about opening hours: every day "unknown".

Examples (only the value of one day is shown):
"Bar shuts at midnight, later at weekends" -> Monday to Thursday [{"open": null, "close": "00:00", "certain": true}]; Friday, Saturday, Sunday [{"open": null, "close": null, "certain": true}] (later than midnight, time not given)
"Brunch some days from 10" -> every day [{"open": "10:00", "close": null, "certain": false}]
"Wed-Sun noon to 9, till 11 Fri and Sat" -> Wednesday, Thursday, Sunday [{"open": "12:00", "close": "21:00", "certain": true}]; Friday, Saturday [{"open": "12:00", "close": "23:00", "certain": true}]; Monday, Tuesday "closed"."""


def read_hours_answer(content: str):
    """-> (sure week, maybe week) or None when the answer is not a valid timetable."""
    from .parsers.hours import week_from_timetable
    return week_from_timetable(extract_json(content or ""))


def hours_resolver(llm: "LLM", model: str, workers: int = 12):
    """-> resolve(texts) -> {text: (sure, maybe) | None}. One call per distinct text, cached."""
    stats = {"texts": 0, "calls": 0, "invalid": 0, "prompt_tokens": 0, "completion_tokens": 0}

    def resolve(texts) -> dict:
        uniq = sorted(set(texts))
        outs = llm.map(lambda t: llm.chat(model, HOURS_SYSTEM, t, 700), uniq, workers)
        got = {}
        for t, o in zip(uniq, outs):
            got[t] = None if o["error"] else read_hours_answer(o["content"])
            stats["texts"] += 1; stats["calls"] += not o["cached"]; stats["invalid"] += got[t] is None
            stats["prompt_tokens"] += o["prompt_tokens"]; stats["completion_tokens"] += o["completion_tokens"]
        return got
    resolve.stats = stats
    return resolve


# USD per 1M input tokens the provider served from its own prompt cache (where it has one and
# reports it). Benchmarks price every input token at the full rate, i.e. an upper bound.
CACHED_INPUT_PRICE = {"DeepSeek-V4-Pro": 0.145}


def cost_usd(model: str, prompt_tokens: int, completion_tokens: int, cached_tokens: int = 0) -> float | None:
    """cached_tokens: the part of prompt_tokens billed at the provider's cached-input rate."""
    _, _, pin, pout = MODELS[model]
    if pin is None:
        return None
    cached_tokens = cached_tokens if model in CACHED_INPUT_PRICE else 0
    return ((prompt_tokens - cached_tokens) * pin + cached_tokens * CACHED_INPUT_PRICE.get(model, 0)
            + completion_tokens * pout) / 1e6


REQUEST_MODELS = [m for m, cfg in MODELS.items() if not cfg[1].get("_menu_only")]
