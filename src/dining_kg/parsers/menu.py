"""Deterministic menu-line parser.

Input: one menu line in any supported shape (schema.org JSON-LD MenuItem, or a
text line "Name - ingredients  $price", prose description, name only, optional
"Contains: ..." allergen declaration).

Output: structured facts plus a status:
  resolved  - every part of the line is explained by the lexicon/gazetteer/
              declaration; no model is needed
  escalate  - something is not explained (unknown dish name, unknown term);
              the line goes to the LLM extractor, once per unique line

The parser never guesses: an unexplained token always means ``escalate``.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

from ..ontology import ALLERGEN_MASK, ANIMAL_BIT, BIT, MEAT_BIT, Ontology, normalize

PRICE_RE = re.compile(r"[\s.·…\-–—|]*\$?\s?(\d{1,3}(?:[.,]\d{1,2})?)\s*$")
DECL_RE = re.compile(r"\(?\b(?:contains|allergens?)\s*:\s*([^.|;$()]+)\)?\.?", re.I)
NAME_SEP_RE = re.compile(r"\s+[—–\-|]\s+|:\s+|\.\s+|\s+\(")
SEG_SPLIT_RE = re.compile(r",|;|/|\+|\(|\)|\b(?:and|with|over|in|on|or|served|topped|finished|plus)\b")

STOPWORDS = set("""
a an the of our your house housemade homemade made fresh freshly grilled roasted
crispy slow cooked braised seared pan fried deep steamed baked toasted shaved
spicy creamy classic traditional signature seasonal organic local wild caught
free range hand cut rolled tossed drizzled drizzle sauteed charred wood fired
smoked pickled marinated glazed stuffed layered simmered whipped melted aged
chopped sliced diced crushed ground minced shredded pulled raw warm cold hot
style choice side sides bed light lightly rich tender juicy sweet sour tangy
garnish garnished served topped finished touch hint splash pinch dash sauce
broth soup salad bowl plate platter sandwich wrap piece pieces two three four
six dozen half whole large small thin thick double triple extra virgin new
dressing glaze reduction puree crumble crust filling stew curry roll rolls
from to for by its
""".split())

DECLARED = {
    "milk": "milk", "dairy": "milk", "lactose": "milk",
    "egg": "egg", "eggs": "egg",
    "peanut": "peanut", "peanuts": "peanut",
    "tree nut": "tree_nut", "tree nuts": "tree_nut", "nuts": "tree_nut", "nut": "tree_nut",
    "soy": "soy", "soya": "soy", "soybeans": "soy",
    "wheat": "gluten", "gluten": "gluten",
    "fish": "fish",
    "shellfish": "crustacean", "crustaceans": "crustacean", "crustacean": "crustacean",
    "molluscs": "mollusc", "mollusks": "mollusc", "mollusc": "mollusc",
    "sesame": "sesame", "celery": "celery", "mustard": "mustard", "lupin": "lupin",
    "sulfites": "sulfite", "sulphites": "sulfite", "sulfite": "sulfite",
}


@dataclass(frozen=True)
class ParsedLine:
    key: str                      # content hash of name+description (price excluded)
    name: str
    description: str
    price: float | None
    ingredients: tuple[str, ...]  # explicitly mentioned, resolved ingredient ids
    gazetteer: str | None         # canonical dish name if the gazetteer knows it
    declared_mask: int | None     # authoritative "Contains:" declaration, if present
    unresolved: tuple[str, ...]   # text fragments nothing could explain
    contains_mask: int
    may_mask: int
    status: str                   # resolved | escalate
    reason: str                   # why it was escalated ('' if resolved)
    listed: bool = False          # the line prints an explicit ingredient list ("Ingredients: ...")

    @property
    def block_mask(self) -> int:
        return self.contains_mask | self.may_mask


def line_key(name: str, description: str, declared: str = "") -> str:
    basis = normalize(name) + "|" + normalize(description) + "|" + normalize(declared)
    return hashlib.blake2b(basis.encode(), digest_size=8).hexdigest()


class FuzzyIndex:
    """Edit-distance-1 lookup for single-word lexicon entries (SymSpell deletes)."""

    MIN_LEN = 6

    def __init__(self, words):
        self.words = {w for w in words if " " not in w and len(w) >= self.MIN_LEN}
        self.deletes: dict[str, set[str]] = {}
        for w in self.words:
            for d in self._del(w):
                self.deletes.setdefault(d, set()).add(w)

    @staticmethod
    def _del(w):
        return {w[:i] + w[i + 1:] for i in range(len(w))}

    def lookup(self, token: str) -> str | None:
        if len(token) < self.MIN_LEN:
            return None
        cands = set(self.deletes.get(token, ()))          # token = word minus one char
        for d in self._del(token):
            if d in self.words:                            # token = word plus one char
                cands.add(d)
            for w in self.deletes.get(d, ()):              # substitution / transposition
                if len(w) == len(token):
                    cands.add(w)
        return next(iter(cands)) if len(cands) == 1 else None


INGREDIENT_LIST_RE = re.compile(r"^\s*ingredients?\s*(?:[:\u2014\u2013-]|list\b)\s*", re.I)


class MenuParser:
    def __init__(self, onto: Ontology, fuzzy: bool = True):
        self.onto = onto
        self._fuzzy_on = fuzzy
        self.refresh()

    def refresh(self) -> None:
        """Rebuild derived indexes after the lexicon/gazetteer grew."""
        self.fuzzy = FuzzyIndex(self.onto.lexicon) if self._fuzzy_on else None
        self._gaz_tokens = sorted(
            ((tuple(k.split()), d) for k, d in self.onto.gazetteer.items()),
            key=lambda kv: (-len(kv[0]), kv[0]),
        )

    # ---- pieces -----------------------------------------------------------
    def _match(self, tokens: list[str], strict: bool):
        """Greedy longest-match of tokens against the lexicon.

        Returns (ingredient ids, leftover tokens). With strict=False (dish
        names) leftovers are expected and ignored by the caller.
        """
        lex, found, left = self.onto.lexicon, [], []
        i, n = 0, len(tokens)
        while i < n:
            hit = None
            for size in range(min(self.onto.max_ngram, n - i), 0, -1):
                gram = " ".join(tokens[i:i + size])
                ing = lex.get(gram)
                if ing is None and gram.endswith("s"):
                    ing = lex.get(gram[:-1])
                if ing is not None:
                    hit = (ing, size)
                    break
            if hit:
                found.append(hit[0])
                i += hit[1]
                continue
            tok = tokens[i]
            i += 1
            if tok in STOPWORDS or tok.isdigit():
                continue
            if strict and self.fuzzy:
                w = self.fuzzy.lookup(tok)
                if w:
                    found.append(lex[w])
                    continue
            left.append(tok)
        return found, left

    def _gazetteer(self, name_norm: str):
        d = self.onto.gazetteer.get(name_norm)
        if d:
            return d
        toks = name_norm.split()
        for key, dish in self._gaz_tokens:
            k = len(key)
            if k >= 2 or len(key[0]) >= 5:
                for i in range(len(toks) - k + 1):
                    if tuple(toks[i:i + k]) == key:
                        return dish
        return None

    @staticmethod
    def _declared(text: str):
        m = DECL_RE.search(text)
        if not m:
            return None, text, ""
        mask, body = 0, normalize(m.group(1))
        if body not in ("none", "no allergens", "n a"):
            for part in re.split(r"\band\b|,", m.group(1)):
                a = DECLARED.get(normalize(part))
                if a is None:
                    return None, text, ""       # unreadable declaration: ignore it
                mask |= BIT[a]
        return mask, (text[:m.start()] + " " + text[m.end():]).strip(), m.group(1)

    @staticmethod
    def split_line(line: str):
        """-> (name, description, price) without interpretation."""
        line = line.strip()
        if line.startswith("{"):
            try:
                obj = json.loads(line)
                offers = obj.get("offers") or {}
                price = offers.get("price")
                return (str(obj.get("name", "")), str(obj.get("description", "") or ""),
                        float(price) if price not in (None, "") else None)
            except (ValueError, TypeError, AttributeError):
                pass
        price = None
        m = PRICE_RE.search(line)
        if m and m.start() > 0:
            price = float(m.group(1).replace(",", "."))
            line = line[:m.start()]
        m = NAME_SEP_RE.search(line)
        if m:
            return line[:m.start()].strip(), line[m.end():].strip(" )."), price
        return line.strip(" ."), "", price

    # ---- main -------------------------------------------------------------
    def parse(self, line: str) -> ParsedLine:
        return self.parse_parts(*self.split_line(line))

    def parse_parts(self, name: str, desc: str, price: float | None = None) -> ParsedLine:
        declared, desc, decl_text = self._declared(desc)
        if declared is None:
            declared, name, decl_text = self._declared(name)

        # an explicit ingredient list is a different kind of evidence from a menu blurb:
        # it claims to be complete (the stored description and the line key keep the marker)
        m = INGREDIENT_LIST_RE.match(desc)
        listed, body = bool(m), desc[m.end():] if m else desc

        name_norm = normalize(name)
        dish = self._gazetteer(name_norm)
        # a known dish defines itself ("Vegan Mac and Cheese" has no cheese);
        # only unknown names are scanned for ingredient words
        name_ings = [] if dish else self._match(name_norm.split(), strict=False)[0]

        ings, unresolved = list(name_ings), []
        for seg in SEG_SPLIT_RE.split(body.lower()):
            toks = normalize(seg).split()
            if not toks:
                continue
            found, left = self._match(toks, strict=True)
            ings.extend(found)
            if left:
                unresolved.append(" ".join(left))
            elif not found:
                # a fragment made only of filler words explains nothing; it may
                # hide a typo ("four" for "flour"), so it is not accepted
                unresolved.append(" ".join(toks))

        ings = tuple(dict.fromkeys(ings))
        contains = self.onto.mask(ings) | (declared or 0)
        may = self.onto.mask(dish.core) if dish else 0
        if dish is None and declared is not None and not listed:
            # an unknown dish with a declaration: allergens are settled by the restaurant,
            # but the line may leave out meat or honey, so the diet bits stay blocked
            may |= MEAT_BIT | ANIMAL_BIT

        if unresolved:
            status, reason = "escalate", "unknown_term"
        elif dish is None and not ((declared is not None or listed) and ings):
            status, reason = "escalate", "unknown_dish"
        else:
            status, reason = "resolved", ""
        if declared is not None and status == "escalate" and (dish or ings):
            # the declaration already settles allergens; only diet bits are open
            reason += "+declared"

        return ParsedLine(
            key=line_key(name, desc, decl_text), name=name, description=desc, price=price,
            ingredients=ings, gazetteer=dish.name if dish else None, declared_mask=declared,
            unresolved=tuple(unresolved), contains_mask=contains, may_mask=may,
            status=status, reason=reason, listed=listed and bool(ings),
        )


__all__ = ["MenuParser", "ParsedLine", "line_key", "ALLERGEN_MASK"]
