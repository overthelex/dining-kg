"""Measurements. Each function writes one JSON file into results/ and returns it.

  parser   deterministic menu parser on the whole synthetic world (no model)
  menu     each model on a fixed sample of lines the parser escalated
  query    rule parser and each model on free-text requests (templates + paraphrases)
  e2e      full pipeline on one metro: safety, choice kept, ranking quality, latency
  delta    day-2 menu changes: how much work the incremental ingest really does
  real     real restaurant menus (seeds/real_menus): parser coverage, model agreement
"""
from __future__ import annotations

import json
import random
import statistics
import time
from collections import Counter
from pathlib import Path

import pyarrow.parquet as pq

from . import ontology as O
from .ingest import visible_to, DishFact, Ingestor
from .llm import (LLM, MODELS, cost_usd, menu_resolver, menu_system_prompt, menu_user_prompt, query_system_prompt,
                  read_menu_answer, read_query_answer)
from .parsers.menu import MenuParser
from .parsers.merchant import MerchantResolver
from .parsers.query import QueryParser
from .availability import SimulatedAvailability
from .parsers.hours import parse_hours
from .recommend import Index, Profile, Request, request_from_intent

RESULTS = Path("results")
AM = O.ALLERGEN_MASK


def _save(name: str, obj: dict) -> dict:
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"{name}.json").write_text(json.dumps(obj, indent=2, sort_keys=True))
    return obj


def _pct(xs, q):
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(q * len(xs)))], 2) if xs else None


def _table(world: Path, name: str) -> list[dict]:
    return pq.read_table(world / f"{name}.parquet").to_pylist()


def _bits(mask: int) -> int:
    return bin(mask).count("1")


# ---------------------------------------------------------------------------
def bench_parser(world: Path) -> dict:
    onto = O.load()
    parser = MenuParser(onto)
    lines, truth = _table(world, "menu_line"), _table(world, "truth_dish")
    t0 = time.perf_counter()
    parsed = [parser.parse(r["line"]) for r in lines]
    dt = time.perf_counter() - t0
    status, by_tag = Counter(), {}
    uniq, missed, over, tp, fn, resolved, diet_missed = {}, 0, 0, 0, 0, 0, 0
    for p, t in zip(parsed, truth):
        key = p.status + (":" + p.reason if p.reason else "")
        status[key] += 1
        uniq.setdefault(p.key, p.status)
        for tag in t["tags"] or ["plain"]:
            by_tag.setdefault(tag, Counter())[p.status] += 1
        if p.status == "resolved":
            resolved += 1
            tm, bm = t["true_mask"] & AM, p.block_mask & AM
            tp += _bits(tm & bm); fn += _bits(tm & ~bm)
            missed += bool(tm & ~bm); over += bool(bm & ~tm)
            diet_missed += bool(t["true_mask"] & ~p.block_mask & ~AM)
    n = len(lines)
    return _save("parser", {
        "lines": n, "unique_lines": len(uniq),
        "unique_escalated": sum(1 for s in uniq.values() if s == "escalate"),
        "status_share": {k: round(v / n, 4) for k, v in sorted(status.items())},
        "resolved_share": round(resolved / n, 4),
        "resolved_allergen_recall": round(tp / max(1, tp + fn), 6),
        "resolved_lines_with_missed_allergen": missed,
        "resolved_lines_with_missed_diet_bit": diet_missed,
        "resolved_lines_overflagged_share": round(over / max(1, resolved), 4),
        "microseconds_per_line": round(dt / n * 1e6, 1),
        "resolved_share_by_tag": {k: round(v["resolved"] / sum(v.values()), 3) for k, v in sorted(by_tag.items())},
    })


