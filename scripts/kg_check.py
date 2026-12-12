"""Check the graph tables against the index in memory on one metro, time the search, show the plan.

    python scripts/kg_check.py [metro] [schema]      # needs DINING_PG_DSN and a built graph (dining-kg kg-build)

For every diner of the metro with a restriction the same request is answered by ``kg.search`` (SQL)
and by ``recommend.Index`` built in memory from the same facts; the two lists must be equal.
"""
import json
import statistics
import sys
import time

from dining_kg import kg, ontology as O, store
from dining_kg.ingest import Ingestor
from dining_kg.recommend import Index, Profile, Request

metro = sys.argv[1] if len(sys.argv) > 1 else "Charleston"
schema = sys.argv[2] if len(sys.argv) > 2 else "kg"
world, onto = store.World(store.default_world()), O.load()
rest = [r for r in world.table("restaurant") if r["metro"] == metro]
rids = {r["id"] for r in rest}
lines = [l for l in world.table("menu_line") if l["restaurant_id"] in rids]
ing = Ingestor(onto, default_regime="US")
parsed = [ing.parse(l["line"]) for l in lines]
ing.answers.update(kg._stored_answers(onto, "gpt-oss-120b")([p for p in parsed if p.status == "escalate"]))
index = Index(onto, rest, [ing.fact(l["dish_id"], l["restaurant_id"], p) for l, p in zip(lines, parsed)])
users = [u for u in world.table("user") if u["metro"] == metro and u["block_mask"]]
keys = ("restaurant_id", "score", "distance_km", "safe_dishes", "dishes")
out = {"metro": metro, "restaurants": len(rest), "dishes": len(lines), "diners_with_a_restriction": len(users)}
with store._connect() as con:
    for strict in (True, False):
        same = shown = 0
        ms = []
        for u in users:
            allergy = O.allergens_to_mask(u["allergens"])
            want = index.recommend(Profile(u["block_mask"], allergy),
                                   Request(u["lat"], u["lon"], 5.0, strict=strict, ask_fallback=False))
            t0 = time.perf_counter()
            got = kg.search(con, u["lat"], u["lon"], 5.0, u["block_mask"], allergy, strict=strict, schema=schema)
            ms.append((time.perf_counter() - t0) * 1000)
            same += [[r[k] for k in keys] for r in got] == [[r[k] for k in keys] for r in want]
            shown += len(got)
        ms.sort()
        out["strict" if strict else "trust_inferred"] = {
            "requests": len(users), "identical_to_the_index": same, "restaurants_returned": shown,
            "ms_p50": round(statistics.median(ms), 1), "ms_p95": round(ms[int(len(ms) * 0.95)], 1), "ms_max": round(ms[-1], 1)}
    u = users[0]
    import h3
    ring = sorted(h3.grid_disk(h3.latlng_to_cell(u["lat"], u["lon"], kg.H3_RES), 4))
    plan = con.execute("EXPLAIN (ANALYZE, COSTS OFF, TIMING OFF) " + kg.SEARCH.format(s=f'"{schema}"', tier="AND d.tier <= 1"), {
        "lat": u["lat"], "lon": u["lon"], "radius": 5.0, "cells": ring, "block": u["block_mask"], "cuisines": None,
        "max_price": None, "min_safe": 3, "k": 10}).fetchall()
    out["indexes_used"] = sorted({w.strip(" ()") for (l,) in plan for w in l.split() if w in (
        "restaurant_cell", "dish_by_restaurant", "dish_vouched", "dish_by_line", "line_fact_pkey", "dish_pkey")})
    out["sequential_scans"] = sum("Seq Scan" in l for (l,) in plan)
    out["sizes"] = {r[0]: r[1] for r in con.execute(
        "select c.relname, pg_size_pretty(pg_total_relation_size(c.oid)) from pg_class c join pg_namespace n "
        "on n.oid = c.relnamespace where n.nspname = %s and c.relkind = 'r' order by pg_total_relation_size(c.oid) desc",
        (schema,)).fetchall()}
print(json.dumps(out, indent=2))
