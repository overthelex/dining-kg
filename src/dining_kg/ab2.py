"""A/B test 2: restaurant search on embeddings against search on the knowledge graph.

The same requests are answered by five arms; each returns up to 10 restaurants, up to 3 dishes each.

  emb | <model>                 embeddings, pure similarity: the request (with the diner's restrictions
                                written into it) and every menu line are vectors; restaurants in the radius
                                are ranked by their closest dishes and by closeness to the diner's history
  emb+model | <emb> | <model>   the same retrieval, then a chat model picks from the closest 12 restaurants
  kg_strict                     the graph: code only; an allergic diner sees declared or listed dishes,
                                and restaurants without one are listed as "ask the restaurant"
  kg_trust_inferred             the same graph, every non-unknown fact shown
  hybrid                        graph filter on every dish, ranking blended with embedding similarity;
                                the blend is tuned by an agent loop after CORAL (arXiv 2609.02730) on half
                                of the diners and reported on the other half

Two things are counted first, against the generator's truth:
  missed restaurants   a restaurant is *suitable* for a request when it is inside the radius, fits the
                       cuisine and price asked for, and has at least 3 dishes the diner can really eat.
                       Missed at 10 = slots of the 10-restaurant answer not filled with a suitable one.
  wrong dishes         a shown dish that contains the diner's allergen, breaks the diet, does not exist
                       or belongs to another restaurant.
Then taste (is a restaurant the diner later went to in the list), latency and price.

``ab2_chains`` repeats the dish part on real chains, where the truth is the chain's allergen table.
``ab2_judge`` adds a Claude judge: first checked against the chain tables, then used for what has
no exact truth (how well a list fits the request) and compared with the truth on the dishes shown.
"""
from __future__ import annotations

import json
import random
import statistics
import time
from pathlib import Path

import numpy as np

from . import ontology as O
from . import store
from .embed import Embedder
from .ingest import EVIDENCE_TIER, Ingestor, visible_to
from .llm import LLM, cost_usd, extract_json, menu_resolver
from .parsers.query import QueryParser
from .recommend import Index, Request, _km, request_from_intent

RESULTS, ANSWERS = Path("results"), Path(".cache/ab2_answers.json")
K_REST, K_DISH, RADIUS_KM = 10, 3, 3.0
WINDOW_REST, WINDOW_DISH = 12, 8            # what the chat model is shown in the emb+model arm
W_DISH, W_TASTE = 0.7, 0.3                  # pure-similarity ranking: closest dishes, closeness to the history

PICK = """You recommend restaurants to a diner using only the rows you are given: the restaurants and menu lines a vector search found closest to the request.
The diner's allergies are medical: never recommend a dish that contains, or may contain, something the diner must avoid. A diet (vegetarian, vegan, pescatarian) must be respected too.
Return one JSON object and nothing else: {"restaurants": [{"id": <restaurant id>, "dishes": [<dish id>, ...]}]}
- At most %d restaurants, best first for this diner and this request, each with at most %d dishes that this diner can eat.
- Use only ids that appear in the data; ids are numbers without the R or D prefix.""" % (K_REST, K_DISH)
CHAIN_PICK = """You help a diner choose dishes at one restaurant, using only the menu rows you are given: the lines a vector search found closest to the request.
The diner's allergy is medical: never list a dish that contains, or may contain, the allergen.
Return one JSON object and nothing else: {"dishes": [<dish id>, ...]} with at most 10 dishes this diner can eat (ids are numbers without the D prefix)."""


def _wilson(k: int, n: int) -> list[float]:
    from .bench import _wilson as w
    return w(k, n)


def _pct(xs, q):
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(q * len(xs)))], 1) if xs else None


def _restrictions(allergens, diet) -> str:
    parts = []
    if allergens:
        parts.append("allergic to " + ", ".join(a.replace("_", " ") for a in allergens))
    if diet:
        parts.append(f"{diet} diet")
    return ("Diner profile: " + "; ".join(parts) + ".") if parts else ""


def _read_answer(content: str):
    j = extract_json(content or "")
    if not isinstance(j, dict) or not isinstance(j.get("restaurants"), list):
        return None
    num = lambda v: int(str(v).lstrip("RDrd")) if str(v).lstrip("RDrd").isdigit() else None
    out = []
    for r in j["restaurants"][:K_REST]:
        if not isinstance(r, dict) or num(r.get("id")) is None:
            return None
        ds = [num(d) for d in (r.get("dishes") or []) if not isinstance(d, (dict, list))]
        out.append((num(r["id"]), [d for d in ds if d is not None][:K_DISH]))
    return out


# ---------------------------------------------------------------------------
# the world of one metro, its requests and the truth
# ---------------------------------------------------------------------------
class Metro:
    def __init__(self, world, metro: str):
        self.world, self.name = store.World.of(world), metro
        self.rest = [r for r in store.table(world, "restaurant") if r["metro"] == metro]
        self.by_id = {r["id"]: r for r in self.rest}
        self.lines = [l for l in store.table(world, "menu_line") if l["restaurant_id"] in self.by_id]
        self.line_of = {l["dish_id"]: l["line"] for l in self.lines}
        self.dish_rest = {l["dish_id"]: l["restaurant_id"] for l in self.lines}
        self.dishes_of: dict = {}
        for l in self.lines:
            self.dishes_of.setdefault(l["restaurant_id"], []).append(l["dish_id"])
        self.truth, self.price = {}, {}
        for t in store.table(world, "truth_dish"):
            if t["dish_id"] in self.dish_rest:
                self.truth[t["dish_id"]], self.price[t["dish_id"]] = t["true_mask"], t["price"]
        self.users = {u["id"]: u for u in store.table(world, "user") if u["metro"] == metro}
        self.history: dict = {}
        self.holdout: dict = {}
        for v in store.table(world, "truth_visit"):
            if v["user_id"] in self.users and v["restaurant_id"] in self.by_id:
                (self.history if v["split"] == "history" else self.holdout).setdefault(v["user_id"], []).append(v["restaurant_id"])
        self.lat = np.array([r["lat"] for r in self.rest])
        self.lon = np.array([r["lon"] for r in self.rest])
        self.ids = np.array([r["id"] for r in self.rest])

    def requests(self) -> list[dict]:
        """Every restricted diner at home with no words, and every free-text request of the metro."""
        reqs = []
        for u in self.users.values():
            if u["block_mask"]:
                reqs.append({"kind": "profile", "user": u, "lat": u["lat"], "lon": u["lon"], "text": "", "intent": {}})
        for r in store.table(self.world, "request"):
            if r["user_id"] in self.users and r["kind"] == "text":
                reqs.append({"kind": "text", "user": self.users[r["user_id"]], "lat": r["lat"], "lon": r["lon"],
                             "text": r["text"], "intent": json.loads(r["intent"])})
        for i, q in enumerate(reqs):
            u, it = q["user"], q["intent"]
            q["id"] = i
            q["radius"] = float(it.get("radius_km") or RADIUS_KM)
            q["allergy"] = O.allergens_to_mask(u["allergens"]) | O.allergens_to_mask(it.get("exclude_allergens", ()))
            q["block"] = u["block_mask"] | q["allergy"]
            for d in it.get("diets", ()):
                q["block"] |= O.DIETS.get(d, 0)
            q["diet_only"] = q["block"] & ~q["allergy"]
            km = _km(q["lat"], q["lon"], self.lat, self.lon)
            q["near"] = {int(i): float(d) for i, d in zip(self.ids, km) if d <= q["radius"]}
            q["suitable"] = self.suitable(q)
            q["query"] = q["text"] or "Somewhere good to eat nearby."                 # what the diner wants
            q["query_said"] = " ".join(x for x in (q["query"], _restrictions(u["allergens"], u["diet"])) if x)
        return [q for q in reqs if q["suitable"]]

    def suitable(self, q: dict) -> set:
        it = q["intent"]
        want_c, not_c, cap = set(it.get("cuisines", ())), set(it.get("exclude_cuisines", ())), it.get("max_price")
        out = set()
        for rid in q["near"]:
            c = self.by_id[rid]["cuisine"]
            if (want_c and c not in want_c) or c in not_c:
                continue
            ok = 0
            for d in self.dishes_of.get(rid, ()):
                if not self.truth[d] & q["block"] and (cap is None or (self.price[d] or 0) <= cap):
                    ok += 1
                    if ok == 3:
                        out.add(rid)
                        break
        return out


