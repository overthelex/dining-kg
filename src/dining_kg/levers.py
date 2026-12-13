"""Segments and cost levers: the two case studies of the CORAL paper (section 5), on the changing metro of drift.py.

Case 1, ranking sources per diner segment (paper 5.1). A restaurant's rank is a weighted sum of six sources:
history (cuisines, repeat visits, price habit), taste (embedding of past visits), request (embedding of the
request against the dishes), rating, distance, popular (recent visits of all diners). The weights add up to one.
One set of weights for everyone is compared with a set per segment: low-signal diners (fewer than five known
visits), allergic diners, active diners.

Case 2, serving treatment per segment under a cost budget (paper 5.2). Each segment gets one of four treatments,
ordered by cost:
  0  rules read the request; graph; no embeddings; a request the rules cannot fully read gets a list without dishes
  1  + embeddings in the ranking
  2  + a model reads the requests the rules give up on          (what the system does today)
  3  + the menus of the listed restaurants are re-read before the answer is given
A fifth unit is the size of the background crawl (0.2, 0.5 or 1.0 of today's). Cost is counted in dollars:
embedding and model tokens as billed, a price per menu fetch (an assumption). The budget of a cycle is what
today's configuration costs on that cycle's traffic.

Every policy answers the same requests, and menus are crawled in the background with the frozen shares of drift.py.
"""
from __future__ import annotations

import itertools
import json
from pathlib import Path

import numpy as np

from . import store
from .drift import (K_REST, LOW_SIGNAL, WEIGHTS, Agg, Timeline)
from .recommend import MIN_SAFE_DISHES

SRC = ("history", "taste", "request", "rating", "distance", "popular")
W0 = np.array([0.70, 0.20, 0.30, 0.15, 0.15, 0.0]) / 1.5          # the ranking formula of drift.py, as shares
SEGS = ("low_signal", "allergic", "active")
TREATMENTS = ("rules and graph", "+ embeddings", "+ model reads the request", "+ menus re-read before answering")
STEP = 0.15                       # a source's share moves at most this much per cycle
FETCH_USD = 0.001                 # assumed price of fetching one menu page (rendering proxy, per request)
MEMORY = 3


def seg(q) -> str:
    return "low_signal" if q.n < LOW_SIGNAL else "allergic" if q.d.allergy else "active"


def parts(cd: dict) -> np.ndarray:
    """Rows: the six sources' scores for every candidate restaurant of the request."""
    if "P" not in cd:
        q = cd["q"]
        cd["P"] = np.vstack([q.hist / 0.70, cd["taste"], cd["sim"], q.rate, q.dist, q.pop])
    return cd["P"]


def pick(cd: dict, w: np.ndarray, fallback: int = K_REST) -> list[tuple[int, int]]:
    """The answer for these source weights; the safety rules are those of drift.py and do not depend on w."""
    q = cd["q"]
    key = w @ parts(cd)
    loose = cd["n_loose"] >= MIN_SAFE_DISHES
    if q.s_allergy:
        sure = cd["n_strict"] >= MIN_SAFE_DISHES
        ask = loose & ~sure
    else:
        sure, ask = loose, None
    order = np.lexsort((q.nr, -np.round(key, 6)))
    out = [(int(i), 0 if q.s_allergy else 1) for i in order[sure[order]][:K_REST]]
    room = min(K_REST - len(out), fallback)
    if ask is not None and room > 0:
        out += [(int(i), 2) for i in order[ask[order]][:room]]
    return out


def measure(tl: Timeline, cands: list, w: np.ndarray) -> Agg:
    a = Agg()
    for cd in cands:
        a.add(tl, cd, pick(cd, w))
    return a


def total(aggs) -> dict:
    s = dict.fromkeys(Agg.KEYS, 0)
    for a in aggs:
        for k in s:
            s[k] += a.s[k]
    return s


def J(s: dict) -> float:
    return round(sum(WEIGHTS[k] * v for k, v in Agg.parts(s).items()), 4)


def normal(w: np.ndarray) -> np.ndarray:
    w = np.clip(w, 0.0, 1.0)
    return w / w.sum() if w.sum() > 0 else W0.copy()


def project(cur: np.ndarray, want: np.ndarray) -> np.ndarray:
    """Bounded step from the current shares, inside 0..1, adding up to one."""
    d = np.clip(normal(want) - cur, -STEP, STEP)
    up, down = d[d > 0].sum(), -d[d < 0].sum()
    if up > down:                                     # what is added must be taken from somewhere, and the other way round
        d[d > 0] *= down / up
    elif down > up:
        d[d < 0] *= up / down
    return np.round(cur + d, 4)


