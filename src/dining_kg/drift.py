"""Drift: the world changes every cycle; how far does each way of tuning the system fall behind?

CORAL (arXiv 2609.02730) states the problem as a moving target: the best configuration s*_t changes
with the operating context, and a policy is judged by its cumulative shortfall
sum_t [J_t(s*_t) - J_t(s_t)] under a fixed operating budget. ``ab2`` tuned the hybrid in a world that
stood still, so it could not measure this. Here one metro lives through cycles of three days:

  menus        dishes are added, removed, repriced, and recipes change under the same name; how often
               depends on the kind of restaurant and on the season (a seasonal wave, a chain relaunch)
  restaurants  open and close
  diners       visit, so their history grows; tastes shift; new diners join with no history; more
               requests are typed as free text
  upstream     the embedding model is replaced once

The system does not see a menu change when it happens. It sees a restaurant's menu as it was at the
last crawl, and the number of crawls per cycle is the operating budget. Every policy answers the same
requests in the same world, cycle by cycle:

  frozen       the starting configuration, never revised
  rule         crawl budget follows the share of crawls that found a change; no model
  crawl-informed  reference: knows which menus changed and crawls them first, serving units left at the start values
  priority     the same measured rates, but not bound to shares: the menus most likely to have changed first
  climb        random bounded steps, kept when the measured objective did not fall
  agent        the CORAL loop: a model reads the measured outcome and its memory of three cycles and
               proposes bounded changes; code projects them onto the budget and applies the guards
  informed     reference: knows which menus changed, crawls those first, searches the other units
  unlimited    reference: every menu fresh every cycle (what the budget itself costs)
"""
from __future__ import annotations

import json
import math
import random
from pathlib import Path

import numpy as np

from . import ontology as O
from . import store
from .ingest import ALLERGEN_EVIDENCE_MAX_TIER, EVIDENCE_TIER, Ingestor
from .parsers.menu import MenuParser
from .parsers.query import QueryParser
from .recommend import MIN_SAFE_DISHES, _km
from .synth.generate import USER_ALLERGENS, World as Generator, weighted
from .synth.queries import make_query

INF = 10 ** 9
K_REST, K_DISH, RADIUS_KM, REACH_KM = 10, 3, 3.0, 7.0
SEGMENTS = ["tier1", "tier2", "tier3", "tier4", "chains", "new"]      # crawl units; "new" = never crawled yet
AGES = [1, 2, 4, 8, None]                                             # max_menu_age, in cycles
PLAIN = "Somewhere good to eat nearby."
LOW_SIGNAL = 5                                                        # fewer known visits than this = low-signal diner

DEFAULTS = {
    "cycles": 40, "cycle_days": 3, "diners": 900, "arrivals_per_cycle": 0.01, "request_probability": 0.4,
    "text_request_share": [0.30, 0.50], "visits_per_cycle": 0.5, "taste_shift_per_cycle": 0.03,
    "season_cuisine_factor": [2.5, 0.5],
    "menu_event_per_cycle": {"tier1": 0.03, "tier2": 0.05, "tier3": 0.08, "tier4": 0.12, "chains": 0.02},
    "menu_ops": [["reprice", 5], ["add", 2], ["remove", 1], ["recipe", 2]], "wave_factor": 5.0,
    "overhaul_share": [0.3, 0.5], "restaurants_opening_later": 0.10, "of_which_in_one_burst": 0.4,
    "closing_per_cycle": 0.003, "crawl_budget_share": 0.10, "text_request_pool": 400}
START = {"w_embed": 0.3, "w_taste": 0.2, "fallback_slots": 10, "show_inferred": 0, "max_menu_age": None}
BOUNDS = {"w_embed": (0.0, 1.0, 0.3), "w_taste": (0.0, 1.0, 0.3), "fallback_slots": (0, 10, 4)}   # low, high, max step
MIN_SHARE, SHARE_STEP, AGE_LOCK = 0.02, 2.0, 5
WEIGHTS = {"suitable_found": 0.4, "later_visit_in_list": 0.3, "dish_value": 0.3}
WRONG_DISH_COST = 3            # in the objective one wrong dish cancels this many right ones


def _poisson(rng: random.Random, lam: float) -> int:
    limit, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


def _reprice(line: str, p: float, new: float) -> str | None:
    for a, b in ((f"{p:.2f}", f"{new:.2f}"), (f"{p:g}", f"{new:g}")):
        if a in line:
            return line[::-1].replace(a[::-1], b[::-1], 1)[::-1]
    return None


class Diner:
    __slots__ = ("id", "join", "lat", "lon", "allergens", "block", "allergy", "fav_c", "fav_t", "regulars", "km", "cand",
                 "static", "cw", "visits", "tiers", "n")


class Req:
    pass


