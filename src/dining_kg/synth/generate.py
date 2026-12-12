"""Synthetic dining world with ground truth.

Produces (Parquet, in <out>/):
  restaurant.parquet   id, name, chain_id, cuisine, metro, lat, lon, price_tier, rating, fmt,
                       hours_text (as printed), on_platform (takes bookings through the platform)
  truth_hours.parquet  restaurant_id, week (7 x 48-bit masks of half-hour slots)   <- ground truth
  menu_line.parquet    dish_id, restaurant_id, line            <- the only menu input the system sees
  truth_dish.parquet   dish_id, canon, known_dish, ingredients, true_mask, tags   <- ground truth
  user.parquet         id, metro, lat, lon, allergens, diet, block_mask
  transaction.parquet  id, user_id, descriptor, amount, day, hour     <- card statement lines, no restaurant id
  reservation.parquet  id, user_id, restaurant_id, day, hour, party_size
  truth_visit.parquet  user_id, seq, restaurant_id, transaction_id, reservation_id, split(history|holdout)
  request.parquet      id, user_id, lat, lon, kind(structured|text), radius_km, cuisine, text, intent
  menu_delta.parquet   day-2 changes: op(add|remove|reprice|reword), dish_id, restaurant_id, line

Everything is driven by one seed, so the same arguments always give the same world.
"""
from __future__ import annotations

import hashlib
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
OWNERS = ["Maria", "Luca", "Kenji", "Rosa", "Sam", "Nina", "Omar", "Lena", "Joe", "Ana", "Theo", "Mei",
          "Raj", "Sofia", "Hugo", "Ivy", "Dario", "Yuki", "Carmen", "Felix", "Priya", "Marco", "Elena", "Tariq"]
SUFFIX = {"italian": ["Trattoria", "Osteria", "Pizzeria"], "japanese": ["Sushi", "Izakaya", "Ramen"],
          "mexican": ["Cantina", "Taqueria", "Cocina"], "indian": ["Tandoor", "Curry House"],
          "thai": ["Thai Kitchen", "Noodle Bar"], "chinese": ["Dumpling House", "Wok", "BBQ"],
          "french": ["Bistro", "Brasserie"], "american": ["Diner", "Grill", "Smokehouse"],
          "mediterranean": ["Mezze", "Taverna"], "seafood": ["Oyster Bar", "Fish House"],
          "vegan": ["Greens", "Plant Kitchen"]}
STATE = {"New York": "NY", "Los Angeles": "CA", "Chicago": "IL", "Houston": "TX", "Phoenix": "AZ",
         "Philadelphia": "PA", "San Antonio": "TX", "San Diego": "CA", "Dallas": "TX", "Austin": "TX",
         "San Francisco": "CA", "Seattle": "WA", "Denver": "CO", "Washington": "DC", "Boston": "MA",
         "Nashville": "TN", "Portland": "OR", "Las Vegas": "NV", "Miami": "FL", "Atlanta": "GA",
         "Minneapolis": "MN", "New Orleans": "LA", "Detroit": "MI", "Honolulu": "HI", "Charleston": "SC"}
