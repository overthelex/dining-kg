"""Synthetic dining world with ground truth.

Produces (Parquet, in <out>/):
  restaurant.parquet   id, name, chain_id, cuisine, metro, lat, lon, price_tier, rating, fmt
  menu_line.parquet    dish_id, restaurant_id, line            <- the only menu input the system sees
  truth_dish.parquet   dish_id, canon, known_dish, ingredients, true_mask, tags   <- ground truth
  user.parquet         id, metro, lat, lon, allergens, diet, block_mask
  order.parquet        user_id, restaurant_id, dish_id, seq, split(history|holdout)
  request.parquet      id, user_id, lat, lon, kind(structured|text), radius_km, cuisine, text, intent
  menu_delta.parquet   day-2 changes: op(add|remove|reprice|reword), dish_id, restaurant_id, line

Everything is driven by one seed, so the same arguments always give the same world.
"""
from __future__ import annotations

import json
import math
import random
from pathlib import Path

import h3
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from .. import ontology as O
from .queries import make_query

HERE = Path(__file__).parent
H3_RES = 7

METROS = [  # name, lat, lon, weight
    ("New York", 40.74, -73.99, 10), ("Los Angeles", 34.05, -118.25, 8), ("Chicago", 41.88, -87.63, 6),
    ("Houston", 29.76, -95.37, 4), ("Phoenix", 33.45, -112.07, 3), ("Philadelphia", 39.95, -75.17, 3),
    ("San Antonio", 29.42, -98.49, 2), ("San Diego", 32.72, -117.16, 3), ("Dallas", 32.78, -96.80, 4),
    ("Austin", 30.27, -97.74, 3), ("San Francisco", 37.77, -122.42, 5), ("Seattle", 47.61, -122.33, 4),
    ("Denver", 39.74, -104.99, 3), ("Washington", 38.91, -77.04, 4), ("Boston", 42.36, -71.06, 4),
    ("Nashville", 36.16, -86.78, 2), ("Portland", 45.52, -122.68, 2), ("Las Vegas", 36.17, -115.14, 3),
    ("Miami", 25.76, -80.19, 4), ("Atlanta", 33.75, -84.39, 3), ("Minneapolis", 44.98, -93.27, 2),
    ("New Orleans", 29.95, -90.07, 2), ("Detroit", 42.33, -83.05, 2), ("Honolulu", 21.31, -157.86, 1),
    ("Charleston", 32.78, -79.93, 1),
]
FORMATS = [("jsonld", 0.25), ("dash", 0.30), ("prose", 0.20), ("name_only", 0.10), ("declared", 0.15)]
DECL_NAME = {"milk": "Milk", "egg": "Eggs", "peanut": "Peanuts", "tree_nut": "Tree Nuts", "soy": "Soy",
             "gluten": "Wheat", "fish": "Fish", "crustacean": "Shellfish", "mollusc": "Molluscs",
             "sesame": "Sesame", "celery": "Celery", "mustard": "Mustard", "lupin": "Lupin",
             "sulfite": "Sulfites"}
ADJ = ["Grilled", "Roasted", "Crispy", "House-made", "Slow-cooked", "Fresh", "Charred", "Braised",
       "Classic", "Seasonal", "Wood-fired", "Hand-cut"]
NAME_A = ["Golden", "Blue", "Little", "Old", "Urban", "Royal", "Lucky", "Green", "Red", "Silver",
          "Hidden", "Corner", "Salt &", "Wild", "Copper", "Iron", "Velvet", "Sunny", "Grand", "Humble"]
NAME_B = ["Table", "Kitchen", "Spoon", "Garden", "Lantern", "Door", "Fork", "Harbor", "Oven", "Fig",
          "Olive", "Bowl", "Pearl", "Anchor", "Grill", "Market", "Room", "House", "Terrace", "Pantry"]
USER_ALLERGENS = [("peanut", 6), ("tree_nut", 5), ("milk", 6), ("egg", 3), ("gluten", 5), ("crustacean", 5),
                  ("mollusc", 2), ("fish", 3), ("soy", 2), ("sesame", 2), ("mustard", 1), ("celery", 1)]


def load_longtail():
    section, surfaces, dish_rows = None, {}, []
    for raw in (HERE / "longtail.txt").read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            section = line.strip("[]")
        elif section == "surface":
            s, i = [c.strip() for c in line.split("|")]
            surfaces.setdefault(i, []).append(s)
        else:
            dish_rows.append(line)
    return surfaces, O.parse_dish_rows(dish_rows)


