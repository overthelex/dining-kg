"""Card-statement line -> restaurant (deterministic entity resolution).

A statement line looks like ``TST* GOLDEN TABLE TRATTO NEW YORK NY``: an optional
processor prefix, the merchant name cut to about 22 characters, sometimes with
vowels dropped or a store number, then city and state. Delivery aggregators may
not name the merchant at all.

Outcomes:
  restaurant  exactly one restaurant in that city fits
  chain       several fit and all belong to one chain: cuisine and price tier
              are known, the exact branch is the one nearest the diner's home
  ambiguous   several unrelated restaurants fit            -> not used
  unknown     nothing fits, or the merchant is not named   -> not used
Nothing is guessed: an ambiguous or unknown line simply does not feed the profile.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from ..ontology import normalize

PREFIX_RE = re.compile(r"^(?:TST\*|SQ \*|CKE\*|PY \*|IN \*|DD \*DOORDASH|GRUBHUB\*)\s*")
STORE_RE = re.compile(r"\s#\d{1,5}")
AGGREGATOR_RE = re.compile(r"^UBER\b")
VOWELS = str.maketrans("", "", "aeiou")


def skeleton(word: str) -> str:
    return word[:1] + word[1:].translate(VOWELS)


def squeezed(word: str) -> bool:
    """True if the word looks like it had its vowels removed (statement abbreviation)."""
    return len(word) >= 4 and not set(word[1:]) & set("aeiou")


@dataclass(frozen=True)
class Resolved:
    status: str               # restaurant | chain | ambiguous | unknown
    restaurant_id: int = -1
    chain_id: int = -1


class MerchantResolver:
    def __init__(self, restaurants: list[dict]):
        """restaurants: dicts with id, name, metro, chain_id, lat, lon."""
        self.exact: dict[tuple[str, str], list] = {}     # (city, first 3 letters) -> [(compact name, restaurant)]
        self.loose: dict[tuple[str, str], list] = {}     # (city, first letter)    -> [(name words, restaurant)]
        self.cities = sorted({r["metro"].upper()[:13] for r in restaurants}, key=len, reverse=True)
        for r in restaurants:
            words = normalize(r["name"]).split()
            compact = "".join(words)
            if not compact:
                continue
            city = r["metro"].upper()[:13]
            self.exact.setdefault((city, compact[:3]), []).append((compact, r))
            self.loose.setdefault((city, compact[:1]), []).append((words, r))

    def resolve(self, descriptor: str, home: tuple[float, float] | None = None) -> Resolved:
        d = descriptor.strip()
        if AGGREGATOR_RE.match(d):
            return Resolved("unknown")
        d = PREFIX_RE.sub("", d)
        d = STORE_RE.sub("", d)
        d = re.sub(r"\s[A-Z]{2}$", "", d)                       # state
        cities = None
        for city in self.cities:
            if d.endswith(" " + city):
                cities, d = [city], d[: -len(city) - 1]
                break
        if cities is None:                                      # aggregator lines carry no city
            cities = self.cities
        words = normalize(d).split()
        compact = "".join(words)
        if len(compact) < 4:
            return Resolved("unknown")
        # 1. the statement name is a prefix of the restaurant name (spaces and punctuation ignored)
        hits = [r for c in cities for n, r in self.exact.get((c, compact[:3]), ()) if n.startswith(compact)]
        # 2. otherwise allow words that visibly lost their vowels, and nothing else
        if not hits and any(squeezed(w) for w in words):
            hits = [r for c in cities for nw, r in self.loose.get((c, compact[:1]), ()) if _loose_match(nw, words)]
        if not hits:
            return Resolved("unknown")
        if len(hits) == 1:
            return Resolved("restaurant", hits[0]["id"], hits[0]["chain_id"])
        chains = {r["chain_id"] for r in hits}
        if len(chains) == 1 and -1 not in chains:
            best = min(hits, key=lambda r: (_km2(home, r) if home else 0.0, r["id"]))
            return Resolved("chain", best["id"], best["chain_id"])
        return Resolved("ambiguous")


def _loose_match(name_words: list[str], got: list[str]) -> bool:
    """Word by word: equal, or the statement word is the vowel-less form of the name word.
    The last statement word may be cut short."""
    if len(got) > len(name_words):
        return False
    for i, w in enumerate(got):
        n = name_words[i]
        last = i == len(got) - 1
        if n == w or (last and n.startswith(w)):
            continue
        if squeezed(w) and (skeleton(n) == w or (last and skeleton(n).startswith(w))):
            continue
        return False
    return True


def _km2(home, r) -> float:
    return (home[0] - r["lat"]) ** 2 + ((home[1] - r["lon"]) * math.cos(math.radians(home[0]))) ** 2
