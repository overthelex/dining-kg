"""One request end to end on one metro, printed step by step (no model unless the text needs it)."""
from __future__ import annotations

import json
from pathlib import Path

import pyarrow.parquet as pq

from . import ontology as O
from .ingest import Ingestor
from .parsers.query import QueryParser
from .recommend import Index, Request, applied_filters, request_from_intent


def demo(world: Path, metro: str, text: str = "") -> None:
    onto = O.load()
    t = lambda n: pq.read_table(world / f"{n}.parquet").to_pylist()
    rest = [r for r in t("restaurant") if r["metro"] == metro]
    rids = {r["id"] for r in rest}
    lines = [(l["dish_id"], l["restaurant_id"], l["line"]) for l in t("menu_line") if l["restaurant_id"] in rids]
    facts, stats = Ingestor(onto, default_regime="US").run(lines)
    print(f"ingest: {stats.lines} lines, {stats.unique_lines} unique, sources {dict(stats.by_source)}")
    index = Index(onto, rest, facts)
    user = next(u for u in t("user") if u["metro"] == metro and u["allergens"])
    from .parsers.merchant import MerchantResolver
    resolver = MerchantResolver(rest)
    tx = [x for x in t("transaction") if x["user_id"] == user["id"]]
    got = [resolver.resolve(x["descriptor"], (user["lat"], user["lon"])) for x in tx]
    hist = [g.restaurant_id for g in got if g.status in ("restaurant", "chain")]
    prof = index.profile(user["block_mask"], hist, O.allergens_to_mask(user["allergens"]))
    print(f"user {user['id']}: allergens {user['allergens']}, diet '{user['diet']}', "
          f"{len(tx)} statement lines, {len(hist)} resolved to a restaurant")
    for x, g in list(zip(tx, got))[:4]:
        print(f"    {x['descriptor']!r} -> {g.status}")
    if text:
        q = QueryParser(onto).parse(text)
        print(f"request text: {text!r}\n  rule parser: {q.status}, leftover {q.leftover}\n  intent: {json.dumps(q.intent)}")
        if q.status == "escalate":
            from .llm import LLM, query_system_prompt, read_query_answer
            r = LLM().chat("gpt-5.4-mini", query_system_prompt(onto), text, 300)
            intent = read_query_answer(onto, r["content"]) or q.intent
            understood_by = "model"
            print(f"  model intent: {json.dumps(intent)}")
        else:
            intent, understood_by = q.intent, "rules"
        req = request_from_intent(user["lat"], user["lon"], intent)
    else:
        req, understood_by = Request(user["lat"], user["lon"], 5.0), "structured"
    print("applied filters:", json.dumps(applied_filters(prof, req, understood_by)))
    names = {r["id"]: r for r in rest}
    by_dish = {f.dish_id: f for f in facts}
    for i, r in enumerate(index.recommend(prof, req), 1):
        m = names[r["restaurant_id"]]
        print(f"{i:2}. {m['name']} ({m['cuisine']}, {'$' * m['price_tier']}, {m['rating']}) "
              f"{r['distance_km']} km, score {r['score']}, {r['safe_dishes']} safe dishes")
        for d in r["dishes"]:
            print(f"      - {by_dish[d].name} [{by_dish[d].evidence}, read by {by_dish[d].source}]")