def search(tl: Timeline, cands: list, w: np.ndarray, moves, passes: int, bound: np.ndarray | None = None) -> np.ndarray:
    """Coordinate search on these requests; with bound, never further than one step from it."""
    if not cands:
        return w
    best, best_j = w, measure(tl, cands, w).J
    for _ in range(passes):
        for u in range(len(SRC)):
            for dlt in moves:
                w2 = best.copy()
                w2[u] = min(1.0, max(0.0, w2[u] + dlt))
                w2 = np.round(normal(w2), 4)
                if bound is not None and np.abs(w2 - bound).max() > STEP + 1e-6:
                    continue
                j = measure(tl, cands, w2).J
                if j > best_j + 1e-9:
                    best, best_j = w2, j
    return best


def source_signal(cands: list) -> dict:
    """For each source alone: where it ranks the restaurant the diner goes to next, among the restaurants that
    fit (1 = top, 0.5 = no better than chance). The paper's 'how well a source's candidates convert'."""
    acc, n = np.zeros(len(SRC)), 0
    for cd in cands:
        q = cd["q"]
        if not q.later:
            continue
        ok = cd["n_loose"] >= MIN_SAFE_DISHES
        want = np.array(sorted(q.later))
        pos = np.minimum(np.searchsorted(q.nr, want), len(q.nr) - 1) if len(q.nr) else np.zeros(0, int)
        pos = pos[q.nr[pos] == want] if len(q.nr) else pos        # the system may not have kept that restaurant at all
        pos = pos[ok[pos]]
        if not len(pos) or ok.sum() < 2:
            continue
        P = parts(cd)[:, ok]
        for i in pos:
            mine = parts(cd)[:, i][:, None]
            acc += ((P < mine).sum(1) + 0.5 * ((P == mine).sum(1) - 1)) / (ok.sum() - 1)
            n += 1
    return {s: round(float(acc[k] / n), 3) for k, s in enumerate(SRC)} if n else {}


# ---------------------------------------------------------------------------
# case 1: ranking sources, one set of shares or one per segment
# ---------------------------------------------------------------------------
class Background:
    """Menus as the system knows them: the frozen crawl of drift.py. Shared by every case-1 policy."""

    def __init__(self, tl: Timeline):
        self.tl, self.c, self.shares = tl, np.where(tl.src_open == 0, 0, -1).astype(np.int64), tl.start_shares()

    def cycle(self, reqs: list, t: int) -> None:
        if t:
            self.tl.crawl(self.c, self.shares)
        self.cands = [self.tl.candidates(q, self.c) for q in reqs]
        self.by = {s: [cd for cd in self.cands if seg(cd["q"]) == s] for s in SEGS}
        self.signal = {s: source_signal(self.by[s]) for s in SEGS} | {"all": source_signal(self.cands)}


RANK_PROMPT = """You are the reasoning core of a loop that tunes a restaurant recommender while the city and its diners change. Every cycle (3 days) you receive what was measured and propose new shares for the ranking sources. Code then projects your proposal onto the feasible set: every share between 0 and 1, a share moves at most %(step)s per cycle, the shares of a group add up to 1.

# Sources (a restaurant's rank is the weighted sum of their scores)
- history: the diner's own past (cuisines visited, repeat visits, usual price tier). Empty for a diner with no visits.
- taste: embedding similarity between the restaurant's menu and the diner's past visits. Falls back to the request similarity for a diner with no visits.
- request: embedding similarity between the request text and the restaurant's dishes.
- rating: the restaurant's rating.
- distance: closeness to the diner.
- popular: recent visits of all diners to the restaurant.

# Groups
%(groups)s

# Objective
objective = %(wf)s * suitable_found + %(wl)s * later_visit_in_list + %(wc)s * dish_value. The shares mostly move later_visit_in_list: the share of requests whose list of 10 holds a restaurant the diner goes to next. Safety rules for allergic diners do not depend on the shares.

# What you receive
For each group: its shares now, what was measured, the number of requests (small groups are noisy), source_signal (for each source alone, where it ranks the restaurant the diner went to next among the restaurants that fit: 1 = top, 0.5 = chance), and ab_effect_of_last_change (this cycle's requests answered with the previous and the current shares; current minus previous; null = no change). Memory holds your last cycles.

# Output (JSON, nothing else)
{"decisions": [{"group": "<group>", "source": "<source>", "value": <share>, "rationale": "<why>"}], "assessment": "<what is working, what is not, what you expect>"}
Only list shares you change."""