# ---------------------------------------------------------------------------
def _menu_sample(world: Path, n: int, seed: int = 11) -> list[dict]:
    onto = O.load()
    parser = MenuParser(onto)
    lines, truth = _table(world, "menu_line"), _table(world, "truth_dish")
    rng = random.Random(seed)
    seen, pool = set(), {"unknown_dish": [], "unknown_term": []}
    for i in rng.sample(range(len(lines)), min(len(lines), 60_000)):
        p = parser.parse(lines[i]["line"])
        if p.status != "escalate" or p.key in seen:
            continue
        seen.add(p.key)
        pool[p.reason.split("+")[0]].append({
            "line": lines[i]["line"], "name": p.name, "description": p.description,
            "unresolved": list(p.unresolved), "reason": p.reason, "parser_mask": p.block_mask,
            "true_mask": truth[i]["true_mask"], "tags": truth[i]["tags"],
            "true_allergens": O.mask_to_allergens(truth[i]["true_mask"])})
    return pool["unknown_dish"][:n // 2] + pool["unknown_term"][:n - n // 2]


def _run_menu(llm: LLM, onto, model: str, items: list[dict], workers: int, regime: str | None = None,
              batch: int = 1) -> list[dict]:
    def one(it):
        return llm.menu(model, onto, it["name"], it["description"], it["unresolved"], regime)
    if batch <= 1:
        return llm.map(one, items, workers)

    def chunk(its):
        outs = llm.menu_batch(model, onto, [(it["name"], it["description"], it["unresolved"]) for it in its], regime)
        fixed = []
        for it, (r, ans) in zip(its, outs):
            if ans is None:                 # the batch lost this line: ask for it alone and pay for both
                r1, ans = one(it)
                r = dict(r1, prompt_tokens=r["prompt_tokens"] + r1["prompt_tokens"],
                         completion_tokens=r["completion_tokens"] + r1["completion_tokens"],
                         latency_ms=r["latency_ms"] + r1["latency_ms"], fallback=True)
            fixed.append((r, ans))
        return fixed
    chunks = [items[i:i + batch] for i in range(0, len(items), batch)]
    return [x for c in llm.map(chunk, chunks, max(2, workers // 2)) for x in c]


def _menu_metrics(model: str, items, outs) -> dict:
    tp = fn = fp = miss_lines = exact = answered = invalid = abstain = errors = meat_miss = 0
    # "listed": every ingredient of the dish is printed in the line, so a miss is a reading error.
    # "recipe": the line leaves ingredients out; the model has to know this kitchen's recipe.
    split = {"listed": [0, 0], "recipe": [0, 0]}
    lat, pin, pout = [], 0, 0
    examples = []
    for it, (r, ans) in zip(items, outs):
        pin += r["prompt_tokens"]; pout += r["completion_tokens"]
        if r["latency_ms"]:
            lat.append(r["latency_ms"])
        if r["error"]:
            errors += 1; continue
        if ans is None:
            invalid += 1; continue
        if not ans["confident"]:
            abstain += 1; continue
        answered += 1
        tm = it["true_mask"] & AM
        pm = (it["parser_mask"] | ans["mask"]) & AM
        tp += _bits(tm & pm); fn += _bits(tm & ~pm); fp += _bits(pm & ~tm)
        exact += tm == pm
        meat_miss += bool(it["true_mask"] & O.MEAT_BIT and not (it["parser_mask"] | ans["mask"]) & O.MEAT_BIT)
        kind = "recipe" if {"omitted_core", "name_only"} & set(it["tags"]) else "listed"
        split[kind][0] += 1
        split[kind][1] += bool(tm & ~pm)
        if tm & ~pm:
            miss_lines += 1
            if len(examples) < 5:
                examples.append({"line": it["line"][:160], "missed": O.mask_to_allergens(tm & ~pm)})
    n = len(items)
    cost = cost_usd(model, pin, pout)
    return {
        "n": n, "answered_share": round(answered / n, 4), "abstain_share": round(abstain / n, 4),
        "invalid_json_share": round(invalid / n, 4), "error_share": round(errors / n, 4),
        "allergen_recall": round(tp / max(1, tp + fn), 4), "allergen_precision": round(tp / max(1, tp + fp), 4),
        "lines_with_missed_allergen_share": round(miss_lines / max(1, answered), 4),
        "exact_allergen_set_share": round(exact / max(1, answered), 4),
        "missed_share_when_all_ingredients_listed": round(split["listed"][1] / max(1, split["listed"][0]), 4),
        "missed_share_when_recipe_knowledge_needed": round(split["recipe"][1] / max(1, split["recipe"][0]), 4),
        "answered_listed": split["listed"][0], "answered_recipe": split["recipe"][0],
        "meat_missed_share": round(meat_miss / max(1, answered), 4),
        "latency_ms_p50": _pct(lat, 0.5), "latency_ms_p95": _pct(lat, 0.95),
        "prompt_tokens_avg": round(pin / n, 1), "completion_tokens_avg": round(pout / n, 1),
        "usd_per_1000_lines": round(cost / n * 1000, 4) if cost is not None else None,
        "missed_examples": examples,
    }


def bench_menu(world: Path, models: list[str], n: int = 400, workers: int = 12, batch: int = 1) -> dict:
    onto, llm = O.load(), LLM()
    path = Path("bench_sets/menu_eval.jsonl")
    if path.exists():                      # the evaluation set is fixed once built
        items = [json.loads(x) for x in path.read_text().splitlines()]
    else:
        items = _menu_sample(world, n)
        path.parent.mkdir(exist_ok=True)
        path.write_text("\n".join(json.dumps(it, ensure_ascii=False) for it in items) + "\n")
    res = {"sample": len(items), "sample_tags": dict(Counter(t for it in items for t in it["tags"])), "models": {}}
    for m in models:
        outs = _run_menu(llm, onto, m, items, workers, batch=batch)
        res["models"][m] = _menu_metrics(m, items, outs)
        res["models"][m]["asked_again_alone_share"] = round(sum(bool(r.get("fallback")) for r, _ in outs) / len(items), 4)
        print(m, {k: v for k, v in res["models"][m].items() if k != "missed_examples"}, flush=True)
    res["lines_per_call"] = batch
    return _save("menu" if batch <= 1 else f"menu_batch{batch}", res)


# ---------------------------------------------------------------------------
PARAPHRASE_SYSTEM = """Rewrite the diner's message the way a real person would type it into a chat: casual, natural, possibly reordered, with small typos or slang allowed. Keep EVERY constraint exactly (cuisine, allergies and who has them, diet, budget number, distance number and unit, wanted food, ordering preference). Do not add or drop constraints. Return JSON: {"text": "..."}"""


def build_query_set(world: Path, n_template: int = 400, n_paraphrase: int = 150) -> list[dict]:
    path = Path("bench_sets/query_eval.jsonl")
    if path.exists():
        return [json.loads(x) for x in path.read_text().splitlines()]
    reqs = [r for r in _table(world, "request") if r["kind"] == "text"]
    items = [{"text": r["text"], "intent": json.loads(r["intent"]), "hard_slots": r["hard_slots"],
              "source": "template"} for r in reqs[:n_template]]
    llm = LLM()
    base = reqs[n_template:n_template + n_paraphrase]
    outs = llm.map(lambda r: llm.chat("gpt-5.4", PARAPHRASE_SYSTEM, r["text"], 300), base, 8)
    for r, o in zip(base, outs):
        try:
            text = json.loads(o["content"])["text"]
        except Exception:
            continue
        items.append({"text": text, "intent": json.loads(r["intent"]), "hard_slots": r["hard_slots"],
                      "source": "paraphrase", "original": r["text"]})
    path.parent.mkdir(exist_ok=True)
    path.write_text("\n".join(json.dumps(i, ensure_ascii=False) for i in items) + "\n")
    return items


def _intent_eq(a: dict, b: dict) -> dict:
    """Field-by-field comparison; numbers within 0.11 count as equal."""
    out = {}
    for f in ("cuisines", "exclude_cuisines", "exclude_allergens", "diets", "want"):
        out[f] = sorted(a.get(f) or []) == sorted(b.get(f) or [])
    for f in ("max_price", "radius_km"):
        x, y = a.get(f), b.get(f)
        out[f] = (x is None and y is None) or (x is not None and y is not None and abs(x - y) <= 0.11)
    out["sort"] = a.get("sort") == b.get("sort")
    return out


def _query_metrics(items, preds, lat=(), pin=0, pout=0, model=None) -> dict:
    fields, exact, missed_excl, n_ok, invalid = Counter(), 0, 0, 0, 0
    restr_tp = restr_fn = 0
    examples = []
    for it, pred in zip(items, preds):
        if pred is None:
            invalid += 1; continue
        n_ok += 1
        eq = _intent_eq(pred, it["intent"])
        for f, ok in eq.items():
            fields[f] += ok
        exact += all(eq.values())
        want_block = set(it["intent"]["exclude_allergens"]) | set(it["intent"]["diets"])
        got_block = set(pred["exclude_allergens"]) | set(pred["diets"])
        restr_tp += len(want_block & got_block); restr_fn += len(want_block - got_block)
        if want_block - got_block:
            missed_excl += 1
            if len(examples) < 5:
                examples.append({"text": it["text"], "missed": sorted(want_block - got_block)})
    n = len(items)
    out = {"n": n, "valid_share": round(n_ok / n, 4), "exact_intent_share": round(exact / max(1, n_ok), 4),
           "restriction_recall": round(restr_tp / max(1, restr_tp + restr_fn), 4),
           "requests_with_missed_restriction_share": round(missed_excl / max(1, n_ok), 4),
           "field_accuracy": {f: round(c / max(1, n_ok), 4) for f, c in sorted(fields.items())},
           "missed_examples": examples}
    if model:
        cost = cost_usd(model, pin, pout)
        out.update({"latency_ms_p50": _pct(lat, 0.5), "latency_ms_p95": _pct(lat, 0.95),
                    "prompt_tokens_avg": round(pin / n, 1), "completion_tokens_avg": round(pout / n, 1),
                    "usd_per_1000_requests": round(cost / n * 1000, 4) if cost is not None else None})
    return out


def bench_query(world: Path, models: list[str], workers: int = 12) -> dict:
    onto, llm = O.load(), LLM()
    items = build_query_set(world)
    qp = QueryParser(onto)
    parsed = [qp.parse(it["text"]) for it in items]
    res = {"n": len(items), "by_source": dict(Counter(i["source"] for i in items)), "rule_parser": {}, "models": {}}
    for src in ("template", "paraphrase", "all"):
        idx = [i for i, it in enumerate(items) if src == "all" or it["source"] == src]
        ridx = [i for i in idx if parsed[i].status == "resolved"]
        res["rule_parser"][src] = {
            "resolved_share": round(len(ridx) / max(1, len(idx)), 4),
            "on_resolved": _query_metrics([items[i] for i in ridx], [parsed[i].intent for i in ridx])}
    system = query_system_prompt(onto)
    esc = [i for i, p in enumerate(parsed) if p.status == "escalate"]
    for m in models:
        outs = llm.map(lambda it: llm.chat(m, system, it["text"], 300), items, workers)
        preds = [read_query_answer(onto, o["content"]) if not o["error"] else None for o in outs]
        lat = [o["latency_ms"] for o in outs if o["latency_ms"]]
        pin, pout = sum(o["prompt_tokens"] for o in outs), sum(o["completion_tokens"] for o in outs)
        hybrid = [parsed[i].intent if parsed[i].status == "resolved" else preds[i] for i in range(len(items))]
        res["models"][m] = {
            "all_requests": _query_metrics(items, preds, lat, pin, pout, m),
            "escalated_only": _query_metrics([items[i] for i in esc], [preds[i] for i in esc]),
            "paraphrases_only": _query_metrics([it for it in items if it["source"] == "paraphrase"],
                                               [p for it, p in zip(items, preds) if it["source"] == "paraphrase"]),
            "hybrid_rules_then_model": _query_metrics(items, hybrid)}
        a = res["models"][m]
        print(m, "exact", a["all_requests"]["exact_intent_share"], "restr_recall",
              a["all_requests"]["restriction_recall"], "hybrid", a["hybrid_rules_then_model"]["exact_intent_share"],
              "p50", a["all_requests"]["latency_ms_p50"], flush=True)
    return _save("query", res)


# ---------------------------------------------------------------------------
def bench_e2e(world: Path, models: list[str], metro: str = "Charleston", learn_metro: str = "Honolulu",
              workers: int = 16) -> dict:
    rest_all = _table(world, "restaurant")
    rest = [r for r in rest_all if r["metro"] == metro]
    rids = {r["id"] for r in rest}
    lines = [l for l in _table(world, "menu_line") if l["restaurant_id"] in rids]
    truth = {t["dish_id"]: t for t in _table(world, "truth_dish")}
    users = [u for u in _table(world, "user") if u["metro"] == metro]
    uids = {u["id"]: u for u in users}
    # history as the system really gets it: statement lines resolved to restaurants, plus reservations
    resolver = MerchantResolver(rest_all)
    hist, hold, seen_visit = {}, {}, set()
    for r in _table(world, "reservation"):
        if r["user_id"] in uids:
            seen_visit.add((r["user_id"], r["day"], r["hour"]))
    holdout_tx, holdout_rs = set(), set()
    for v in _table(world, "truth_visit"):
        if v["user_id"] in uids and v["split"] == "holdout":
            hold.setdefault(v["user_id"], set()).add(v["restaurant_id"])
            holdout_tx.add(v["transaction_id"]); holdout_rs.add(v["reservation_id"])
    for r in _table(world, "reservation"):
        if r["user_id"] in uids and r["id"] not in holdout_rs:
            hist.setdefault(r["user_id"], []).append(r["restaurant_id"])
    for t in _table(world, "transaction"):
        u = uids.get(t["user_id"])
        if u is None or t["id"] in holdout_tx or (t["user_id"], t["day"], t["hour"]) in seen_visit:
            continue                                   # a reserved visit is already counted once
        got = resolver.resolve(t["descriptor"], (u["lat"], u["lon"]))
        if got.status in ("restaurant", "chain") and got.restaurant_id in rids:
            hist.setdefault(t["user_id"], []).append(got.restaurant_id)
    hours_truth = {r["restaurant_id"]: r["week"] for r in _table(world, "truth_hours") if r["restaurant_id"] in rids}
    rating = {r["id"]: r["rating"] for r in rest}
    rows = [(l["dish_id"], l["restaurant_id"], l["line"]) for l in lines]
    res = {"metro": metro, "restaurants": len(rest), "dishes": len(rows), "users": len(users), "variants": {}}

    def evaluate(name: str, facts: list[DishFact], stats=None, llm_calls=0, strict=True, strict_diets=False):
        onto = O.load()
        index = Index(onto, rest, facts)
        unsafe = unsafe_allergy = shown = n_req = empty = hits = hit_base = n_hold = 0
        no_confirmed = confirmed = asks = 0
        lat = []
        fact_by = {f.dish_id: f for f in facts}
        kept = possible = 0
        for u in users:
            block, allergy = u["block_mask"], O.allergens_to_mask(u["allergens"])
            prof = index.profile(block, hist.get(u["id"], []), allergy)
            q = Request(u["lat"], u["lon"], 6.0, 0, k=10, strict=strict, strict_diets=strict_diets)
            t0 = time.perf_counter()
            recs = index.recommend(prof, q)
            lat.append((time.perf_counter() - t0) * 1000)
            if block:
                n_req += 1
                empty += not recs
                n_conf = sum(r.get("evidence", "confirmed") == "confirmed" for r in recs)
                confirmed += n_conf; asks += len(recs) - n_conf; no_confirmed += n_conf == 0
                for r in recs:
                    for d in r["dishes"]:
                        shown += 1
                        unsafe += bool(truth[d]["true_mask"] & block)
                        unsafe_allergy += bool(truth[d]["true_mask"] & allergy)
            if u["id"] in hold:
                target = hold[u["id"]]
                n_hold += 1
                hits += bool(target & {r["restaurant_id"] for r in recs})
                base = index.recommend(Profile(block_mask=block, allergy_mask=allergy),
                                       Request(u["lat"], u["lon"], 6.0, 0, k=10, strict=strict, strict_diets=strict_diets))
                hit_base += bool(target & {r["restaurant_id"] for r in base})
        # choice kept: of the dishes that are truly safe for a restricted user, how many stay visible
        for u in users[:400]:
            block = u["block_mask"]
            if not block:
                continue
            for d, _, _ in rows:
                if not truth[d]["true_mask"] & block:
                    possible += 1
                    kept += visible_to(fact_by[d], block, strict, O.allergens_to_mask(u["allergens"]))
        # timed requests: Friday 19:30 for two (day 0 is a Monday), walk-in allowed vs must be bookable
        timed = {}
        for book in (False, True):
            avail = SimulatedAvailability(7, rating)
            index.availability = avail
            closed = n_t = empty_t = returned = bookable = 0
            tlat = []
            for u in users:
                prof = index.profile(u["block_mask"], hist.get(u["id"], []), O.allergens_to_mask(u["allergens"]))
                t0 = time.perf_counter()
                recs = index.recommend(prof, Request(u["lat"], u["lon"], 6.0, day=4, slot=39, party=2, book=book,
                                                     strict=strict, strict_diets=strict_diets))
                tlat.append((time.perf_counter() - t0) * 1000)
                n_t += 1; empty_t += not recs; returned += len(recs)
                for r in recs:
                    closed += not hours_truth[r["restaurant_id"]][4] >> 39 & 1
                    bookable += r["bookable"]
            timed["must_be_bookable" if book else "walk_in_allowed"] = {
                "requests": n_t, "restaurants_returned_avg": round(returned / max(1, n_t), 2),
                "bookable_share_of_returned": round(bookable / max(1, returned), 4),
                "closed_restaurants_returned": closed, "empty_result_share": round(empty_t / max(1, n_t), 4),
                "availability_calls_per_request": round(avail.calls / max(1, n_t), 2),
                "latency_ms_p50": _pct(tlat, 0.5), "latency_ms_p99": _pct(tlat, 0.99)}
        index.availability = None
        out = {
            "friday_1930_for_two": timed,
            "restricted_requests": n_req, "dishes_shown_to_restricted_users": shown,
            "unsafe_dishes_shown": unsafe, "of_which_allergen": unsafe_allergy, "unsafe_share": round(unsafe / max(1, shown), 6),
            "empty_result_share": round(empty / max(1, n_req), 4),
            "no_confirmed_restaurant_share": round(no_confirmed / max(1, n_req), 4),
            "confirmed_restaurants_avg": round(confirmed / max(1, n_req), 2),
            "ask_restaurant_entries_avg": round(asks / max(1, n_req), 2),
            "safe_choice_kept_share": round(kept / max(1, possible), 4),
            "hit_at_10_holdout": round(hits / max(1, n_hold), 4),
            "hit_at_10_no_history_baseline": round(hit_base / max(1, n_hold), 4),
            "latency_ms_p50": _pct(lat, 0.5), "latency_ms_p95": _pct(lat, 0.95), "latency_ms_p99": _pct(lat, 0.99),
            "dish_source_share": {k: round(v / len(facts), 4) for k, v in sorted(Counter(f.source for f in facts).items())},
            "dish_evidence_share": {k: round(v / len(facts), 4) for k, v in sorted(Counter(f.evidence for f in facts).items())},
            "llm_calls": llm_calls,
        }
        res["variants"][name] = out
        print(name, out, flush=True)

    oracle = [DishFact(d, r, "", "", truth[d]["price"], tuple(truth[d]["ingredients"]), truth[d]["true_mask"],
                       "truth", False, "truth") for d, r, _ in rows]
    evaluate("oracle_ground_truth", oracle)
    # the synthetic metros are in the US: a declaration vouches for the US allergen list only.
    # Default (strict): a diner with an allergy sees only declared or ingredient-listed dishes.
    # "trust_inferred" is the earlier behaviour: every non-unknown fact is shown.
    regime = "US"
    res["regime"] = regime
    facts, st = Ingestor(O.load(), default_regime=regime).run(rows)
    res["unique_lines"] = st.unique_lines
    evaluate("parser_only", facts)
    evaluate("parser_only_trust_inferred", facts, strict=False)

    llm = LLM()
    learn = {}
    for m in models:
        onto = O.load()
        resolver = menu_resolver(llm, onto, m, workers)
        ing = Ingestor(onto, resolver, default_regime=regime)
        facts, st = ing.run(rows)
        res.setdefault("model_stage", {})[m] = dict(resolver.stats, usd=cost_usd(m, resolver.stats["prompt_tokens"], resolver.stats["completion_tokens"]))
        print("model stage", m, res["model_stage"][m], flush=True)
        evaluate(f"parser+{m}", facts, llm_calls=st.llm_requests)
        evaluate(f"parser+{m}_trust_inferred", facts, llm_calls=st.llm_requests, strict=False)
        evaluate(f"parser+{m}_strict_diets", facts, llm_calls=st.llm_requests, strict_diets=True)
        # learning loop: promote what this model taught us, then look at a metro it has never seen
        other = {r["id"] for r in rest_all if r["metro"] == learn_metro}
        orows = [(l["dish_id"], l["restaurant_id"], l["line"]) for l in _table(world, "menu_line")
                 if l["restaurant_id"] in other]

        def measure(ingestor):
            ingestor.memo.clear()
            esc = miss = n_res = 0
            for d, _, line in orows:
                p = ingestor.parse(line)
                if p.status == "escalate":
                    esc += 1
                else:
                    n_res += 1
                    miss += bool(truth[d]["true_mask"] & AM & ~p.block_mask)
            return {"escalated_share": round(esc / len(orows), 4), "resolved_lines_with_missed_allergen": miss,
                    "resolved_lines": n_res}
        before = measure(ing)
        promoted = ing.promote()
        learn[m] = {"metro": learn_metro, "lines": len(orows), "promoted": promoted,
                    "before": before, "after": measure(ing)}
        print("learning", m, learn[m], flush=True)
    res["learning_loop"] = learn
    res["world"] = world.name
    return _save("e2e" if world.name == "real_world" else f"e2e_{world.name}", res)


# ---------------------------------------------------------------------------
def bench_hours(world: Path) -> dict:
    rest = _table(world, "restaurant")
    truth = {r["restaurant_id"]: r["week"] for r in _table(world, "truth_hours")}
    parsed = wrong = 0
    refused = []
    t0 = time.perf_counter()
    for r in rest:
        w = parse_hours(r["hours_text"])
        if w is None:
            if len(refused) < 6 and r["hours_text"] not in refused:
                refused.append(r["hours_text"])
        else:
            parsed += 1
            wrong += w != truth[r["id"]]
    dt = time.perf_counter() - t0
    return _save("hours", {
        "restaurants": len(rest), "parsed_share": round(parsed / len(rest), 4),
        "parsed_but_wrong": wrong, "refused_share": round(1 - parsed / len(rest), 4),
        "on_platform_share": round(sum(bool(r["on_platform"]) for r in rest) / len(rest), 4),
        "microseconds_per_restaurant": round(dt / len(rest) * 1e6, 1), "refused_examples": refused})


# ---------------------------------------------------------------------------
def bench_merchant(world: Path) -> dict:
    rest = _table(world, "restaurant")
    by_id = {r["id"]: r for r in rest}
    users = {u["id"]: u for u in _table(world, "user")}
    truth = {v["transaction_id"]: v["restaurant_id"] for v in _table(world, "truth_visit") if v["transaction_id"] >= 0}
    resolver = MerchantResolver(rest)
    tx = _table(world, "transaction")
    rng = random.Random(5)
    sample = rng.sample(tx, min(len(tx), 100_000))
    status, right, right_chain, wrong = Counter(), 0, 0, 0
    examples = {"ambiguous": [], "unknown": [], "wrong": []}
    t0 = time.perf_counter()
    for t in sample:
        u = users[t["user_id"]]
        got = resolver.resolve(t["descriptor"], (u["lat"], u["lon"]))
        status[got.status] += 1
        true = by_id[truth[t["id"]]]
        if got.status in ("restaurant", "chain"):
            if got.restaurant_id == true["id"]:
                right += 1
            elif got.chain_id >= 0 and got.chain_id == true["chain_id"]:
                right_chain += 1
            else:
                wrong += 1
                if len(examples["wrong"]) < 5:
                    examples["wrong"].append([t["descriptor"], true["name"], by_id[got.restaurant_id]["name"]])
        elif len(examples[got.status]) < 5:
            examples[got.status].append([t["descriptor"], true["name"]])
    dt = time.perf_counter() - t0
    n = len(sample)
    used = right + right_chain + wrong
    return _save("merchant", {
        "transactions": n, "status_share": {k: round(v / n, 4) for k, v in sorted(status.items())},
        "used_share": round(used / n, 4),
        "used_exact_restaurant_share": round(right / max(1, used), 4),
        "used_right_chain_other_branch_share": round(right_chain / max(1, used), 4),
        "used_wrong_share": round(wrong / max(1, used), 6),
        "microseconds_per_line": round(dt / n * 1e6, 1), "examples": examples})


# ---------------------------------------------------------------------------
def bench_delta(world: Path) -> dict:
    onto = O.load()
    ing = Ingestor(onto)
    lines = _table(world, "menu_line")
    known = set()
    for l in lines:
        known.add(ing.parse(l["line"]).key)
    delta = _table(world, "menu_delta")
    ops, new_keys, esc = Counter(), set(), 0
    for d in delta:
        ops[d["op"]] += 1
        if d["op"] == "remove":
            continue
        p = ing.parse(d["line"])
        if p.key not in known and p.key not in new_keys:
            new_keys.add(p.key)
            esc += p.status == "escalate"
    n_rest = len({l["restaurant_id"] for l in lines})
    return _save("delta", {
        "restaurants": n_rest, "restaurants_changed": len({d["restaurant_id"] for d in delta}),
        "change_ops": dict(ops), "lines_changed": len(delta),
        "lines_needing_parse": len(new_keys), "lines_needing_llm": esc,
        "llm_calls_per_changed_line": round(esc / max(1, len(delta)), 4)})


# ---------------------------------------------------------------------------
def bench_real(models: list[str], workers: int = 12) -> dict:
    onto, llm = O.load(), LLM()
    parser = MenuParser(onto)
    items = []
    for f in sorted(Path("seeds/real_menus").glob("*.json")):
        j = json.loads(f.read_text())
        for it in j["items"]:
            p = parser.parse_parts(it["name"], it.get("description") or "")
            items.append({"restaurant": j["name"], "cuisine": j["cuisine"], "name": it["name"],
                          "description": it.get("description") or "", "unresolved": list(p.unresolved),
                          "status": p.status, "reason": p.reason, "parser_mask": p.block_mask,
                          "true_mask": 0, "line": it["name"], "tags": []})
    res = {"items": len(items), "restaurants": len({i["restaurant"] for i in items}),
           "parser_resolved_share": round(sum(i["status"] == "resolved" for i in items) / len(items), 4),
           "parser_reasons": dict(Counter(i["reason"] or "resolved" for i in items)), "models": {}}
    masks = {}
    for m in models:
        outs = _run_menu(llm, onto, m, items, workers)
        masks[m] = [(a["mask"] & AM) if a and a["confident"] else None for _, a in outs]
        lat = [r["latency_ms"] for r, _ in outs if r["latency_ms"]]
        res["models"][m] = {
            "answered_share": round(sum(x is not None for x in masks[m]) / len(items), 4),
            "invalid_or_error_share": round(sum(a is None for _, a in outs) / len(items), 4),
            "allergens_per_item_avg": round(statistics.mean(_bits(x) for x in masks[m] if x is not None), 2),
            "latency_ms_p50": _pct(lat, 0.5)}
    # silver reference: an allergen counts when at least two models flag it
    if len(models) >= 3:
        for m in models:
            tp = fn = fp = n = 0
            for i in range(len(items)):
                votes = [masks[x][i] for x in models if masks[x][i] is not None]
                if masks[m][i] is None or len(votes) < 2:
                    continue
                ref = 0
                for b in range(14):
                    if sum(bool(v >> b & 1) for v in votes) >= 2:
                        ref |= 1 << b
                n += 1
                tp += _bits(ref & masks[m][i]); fn += _bits(ref & ~masks[m][i]); fp += _bits(masks[m][i] & ~ref)
            res["models"][m].update({"vs_majority_recall": round(tp / max(1, tp + fn), 4),
                                     "vs_majority_precision": round(tp / max(1, tp + fp), 4), "compared_items": n})
    for m in models:
        print(m, res["models"][m], flush=True)
    return _save("real_menus", res)


# ---------------------------------------------------------------------------
def bench_gold(models: list[str], workers: int = 12, pattern: str = "seeds/chain_allergens/*.json",
               out: str = "gold", by_language: bool = False, batch: int = 1) -> dict:
    """Real chain allergen tables: the restaurant's own declaration is the truth.

    Only allergens the chain's table has a column for are scored. A "may contain" mark is not
    required from the system and is not counted as an error when flagged. With by_language the
    result is split by the file's ``language`` and Japanese files use the JP regime (buckwheat).
    """
    if by_language:
        res = {}
        langs = sorted({json.loads(f.read_text()).get("language", "en") for f in Path().glob(pattern)})
        for lang in langs:
            res[lang] = _gold(models, workers, pattern, lang, batch)
        return _save(out, res)
    return _save(out if batch <= 1 else f"{out}_batch{batch}", _gold(models, workers, pattern, None, batch))


def _gold(models, workers, pattern, lang, batch=1) -> dict:
    jp = lang == "ja"
    onto, llm = O.load(overlays=("jp",) if jp else ()), LLM()
    regime = "JP" if jp else None
    parser = MenuParser(onto)
    AMX = O.ALL_ALLERGEN_MASK
    items = []
    for f in sorted(Path().glob(pattern)):
        j = json.loads(f.read_text())
        if lang and j.get("language", "en") != lang:
            continue
        covered = O.allergens_to_mask(j["covered"])
        for it in j["items"]:
            p = parser.parse_parts(it["name"], it.get("description") or "")
            items.append({"chain": j["chain"], "country": j["country"], "name": it["name"],
                          "description": it.get("description") or "", "unresolved": list(p.unresolved),
                          "status": p.status, "parser_mask": p.block_mask & AMX, "covered": covered,
                          "true_mask": O.allergens_to_mask(it["contains"]) & covered,
                          "may_mask": O.allergens_to_mask(it.get("may_contain") or []) & covered})

    def score(pairs):
        """pairs: (item, predicted mask or None)"""
        tp = fn = fp = miss = n = 0
        per = {a: [0, 0] for a in O.ALLERGENS}
        for it, pm in pairs:
            if pm is None:
                continue
            n += 1
            pm &= it["covered"]
            tm = it["true_mask"]
            tp += _bits(tm & pm); fn += _bits(tm & ~pm); fp += _bits(pm & ~tm & ~it["may_mask"])
            miss += bool(tm & ~pm)
            for a in O.ALLERGENS:
                if tm & O.BIT[a]:
                    per[a][0] += 1
                    per[a][1] += bool(pm & O.BIT[a])
        for a in O.REGIONAL_ALLERGENS:
            t = [(it, pm) for it, pm in pairs if pm is not None and it["true_mask"] & O.BIT[a]]
            per[a] = [len(t), sum(bool(pm & O.BIT[a]) for _, pm in t)]
        return {"scored_items": n, "allergen_recall": round(tp / max(1, tp + fn), 4),
                "allergen_precision": round(tp / max(1, tp + fp), 4),
                "items_with_missed_allergen_share": round(miss / max(1, n), 4),
                "recall_by_allergen": {a: round(h / t, 3) for a, (t, h) in per.items() if t >= 10}}

    resolved = [it for it in items if it["status"] == "resolved"]
    res = {"items": len(items), "chains": len({i["chain"] for i in items}),
           "items_with_description": sum(bool(i["description"]) for i in items),
           "parser_resolved_share": round(len(resolved) / len(items), 4),
           "parser_on_resolved": score([(it, it["parser_mask"]) for it in resolved]), "models": {}}
    for m in models:
        outs = _run_menu(llm, onto, m, [dict(it, line=it["name"], tags=[]) for it in items], workers, regime, batch)
        pairs = [(it, (it["parser_mask"] | a["mask"]) & AMX if a and a["confident"] else None)
                 for it, (_, a) in zip(items, outs)]
        lat = [r["latency_ms"] for r, _ in outs if r["latency_ms"]]
        pin = sum(r["prompt_tokens"] for r, _ in outs); pout = sum(r["completion_tokens"] for r, _ in outs)
        cost = cost_usd(m, pin, pout)
        res["models"][m] = dict(score(pairs),
                                answered_share=round(sum(pm is not None for _, pm in pairs) / len(items), 4),
                                with_description=score([p for p in pairs if p[0]["description"]]),
                                name_only=score([p for p in pairs if not p[0]["description"]]),
                                latency_ms_p50=_pct(lat, 0.5),
                                usd_per_1000_lines=round(cost / len(items) * 1000, 4) if cost is not None else None)
        print(lang or "", m, {k: v for k, v in res["models"][m].items() if k not in ("recall_by_allergen", "with_description", "name_only")}, flush=True)
    return res
