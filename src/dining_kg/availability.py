"""Table availability.

Availability is volatile (it changes with every booking), so it is not a fact
in the knowledge graph. It is a live lookup against the reservation platform,
made only for the best-ranked candidates, in rank order, until enough bookable
restaurants are found.

``SimulatedAvailability`` stands in for that service: a pure function of
(seed, restaurant, day, slot, party size), so the same question always gets
the same answer and nothing has to be stored.
"""
from __future__ import annotations

import hashlib


class SimulatedAvailability:
    def __init__(self, seed: int, rating: dict[int, float]):
        self.seed, self.rating, self.calls = seed, rating, 0

    def _taken(self, rid: int, day: int, slot: int, party: int) -> float:
        """Probability that no table of this size is left in this slot."""
        hour = slot / 2
        peak = 0.80 if 18.5 <= hour <= 21 else 0.45 if 12 <= hour <= 13.5 else 0.15
        weekend = 0.10 if day % 7 in (4, 5) else 0.0
        popular = (self.rating.get(rid, 4.0) - 3.5) * 0.12
        big = 0.08 * max(0, party - 2)
        return min(0.97, max(0.02, peak + weekend + popular + big))

    def free(self, rid: int, day: int, slot: int, party: int) -> bool:
        h = hashlib.blake2b(f"{self.seed}|{rid}|{day}|{slot}|{party}".encode(), digest_size=8).digest()
        return int.from_bytes(h, "big") / 2 ** 64 >= self._taken(rid, day, slot, party)

    def offers(self, rid: int, day: int, slot: int, party: int, window: int = 2) -> list[int]:
        """Free slots within +-window half-hours of the wanted one, nearest first. One service call."""
        self.calls += 1
        order = sorted(range(slot - window, slot + window + 1), key=lambda s: (abs(s - slot), s))
        return [s for s in order if 0 <= s < 48 and self.free(rid, day, s, party)]
