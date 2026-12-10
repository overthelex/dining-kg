"""Deterministic parser for free-text dining requests.

Same contract as the menu parser: it either explains every word of the message
(status ``resolved``) or hands the whole message to the LLM (``escalate``).
Structured requests from the app never come here at all.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..ontology import CUISINES, Ontology, normalize

ALLERGEN_WORDS = {
    "peanuts": ["peanut"], "peanut": ["peanut"], "tree nuts": ["tree_nut"], "tree nut": ["tree_nut"],
    "nuts": ["peanut", "tree_nut"], "nut": ["peanut", "tree_nut"],
    "dairy": ["milk"], "milk": ["milk"], "lactose": ["milk"], "eggs": ["egg"], "egg": ["egg"],
    "soy": ["soy"], "gluten": ["gluten"], "wheat": ["gluten"], "fish": ["fish"],
    "shellfish": ["crustacean", "mollusc"], "sesame": ["sesame"], "mustard": ["mustard"],
    "celery": ["celery"],
}
_A = "|".join(sorted(ALLERGEN_WORDS, key=len, reverse=True))
_C = "|".join(c for c in CUISINES if c != "vegan")   # "vegan" alone is a diet, see rules
STOP = set("""
i im we a an the place places to eat somewhere for dinner lunch restaurant restaurants spot
looking find me want any recommendations need can you suggest have food options please
and with that is are some near nearby here tonight today good nice of in
""".split())

RULES = [  # (regex over the normalized text, handler name)
    (re.compile(rf"\bnot ({_C})\b"), "exclude_cuisine"),
    (re.compile(r"\bvegan (?:restaurant|place)\b"), "cuisine_vegan"),
    (re.compile(rf"\b({_C})(?: (?:food|restaurant|place))?\b"), "cuisine"),
    (re.compile(rf"\b(?:no|without|allergic to|i have a|im allergic to) ({_A})(?: allergy)?\b"), "allergen"),
    (re.compile(rf"\b({_A}) (?:allergy|free)\b"), "allergen"),
    (re.compile(r"\b(vegan|vegetarian|pescatarian)(?: options)?\b"), "diet"),
    (re.compile(r"\b(?:under|less than|max|below) (\d{1,4})(?: per person| dollars| usd)?\b"), "price"),
    (re.compile(r"\bwithin (\d{1,3}) (km|kilometers|kilometres|miles|mile|mi)\b"), "radius"),
    (re.compile(r"\b(\d{1,3}) (km) radius\b"), "radius"),
    (re.compile(r"\b(?:closest first|nearest|closest)\b"), "sort_distance"),
    (re.compile(r"\b(?:best rated|top rated)\b"), "sort_rating"),
]
WANT_RE = re.compile(r"\b(?:something with|a dish with|i want) ([a-z ]+?)(?=$| xx )")


@dataclass(frozen=True)
class ParsedQuery:
    intent: dict
    status: str            # resolved | escalate
    leftover: tuple[str, ...]


class QueryParser:
    def __init__(self, onto: Ontology):
        self.onto = onto

    def parse(self, text: str) -> ParsedQuery:
        intent = {"cuisines": set(), "exclude_cuisines": set(), "exclude_allergens": set(), "diets": set(),
                  "max_price": None, "radius_km": None, "want": set(), "sort": None}
        # commas are clause boundaries; keep them as a marker the rules cannot cross
        t = " xx ".join(normalize(part) for part in re.split(r"[,.;!?]", text) if part.strip())

        def want(m):
            ing = self.onto.lexicon.get(m.group(1).strip())
            if ing is None:
                return m.group(0)
            intent["want"].add(ing)
            return " "
        t = WANT_RE.sub(want, t)

        for rx, kind in RULES:
            def hit(m, kind=kind):
                if kind == "exclude_cuisine":
                    intent["exclude_cuisines"].add(m.group(1))
                elif kind == "cuisine_vegan":
                    intent["cuisines"].add("vegan")
                elif kind == "cuisine":
                    intent["cuisines"].add(m.group(1))
                elif kind == "allergen":
                    intent["exclude_allergens"].update(ALLERGEN_WORDS[m.group(1)])
                elif kind == "diet":
                    intent["diets"].add(m.group(1))
                elif kind == "price":
                    intent["max_price"] = int(m.group(1))
                elif kind == "radius":
                    mult = 1.609 if m.group(2).startswith("mi") else 1.0
                    intent["radius_km"] = round(int(m.group(1)) * mult, 1)
                elif kind == "sort_distance":
                    intent["sort"] = "distance"
                elif kind == "sort_rating":
                    intent["sort"] = "rating"
                return " "
            t = rx.sub(hit, t)

        leftover = tuple(w for w in t.split() if w not in STOP and w != "xx")
        out = {k: (sorted(v) if isinstance(v, set) else v) for k, v in intent.items()}
        return ParsedQuery(out, "escalate" if leftover else "resolved", leftover)