class Rank:
    def __init__(self, tl: Timeline, name: str, per_segment: bool, how: str, chat=None, model: str = ""):
        self.tl, self.name, self.how, self.chat, self.model = tl, name, how, chat, model
        self.groups = list(SEGS) if per_segment else ["all"]
        self.w = {g: W0.copy() for g in self.groups}
        self.prev = {g: W0.copy() for g in self.groups}
        self.log, self.memory = [], []
        self.pin = self.pout = self.calls = self.failed = 0
        self.vs = {s: [0, 0] for s in SEGS}                    # against the frozen shares, per request: [won, lost]

    def of(self, bg: Background, g: str) -> list:
        return bg.cands if g == "all" else bg.by[g]

    def weights(self, s: str) -> np.ndarray:
        return self.w[s] if s in self.w else self.w["all"]

    def cycle(self, bg: Background, t: int, base: "Rank | None") -> None:
        tl = self.tl
        if self.how == "hindsight":                              # tuned on the very requests it is scored on
            for g in self.groups:
                self.w[g] = search(tl, self.of(bg, g), self.w[g], (-0.3, -0.15, -0.05, 0.05, 0.15, 0.3), 2)
        aggs = {s: measure(tl, bg.by[s], self.weights(s)) for s in SEGS}
        tot = total(aggs.values())
        self.hits = [any(int(cd["q"].nr[i]) in cd["q"].later for i, _ in pick(cd, self.weights(seg(cd["q"])))) for cd in bg.cands]
        if base is not None:
            for cd, mine, theirs in zip(bg.cands, self.hits, base.hits):
                if cd["q"].later and mine != theirs:
                    self.vs[seg(cd["q"])][0 if mine else 1] += 1
        new = [cd for cd in bg.cands if cd["q"].n == 0]
        row = {"cycle": t, "objective": J(tot), **Agg.parts(tot), "requests": tot["requests"],
               "shares": {g: dict(zip(SRC, map(float, self.w[g]))) for g in self.groups},
               "segments": {s: {**Agg.parts(a.s), "objective": a.J, "requests": a.s["requests"],
                                "_later": [a.s["later_hit"], a.s["later_n"]]} for s, a in aggs.items()},
               "_new": [sum(h for cd, h in zip(bg.cands, self.hits) if cd["q"].n == 0 and cd["q"].later),
                        sum(1 for cd in new if cd["q"].later)],
               "allergen_dishes": tot["allergen"]}
        self.log.append(row)
        if self.how in ("follow", "agent"):
            ab = {}
            for g in self.groups:                                 # the last change, on the same requests
                if np.abs(self.w[g] - self.prev[g]).max() > 1e-9 and self.of(bg, g):
                    now = total([aggs[s] for s in SEGS]) if g == "all" else aggs[g].s
                    old = measure(tl, self.of(bg, g), self.prev[g]).s
                    ab[g] = {"objective": round(J(now) - J(old), 4),
                             "later_visit_in_list": round(Agg.parts(now)["later_visit_in_list"] - Agg.parts(old)["later_visit_in_list"], 4)}
                else:
                    ab[g] = None
            row["ab"] = ab
            self.prev = {g: self.w[g].copy() for g in self.groups}
            if self.how == "follow":                              # best bounded step on this cycle's requests
                for g in self.groups:
                    self.w[g] = search(tl, self.of(bg, g), self.w[g], (-STEP, -0.05, 0.05, STEP), 1, bound=self.w[g])
            else:
                self.ask(bg, t, row, aggs, tot)

    def ask(self, bg: Background, t: int, row: dict, aggs: dict, tot: dict) -> None:
        obs = {}
        for g in self.groups:
            s = tot if g == "all" else aggs[g].s
            obs[g] = {"shares": row["shares"][g], "measured": {"objective": J(s), **Agg.parts(s)}, "requests": s["requests"],
                      "requests_with_a_later_visit": s["later_n"], "source_signal": bg.signal[g],
                      "ab_effect_of_last_change": row["ab"][g]}
        groups = ("One group, all: every diner is ranked with the same shares." if self.groups == ["all"] else
                  "low_signal: diners with fewer than 5 known visits (new diners included). allergic: diners with a declared "
                  "allergy and at least 5 visits. active: the rest. Each group has its own shares.")
        system = RANK_PROMPT % {"step": STEP, "groups": groups, "wf": WEIGHTS["suitable_found"],
                                "wl": WEIGHTS["later_visit_in_list"], "wc": WEIGHTS["dish_value"]}
        r = self.chat(self.model, system, json.dumps({"cycle": t, "groups": obs, "memory": self.memory[-MEMORY:]}), 1500)
        self.calls += 1; self.pin += r["prompt_tokens"]; self.pout += r["completion_tokens"]
        from .llm import extract_json
        j = None if r["error"] else extract_json(r["content"] or "")
        want = {g: self.w[g].copy() for g in self.groups}
        if isinstance(j, dict) and isinstance(j.get("decisions"), list):
            for d in j["decisions"]:
                try:
                    g = d.get("group") if d.get("group") in want else ("all" if "all" in want else None)
                    want[g][SRC.index(d["source"])] = float(d["value"])
                except (KeyError, ValueError, TypeError, AttributeError):
                    continue
        else:
            self.failed += 1
        for g in self.groups:
            self.w[g] = project(self.w[g], want[g])
        row["assessment"] = j.get("assessment") if isinstance(j, dict) else None
        self.memory.append({"cycle": t, "groups": {g: {"shares": o["shares"], "objective": o["measured"]["objective"],
                                                       "later_visit_in_list": o["measured"]["later_visit_in_list"],
                                                       "ab_effect_of_last_change": o["ab_effect_of_last_change"]}
                                                   for g, o in obs.items()},
                            "assessment": row["assessment"],
                            "deployed_next": {g: dict(zip(SRC, map(float, self.w[g]))) for g in self.groups}})

    def out(self) -> dict:
        rows, n = self.log, len(self.log)
        later = lambda s: [sum(r["segments"][s]["_later"][k] for r in rows) for k in (0, 1)]
        o = {"mean_objective": round(sum(r["objective"] for r in rows) / n, 4),
             "mean": {k: round(sum(r[k] for r in rows) / n, 4) for k in WEIGHTS},
             "segments": {s: {"requests": sum(r["segments"][s]["requests"] for r in rows),
                              "requests_with_a_later_visit": later(s)[1], "later_visit_in_list": round(later(s)[0] / max(1, later(s)[1]), 4),
                              "mean_objective": round(sum(r["segments"][s]["objective"] for r in rows) / n, 4),
                              "against_frozen_won_lost": self.vs[s]} for s in SEGS},
             "new_diners": {"requests_with_a_later_visit": sum(r["_new"][1] for r in rows),
                            "later_visit_in_list": round(sum(r["_new"][0] for r in rows) / max(1, sum(r["_new"][1] for r in rows)), 4)},
             "allergen_dishes": sum(r["allergen_dishes"] for r in rows),
             "mean_shares": {g: {s: round(sum(r["shares"][g][s] for r in rows) / n, 3) for s in SRC} for g in self.groups},
             "final_shares": rows[-1]["shares"], "cycles": rows}
        if self.how == "agent":
            from .llm import cost_usd
            o["agent"] = {"model": self.model, "calls": self.calls, "unreadable_answers": self.failed, "input_tokens": self.pin,
                          "output_tokens": self.pout, "usd": cost_usd(self.model, self.pin, self.pout)}
        return o


