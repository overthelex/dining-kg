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

H3_RES = 7
CELL_KM = 2.4          # safe upper bound of the cell-to-cell step at res 7
MAX_ING = 14
MIN_SAFE_DISHES = 3


@dataclass
class Profile:
    block_mask: int = 0
    cuisine_w: np.ndarray = field(default_factory=lambda: np.zeros(len(O.CUISINES)))
    ing_w: np.ndarray | None = None
    tier: int = 0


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


class Index:
    def __init__(self, onto: O.Ontology, restaurants: list[dict], facts):
        """restaurants: dicts with id, cuisine, lat, lon, price_tier, rating. facts: DishFact list."""
        self.onto = onto
        self.ing_idx = {i: n for n, i in enumerate(sorted(onto.ingredients))}
        n_ing = len(self.ing_idx)
        self.pad = n_ing
        n = max(r["id"] for r in restaurants) + 1
        self.lat, self.lon = np.zeros(n), np.zeros(n)
        self.cuisine = np.zeros(n, np.int16)
        self.tier = np.zeros(n, np.int8)
        self.rating = np.zeros(n)
        cells: dict[str, list[int]] = {}
        for r in restaurants:
            i = r["id"]
            self.lat[i], self.lon[i] = r["lat"], r["lon"]
            self.cuisine[i] = O.CUISINES.index(r["cuisine"])
            self.tier[i], self.rating[i] = r["price_tier"], r["rating"]
            cells.setdefault(h3.latlng_to_cell(r["lat"], r["lon"], H3_RES), []).append(i)
        self.cells = {c: np.array(sorted(v)) for c, v in cells.items()}

        facts = sorted(facts, key=lambda f: (f.restaurant_id, f.dish_id))
        m = len(facts)
        self.d_id = np.fromiter((f.dish_id for f in facts), np.int64, m)
        self.d_rest = np.fromiter((f.restaurant_id for f in facts), np.int64, m)
        self.d_block = np.fromiter((f.block_mask for f in facts), np.uint16, m)
        self.d_name = [O.normalize(f.name) for f in facts]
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

    # ---- profile from order history (pure counting) -------------------------
    def profile(self, block_mask: int, history: list[tuple[int, int]]) -> Profile:
        """history: (restaurant_id, dish_id) pairs, oldest first."""
        p = Profile(block_mask=block_mask, ing_w=np.zeros(self.pad + 1))
        if not history:
            return p
        tiers = []
        for rid, did in history:
            p.cuisine_w[self.cuisine[rid]] += 1
            tiers.append(int(self.tier[rid]))
            row = self.dish_row.get(did)
            if row is not None:
                p.ing_w[self.d_ing[row]] += 1
        p.cuisine_w /= len(history)
        p.ing_w = p.ing_w / len(history) * self.idf
        p.ing_w[self.pad] = 0.0
        p.tier = max(sorted(set(tiers)), key=tiers.count)
        return p

    # ---- query --------------------------------------------------------------
    def recommend(self, profile: Profile, q: Request) -> list[dict]:
        block = profile.block_mask | q.block_mask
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
        cand, dist = cand[keep], dist[keep]
        if not len(cand):
            return []
        want_idx = [self.ing_idx[w] for w in q.want if w in self.ing_idx]
        ing_w = profile.ing_w if profile.ing_w is not None else np.zeros(self.pad + 1)
        out = []
        for rid, d in zip(cand.tolist(), dist.tolist()):
            s, e = self.start[rid], self.end[rid]
            ok = (self.d_block[s:e] & block) == 0
            if q.max_price is not None:
                ok &= self.d_price[s:e] <= q.max_price
            n_safe = int(ok.sum())
            if want_idx:
                ok &= np.isin(self.d_ing[s:e], want_idx).any(axis=1)
            n_ok = int(ok.sum())
            if n_safe < MIN_SAFE_DISHES or n_ok == 0:
                continue
            rows = np.nonzero(ok)[0] + s
            scores = ing_w[self.d_ing[rows]].sum(axis=1)
            order, seen = [], set()
            for j in np.lexsort((self.d_id[rows], -scores)):      # best first, one line per dish name
                name = self.d_name[rows[j]]
                if name not in seen:
                    seen.add(name); order.append(int(j))
                    if len(order) == 3:
                        break
            dish_aff = float(scores[order].mean())
            score = (0.40 * float(profile.cuisine_w[self.cuisine[rid]])
                     + 0.25 * math.tanh(dish_aff)
                     + 0.15 * self.rating[rid] / 5.0
                     + 0.10 * math.exp(-d / 2.5)
                     + 0.10 * (1.0 if profile.tier in (0, int(self.tier[rid])) else 0.4))
            out.append({"restaurant_id": rid, "score": round(score, 6), "distance_km": round(d, 3),
                        "rating": float(self.rating[rid]), "safe_dishes": n_safe,
                        "dishes": [int(x) for x in self.d_id[rows][order]]})
        if q.sort == "distance":
            out.sort(key=lambda r: (r["distance_km"], r["restaurant_id"]))
        elif q.sort == "rating":
            out.sort(key=lambda r: (-r["rating"], -r["score"], r["restaurant_id"]))
        else:
            out.sort(key=lambda r: (-r["score"], r["restaurant_id"]))
        return out[:q.k]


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
                   intent.get("max_price"), tuple(intent.get("want", ())), intent.get("sort"), k)
