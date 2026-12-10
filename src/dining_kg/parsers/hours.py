"""Opening-hours text -> weekly bitmap (deterministic).

A week is 7 integers (Monday first), each a 48-bit mask of half-hour slots:
bit ``s`` set = open during [s*30 min, s*30+30 min). "Open at Friday 19:30" is
one bit test. Hours past midnight spill into the next day's mask.

Understood:  "Mon-Thu 11:30am-10pm; Fri-Sat 11:30am-11pm; Sun closed"
             "Mo-Fr 11:00-22:00; Sa,Su 10:00-23:00"        (OpenStreetMap style)
             "Daily 5pm-2am"   "Open 24 hours"
             "Tue-Sun 12pm-3pm, 6pm-10:30pm; Mon closed"   (split service)
Anything else -> None: the hours are unknown. Prose goes to the hours model
(``llm.hours_resolver``), whose answer may have gaps; ``week_from_timetable`` turns it
into a *sure* week and a *maybe* week. Only *sure* hours are stated to a diner as fact.
"""
from __future__ import annotations

import re

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DAY_ALIASES = {"mo": 0, "mon": 0, "monday": 0, "tu": 1, "tue": 1, "tues": 1, "tuesday": 1, "we": 2, "wed": 2,
               "wednesday": 2, "th": 3, "thu": 3, "thur": 3, "thurs": 3, "thursday": 3, "fr": 4, "fri": 4,
               "friday": 4, "sa": 5, "sat": 5, "saturday": 5, "su": 6, "sun": 6, "sunday": 6}
ALL_DAY = (1 << 48) - 1
TIME = r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?"
RANGE_RE = re.compile(rf"^{TIME}\s*(?:-|–|—|to)\s*{TIME}$")
DAYSPEC_RE = re.compile(r"^([a-z]+)(?:\s*(?:-|–|—|to)\s*([a-z]+))?$")


def _minutes(h: str, m: str | None, ap: str | None, other_ap: str | None) -> int | None:
    h, m = int(h), int(m or 0)
    ap = ap or other_ap
    if m not in (0, 30) or h > 24:
        return None
    if ap:
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if ap == "pm" else 0)
    return h * 60 + m


def _days(spec: str) -> list[int] | None:
    spec = spec.strip().rstrip(":")
    if spec in ("daily", "every day", "everyday", "mon-sun", "mo-su"):
        return list(range(7))
    out = []
    for part in re.split(r"\s*(?:,|&|\band\b)\s*", spec):
        m = DAYSPEC_RE.match(part.strip())
        if not m or m.group(1) not in DAY_ALIASES:
            return None
        a = DAY_ALIASES[m.group(1)]
        if m.group(2):
            if m.group(2) not in DAY_ALIASES:
                return None
            b = DAY_ALIASES[m.group(2)]
            out += [(a + i) % 7 for i in range((b - a) % 7 + 1)]
        else:
            out.append(a)
    return out


def parse_hours(text: str) -> list[int] | None:
    t = text.strip().lower().replace("–", "-").replace("—", "-").rstrip(".")
    if t in ("open 24 hours", "24 hours", "24/7", "open 24/7"):
        return [ALL_DAY] * 7
    week = [0] * 7
    seen: set[int] = set()
    for clause in t.split(";"):
        clause = clause.strip()
        if not clause:
            continue
        m = re.match(r"^([a-z ,&\-]+?)[:\s]\s*(closed|\d.*)$", clause)
        if not m:
            return None
        days = _days(m.group(1))
        if days is None or seen & set(days):
            return None
        seen |= set(days)
        if m.group(2) == "closed":
            continue
        for rng in m.group(2).split(","):
            r = RANGE_RE.match(rng.strip())
            if not r:
                return None
            start = _minutes(r.group(1), r.group(2), r.group(3), r.group(6))
            end = _minutes(r.group(4), r.group(5), r.group(6), None)
            if start is None or end is None or (not r.group(6) and r.group(3)):
                return None
            if end <= start:
                end += 24 * 60                      # closes after midnight
            for d in days:
                for slot in range(start // 30, end // 30):
                    week[(d + slot // 48) % 7] |= 1 << (slot % 48)
    return week if seen else None


SPILL = 12     # an open-ended evening may run to 06:00 the next day


def _hhmm(v) -> int | None | bool:
    """"HH:MM" -> minutes, None -> None (not stated), anything else -> False (invalid)."""
    if v is None:
        return None
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", v) if isinstance(v, str) else None
    if not m or int(m.group(1)) > 24 or int(m.group(2)) > 59:
        return False
    return int(m.group(1)) * 60 + int(m.group(2))


def week_from_timetable(j) -> tuple[list[int], list[int]] | None:
    """A timetable that may have gaps -> (sure, maybe): two weeks of 48-bit masks.

    ``j`` maps each of mon..sun to "closed", "unknown" or a list of periods
    ``{"open": "HH:MM"|null, "close": "HH:MM"|null, "certain": bool}``.
    A slot is *sure* only inside a period with both times and ``certain`` true. Everything a gap
    could cover is *maybe*: a missing closing time runs to 06:00 next day, a missing opening time
    starts at 00:00. A slot in neither week is stated closed. Malformed input -> None."""
    if not isinstance(j, dict) or any(d not in j for d in DAYS):
        return None
    sure, maybe = [0] * 7, [0] * 7

    def fill(w, d, a, b):
        for slot in range(a, b):
            w[(d + slot // 48) % 7] |= 1 << (slot % 48)
    for d, name in enumerate(DAYS):
        v = j[name]
        if v == "closed":
            continue
        if v == "unknown":
            fill(maybe, d, 0, 48 + SPILL)
            continue
        if not isinstance(v, list) or not v:
            return None
        for p in v:
            if not isinstance(p, dict):
                return None
            a, b = _hhmm(p.get("open")), _hhmm(p.get("close"))
            if a is False or b is False:
                return None
            if a is not None and b is not None:
                if b <= a:
                    b += 1440
                fill(maybe, d, a // 30, -(-b // 30))
                if p.get("certain") is True:
                    fill(sure, d, -(-a // 30), b // 30)
            elif a is not None:
                fill(maybe, d, a // 30, 48 + SPILL)
            elif b is not None:
                fill(maybe, d, 0, -(-(b + 1440 if b <= SPILL * 30 else b) // 30))
            else:
                fill(maybe, d, 0, 48 + SPILL)
    return sure, [m & ~s for m, s in zip(maybe, sure)]


def is_open(week: list[int] | None, dow: int, slot: int) -> bool:
    return week is not None and bool(week[dow] >> slot & 1)