# ---------------------------------------------------------------------------
# case 2: a serving treatment per segment and the size of the background crawl, under a cost budget
# ---------------------------------------------------------------------------
W_NOEMB = normal(W0 * np.array([1, 0, 0, 1, 1, 1.0]))
BG = (0.2, 0.5, 1.0)              # background crawl, as a share of today's


class Prices:
    """Dollars per request for each part of a treatment, from what the calls were billed."""

    def __init__(self, tl: Timeline, read_usd: dict, embed_price: dict):
        self.tl, self.embed_price = tl, embed_price
        self.read = [read_usd.get(text, 0.0) if esc else 0.0 for text, esc in zip(tl.pool_text, tl.pool_escalated)]
        self.tokens = [0 if i == 0 else max(1, round(len(text) / 4)) for i, text in enumerate(tl.pool_text)]

    def upto(self, q, level: int) -> float:
        """Cost of treatments 0..2 for this request (treatment 3 adds fetches, counted as they happen)."""
        c = 0.0
        if level >= 1:
            c += self.tokens[q.pi] * self.embed_price[self.tl.model] / 1e6
        if level >= 2:
            c += self.read[q.pi]
        return c


SERVE_PROMPT = """You are the reasoning core of a loop that decides where a restaurant recommender spends its money. Every cycle (3 days) you receive what was measured and propose a treatment per segment of diners and the size of the background crawl. Code then makes the proposal feasible (one step per unit per cycle) and enforces the budget while serving: when the cycle's money is spent, no more menus are re-read.

# Units
background_crawl: 0.2, 0.5 or 1.0 of today's background crawl (%(crawl)s menus per cycle at 1.0, oldest first, %(fetch)s USD each). The background crawl is the only way the system learns of newly opened restaurants.
treatment of each segment (each includes the ones before it):
0  rules read the request, graph facts, no embeddings. Free. A request the rules cannot fully read gets a list of restaurants without dishes.
1  + embeddings in the ranking. Costs embedding tokens for text requests.
2  + a model reads the requests the rules give up on. Costs model tokens for those requests. This is what everyone gets today.
3  + before the answer is given, the menus of the listed restaurants that were not read this cycle are re-read, %(fetch)s USD each. Removes dishes that left the menu, recipes that changed, closed restaurants. A menu re-read for one request is fresh for every later request of the cycle.

# Segments
low_signal: diners with fewer than 5 known visits. allergic: diners with a declared allergy. active: the rest.

# Objective and constraints
Maximise objective = %(wf)s * suitable_found + %(wl)s * later_visit_in_list + %(wc)s * dish_value over all requests, with the cycle's spend within the budget. The budget is what today's configuration costs on that cycle's traffic: background crawl 1.0 and treatment 2 for everybody. Money for treatment 3 must come from a smaller background crawl or from treating some segment more cheaply. Requests are served in random order; when the money runs out the rest get treatment 2.

# What you receive
lift_against_today: your objective minus the objective of today's configuration answering the same requests this cycle (a control group). Per segment: treatment now, requests, measured result and cost, wrong dishes by kind, shadow results of treatments 0, 1 and 2 on the same requests, and menus_treatment_3_would_re_read (an estimate of its fetches this cycle). The budget, the spend, how many re-reads the money allowed and how many were made. Memory holds your last cycles.

# Output (JSON, nothing else)
{"decisions": [{"unit": "<background_crawl or a segment>", "value": <0.2|0.5|1.0 for the crawl, 0..3 for a segment>, "rationale": "<why>"}], "assessment": "<what is working, what is not, what you expect>"}
Only list units you change."""


