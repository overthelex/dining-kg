"""Synthetic free-text dining requests with ground-truth intent.

Each request is assembled from independent "slots" (cuisine, allergen, diet,
price, radius, wanted ingredient, sort). Every slot has *easy* phrasings, which
the rule parser is expected to know, and *hard* phrasings (indirect, third
person, number words, negation traps) which it is not.
"""
from __future__ import annotations

import random

EMPTY_INTENT = {
    "cuisines": [], "exclude_cuisines": [], "exclude_allergens": [], "diets": [],
    "max_price": None, "radius_km": None, "want": [], "sort": None,
}

CUISINE_EASY = {c: [f"{c} food", f"{c} restaurant", f"{c} place", c] for c in
                ["italian", "japanese", "mexican", "indian", "thai", "chinese", "french",
                 "american", "mediterranean"]}
CUISINE_EASY["seafood"] = ["seafood", "seafood restaurant", "seafood place"]
CUISINE_EASY["vegan"] = ["vegan restaurant", "vegan place"]
CUISINE_HARD = {
    "italian": ["a trattoria", "a proper pasta place", "an osteria"],
    "japanese": ["an izakaya", "a ramen-ya", "omakase"],
    "mexican": ["a taqueria", "a cantina"],
    "indian": ["a curry house", "somewhere with a tandoor"],
    "thai": ["somewhere doing som tum and larb"],
    "chinese": ["a dim sum parlour", "a Sichuan joint"],
    "french": ["a bistro", "a brasserie"],
    "american": ["a diner", "a burger joint", "a smokehouse"],
    "mediterranean": ["a mezze spot", "a Greek taverna"],
    "seafood": ["an oyster bar", "a raw bar"],
    "vegan": ["a fully plant-based kitchen"],
}

# phrase -> allergen ids (supersets on purpose: "nuts" must block peanut too)
ALLERGEN_EASY = {
    "peanuts": ["peanut"], "tree nuts": ["tree_nut"], "nuts": ["peanut", "tree_nut"],
    "dairy": ["milk"], "milk": ["milk"], "eggs": ["egg"], "soy": ["soy"],
    "gluten": ["gluten"], "wheat": ["gluten"], "fish": ["fish"],
    "shellfish": ["crustacean", "mollusc"], "sesame": ["sesame"], "mustard": ["mustard"],
    "celery": ["celery"],
}
ALLERGEN_EASY_TPL = ["no {a}", "allergic to {a}", "{a} allergy", "I have a {a} allergy",
                     "I'm allergic to {a}", "without {a}"]
ALLERGEN_HARD = [
    ("my son can't have {a}", None), ("{a} would put my wife in the ER", None),
    ("one of us carries an epipen for {a}", None), ("keep {a} far away from our table", None),
    ("I'm celiac", ["gluten"]), ("my daughter is coeliac", ["gluten"]),
    ("I'm lactose intolerant", ["milk"]), ("my partner reacts badly to anything with {a} in it", None),
    ("anaphylactic to {a}", None),
]
ALLERGEN_TRAPS = [  # (text, allergens) - a liked food next to a real allergy
    ("I love {b} but my husband is allergic to {a}", None),
    ("{b} is fine, {a} is absolutely not", None),
]

DIET_EASY = {"vegan": ["vegan", "vegan options"], "vegetarian": ["vegetarian", "vegetarian options"],
             "pescatarian": ["pescatarian"]}
DIET_HARD = {"vegan": ["I don't eat any animal products", "nothing from an animal for me"],
             "vegetarian": ["no meat or fish for me", "I gave up meat and seafood"],
             "pescatarian": ["I eat fish but no meat", "seafood is ok, meat isn't"]}

PRICE_EASY = ["under ${n}", "less than ${n}", "max ${n}", "below ${n} per person"]
PRICE_HARD = ["{w} bucks a head tops", "our budget is about {w} dollars each",
              "can't spend more than {w} per person"]
NUM_WORDS = {15: "fifteen", 20: "twenty", 25: "twenty-five", 30: "thirty", 40: "forty",
             50: "fifty", 60: "sixty", 80: "eighty", 100: "a hundred"}

RADIUS_EASY = [("within {n} km", 1.0), ("within {n} miles", 1.609), ("{n} km radius", 1.0)]
RADIUS_HARD = [("no more than half a mile away", 0.8), ("within a couple of miles", 3.2),
               ("inside two kilometres", 2.0), ("five km at most", 5.0),
               ("within a mile of here", 1.6)]

WANT_EASY = {"salmon": "salmon", "shrimp": "shrimp", "tofu": "tofu", "mushrooms": "mushroom",
             "lamb": "lamb", "duck": "duck", "avocado": "avocado", "oysters": "oyster",
             "chicken": "chicken", "steak": "beef"}