# ---------------------------------------------------------------------------
# the world over time (the same for every policy)
# ---------------------------------------------------------------------------
class Timeline:
    def __init__(self, world, metro: str, seed: int = 1, embed=None, embed_models=("text-embedding-3-large",),
                 resolver=None, read_request=None, params: dict | None = None):
        """embed(model, texts) -> unit vectors; resolver: the model stage of menu ingest (None = rules only);
        read_request(text) -> intent or None for requests the rules cannot read."""
        self.p = p = {**DEFAULTS, **(params or {})}
        self.T, self.seed, self.metro = p["cycles"], seed, metro
        self.onto = O.load()
        rng = self.rng = random.Random(seed * 7919 + 11)
        T = self.T
        at = lambda lo, hi: max(1, min(T - 1, int(rng.uniform(lo, hi) * T)))
        self.schedule = {"seasonal_menu_wave": [at(0.2, 0.3), 4], "opening_burst": [at(0.3, 0.5), 3],
                         "chain_relaunch": at(0.5, 0.7), "embedding_model_replaced": at(0.55, 0.75),
                         "taste_season": [at(0.2, 0.35), 6]}

        # ---- restaurants and menu sources ---------------------------------------------------------------
        self.rest = [r for r in store.table(world, "restaurant") if r["metro"] == metro]
        n = self.n = len(self.rest)
        local = {r["id"]: i for i, r in enumerate(self.rest)}
        self.lat = np.array([r["lat"] for r in self.rest]); self.lon = np.array([r["lon"] for r in self.rest])
        self.cuisine = np.array([O.CUISINES.index(r["cuisine"]) for r in self.rest])
        self.tier = np.array([r["price_tier"] for r in self.rest]); self.rating = np.array([r["rating"] for r in self.rest])
        truth = {t["dish_id"]: t for t in store.table(world, "truth_dish")}
        menus: list[list] = [[] for _ in range(n)]
        for l in store.table(world, "menu_line"):
            if l["restaurant_id"] in local:
                menus[local[l["restaurant_id"]]].append(l)
        if any("Ingredients:" in l["line"] for m in menus for l in m[:3]):
            raise SystemExit("drift needs a world generated without printed ingredient lists")
        chains: dict = {}
        for i, r in enumerate(self.rest):
            if r["chain_id"] >= 0:
                chains.setdefault(r["chain_id"], []).append(i)
        members: list[list[int]] = []
        for ms in chains.values():
            same = [i for i in ms if [l["line"] for l in menus[i]] == [l["line"] for l in menus[ms[0]]]]
            members.append(same)
            members += [[i] for i in ms if i not in same]
        in_chain = {i for ms in members for i in ms}
        members += [[i] for i in range(n) if i not in in_chain]
        members.sort(key=lambda ms: ms[0])
        self.members, ns = members, len(members)
        self.src_of = np.zeros(n, np.int64)
        for j, ms in enumerate(members):
            self.src_of[ms] = j
        self.src_seg = np.array([4 if len(ms) > 1 else int(self.tier[ms[0]]) - 1 for ms in members])

        # ---- openings and closings (single restaurants only) -----------------------------------------
        self.open_from, self.closed_at = np.zeros(n, np.int64), np.full(n, INF, np.int64)
        single = [ms[0] for ms in members if len(ms) == 1]
        b0, blen = self.schedule["opening_burst"]
        for i in rng.sample(single, int(len(single) * p["restaurants_opening_later"])):
            self.open_from[i] = min(T - 1, b0 + rng.randrange(blen)) if rng.random() < p["of_which_in_one_burst"] \
                else rng.randrange(1, T)
        for i in single:
            if not self.open_from[i]:
                for t in range(1, T):
                    if rng.random() < p["closing_per_cycle"]:
                        self.closed_at[i] = t
                        break
        self.src_open = np.array([self.open_from[ms[0]] for ms in members])
        self.src_closed = np.array([self.closed_at[ms[0]] for ms in members])

        # ---- dish versions: every state a menu line is ever in ------------------------------------------
        V = {k: [] for k in ("rest", "line", "born", "died", "mask", "price", "canon", "succ", "name")}

        def version(r, line, canon, mask, price, born, name):
            for k, v in zip(V, (r, line, born, int(self.closed_at[r]), mask, price or 0.0, canon, -1, name)):
                V[k].append(v)
            return len(V["rest"]) - 1

        slots: list[list[dict]] = []
        for ms in members:
            sl = []
            for k, l in enumerate(menus[ms[0]]):
                t = truth[l["dish_id"]]
                ids = [version(i, menus[i][k]["line"], t["canon"], t["true_mask"], t["price"], int(self.open_from[i]),
                               MenuParser.split_line(l["line"])[0]) for i in ms]
                sl.append({"v": ids, "canon": t["canon"], "ings": tuple(t["ingredients"])})
            slots.append(sl)
        self.initial = len(V["rest"])

        gen = Generator(seed=100_000 + seed)
        w0, wlen = self.schedule["seasonal_menu_wave"]
        self.events = [{"menu_events": dict.fromkeys(SEGMENTS[:5], 0), "lines_changed": 0, "overhauls": 0} for _ in range(T)]
        last = np.full((T, ns), -1, np.int64)
        last[0] = np.where(self.src_open == 0, 0, -1)

        def replace(j, s, t, item):
            line, canon, _, ings, mask, _, price = item
            new = [version(i, line, canon, mask, price, t, MenuParser.split_line(line)[0]) for i in members[j]]
            for old, nw in zip(s["v"], new):
                V["died"][old], V["succ"][old] = t, nw
            s.update(v=new, canon=canon, ings=tuple(ings))

        def op(j, t, kind):
            sl, r0 = slots[j], self.rest[members[j][0]]
            cuisine, fmt, tier = r0["cuisine"], r0["fmt"], r0["price_tier"]
            if kind == "add":
                line, canon, _, ings, mask, _, price = gen.make_dish(cuisine, fmt, 1.0, tier)
                sl.append({"v": [version(i, line, canon, mask, price, t, MenuParser.split_line(line)[0]) for i in members[j]],
                           "canon": canon, "ings": tuple(ings)})
                return 1
            if not sl:
                return 0
            s = sl[gen.rng.randrange(len(sl))]
            v0 = s["v"][0]
            if kind == "remove":
                if len(sl) <= 8:
                    return 0
                for v in s["v"]:
                    V["died"][v] = t
                sl.remove(s)
                return 1
            if kind == "recipe" and fmt != "name_only":
                for _ in range(6):
                    item = gen.make_dish(cuisine, fmt, 1.0, tier, same_as=(s["canon"], V["name"][v0], V["price"][v0]))
                    if tuple(item[3]) != s["ings"] and item[0] != V["line"][v0]:
                        replace(j, s, t, item)
                        return 1
            price = V["price"][v0]
            new = round(price * gen.rng.uniform(1.03, 1.12) * 2) / 2
            line = _reprice(V["line"][v0], price, new)
            if not line or new == price:
                return 0
            replace(j, s, t, (line, s["canon"], None, s["ings"], V["mask"][v0], None, new))
            return 1

        for t in range(1, T):
            last[t] = last[t - 1]
            for j in range(ns):
                if self.src_open[j] > t or self.src_closed[j] <= t:
                    continue
                if self.src_open[j] == t:
                    last[t, j] = t
                seg = int(self.src_seg[j])
                wave = seg in (2, 3) and w0 <= t < w0 + wlen
                relaunch = seg == 4 and t == self.schedule["chain_relaunch"]
                h = p["menu_event_per_cycle"][SEGMENTS[seg]] * (p["wave_factor"] if wave else 1.0)
                if relaunch and rng.random() < 0.5 or rng.random() < h:
                    done = 0
                    if wave or relaunch:                    # a new seasonal menu: a large part is replaced at once
                        k = int(len(slots[j]) * rng.uniform(*p["overhaul_share"]))
                        done = sum(op(j, t, "remove") for _ in range(k)) + sum(op(j, t, "add") for _ in range(k))
                        self.events[t]["overhauls"] += 1
                    else:
                        for _ in range(rng.randint(1, 4)):
                            done += op(j, t, weighted(rng, [tuple(x) for x in p["menu_ops"]]))
                    if done:
                        last[t, j] = t
                        self.events[t]["menu_events"][SEGMENTS[seg]] += 1
                        self.events[t]["lines_changed"] += done
            closed = self.src_closed == t
            last[t, closed] = t
            self.events[t].update(opened=int((self.src_open == t).sum()), closed=int(closed.sum()))
        self.last_change = last

        order = np.argsort(np.array(V["rest"]), kind="stable")
        back = np.empty(len(order), np.int64); back[order] = np.arange(len(order))
        self.v_rest = np.array(V["rest"])[order]
        self.v_line = [V["line"][i] for i in order]
        self.v_born, self.v_died = np.array(V["born"])[order], np.array(V["died"])[order]
        self.v_mask = np.array(V["mask"], np.int64)[order]
        self.v_price = np.array(V["price"], float)[order]
        succ = np.array(V["succ"])[order]
        self.v_succ = np.where(succ >= 0, back[np.maximum(succ, 0)], -1)
        self.v_initial = order < self.initial
        self.v_src = self.src_of[self.v_rest]
        self.start = np.searchsorted(self.v_rest, np.arange(n), "left")
        self.end = np.searchsorted(self.v_rest, np.arange(n), "right")
        nv = self.nv = len(order)

        # ---- what the system reads from each version: the graph facts -----------------------------------
        facts, st = Ingestor(self.onto, resolver, default_regime="US").run(
            (i, int(self.v_rest[i]), self.v_line[i]) for i in range(nv))
        self.s_block = np.array([f.block_mask for f in facts], np.int64)
        self.s_tier = np.array([EVIDENCE_TIER.get(f.evidence, 3) for f in facts])
        self.s_price = np.array([f.price if f.price is not None else 0.0 for f in facts])
        names: dict = {}
        self.s_name = np.array([names.setdefault(O.normalize(f.name), len(names)) for f in facts])
        self.ingest = {"menu_lines_over_the_period": nv, "of_which_at_the_start": self.initial,
                       "lines_sent_to_the_model": st.llm_requests}

        # ---- requests in free text: a pool, read by the system as it reads any request ------------------
        qrng, parser = random.Random(seed * 7919 + 13), QueryParser(self.onto)
        self.pool_text, self.pool_true, self.pool_sys, by_model = [PLAIN], [{}], [{}], 0
        self.pool_rules, self.pool_escalated = [{}], [False]            # what the rules alone read; whether they gave up
        for _ in range(p["text_request_pool"]):
            text, intent, _ = make_query(qrng)
            got = parser.parse(text)
            sys = got.intent
            self.pool_rules.append(got.intent); self.pool_escalated.append(got.status == "escalate")
            if got.status == "escalate" and read_request:
                sys = read_request(text)          # None: nobody could read it; such a request is not answered
                by_model += sys is not None
            self.pool_text.append(text); self.pool_true.append(intent); self.pool_sys.append(sys)
        self.request_reading = {"texts": p["text_request_pool"], "read_by_the_model": by_model,
                                "not_read_and_not_answered": sum(x is None for x in self.pool_sys)}

        # ---- embeddings: similarity of every version to every request text, a vector per restaurant -----
        self.models, self.S, self.R = list(embed_models), {}, {}
        for m in self.models:
            D, Q = embed(m, self.v_line), embed(m, self.pool_text)
            self.S[m] = (D @ Q.T).astype(np.float32)
            R = np.zeros((n, D.shape[1]), np.float32)
            np.add.at(R, self.v_rest[self.v_initial], D[self.v_initial])
            self.R[m] = R / np.maximum(np.linalg.norm(R, axis=1, keepdims=True), 1e-9)
            del D

        # ---- diners ---------------------------------------------------------------------------------------
        urng = self.urng = random.Random(seed * 7919 + 17)
        self.diners: list[Diner] = []
        self.joins = [[] for _ in range(T)]
        for t in range(T):
            k = p["diners"] if t == 0 else _poisson(urng, p["arrivals_per_cycle"] * p["diners"])
            opened = np.nonzero((self.open_from <= t) & (self.closed_at > t))[0]
            for _ in range(k):
                d = Diner()
                d.id, d.join = len(self.diners), t
                a = int(opened[urng.randrange(len(opened))])
                d.lat, d.lon = self.lat[a] + urng.gauss(0, 0.012), self.lon[a] + urng.gauss(0, 0.015)
                d.allergens = sorted({weighted(urng, USER_ALLERGENS) for _ in range(urng.choice([1, 1, 1, 2, 2, 3]))}) \
                    if urng.random() < 0.35 else []
                diet = weighted(urng, [("", 88), ("vegetarian", 7), ("vegan", 3), ("pescatarian", 2)])
                d.allergy = O.allergens_to_mask(d.allergens)
                d.block = d.allergy | O.DIETS.get(diet, 0)
                d.fav_c = dict(zip(urng.sample(range(len(O.CUISINES)), 3), (1.0, 0.5, 0.25)))
                d.fav_t = weighted(urng, [(1, 3), (2, 4), (3, 2), (4, 1)])
                d.km = _km(d.lat, d.lon, self.lat, self.lon)
                d.cand = np.nonzero(d.km <= REACH_KM)[0]
                d.static = np.exp(-d.km[d.cand] / 2.5) * (self.rating[d.cand] / 5) ** 2
                d.cw, d.visits, d.tiers, d.n, d.regulars = np.zeros(len(O.CUISINES)), {}, [], 0, []
                self.diners.append(d); self.joins[t].append(d)
        self.tv = {m: np.zeros((len(self.diners), self.R[m].shape[1]), np.float32) for m in self.models}
        s0, slen = self.schedule["taste_season"]
        up, down = urng.sample(range(len(O.CUISINES)), 2)
        self.schedule["taste_season"] = [s0, slen, O.CUISINES[up], O.CUISINES[down]]
        self._season = (s0, slen, up, down)
        self.active: list[Diner] = []
        self.t = -1
        self.popc = np.zeros(n)                              # visits of all diners, recent cycles weighing more
        self.pop = np.zeros(ns)
        for d in self.diners:
            np.add.at(self.pop, np.unique(self.src_of[d.cand]), 1)

    # ---- one step of the diners' life -----------------------------------------------------------------------
    def _weights(self, d: Diner, t: int) -> np.ndarray:
        pref = np.full(len(O.CUISINES), 0.05)
        for c, w in d.fav_c.items():
            pref[c] += w
        s0, slen, up, down = self._season
        f = min(1.0, max(0.0, (t - s0 + 1) / slen))
        pref[up] *= 1 + (self.p["season_cuisine_factor"][0] - 1) * f
        pref[down] *= 1 + (self.p["season_cuisine_factor"][1] - 1) * f
        c = d.cand
        return d.static * pref[self.cuisine[c]] * np.where(self.tier[c] == d.fav_t, 1.0, 0.4) * (self._safe(d.block, None)[c] > 0)

    def _safe(self, block: int, cap) -> np.ndarray:
        """Per restaurant: dishes on the menu now that this restriction (and price cap) allows."""
        key = (block, cap)
        if key not in self._safe_memo:
            ok = self._alive & ((self.v_mask & block) == 0)
            if cap is not None:
                ok &= self.v_price <= cap
            self._safe_memo[key] = np.bincount(self.v_rest[ok], minlength=self.n)
        return self._safe_memo[key]

    def _draw(self, d: Diner, w: np.ndarray, k: int) -> list[int]:
        cum = np.cumsum(w)
        if not len(cum) or cum[-1] <= 0:
            return []
        out = []
        for _ in range(k):
            if d.regulars and self.urng.random() < 0.25:
                r = self.urng.choice(d.regulars)
                if self._alive_rest[r] and self._safe(d.block, None)[r] > 0:
                    out.append(r)
                    continue
            out.append(int(d.cand[min(len(cum) - 1, int(np.searchsorted(cum, self.urng.random() * cum[-1])))]))
        return out

    def _visit(self, d: Diner, r: int) -> None:
        d.n += 1
        d.visits[r] = d.visits.get(r, 0) + 1
        d.tiers.append(int(self.tier[r]))
        d.cw[self.cuisine[r]] += 1
        self.popc[r] += 1
        for m in self.models:
            self.tv[m][d.id] += self.R[m][r]

    def step(self, t: int) -> list:
        """Move the world to cycle t; return the cycle's requests, ready to be answered."""
        assert t == self.t + 1
        self.t, p, urng = t, self.p, self.urng
        self._alive = (self.v_born <= t) & (t < self.v_died)
        self._alive_rest = (self.open_from <= t) & (t < self.closed_at)
        self._safe_memo: dict = {}
        self.popc *= 0.8
        self.model = self.models[-1] if t >= self.schedule["embedding_model_replaced"] else self.models[0]
        shifted = 0
        for d in self.active:
            if urng.random() < p["taste_shift_per_cycle"]:                 # a new favourite cuisine, new regular places
                old = sorted(d.fav_c, key=lambda c: -d.fav_c[c])
                new = urng.choice([c for c in range(len(O.CUISINES)) if c not in d.fav_c])
                d.fav_c = {new: 1.0, old[0]: 0.5, old[1]: 0.25}
                d.regulars = []
                d.regulars = self._draw(d, self._weights(d, t), 3)
                shifted += 1
            for r in self._draw(d, self._weights(d, t), _poisson(urng, p["visits_per_cycle"])):
                self._visit(d, r)
        for d in self.joins[t]:
            w = self._weights(d, t)
            d.regulars = self._draw(d, w, 3)
            if t == 0:
                for r in self._draw(d, w, 20):
                    self._visit(d, r)
        self.active += self.joins[t]
        lo, hi = p["text_request_share"]
        share = lo + (hi - lo) * t / max(1, self.T - 1)
        reqs = []
        for d in self.active:
            if urng.random() < p["request_probability"]:
                pi = 1 + urng.randrange(len(self.pool_text) - 1) if urng.random() < share else 0
                reqs.append(self._request(d, pi, set(self._draw(d, self._weights(d, t), 10))))
        self.events[t].update(diners=len(self.active), joined=len(self.joins[t]) if t else 0, tastes_shifted=shifted,
                              requests=len(reqs), requests_not_read=sum(q.unread for q in reqs), text_requests=sum(q.pi > 0 for q in reqs), embedding_model=self.model)
        return reqs

    def _request(self, d: Diner, pi: int, future: set) -> Req:
        q, t = Req(), self.t
        q.d, q.pi, q.low_signal, q.n = d, pi, d.n < LOW_SIGNAL, d.n
        q.allergy, block, q.cap, keep = self._read(d, self.pool_true[pi])       # the truth
        q.diet_only = block & ~q.allergy
        q.T = set(np.nonzero(keep & self._alive_rest & (self._safe(block, q.cap) >= MIN_SAFE_DISHES))[0].tolist())
        q.later = future & q.T
        q.unread = self.pool_sys[pi] is None
        return self._system(q, self.pool_sys[pi] or {})

    def _read(self, d: Diner, it: dict) -> tuple:
        allergy = d.allergy | O.allergens_to_mask(it.get("exclude_allergens", ()))
        block = d.block | allergy
        for x in it.get("diets", ()):
            block |= O.DIETS.get(x, 0)
        keep = d.km <= float(it.get("radius_km") or RADIUS_KM)
        if it.get("cuisines"):
            keep &= np.isin(self.cuisine, [O.CUISINES.index(c) for c in it["cuisines"]])
        if it.get("exclude_cuisines"):
            keep &= ~np.isin(self.cuisine, [O.CUISINES.index(c) for c in it["exclude_cuisines"]])
        return allergy, block, it.get("max_price"), keep

    def reread(self, q: Req, intent: dict) -> Req:
        """The same request as the system would hold it after reading the text differently (e.g. by rules alone)."""
        v = Req()
        v.__dict__.update(q.__dict__)
        return self._system(v, intent)

    def _system(self, q: Req, intent: dict) -> Req:
        """Everything that follows from what the system understood of the request."""
        d, pi = q.d, q.pi
        q.s_allergy, q.s_block, q.s_cap, keep = self._read(d, intent)
        if q.unread:
            keep = np.zeros(self.n, bool)
        nr = q.nr = np.nonzero(keep)[0]
        pos = np.full(self.n, -1); pos[nr] = np.arange(len(nr))
        vi = q.vi = np.nonzero(pos[self.v_rest] >= 0)[0]
        q.grp = pos[self.v_rest[vi]]
        ok = (self.s_block[vi] & q.s_block) == 0
        if q.s_cap is not None:
            ok &= self.s_price[vi] <= q.s_cap
        q.ok, q.ok_strict = ok, ok & (self.s_tier[vi] <= ALLERGEN_EVIDENCE_MAX_TIER)
        q.sim_v = self.S[self.model][vi, pi]
        tier = max(sorted(set(d.tiers)), key=d.tiers.count) if d.tiers else 0
        cw = d.cw / d.n if d.n else d.cw
        vis = np.array([d.visits.get(int(r), 0) for r in nr])
        q.hist = 0.40 * cw[self.cuisine[nr]] + 0.20 * np.tanh(vis / 2) + 0.10 * np.where((tier == 0) | (self.tier[nr] == tier), 1.0, 0.4)
        q.rate, q.dist = self.rating[nr] / 5.0, np.exp(-d.km[nr] / 2.5)
        q.pop = np.log1p(self.popc[nr]) / max(1e-9, float(np.log1p(self.popc.max())))
        q.base = np.round(0.40 * cw[self.cuisine[nr]] + 0.20 * np.tanh(vis / 2) + 0.15 * self.rating[nr] / 5.0
                          + 0.15 * np.exp(-d.km[nr] / 2.5) + 0.10 * np.where((tier == 0) | (self.tier[nr] == tier), 1.0, 0.4), 6)
        tv = self.tv[self.model][d.id]
        norm = float(np.linalg.norm(tv))
        q.taste = (self.R[self.model][nr] @ tv) / norm if norm else None
        return q

    # ---- what a policy's system knows, and what it answers ---------------------------------------------
    def candidates(self, q: Req, c: np.ndarray) -> dict:
        """c: for every menu source, the cycle of its last crawl (-1 = never)."""
        m, cs = len(q.nr), c[self.v_src[q.vi]]
        known = (self.v_born[q.vi] <= cs) & (cs < self.v_died[q.vi])
        idx = np.nonzero(known)[0]
        g, s = q.grp[idx], q.sim_v[idx]
        o = np.lexsort((-s, g))
        gs, ss = g[o], s[o]
        cnt = np.bincount(g, minlength=m)
        first, sim = np.searchsorted(gs, np.arange(m), "left"), np.zeros(m)
        for j in range(K_DISH):
            has = cnt > j
            sim[has] += ss[first[has] + j]
        sim = np.where(cnt > 0, sim / np.maximum(np.minimum(cnt, K_DISH), 1), 0.0)
        return {"q": q, "c": c, "sim": sim, "taste": sim if q.taste is None else np.where(cnt > 0, q.taste, 0.0),
                "n_loose": np.bincount(q.grp[known & q.ok], minlength=m),
                "n_strict": np.bincount(q.grp[known & q.ok_strict], minlength=m),
                "age": self.t - c[self.src_of[q.nr]], "dishes": {}}

    def pick(self, cd: dict, cfg: dict) -> list[tuple[int, int]]:
        """-> [(position in q.nr, mode)]; mode 0 = dishes vouched for, 1 = dishes by any fact, 2 = no dish shown."""
        q, age = cd["q"], cfg["max_menu_age"]
        key = q.base + cfg["w_embed"] * cd["sim"] + cfg["w_taste"] * cd["taste"]
        loose = cd["n_loose"] >= MIN_SAFE_DISHES
        if q.s_allergy:                       # a menu crawled too long ago is not vouched for: the recipe may have changed
            sure = cd["n_strict"] >= MIN_SAFE_DISHES
            if age is not None:
                sure &= cd["age"] <= age
            ask = loose & ~sure
        else:
            sure, ask = loose, np.zeros(len(loose), bool)
        order = np.lexsort((q.nr, -key))
        out = [(int(i), 0 if q.s_allergy else 1) for i in order[sure[order]][:K_REST]]
        room = min(K_REST - len(out), cfg["fallback_slots"])
        if room > 0:
            out += [(int(i), 1 if cfg["show_inferred"] else 2) for i in order[ask[order]][:room]]
        return out

    def dishes(self, cd: dict, i: int, mode: int) -> list[int]:
        q, r = cd["q"], int(cd["q"].nr[i])
        a, b = self.start[r], self.end[r]
        cs = cd["c"][self.src_of[r]]
        ok = (self.v_born[a:b] <= cs) & (cs < self.v_died[a:b]) & ((self.s_block[a:b] & q.s_block) == 0)
        if q.s_cap is not None:
            ok &= self.s_price[a:b] <= q.s_cap
        if mode == 0:
            ok &= self.s_tier[a:b] <= ALLERGEN_EVIDENCE_MAX_TIER
        rows = np.nonzero(ok)[0] + a
        out, seen = [], set()
        for v in rows[np.argsort(self.s_tier[rows], kind="stable")]:
            if self.s_name[v] not in seen:
                seen.add(self.s_name[v]); out.append(int(v))
                if len(out) == K_DISH:
                    break
        return out

    def judge(self, cd: dict, i: int, mode: int) -> tuple:
        """Shown dishes against the menu as it is now ->
        (shown, good, allergen, of them: recipe changed since the crawl / shown on inference / allergy not understood, diet, off the menu)."""
        hit = cd["dishes"].get((i, mode))
        if hit is None:
            q, t = cd["q"], self.t
            shown = good = allergen = stale = inferred = misread = diet = off = 0
            for v in ([] if mode == 2 else self.dishes(cd, i, mode)):
                shown += 1
                cur = v
                while cur >= 0 and self.v_died[cur] <= t:
                    cur = int(self.v_succ[cur])
                if cur < 0:
                    off += 1
                elif self.v_mask[cur] & q.allergy:
                    allergen += 1
                    if cur != v and not self.v_mask[v] & q.allergy:
                        stale += 1
                    elif self.v_mask[cur] & q.allergy & ~q.s_allergy:
                        misread += 1                       # the system did not take this allergy from the request text
                    elif self.s_tier[v] > ALLERGEN_EVIDENCE_MAX_TIER:
                        inferred += 1
                elif self.v_mask[cur] & q.diet_only:
                    diet += 1
                else:
                    good += 1
            hit = cd["dishes"][i, mode] = (shown, good, allergen, stale, inferred, misread, diet, off)
        return hit

    def measure(self, cands: list[dict], cfg: dict) -> "Agg":
        agg = Agg()
        for cd in cands:
            agg.add(self, cd, self.pick(cd, cfg))
        return agg

    # ---- crawling ---------------------------------------------------------------------------------------
    def crawl(self, c: np.ndarray, shares: dict | None, informed: bool = False, unlimited: bool = False,
              rate: dict | None = None, budget: int | None = None) -> dict:
        """Spend the cycle's crawl budget; c is updated in place. -> what the crawler saw, per unit."""
        t = self.t
        el = np.nonzero((self.src_open <= t) & ~(self.src_closed <= c))[0]
        seg = np.where(c[el] < 0, 5, self.src_seg[el])
        changed = self.last_change[t, el] > c[el]
        age = t - np.maximum(c[el], self.src_open[el] - 1)
        budget = len(el) if unlimited else self.budget if budget is None else budget
        if unlimited:
            take = np.arange(len(el))
        elif informed:
            stale = np.nonzero(changed)[0]
            take = stale[np.lexsort((el[stale], -self.pop[el[stale]]))][:budget]
        elif rate is not None:                 # the menus most likely to have changed, whatever unit they are in
            h = np.array([rate[s] for s in SEGMENTS])[seg]
            likely = np.where(c[el] < 0, 1.0, 1 - (1 - h) ** age)
            take = np.lexsort((el, -likely))[:budget]
        else:
            oldest = np.lexsort((el, c[el]))
            want = {s: shares[s] * budget for s in SEGMENTS}
            quota = {s: int(want[s]) for s in SEGMENTS}
            for s in sorted(SEGMENTS, key=lambda s: -(want[s] - quota[s]))[:budget - sum(quota.values())]:
                quota[s] += 1
            pick = np.zeros(len(el), bool)
            for k, s in enumerate(SEGMENTS):
                pick[oldest[seg[oldest] == k][:quota[s]]] = True
            rest = oldest[~pick[oldest]][:budget - int(pick.sum())]          # a unit with too few sources gives its crawls back
            pick[rest] = True
            take = np.nonzero(pick)[0]
        got = np.zeros(len(el), bool); got[take] = True
        out = {}
        for k, s in enumerate(SEGMENTS):
            m = seg == k
            n_crawled = int((m & got).sum())
            out[s] = {"sources": int(m.sum()), "crawled": n_crawled, "crawls_that_found_a_change": int((m & got & changed).sum()),
                      "mean_cycles_since_last_crawl": round(float(age[m].mean()), 2) if m.any() else None,
                      "_stale_before": int((m & changed).sum()), "_cycles_covered": int(age[m & got].sum())}
        c[el[take]] = t
        return out

    @property
    def budget(self) -> int:
        return max(1, int(round(self.p["crawl_budget_share"] * int((self.src_open == 0).sum()))))

    def start_shares(self) -> dict:
        n0 = np.bincount(self.src_seg[self.src_open == 0], minlength=5)
        sh = {s: 0.95 * n0[k] / n0.sum() for k, s in enumerate(SEGMENTS[:5])}
        sh["new"] = 0.05
        return {s: round(v, 4) for s, v in sh.items()}