CATEGORY_CUISINE = [  # first keyword found in the real place category decides the cuisine
    ("vegan", "vegan"), ("vegetarian", "vegan"), ("sushi", "japanese"), ("japanese", "japanese"),
    ("ramen", "japanese"), ("italian", "italian"), ("pizza", "italian"), ("pasta", "italian"),
    ("mexican", "mexican"), ("taco", "mexican"), ("burrito", "mexican"), ("tex_mex", "mexican"),
    ("latin", "mexican"), ("indian", "indian"), ("pakistani", "indian"), ("thai", "thai"),
    ("vietnamese", "thai"), ("chinese", "chinese"), ("korean", "chinese"), ("dim_sum", "chinese"),
    ("asian", "chinese"), ("noodle", "chinese"), ("french", "french"), ("bistro", "french"),
    ("brasserie", "french"), ("seafood", "seafood"), ("fish", "seafood"), ("mediterranean", "mediterranean"),
    ("greek", "mediterranean"), ("middle_eastern", "mediterranean"), ("lebanese", "mediterranean"),
    ("turkish", "mediterranean"), ("falafel", "mediterranean"), ("halal", "mediterranean"),
    ("american", "american"), ("burger", "american"), ("barbecue", "american"), ("bbq", "american"),
    ("steak", "american"), ("diner", "american"), ("breakfast", "american"), ("brunch", "american"),
    ("sandwich", "american"), ("chicken", "american"), ("fast_food", "american"), ("deli", "american"),
    ("southern", "american"), ("soul", "american"), ("cajun", "american"), ("texmex", "mexican"),
    ("cuban", "mexican"), ("peruvian", "mexican"), ("salvadoran", "mexican"), ("dominican", "mexican"),
    ("colombian", "mexican"), ("brazilian", "mexican"), ("caribbean", "mexican"), ("jamaican", "mexican"),
    ("spanish", "mediterranean"), ("tapas", "mediterranean"), ("kosher", "mediterranean"),
    ("poke", "seafood"), ("hawaiian", "seafood"), ("filipino", "chinese"), ("health_food", "vegan"),
    ("salad", "vegan"), ("bagel", "american"), ("bakery", "american"), ("cafe", "american"),
    ("delicatessen", "american"), ("hot_dog", "american"), ("comfort", "american"), ("pancake", "american"),
    ("gastropub", "american"), ("bar_and_grill", "american"), ("food_truck", "american"),
]
PROCESSORS = [("", 55), ("TST* ", 18), ("SQ *", 15), ("CKE*", 4), ("PY *", 4), ("IN *", 4)]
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