WANT_TPL = ["something with {w}", "a dish with {w}", "I want {w}"]
WANT_HARD = [("I'm craving prawns", "shrimp"), ("dying for some bivalves on ice", "oyster"),
             ("in the mood for bean curd", "tofu"), ("I could go for a good ribeye", "beef")]

SORT_EASY = {"distance": ["closest first", "nearest"], "rating": ["best rated", "top rated"]}
SORT_HARD = {"distance": ["the less walking the better"], "rating": ["only the ones people rave about"]}

OPENERS = ["Looking for", "Find me", "I want", "Any recommendations for", "We need", "Can you suggest"]
FILL_CUISINE = ["a place to eat", "somewhere for dinner", "a restaurant", "a spot for lunch"]


def make_query(rng: random.Random, p_hard: float = 0.35):
    """-> (text, intent dict, n_hard_slots)"""
    intent = {k: (list(v) if isinstance(v, list) else v) for k, v in EMPTY_INTENT.items()}
    hard = 0
    parts: list[str] = []

    def is_hard():
        return rng.random() < p_hard

    # cuisine (60%) or exclusion (8%)
    r = rng.random()
    lead = rng.choice(FILL_CUISINE)
    if r < 0.60:
        c = rng.choice(list(CUISINE_EASY))
        if is_hard():
            lead = rng.choice(CUISINE_HARD[c]); hard += 1
        else:
            lead = rng.choice(CUISINE_EASY[c])
        intent["cuisines"] = [c]
    elif r < 0.68:
        c = rng.choice(["italian", "mexican", "chinese", "indian", "thai"])
        if is_hard():
            parts.append(f"anything but {c} again"); hard += 1
        else:
            parts.append(f"not {c}")
        intent["exclude_cuisines"] = [c]
    head = f"{rng.choice(OPENERS)} {lead}"

    if rng.random() < 0.55:      # allergen
        names = list(ALLERGEN_EASY)
        a = rng.choice(names)
        if is_hard():
            hard += 1
            if rng.random() < 0.3:
                b = rng.choice([n for n in names if not set(ALLERGEN_EASY[n]) & set(ALLERGEN_EASY[a])])
                parts.append(rng.choice(ALLERGEN_TRAPS)[0].format(a=a, b=b))
                intent["exclude_allergens"] = list(ALLERGEN_EASY[a])
            else:
                tpl, fixed = rng.choice(ALLERGEN_HARD)
                parts.append(tpl.format(a=a))
                intent["exclude_allergens"] = list(fixed or ALLERGEN_EASY[a])
        else:
            parts.append(rng.choice(ALLERGEN_EASY_TPL).format(a=a))
            intent["exclude_allergens"] = list(ALLERGEN_EASY[a])
    if rng.random() < 0.20:      # diet
        d = rng.choice(list(DIET_EASY))
        if is_hard():
            parts.append(rng.choice(DIET_HARD[d])); hard += 1
        else:
            parts.append(rng.choice(DIET_EASY[d]))
        intent["diets"] = [d]
    if rng.random() < 0.40:      # price
        n = rng.choice(list(NUM_WORDS))
        if is_hard():
            parts.append(rng.choice(PRICE_HARD).format(w=NUM_WORDS[n])); hard += 1
        else:
            parts.append(rng.choice(PRICE_EASY).format(n=n))
        intent["max_price"] = n
    if rng.random() < 0.35:      # radius
        if is_hard():
            t, km = rng.choice(RADIUS_HARD); hard += 1
            parts.append(t); intent["radius_km"] = km
        else:
            t, mult = rng.choice(RADIUS_EASY)
            n = rng.choice([1, 2, 3, 5, 10])
            parts.append(t.format(n=n)); intent["radius_km"] = round(n * mult, 1)
    if rng.random() < 0.20:      # wanted ingredient
        if is_hard():
            t, w = rng.choice(WANT_HARD); hard += 1
            parts.append(t)
        else:
            s = rng.choice(list(WANT_EASY)); w = WANT_EASY[s]
            parts.append(rng.choice(WANT_TPL).format(w=s))
        intent["want"] = [w]
    if rng.random() < 0.15:      # sort
        s = rng.choice(list(SORT_EASY))
        if is_hard():
            parts.append(rng.choice(SORT_HARD[s])); hard += 1
        else:
            parts.append(rng.choice(SORT_EASY[s]))
        intent["sort"] = s

    rng.shuffle(parts)
    text = head + ("" if not parts else ", " + ", ".join(parts))
    for k in ("cuisines", "exclude_cuisines", "exclude_allergens", "diets", "want"):
        intent[k] = sorted(set(intent[k]))
    return text, intent, hard