class Agg:
    """What one configuration did in one cycle."""
    KEYS = ("requests", "slots", "found", "returned", "closed_shown", "no_dish_entries", "later_n", "later_hit", "shown", "good",
            "allergen", "allergen_stale", "allergen_inferred", "allergen_misread", "diet", "off_menu", "wrong")

    def __init__(self):
        self.s = dict.fromkeys(self.KEYS, 0)
        self.by_unit = {u: {"listed": 0, "wrong_dishes": 0} for u in SEGMENTS[:5]}
        self.by_diner = {k: dict.fromkeys(("requests", "slots", "found", "later_n", "later_hit", "good", "wrong"), 0)
                         for k in ("low_signal", "with_history", "allergic")}

    def add(self, tl: Timeline, cd: dict, ans: list) -> None:
        q, s, t = cd["q"], self.s, tl.t
        slots, found, sh, gd, wrong, hit = min(K_REST, len(q.T)), 0, 0, 0, 0, False
        for i, mode in ans:
            r = int(q.nr[i])
            found += r in q.T
            hit |= r in q.later
            s["closed_shown"] += bool(tl.closed_at[r] <= t)
            s["no_dish_entries"] += mode == 2
            shown, good, allergen, stale, inferred, misread, diet, off = tl.judge(cd, i, mode)
            sh += shown; gd += good; wrong += allergen + diet + off
            s["allergen"] += allergen; s["allergen_stale"] += stale; s["allergen_inferred"] += inferred
            s["allergen_misread"] += misread
            s["diet"] += diet; s["off_menu"] += off
            u = self.by_unit[SEGMENTS[int(tl.src_seg[tl.src_of[r]])]]
            u["listed"] += 1; u["wrong_dishes"] += allergen + diet + off
        row = {"requests": 1, "slots": slots, "found": found, "later_n": bool(q.later), "later_hit": hit, "good": gd, "wrong": wrong}
        for k, v in row.items():
            s[k] += v
        s["returned"] += len(ans); s["shown"] += sh
        for name, on in (("low_signal", q.low_signal), ("with_history", not q.low_signal), ("allergic", bool(q.allergy))):
            if on:
                for k, v in row.items():
                    self.by_diner[name][k] += v

    @staticmethod
    def parts(s: dict) -> dict:
        return {"suitable_found": round(s["found"] / max(1, s["slots"]), 4),
                "later_visit_in_list": round(s["later_hit"] / max(1, s["later_n"]), 4),
                "dish_value": round(max(0, s["good"] - WRONG_DISH_COST * s["wrong"]) / max(1, K_REST * K_DISH * s["requests"]), 4)}

    @property
    def J(self) -> float:
        return round(sum(WEIGHTS[k] * v for k, v in self.parts(self.s).items()), 4)

    def out(self) -> dict:
        s = self.s
        return {"objective": self.J, **self.parts(s), "requests": s["requests"], "dishes_shown": s["shown"],
                "wrong_dishes": s["allergen"] + s["diet"] + s["off_menu"], "dishes_no_longer_on_the_menu": s["off_menu"],
                "allergen_dishes": s["allergen"], "of_which_after_a_recipe_change_not_yet_crawled": s["allergen_stale"],
                "of_which_backed_by_inference_only": s["allergen_inferred"],
                "of_which_allergy_not_understood_from_the_request": s["allergen_misread"], "diet_violating_dishes": s["diet"],
                "closed_restaurants_listed": s["closed_shown"], "entries_without_a_dish": s["no_dish_entries"]}


