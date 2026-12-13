"""Independent recomputation of what results/levers.json reports, from its per-cycle rows.
Usage: python scripts/verify_levers.py results/levers.json [results/drift.json]"""
import json, sys
d = json.load(open(sys.argv[1])); W = d["objective_weights"]; bad = []
drift = json.load(open(sys.argv[2])) if len(sys.argv) > 2 else None
STEP = 0.15
def chk(ok, *msg):
    if not ok: bad.append(" ".join(map(str, msg)))
for r in d["runs"]:
    s = r["seed"]; rank, sv = r.get("rank"), r.get("serve")
    nreq = sum(v["requests"] for v in r["traffic"].values())
    chk(all(v["rules_gave_up"] <= v["in_free_text"] <= v["requests"] for v in r["traffic"].values()), s, "traffic counts")
    if rank:
        fz = rank["frozen"]["cycles"]; T = len(fz)
        chk(sum(c["requests"] for c in fz) == nreq, s, "requests against traffic")
        for n, p in rank.items():
            c = p["cycles"]; tag = f"seed {s} rank {n}"
            chk(len(c) == T, tag, "cycles")
            for t, x in enumerate(c):
                chk(abs(sum(W[k] * x[k] for k in W) - x["objective"]) < 2e-4, tag, t, "objective")
                chk(x["requests"] == fz[t]["requests"] == sum(g["requests"] for g in x["segments"].values()), tag, t, "requests")
                for g, sh in x["shares"].items():
                    chk(abs(sum(sh.values()) - 1) < 2e-3 and min(sh.values()) >= -1e-9 and max(sh.values()) <= 1 + 1e-9, tag, t, g, "shares", sh)
                    if t and ("follow" in n or "agent" in n):
                        chk(max(abs(sh[k] - c[t - 1]["shares"][g][k]) for k in sh) <= STEP + 2e-3, tag, t, g, "step")
                if n == "frozen": chk(x["shares"] == fz[0]["shares"], tag, t, "frozen moved")
            chk(abs(sum(x["objective"] for x in c) / T - p["mean_objective"]) < 2e-4, tag, "mean objective")
            for g, v in p["segments"].items():
                hit = sum(x["segments"][g]["_later"][0] for x in c); m = sum(x["segments"][g]["_later"][1] for x in c)
                chk(m == v["requests_with_a_later_visit"] and abs(hit / max(1, m) - v["later_visit_in_list"]) < 1e-4, tag, g, "later")
                chk(v["requests"] == r["traffic"][g]["requests"], tag, g, "segment requests")
                chk(m == rank["frozen"]["segments"][g]["requests_with_a_later_visit"], tag, g, "same requests for every policy")
            chk(p["allergen_dishes"] <= rank["frozen"]["allergen_dishes"] + 10, tag, "shares changed safety", p["allergen_dishes"])   # stale recipes only; which ones depends on the list
        chk(rank["frozen"]["segments"]["low_signal"]["against_frozen_won_lost"] == [0, 0], s, "frozen against itself")
        if drift:
            ref = next((x for x in drift["runs"] if x["seed"] == s), None)
            if ref and len(ref["policies"]["frozen"]["cycles"]) == T:
                a = [x["objective"] for x in ref["policies"]["frozen"]["cycles"]]; b = [x["objective"] for x in fz]
                chk(max(abs(x - y) for x, y in zip(a, b)) < 2e-3, s, "frozen differs from drift.json", max(abs(x - y) for x, y in zip(a, b)))
                chk([x["requests"] for x in ref["policies"]["frozen"]["cycles"]] == [x["requests"] for x in fz], s, "requests differ from drift.json")
    if sv:
        fr = {(f["background_crawl"], *f["treatments"].values()): f for f in sv["frontier"]}
        chk(len(fr) == 192, s, "frontier size", len(fr))
        today = fr[1.0, 2, 2, 2]; chk(today == sv["today"], s, "today")
        if rank: chk(today["mean_objective"] == rank["frozen"]["mean_objective"], s, "today against frozen ranking", today["mean_objective"], rank["frozen"]["mean_objective"])
        for (b, *lv), f in fr.items():
            for i in range(3):                                  # a dearer treatment never costs less
                if lv[i] < 3:
                    up = list(lv); up[i] += 1
                    chk(fr[(b, *up)]["mean_spend_usd"] >= f["mean_spend_usd"] - 1e-9, s, "cost order", b, lv)
            if b < 1.0 and 3 not in lv: chk(fr[(1.0, *lv)]["mean_spend_usd"] > f["mean_spend_usd"], s, "crawl cost order", b, lv)
            chk(f["allergen_dishes"] <= today["allergen_dishes"] + 25, s, "allergen dishes", b, lv, f["allergen_dishes"])
        chk(fr[1.0, 3, 3, 3]["dishes_no_longer_on_the_menu"] <= 0.05 * today["dishes_no_longer_on_the_menu"], s, "all re-read still stale")
        chk(len(sv["within_budget"]) == 14, s, "capped count")
        for p in sv["within_budget"]:
            chk(p["cycles_over_budget"] == 0 and p["mean_spend_usd"] <= p["mean_budget_usd"] + 1e-9, s, "capped over budget", p["treatments"])
            chk(abs(p["mean_budget_usd"] - today["mean_spend_usd"]) < 1e-4, s, "budget is today's spend", p["mean_budget_usd"], today["mean_spend_usd"])
        for n, p in sv["policies"].items():
            c = p["cycles"]; tag = f"seed {s} serve {n}"
            chk(p["cycles_over_budget"] == 0, tag, "over budget")
            chk(abs(sum(x["objective"] for x in c) / len(c) - p["mean_objective"]) < 2e-4, tag, "mean objective")
            chk(abs(sum(x["spend_usd"] for x in c) / len(c) - p["mean_spend_usd"]) < 1e-5, tag, "mean spend")
            chk(sum(x["re_reads_made"] for x in c) == p["re_reads"], tag, "re-reads")
            for t, x in enumerate(c):
                chk(x["spend_usd"] <= x["budget_usd"] + 1e-9, tag, t, "spend", x["spend_usd"], x["budget_usd"])
                chk(abs(sum(W[k] * x[k] for k in W) - x["objective"]) < 2e-4, tag, t, "objective")
                chk(x["re_reads_made"] <= x["re_reads_allowed"], tag, t, "re-reads over allowance")
                if 3 not in x["levels"].values(): chk(x["re_reads_made"] == 0, tag, t, "re-reads without treatment 3")
                if t:
                    chk(all(abs(x["levels"][g] - c[t - 1]["levels"][g]) <= 1 for g in x["levels"]), tag, t, "treatment step")
                    chk(abs([0.2, 0.5, 1.0].index(x["background_crawl"]) - [0.2, 0.5, 1.0].index(c[t - 1]["background_crawl"])) <= 1, tag, t, "crawl step")
                if rank: chk(x["requests"] == rank["frozen"]["cycles"][t]["requests"], tag, t, "requests")
    print("seed", s, "requests", nreq, r["traffic"])
print("runs", len(d["runs"]), "| problems:", len(bad)); print("\n".join(bad[:40]))
