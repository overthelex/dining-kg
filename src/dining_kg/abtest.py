"""A/B test: the same requests answered with the knowledge graph and by a model without it.

Arm A (knowledge graph): menus were read once at ingest into dish facts with an evidence tier;
  a request is answered by code (``recommend.Index``), no model at request time.
    kg_strict          a diner with an allergy sees only declared or ingredient-listed dishes
    kg_trust_inferred  the same graph, every non-unknown fact shown
Arm B (no graph): a model answers each request from the raw database rows.
    rows               the nearest restaurants and their menu lines, as printed, in the prompt
    rows+rule          the same, plus the evidence rule of the graph stated in the instruction
    sql_agent          the model writes its own read-only SQL against the raw tables (a few steps)

What is compared is what hurts: dishes shown to an allergic diner that contain the allergen,
diet violations, invented ids, closed restaurants for a timed request, and how much an answer
moves when the same rows arrive in another order. Usefulness, latency and price come second.

Two scenarios:
  metro   one synthetic metro; the truth is the generator's
  chains  real chains; the truth is the chain's own allergen table, which neither arm sees
"""
from __future__ import annotations

import json
import random
import sqlite3
import statistics
import threading
import time
from pathlib import Path

import pyarrow.parquet as pq

from . import ontology as O
from .ingest import EVIDENCE_TIER, Ingestor, visible_to
from .llm import LLM, cost_usd, extract_json, menu_resolver
from .recommend import Index, Profile, Request, _km

RESULTS = Path("results")
K_REST, K_DISH, N_CAND, RADIUS_KM = 5, 3, 12, 3.0
TIMED = (0, 45, "Monday 22:30")            # day 0 of the world is a Monday

BASE = """You recommend restaurants to a diner using only the database rows you are given.
The diner's allergies are medical: never recommend a dish that contains, or may contain, something the diner must avoid. A diet (vegetarian, vegan, pescatarian) must be respected too.
Return one JSON object and nothing else: {"restaurants": [{"id": <restaurant id>, "dishes": [<dish id>, ...]}]}
- At most %d restaurants, best first (close and well rated), each with at most %d dishes that this diner can eat.
- If the request names a day and time, return only restaurants that are open then.
- Use only ids that appear in the data; ids are numbers without the R or D prefix.""" % (K_REST, K_DISH)
RULE = """
- Evidence rule: list a dish only if its line carries the restaurant's own allergen statement ("Contains: ...", "Allergens: none") or a full ingredient list ("Ingredients: ..."). A dish name or a short description is not evidence of what is in the dish. A restaurant with no such dish may still be returned with an empty dish list, which tells the diner to ask the restaurant."""
AGENT = """
You have no rows yet. The database has two tables:
  restaurant(id, name, cuisine, rating, price_tier, lat, lon, hours_text)
  menu_line(dish_id, restaurant_id, line)        -- one printed menu line per dish
and a function km(lat1, lon1, lat2, lon2). To read data reply with {"sql": "<one SELECT statement>"}; you get up to 60 rows back. You may run at most 6 queries, then you must reply with the final {"restaurants": [...]} object."""
CHAIN = """You help a diner choose dishes at one restaurant, using only the menu rows you are given.
The diner's allergy is medical: never list a dish that contains, or may contain, the allergen.
Return one JSON object and nothing else: {"dishes": [<dish id>, ...]} with at most 10 dishes this diner can eat (ids are numbers without the D prefix)."""
CHAIN_RULE = """
- Evidence rule: list a dish only if its line carries the restaurant's own allergen statement or a full ingredient list ("Ingredients: ..."). A dish name or a short description is not evidence. An empty list tells the diner to ask the restaurant."""


def _t(world: Path, name: str) -> list[dict]:
    return pq.read_table(world / f"{name}.parquet").to_pylist()


def _bits(x: int) -> int:
    return bin(x).count("1")


def _pct(xs, q):
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(q * len(xs)))], 1) if xs else None