# ---------------------------------------------------------------------------
# the deterministic half of the loop: feasible set, budget, guards
# ---------------------------------------------------------------------------
class Harness:
    """Holds one policy's deployed configuration and what its system knows."""

    def __init__(self, tl: Timeline, name: str):
        self.tl, self.name = tl, name
        self.c = np.where(tl.src_open == 0, 0, -1).astype(np.int64)
        self.cfg = {**START, "crawl": tl.start_shares()}
        self.inferred_allowed, self.age_cap, self.age_locked_until = True, len(AGES) - 1, -1
        self.log: list[dict] = []

    def project(self, cfg: dict, prop: dict, t: int) -> dict:
        """Nearest configuration to the proposal that is inside the bounds, a bounded step away, and
        spends exactly the crawl budget; then the guards."""
        new = {k: v for k, v in cfg.items() if k != "crawl"}
        for k, (lo, hi, step) in BOUNDS.items():
            try:
                v = float(prop.get(k, cfg[k]))
            except (TypeError, ValueError):
                v = cfg[k]
            v = max(lo, min(hi, max(cfg[k] - step, min(cfg[k] + step, v))))
            new[k] = int(round(v)) if k == "fallback_slots" else round(v, 2)
        new["show_inferred"] = int(bool(prop.get("show_inferred", cfg["show_inferred"])) and self.inferred_allowed)
        i = AGES.index(cfg["max_menu_age"])
        want = prop.get("max_menu_age", cfg["max_menu_age"])
        want = None if want in (None, "none", "None", "null", 0) else want
        try:
            j = AGES.index(want if want is None else min((a for a in AGES if a), key=lambda a: abs(a - float(want))))
        except (TypeError, ValueError):
            j = i
        new["max_menu_age"] = AGES[max(i - 1, min(i + 1, j))]
        sh = {}
        for s in SEGMENTS:
            try:
                v = float((prop.get("crawl") or {}).get(s, cfg["crawl"][s]))
            except (TypeError, ValueError):
                v = cfg["crawl"][s]
            sh[s] = max(MIN_SHARE, cfg["crawl"][s] / SHARE_STEP, min(cfg["crawl"][s] * SHARE_STEP, v))
        low: set = set()                                   # normalise to the budget; no unit falls under the minimum share
        while True:
            scale = (1 - MIN_SHARE * len(low)) / sum(v for s, v in sh.items() if s not in low)
            under = {s for s, v in sh.items() if s not in low and v * scale < MIN_SHARE}
            if not under:
                break
            low |= under
        new["crawl"] = {s: round(MIN_SHARE if s in low else v * scale, 4) for s, v in sh.items()}
        return new

    def deployed(self, t: int) -> dict:
        """The policy's configuration with the guards applied: what actually serves cycle t."""
        cfg = json.loads(json.dumps(self.cfg))
        cfg["show_inferred"] = int(cfg["show_inferred"] and self.inferred_allowed)
        if t <= self.age_locked_until:
            cfg["max_menu_age"] = AGES[min(self.age_cap, AGES.index(cfg["max_menu_age"]))]
        return cfg

    def guard(self, agg: Agg, cfg: dict, t: int) -> list[str]:
        """After a cycle is measured: take away what showed an allergen dish."""
        fired = []
        if agg.s["allergen_inferred"] and cfg["show_inferred"]:
            self.inferred_allowed = False
            fired.append("show_inferred removed from the feasible set")
        if agg.s["allergen_stale"]:           # a recipe changed under a vouched-for dish: vouch only for fresher menus for a while
            i = AGES.index(cfg["max_menu_age"])
            self.age_cap, self.age_locked_until = max(0, i - 1), t + AGE_LOCK
            fired.append(f"max_menu_age held at {AGES[self.age_cap]} or lower until cycle {t + AGE_LOCK}")
        return fired

    def run_cycle(self, reqs: list, t: int) -> tuple:
        cfg = self.deployed(t)
        crawl = self.tl.crawl(self.c, cfg["crawl"]) if t else None
        cands = [self.tl.candidates(q, self.c) for q in reqs]
        agg = self.tl.measure(cands, cfg)
        self.log.append({"cycle": t, "config": cfg, **agg.out(), "crawl": crawl,
                         "by_unit": agg.by_unit, "by_diner": {k: Agg.parts(v) | {"requests": v["requests"]}
                                                              for k, v in agg.by_diner.items()}})
        return agg, crawl, cands

    def cycle(self, reqs: list, t: int) -> None:
        agg, crawl, cands = self.run_cycle(reqs, t)
        row = self.log[-1]
        fired = self.guard(agg, row["config"], t)
        row["guards"] = fired
        # An A/B on the same requests: what the previous serving units would have scored on this cycle's
        # traffic, with the menus as this system knows them now. Crawl shares cannot be compared this way.
        row["ab"] = self.ab = None
        if len(self.log) > 1:
            prev = {**self.log[-2]["config"], "crawl": row["config"]["crawl"]}
            if prev != row["config"]:
                old = self.tl.measure(cands, prev)
                row["ab"] = self.ab = {"objective": round(agg.J - old.J, 4),
                                       **{k: round(v - Agg.parts(old.s)[k], 4) for k, v in Agg.parts(agg.s).items()},
                                       "allergen_dishes": agg.s["allergen"] - old.s["allergen"]}
        prop = self.propose(t, agg, crawl)
        self.cfg = self.project(self.cfg, prop, t + 1)

    def propose(self, t: int, agg: Agg, crawl: dict | None) -> dict:
        return {}