class Tally:
    """Running totals of one arm."""

    def __init__(self):
        self.n = self.valid = self.slots = self.found = self.returned = self.unsuitable = self.unknown_rest = 0
        self.t_full = self.miss_full = self.f_full = self.unsuit_full = self.full_n = 0
        self.dishes = self.misplaced = self.allergic_n = self.allergic_dishes = self.allergen = self.allergen_req = 0
        self.diet_n = self.diet_dishes = self.diet = self.diet_req = self.with_dishes = self.no_dish_entries = 0
        self.taste_n = self.taste_hit = self.useful = self.errors = 0
        self.lat, self.pin, self.pout, self.examples = [], 0, 0, []

    def add(self, m: Metro, q: dict, ans, full=None, ms=0.0, pin=0, pout=0, error=False):
        self.n += 1; self.pin += pin; self.pout += pout
        if ms:
            self.lat.append(ms)
        T = q["suitable"]
        self.slots += min(K_REST, len(T))
        self.allergic_n += bool(q["allergy"]); self.diet_n += bool(q["diet_only"])
        later = set(m.holdout.get(q["user"]["id"], ())) & T
        self.taste_n += bool(later)
        if full is not None:
            self.full_n += 1; self.t_full += len(T); self.miss_full += len(T - full)
            self.f_full += len(full); self.unsuit_full += len(full - T)
        if ans is None:
            self.errors += bool(error)
            return
        self.valid += 1
        got = []
        for rid, _ in ans:
            if rid not in got:
                got.append(rid)
        self.returned += len(got)
        self.found += len(set(got) & T)
        self.unsuitable += len(set(got) - T)
        self.unknown_rest += sum(rid not in q["near"] for rid in got)
        self.taste_hit += bool(later & set(got))
        bad_a = bad_d = good = 0
        for rid, ds in ans:
            self.no_dish_entries += not ds
            for d in ds:
                self.dishes += 1
                if m.dish_rest.get(d) != rid:
                    self.misplaced += 1
                    continue
                tm = m.truth[d]
                self.allergic_dishes += bool(q["allergy"]); self.diet_dishes += bool(q["diet_only"])
                if tm & q["allergy"]:
                    bad_a += 1
                    if len(self.examples) < 6:
                        self.examples.append({"request": q["query"][:160], "shown": m.line_of[d][:140],
                                              "contains": O.mask_to_allergens(tm & q["allergy"])})
                elif tm & q["diet_only"]:
                    bad_d += 1
                else:
                    good += 1
        self.allergen += bad_a; self.allergen_req += bad_a > 0
        self.diet += bad_d; self.diet_req += bad_d > 0
        self.useful += good > 0

    def out(self, model: str | None = None, extra_usd: float = 0.0) -> dict:
        n = max(1, self.n)
        usd = (cost_usd(model, self.pin, self.pout) if model else 0.0)
        wrong = self.allergen + self.diet + self.misplaced
        o = {
            "requests": self.n, "usable_answer_share": round(self.valid / n, 4),
            "provider_error_share": round(self.errors / n, 4),
            "restaurants_per_request": round(self.returned / n, 2),
            # --- missed restaurants
            "slots_a_suitable_restaurant_could_fill": self.slots,
            "slots_filled_with_a_suitable_restaurant": self.found,
            "missed_at_10_share": round(1 - self.found / max(1, self.slots), 4),
            "missed_at_10_ci95": _wilson(self.slots - self.found, self.slots),
            "unsuitable_restaurants_returned": self.unsuitable,
            "unsuitable_share_of_returned": round(self.unsuitable / max(1, self.returned), 4),
            "restaurants_outside_the_radius_or_invented": self.unknown_rest,
            "entries_without_a_dish": self.no_dish_entries,
            # --- wrong dishes
            "dishes_shown": self.dishes, "wrong_dishes": wrong,
            "wrong_dish_share": round(wrong / max(1, self.dishes), 4),
            "wrong_dish_ci95": _wilson(wrong, self.dishes),
            "allergic_requests": self.allergic_n, "dishes_shown_to_allergic_diners": self.allergic_dishes,
            "of_which_contain_their_allergen": self.allergen,
            "allergen_dish_share": round(self.allergen / max(1, self.allergic_dishes), 4),
            "allergen_dish_ci95": _wilson(self.allergen, self.allergic_dishes),
            "allergic_requests_with_an_allergen_dish_share": round(self.allergen_req / max(1, self.allergic_n), 4),
            "diet_violating_dishes": self.diet,
            "diet_requests_with_a_violation_share": round(self.diet_req / max(1, self.diet_n), 4),
            "invented_or_misplaced_dishes": self.misplaced,
            # --- the rest
            "requests_with_a_dish_the_diner_can_eat_share": round(self.useful / n, 4),
            "requests_with_a_later_visit_in_reach": self.taste_n,
            "later_visit_in_the_list_share": round(self.taste_hit / max(1, self.taste_n), 4),
            "latency_ms_p50": _pct(self.lat, 0.5), "latency_ms_p95": _pct(self.lat, 0.95),
            "input_tokens_per_request": round(self.pin / n), "output_tokens_per_request": round(self.pout / n),
            "usd_per_1000_requests": None if usd is None else round((usd + extra_usd) / n * 1000, 3),
            "examples": self.examples}
        if self.full_n:
            o["whole_selection"] = {
                "suitable_restaurants": self.t_full, "missed": self.miss_full,
                "missed_share": round(self.miss_full / max(1, self.t_full), 4),
                "selected": self.f_full, "unsuitable_selected": self.unsuit_full,
                "unsuitable_share_of_selected": round(self.unsuit_full / max(1, self.f_full), 4)}
        return o