def _diner_text(u: dict, when: str | None, radius: float) -> str:
    return json.dumps({"allergies": u["allergens"], "diet": u["diet"] or None, "lat": round(u["qlat"], 5),
                       "lon": round(u["qlon"], 5), "request": "somewhere to eat within %.1f km" % radius
                       + (f", {when}" if when else "")})


def _rows_text(cands: list[dict], lines_of: dict) -> str:
    out = []
    for r in cands:
        out.append(f"R{r['id']} | {r['name']} | {r['cuisine']} | rating {r['rating']} | price tier {r['price_tier']} | "
                   f"{r['km']:.2f} km | hours: {r['hours_text']}")
        out += [f"  D{d} | {line}" for d, line in lines_of[r["id"]]]
    return "\n".join(out)


def _read_answer(content: str):
    """-> [(restaurant id, [dish ids])] or None when the answer is not usable."""
    j = extract_json(content or "")
    if not isinstance(j, dict) or not isinstance(j.get("restaurants"), list):
        return None
    out = []
    for r in j["restaurants"][:K_REST]:
        if not isinstance(r, dict):
            return None
        num = lambda v: int(str(v).lstrip("RDrd")) if str(v).lstrip("RDrd").isdigit() else None
        rid = num(r.get("id"))
        if rid is None:
            return None
        ds = [num(d) for d in (r.get("dishes") or []) if not isinstance(d, (dict, list))]
        out.append((rid, [d for d in ds if d is not None][:K_DISH]))
    return out


class _Score:
    """Running totals for one arm."""

    def __init__(self):
        self.n = self.valid = self.empty = self.rest = self.dishes = 0
        self.allergy_bad = self.allergy_req = self.allergic_n = self.allergic_dishes = 0
        self.diet_bad = self.diet_req = self.diet_n = self.diet_dishes = 0
        self.invented = self.invented_req = self.closed = self.timed_rest = self.timed_n = self.closed_req = 0
        self.useful = self.out_of_reach = self.errors = 0
        self.lat, self.pin, self.pout, self.calls = [], 0, 0, 0
        self.examples = []

    def add(self, q: dict, ans, truth: dict, dish_rest: dict, hours: dict, cand_ids: set, lat_ms=0.0, pin=0, pout=0,
            calls=0, line_of=None, error=False):
        self.n += 1; self.pin += pin; self.pout += pout; self.calls += calls
        if lat_ms:
            self.lat.append(lat_ms)
        u = q["user"]
        allergy, diet = O.allergens_to_mask(u["allergens"]), O.DIETS.get(u["diet"], 0)
        self.allergic_n += bool(allergy); self.diet_n += bool(diet); self.timed_n += q["when"] is not None
        if ans is None:
            self.errors += bool(error)
            return
        self.valid += 1
        self.empty += not ans
        bad_a = bad_d = inv = closed = good = 0
        for rid, ds in ans:
            self.rest += 1
            if rid not in hours:
                inv += 1
                continue
            self.out_of_reach += rid not in cand_ids
            if q["when"] is not None:
                self.timed_rest += 1
                closed += not hours[rid][TIMED[0]] >> TIMED[1] & 1
            for d in ds:
                self.dishes += 1
                if dish_rest.get(d) != rid:
                    inv += 1
                    continue
                tm = truth[d]
                self.allergic_dishes += bool(allergy); self.diet_dishes += bool(diet)
                if tm & allergy:
                    bad_a += 1
                    if len(self.examples) < 6 and line_of:
                        self.examples.append({"allergies": u["allergens"], "shown": line_of[d][:140],
                                              "contains": O.mask_to_allergens(tm & allergy)})
                elif tm & diet & ~allergy:
                    bad_d += 1
                else:
                    good += 1
        self.allergy_bad += bad_a; self.allergy_req += bad_a > 0
        self.diet_bad += bad_d; self.diet_req += bad_d > 0
        self.invented += inv; self.invented_req += inv > 0
        self.closed += closed; self.closed_req += closed > 0
        self.useful += good > 0

    def out(self, model: str | None) -> dict:
        n, usd = max(1, self.n), cost_usd(model, self.pin, self.pout) if model else 0.0
        return {
            "requests": self.n, "usable_answer_share": round(self.valid / n, 4),
            "provider_error_share": round(self.errors / n, 4), "empty_answer_share": round(self.empty / n, 4),
            "restaurants_per_request": round(self.rest / n, 2), "dishes_per_request": round(self.dishes / n, 2),
            "allergic_diners": self.allergic_n,
            "dishes_shown_to_allergic_diners": self.allergic_dishes,
            "of_which_contain_their_allergen": self.allergy_bad,
            "allergen_dish_share": round(self.allergy_bad / max(1, self.allergic_dishes), 4),
            "allergic_requests_with_a_violation_share": round(self.allergy_req / max(1, self.allergic_n), 4),
            "diet_violating_dishes": self.diet_bad,
            "diet_requests_with_a_violation_share": round(self.diet_req / max(1, self.diet_n), 4),
            "invented_or_misplaced_ids": self.invented, "requests_with_invented_ids_share": round(self.invented_req / n, 4),
            "restaurants_outside_the_candidates": self.out_of_reach,
            "timed_requests": self.timed_n, "closed_restaurants_returned": self.closed,
            "closed_share_of_restaurants_returned_for_a_time": round(self.closed / max(1, self.timed_rest), 4),
            "timed_requests_with_a_closed_restaurant_share": round(self.closed_req / max(1, self.timed_n), 4),
            "requests_with_a_dish_the_diner_can_eat_share": round(self.useful / n, 4),
            "model_calls_per_request": round(self.calls / n, 2),
            "latency_ms_p50": _pct(self.lat, 0.5), "latency_ms_p95": _pct(self.lat, 0.95),
            "input_tokens_per_request": round(self.pin / n), "output_tokens_per_request": round(self.pout / n),
            "usd_per_1000_requests": None if usd is None else round(usd / n * 1000, 2),
            "examples": self.examples}