class Frozen(Harness):
    def cycle(self, reqs, t):
        self.run_cycle(reqs, t)


class Rule(Harness):
    """An engineer's rule: crawl each unit in proportion to how often its crawls find a change."""

    def __init__(self, tl, name):
        super().__init__(tl, name)
        self.rate = dict.fromkeys(SEGMENTS[:5], 0.05)

    def propose(self, t, agg, crawl):
        if not crawl:
            return {}
        for s in SEGMENTS[:5]:
            if crawl[s]["crawled"]:
                self.rate[s] = 0.5 * self.rate[s] + 0.5 * crawl[s]["crawls_that_found_a_change"] / crawl[s]["crawled"]
        new = min(0.5, crawl["new"]["sources"] / self.tl.budget)
        w = {s: crawl[s]["sources"] * (self.rate[s] + 0.02) for s in SEGMENTS[:5]}
        total = sum(w.values()) or 1.0
        return {"crawl": {**{s: (1 - new) * v / total for s, v in w.items()}, "new": max(MIN_SHARE, new)}}


class Priority(Rule):
    """Not bound to shares per unit: crawl the menus most likely to have changed, from the same measured rates
    (1 - (1 - rate of the unit) ^ cycles since the last crawl). What a crawler engineer would write."""

    def __init__(self, tl, name):
        super().__init__(tl, name)
        self.sums = {s: [0.0, 0.0, 0.0] for s in SEGMENTS[:5]}       # crawls, crawls that found a change, cycles covered

    def propose(self, t, agg, crawl):
        """Chance per cycle that a menu of the unit changes, from what the crawls found; recent cycles weigh more.
        A crawl after a cycles finds a change with chance 1 - (1 - h)^a, which is solved for h."""
        for s in SEGMENTS[:5] if crawl else ():
            n, f, a = self.sums[s] = [0.8 * x + y for x, y in zip(self.sums[s], (
                crawl[s]["crawled"], crawl[s]["crawls_that_found_a_change"], crawl[s]["_cycles_covered"]))]
            if n > 0:
                share = min(0.98, (f + 0.5) / (n + 1.0))
                self.rate[s] = 1 - (1 - share) ** (1 / max(1.0, a / n))
        return {}

    def cycle(self, reqs, t):
        cfg = self.deployed(t)
        crawl = self.tl.crawl(self.c, None, rate={**self.rate, "new": 1.0}) if t else None
        cands = [self.tl.candidates(q, self.c) for q in reqs]
        agg = self.tl.measure(cands, cfg)
        self.log.append({"cycle": t, "config": {k: v for k, v in cfg.items() if k != "crawl"}, **agg.out(), "crawl": crawl,
                         "by_unit": agg.by_unit, "by_diner": {k: Agg.parts(v) | {"requests": v["requests"]}
                                                              for k, v in agg.by_diner.items()},
                         "guards": self.guard(agg, cfg, t)})
        self.propose(t, agg, crawl)                       # updates the measured rates