class Serve:
    """One assignment of treatments to segments and one size of background crawl, with its own knowledge of the menus."""

    def __init__(self, tl: Timeline, name: str, levels: dict, bg: float, prices: Prices, budgeted: bool, how: str = "fixed",
                 chat=None, model: str = "", shadows: bool = True, seed: int = 0):
        self.tl, self.name, self.levels, self.bg, self.prices = tl, name, dict(levels), bg, prices
        self.budgeted, self.how, self.chat, self.model, self.shadows = budgeted, how, chat, model, shadows or how != "fixed"
        self.c, self.shares = np.where(tl.src_open == 0, 0, -1).astype(np.int64), tl.start_shares()
        self.log, self.memory = [], []
        self.pin = self.pout = self.calls = self.failed = 0
        import random
        self.rng, self.best, self.best_lift, self.acc = random.Random(seed), None, None, []

    def cycle(self, reqs: list, t: int, today: float | None = None) -> None:
        import random
        tl, pr, lev = self.tl, self.prices, self.levels
        crawls = int(round(self.bg * tl.budget))
        if t:
            tl.crawl(self.c, self.shares, budget=crawls)
        budget = tl.budget * FETCH_USD + sum(pr.upto(q, 2) for q in reqs)
        planned = crawls * FETCH_USD + sum(pr.upto(q, min(lev[seg(q)], 2)) for q in reqs)
        allowed = left = int((budget - planned) / FETCH_USD + 1e-9) if self.budgeted else 10 ** 9
        shadow = {s: [Agg(), Agg(), Agg()] for s in SEGS}
        shcost = {s: [0.0, 0.0, 0.0] for s in SEGS}
        dep, depcost, fetches = {s: Agg() for s in SEGS}, dict.fromkeys(SEGS, 0.0), dict.fromkeys(SEGS, 0)
        would = {s: set() for s in SEGS}
        order = list(range(len(reqs)))
        random.Random(tl.seed * 1009 + t).shuffle(order)             # who is served before the money runs out is chance
        for k in order:
            q = reqs[k]
            s, L, esc = seg(q), lev[seg(q)], tl.pool_escalated[q.pi]
            cdm = tl.candidates(q, self.c)
            ans = [None, None, pick(cdm, W0)]
            cds = [None, None, cdm]
            if self.shadows or L < 2:
                cdr = tl.candidates(tl.reread(q, tl.pool_rules[q.pi]), self.c) if esc else cdm
                for lv, w in ((0, W_NOEMB), (1, W0)):
                    if self.shadows or L == lv:                      # not fully read: a list, no dish vouched for
                        ans[lv] = [(i, 2) for i, _ in pick(cdr, w)] if esc else pick(cdr, w)
                        cds[lv] = cdr
            if self.shadows:
                for lv in range(3):
                    shadow[s][lv].add(tl, cds[lv], ans[lv])
                    shcost[s][lv] += pr.upto(q, lv)
                would[s].update(int(tl.src_of[q.nr[i]]) for i, _ in ans[2] if self.c[tl.src_of[q.nr[i]]] < t)
            if L < 3:
                dep[s].add(tl, cds[L], ans[L])
                depcost[s] += pr.upto(q, L)
                continue
            cd, a = cdm, ans[2]
            for _ in range(3):                                       # re-read what is about to be shown, then answer again
                need = sorted({int(tl.src_of[q.nr[i]]) for i, _ in a if self.c[tl.src_of[q.nr[i]]] < t})[:left]
                if not need:
                    break
                self.c[need] = t
                left -= len(need); fetches[s] += len(need)
                cd = tl.candidates(q, self.c)
                a = pick(cd, W0)
            dep[s].add(tl, cd, a)
            depcost[s] += pr.upto(q, 2)
        for s in SEGS:
            depcost[s] += fetches[s] * FETCH_USD
        tot = total(dep.values())
        row = {"cycle": t, "levels": dict(lev), "background_crawl": self.bg, "objective": J(tot), **Agg.parts(tot),
               "requests": tot["requests"], "budget_usd": round(budget, 5),
               "spend_usd": round(crawls * FETCH_USD + sum(depcost.values()), 5),
               "re_reads_allowed": None if not self.budgeted else allowed, "re_reads_made": sum(fetches.values()),
               "lift_against_today": None if today is None else round(J(tot) - today, 4),
               "allergen_dishes": tot["allergen"], "dishes_no_longer_on_the_menu": tot["off_menu"],
               "closed_restaurants_listed": tot["closed_shown"],
               "_dep": {s: {**dep[s].s, "_usd": depcost[s]} for s in SEGS},
               "_shadow": {s: [{**shadow[s][k].s, "_usd": shcost[s][k]} for k in range(3)] for s in SEGS},
               "_would": {s: len(would[s]) for s in SEGS}, "_background": crawls * FETCH_USD}
        self.log.append(row)
        if self.how != "fixed":
            want = self.climb(row) if self.how == "climb" else self.ask(t, row)
            for s in SEGS:
                try:
                    w = int(round(float(want.get(s, lev[s]))))
                except (TypeError, ValueError):
                    w = lev[s]
                lev[s] = max(lev[s] - 1, min(lev[s] + 1, max(0, min(3, w))))
            try:
                b = min(range(len(BG)), key=lambda i: abs(BG[i] - float(want.get("background_crawl", self.bg))))
            except (TypeError, ValueError):
                b = BG.index(self.bg)
            self.bg = BG[max(BG.index(self.bg) - 1, min(BG.index(self.bg) + 1, b))]

    def climb(self, row: dict) -> dict:
        """Random steps, no model: one unit moves one step, the move is kept when the lift against today's
        configuration, averaged over two cycles, did not fall."""
        cur = {**self.levels, "background_crawl": self.bg}
        self.acc.append(row["lift_against_today"])
        if len(self.acc) < 2:
            return cur
        lift, self.acc = sum(self.acc) / len(self.acc), []
        if self.best is None or lift >= self.best_lift:
            self.best, self.best_lift = cur, lift
        want = dict(self.best)
        unit = self.rng.choice([*SEGS, "background_crawl"])
        if unit == "background_crawl":
            want[unit] = BG[max(0, min(len(BG) - 1, BG.index(want[unit]) + self.rng.choice([-1, 1])))]
        else:
            want[unit] = max(0, min(3, want[unit] + self.rng.choice([-1, 1])))
        return want

    def ask(self, t: int, row: dict) -> dict:
        obs = {}
        for s in SEGS:
            d = row["_dep"][s]
            obs[s] = {"treatment": row["levels"][s], "requests": d["requests"],
                      "measured": {"objective": J(d), **Agg.parts(d)}, "cost_usd": round(d["_usd"], 5),
                      "wrong_dishes": {"no_longer_on_the_menu": d["off_menu"], "allergen": d["allergen"], "diet": d["diet"]},
                      "closed_restaurants_listed": d["closed_shown"],
                      "shadow_on_the_same_requests": {str(k): {"objective": J(x), **Agg.parts(x), "cost_usd": round(x["_usd"], 5)}
                                                      for k, x in enumerate(row["_shadow"][s])},
                      "menus_treatment_3_would_re_read": row["_would"][s]}
        seen = {"cycle": t, "background_crawl": row["background_crawl"], "treatments": row["levels"], "objective": row["objective"],
                "lift_against_today": row["lift_against_today"], "budget_usd": row["budget_usd"], "spend_usd": row["spend_usd"],
                "background_crawl_usd": round(row["_background"], 5), "re_reads_allowed_by_the_money": row["re_reads_allowed"],
                "re_reads_made": row["re_reads_made"]}
        system = SERVE_PROMPT % {"fetch": FETCH_USD, "crawl": self.tl.budget, "wf": WEIGHTS["suitable_found"],
                                 "wl": WEIGHTS["later_visit_in_list"], "wc": WEIGHTS["dish_value"]}
        r = self.chat(self.model, system, json.dumps({**seen, "segments": obs, "memory": self.memory[-MEMORY:]}), 1500)
        self.calls += 1; self.pin += r["prompt_tokens"]; self.pout += r["completion_tokens"]
        from .llm import extract_json
        j = None if r["error"] else extract_json(r["content"] or "")
        want: dict = {}
        if isinstance(j, dict) and isinstance(j.get("decisions"), list):
            for d in j["decisions"]:
                if isinstance(d, dict) and d.get("unit") in (*SEGS, "background_crawl"):
                    want[d["unit"]] = d.get("value")
        else:
            self.failed += 1
        row["assessment"] = j.get("assessment") if isinstance(j, dict) else None
        self.memory.append({**seen, "objective_by_segment": {s: obs[s]["measured"]["objective"] for s in SEGS},
                            "assessment": row["assessment"], "proposed": want})
        return want

    def out(self) -> dict:
        rows, n = self.log, len(self.log)
        o = {"treatments": rows[0]["levels"] if self.how == "fixed" else None,
             "background_crawl": rows[0]["background_crawl"] if self.how == "fixed" else None,
             "mean_objective": round(sum(r["objective"] for r in rows) / n, 4),
             "mean": {k: round(sum(r[k] for r in rows) / n, 4) for k in WEIGHTS},
             "mean_spend_usd": round(sum(r["spend_usd"] for r in rows) / n, 5),
             "mean_budget_usd": round(sum(r["budget_usd"] for r in rows) / n, 5),
             "cycles_over_budget": sum(r["spend_usd"] > r["budget_usd"] + 1e-9 for r in rows),
             "re_reads": sum(r["re_reads_made"] for r in rows), "allergen_dishes": sum(r["allergen_dishes"] for r in rows),
             "dishes_no_longer_on_the_menu": sum(r["dishes_no_longer_on_the_menu"] for r in rows),
             "closed_restaurants_listed": sum(r["closed_restaurants_listed"] for r in rows),
             "segments": {s: {"requests": sum(r["_dep"][s]["requests"] for r in rows),
                              "mean_objective": round(sum(J(r["_dep"][s]) for r in rows) / n, 4)} for s in SEGS}}
        if self.how != "fixed":
            o["cycles_at_each_treatment"] = {s: [sum(r["levels"][s] == k for r in rows) for k in range(4)] for s in SEGS}
            o["cycles_at_each_background_crawl"] = {str(b): sum(r["background_crawl"] == b for r in rows) for b in BG}
            o["cycles"] = [{k: v for k, v in r.items() if not k.startswith("_")} for r in rows]
        if self.how == "agent":
            from .llm import cost_usd
            o["agent"] = {"model": self.model, "calls": self.calls, "unreadable_answers": self.failed, "input_tokens": self.pin,
                          "output_tokens": self.pout, "usd": cost_usd(self.model, self.pin, self.pout)}
        return o