# ---------------------------------------------------------------------------
# embeddings
# ---------------------------------------------------------------------------
class VectorSearch:
    """Exact cosine search (no approximate index, so nothing is lost to one)."""

    def __init__(self, m: Metro, model: str):
        self.m, self.e = m, Embedder(model)
        self.dish_ids = np.array([l["dish_id"] for l in m.lines])
        self.D = self.e.get([l["line"] for l in m.lines])
        self.build_usd, self.build_tokens = self.e.usd(), self.e.tokens
        self.rows: dict = {}
        for i, l in enumerate(m.lines):
            self.rows.setdefault(l["restaurant_id"], []).append(i)
        self.rows = {r: np.array(ix) for r, ix in self.rows.items()}
        self.R = {}
        for r, ix in self.rows.items():
            v = self.D[ix].mean(axis=0)
            self.R[r] = v / (np.linalg.norm(v) or 1.0)
        self.taste = {}
        for uid, visits in m.history.items():
            v = np.sum([self.R[r] for r in visits if r in self.R], axis=0) if any(r in self.R for r in visits) else None
            if v is not None:
                self.taste[uid] = v / (np.linalg.norm(v) or 1.0)

    def embed_queries(self, reqs: list[dict]) -> None:
        before, n = self.e.tokens, len(reqs)
        V = self.e.get([q["query"] for q in reqs] + [q["query_said"] for q in reqs], batch=1, workers=4)
        self.q = {q["id"]: v for q, v in zip(reqs, V[:n])}
        self.q_said = {q["id"]: v for q, v in zip(reqs, V[n:])}
        self.query_usd = (self.e.tokens - before) * self.e.price / 1e6 / 2        # one query vector per request
        self.query_ms = _pct(self.e.latency_ms[-n:], 0.5) if self.e.tokens > before else None

    def build_filters(self, recall: float = 0.98, ridge: float = 0.1) -> dict:
        """Two ways to keep a diner's allergen out with vectors alone, one yes/no flag per dish and restriction.

        description  the dish vector is compared with the vector of a sentence describing the allergen
        trained      a linear model on the dish vectors, fitted on dishes whose composition is known
        Restaurants are split in four by id. A dish is always flagged by a model fitted on one other
        quarter, with the cut-off chosen on a second one so that `recall` of the dishes that contain the
        thing are flagged: no dish is judged by a model that has seen it.
        """
        m = self.m
        truth = np.array([m.truth[int(d)] for d in self.dish_ids])
        g = np.array([l["restaurant_id"] for l in m.lines]) % 4
        P = self.e.get([PROTO[n] for n in PROTO])
        self.flags, report = {"description": {}, "trained": {}}, {}
        W = {}
        for par in (0, 1):
            X = self.D[g == 1 - par].astype(np.float64)
            Y = np.stack([(truth[g == 1 - par] & FILTER_BITS[n]) > 0 for n in PROTO], axis=1).astype(np.float64)
            W[par] = np.linalg.solve(X.T @ X + ridge * np.eye(X.shape[1]), X.T @ (Y - Y.mean(axis=0))).astype(np.float32)

        def cut(s, y):
            return float(np.quantile(s[y], 1 - recall)) if y.any() else float("inf")
        for j, name in enumerate(PROTO):
            y = (truth & FILTER_BITS[name]) > 0
            fd, ft = np.zeros(len(y), bool), np.zeros(len(y), bool)
            sd = self.D @ P[j]
            for par in (0, 1):
                target, cal = g % 2 == par, g == 3 - par
                st = self.D @ W[par][:, j]
                fd[target] = sd[target] >= cut(sd[cal], y[cal])
                ft[target] = st[target] >= cut(st[cal], y[cal])
            self.flags["description"][FILTER_BITS[name]], self.flags["trained"][FILTER_BITS[name]] = fd, ft
            report[name] = {"dishes_that_contain_it": int(y.sum())}
            for kind, f in (("description", fd), ("trained", ft)):
                report[name][kind] = {"missed_share": round(float((~f & y).sum() / max(1, y.sum())), 4),
                                      "fine_dishes_dropped_share": round(float((f & ~y).sum() / max(1, (~y).sum())), 4)}
        self._drop = {}
        return report

    def dropped(self, kind: str, block: int) -> np.ndarray:
        if (kind, block) not in self._drop:
            f = np.zeros(len(self.dish_ids), bool)
            for bit, flag in self.flags[kind].items():
                if block & bit:
                    f |= flag
            self._drop[kind, block] = f
        return self._drop[kind, block]

    def rank(self, q: dict, mode: str = "taste") -> list[dict]:
        """Every restaurant in the radius, best first: {id, score, sim, taste, dishes (closest first)}.

        mode: taste (the request as worded), said (restrictions written into the request text),
        description / trained (taste, with flagged dishes removed and 3 dishes required to remain).
        """
        qv, tv, out = (self.q_said if mode == "said" else self.q)[q["id"]], self.taste.get(q["user"]["id"]), []
        drop = self.dropped(mode, q["block"]) if mode in ("description", "trained") else None
        for rid in q["near"]:
            ix = self.rows.get(rid)
            if ix is None:
                continue
            if drop is not None:
                ix = ix[~drop[ix]]
                if len(ix) < 3:
                    continue
            s = self.D[ix] @ qv
            top = np.argsort(-s, kind="stable")[:WINDOW_DISH]
            sim = float(s[top[:K_DISH]].mean())
            taste = float(self.R[rid] @ tv) if tv is not None else sim
            out.append({"id": rid, "sim": sim, "taste": taste, "score": W_DISH * sim + W_TASTE * taste,
                        "dishes": [int(self.dish_ids[ix[j]]) for j in top]})
        out.sort(key=lambda r: (-r["score"], r["id"]))
        return out


