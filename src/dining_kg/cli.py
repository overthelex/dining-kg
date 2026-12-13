"""Command line: dining-kg <command>.  Run from the repository root."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import store
from .llm import MODELS, REQUEST_MODELS

DEFAULT_MODELS = ",".join(MODELS)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="dining-kg")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate", help="build the synthetic world")
    g.add_argument("--out", default="data/world")
    g.add_argument("--restaurants", type=int, default=50_000)
    g.add_argument("--users", type=int, default=20_000)
    g.add_argument("--requests", type=int, default=20_000)
    g.add_argument("--seed", type=int, default=7)
    g.add_argument("--ingredient-lists", type=float, default=0.0,
                   help="share of restaurants that print a full ingredient list for every dish")
    g.add_argument("--places", default="", help="parquet of real places (scripts/fetch_overture_places.py)")
    d = sub.add_parser("db-load", help="copy a folder of Parquet files into a PostgreSQL schema")
    d.add_argument("--world", required=True, help="folder written by generate")
    d.add_argument("--schema", default=None, help="schema name; default: the folder name")
    kb = sub.add_parser("kg-build", help="build the knowledge graph tables in PostgreSQL from a world (no model calls)")
    kb.add_argument("--world", default=None)
    kb.add_argument("--schema", default="kg")
    ks = sub.add_parser("kg-search", help="one search over the graph tables")
    ks.add_argument("--lat", type=float, required=True)
    ks.add_argument("--lon", type=float, required=True)
    ks.add_argument("--radius", type=float, default=5.0)
    ks.add_argument("--allergens", default="", help="comma-separated, e.g. peanut,milk")
    ks.add_argument("--diet", default="")
    ks.add_argument("--schema", default="kg")
    for name, hlp in (("bench-parser", "deterministic parser on the whole world"),
                      ("bench-delta", "incremental ingest of day-2 menu changes"),
                      ("bench-merchant", "card-statement lines -> restaurants"),
                      ("bench-hours", "opening-hours text -> weekly bitmap"),
                      ("bench-hours-model", "models on opening hours written as prose"),
                      ("bench-gold", "real chain allergen tables"),
                      ("bench-gold-intl", "real chain allergen tables in Japanese and German"),
                      ("bench-menu", "models on escalated menu lines"),
                      ("bench-query", "rule parser and models on free-text requests"),
                      ("bench-e2e", "full pipeline on one metro"),
                      ("bench-real", "real restaurant menus"),
                      ("ab-metro", "A/B: knowledge graph vs a model reading raw rows, one synthetic metro"),
                      ("ab-chains", "A/B on real chains, scored against their own allergen tables"),
                      ("charts", "draw docs/img/*.svg from results/*.json"),
                      ("bench-coverage", "parser coverage of real menus as model answers are promoted"),
                      ("ab2-metro", "A/B 2: embeddings against the graph on one metro"),
                      ("ab2-chains", "A/B 2: the same on real chain allergen tables"),
                      ("ab2-judge", "A/B 2: a Claude judge, checked against chain tables, on the stored answers"),
                      ("drift", "a metro that changes every cycle: how far each way of tuning falls behind (after CORAL)"),
                      ("levers", "the changing metro again: ranking sources per diner segment, serving treatments under a cost budget (after CORAL)"),
                      ("report", "write docs/benchmark-results.md from results/*.json"),
                      ("demo", "one recommendation, end to end")):
        p = sub.add_parser(name, help=hlp)
        p.add_argument("--world", default=None,
                       help="pg:<schema> or a folder of Parquet files; default: the database when "
                            "DINING_PG_DSN is set, else data/world")
        p.add_argument("--models", default=DEFAULT_MODELS)
        p.add_argument("--n", type=int, default=400)
        p.add_argument("--metro", default="Charleston")
        p.add_argument("--text", default="")
        p.add_argument("--menus", default="data/real/allmenus/food_menu_items.csv")
        p.add_argument("--agent-models", default="gpt-oss-120b,gpt-5.4")
        p.add_argument("--ab-workers", type=int, default=8)
        p.add_argument("--embed-models", default="text-embedding-3-large,text-embedding-3-small")
        p.add_argument("--chat-models", default="gpt-5.4,gpt-oss-120b")
        p.add_argument("--agent-model", default="gpt-5.4")
        p.add_argument("--budget", type=float, default=50.0, help="judge spending cap, USD")
        p.add_argument("--judge-arms", default="", help="arms to judge, separated by ';' (default: all)")
        p.add_argument("--judge-export", default=None, help="write unanswered judge questions to this JSONL, call nothing")
        p.add_argument("--judge-verdicts", default=None, help="load judge answers from this JSONL first")
        p.add_argument("--batch", type=int, default=1, help="menu lines per model call (bench-menu, bench-gold)")
        p.add_argument("--seeds", default="1,2,3", help="drift: one changing world per seed")
        p.add_argument("--cycles", type=int, default=40, help="drift: cycles of three days")
        p.add_argument("--cases", default="rank,serve", help="levers: which case studies to run")
    a = ap.parse_args(argv)

    if a.cmd == "generate":
        from .synth.generate import generate
        print(json.dumps(generate(a.out, a.restaurants, a.users, a.requests, a.seed, a.places or None, a.ingredient_lists), indent=2))
        return
    if a.cmd == "db-load":
        print(json.dumps(store.load(a.world, a.schema), indent=2))
        return
    if a.cmd == "kg-build":
        from . import kg
        print(json.dumps(kg.build(store.World(a.world or store.default_world()), a.schema), indent=2))
        return
    if a.cmd == "kg-search":
        import time
        from . import kg, ontology as O
        allergy = O.allergens_to_mask([x for x in a.allergens.split(",") if x])
        with store._connect() as con:
            t0 = time.perf_counter()
            out = kg.search(con, a.lat, a.lon, a.radius, allergy | O.DIETS.get(a.diet, 0), allergy, schema=a.schema)
            ms = (time.perf_counter() - t0) * 1000
        print(json.dumps({"milliseconds": round(ms, 1), "restaurants": out}, indent=2))
        return
    from . import bench
    if a.cmd != "bench-menu" and a.models == DEFAULT_MODELS:
        a.models = ",".join(REQUEST_MODELS)          # menu-only models are skipped elsewhere
    world, models = store.World(a.world or store.default_world()), [m for m in a.models.split(",") if m]
    if a.cmd == "bench-parser":
        print(json.dumps(bench.bench_parser(world), indent=2))
    elif a.cmd == "bench-delta":
        print(json.dumps(bench.bench_delta(world), indent=2))
    elif a.cmd == "bench-hours":
        print(json.dumps(bench.bench_hours(world), indent=2))
    elif a.cmd == "bench-hours-model":
        bench.bench_hours_model(models)
    elif a.cmd == "bench-merchant":
        print(json.dumps(bench.bench_merchant(world), indent=2))
    elif a.cmd == "bench-gold-intl":
        bench.bench_gold(models, pattern="seeds/chain_allergens_intl/*/*.json", out="gold_intl", by_language=True)
    elif a.cmd == "bench-gold":
        bench.bench_gold(models, batch=a.batch)
    elif a.cmd == "bench-menu":
        bench.bench_menu(world, models, a.n, batch=a.batch)
    elif a.cmd == "bench-query":
        bench.bench_query(world, models)
    elif a.cmd == "bench-e2e":
        bench.bench_e2e(world, models, a.metro)
    elif a.cmd == "bench-coverage":
        bench.bench_coverage(Path(a.menus), models[0] if a.models != ",".join(REQUEST_MODELS) else "gpt-oss-120b")
    elif a.cmd == "ab-metro":
        from . import abtest
        abtest.ab_metro(world, a.metro, models, [m for m in a.agent_models.split(",") if m], workers=a.ab_workers)
    elif a.cmd == "charts":
        from . import charts
        made = charts.build_bench()
        if Path("results/ab_metro.json").exists() and Path("results/ab_chains.json").exists():
            made += charts.build()
        if Path("results/ab2_metro.json").exists() and Path("results/ab2_chains.json").exists():
            made += charts.build_ab2()
        if Path("results/drift.json").exists():
            made += charts.build_drift()
        if Path("results/levers.json").exists():
            made += charts.build_levers()
        for p in made:
            print(p)
    elif a.cmd in ("ab2-metro", "ab2-chains", "ab2-judge"):
        from . import ab2
        em, cm = [x for x in a.embed_models.split(",") if x], [x for x in a.chat_models.split(",") if x]
        if a.cmd == "ab2-metro":
            ab2.ab2_metro(world, a.metro, cm, em, a.agent_model, workers=min(a.ab_workers, 3))
        elif a.cmd == "ab2-chains":
            ab2.ab2_chains(cm, em, workers=min(a.ab_workers, 3), world=world, metro=a.metro)
        else:
            ab2.ab2_judge(world, [x.strip() for x in a.judge_arms.split(";") if x.strip()] or None, a.budget,
                          export=a.judge_export, verdicts=a.judge_verdicts)
    elif a.cmd == "levers":
        from . import levers
        levers.levers(world, a.metro, [int(x) for x in a.seeds.split(",")], a.agent_model,
                      params={"cycles": a.cycles}, cases=tuple(a.cases.split(",")))
    elif a.cmd == "drift":
        from . import drift
        drift.drift(world, a.metro, [int(x) for x in a.seeds.split(",")], a.agent_model,
                    [x for x in a.embed_models.split(",") if x], params={"cycles": a.cycles})
    elif a.cmd == "ab-chains":
        from . import abtest
        abtest.ab_chains(models, workers=a.ab_workers)
    elif a.cmd == "bench-real":
        bench.bench_real(models)
    elif a.cmd == "report":
        from .report import write_report
        print(write_report())
    elif a.cmd == "demo":
        from .demo import demo
        demo(world, a.metro, a.text)


if __name__ == "__main__":
    main()