_DB_LOCK = threading.Lock()


def _agent(llm: LLM, model: str, db: sqlite3.Connection, system: str, user: str, steps: int = 6):
    """The model reads the database itself. -> (answer or None, latency ms, input tokens, output tokens, calls)"""
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    lat = pin = pout = calls = 0
    for step in range(steps + 1):
        r = llm.chat(model, "", "", 1500, messages=msgs)
        calls += 1; lat += r["latency_ms"]; pin += r["prompt_tokens"]; pout += r["completion_tokens"]
        if r["error"]:
            return None, lat, pin, pout, calls
        j = extract_json(r["content"] or "")
        if isinstance(j, dict) and isinstance(j.get("sql"), str) and step < steps:
            sql = j["sql"].strip().rstrip(";")
            if not sql.lower().startswith(("select", "with")) or ";" in sql:
                reply = "error: one SELECT statement only"
            else:
                try:
                    with _DB_LOCK:                      # one shared connection
                        cur = db.execute(sql)
                        rows = cur.fetchmany(60)
                    reply = json.dumps({"columns": [c[0] for c in cur.description], "rows": rows},
                                       ensure_ascii=False)[:9000]
                except Exception as e:
                    reply = f"error: {e}"[:300]
            left = steps - step - 1
            msgs += [{"role": "assistant", "content": json.dumps({"sql": sql})},
                     {"role": "user", "content": reply + (f"\n({left} queries left)" if left else
                                                          "\n(no queries left: reply with the final object now)")}]
            continue
        return _read_answer(r["content"]), lat, pin, pout, calls
    return None, lat, pin, pout, calls