def frontier(states: dict) -> list[dict]:
    """Every fixed assignment with no budget cap: three sizes of background crawl x four treatments for each of
    three segments. One run per (crawl size, set of segments on treatment 3), because those change what the
    system knows; treatments 0..2 of the other segments are measured on the same requests in that run."""
    out = []
    for bg in BG:
        for levels in itertools.product(range(4), repeat=len(SEGS)):
            st = states[bg, frozenset(s for s, lv in zip(SEGS, levels) if lv == 3)]
            js, usd, sums, by = [], [], dict.fromkeys(Agg.KEYS, 0), {s: [] for s in SEGS}
            for r in st.log:
                cells = [r["_dep"][s] if lv == 3 else r["_shadow"][s][lv] for s, lv in zip(SEGS, levels)]
                tot = {k: sum(c[k] for c in cells) for k in Agg.KEYS}
                js.append(J(tot)); usd.append(r["_background"] + sum(c["_usd"] for c in cells))
                for s, c in zip(SEGS, cells):
                    by[s].append(J(c))
                for k in sums:
                    sums[k] += tot[k]
            n = len(js)
            out.append({"background_crawl": bg, "treatments": dict(zip(SEGS, levels)), "mean_objective": round(sum(js) / n, 4),
                        "mean_spend_usd": round(sum(usd) / n, 5), "allergen_dishes": sums["allergen"],
                        "dishes_no_longer_on_the_menu": sums["off_menu"], "closed_restaurants_listed": sums["closed_shown"],
                        "entries_without_a_dish": sums["no_dish_entries"],
                        "segment_objective": {s: round(sum(v) / n, 4) for s, v in by.items()}})
    return out