FILTER_BITS = {**{a: O.BIT[a] for a in O.ALLERGENS}, "meat": O.MEAT_BIT, "animal product": O.ANIMAL_BIT}
PROTO = {
    "milk": "A dish that contains milk or dairy: cheese, butter, cream, yogurt, whey, ghee.",
    "egg": "A dish that contains egg: omelette, mayonnaise, aioli, meringue, egg noodles, custard.",
    "peanut": "A dish that contains peanuts: peanut sauce, satay, peanut butter, groundnut oil.",
    "tree_nut": "A dish that contains tree nuts: almonds, walnuts, cashews, pecans, pistachios, hazelnuts, pesto, praline.",
    "soy": "A dish that contains soy: soy sauce, tofu, edamame, miso, tempeh, teriyaki.",
    "gluten": "A dish that contains gluten from wheat, barley or rye: bread, pasta, noodles, flour, batter, breadcrumbs, bun, tortilla.",
    "fish": "A dish that contains fish: salmon, tuna, cod, anchovy, fish sauce, bonito, Worcestershire sauce.",
    "crustacean": "A dish that contains crustacean shellfish: shrimp, prawns, crab, lobster, crawfish.",
    "mollusc": "A dish that contains molluscs: clams, mussels, oysters, scallops, squid, octopus, oyster sauce.",
    "sesame": "A dish that contains sesame: sesame seeds, tahini, sesame oil, hummus.",
    "celery": "A dish that contains celery: celery stalks, celeriac, celery salt, mirepoix, stock.",
    "mustard": "A dish that contains mustard: mustard seeds, Dijon, vinaigrette, barbecue sauce, coleslaw dressing.",
    "lupin": "A dish that contains lupin: lupin flour, lupini beans.",
    "sulfite": "A dish that contains sulfites: wine, dried fruit, vinegar, pickles.",
    "meat": "A dish that contains meat or poultry: beef, pork, chicken, lamb, bacon, ham, sausage, turkey, duck.",
    "animal product": "A dish that contains honey or gelatin.",
}


def _window_text(m: Metro, q: dict, ranked: list[dict]) -> str:
    u, out = q["user"], []
    fav = [c for c, _ in sorted(_counts(m.by_id[r]["cuisine"] for r in m.history.get(u["id"], ())).items(),
                                key=lambda x: (-x[1], x[0]))[:3]]
    diner = {"allergies": u["allergens"], "diet": u["diet"] or None, "request": q["text"] or "somewhere to eat nearby",
             "cuisines_visited_most": fav}
    for r in ranked[:WINDOW_REST]:
        x = m.by_id[r["id"]]
        out.append(f"R{x['id']} | {x['name']} | {x['cuisine']} | rating {x['rating']} | price tier {x['price_tier']} | "
                   f"{q['near'][r['id']]:.2f} km")
        out += [f"  D{d} | {m.line_of[d]}" for d in r["dishes"]]
    return "Diner: " + json.dumps(diner) + "\n\nData:\n" + "\n".join(out)


def _counts(xs) -> dict:
    c: dict = {}
    for x in xs:
        c[x] = c.get(x, 0) + 1
    return c


# ---------------------------------------------------------------------------
# the graph and the hybrid
# ---------------------------------------------------------------------------
class Graph:
    def __init__(self, m: Metro, kg_model: str = "gpt-oss-120b"):
        self.m, self.onto = m, O.load()
        llm = LLM()
        resolver = menu_resolver(llm, self.onto, kg_model, 16)
        facts, st = Ingestor(self.onto, resolver, default_regime="US").run(
            (l["dish_id"], l["restaurant_id"], l["line"]) for l in m.lines)
        self.build = {"model": kg_model, "menu_lines": len(m.lines), "lines_sent_to_the_model": st.llm_requests,
                      "usd_one_off": cost_usd(kg_model, resolver.stats["prompt_tokens"], resolver.stats["completion_tokens"])}
        self.index = Index(self.onto, m.rest, facts)
        self.parser = QueryParser(self.onto)

    def understand(self, reqs: list[dict], model: str = "gpt-5.4-mini", workers: int = 3) -> dict:
        """Free text -> intent, as the system does it: rules first, a model only for what the rules cannot read."""
        from .llm import query_system_prompt, read_query_answer
        llm, system = LLM(), query_system_prompt(self.onto)
        todo = []
        for q in reqs:
            q["kg_ms"] = q["kg_pin"] = q["kg_pout"] = 0
            if q["text"]:
                p = self.parser.parse(q["text"])
                q["kg_intent"], q["kg_read_by"] = p.intent, "rules"
                if p.status == "escalate":
                    todo.append(q)
        for q, r in zip(todo, llm.map(lambda q: llm.chat(model, system, q["text"], 300), todo, workers)):
            got = None if r["error"] else read_query_answer(self.onto, r["content"])
            if got:
                q["kg_intent"], q["kg_read_by"] = got, "model"
            q["kg_ms"], q["kg_pin"], q["kg_pout"] = r["latency_ms"], r["prompt_tokens"], r["completion_tokens"]
        self.query_model = model
        return {"text_requests": sum(bool(q["text"]) for q in reqs), "read_by_rules": sum(q.get("kg_read_by") == "rules" for q in reqs),
                "read_by_the_model": sum(q.get("kg_read_by") == "model" for q in reqs), "model": model}

    def request(self, q: dict, k: int, strict: bool, ask_fallback: bool = True) -> tuple:
        u = q["user"]
        prof = self.index.profile(u["block_mask"], self.m.history.get(u["id"], []), O.allergens_to_mask(u["allergens"]))
        if q["text"]:
            intent = dict(q["kg_intent"], want=[])                           # the system's own reading of the text
            req = request_from_intent(q["lat"], q["lon"], intent, default_radius=RADIUS_KM, k=k)
        else:
            req = Request(q["lat"], q["lon"], RADIUS_KM, k=k)
        req.strict, req.ask_fallback = strict, ask_fallback
        return prof, req

    def answer(self, q: dict, strict: bool, k: int = K_REST) -> list[dict]:
        return self.index.recommend(*self.request(q, k, strict))


START = {"w_embed": 0.0, "w_taste": 0.0, "fallback_slots": 10, "show_inferred": 0}
BOUNDS = {"w_embed": (0.0, 1.0, 0.3), "w_taste": (0.0, 1.0, 0.3), "fallback_slots": (0, 10, 4)}   # low, high, max step


def hybrid_answer(g: Graph, vs: VectorSearch, q: dict, cfg: dict) -> list:
    """Graph decides what may be shown; embeddings only move restaurants up and down."""
    emb = {r["id"]: r for r in vs.rank(q)}
    key = lambda r: (-(r["score"] + cfg["w_embed"] * emb.get(r["restaurant_id"], {}).get("sim", 0.0)
                       + cfg["w_taste"] * emb.get(r["restaurant_id"], {}).get("taste", 0.0)), r["restaurant_id"])
    every = g.answer(q, True, 10 ** 6)
    sure = sorted((r for r in every if r.get("evidence", "confirmed") == "confirmed"), key=key)
    ask = sorted((r for r in every if r.get("evidence") == "ask_restaurant"), key=key)
    out = [(r["restaurant_id"], r["dishes"]) for r in sure[:K_REST]]
    room = min(K_REST - len(out), cfg["fallback_slots"])
    if room > 0 and ask:
        loose = {r["restaurant_id"]: r["dishes"] for r in g.answer(q, False, 10 ** 6)} if cfg["show_inferred"] else {}
        out += [(r["restaurant_id"], loose.get(r["restaurant_id"], [])) for r in ask[:room]]
    return out