def typo(rng: random.Random, word: str) -> str:
    i = rng.randrange(1, len(word) - 1)
    k = rng.random()
    if k < 0.4:
        return word[:i] + word[i + 1:]                       # drop
    if k < 0.8:
        return word[:i] + word[i + 1] + word[i] + word[i + 2:]  # swap
    return word[:i] + rng.choice("aeiou") + word[i + 1:]     # substitute


def weighted(rng: random.Random, pairs):
    r, acc = rng.random() * sum(w for _, w in pairs), 0.0
    for v, w in pairs:
        acc += w
        if r <= acc:
            return v
    return pairs[-1][0]


class World:
    def __init__(self, seed: int = 7):
        self.rng = random.Random(seed)
        self.np = np.random.default_rng(seed)
        self.onto = O.load()
        self.held_surface, self.held_dishes = load_longtail()
        for d in self.held_dishes:
            for i in d.core + d.optional:
                assert i in self.onto.ingredients, (d.name, i)
        for i in self.held_surface:
            assert i in self.onto.ingredients, i
        self.by_cuisine: dict[str, list] = {}
        for known, dishes in ((True, self.onto.dishes), (False, self.held_dishes)):
            for d in dishes:
                self.by_cuisine.setdefault(d.cuisine, []).append((d, known))

    # ---- one menu line ------------------------------------------------------
    def surface(self, ing_id: str, mess: float, tags: set) -> str:
        rng = self.rng
        held = self.held_surface.get(ing_id)
        if held and rng.random() < 0.10 * mess:
            tags.add("heldout_term")
            return rng.choice(held)
        forms = self.onto.ingredients[ing_id].surfaces
        s = forms[0] if rng.random() < 0.6 else rng.choice(forms)
        if rng.random() < 0.04 * mess:
            words = s.split()
            j = rng.randrange(len(words))
            if len(words[j]) >= 5:
                words[j] = typo(rng, words[j])
                tags.add("typo")
                s = " ".join(words)
        return s

    def make_dish(self, cuisine: str, fmt: str, mess: float, tier: int):
        rng = self.rng
        pool = self.by_cuisine[cuisine] if rng.random() < 0.85 else self.by_cuisine[rng.choice(O.CUISINES)]
        known_pool = [p for p in pool if p[1]]
        held_pool = [p for p in pool if not p[1]]
        dish, known = rng.choice(held_pool) if held_pool and rng.random() < 0.18 else rng.choice(known_pool)
        tags: set = set()
        if not known:
            tags.add("heldout_dish")
        name = dish.name if (not dish.aliases or rng.random() < 0.7) else rng.choice(dish.aliases)
        r = rng.random()
        if r < 0.05:
            name = f"Chef's {name}"
        elif r < 0.08:
            name = f"House {name}"
        price = round(dish.price * (0.7 + 0.3 * tier) * rng.uniform(0.9, 1.15) * 2) / 2

        if fmt == "name_only":
            optional, mentioned = [], []
            tags.add("name_only")
        else:
            optional = [i for i in dish.optional if rng.random() < 0.25]
            mentioned = [i for i in dish.core if rng.random() > 0.25] + optional
            if len(mentioned) < len(dish.core) + len(optional):
                tags.add("omitted_core")
            rng.shuffle(mentioned)
        ings = list(dict.fromkeys(dish.core + optional))
        mask = self.onto.mask(ings)
        terms = [self.surface(i, mess, tags) for i in mentioned]

        if fmt == "jsonld":
            line = json.dumps({"@type": "MenuItem", "name": name, "description": ", ".join(terms),
                               "offers": {"@type": "Offer", "price": f"{price:.2f}", "priceCurrency": "USD"}},
                              ensure_ascii=False)
        elif fmt == "name_only":
            line = f"{name} {'.' * rng.randint(3, 12)} {price:.2f}"
        elif fmt == "prose" and len(terms) >= 2:
            body = f"{rng.choice(ADJ)} {terms[0]} with {', '.join(terms[1:-1]) + ' and ' if len(terms) > 2 else ''}{terms[-1]}"
            line = f"{name}. {body}. {price:g}"
        else:
            sep = rng.choice([" - ", " — ", " | "])
            line = f"{name}{sep}{', '.join(terms)}" if terms else name
            if fmt == "declared":
                names = [DECL_NAME[a] for a in O.mask_to_allergens(mask)]
                line += f" (Contains: {', '.join(names)})" if names else " (Allergens: none)"
                tags.add("declared")
            line += f"  ${price:g}"
        return line, dish.name, known, ings, mask, tags, price

    # ---- restaurants and menus ---------------------------------------------
    def build(self, n_restaurants: int, n_users: int, n_requests: int, out: Path) -> dict:
        rng = self.rng
        out.mkdir(parents=True, exist_ok=True)
        weights = np.array([m[3] for m in METROS], float)
        metro_idx = self.np.choice(len(METROS), n_restaurants, p=weights / weights.sum())
        lat = np.array([METROS[m][1] for m in metro_idx]) + self.np.normal(0, 0.06, n_restaurants)
        lon = np.array([METROS[m][2] for m in metro_idx]) + self.np.normal(0, 0.075, n_restaurants)

        n_chains = max(1, n_restaurants // 160)
        chains = {}
        R = {k: [] for k in ("id", "name", "chain_id", "cuisine", "metro", "lat", "lon", "price_tier", "rating", "fmt")}
        L = {k: [] for k in ("dish_id", "restaurant_id", "line")}
        T = {k: [] for k in ("dish_id", "canon", "known_dish", "ingredients", "true_mask", "tags", "price")}
        self.rest_dishes: list[list[int]] = []
        self.rest_meta: list[tuple] = []
        dish_id = 0
        for rid in range(n_restaurants):
            chain_id = rng.randrange(n_chains) if rng.random() < 0.25 else -1
            if chain_id >= 0 and chain_id in chains:
                cuisine, tier, fmt, menu, cname = chains[chain_id]
                name = cname
            else:
                cuisine = rng.choice(O.CUISINES)
                tier = weighted(rng, [(1, 3), (2, 4), (3, 2), (4, 1)])
                fmt = weighted(rng, FORMATS)
                mess = rng.random() ** 0.7 * 1.6
                seen, menu = set(), []
                for _ in range(rng.randint(18, 40)):
                    item = self.make_dish(cuisine, fmt, mess, tier)
                    if item[0] not in seen:
                        seen.add(item[0]); menu.append(item)
                name = f"{rng.choice(NAME_A)} {rng.choice(NAME_B)}"
                if chain_id >= 0:
                    chains[chain_id] = (cuisine, tier, fmt, menu, name)
            rating = round(min(5.0, max(2.5, rng.gauss(4.1, 0.45))), 1)
            for k, v in zip(R, (rid, name, chain_id, cuisine, METROS[metro_idx[rid]][0], float(lat[rid]),
                                float(lon[rid]), tier, rating, fmt)):
                R[k].append(v)
            ids = []
            for line, canon, known, ings, mask, tags, price in menu:
                L["dish_id"].append(dish_id); L["restaurant_id"].append(rid); L["line"].append(line)
                for k, v in zip(T, (dish_id, canon, known, ings, mask, sorted(tags), price)):
                    T[k].append(v)
                ids.append(dish_id); dish_id += 1
            self.rest_dishes.append(ids)
            self.rest_meta.append((cuisine, tier, rating))
        pq.write_table(pa.table(R), out / "restaurant.parquet")
        pq.write_table(pa.table(L), out / "menu_line.parquet")
        pq.write_table(pa.table(T), out / "truth_dish.parquet")

        # ---- day-2 menu changes (incremental ingest test) -------------------
        D = {k: [] for k in ("op", "dish_id", "restaurant_id", "line")}
        for rid in rng.sample(range(n_restaurants), max(1, n_restaurants * 3 // 100)):
            cuisine, tier, _ = self.rest_meta[rid]
            for _ in range(rng.randint(1, 4)):
                op = weighted(rng, [("reprice", 6), ("add", 2), ("remove", 1), ("reword", 1)])
                did = rng.choice(self.rest_dishes[rid])
                line = L["line"][did]
                if op == "reprice":
                    p = T["price"][did]
                    new = round(p * rng.uniform(1.03, 1.12) * 2) / 2
                    for a, b in ((f"{p:.2f}", f"{new:.2f}"), (f"{p:g}", f"{new:g}")):
                        if a in line:
                            line = line[::-1].replace(a[::-1], b[::-1], 1)[::-1]
                            break
                elif op in ("add", "reword"):
                    line = self.make_dish(cuisine, R["fmt"][rid], 1.0, tier)[0]
                    if op == "add":
                        did = -1
                D["op"].append(op); D["dish_id"].append(did); D["restaurant_id"].append(rid)
                D["line"].append("" if op == "remove" else line)
        pq.write_table(pa.table(D), out / "menu_delta.parquet")

        # ---- users, orders, requests ---------------------------------------
        cells: dict[str, list[int]] = {}
        for rid in range(n_restaurants):
            cells.setdefault(h3.latlng_to_cell(lat[rid], lon[rid], H3_RES), []).append(rid)
        ing_ids = [i for i, g in self.onto.ingredients.items() if g.surfaces and not i.endswith("_any")]
        U = {k: [] for k in ("id", "metro", "lat", "lon", "allergens", "diet", "block_mask")}
        Od = {k: [] for k in ("user_id", "restaurant_id", "dish_id", "seq", "split")}
        true_mask, true_ings = T["true_mask"], T["ingredients"]
        for uid in range(n_users):
            m = METROS[int(self.np.choice(len(METROS), p=weights / weights.sum()))]
            ulat, ulon = m[1] + rng.gauss(0, 0.045), m[2] + rng.gauss(0, 0.055)
            allergens = []
            if rng.random() < 0.35:
                allergens = sorted({weighted(rng, USER_ALLERGENS) for _ in range(rng.choice([1, 1, 1, 2, 2, 3]))})
            diet = weighted(rng, [("", 88), ("vegetarian", 7), ("vegan", 3), ("pescatarian", 2)])
            block = O.allergens_to_mask(allergens) | O.DIETS.get(diet, 0)
            for k, v in zip(U, (uid, m[0], ulat, ulon, allergens, diet, block)):
                U[k].append(v)
            # hidden taste: a few favourite cuisines and ingredients, preferred price tier
            fav_c = {c: w for c, w in zip(rng.sample(O.CUISINES, 3), (1.0, 0.5, 0.25))}
            fav_i = set(rng.sample(ing_ids, 10))
            fav_t = weighted(rng, [(1, 3), (2, 4), (3, 2), (4, 1)])
            cand, wts = [], []
            for cell in h3.grid_disk(h3.latlng_to_cell(ulat, ulon, H3_RES), 3):
                for rid in cells.get(cell, ()):
                    d = _km(ulat, ulon, lat[rid], lon[rid])
                    cuisine, tier, rating = self.rest_meta[rid]
                    w = (0.05 + fav_c.get(cuisine, 0.0)) * math.exp(-d / 2.5) * (rating / 5) ** 2 \
                        * (1.0 if tier == fav_t else 0.4)
                    cand.append(rid); wts.append(w)
            if not cand:
                continue
            picks = rng.choices(cand, weights=wts, k=30)
            seq = 0
            for rid in picks:
                safe = [d for d in self.rest_dishes[rid] if not (true_mask[d] & block)]
                if not safe:
                    continue
                dw = [1 + 3 * len(fav_i.intersection(true_ings[d])) for d in safe]
                did = rng.choices(safe, weights=dw, k=1)[0]
                Od["user_id"].append(uid); Od["restaurant_id"].append(rid); Od["dish_id"].append(did)
                Od["seq"].append(seq); Od["split"].append("history" if seq < 20 else "holdout")
                seq += 1
        pq.write_table(pa.table(U), out / "user.parquet")
        pq.write_table(pa.table(Od), out / "order.parquet")

        Q = {k: [] for k in ("id", "user_id", "lat", "lon", "kind", "radius_km", "cuisine", "text", "intent",
                             "hard_slots")}
        for qid in range(n_requests):
            uid = rng.randrange(n_users)
            qlat, qlon = U["lat"][uid] + rng.gauss(0, 0.01), U["lon"][uid] + rng.gauss(0, 0.012)
            if rng.random() < 0.70:
                row = (qid, uid, qlat, qlon, "structured", rng.choice([2.0, 3.0, 5.0, 8.0]),
                       rng.choice(O.CUISINES) if rng.random() < 0.3 else "", "", "", 0)
            else:
                text, intent, hard = make_query(rng)
                row = (qid, uid, qlat, qlon, "text", 5.0, "", text, json.dumps(intent, sort_keys=True), hard)
            for k, v in zip(Q, row):
                Q[k].append(v)
        pq.write_table(pa.table(Q), out / "request.parquet")

        stats = {"restaurants": n_restaurants, "dishes": dish_id, "users": n_users,
                 "orders": len(Od["user_id"]), "requests": n_requests, "menu_delta_ops": len(D["op"]),
                 "chains": len(chains)}
        (out / "stats.json").write_text(json.dumps(stats, indent=2))
        return stats


def _km(lat1, lon1, lat2, lon2) -> float:
    p = math.pi / 180
    a = 0.5 - math.cos((lat2 - lat1) * p) / 2 + math.cos(lat1 * p) * math.cos(lat2 * p) * \
        (1 - math.cos((lon2 - lon1) * p)) / 2
    return 12742 * math.asin(math.sqrt(a))


def generate(out: str | Path, restaurants: int = 50_000, users: int = 20_000, requests: int = 20_000,
             seed: int = 7) -> dict:
    return World(seed).build(restaurants, users, requests, Path(out))