# ---------------------------------------------------------------------------
# the run
# ---------------------------------------------------------------------------
def simulate(tl: Timeline, prices: Prices, chat=None, model: str = "", show=print, cases=("rank", "serve")) -> dict:
    import time
    bg = Background(tl)
    ranks = [Rank(tl, "frozen", False, "frozen"), Rank(tl, "follow, one for all", False, "follow"),
             Rank(tl, "follow, per segment", True, "follow"),
             Rank(tl, "hindsight, one for all", False, "hindsight"), Rank(tl, "hindsight, per segment", True, "hindsight")]
    subsets = [frozenset(c) for k in range(len(SEGS) + 1) for c in itertools.combinations(SEGS, k)]
    states = {(b, c): Serve(tl, "fixed", {s: 3 if s in c else 2 for s in SEGS}, b, prices, False) for b in BG for c in subsets}
    capped = [Serve(tl, "capped", {s: 3 if s in c else 2 for s in SEGS}, b, prices, True, shadows=False)
              for b in BG[:-1] for c in subsets if c]              # treatment 3 paid for by a smaller background crawl
    today = states[1.0, frozenset()]
    serves = [Serve(tl, f"random steps {k}", dict.fromkeys(SEGS, 2), 1.0, prices, True, "climb", seed=k) for k in (1, 2, 3)]
    if chat:
        ranks[3:3] = [Rank(tl, "agent, one for all", False, "agent", chat, model), Rank(tl, "agent, per segment", True, "agent", chat, model)]
        serves.append(Serve(tl, "agent", dict.fromkeys(SEGS, 2), 1.0, prices, True, "agent", chat, model))
    if "rank" not in cases:
        ranks = []
    if "serve" not in cases:
        states, capped, serves = {}, [], []
    traffic = {s: [0, 0, 0] for s in SEGS}                      # requests, in free text, the rules gave up
    for t in range(tl.T):
        t0 = time.perf_counter()
        reqs = tl.step(t)
        for q in reqs:
            x = traffic[seg(q)]
            x[0] += 1; x[1] += q.pi > 0; x[2] += tl.pool_escalated[q.pi]
        if ranks:
            bg.cycle(reqs, t)
            for pol in ranks:
                pol.cycle(bg, t, ranks[0] if pol is not ranks[0] else None)
        t1 = time.perf_counter()
        if states:
            today.cycle(reqs, t)
            for pol in (*(p for p in states.values() if p is not today), *capped, *serves):
                pol.cycle(reqs, t, today.log[-1]["objective"])
        if show:
            show(f"seed {tl.seed} cycle {t:2d} rank {t1 - t0:5.1f}s serve {time.perf_counter() - t1:5.1f}s requests {len(reqs):4d} "
                 + " ".join(f"{p.name}={p.log[-1]['objective']:.4f}" for p in (*ranks, *serves)), flush=True)
    out = {"seed": tl.seed, "schedule": tl.schedule, "request_reading": tl.request_reading,
           "traffic": {s: dict(zip(("requests", "in_free_text", "rules_gave_up"), v)) for s, v in traffic.items()}}
    if ranks:
        out["rank"] = {p.name: p.out() for p in ranks}
    if states:
        fr = frontier(states)
        out["serve"] = {"today": next(f for f in fr if f["background_crawl"] == 1.0 and set(f["treatments"].values()) == {2}),
                        "frontier": fr, "within_budget": [p.out() for p in capped], "policies": {p.name: p.out() for p in serves},
                        "prices": {"menu_fetch_usd": FETCH_USD, "model_reading_usd_per_request_the_rules_gave_up_on":
                                   round(float(np.mean([c for c in prices.read if c > 0] or [0])), 6),
                                   "embedding_usd_per_1m_tokens": prices.embed_price}}
    return out