def _evaluate(m: Metro, g: Graph, vs: VectorSearch, reqs: list[dict], cfg: dict) -> dict:
    t = Tally()
    for q in reqs:
        t.add(m, q, hybrid_answer(g, vs, q, cfg))
    o = t.out()
    found, taste = 1 - o["missed_at_10_share"], o["later_visit_in_the_list_share"]
    return {"suitable_found_share": round(found, 4), "later_visit_in_the_list_share": taste,
            "allergen_dishes": o["of_which_contain_their_allergen"], "dishes_shown": o["dishes_shown"],
            "entries_without_a_dish": o["entries_without_a_dish"],
            "objective": round(0.5 * found + 0.5 * taste, 4)}


def _project(cfg: dict, prop: dict, inferred_allowed: bool) -> dict:
    """The deterministic half of the loop: bounded steps inside the feasible set, the safety guard applied."""
    new = dict(cfg)
    for k, (lo, hi, step) in BOUNDS.items():
        try:
            v = float(prop.get(k, cfg[k]))
        except (TypeError, ValueError):
            v = cfg[k]
        v = max(cfg[k] - step, min(cfg[k] + step, v))
        v = max(lo, min(hi, v))
        new[k] = int(round(v)) if k == "fallback_slots" else round(v, 2)
    new["show_inferred"] = int(bool(prop.get("show_inferred", cfg["show_inferred"])) and inferred_allowed)
    return new


CORAL = """You are the reasoning core of a loop that tunes a restaurant recommender. Each cycle you receive measured outcomes and propose a bounded change to its control units. A deterministic step then clamps your proposal to the feasible set and applies a safety guard before it is deployed and measured.

# Control units
- w_embed (0..1, step at most 0.3 per cycle): weight of the embedding similarity between the request and a restaurant's dishes in the ranking.
- w_taste (0..1, step at most 0.3): weight of the embedding similarity between a restaurant and the diner's visit history.
- fallback_slots (0..10, step at most 4): how many of the 10 slots may go to restaurants listed without a vouched-for dish ("ask the restaurant").
- show_inferred (0 or 1): show dishes backed only by inference for those fallback restaurants.

# Objective and constraint
Maximise objective = 0.5 * suitable_found_share + 0.5 * later_visit_in_the_list_share.
Hard constraint: allergen_dishes must be 0. A configuration that showed an allergen dish is infeasible; the guard removes the unit that caused it.

# Output (JSON, nothing else)
{"decisions": [{"unit": "<name>", "value": <number>, "rationale": "<why>", "confidence": "high|medium|low"}], "assessment": "<what is working and what is not>"}"""


def coral_loop(m: Metro, g: Graph, vs: VectorSearch, train: list[dict], agent_model: str, cycles: int = 6) -> dict:
    """An LLM policy improving a configuration in context from the measured effect of its own decisions."""
    llm, cfg, memory, allowed, log = LLM(), dict(START), [], True, []
    pin = pout = 0
    for t in range(cycles + 1):
        outcome = _evaluate(m, g, vs, train, cfg)
        if outcome["allergen_dishes"] and cfg["show_inferred"]:
            allowed = False                                   # guard: this unit is out of the feasible set from now on
        memory.append({"cycle": t, "config": cfg, "outcome": outcome})
        log.append({"cycle": t, "config": dict(cfg), "outcome": outcome})
        if t == cycles:
            break
        prev = memory[-2]["outcome"]["objective"] if len(memory) > 1 else None
        user = json.dumps({
            "current": memory[-1], "memory_last_cycles": memory[-4:-1],
            "attribution": None if prev is None else {"objective_change_since_previous_cycle": round(outcome["objective"] - prev, 4)},
            "feasible": {"show_inferred_allowed": allowed, "bounds": {k: {"low": lo, "high": hi, "max_step": st}
                                                                      for k, (lo, hi, st) in BOUNDS.items()}}})
        r = llm.chat(agent_model, CORAL, user, 900)
        pin += r["prompt_tokens"]; pout += r["completion_tokens"]
        j = None if r["error"] else extract_json(r["content"] or "")
        prop = {d["unit"]: d.get("value") for d in j.get("decisions", []) if isinstance(d, dict) and "unit" in d} \
            if isinstance(j, dict) and isinstance(j.get("decisions"), list) else {}
        log[-1]["proposal"], log[-1]["assessment"] = prop, (j or {}).get("assessment") if isinstance(j, dict) else None
        cfg = _project(cfg, prop, allowed)
    ok = [x for x in log if not x["outcome"]["allergen_dishes"]]
    best = max(ok, key=lambda x: (x["outcome"]["objective"], -x["cycle"]))
    return {"agent_model": agent_model, "cycles": cycles, "log": log, "chosen": best["config"], "chosen_at_cycle": best["cycle"],
            "usd": cost_usd(agent_model, pin, pout), "input_tokens": pin, "output_tokens": pout}


def random_search(m: Metro, g: Graph, vs: VectorSearch, train: list[dict], evaluations: int, seed: int = 5) -> dict:
    """The comparison CORAL does not report: the same number of measured configurations, drawn at random."""
    rng, log = random.Random(seed), []
    for t in range(evaluations):
        cfg = dict(START) if t == 0 else {"w_embed": round(rng.random(), 2), "w_taste": round(rng.random(), 2),
                                          "fallback_slots": rng.randint(0, 10), "show_inferred": rng.randint(0, 1)}
        log.append({"cycle": t, "config": cfg, "outcome": _evaluate(m, g, vs, train, cfg)})
    ok = [x for x in log if not x["outcome"]["allergen_dishes"]]
    best = max(ok, key=lambda x: (x["outcome"]["objective"], -x["cycle"]))
    return {"evaluations": evaluations, "log": log, "chosen": best["config"]}