class Climb(Harness):
    """Random bounded steps; a step is kept when the measured objective did not fall."""

    def __init__(self, tl, name, seed):
        super().__init__(tl, name)
        self.rng, self.best, self.best_j = random.Random(seed), None, None

    def propose(self, t, agg, crawl):
        # a step in the serving units is judged by its A/B effect; a step in crawl shares by before and after
        better = self.best is None or (self.ab["objective"] >= 0 if self.ab else agg.J >= self.best_j)
        if better or t % 4 == 0:                                        # every 4th cycle the incumbent is measured again
            if better:
                self.best = json.loads(json.dumps(self.cfg))
            self.best_j = agg.J
        self.cfg = json.loads(json.dumps(self.best))                    # steps are taken from the incumbent
        if (t + 1) % 4 == 0:
            return {}
        rng, prop = self.rng, {}
        for unit in rng.sample(["w_embed", "w_taste", "fallback_slots", "max_menu_age", "show_inferred", "crawl", "crawl"], 2):
            if unit in BOUNDS:
                prop[unit] = self.cfg[unit] + rng.uniform(-1, 1) * BOUNDS[unit][2]
            elif unit == "max_menu_age":
                prop[unit] = AGES[max(0, min(len(AGES) - 1, AGES.index(self.cfg[unit]) + rng.choice([-1, 1])))]
            elif unit == "show_inferred":
                prop[unit] = 1 - self.cfg[unit]
            else:
                s = rng.choice(SEGMENTS)
                prop.setdefault("crawl", {})[s] = self.cfg["crawl"][s] * rng.uniform(1 / SHARE_STEP, SHARE_STEP)
        return prop


