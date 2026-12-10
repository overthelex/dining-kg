"""Ingredient/allergen knowledge graph, compiled to bitmasks.

The graph is small (hundreds of nodes here, 10^4-10^5 in production) and is
*compiled*: the transitive closure over ``is_a`` and ``made_of`` edges is
materialised once into a 16-bit mask per ingredient. Everything on the hot path
(ingest and query) then works with integer masks, never with graph traversal.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).parent

ALLERGENS = [
    "milk", "egg", "peanut", "tree_nut", "soy", "gluten", "fish", "crustacean",
    "mollusc", "sesame", "celery", "mustard", "lupin", "sulfite",
]
BIT = {a: 1 << i for i, a in enumerate(ALLERGENS)}
MEAT_BIT = 1 << 14      # diet bit: meat
ANIMAL_BIT = 1 << 15    # diet bit: non-allergen animal product (honey)
ALLERGEN_MASK = (1 << 14) - 1
# Regional allergens live above the diet bits so that the EU-14 layout never moves.
REGIONAL_ALLERGENS = ["buckwheat"]
for _i, _a in enumerate(REGIONAL_ALLERGENS):
    BIT[_a] = 1 << (16 + _i)
ALL_ALLERGEN_MASK = ALLERGEN_MASK | sum(BIT[a] for a in REGIONAL_ALLERGENS)
# What a restaurant's declaration is required to cover, by jurisdiction. An allergen outside
# the local regime is *unknown* for that restaurant, not absent.
REGIMES = {
    "EU": list(ALLERGENS),
    "US": ["milk", "egg", "fish", "crustacean", "tree_nut", "peanut", "gluten", "soy", "sesame"],
    "JP": ["egg", "milk", "gluten", "crustacean", "peanut", "tree_nut", "buckwheat"],
}

SEAFOOD = BIT["fish"] | BIT["crustacean"] | BIT["mollusc"]
DIETS = {
    "vegetarian": MEAT_BIT | SEAFOOD,
    "pescatarian": MEAT_BIT,
    "vegan": MEAT_BIT | SEAFOOD | BIT["milk"] | BIT["egg"] | ANIMAL_BIT,
    "gluten_free": BIT["gluten"],
    "dairy_free": BIT["milk"],
}

CUISINES = ["italian", "japanese", "mexican", "indian", "thai", "chinese",
            "french", "american", "mediterranean", "seafood", "vegan"]


def normalize(text: str) -> str:
    """Lowercase, strip Latin accents and all punctuation; keep letters of every script.
    Deterministic and idempotent."""
    out, last_latin = [], False
    for c in unicodedata.normalize("NFKD", text.lower()):
        if unicodedata.combining(c):
            if last_latin:
                continue                 # é -> e, ü -> u; kana voicing marks are kept
            out.append(c)
        else:
            last_latin = "a" <= c <= "z"
            out.append(c)
    text = unicodedata.normalize("NFC", "".join(out))
    text = text.replace("&", " and ")
    text = re.sub(r"['’`]", "", text)
    text = "".join(c if c.isalnum() else " " for c in text)
    return " ".join(text.split())


def mask_to_allergens(mask: int) -> list[str]:
    return [a for a in [*ALLERGENS, *REGIONAL_ALLERGENS] if mask & BIT[a]]


def allergens_to_mask(names) -> int:
    m = 0
    for n in names:
        m |= BIT.get(n, 0)
    return m


@dataclass
class Ingredient:
    id: str
    parents: list[str]
    allergens: list[str]
    components: list[str]
    diet: str
    surfaces: list[str]
    mask: int = 0


@dataclass
class Dish:
    cuisine: str
    name: str
    aliases: list[str]
    core: list[str]
    optional: list[str]
    price: float


def _split(cell: str) -> list[str]:
    return [x.strip() for x in cell.split(",") if x.strip()]


def parse_dish_rows(lines) -> list[Dish]:
    out = []
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        cuisine, names, core, opt, price = [c.strip() for c in line.split("|")]
        names = [n.strip() for n in names.split(";")]
        out.append(Dish(cuisine, names[0], names[1:], _split(core), _split(opt), float(price)))
    return out


@dataclass
class Ontology:
    ingredients: dict[str, Ingredient]
    dishes: list[Dish]
    lexicon: dict[str, str] = field(default_factory=dict)      # surface -> ingredient id
    gazetteer: dict[str, Dish] = field(default_factory=dict)   # normalized name -> dish
    max_ngram: int = 1

    def mask(self, ingredient_ids) -> int:
        m = 0
        for i in ingredient_ids:
            m |= self.ingredients[i].mask
        return m

    def add_surface(self, surface: str, ingredient_id: str) -> bool:
        """Promote a new surface form into the lexicon (the learning loop)."""
        key = normalize(surface)
        if not key or key in self.lexicon or ingredient_id not in self.ingredients:
            return False
        self.lexicon[key] = ingredient_id
        self.max_ngram = max(self.max_ngram, len(key.split()))
        return True

    def add_dish(self, dish: Dish) -> None:
        for n in [dish.name, *dish.aliases]:
            self.gazetteer.setdefault(normalize(n), dish)


def _closure(ings: dict[str, Ingredient]) -> None:
    done: dict[str, int] = {}

    def visit(i: str, stack: tuple = ()) -> int:
        if i in done:
            return done[i]
        if i in stack:
            raise ValueError(f"cycle in ontology at {i}")
        ing = ings[i]
        m = allergens_to_mask(ing.allergens)
        if ing.diet == "M":
            m |= MEAT_BIT
        elif ing.diet == "H":
            m |= ANIMAL_BIT
        for p in ing.parents + ing.components:
            if p not in ings:
                raise KeyError(f"{i}: unknown reference {p}")
            m |= visit(p, stack + (i,))
        done[i] = m
        return m

    for i in ings:
        ings[i].mask = visit(i)


def load(ingredients_path: Path | None = None, dishes_path: Path | None = None, overlays=()) -> Ontology:
    """overlays: regional ingredient files to add, e.g. ("jp",) -> ingredients_jp.txt."""
    ings: dict[str, Ingredient] = {}
    text = (ingredients_path or HERE / "ingredients.txt").read_text()
    for o in overlays:
        text += "\n" + (HERE / f"ingredients_{o}.txt").read_text()
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        cells = [c.strip() for c in line.split("|")]
        if len(cells) != 6:
            raise ValueError(f"bad ingredient row: {raw}")
        iid, parents, allergens, comps, diet, surfaces = cells
        for a in _split(allergens):
            if a not in BIT:
                raise ValueError(f"{iid}: unknown allergen {a}")
        if iid in ings:
            raise ValueError(f"duplicate ingredient {iid}")
        ings[iid] = Ingredient(iid, _split(parents), _split(allergens), _split(comps), diet, _split(surfaces))
    _closure(ings)

    dishes = parse_dish_rows((dishes_path or HERE / "dishes.txt").read_text().splitlines())
    onto = Ontology(ings, dishes)
    for ing in ings.values():
        for s in [*ing.surfaces, ing.id.replace("_", " ")]:
            key = normalize(s)
            prev = onto.lexicon.get(key)
            if prev and prev != ing.id and s != ing.id.replace("_", " "):
                raise ValueError(f"surface '{s}' maps to both {prev} and {ing.id}")
            onto.lexicon.setdefault(key, ing.id)
            onto.max_ngram = max(onto.max_ngram, len(key.split()))
    for d in dishes:
        for i in d.core + d.optional:
            if i not in ings:
                raise KeyError(f"dish {d.name}: unknown ingredient {i}")
        onto.add_dish(d)
    return onto


@lru_cache(maxsize=1)
def default() -> Ontology:
    return load()