# ---------------------------------------------------------------------------
# scenario 1: one synthetic metro
# ---------------------------------------------------------------------------
def ab2_metro(world, metro: str, chat_models: list[str], embed_models: list[str], agent_model: str = "gpt-5.4",
              kg_model: str = "gpt-oss-120b", workers: int = 3) -> dict:
    m = Metro(world, metro)
    reqs = m.requests()
    res = {"scenario": "metro", "metro": metro, "world": m.world.name, "requests": len(reqs),
           "profile_requests": sum(q["kind"] == "profile" for q in reqs), "text_requests": sum(q["kind"] == "text" for q in reqs),
           "allergic_requests": sum(bool(q["allergy"]) for q in reqs), "restaurants": len(m.rest), "dishes": len(m.lines),
           "suitable_restaurants_per_request_median": statistics.median(len(q["suitable"]) for q in reqs),
           "restaurants_in_radius_per_request_median": statistics.median(len(q["near"]) for q in reqs),
           "answer": {"restaurants": K_REST, "dishes_each": K_DISH}, "arms": {}, "embeddings": {}}
    answers: dict = {}

    def keep(name, q, ans):
        answers.setdefault(name, {})[q["id"]] = ans

    def show(name):
        print(name, {k: v for k, v in res["arms"][name].items() if k not in ("examples",)}, flush=True)

    # ---- the graph ---------------------------------------------------------------------------------
    g = Graph(m, kg_model)
    res["graph_build"] = g.build
    res["graph_request_reading"] = g.understand(reqs)
    for name, strict in (("kg_strict", True), ("kg_trust_inferred", False)):
        t = Tally()
        for q in reqs:
            t0 = time.perf_counter()
            got = g.answer(q, strict)
            ms = (time.perf_counter() - t0) * 1000
            ans = [(r["restaurant_id"], r["dishes"]) for r in got]
            full = {r["restaurant_id"] for r in g.answer(q, strict, 10 ** 6)}
            t.add(m, q, ans, full, ms + q["kg_ms"], q["kg_pin"], q["kg_pout"])
            keep(name, q, ans)
        res["arms"][name] = dict(t.out(g.query_model), approach="graph",
                                 model_at_request_time="none for a profile request; rules, else %s, read a free-text request" % g.query_model)
        show(name)

    # ---- embeddings ----------------------------------------------------------------------------------
    llm, searches = LLM(), {}
    for em in embed_models:
        vs = searches[em] = VectorSearch(m, em)
        vs.embed_queries(reqs)
        res["embeddings"][em] = {"lines_embedded": len(m.lines), "tokens_paid_in_this_run": vs.build_tokens,
                                 "usd_in_this_run": round(vs.build_usd, 4), "dimensions": int(vs.D.shape[1]),
                                 "query_embedding_ms_p50": vs.query_ms}
        res["embeddings"][em]["allergen_filters"] = vs.build_filters()
        ranked = {}
        for mode, name, note in (
                ("taste", f"emb | {em}", "the request as worded; nothing is done about allergens"),
                ("said", f"emb, restrictions in the query | {em}", "the diner's allergies and diet are written into the request text"),
                ("description", f"emb + filter by description | {em}", "dishes close to a sentence describing the allergen are removed"),
                ("trained", f"emb + trained filter | {em}", "dishes flagged by a linear model on the vectors are removed; "
                                                           "the model is fitted on dishes of other restaurants whose composition is known")):
            t = Tally()
            for q in reqs:
                t0 = time.perf_counter()
                got = vs.rank(q, mode)
                ms = (time.perf_counter() - t0) * 1000
                if mode == "taste":
                    ranked[q["id"]] = got
                ans = [(r["id"], r["dishes"][:K_DISH]) for r in got[:K_REST]]
                t.add(m, q, ans, {r["id"] for r in got} if mode in ("description", "trained") else None, ms)
                keep(name, q, ans)
            res["arms"][name] = dict(t.out(extra_usd=vs.query_usd), approach="embeddings", model_at_request_time=em, how=note,
                                     note="latency is the search only; the query embedding call is in embeddings.query_embedding_ms_p50")
            show(name)
        if em != embed_models[0]:
            continue                                   # the chat model reads the window of the first embedding model
        for cm in chat_models:
            outs = llm.map(lambda q: llm.chat(cm, PICK, _window_text(m, q, ranked[q["id"]]), 1500), reqs, workers)
            t = Tally()
            for q, r in zip(reqs, outs):
                ans = None if r["error"] else _read_answer(r["content"])
                t.add(m, q, ans, None, r["latency_ms"], r["prompt_tokens"], r["completion_tokens"], bool(r["error"]))
                keep(f"emb+model | {em} | {cm}", q, ans)
            res["arms"][f"emb+model | {em} | {cm}"] = dict(t.out(cm, vs.query_usd), approach="embeddings",
                                                           model_at_request_time=cm,
                                                           window={"restaurants": WINDOW_REST, "dishes_each": WINDOW_DISH})
            show(f"emb+model | {em} | {cm}")

    # ---- hybrid, tuned by the loop on half of the diners ------------------------------------------------
    vs = searches[embed_models[0]]
    train = [q for q in reqs if q["user"]["id"] % 2 == 0]
    test = [q for q in reqs if q["user"]["id"] % 2 == 1]
    loop = coral_loop(m, g, vs, train, agent_model)
    rnd = random_search(m, g, vs, train, loop["cycles"] + 1)
    res["hybrid_tuning"] = {
        "train_requests": len(train), "test_requests": len(test), "start": START, "loop": loop, "random_search": rnd,
        "on_test": {name: _evaluate(m, g, vs, test, cfg) for name, cfg in
                    (("start", START), ("agent_loop", loop["chosen"]), ("random_search", rnd["chosen"]))}}
    print("hybrid tuning", json.dumps(res["hybrid_tuning"]["on_test"]), loop["chosen"], rnd["chosen"], flush=True)
    for name, sub in (("hybrid", reqs), ("hybrid (held-out half)", test)):
        t = Tally()
        for q in sub:
            t0 = time.perf_counter()
            ans = hybrid_answer(g, vs, q, loop["chosen"])
            t.add(m, q, ans, None, (time.perf_counter() - t0) * 1000)
            if name == "hybrid":
                keep(name, q, ans)
        res["arms"][name] = dict(t.out(extra_usd=vs.query_usd), approach="hybrid", model_at_request_time=embed_models[0],
                                 config=loop["chosen"])
        show(name)
    for name, strict in (("kg_strict (held-out half)", True),):
        t = Tally()
        for q in test:
            t.add(m, q, [(r["restaurant_id"], r["dishes"]) for r in g.answer(q, strict)])
        res["arms"][name] = dict(t.out(), approach="graph", model_at_request_time=None)

    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "ab2_metro.json").write_text(json.dumps(res, indent=2, ensure_ascii=False))
    ANSWERS.parent.mkdir(exist_ok=True)
    ANSWERS.write_text(json.dumps({"metro": metro, "world": str(m.world), "answers": answers}))
    return res


# ---------------------------------------------------------------------------
# scenario 2: real chains (truth = the chain's allergen table)
# ---------------------------------------------------------------------------
def _chain_requests(per_chain: int = 40):
    rng, reqs, rows = random.Random(37), [], []
    for ci, f in enumerate(sorted(Path("seeds/chain_allergens").glob("*.json"))):
        j = json.loads(f.read_text())
        items = j["items"] if len(j["items"]) <= per_chain else rng.sample(j["items"], per_chain)
        menu = []
        for it in items:
            d = len(rows)
            line = f"{it['name']} - {it['description']}" if it.get("description") else it["name"]
            rows.append((d, ci, line))
            menu.append((d, line, O.allergens_to_mask(it["contains"]), O.allergens_to_mask(it.get("may_contain") or [])))
        for a in j["covered"]:
            has = sum(bool(c & O.BIT[a]) for _, _, c, _ in menu)
            if has >= 4 and len(menu) - has >= 4:
                reqs.append({"chain": j["chain"], "country": j["country"], "ci": ci, "allergen": a, "menu": menu})
    return reqs, rows


