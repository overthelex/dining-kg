"""Menu ingest: raw lines -> dish facts.

Stages, cheapest first; a line stops at the first stage that explains it:
  1. content hash  - an unchanged line (ignoring price) is never looked at again
  2. deterministic parser (lexicon + gazetteer + "Contains:" declarations)
  3. LLM extractor, once per unique unexplained line, answer stored forever
  4. nothing worked -> the dish is marked ``unknown`` and is invisible to any
     diner who has a restriction (fail closed)
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from . import ontology as O
from .parsers.menu import MenuParser, ParsedLine

UNKNOWN_BLOCK = 0xFFFFFFFF       # blocks every restriction bit
DIET_BITS = O.MEAT_BIT | O.ANIMAL_BIT

# Evidence tiers, by what a fact was derived from (not by who derived it):
#   declared - the restaurant's own allergen statement
#   listed   - an explicit ingredient list printed on the line, read by the parser or a model
#   inferred - anything else: a known dish name (recipe book), a menu blurb, a model's knowledge
#   unknown  - nothing explained the line
# Measured against real allergen tables, facts inferred from a dish name miss a declared
# allergen on 42-77 % of items, whoever infers them, so only the first two tiers are
# allergen evidence.
EVIDENCE_TIER = {"declared": 0, "truth": 0, "listed": 1, "inferred": 2, "unknown": 3}
ALLERGEN_EVIDENCE_MAX_TIER = 1


def visible_to(fact: "DishFact", block: int, strict: bool = True, allergy: int | None = None) -> bool:
    """May this dish be shown to a diner with restriction mask ``block``?

    ``allergy`` is the part of ``block`` that is a medical restriction rather than a diet
    (a vegetarian avoids fish without being allergic to it). Not given = every allergen bit
    in ``block`` is treated as an allergy."""
    if fact.block_mask & block:
        return False
    if allergy is None:
        allergy = block & O.ALL_ALLERGEN_MASK
    if strict and allergy:
        return EVIDENCE_TIER.get(fact.evidence, 3) <= ALLERGEN_EVIDENCE_MAX_TIER
    return True


@dataclass
class DishFact:
    dish_id: int
    restaurant_id: int
    key: str
    name: str
    price: float | None
    ingredients: tuple[str, ...]
    block_mask: int              # contains | may contain | (all bits if unknown)
    source: str                  # who produced it: parser | declared | llm | unknown
    unknown: bool
    evidence: str = "inferred"   # what it was derived from: declared | listed | inferred | unknown
    listed: bool = False         # the line printed an explicit ingredient list (also true for some declared lines)


@dataclass
class IngestStats:
    lines: int = 0
    unique_lines: int = 0
    by_source: Counter = field(default_factory=Counter)        # per dish
    unique_by_status: Counter = field(default_factory=Counter)  # per unique line
    llm_requests: int = 0


class Ingestor:
    """``resolver(parsed_lines) -> {key: read_menu_answer dict | None}`` is the LLM stage."""

    def __init__(self, onto: O.Ontology, resolver=None, regime_of: dict | None = None, default_regime: str = "EU"):
        """regime_of: restaurant id -> allergen regime of its country (a key of ``ontology.REGIMES``).
        A declaration is only required to cover the local regime; allergens outside it are unknown."""
        self.onto = onto
        self.regime_of = regime_of or {}
        self.default_regime = default_regime
        # allergens a reader of ingredients could have detected with this ontology
        self.readable = O.ALLERGEN_MASK | (onto.mask(onto.ingredients) & O.ALL_ALLERGEN_MASK)
        self.parser = MenuParser(onto)
        self.resolver = resolver
        self.memo: dict[str, ParsedLine] = {}      # raw line -> parse
        self.answers: dict[str, dict | None] = {}  # line key -> LLM answer
        self.asked: dict[str, ParsedLine] = {}     # line key -> the line as it was parsed when it was asked

    def parse(self, line: str) -> ParsedLine:
        p = self.memo.get(line)
        if p is None:
            p = self.memo[line] = self.parser.parse(line)
        return p

    def fact(self, dish_id: int, restaurant_id: int, p: ParsedLine) -> DishFact:
        gaz = self.onto.gazetteer.get(O.normalize(p.gazetteer)) if p.gazetteer else None
        ings = tuple(dict.fromkeys([*p.ingredients, *(gaz.core if gaz else ())]))
        declared = p.declared_mask is not None
        ans = self.answers.get(p.key)
        if p.status == "resolved":
            mask, source = p.block_mask, "declared" if declared else "parser"
        elif ans and ans["confident"]:
            ings = tuple(dict.fromkeys([*ings, *ans["ingredients"]]))
            mask, source = p.block_mask | ans["mask"], "llm"
        elif declared and (p.ingredients or p.gazetteer):
            # allergens are settled by the restaurant's own declaration; only the
            # diet bits (meat / animal product) stay unknown, so block those
            mask, source = p.block_mask | DIET_BITS, "declared"
        else:
            return DishFact(dish_id, restaurant_id, p.key, p.name, p.price, ings, UNKNOWN_BLOCK, "unknown", True, "unknown")
        evidence = "declared" if declared else "listed" if p.listed else "inferred"
        # which allergens this evidence can vouch for; the rest are unknown, never "absent"
        covered = 0
        if declared:
            regime = self.regime_of.get(restaurant_id, self.default_regime)
            covered |= O.allergens_to_mask(O.REGIMES[regime])
        if p.listed or not declared:
            covered |= self.readable
        mask |= O.ALL_ALLERGEN_MASK & ~covered
        return DishFact(dish_id, restaurant_id, p.key, p.name, p.price, ings, mask, source, False, evidence, p.listed)

    def run(self, rows) -> tuple[list[DishFact], IngestStats]:
        """rows: iterable of (dish_id, restaurant_id, line)."""
        rows = list(rows)
        stats = IngestStats(lines=len(rows))
        parsed = [self.parse(line) for _, _, line in rows]
        uniq: dict[str, ParsedLine] = {}
        for p in parsed:
            uniq.setdefault(p.key, p)
        stats.unique_lines = len(uniq)
        for p in uniq.values():
            stats.unique_by_status[p.status + (":" + p.reason if p.reason else "")] += 1
        todo = [p for p in uniq.values() if p.status == "escalate" and p.key not in self.answers]
        if self.resolver and todo:
            stats.llm_requests = len(todo)
            self.asked.update((p.key, p) for p in todo)
            self.answers.update(self.resolver(todo))
        facts = [self.fact(d, r, p) for (d, r, _), p in zip(rows, parsed)]
        for f in facts:
            stats.by_source[f.source] += 1
        return facts, stats

    # ---- learning loop -------------------------------------------------------
    def promote(self, min_votes: int = 2) -> dict:
        """Turn stored LLM answers into lexicon/gazetteer entries.

        A surface form is promoted when at least ``min_votes`` distinct lines
        agree on its ingredient and none disagree. A dish name is promoted when
        at least ``min_votes`` lines agree; its core is the union of what the
        answers said (a superset is the safe direction for an allergen prior).
        """
        term_votes: dict[str, Counter] = {}
        dish_votes: dict[str, list] = {}
        for key, ans in self.answers.items():
            p = self.asked.get(key)      # not the memo: it is cleared between runs, the votes must not be
            if not ans or not ans["confident"] or p is None:
                continue
            for surface, ing in ans["terms"].items():
                term_votes.setdefault(O.normalize(surface), Counter())[ing] += 1
            if p.gazetteer is None:
                dish_votes.setdefault(O.normalize(p.name), []).append((p.name, ans["ingredients"]))
        added_terms = added_dishes = 0
        for surface, votes in sorted(term_votes.items()):
            if len(votes) == 1 and next(iter(votes.values())) >= min_votes:
                added_terms += self.onto.add_surface(surface, next(iter(votes)))
        for norm, items in sorted(dish_votes.items()):
            if len(items) >= min_votes and norm not in self.onto.gazetteer and len(norm.split()) <= 5:
                core = sorted({i for _, ings in items for i in ings})
                self.onto.add_dish(O.Dish("learned", items[0][0], [], core, [], 0.0))
                added_dishes += 1
        self.parser.refresh()
        self.memo.clear()
        return {"terms": added_terms, "dishes": added_dishes}