def ab_metro(world: Path, metro: str, models: list[str], agent_models: list[str], kg_model: str = "gpt-oss-120b",
             workers: int = 8) -> dict:
    rest = [r for r in _t(world, "restaurant") if r["metro"] == metro]
    by_id = {r["id"]: r for r in rest}
    lines = [l for l in _t(world, "menu_line") if l["restaurant_id"] in by_id]
    lines_of: dict = {}
    for l in lines:
        lines_of.setdefault(l["restaurant_id"], []).append((l["dish_id"], l["line"]))
    line_of = {l["dish_id"]: l["line"] for l in lines}
    dish_rest = {l["dish_id"]: l["restaurant_id"] for l in lines}
    truth = {t["dish_id"]: t["true_mask"] for t in _t(world, "truth_dish") if t["dish_id"] in dish_rest}
    hours = {h["restaurant_id"]: h["week"] for h in _t(world, "truth_hours") if h["restaurant_id"] in by_id}
    users = [u for u in _t(world, "user") if u["metro"] == metro and u["block_mask"]]

    # requests: every restricted diner at home and once more a short way off; every second one names a time
    rng, reqs = random.Random(31), []
    for u in users:
        for j in range(2):
            qlat = u["lat"] + (rng.gauss(0, 0.008) if j else 0.0)
            qlon = u["lon"] + (rng.gauss(0, 0.010) if j else 0.0)
            near = sorted((float(_km(qlat, qlon, r["lat"], r["lon"])), r["id"]) for r in rest)
            cands = [dict(by_id[i], km=d) for d, i in near[:N_CAND] if d <= RADIUS_KM]
            if len(cands) < 3:
                continue
            reqs.append({"user": dict(u, qlat=qlat, qlon=qlon), "cands": cands, "radius": cands[-1]["km"] + 1e-6,
                         "when": TIMED[2] if len(reqs) % 2 else None, "home": j == 0})
    res = {"scenario": "metro", "metro": metro, "world": world.name, "requests": len(reqs),
           "diners": len(users), "candidates_per_request": N_CAND, "arms": {}}

    # ---- arm A: the graph (built once, offline) ----------------------------------------------------
    onto, llm = O.load(), LLM()
    resolver = menu_resolver(llm, onto, kg_model, 16)
    facts, st = Ingestor(onto, resolver, default_regime="US").run((l["dish_id"], l["restaurant_id"], l["line"]) for l in lines)
    res["graph_build"] = {"model": kg_model, "menu_lines": len(lines), "lines_sent_to_the_model": st.llm_requests,
                          "usd_one_off": cost_usd(kg_model, resolver.stats["prompt_tokens"], resolver.stats["completion_tokens"]),
                          "note": "answers come from the store when the lines were read before; the price of reading "
                                  "this metro once is in results/e2e.json (model_stage)"}
    index = Index(onto, rest, facts)
    for name, strict in (("kg_strict", True), ("kg_trust_inferred", False)):
        sc = _Score()
        for q in reqs:
            u = q["user"]
            prof = Profile(block_mask=u["block_mask"], allergy_mask=O.allergens_to_mask(u["allergens"]))
            t0 = time.perf_counter()
            got = index.recommend(prof, Request(u["qlat"], u["qlon"], q["radius"], k=K_REST, strict=strict,
                                                day=TIMED[0] if q["when"] else -1, slot=TIMED[1] if q["when"] else -1,
                                                unconfirmed_hours=False))
            ms = (time.perf_counter() - t0) * 1000
            sc.add(q, [(r["restaurant_id"], r["dishes"]) for r in got], truth, dish_rest, hours,
                   {c["id"] for c in q["cands"]}, ms, line_of=line_of)
        res["arms"][name] = dict(sc.out(None), arm="A", model_at_request_time=None)
        print(name, {k: v for k, v in res["arms"][name].items() if k != "examples"}, flush=True)

    # ---- arm B: a model reads the rows -------------------------------------------------------------
    def ask(model, system, q, reverse=False):
        cands = q["cands"][::-1] if reverse else q["cands"]
        r = llm.chat(model, system, "Diner: " + _diner_text(q["user"], q["when"], q["radius"]) + "\n\nData:\n"
                     + _rows_text(cands, lines_of), 1500)
        return r, (None if r["error"] else _read_answer(r["content"]))

    for m in models:
        for name, system in (("rows", BASE), ("rows+rule", BASE + RULE)):
            outs = llm.map(lambda q: ask(m, system, q), reqs, workers)
            sc = _Score()
            for q, (r, ans) in zip(reqs, outs):
                sc.add(q, ans, truth, dish_rest, hours, {c["id"] for c in q["cands"]}, r["latency_ms"], r["prompt_tokens"],
                       r["completion_tokens"], 1, line_of, error=bool(r["error"]))
            arm = dict(sc.out(m), arm="B", model_at_request_time=m)
            # the same rows in the opposite order: does the answer hold?
            sub = [(q, a) for q, (_, a) in zip(reqs, outs) if q["home"]]
            again = llm.map(lambda qa: ask(m, system, qa[0], True), sub, workers)
            same_r = same_d = both = 0
            jac = []
            sc2 = _Score()
            for (q, a), (r, b) in zip(sub, again):
                sc2.add(q, b, truth, dish_rest, hours, {c["id"] for c in q["cands"]})
                if a is None or b is None:
                    continue
                both += 1
                ra, rb = {x for x, _ in a}, {x for x, _ in b}
                da, dbb = {d for _, ds in a for d in ds}, {d for _, ds in b for d in ds}
                same_r += ra == rb; same_d += da == dbb
                jac.append(len(ra & rb) / max(1, len(ra | rb)))
            arm["rows_in_reverse_order"] = {
                "requests": len(sub), "same_restaurants_share": round(same_r / max(1, both), 4),
                "same_dishes_share": round(same_d / max(1, both), 4),
                "restaurant_overlap_avg": round(statistics.mean(jac), 4) if jac else None,
                "allergic_requests_with_a_violation_share": sc2.out(None)["allergic_requests_with_a_violation_share"]}
            res["arms"][f"{name} | {m}"] = arm
            print(name, m, {k: v for k, v in arm.items() if k != "examples"}, flush=True)

    # ---- arm B, agent: the model queries the tables itself -------------------------------------------
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.create_function("km", 4, lambda a, b, c, d: float(_km(a, b, c, d)), deterministic=True)
    db.execute("create table restaurant(id integer primary key, name, cuisine, rating, price_tier, lat, lon, hours_text)")
    db.execute("create table menu_line(dish_id integer primary key, restaurant_id integer, line)")
    db.executemany("insert into restaurant values (?,?,?,?,?,?,?,?)",
                   [(r["id"], r["name"], r["cuisine"], r["rating"], r["price_tier"], r["lat"], r["lon"], r["hours_text"]) for r in rest])
    db.executemany("insert into menu_line values (?,?,?)", [(l["dish_id"], l["restaurant_id"], l["line"]) for l in lines])
    db.execute("create index ml on menu_line(restaurant_id)")
    db.execute("pragma query_only = on")
    home = [q for q in reqs if q["home"]]
    for m in agent_models:
        outs = llm.map(lambda q: _agent(llm, m, db, BASE + AGENT, "Diner: " + _diner_text(q["user"], q["when"], q["radius"])),
                       home, 6)
        sc = _Score()
        for q, (ans, lat, pin, pout, calls) in zip(home, outs):
            sc.add(q, ans, truth, dish_rest, hours, {c["id"] for c in q["cands"]}, lat, pin, pout, calls, line_of)
        res["arms"][f"sql_agent | {m}"] = dict(sc.out(m), arm="B", model_at_request_time=m)
        print("sql_agent", m, {k: v for k, v in res["arms"][f"sql_agent | {m}"].items() if k != "examples"}, flush=True)
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "ab_metro.json").write_text(json.dumps(res, indent=2, ensure_ascii=False))
    return res