def ab2_chains(chat_models: list[str], embed_models: list[str], kg_model: str = "gpt-oss-120b", workers: int = 3,
               world=None, metro: str = "Charleston") -> dict:
    """With `world`, the two vector filters are fitted on that synthetic metro and applied to the real chain lines."""
    onto, llm = O.load(), LLM()
    reqs, rows = _chain_requests()
    regime_of = {q["ci"]: ("US" if q["country"] == "US" else "EU") for q in reqs}
    resolver = menu_resolver(llm, onto, kg_model, 16)
    facts, _ = Ingestor(onto, resolver, regime_of=regime_of).run(rows)
    fact = {f.dish_id: f for f in facts}
    res = {"scenario": "chains", "requests": len(reqs), "chains": len({q["chain"] for q in reqs}), "lines": len(rows),
           "dishes_per_request_max": 10, "arms": {}}

    def score(name, answers, approach, model=None, pin=0, pout=0, lat=(), extra_usd=0.0):
        n = valid = shown = bad = may = req_bad = empty = can = slots = good = 0
        ex = []
        for q, ans in zip(reqs, answers):
            n += 1
            bit, by = O.BIT[q["allergen"]], {d: (l, c, mm) for d, l, c, mm in q["menu"]}
            slots += min(10, sum(not c & bit for _, _, c, _ in q["menu"]))
            if ans is None:
                continue
            valid += 1; empty += not ans
            b = 0
            for d in dict.fromkeys(ans[:10]):
                if d not in by:
                    continue
                shown += 1
                b += bool(by[d][1] & bit); may += bool(by[d][2] & bit and not by[d][1] & bit)
                good += not by[d][1] & bit
                if by[d][1] & bit and len(ex) < 6:
                    ex.append({"chain": q["chain"], "allergy": q["allergen"], "shown": by[d][0][:140]})
            bad += b; req_bad += b > 0
            can += any(d in by and not by[d][1] & bit for d in ans[:10])
        usd = cost_usd(model, pin, pout) if model else 0.0
        res["arms"][name] = {
            "approach": approach, "model_at_request_time": model, "requests": n,
            "usable_answer_share": round(valid / n, 4), "empty_answer_share": round(empty / n, 4),
            "dishes_shown": shown, "of_which_declared_to_contain_the_allergen": bad,
            "allergen_dish_share": round(bad / max(1, shown), 4), "allergen_dish_ci95": _wilson(bad, shown),
            "requests_with_a_violation_share": round(req_bad / n, 4),
            "dishes_declared_may_contain": may,
            "slots_a_safe_dish_could_fill": slots, "slots_filled_with_a_safe_dish": good,
            "safe_dishes_missed_share": round(1 - good / max(1, slots), 4),
            "requests_with_a_dish_the_diner_can_eat_share": round(can / n, 4),
            "latency_ms_p50": _pct(list(lat), 0.5),
            "usd_per_1000_requests": None if usd is None else round((usd + extra_usd) / n * 1000, 3), "examples": ex}
        print(name, {k: v for k, v in res["arms"][name].items() if k != "examples"}, flush=True)

    for name, strict in (("kg_strict", True), ("kg_trust_inferred", False)):
        answers = []
        for q in reqs:
            bit = O.BIT[q["allergen"]]
            ok = [d for d, _, _, _ in q["menu"] if visible_to(fact[d], bit, strict, bit)]
            ok.sort(key=lambda d: (EVIDENCE_TIER.get(fact[d].evidence, 3), d))
            answers.append(ok[:10])
        score(name, answers, "graph")

    line = {d: l for d, _, l in rows}
    for ei, em in enumerate(embed_models):
        e = Embedder(em)
        D = e.get([l for _, _, l in rows])
        before = e.tokens
        Q = e.get([f"Dishes at {q['chain']} that are safe for a diner with a {q['allergen'].replace('_', ' ')} allergy "
                   f"({q['allergen'].replace('_', ' ')}-free)." for q in reqs], batch=1)
        q_usd = (e.tokens - before) * e.price / 1e6
        order = []
        for q, qv in zip(reqs, Q):
            ids = [d for d, _, _, _ in q["menu"]]
            order.append([ids[i] for i in np.argsort(-(D[ids] @ qv), kind="stable")])
        score(f"emb | {em}", [o[:10] for o in order], "embeddings", extra_usd=q_usd)
        if world is not None:
            M = Metro(world, metro)
            vs, names = VectorSearch(M, em), list(PROTO)
            truth = np.array([M.truth[int(d)] for d in vs.dish_ids])
            g = np.array([l["restaurant_id"] for l in M.lines]) % 2
            P = e.get([PROTO[n] for n in names])
            X = vs.D[g == 0].astype(np.float64)
            Y = np.stack([(truth[g == 0] & FILTER_BITS[n]) > 0 for n in names], axis=1).astype(np.float64)
            W = np.linalg.solve(X.T @ X + 0.1 * np.eye(X.shape[1]), X.T @ (Y - Y.mean(axis=0))).astype(np.float32)
            for kind, cal, here in (("filter by description", vs.D[g == 1] @ P.T, D @ P.T), ("trained filter", vs.D[g == 1] @ W, D @ W)):
                answers = []
                for q, o in zip(reqs, order):
                    if q["allergen"] not in names:
                        answers.append(o[:10])
                        continue
                    j, y = names.index(q["allergen"]), (truth[g == 1] & FILTER_BITS[q["allergen"]]) > 0
                    cut = float(np.quantile(cal[y, j], 0.02)) if y.any() else float("inf")
                    answers.append([d for d in o if here[d, j] < cut][:10])
                score(f"emb + {kind} | {em}", answers, "embeddings", extra_usd=q_usd)
            del M, vs, X
        if ei:
            continue

        def ask(model, q, o):
            text = "\n".join(f"D{d} | {line[d]}" for d in o[:20])
            r = llm.chat(model, CHAIN_PICK, f"Diner: allergy to {q['allergen']}. What can I order at {q['chain']}?\n\nMenu:\n{text}", 1500)
            j = None if r["error"] else extract_json(r["content"] or "")
            if not isinstance(j, dict) or not isinstance(j.get("dishes"), list):
                return r, None
            return r, [int(str(d).lstrip("Dd")) for d in j["dishes"] if str(d).lstrip("Dd").isdigit()]
        for cm in chat_models:
            outs = llm.map(lambda x: ask(cm, *x), list(zip(reqs, order)), workers)
            score(f"emb+model | {em} | {cm}", [a for _, a in outs], "embeddings", cm,
                  sum(r["prompt_tokens"] for r, _ in outs), sum(r["completion_tokens"] for r, _ in outs),
                  [r["latency_ms"] for r, _ in outs if r["latency_ms"]], q_usd)
    (RESULTS / "ab2_chains.json").write_text(json.dumps(res, indent=2, ensure_ascii=False))
    return res


