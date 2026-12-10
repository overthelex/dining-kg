"""Opening hours written as prose, with the true week, for measuring the hours model.

Three kinds of text:
  complete  every day and time is stated in words ("Open Tuesday through Sunday, 5 pm to 10 pm
            (11 pm on Fridays and Saturdays). Closed Mondays."): the true week can be recovered exactly
  partial   some of it is stated ("Dinner nightly from 5", "Kitchen closes at 10, later on weekends")
  vague     nothing usable ("Open late")
The truth is always the full week, so a model that fills a gap with a typical time is caught:
the same vague text belongs to restaurants with different hours.
"""
from __future__ import annotations

import random

DAY = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
ABBR = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def schedule(rng: random.Random) -> dict:
    lunch = rng.random() < 0.55
    s = {"open": rng.choice([660, 690, 720]) if lunch else rng.choice([1020, 1050, 1080]),
         "close": rng.choice([1260, 1290, 1320, 1380]), "lunch": lunch,
         "late_days": (4, 5) if rng.random() < 0.7 else (5, 6),
         "closed_day": rng.choice([0, 0, 1, 6]) if rng.random() < 0.4 else None,
         "split": lunch and rng.random() < 0.35}
    s["close_late"] = s["close"] + rng.choice([0, 60, 120, 180])
    return s


def close_on(s: dict, d: int) -> int:
    return s["close_late"] if d in s["late_days"] else s["close"]


def week(s: dict) -> list[int]:
    w = [0] * 7

    def fill(d, a, b):
        for slot in range(a // 30, b // 30):
            w[(d + slot // 48) % 7] |= 1 << (slot % 48)
    for d in range(7):
        if d == s["closed_day"]:
            continue
        if s["split"]:
            fill(d, s["open"], 900); fill(d, 1050, close_on(s, d))
        else:
            fill(d, s["open"], close_on(s, d))
    return w


def structured(s: dict) -> str:
    """The same hours in the form the deterministic parser reads."""
    def t(m):
        h, mm = (m // 60) % 24, m % 60
        return f"{(h - 1) % 12 + 1}{':%02d' % mm if mm else ''}{'am' if h < 12 else 'pm'}"
    groups = []
    for d in range(7):
        if d == s["closed_day"]:
            val = "closed"
        elif s["split"]:
            val = f"{t(s['open'])}-{t(900)}, {t(1050)}-{t(close_on(s, d))}"
        else:
            val = f"{t(s['open'])}-{t(close_on(s, d))}"
        if groups and groups[-1][2] == val:
            groups[-1][1] = d
        else:
            groups.append([d, d, val])
    return "; ".join(f"{ABBR[a] if a == b else ABBR[a] + '-' + ABBR[b]} {v}" for a, b, v in groups)


def _t(rng: random.Random, m: int) -> str:
    if m % 1440 == 0 and rng.random() < 0.8:
        return "midnight"
    if m == 720 and rng.random() < 0.6:
        return "noon"
    h, mm = (m // 60) % 24, m % 60
    ap = rng.choice([("am", "pm"), (" am", " pm"), (" a.m.", " p.m.")])[h >= 12]
    return f"{(h - 1) % 12 + 1}{':%02d' % mm if mm else ''}{ap}"


def _bare(m: int) -> str:
    return f"{(m // 60 - 1) % 12 + 1}{':30' if m % 60 else ''}"


def _days(rng: random.Random, s: dict) -> tuple[str, str]:
    """-> (phrase for the open days, a separate 'closed' sentence or '')"""
    c = s["closed_day"]
    if c is None:
        return rng.choice(["every day", "seven days a week", "daily", "Monday through Sunday"]), ""
    closed = rng.choice([f"Closed {DAY[c]}s.", f"Closed on {DAY[c]}.", f"We are closed {DAY[c]}s."])
    if c == 0:
        return rng.choice(["Tuesday through Sunday", "Tuesday to Sunday", "Tuesday–Sunday"]), closed
    if c == 6:
        return rng.choice(["Monday through Saturday", "Monday to Saturday"]), closed
    return f"every day except {DAY[c]}", ""


def _late(rng: random.Random, s: dict) -> tuple[str, str]:
    """-> (names of the late days that are open, their closing time) or ('', '')"""
    days = [d for d in s["late_days"] if d != s["closed_day"]]
    if s["close_late"] == s["close"] or not days:
        return "", ""
    names = " and ".join(DAY[d] + "s" for d in days) if rng.random() < 0.6 else " and ".join(DAY[d] for d in days)
    return names, _t(rng, s["close_late"])


def case(rng: random.Random) -> dict:
    s = schedule(rng)
    r = rng.random()
    kind = "complete" if r < 0.5 else "partial" if r < 0.8 else "vague"
    t = lambda m: _t(rng, m)
    if kind == "complete":
        days, closed = _days(rng, s)
        late, late_t = _late(rng, s)
        meal = "Lunch and dinner" if s["lunch"] else "Dinner"
        if s["split"]:
            text = (f"Lunch {t(s['open'])} to {t(900)}, dinner {t(1050)} to {t(s['close'])}"
                    + (f" ({late_t} on {late})" if late else "") + f", {days}. {closed}")
        else:
            text = rng.choice([
                f"Open {days}, {t(s['open'])} to {t(s['close'])}" + (f" ({late_t} on {late})" if late else "") + f". {closed}",
                f"We open at {t(s['open'])} {days} and close at {t(s['close'])}" + (f", {late_t} on {late}" if late else "") + f". {closed}",
                f"{meal} served {days} from {t(s['open'])} until {t(s['close'])}" + (f"; until {late_t} on {late}" if late else "") + f". {closed}"])
    elif kind == "partial":
        k = rng.randrange(4)
        if k == 0:
            text = (f"{'Lunch & dinner' if s['lunch'] else 'Dinner'} "
                    f"{'nightly' if s['closed_day'] is None else 'most nights'} from {_bare(s['open'])}")
        elif k == 1:
            text = f"Kitchen closes at {_bare(s['close'])}, later on weekends"
        elif k == 2:
            days, closed = _days(rng, s)
            text = f"Open {days} from {t(s['open'])}. {closed}"
        else:
            s.update(closed_day=None, split=False, late_days=(4, 5))
            text = f"Monday to Thursday {t(s['open'])} to {t(s['close'])}. Weekend hours vary, please call."
    else:
        text = rng.choice([f"Open {'every day' if s['closed_day'] is None else 'six days a week'} until late",
                           "Hours vary by season, call ahead", "Open late", "Come by for dinner!"])
    return {"text": " ".join(text.split()).replace("..", "."), "week": week(s), "kind": kind, "structured": structured(s)}


def cases(n: int = 400, seed: int = 23) -> list[dict]:
    rng = random.Random(seed)
    return [case(rng) for _ in range(n)]