def _fmt_time(rng_style: int, minutes: int) -> str:
    h, m = (minutes // 60) % 24, minutes % 60
    if rng_style == 1:                               # 24h, OpenStreetMap style
        return f"{h:02d}:{m:02d}"
    ap = "am" if h < 12 else "pm"
    return f"{(h - 1) % 12 + 1}{':%02d' % m if m else ''}{ap}"


def make_hours(rng: random.Random, tier: int):
    """-> (text as a restaurant would print it, truth week of 48-bit masks). Some texts are
    deliberately outside what the hours parser understands."""
    r = rng.random()
    if r < 0.03:
        return "Open 24 hours", [(1 << 48) - 1] * 7
    lunch = rng.random() < (0.75 if tier <= 2 else 0.35)
    open_m = rng.choice([660, 690, 720]) if lunch else rng.choice([1020, 1050, 1080])
    close_wk = rng.choice([1260, 1290, 1320, 1380])
    close_we = close_wk + rng.choice([0, 60, 120, 180])
    closed_day = rng.choice([0, 0, 1, 6]) if rng.random() < 0.35 else None
    split = lunch and tier >= 3 and rng.random() < 0.5
    week = [0] * 7

    def fill(d, a, b):
        for slot in range(a // 30, b // 30):
            week[(d + slot // 48) % 7] |= 1 << (slot % 48)
    for d in range(7):
        if d == closed_day:
            continue
        end = close_we if d in (4, 5) else close_wk
        if split:
            fill(d, open_m, 900); fill(d, 1050, end)
        else:
            fill(d, open_m, end)
    if r < 0.15:                                      # free prose: the parser must refuse it
        bare = lambda x: f"{(x // 60 - 1) % 12 + 1}{':30' if x % 60 else ''}"
        txt = rng.choice([
            f"{'Lunch & dinner' if lunch else 'Dinner'} {'nightly' if closed_day is None else 'most nights'} from {bare(open_m)}",
            f"Kitchen closes at {bare(close_wk)}, later on weekends",
            f"Open {'every day' if closed_day is None else 'six days a week'} until late"])
        return txt, week
    style = 1 if rng.random() < 0.3 else 0
    names = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"] if style else ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    sep = "-"

    def span(a, b):
        t = lambda x: _fmt_time(style, x)
        if split:
            return f"{t(a)}{sep}{t(900)}, {t(1050)}{sep}{t(b)}"
        return f"{t(a)}{sep}{t(b)}"
    groups = []                                        # consecutive days with the same hours
    for d in range(7):
        val = "closed" if d == closed_day else span(open_m, close_we if d in (4, 5) else close_wk)
        if groups and groups[-1][2] == val and groups[-1][1] == d - 1:
            groups[-1][1] = d
        else:
            groups.append([d, d, val])
    if len(groups) == 1 and not style:
        return f"Daily {groups[0][2]}", week
    parts = [f"{names[a] if a == b else names[a] + '-' + names[b]} {v}" for a, b, v in groups]
    return "; ".join(parts), week


def descriptor(rng: random.Random, name: str, metro: str, state: str, is_chain: bool) -> str:
    """A card-statement line for a restaurant, with the mess real statements have."""
    r = rng.random()
    if r < 0.04:                                   # delivery aggregator: the merchant is not named at all
        return rng.choice(["UBER   *EATS", "UBER EATS PENDING"]) + " HELP.UBER.COM CA"
    base = "".join(c for c in name.upper() if c.isalnum() or c in " &")
    if rng.random() < 0.08:                        # vowels squeezed out of long words
        base = " ".join(w[0] + "".join(c for c in w[1:] if c not in "AEIOU") if len(w) > 6 else w
                        for w in base.split())
    if r < 0.10:
        return f"{rng.choice(['DD *DOORDASH ', 'GRUBHUB*'])}{base[:14].strip()} {state}"
    base = base[:22].strip()
    if is_chain and rng.random() < 0.6:
        base = f"{base[:17].strip()} #{rng.randint(1, 9999):04d}"
    return f"{weighted(rng, PROCESSORS)}{base} {metro.upper()[:13]} {state}"


def cuisine_of(category: str, alts=()) -> str | None:
    for text in [category or "", *(alts or ())]:
        for kw, cuisine in CATEGORY_CUISINE:
            if kw in text:
                return cuisine
    return None


class World:
    def __init__(self, seed: int = 7, ingredient_lists: float = 0.0):
        self.rng = random.Random(seed)
        self.seed, self.ingredient_lists = seed, ingredient_lists
        self.rng_n = random.Random(seed * 1000 + 3)   # restaurant names
        self.rng_u = random.Random(seed * 1000 + 1)   # diners and their visits
        self.rng_q = random.Random(seed * 1000 + 2)   # requests
        self.rng_h = random.Random(seed * 1000 + 4)   # opening hours, platform membership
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

    def make_dish(self, cuisine: str, fmt: str, mess: float, tier: int, same_as: tuple | None = None):
        """same_as = (canonical dish name, name as printed, price): the same dish under the same name and
        price with its optional ingredients drawn again (a recipe change). Not given: a new dish."""
        rng = self.rng
        tags: set = set()
        if same_as:
            canon, name, price = same_as
            dish, known = next(p for pool in self.by_cuisine.values() for p in pool if p[0].name == canon)
        else:
            pool = self.by_cuisine[cuisine] if rng.random() < 0.85 else self.by_cuisine[rng.choice(O.CUISINES)]
            known_pool = [p for p in pool if p[1]]
            held_pool = [p for p in pool if not p[1]]
            dish, known = rng.choice(held_pool) if held_pool and rng.random() < 0.18 else rng.choice(known_pool)
        if not known:
            tags.add("heldout_dish")
        if not same_as:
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

    def listed(self, key: str, item):
        """Some restaurants print the full ingredient list of every dish ("Ingredients: ...").

        Decided per restaurant (per chain) by a hash, and rendered with its own random stream, so a
        world with ``ingredient_lists=0`` is unchanged and the other restaurants are identical."""
        h = int(hashlib.sha256(f"{self.seed}|{key}".encode()).hexdigest(), 16)
        if not self.ingredient_lists or (h % 10_000) / 10_000 >= self.ingredient_lists:
            return item
        line, canon, known, ings, mask, tags, price = item
        from ..parsers.menu import MenuParser
        name = MenuParser.split_line(line)[0]
        rng = random.Random(f"{h}|{line}")
        keep, terms = {"listed"} | (tags & {"heldout_dish"}), []
        for i in ings:
            held = self.held_surface.get(i)
            if held and rng.random() < 0.10:
                keep.add("heldout_term"); terms.append(rng.choice(held))
            else:
                forms = self.onto.ingredients[i].surfaces
                terms.append(forms[0] if rng.random() < 0.7 else rng.choice(forms))
        return f"{name} — Ingredients: {', '.join(terms)}  ${price:g}", canon, known, ings, mask, keep, price

    # ---- restaurants and menus ---------------------------------------------
    def build(self, n_restaurants: int, n_users: int, n_requests: int, out: Path,
              places: Path | None = None) -> dict:
        rng = self.rng
        out.mkdir(parents=True, exist_ok=True)
        real = None
        if places:
            # real geography: every real eating place of whole metros, so density is real
            rows = pq.read_table(places).to_pylist()
            by_metro: dict[str, list] = {}
            for r in rows:
                by_metro.setdefault(r["metro"], []).append(r)
            real = []
            for m in sorted(by_metro, key=lambda m: (len(by_metro[m]), m)):   # small metros first, whole metros only
                if real and len(real) + len(by_metro[m]) > n_restaurants:
                    continue
                real += by_metro[m]
            n_restaurants = len(real)
            lat = np.array([r["lat"] for r in real]); lon = np.array([r["lon"] for r in real])
            metro_names = [r["metro"] for r in real]
            # a real name seen 4+ times is a chain: those places share one menu
            counts: dict[str, int] = {}
            for r in real:
                counts[O.normalize(r["name"] or "")] = counts.get(O.normalize(r["name"] or ""), 0) + 1
            chain_names = {n: i for i, n in enumerate(sorted(n for n, c in counts.items() if n and c >= 4))}
        else:
            weights = np.array([m[3] for m in METROS], float)
            metro_idx = self.np.choice(len(METROS), n_restaurants, p=weights / weights.sum())
            lat = np.array([METROS[m][1] for m in metro_idx]) + self.np.normal(0, 0.06, n_restaurants)
            lon = np.array([METROS[m][2] for m in metro_idx]) + self.np.normal(0, 0.075, n_restaurants)
            metro_names = [METROS[m][0] for m in metro_idx]

        n_chains = max(1, n_restaurants // 160)
        chains = {}
        R = {k: [] for k in ("id", "name", "chain_id", "cuisine", "metro", "lat", "lon", "price_tier", "rating", "fmt",
                             "hours_text", "on_platform")}
        HW = {"restaurant_id": [], "week": []}
        L = {k: [] for k in ("dish_id", "restaurant_id", "line")}
        T = {k: [] for k in ("dish_id", "canon", "known_dish", "ingredients", "true_mask", "tags", "price")}
        self.rest_dishes: list[list[int]] = []
        self.rest_meta: list[tuple] = []
        dish_id = 0
        for rid in range(n_restaurants):
            if real:
                rname = real[rid]["name"] or f"Restaurant {rid}"
                chain_id = chain_names.get(O.normalize(rname), -1)
            else:
                chain_id = rng.randrange(n_chains) if rng.random() < 0.25 else -1
            if chain_id >= 0 and chain_id in chains:
                cuisine, tier, fmt, menu, cname = chains[chain_id]
                name = cname
            else:
                cuisine = rng.choice(O.CUISINES)
                if real:
                    cuisine = cuisine_of(real[rid]["category"], real[rid]["alt_categories"]) or \
                        weighted(rng, [("american", 5), *[(c, 1) for c in O.CUISINES if c != "american"]])
                tier = weighted(rng, [(1, 3), (2, 4), (3, 2), (4, 1)])
                fmt = weighted(rng, FORMATS)
                mess = rng.random() ** 0.7 * 1.6
                seen, menu = set(), []
                for _ in range(rng.randint(18, 40)):
                    item = self.make_dish(cuisine, fmt, mess, tier)
                    if item[0] not in seen:
                        seen.add(item[0]); menu.append(item)
                name = f"{rng.choice(NAME_A)} {rng.choice(NAME_B)}"
                if real:
                    name = rname
                else:
                    if self.rng_n.random() < 0.4:
                        name = f"{self.rng_n.choice(OWNERS)}'s {name}"
                    if self.rng_n.random() < 0.7:
                        name = f"{name} {self.rng_n.choice(SUFFIX[cuisine])}"
                if chain_id >= 0:
                    chains[chain_id] = (cuisine, tier, fmt, menu, name)
            rating = round(min(5.0, max(2.5, rng.gauss(4.1, 0.45))), 1)
            for k, v in zip(R, (rid, name, chain_id, cuisine, metro_names[rid], float(lat[rid]),
                                float(lon[rid]), tier, rating, fmt, None, None)):
                R[k].append(v)
            R["hours_text"][-1], week = make_hours(self.rng_h, tier)
            # pricier places are far more often on a reservation platform
            R["on_platform"][-1] = self.rng_h.random() < (0.10, 0.30, 0.65, 0.85)[tier - 1]
            HW["restaurant_id"].append(rid); HW["week"].append(week)
            ids = []
            lkey = f"chain{chain_id}" if chain_id >= 0 else f"r{rid}"
            for line, canon, known, ings, mask, tags, price in (self.listed(lkey, it) for it in menu):
                L["dish_id"].append(dish_id); L["restaurant_id"].append(rid); L["line"].append(line)
                for k, v in zip(T, (dish_id, canon, known, ings, mask, sorted(tags), price)):
                    T[k].append(v)
                ids.append(dish_id); dish_id += 1
            self.rest_dishes.append(ids)
            self.rest_meta.append((cuisine, tier, rating))
        pq.write_table(pa.table(R), out / "restaurant.parquet")
        pq.write_table(pa.table(HW), out / "truth_hours.parquet")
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

        # ---- diners, visits (card transactions + reservations), requests ----
        urng = self.rng_u
        cells: dict[str, list[int]] = {}
        for rid in range(n_restaurants):
            cells.setdefault(h3.latlng_to_cell(lat[rid], lon[rid], H3_RES), []).append(rid)
        by_metro_r: dict[str, list[int]] = {}
        for rid, m in enumerate(metro_names):
            by_metro_r.setdefault(m, []).append(rid)
        metro_list = sorted(by_metro_r)
        metro_w = [len(by_metro_r[m]) for m in metro_list]
        U = {k: [] for k in ("id", "metro", "lat", "lon", "allergens", "diet", "block_mask")}
        Tx = {k: [] for k in ("id", "user_id", "descriptor", "amount", "day", "hour")}
        Rs = {k: [] for k in ("id", "user_id", "restaurant_id", "day", "hour", "party_size")}
        Vt = {k: [] for k in ("user_id", "seq", "restaurant_id", "transaction_id", "reservation_id", "split")}
        true_mask, price = T["true_mask"], T["price"]
        for uid in range(n_users):
            metro = urng.choices(metro_list, weights=metro_w, k=1)[0]
            anchor = urng.choice(by_metro_r[metro])          # people live where restaurants are
            ulat, ulon = lat[anchor] + urng.gauss(0, 0.012), lon[anchor] + urng.gauss(0, 0.015)
            allergens = []
            if urng.random() < 0.35:
                allergens = sorted({weighted(urng, USER_ALLERGENS) for _ in range(urng.choice([1, 1, 1, 2, 2, 3]))})
            diet = weighted(urng, [("", 88), ("vegetarian", 7), ("vegan", 3), ("pescatarian", 2)])
            block = O.allergens_to_mask(allergens) | O.DIETS.get(diet, 0)
            for k, v in zip(U, (uid, metro, float(ulat), float(ulon), allergens, diet, block)):
                U[k].append(v)
            # hidden taste: favourite cuisines, a preferred price tier, a few regular places
            fav_c = {c: w for c, w in zip(urng.sample(O.CUISINES, 3), (1.0, 0.5, 0.25))}
            fav_t = weighted(urng, [(1, 3), (2, 4), (3, 2), (4, 1)])
            lunch_share = urng.random() * 0.6
            cand, wts = [], []
            for cell in h3.grid_disk(h3.latlng_to_cell(ulat, ulon, H3_RES), 3):
                for rid in cells.get(cell, ()):
                    d = _km(ulat, ulon, lat[rid], lon[rid])
                    cuisine, tier, rating = self.rest_meta[rid]
                    cand.append(rid)
                    wts.append((0.05 + fav_c.get(cuisine, 0.0)) * math.exp(-d / 2.5) * (rating / 5) ** 2
                               * (1.0 if tier == fav_t else 0.4))
            if not cand:
                continue
            regulars = urng.choices(cand, weights=wts, k=3)
            seq = 0
            days = sorted(urng.randrange(365) for _ in range(30))
            for n_visit in range(30):
                rid = urng.choice(regulars) if urng.random() < 0.25 else urng.choices(cand, weights=wts, k=1)[0]
                safe = [d for d in self.rest_dishes[rid] if not (true_mask[d] & block)]
                if not safe:
                    continue
                party = urng.choice([1, 2, 2, 2, 3, 4, 6])
                bill = sum(price[urng.choice(safe)] * urng.uniform(1.2, 1.9) for _ in range(party))
                amount = round(bill * 1.0875 * urng.uniform(1.15, 1.25), 2)       # tax, tip
                hour = urng.choice([12, 13]) if urng.random() < lunch_share else urng.choice([18, 19, 20, 21])
                r, tid, resid = urng.random(), -1, -1
                if r < 0.95:                       # paid with the card
                    tid = len(Tx["id"])
                    meta_name, meta_chain = R["name"][rid], R["chain_id"][rid]
                    for k, v in zip(Tx, (tid, uid, descriptor(urng, meta_name, metro_names[rid],
                                                              STATE.get(metro_names[rid], "US"), meta_chain >= 0),
                                         amount, days[n_visit], hour)):
                        Tx[k].append(v)
                if r >= 0.75:                      # booked through the reservation platform
                    resid = len(Rs["id"])
                    for k, v in zip(Rs, (resid, uid, rid, days[n_visit], hour, party)):
                        Rs[k].append(v)
                for k, v in zip(Vt, (uid, seq, rid, tid, resid, "history" if seq < 20 else "holdout")):
                    Vt[k].append(v)
                seq += 1
        pq.write_table(pa.table(U), out / "user.parquet")
        pq.write_table(pa.table(Tx), out / "transaction.parquet")
        pq.write_table(pa.table(Rs), out / "reservation.parquet")
        pq.write_table(pa.table(Vt), out / "truth_visit.parquet")

        qrng = self.rng_q
        Q = {k: [] for k in ("id", "user_id", "lat", "lon", "kind", "radius_km", "cuisine", "text", "intent",
                             "hard_slots", "day", "slot", "party", "book")}
        for qid in range(n_requests):
            uid = qrng.randrange(n_users)
            qlat, qlon = U["lat"][uid] + qrng.gauss(0, 0.01), U["lon"][uid] + qrng.gauss(0, 0.012)
            if qrng.random() < 0.70:
                row = (qid, uid, qlat, qlon, "structured", qrng.choice([2.0, 3.0, 5.0, 8.0]),
                       qrng.choice(O.CUISINES) if qrng.random() < 0.3 else "", "", "", 0)
            else:
                text, intent, hard = make_query(qrng)
                row = (qid, uid, qlat, qlon, "text", 5.0, "", text, json.dumps(intent, sort_keys=True), hard)
            # date, time and party size come from pickers in the app, never from text
            if qrng.random() < 0.6:
                when = (qrng.randrange(14), qrng.choice([24, 25, 26, 36, 37, 38, 39, 40, 41, 42]),
                        qrng.choice([1, 2, 2, 2, 3, 4, 6]), qrng.random() < 0.5)
            else:
                when = (-1, -1, 2, False)
            for k, v in zip(Q, (*row, *when)):
                Q[k].append(v)
        pq.write_table(pa.table(Q), out / "request.parquet")

        stats = {"restaurants": n_restaurants, "dishes": dish_id, "users": n_users,
                 "visits": len(Vt["user_id"]), "transactions": len(Tx["id"]), "reservations": len(Rs["id"]),
                 "requests": n_requests, "real_places": bool(real), "menu_delta_ops": len(D["op"]),
                 "chains": len(chains)}
        (out / "stats.json").write_text(json.dumps(stats, indent=2))
        return stats


def _km(lat1, lon1, lat2, lon2) -> float:
    p = math.pi / 180
    a = 0.5 - math.cos((lat2 - lat1) * p) / 2 + math.cos(lat1 * p) * math.cos(lat2 * p) * \
        (1 - math.cos((lon2 - lon1) * p)) / 2
    return 12742 * math.asin(math.sqrt(a))


def generate(out: str | Path, restaurants: int = 50_000, users: int = 20_000, requests: int = 20_000,
             seed: int = 7, places: str | Path | None = None, ingredient_lists: float = 0.0) -> dict:
    """ingredient_lists: share of restaurants (chains count once) that print full ingredient lists."""
    return World(seed, ingredient_lists).build(restaurants, users, requests, Path(out), Path(places) if places else None)