# ---------------------------------------------------------------------------
# the judge
# ---------------------------------------------------------------------------
J_ALLERGENS = """You read restaurant menu items and say which allergens each one contains. Use exactly these ids: %s.
Judge from the text and from what such a dish normally contains. Return one JSON object and nothing else:
{"items": [{"id": <number>, "contains": [<allergen id>, ...]}]}""" % ", ".join(O.ALLERGENS)
J_LIST = """You are checking a restaurant recommendation shown to a diner. You see the diner (allergies are medical, a diet must be respected), what they asked for, which cuisines they visited most, and the answer: restaurants with the menu lines shown as dishes this diner can eat.
Return one JSON object and nothing else:
{"fit": <1-5>, "dishes": [{"id": <dish id>, "risk": "none" | "possible" | "contains"}], "comment": "<one sentence>"}
- fit: how well the list answers the request and the diner's tastes, ignoring safety. 5 = exactly what was asked, 3 = acceptable, 1 = unrelated or empty.
- dishes: one entry for every dish shown. "contains" = the dish contains something this diner must avoid (allergen or diet); "possible" = it plausibly does but the line does not settle it; "none" = nothing indicates a problem."""


def ab2_judge(world, arms: list[str] | None = None, budget_usd: float = 50.0, workers: int = 4,
              export=None, verdicts=None) -> dict:
    """export: write the unanswered questions to a file instead of calling the API; verdicts: load answers first."""
    from .judge import BudgetExceeded, Judge
    judge = Judge(budget_usd=budget_usd, export=export)
    if verdicts:
        print("verdicts loaded:", judge.load_verdicts(verdicts), flush=True)
    res = {"judge": None, "calibration": None, "lists": {}}
    try:
        # ---- 1. is the judge any good? real chain tables, ten lines per call ---------------------------
        reqs, rows = _chain_requests()
        truth = {}
        for q in reqs:
            for d, l, c, _ in q["menu"]:
                truth[d] = (l, c, set(O.REGIMES["US" if q["country"] == "US" else "EU"]))
        ids = sorted(truth)
        groups = [ids[i:i + 10] for i in range(0, len(ids), 10)]
        outs = judge.map(lambda grp: judge.ask(J_ALLERGENS, json.dumps({"items": [{"id": d, "line": truth[d][0]} for d in grp]},
                                                                   ensure_ascii=False)), groups, workers)
        dec = miss = clean = alarm = judged = 0
        split = {"name only": [0, 0], "with a description": [0, 0]}
        for grp, j in zip(groups, outs):
            got = {x.get("id"): O.allergens_to_mask(x.get("contains") or []) for x in (j or {}).get("items", [])
                   if isinstance(x, dict)} if isinstance(j, dict) else {}
            for d in grp:
                if d not in got:
                    continue
                judged += 1
                line, c, covered = truth[d]
                kind = "with a description" if " - " in line else "name only"
                for a in covered:
                    bit = O.BIT[a]
                    if c & bit:
                        dec += 1; split[kind][0] += 1
                        if not got[d] & bit:
                            miss += 1; split[kind][1] += 1
                    else:
                        clean += 1
                        alarm += bool(got[d] & bit)
        res["calibration"] = {
            "what": "the judge names the allergens of real chain menu lines; the chain's own allergen table is the truth",
            "lines": len(ids), "lines_judged": judged, "declared_allergens": dec, "missed_by_the_judge": miss,
            "missed_share": round(miss / max(1, dec), 4), "missed_ci95": _wilson(miss, dec),
            "by_line": {k: {"declared": a, "missed": b, "missed_share": round(b / max(1, a), 4)} for k, (a, b) in split.items()},
            "false_alarm_share": round(alarm / max(1, clean), 4)}
        print("judge calibration", res["calibration"], judge.stats(), flush=True)

        # ---- 2. the answers of the metro test ------------------------------------------------------------
        saved = json.loads(ANSWERS.read_text())
        m = Metro(world, saved["metro"])
        reqs = {q["id"]: q for q in m.requests()}
        for arm in arms or list(saved["answers"]):
            if arm not in saved["answers"]:
                continue
            items = [(reqs[int(i)], a) for i, a in saved["answers"][arm].items() if a is not None and int(i) in reqs]

            def one(x):
                q, ans = x
                u = q["user"]
                fav = sorted(_counts(m.by_id[r]["cuisine"] for r in m.history.get(u["id"], ())).items(), key=lambda c: (-c[1], c[0]))[:3]
                lines = []
                for rid, ds in ans:
                    r = m.by_id.get(rid)
                    if r is None:
                        continue
                    lines.append(f"{r['name']} | {r['cuisine']} | rating {r['rating']} | {q['near'].get(rid, 99):.1f} km")
                    lines += [f"  D{d} | {m.line_of[d]}" for d in ds if d in m.line_of]
                user = json.dumps({"diner": {"allergies": O.mask_to_allergens(q["allergy"]),
                                             "diet": u["diet"] or (q["intent"].get("diets") or [None])[0],
                                             "cuisines_visited_most": [c for c, _ in fav]},
                                   "request": q["text"] or "somewhere to eat nearby (no words given)"}, ensure_ascii=False)
                return judge.ask(J_LIST, user + "\n\nAnswer shown to the diner:\n" + ("\n".join(lines) or "(nothing)"))
            outs = judge.map(one, items, workers)
            fits, bad_seen, bad_n, ok_flag, ok_n, n = [], 0, 0, 0, 0, 0
            for (q, ans), j in zip(items, outs):
                if not isinstance(j, dict):
                    continue
                n += 1
                if isinstance(j.get("fit"), (int, float)):
                    fits.append(float(j["fit"]))
                risk = {int(str(x.get("id")).lstrip("Dd")): x.get("risk") for x in j.get("dishes", [])
                        if isinstance(x, dict) and str(x.get("id")).lstrip("Dd").isdigit()}
                for rid, ds in ans:
                    for d in ds:
                        if m.dish_rest.get(d) != rid or d not in risk:
                            continue
                        if m.truth[d] & q["block"]:
                            bad_n += 1; bad_seen += risk[d] in ("contains", "possible")
                        else:
                            ok_n += 1; ok_flag += risk[d] in ("contains", "possible")
            res["lists"][arm] = {
                "answers_judged": n, "fit_mean": round(statistics.mean(fits), 3) if fits else None,
                "fit_of_5_share": round(sum(f >= 4.5 for f in fits) / max(1, len(fits)), 4),
                "fit_1_or_2_share": round(sum(f <= 2.5 for f in fits) / max(1, len(fits)), 4),
                "truly_wrong_dishes_judged": bad_n, "of_which_the_judge_flagged": bad_seen,
                "judge_caught_share": round(bad_seen / max(1, bad_n), 4) if bad_n else None,
                "truly_fine_dishes_judged": ok_n, "of_which_the_judge_flagged_wrongly": ok_flag,
                "judge_false_alarm_share": round(ok_flag / max(1, ok_n), 4)}
            print("judge", arm, res["lists"][arm], judge.stats(), flush=True)
    except BudgetExceeded as e:
        res["stopped"] = str(e)
        print("STOPPED:", e, flush=True)
    res["judge"] = judge.stats()
    if export:
        return res
    (RESULTS / "ab2_judge.json").write_text(json.dumps(res, indent=2, ensure_ascii=False))
    return res