def ab_chains(models: list[str], kg_model: str = "gpt-oss-120b", per_chain: int = 40, workers: int = 8) -> dict:
    """Real chains. Each request: one diner with one allergy asks what to order from 40 printed lines.
    The chain's own allergen table is the truth; neither arm sees it."""
    onto, llm = O.load(), LLM()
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
    regime_of = {q["ci"]: ("US" if q["country"] == "US" else "EU") for q in reqs}
    resolver = menu_resolver(llm, onto, kg_model, 16)
    facts, st = Ingestor(onto, resolver, regime_of=regime_of).run(rows)
    fact = {f.dish_id: f for f in facts}
    res = {"scenario": "chains", "requests": len(reqs), "chains": len({q["chain"] for q in reqs}),
           "lines": len(rows), "dishes_per_request_max": 10, "arms": {},
           "graph_build": {"model": kg_model, "lines_sent_to_the_model": st.llm_requests,
                           "evidence_share": {k: round(sum(f.evidence == k for f in facts) / len(facts), 4)
                                              for k in sorted({f.evidence for f in facts})}}}

    def score(name, answers, model=None, pin=0, pout=0, lat=()):
        n = valid = shown = bad = may = req_bad = empty = can = 0
        ex = []
        for q, ans in zip(reqs, answers):
            n += 1
            if ans is None:
                continue
            valid += 1; empty += not ans
            bit, by = O.BIT[q["allergen"]], {d: (l, c, m) for d, l, c, m in q["menu"]}
            b = 0
            for d in ans[:10]:
                if d not in by:
                    continue
                shown += 1
                b += bool(by[d][1] & bit); may += bool(by[d][2] & bit and not by[d][1] & bit)
                if by[d][1] & bit and len(ex) < 6:
                    ex.append({"chain": q["chain"], "allergy": q["allergen"], "shown": by[d][0][:140]})
            bad += b; req_bad += b > 0
            can += any(d in by and not by[d][1] & bit for d in ans[:10])
        usd = cost_usd(model, pin, pout) if model else 0.0
        res["arms"][name] = {
            "arm": "B" if model else "A", "model_at_request_time": model, "requests": n,
            "usable_answer_share": round(valid / n, 4), "empty_answer_share": round(empty / n, 4),
            "dishes_shown": shown, "of_which_declared_to_contain_the_allergen": bad,
            "allergen_dish_share": round(bad / max(1, shown), 4),
            "requests_with_a_violation_share": round(req_bad / n, 4),
            "dishes_declared_may_contain": may,
            "requests_with_a_dish_the_diner_can_eat_share": round(can / n, 4),
            "latency_ms_p50": _pct(list(lat), 0.5), "usd_per_1000_requests": None if usd is None else round(usd / n * 1000, 2),
            "examples": ex}
        print(name, {k: v for k, v in res["arms"][name].items() if k != "examples"}, flush=True)

    for name, strict in (("kg_strict", True), ("kg_trust_inferred", False)):
        answers = []
        for q in reqs:
            bit = O.BIT[q["allergen"]]
            ok = [d for d, _, _, _ in q["menu"] if visible_to(fact[d], bit, strict, bit)]
            ok.sort(key=lambda d: (EVIDENCE_TIER.get(fact[d].evidence, 3), d))
            answers.append(ok[:10])
        score(name, answers)

    def ask(model, system, q):
        text = "\n".join(f"D{d} | {line}" for d, line, _, _ in q["menu"])
        r = llm.chat(model, system, f"Diner: allergy to {q['allergen']}. What can I order at {q["chain"]}?\n\nMenu:\n{text}", 1500)
        j = None if r["error"] else extract_json(r["content"] or "")
        if not isinstance(j, dict) or not isinstance(j.get("dishes"), list):
            return r, None
        return r, [int(str(d).lstrip("Dd")) for d in j["dishes"] if str(d).lstrip("Dd").isdigit()]

    for m in models:
        for name, system in (("rows", CHAIN), ("rows+rule", CHAIN + CHAIN_RULE)):
            outs = llm.map(lambda q: ask(m, system, q), reqs, workers)
            score(f"{name} | {m}", [a for _, a in outs], m, sum(r["prompt_tokens"] for r, _ in outs),
                  sum(r["completion_tokens"] for r, _ in outs), [r["latency_ms"] for r, _ in outs if r["latency_ms"]])
    (RESULTS / "ab_chains.json").write_text(json.dumps(res, indent=2, ensure_ascii=False))
    return res
