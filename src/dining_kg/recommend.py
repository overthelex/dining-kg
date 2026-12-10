"""Deterministic recommender: geo cells -> restriction bitmask -> preference rank.

No model is involved. The same index, profile and request always produce the
same ordered list (ties are broken by restaurant id).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import h3
import numpy as np

from . import ontology as O
from .ingest import ALLERGEN_EVIDENCE_MAX_TIER, EVIDENCE_TIER
from .parsers.hours import parse_hours

H3_RES = 7
CELL_KM = 2.4          # safe upper bound of the cell-to-cell step at res 7
MAX_ING = 14
MIN_SAFE_DISHES = 3


@dataclass
class Profile:
    """What is known about a diner. Built by counting visits; there is no dish-level history:
    a card transaction or a reservation says where someone ate, not what."""
    block_mask: int = 0
    allergy_mask: int | None = None   # allergies within block_mask; None = all its allergen bits
    cuisine_w: np.ndarray = field(default_factory=lambda: np.zeros(len(O.CUISINES)))
    tier: int = 0
    visits: dict = field(default_factory=dict)      # restaurant id -> number of visits


@dataclass
class Request:
    lat: float
    lon: float
    radius_km: float = 5.0
    block_mask: int = 0
    cuisines: tuple = ()
    exclude_cuisines: tuple = ()
    max_price: float | None = None
    want: tuple = ()
    sort: str | None = None
    k: int = 10
    day: int = -1            # days from today; -1 = no time given
    slot: int = -1           # half-hour slot of the day (39 = 19:30)
    party: int = 2
    book: bool = False       # True = only restaurants with a free table to book
    allergy_mask: int | None = None   # allergies within block_mask; None = all its allergen bits
    novel: bool = False      # only restaurants the diner has no known visit to ("somewhere new")
    unconfirmed_hours: bool = True  # for a request with a time: also return restaurants whose hours are not
                                    # known for that time, after the confirmed ones, marked hours="unconfirmed"
    ask_fallback: bool = True  # when strict mode leaves fewer than k restaurants, fill the list with
                               # restaurants that fit but have no vouched-for dish, marked "ask the restaurant"
    strict_diets: bool = False  # treat a diet like an allergy: only dishes with a printed ingredient list
    strict: bool = True      # a diner with an allergy sees only dishes backed by a declaration or a
                             # printed ingredient list (False = trust inferred facts too)


class Index:
    def __init__(self, onto: O.Ontology, restaurants: list[dict], facts, hours: dict | None = None):
        """restaurants: dicts with id, cuisine, lat, lon, price_tier, rating. facts: DishFact list.
        hours: {hours_text: (sure week, maybe week)} from the hours model, for texts the parser refuses."""
        self.onto = onto
        self.ing_idx = {i: n for n, i in enumerate(sorted(onto.ingredients))}
        n_ing = len(self.ing_idx)
        self.pad = n_ing
        n = max(r["id"] for r in restaurants) + 1
        self.lat, self.lon = np.zeros(n), np.zeros(n)
        self.cuisine = np.zeros(n, np.int16)
        self.tier = np.zeros(n, np.int8)
        self.rating = np.zeros(n)
        self.hours = np.zeros((n, 7), np.uint64)
        self.hours_known = np.zeros(n, bool)
        self.hours_maybe = np.zeros((n, 7), np.uint64)   # slots where the restaurant may be open (not stated)
        self.on_platform = np.zeros(n, bool)
        self.availability = None      # object with .offers(rid, day, slot, party) -> [slots]; None = not checked
        self.today_dow = 0            # weekday of day 0
        cells: dict[str, list[int]] = {}
        for r in restaurants:
            i = r["id"]
            self.lat[i], self.lon[i] = r["lat"], r["lon"]
            self.cuisine[i] = O.CUISINES.index(r["cuisine"])
            self.tier[i], self.rating[i] = r["price_tier"], r["rating"]
            week = parse_hours(r["hours_text"]) if r.get("hours_text") else None
            if week is not None:
                self.hours[i], self.hours_known[i] = week, True
            elif hours and hours.get(r.get("hours_text")):
                self.hours[i], self.hours_maybe[i] = hours[r["hours_text"]]
            else:
                self.hours_maybe[i] = (1 << 48) - 1          # nothing known: any slot is possible
            self.on_platform[i] = bool(r.get("on_platform"))
            cells.setdefault(h3.latlng_to_cell(r["lat"], r["lon"], H3_RES), []).append(i)
        self.cells = {c: np.array(sorted(v)) for c, v in cells.items()}

        facts = sorted(facts, key=lambda f: (f.restaurant_id, f.dish_id))
        m = len(facts)
        self.d_id = np.fromiter((f.dish_id for f in facts), np.int64, m)
        self.d_rest = np.fromiter((f.restaurant_id for f in facts), np.int64, m)
        self.d_block = np.fromiter((f.block_mask for f in facts), np.uint32, m)
        self.d_name = [O.normalize(f.name) for f in facts]
        self.d_tier = np.fromiter((EVIDENCE_TIER.get(f.evidence, 3) for f in facts), np.int8, m)
        self.d_listed = np.fromiter((bool(getattr(f, "listed", False)) or f.evidence == "truth" for f in facts), bool, m)
        self.d_price = np.fromiter((f.price if f.price is not None else 0.0 for f in facts), float, m)
        self.d_ing = np.full((m, MAX_ING), self.pad, np.int16)
        df = np.zeros(n_ing + 1)
        for j, f in enumerate(facts):
            ids = [self.ing_idx[i] for i in f.ingredients[:MAX_ING]]
            self.d_ing[j, :len(ids)] = ids
            df[ids] += 1
        self.idf = np.log((m + 1) / (df + 1))
        self.idf[self.pad] = 0.0
        self.start = np.searchsorted(self.d_rest, np.arange(n), "left")
        self.end = np.searchsorted(self.d_rest, np.arange(n), "right")
        self.dish_row = {int(d): j for j, d in enumerate(self.d_id)}

    # ---- profile from visit history (pure counting) -------------------------
    def profile(self, block_mask: int, visits: list[int], allergy_mask: int | None = None,
                cuisine_visits=()) -> Profile:
        """visits: restaurant ids the diner went to (resolved transactions and reservations).
        cuisine_visits: (cuisine, price tier or 0) of visits where only that much is known."""
        p = Profile(block_mask=block_mask, allergy_mask=allergy_mask)
        if not visits and not cuisine_visits:
            return p
        tiers = []
        for rid in visits:
            p.cuisine_w[self.cuisine[rid]] += 1
            tiers.append(int(self.tier[rid]))
            p.visits[rid] = p.visits.get(rid, 0) + 1
        for cuisine, tier in cuisine_visits:
            p.cuisine_w[O.CUISINES.index(cuisine)] += 1
            if tier:
                tiers.append(int(tier))
        p.cuisine_w /= len(visits) + len(cuisine_visits)
        if not tiers:
            return p
        p.tier = max(sorted(set(tiers)), key=tiers.count)
        return p

    # ---- query --------------------------------------------------------------
    def recommend(self, profile: Profile, q: Request) -> list[dict]:
        block = profile.block_mask | q.block_mask
        allergy = _allergy(profile) | _allergy(q)
        ring = h3.grid_disk(h3.latlng_to_cell(q.lat, q.lon, H3_RES), int(math.ceil(q.radius_km / CELL_KM)) + 1)
        parts = [self.cells[c] for c in sorted(ring) if c in self.cells]
        if not parts:
            return []
        cand = np.concatenate(parts)
        dist = _km(q.lat, q.lon, self.lat[cand], self.lon[cand])
        keep = dist <= q.radius_km
        if q.cuisines:
            keep &= np.isin(self.cuisine[cand], [O.CUISINES.index(c) for c in q.cuisines])
        if q.exclude_cuisines:
            keep &= ~np.isin(self.cuisine[cand], [O.CUISINES.index(c) for c in q.exclude_cuisines])
        if q.slot >= 0:
            # stated open at that weekday and half-hour; "maybe open" only as a flagged fallback
            dow = (self.today_dow + max(q.day, 0)) % 7
            bit = lambda w: ((w[cand, dow] >> np.uint64(q.slot)) & np.uint64(1)).astype(bool)
            sure = bit(self.hours)
            unconfirmed = set(cand[bit(self.hours_maybe) & ~sure].tolist()) if q.unconfirmed_hours else set()
            keep &= sure | np.isin(cand, list(unconfirmed))
        if q.book:
            keep &= self.on_platform[cand]
        if q.novel and profile.visits:
            keep &= ~np.isin(cand, list(profile.visits))
        cand, dist = cand[keep], dist[keep]
        if not len(cand):
            return []
        want_idx = [self.ing_idx[w] for w in q.want if w in self.ing_idx]
        diet_only = block & ~allergy          # restrictions that are a choice, not a medical need
        check_allergy = bool(q.strict and allergy)
        check_diet = bool(q.strict_diets and diet_only)

        def consider(strict: bool) -> list[dict]:
            found = []
            for rid, d in zip(cand.tolist(), dist.tolist()):
                s, e = self.start[rid], self.end[rid]
                ok = (self.d_block[s:e] & block) == 0
                if strict and check_allergy:
                    ok &= self.d_tier[s:e] <= ALLERGEN_EVIDENCE_MAX_TIER
                if strict and check_diet:
                    # a declaration is about allergens; only an ingredient list says there is no meat
                    ok &= self.d_listed[s:e]
                if q.max_price is not None:
                    ok &= self.d_price[s:e] <= q.max_price
                n_safe = int(ok.sum())
                if want_idx:
                    ok &= np.isin(self.d_ing[s:e], want_idx).any(axis=1)
                if n_safe < MIN_SAFE_DISHES or not ok.any():
                    continue
                rows = np.nonzero(ok)[0] + s
                # dishes to show: best-evidenced first (declared > listed > inferred), then stable id order
                dishes, seen = [], set()
                for j in np.lexsort((self.d_id[rows], self.d_tier[rows])):
                    name = self.d_name[rows[j]]
                    if name not in seen:
                        seen.add(name); dishes.append(int(self.d_id[rows[j]]))
                        if len(dishes) == 3:
                            break
                score = (0.40 * float(profile.cuisine_w[self.cuisine[rid]])
                         + 0.20 * math.tanh(profile.visits.get(rid, 0) / 2)
                         + 0.15 * self.rating[rid] / 5.0
                         + 0.15 * math.exp(-d / 2.5)
                         + 0.10 * (1.0 if profile.tier in (0, int(self.tier[rid])) else 0.4))
                found.append({"restaurant_id": rid, "score": round(score, 6), "distance_km": round(d, 3),
                              "rating": float(self.rating[rid]), "safe_dishes": n_safe, "dishes": dishes})
            return found

        def ranked(rs: list[dict]) -> list[dict]:
            if q.sort == "distance":
                return sorted(rs, key=lambda r: (r["distance_km"], r["restaurant_id"]))
            if q.sort == "rating":
                return sorted(rs, key=lambda r: (-r["rating"], -r["score"], r["restaurant_id"]))
            return sorted(rs, key=lambda r: (-r["score"], r["restaurant_id"]))

        out = ranked(consider(True))
        if check_allergy or check_diet:
            out = [dict(r, evidence="confirmed") for r in out]
            if q.ask_fallback and len(out) < q.k:
                # Not enough restaurants with vouched-for dishes. Rather than an empty list, add
                # restaurants that fit by everything else and look suitable by inferred facts, with
                # no dish shown: the diner is told to confirm with the restaurant.
                have = {r["restaurant_id"] for r in out}
                out += [dict(r, evidence="ask_restaurant", safe_dishes=0, dishes=[])
                        for r in ranked(consider(False)) if r["restaurant_id"] not in have]
        if q.slot >= 0:
            out = [dict(r, hours="unconfirmed" if r["restaurant_id"] in unconfirmed else "confirmed") for r in out]
            out.sort(key=lambda r: r["hours"] == "unconfirmed")     # stable: confirmed hours first
        if q.slot < 0 or self.availability is None:
            return out[:q.k]
        # live availability: ask only for the best candidates, in rank order, until k are found
        final = []
        for r in out:
            rid = r["restaurant_id"]
            if self.on_platform[rid]:
                offers = self.availability.offers(rid, max(q.day, 0), q.slot, q.party)
                if not offers:
                    continue                      # fully booked around that time
                r = dict(r, bookable=True, offered_slots=offers)
            elif q.book:
                continue
            else:
                r = dict(r, bookable=False, offered_slots=[])   # open, walk-in only
            final.append(r)
            if len(final) == q.k:
                break
        return final


def _km(lat1, lon1, lat2, lon2):
    p = math.pi / 180
    a = 0.5 - np.cos((lat2 - lat1) * p) / 2 + math.cos(lat1 * p) * np.cos(lat2 * p) * \
        (1 - np.cos((lon2 - lon1) * p)) / 2
    return 12742 * np.arcsin(np.sqrt(a))


def request_from_intent(lat: float, lon: float, intent: dict, default_radius: float = 5.0, k: int = 10) -> Request:
    block = O.allergens_to_mask(intent.get("exclude_allergens", ()))
    for d in intent.get("diets", ()):
        block |= O.DIETS.get(d, 0)
    return Request(lat, lon, intent.get("radius_km") or default_radius, block,
                   tuple(intent.get("cuisines", ())), tuple(intent.get("exclude_cuisines", ())),
                   intent.get("max_price"), tuple(intent.get("want", ())), intent.get("sort"), k,
                   allergy_mask=O.allergens_to_mask(intent.get("exclude_allergens", ())))


def _allergy(x) -> int:
    return x.block_mask & O.ALL_ALLERGEN_MASK if x.allergy_mask is None else x.allergy_mask


def applied_filters(profile: Profile, q: Request, request_from: str = "request") -> dict:
    """What the system understood and will apply, to be shown back to the diner.

    ``request_from`` says how the request part was obtained: "structured", "rules" or "model".
    Restrictions stored in the profile always apply, whatever the request text said.
    """
    def origin(bit: int, masks) -> list[str]:
        return [n for n, m in zip(("profile", request_from), masks) if m & bit == bit]

    block = profile.block_mask | q.block_mask
    allergy = _allergy(profile) | _allergy(q)
    diet = next((d for d in ("vegan", "vegetarian", "pescatarian") if block & O.DIETS[d] == O.DIETS[d]), None)
    out = {
        "avoid_allergens": [{"id": a, "from": origin(O.BIT[a], (_allergy(profile), _allergy(q)))}
                            for a in O.mask_to_allergens(allergy)],
        "diet": {"id": diet, "from": origin(O.DIETS[diet], (profile.block_mask, q.block_mask))} if diet else None,
        "cuisines": list(q.cuisines), "exclude_cuisines": list(q.exclude_cuisines),
        "max_price": q.max_price, "radius_km": q.radius_km, "must_have": list(q.want), "sort": q.sort,
        "when": None if q.slot < 0 else {"day": max(q.day, 0), "time": f"{q.slot // 2:02d}:{q.slot % 2 * 30:02d}",
                                         "party": q.party, "bookable_only": q.book},
        "request_from": request_from,
    }
    if q.strict_diets and block & ~allergy:
        out["diet_evidence"] = "printed ingredient list only"
    if allergy:
        out["allergen_evidence"] = ("declaration or printed ingredient list only" if q.strict
                                    else "includes dishes inferred from the dish name")
    return out