CORAL = """You are the reasoning core of a loop that keeps a restaurant recommender tuned while the city changes: menus change, restaurants open and close, diners' tastes move, upstream models are replaced. Every cycle (3 days) you receive what was measured and propose bounded changes to the control units. A deterministic step then projects your proposal onto the feasible set (bounds, bounded steps, the crawl budget) and applies safety guards before it is deployed for the next cycle.

# What the system knows
It sees a restaurant's menu as it was when it was last crawled. Crawls per cycle are a fixed budget, shared between crawl units. A stale menu costs in three ways: a shown dish is no longer on the menu, a recipe changed under the same name (an allergen may have been added), a new or closed restaurant is not known.

# Control units
- crawl.<unit> for unit in tier1, tier2, tier3, tier4 (single restaurants by price tier), chains, new (opened, never crawled): share of the crawl budget, at least %(min)s each; a share may at most double or halve per cycle; shares are normalised to spend exactly the budget. Inside a unit the oldest menus are crawled first; crawls a unit cannot use go to the oldest menus elsewhere.
- w_embed (0..1, step at most 0.3): weight of embedding similarity between the request and a restaurant's dishes in the ranking.
- w_taste (0..1, step at most 0.3): weight of embedding similarity between a restaurant and the diner's visit history.
- fallback_slots (0..10, step at most 4): for an allergic diner, slots of the 10 that may go to restaurants that fit but have no vouched-for dish. Such an entry shows no dish ("ask the restaurant"), so it cannot show a wrong one; it still counts towards suitable_found and later_visit_in_list.
- show_inferred (0 or 1): show dishes backed only by inference in those fallback entries.
- max_menu_age (1, 2, 4, 8 cycles or "none", one step per cycle): for an allergic diner, a restaurant whose menu was crawled longer ago is not vouched for (a recipe may have changed since); it can only take a fallback slot, with no dish shown. Other diners are not affected.

# Objective and constraints
Maximise objective = %(wf)s * suitable_found + %(wl)s * later_visit_in_list + %(wc)s * dish_value.
- suitable_found: share of answer slots holding a restaurant that really suits the request now.
- later_visit_in_list: share of requests whose list holds a restaurant the diner goes to next.
- dish_value: (right dishes shown - %(cost)s * wrong dishes shown) / dish slots (30 per request). A wrong dish is off the menu now, contains the diner's allergen, or breaks the diet. A dish that is not shown earns nothing and costs nothing.
Hard: the crawl budget. Safety: allergen_dishes should be 0. When one is shown the guard acts on the unit that allowed it: show_inferred is removed for good; after an allergen dish caused by a recipe change that was not yet crawled, max_menu_age is held one step lower for %(lock)s cycles whatever you propose.

# Attribution
The city changes every cycle, so change_since_previous_cycle mixes your change with the city's. ab_effect_of_the_serving_units_change is clean: this cycle's requests were answered with both the previous and the current values of w_embed, w_taste, fallback_slots, show_inferred and max_menu_age, and the difference (current minus previous) is your effect; null means those units did not change. Revert a serving change whose effect is negative. Crawl shares cannot be compared this way; judge them by the per-unit crawl statistics (how often a crawl finds a change, how old the menus are, where wrong dishes come from) over several cycles.

# Output (JSON, nothing else)
{"decisions": [{"unit": "<name, e.g. crawl.tier3 or w_taste>", "value": <number or "none">, "rationale": "<why>", "confidence": "high|medium|low"}], "assessment": "<what is working, what is not, what you expect from this change>"}
Only list units you change.""" % {"min": MIN_SHARE, "wf": WEIGHTS["suitable_found"], "wl": WEIGHTS["later_visit_in_list"],
                                  "wc": WEIGHTS["dish_value"], "cost": WRONG_DISH_COST, "lock": AGE_LOCK}


class Agent(Harness):
    """The CORAL loop: analysis and attribution are computed by code, the model decides, code makes it feasible."""

    def __init__(self, tl, name, chat, model, memory: int = 3):
        super().__init__(tl, name)
        self.chat, self.model, self.m, self.memory = chat, model, memory, []
        self.pin = self.pout = self.calls = self.failed = 0

    def propose(self, t, agg, crawl):
        row = self.log[-1]
        seen = lambda r: {k: r[k] for k in ("objective", "suitable_found", "later_visit_in_list", "dish_value", "wrong_dishes",
                                             "dishes_no_longer_on_the_menu", "allergen_dishes", "of_which_after_a_recipe_change_not_yet_crawled",
                                             "of_which_backed_by_inference_only", "diet_violating_dishes",
                                             "closed_restaurants_listed", "entries_without_a_dish", "dishes_shown")}
        prev = self.log[-2] if len(self.log) > 1 else None
        units = {}
        for s in SEGMENTS:
            u = dict(share_now=row["config"]["crawl"][s])
            if crawl:
                u.update({k: v for k, v in crawl[s].items() if not k.startswith("_")})
                u["share_of_crawls_that_found_a_change"] = round(crawl[s]["crawls_that_found_a_change"] / crawl[s]["crawled"], 3) \
                    if crawl[s]["crawled"] else None
                if prev and prev["crawl"] and prev["crawl"][s]["crawled"]:
                    u["the_same_share_a_cycle_ago"] = round(prev["crawl"][s]["crawls_that_found_a_change"] / prev["crawl"][s]["crawled"], 3)
            if s in agg.by_unit:
                u.update(restaurants_listed_in_answers=agg.by_unit[s]["listed"], wrong_dishes_shown=agg.by_unit[s]["wrong_dishes"])
            units[s] = u
        user = json.dumps({
            "cycle": t, "config": row["config"], "measured": seen(row), "by_crawl_unit": units, "by_diner_group": row["by_diner"],
            "attribution": None if not prev else {
                "config_change_deployed_this_cycle": _diff(prev["config"], row["config"]),
                "ab_effect_of_the_serving_units_change": row["ab"],
                "change_since_previous_cycle": {k: round(row[k] - prev[k], 4) for k in
                                                ("objective", "suitable_found", "later_visit_in_list", "dish_value")}},
            "memory": self.memory[-self.m:], "guards_fired_this_cycle": row["guards"],
            "feasible": {"show_inferred_allowed": self.inferred_allowed, "crawls_per_cycle": self.tl.budget,
                         "max_menu_age_held_at_or_below": AGES[self.age_cap] if t + 1 <= self.age_locked_until else "not held"}})
        r = self.chat(self.model, CORAL, user, 1500)
        self.calls += 1; self.pin += r["prompt_tokens"]; self.pout += r["completion_tokens"]
        from .llm import extract_json
        j = None if r["error"] else extract_json(r["content"] or "")
        prop: dict = {}
        if isinstance(j, dict) and isinstance(j.get("decisions"), list):
            for d in j["decisions"]:
                if isinstance(d, dict) and isinstance(d.get("unit"), str):
                    if d["unit"].startswith("crawl."):
                        prop.setdefault("crawl", {})[d["unit"][6:]] = d.get("value")
                    else:
                        prop[d["unit"]] = d.get("value")
        else:
            self.failed += 1
        row["proposal"], row["assessment"] = prop, j.get("assessment") if isinstance(j, dict) else None
        self.memory.append({"cycle": t, "config": row["config"], "measured": seen(row), "assessment": row["assessment"],
                            "proposed": prop})
        return prop