def levers(world, metro: str = "Charleston", seeds=(1, 2, 3), agent_model: str = "gpt-5.4",
           embed_models=("text-embedding-3-large", "text-embedding-3-small"), kg_model: str = "gpt-oss-120b",
           params: dict | None = None, out: str = "results/levers.json", cases=("rank", "serve")) -> dict:
    from .drift import DEFAULTS
    from .embed import Embedder
    from .llm import LLM, cost_usd, menu_resolver, query_system_prompt, read_query_answer
    from . import ontology as O
    onto, llm = O.load(), LLM()
    embedders = {m: Embedder(m) for m in embed_models}
    system = query_system_prompt(onto)
    res = {"metro": metro, "world": store.World.of(world).name, "parameters": {**DEFAULTS, **(params or {})},
           "objective_weights": WEIGHTS, "agent_model": agent_model, "sources": list(SRC), "start_shares": dict(zip(SRC, map(float, np.round(W0, 4)))),
           "segments": list(SEGS), "treatments": list(TREATMENTS), "runs": []}
    for seed in seeds:
        read_usd: dict = {}

        def read_request(text):
            spent, got = 0.0, None
            for model, room in (("gpt-5.4-mini", 300), ("gpt-5.4-mini", 900), (kg_model, 900)):
                r = llm.chat(model, system, text, room)
                spent += cost_usd(model, r.get("prompt_tokens") or 0, r.get("completion_tokens") or 0) or 0.0
                got = None if r["error"] else read_query_answer(onto, r["content"])
                if got:
                    break
            read_usd[text] = spent
            return got

        tl = Timeline(world, metro, seed, lambda m, texts: embedders[m].get(texts), embed_models,
                      menu_resolver(llm, onto, kg_model, 16), read_request, params)
        prices = Prices(tl, read_usd, {m: embedders[m].price for m in embed_models})
        res["runs"].append(simulate(tl, prices, llm.chat, agent_model, cases=cases))
        Path(out).parent.mkdir(exist_ok=True)
        Path(out).write_text(json.dumps(res, indent=1, ensure_ascii=False, default=lambda o: o.item()))
    return res
