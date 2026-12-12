"""Independent recomputation of everything reported in results/drift.json from the per-cycle rows."""
import json, sys
d = json.load(open(sys.argv[1])); W = d["objective_weights"]; bad = []
def chk(ok, *msg):
    if not ok: bad.append(" ".join(map(str, msg)))
AGES = [1, 2, 4, 8, None]
TOT = {"dishes_shown": "dishes_shown", "wrong_dishes": "wrong_dishes", "dishes_no_longer_on_the_menu": "dishes_no_longer_on_the_menu",
       "allergen_dishes": "allergen_dishes", "allergen_dishes_after_a_recipe_change_not_yet_crawled": "of_which_after_a_recipe_change_not_yet_crawled",
       "allergen_dishes_backed_by_inference_only": "of_which_backed_by_inference_only",
       "allergen_dishes_allergy_not_understood_from_the_request": "of_which_allergy_not_understood_from_the_request",
       "diet_violating_dishes": "diet_violating_dishes", "closed_restaurants_listed": "closed_restaurants_listed"}
for r in d["runs"]:
    s = r["seed"]; P = r["policies"]; ref = P["informed"]["cycles"]; T = len(ref); B = r["crawl_budget_per_cycle"]
    chk(len(r["events"]) == T, s, "events length")
    for n, p in P.items():
        c = p["cycles"]; tag = f"seed {s} {n}"
        chk(len(c) == T, tag, "cycles")
        for t, x in enumerate(c):
            j = sum(W[k] * x[k] for k in W)
            chk(abs(j - x["objective"]) < 2e-4, tag, t, "objective", j, x["objective"])
            chk(x["requests"] == ref[t]["requests"] == r["events"][t]["requests"] - r["events"][t]["requests_not_read"] or x["requests"] == r["events"][t]["requests"], tag, t, "requests", x["requests"], r["events"][t]["requests"])
            chk(x["allergen_dishes"] == x["of_which_after_a_recipe_change_not_yet_crawled"] + x["of_which_backed_by_inference_only"] + x["of_which_allergy_not_understood_from_the_request"], tag, t, "allergen split")
            chk(x["wrong_dishes"] <= x["dishes_shown"] and x["dishes_no_longer_on_the_menu"] <= x["wrong_dishes"], tag, t, "wrong counts")
            chk(0 <= x["dish_value"] <= 1 and 0 <= x["suitable_found"] <= 1 and 0 <= x["later_visit_in_list"] <= 1, tag, t, "ranges")
            cr = x["crawl"]
            chk((t == 0) == (not cr), tag, t, "crawl presence")
            if cr:
                tot = sum(u["crawled"] for u in cr.values())
                if n != "unlimited": chk(tot <= B, tag, t, "budget", tot, B)
                for k, u in cr.items():
                    chk(u["crawls_that_found_a_change"] <= u["crawled"] <= u["sources"], tag, t, k, "crawl counts", u)
            cfg = x["config"]
            if "crawl" in cfg:
                sh = cfg["crawl"]; chk(abs(sum(sh.values()) - 1) < 2e-3 and min(sh.values()) >= 0.02, tag, t, "shares", sh)
                if t and "crawl" in c[t-1]["config"]:
                    for k in sh:
                        q = sh[k] / c[t-1]["config"]["crawl"][k]; chk(0.3 < q < 3.2, tag, t, k, "share step", q)
            if not x["config"]["show_inferred"]: chk(x["of_which_backed_by_inference_only"] == 0, tag, t, "inferred shown with unit off")
            if x["config"]["max_menu_age"] == 1 and t > 1: pass
        if n in ("frozen",): chk(all(x["config"] == c[0]["config"] for x in c), tag, "frozen changed")
        if n not in ("frozen", "informed", "unlimited"):
            hit = [x["cycle"] for x in c if x["of_which_backed_by_inference_only"]]
            if hit: chk(all(x["config"]["show_inferred"] == 0 for x in c if x["cycle"] > hit[0]), tag, "show_inferred back after incident")
            for t, x in enumerate(c):     # hold after a stale allergen dish
                if x["of_which_after_a_recipe_change_not_yet_crawled"]:
                    cap = max(0, AGES.index(x["config"]["max_menu_age"]) - 1)
                    for y in c[t+1:t+6]:
                        chk(AGES.index(y["config"]["max_menu_age"]) <= cap or any(z["of_which_after_a_recipe_change_not_yet_crawled"] for z in c[t+1:y["cycle"]]) , tag, t, "hold broken at", y["cycle"], y["config"]["max_menu_age"])
        m = sum(x["objective"] for x in c) / T
        chk(abs(m - p["mean_objective"]) < 2e-4, tag, "mean objective", m, p["mean_objective"])
        sf = sum(ref[t]["objective"] - c[t]["objective"] for t in range(T))
        chk(abs(sf - p["cumulative_shortfall"]) < 2e-3, tag, "shortfall", sf, p["cumulative_shortfall"])
        for k in W: chk(abs(sum(x[k] for x in c) / T - p["mean"][k]) < 2e-4, tag, "mean", k)
        for k, ck in TOT.items(): chk(sum(x[ck] for x in c) == p[k], tag, "total", k, sum(x[ck] for x in c), p[k])
        chk(p["cycles_with_an_allergen_dish"] == sum(1 for x in c if x["allergen_dishes"]), tag, "allergen cycles")
    u = P["unlimited"]; chk(u["dishes_no_longer_on_the_menu"] == 0 and u["closed_restaurants_listed"] == 0 and u["allergen_dishes_after_a_recipe_change_not_yet_crawled"] == 0, s, "unlimited not fresh")
    start = [P[n]["cycles"][0]["objective"] for n in P if n not in ("informed", "unlimited")]
    chk(len(set(start)) == 1, s, "policies differ at cycle 0", start)
    sch = r["schedule"]; ev = r["events"]
    w0, wl = sch["seasonal_menu_wave"]
    inw = sum(e["overhauls"] for e in ev[w0:w0+wl]) ; out = sum(e["overhauls"] for t, e in enumerate(ev) if not (w0 <= t < w0+wl) and t != sch["chain_relaunch"])
    chk(inw > 0 and out == 0, s, "overhauls in/out of wave", inw, out)
    chk(ev[sch["chain_relaunch"]]["overhauls"] > 0, s, "no relaunch overhauls")
    em = [e["embedding_model"] for e in ev]; k = sch["embedding_model_replaced"]
    chk(len(set(em[:k])) == 1 and len(set(em[k:])) == 1 and em[0] != em[-1], s, "embedding switch", em[k-1], em[k])
    b0, bl = sch["opening_burst"]; chk(sum(e.get("opened", 0) for e in ev[b0:b0+bl]) > sum(e.get("opened", 0) for e in ev) * 0.3, s, "opening burst")
    chk(all(e["requests_not_read"] == 0 for e in ev), s, "unread requests")
    tx = [e["text_requests"] / e["requests"] for e in ev]; chk(sum(tx[:5]) / 5 < sum(tx[-5:]) / 5, s, "text share not rising", tx[0], tx[-1])
    chk(r["ingest"]["of_which_at_the_start"] == 52291 and r["restaurants"] == 1786 and r["menu_sources"] == 1586 and B == 143, s, "inputs (Charleston, world real_world_v2)", r["ingest"], r["restaurants"], r["menu_sources"], B)
    for x in P["informed"]["cycles"][1:]:      # the informed reference misses a change only when the budget binds
        sb = sum(u["_stale_before"] for u in x["crawl"].values())
        if sb <= B: chk(x["dishes_no_longer_on_the_menu"] == 0 and x["closed_restaurants_listed"] == 0, s, x["cycle"], "informed stale though budget free", sb)
        else: chk(sum(u["crawled"] for u in x["crawl"].values()) == B, s, x["cycle"], "informed left budget unused")
    haz = d["parameters"]["menu_event_per_cycle"]; quiet = [t for t in range(1, T) if not (w0 <= t < w0 + wl) and t != sch["chain_relaunch"]]
    fr = P["frozen"]["cycles"]
    for k in haz:
        got = sum(ev[t]["menu_events"][k] for t in quiet); exp = sum(fr[t]["crawl"][k]["sources"] * haz[k] for t in quiet)
        chk(abs(got - exp) < 3 * exp ** 0.5 + 0.06 * exp, s, "event rate", k, got, round(exp, 1))
        print("   ", k, "menu events outside waves", got, "expected about", round(exp, 1), end=";")
    wv = sum(ev[t]["menu_events"]["tier3"] + ev[t]["menu_events"]["tier4"] for t in range(w0, w0 + wl)); ex = sum((fr[t]["crawl"]["tier3"]["sources"] * haz["tier3"] + fr[t]["crawl"]["tier4"]["sources"] * haz["tier4"]) * d["parameters"]["wave_factor"] for t in range(w0, w0 + wl))
    chk(0.8 < wv / ex < 1.2, s, "wave rate", wv, ex)
    print("seed", s, "schedule", sch, "| lines changed", sum(e["lines_changed"] for e in ev), "opened", sum(e.get("opened", 0) for e in ev), "closed", sum(e.get("closed", 0) for e in ev), "diners", ev[0]["diners"], "->", ev[-1]["diners"], "text share %.2f -> %.2f" % (tx[0], tx[-1]))
print("runs", len(d["runs"]), "| problems:", len(bad)); print("\n".join(bad[:40]))