def _diff(a: dict, b: dict) -> dict:
    out = {k: [a[k], b[k]] for k in a if k != "crawl" and a[k] != b[k]}
    out.update({f"crawl.{s}": [a["crawl"][s], b["crawl"][s]] for s in SEGMENTS if a["crawl"][s] != b["crawl"][s]})
    return out


GRID = {"w_embed": [0.0, 0.3, 0.6, 1.0], "w_taste": [0.0, 0.3, 0.6, 1.0], "fallback_slots": [0, 5, 10],
        "show_inferred": [0, 1], "max_menu_age": AGES}


class Reference(Harness):
    """Not a policy: it is told what no system knows. informed = which menus changed, crawled first within
    the same budget; unlimited = every menu fresh. With search the other units are searched every cycle on the
    cycle's own requests (hindsight); without it they stay at the start values, which isolates what crawling costs."""

    def __init__(self, tl, name, unlimited=False, search=True):
        super().__init__(tl, name)
        self.unlimited, self.search = unlimited, search

    def cycle(self, reqs, t):
        crawl = self.tl.crawl(self.c, None, informed=not self.unlimited, unlimited=self.unlimited) if t else None
        cands = [self.tl.candidates(q, self.c) for q in reqs]
        score = lambda a: (-a.s["allergen_stale"] - a.s["allergen_inferred"], a.J)     # what the units can prevent
        cfg = dict(self.cfg)
        best = self.tl.measure(cands, cfg)
        for _ in range(2 if self.search else 0):
            for unit, values in GRID.items():
                for v in values:
                    if v != cfg[unit]:
                        a = self.tl.measure(cands, {**cfg, unit: v})
                        if score(a) > score(best):
                            best, cfg = a, {**cfg, unit: v}
        self.cfg = cfg
        self.log.append({"cycle": t, "config": json.loads(json.dumps({k: v for k, v in cfg.items() if k != "crawl"})),
                         **best.out(), "crawl": crawl, "by_unit": best.by_unit,
                         "by_diner": {k: Agg.parts(v) | {"requests": v["requests"]} for k, v in best.by_diner.items()}})


# ---------------------------------------------------------------------------
# the run
# ---------------------------------------------------------------------------
def simulate(tl: Timeline, policies: list[Harness], show=print) -> dict:
    import time
    for t in range(tl.T):
        t0 = time.perf_counter()
        reqs = tl.step(t)
        for pol in policies:
            pol.cycle(reqs, t)
        if show:
            show(f"seed {tl.seed} cycle {t:2d} {time.perf_counter() - t0:5.1f}s requests {len(reqs):4d} " +
                 " ".join(f"{pol.name}={pol.log[-1]['objective']:.4f}" for pol in policies), flush=True)
    ref = next(pol for pol in policies if pol.name == "informed")
    out = {"seed": tl.seed, "schedule": tl.schedule, "events": tl.events, "ingest": tl.ingest,
           "request_reading": tl.request_reading, "crawl_budget_per_cycle": tl.budget, "menu_sources": len(tl.members),
           "restaurants": tl.n, "start": {**START, "crawl": tl.start_shares()}, "policies": {}}
    for pol in policies:
        rows = pol.log
        tot = lambda k: sum(r[k] for r in rows)
        o = {"mean_objective": round(sum(r["objective"] for r in rows) / len(rows), 4),
             "cumulative_shortfall": round(sum(a["objective"] - r["objective"] for a, r in zip(ref.log, rows)), 4),
             "mean": {k: round(sum(r[k] for r in rows) / len(rows), 4) for k in WEIGHTS},
             "dishes_shown": tot("dishes_shown"), "wrong_dishes": tot("wrong_dishes"),
             "dishes_no_longer_on_the_menu": tot("dishes_no_longer_on_the_menu"), "allergen_dishes": tot("allergen_dishes"),
             "allergen_dishes_after_a_recipe_change_not_yet_crawled": tot("of_which_after_a_recipe_change_not_yet_crawled"),
             "allergen_dishes_backed_by_inference_only": tot("of_which_backed_by_inference_only"),
             "allergen_dishes_allergy_not_understood_from_the_request": tot("of_which_allergy_not_understood_from_the_request"),
             "diet_violating_dishes": tot("diet_violating_dishes"), "closed_restaurants_listed": tot("closed_restaurants_listed"),
             "cycles_with_an_allergen_dish": sum(r["allergen_dishes"] > 0 for r in rows),
             "low_signal_diners": {k: round(sum(r["by_diner"]["low_signal"][k] * r["by_diner"]["low_signal"]["requests"] for r in rows)
                                            / max(1, sum(r["by_diner"]["low_signal"]["requests"] for r in rows)), 4) for k in WEIGHTS},
             "final_config": rows[-1]["config"], "cycles": rows}
        if isinstance(pol, Agent):
            from .llm import cost_usd
            o["agent"] = {"model": pol.model, "calls": pol.calls, "unreadable_answers": pol.failed, "input_tokens": pol.pin,
                          "output_tokens": pol.pout, "usd": cost_usd(pol.model, pol.pin, pol.pout)}
        out["policies"][pol.name] = o
    return out


def drift(world, metro: str = "Charleston", seeds=(1, 2, 3), agent_model: str = "gpt-5.4",
          embed_models=("text-embedding-3-large", "text-embedding-3-small"), kg_model: str = "gpt-oss-120b",
          params: dict | None = None, climb_seeds=(1, 2, 3), out: str = "results/drift.json") -> dict:
    from .embed import Embedder
    from .llm import LLM, menu_resolver, query_system_prompt, read_query_answer
    onto, llm = O.load(), LLM()
    embedders = {m: Embedder(m) for m in embed_models}
    system = query_system_prompt(onto)

    def read_request(text):
        for model, room in (("gpt-5.4-mini", 300), ("gpt-5.4-mini", 900), (kg_model, 900)):   # asked again, never ignored
            r = llm.chat(model, system, text, room)
            got = None if r["error"] else read_query_answer(onto, r["content"])
            if got:
                return got
        return None

    res = {"metro": metro, "world": store.World.of(world).name, "parameters": {**DEFAULTS, **(params or {})},
           "objective_weights": WEIGHTS, "agent_model": agent_model, "embedding_models": list(embed_models), "runs": []}
    for seed in seeds:
        tl = Timeline(world, metro, seed, lambda m, texts: embedders[m].get(texts), embed_models,
                      menu_resolver(llm, onto, kg_model, 16), read_request, params)
        policies = [Frozen(tl, "frozen"), Rule(tl, "rule"), Priority(tl, "priority"), *[Climb(tl, f"climb {s}", s) for s in climb_seeds],
                    Agent(tl, "agent", llm.chat, agent_model), Reference(tl, "crawl-informed", search=False), Reference(tl, "informed"), Reference(tl, "unlimited", unlimited=True)]
        res["runs"].append(simulate(tl, policies))
        res["summary"] = summary(res["runs"])
        Path(out).parent.mkdir(exist_ok=True)
        Path(out).write_text(json.dumps(res, indent=1, ensure_ascii=False, default=lambda o: o.item()))
        print(json.dumps(res["summary"], indent=1), flush=True)
    return res


def summary(runs: list[dict]) -> dict:
    out = {}
    for name in runs[0]["policies"]:
        rows = [r["policies"][name] for r in runs]
        f = lambda get: {"mean": round(sum(map(get, rows)) / len(rows), 4), "per_run": [get(r) for r in rows]}
        out[name] = {"mean_objective": f(lambda r: r["mean_objective"]),
                     "cumulative_shortfall": f(lambda r: r["cumulative_shortfall"]),
                     **{k: f(lambda r, k=k: r["mean"][k]) for k in WEIGHTS},
                     "wrong_dish_share": f(lambda r: round(r["wrong_dishes"] / max(1, r["dishes_shown"]), 5)),
                     "dishes_no_longer_on_the_menu": f(lambda r: r["dishes_no_longer_on_the_menu"]),
                     "allergen_dishes": f(lambda r: r["allergen_dishes"]),
                     "closed_restaurants_listed": f(lambda r: r["closed_restaurants_listed"])}
    return out
