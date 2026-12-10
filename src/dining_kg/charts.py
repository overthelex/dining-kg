"""Static SVG charts for docs/ab-test.md, drawn from results/ab_metro.json and results/ab_chains.json.

Plain SVG written by hand (no plotting dependency): horizontal bars, one measure per chart,
colour = which arm (knowledge graph or model without it), every bar labelled with its value."""
from __future__ import annotations

import json
from html import escape
from pathlib import Path

SURFACE, TEXT, MUTED, GRID = "#ffffff", "#191919", "#666666", "#e6e6e6"
COLOR = {"A": "#257de0", "B": "#f47230"}
LEGEND = {"A": "A: knowledge graph", "B": "B: model, no graph"}
W, LEFT, RIGHT, ROW, BAR = 860, 330, 90, 26, 14
FONT = "font-family=\"-apple-system,'Segoe UI',Helvetica,Arial,sans-serif\""


def hbar(path: Path, title: str, note: str, rows: list[tuple[str, float | None, str, str]], vmax: float | None = None):
    """rows: (label, value, arm 'A'|'B', printed value). A value of None draws no bar ("not measured")."""
    vmax = vmax or max([v for _, v, _, _ in rows if v] + [1e-9]) * 1.0
    top, plot = 78, W - LEFT - RIGHT
    h = top + ROW * len(rows) + 44
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {h}" width="{W}" height="{h}" role="img" '
         f'aria-label="{escape(title)}">', f'<rect width="{W}" height="{h}" fill="{SURFACE}"/>',
         f'<text x="16" y="26" {FONT} font-size="15" font-weight="600" fill="{TEXT}">{escape(title)}</text>']
    x = 16
    for arm in ("A", "B"):
        if any(r[2] == arm for r in rows):
            o.append(f'<rect x="{x}" y="40" width="10" height="10" rx="2" fill="{COLOR[arm]}"/>'
                     f'<text x="{x + 15}" y="49" {FONT} font-size="12" fill="{MUTED}">{LEGEND[arm]}</text>')
            x += 160
    for i in range(5):
        gx = LEFT + plot * i / 4
        o.append(f'<line x1="{gx:.1f}" y1="{top - 8}" x2="{gx:.1f}" y2="{top + ROW * len(rows)}" stroke="{GRID}"/>')
    for i, (label, v, arm, shown) in enumerate(rows):
        y = top + ROW * i
        o.append(f'<text x="{LEFT - 10}" y="{y + 15}" text-anchor="end" {FONT} font-size="12" fill="{TEXT}">{escape(label)}</text>')
        w = 0.0
        if v:
            w = max(2.0, plot * min(v, vmax) / vmax)
            o.append(f'<path d="M{LEFT},{y + 4} h{w - 4:.1f} a4,4 0 0 1 4,4 v{BAR - 8} a4,4 0 0 1 -4,4 h-{w - 4:.1f} z" '
                     f'fill="{COLOR[arm]}"><title>{escape(label)}: {escape(shown)}</title></path>')
        o.append(f'<text x="{LEFT + w + 6:.1f}" y="{y + 15}" {FONT} font-size="12" fill="{TEXT}">{escape(shown)}</text>')
    o.append(f'<line x1="{LEFT}" y1="{top - 8}" x2="{LEFT}" y2="{top + ROW * len(rows)}" stroke="{MUTED}"/>')
    o.append(f'<text x="16" y="{h - 14}" {FONT} font-size="11" fill="{MUTED}">{escape(note)}</text></svg>')
    path.write_text("\n".join(o) + "\n")


def _label(name: str) -> str:
    if name == "kg_strict":
        return "graph, strict (default)"
    if name == "kg_trust_inferred":
        return "graph, trusting inferred facts"
    kind, model = name.split(" | ")
    kind = {"rows": "rows", "rows+rule": "rows + evidence rule", "sql_agent": "SQL agent"}[kind]
    return f"{model.replace('-non-reasoning', '')}: {kind}"


def _order(arms: dict) -> list[str]:
    rank = {"kg_strict": 0, "kg_trust_inferred": 1}
    kinds = {"rows": 2, "rows+rule": 3, "sql_agent": 4}
    return sorted(arms, key=lambda n: (rank.get(n, kinds.get(n.split(" | ")[0], 9)), n))


def pct(v: float) -> str:
    return f"{v * 100:.1f} %"


def build(results: Path = Path("results"), out: Path = Path("docs/img")) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    made = []

    def chart(name, title, note, arms, key, fmt=pct, vmax=None, pick=lambda a: True):
        rows = [(_label(n), arms[n].get(key), arms[n]["arm"], "n/a" if arms[n].get(key) is None else fmt(arms[n][key]))
                for n in _order(arms) if pick(arms[n])]
        hbar(out / name, title, note, rows, vmax)
        made.append(out / name)

    m = json.loads((results / "ab_metro.json").read_text())
    a, n = m["arms"], m["requests"]
    note = f"{m['metro']}, synthetic world with known truth; {n} requests from {m['diners']} diners with a restriction."
    chart("ab_metro_allergen.svg", "Requests from allergic diners answered with a dish that contains their allergen",
          note, a, "allergic_requests_with_a_violation_share")
    chart("ab_metro_useful.svg", "Requests answered with at least one dish the diner can eat", note, a,
          "requests_with_a_dish_the_diner_can_eat_share", vmax=1.0)
    chart("ab_metro_closed.svg", "Timed requests (Monday 22:30) answered with a closed restaurant", note, a,
          "timed_requests_with_a_closed_restaurant_share")
    chart("ab_metro_invented.svg", "Requests whose answer has an id that is not in the data, or a dish under the wrong restaurant",
          note, a, "requests_with_invented_ids_share")
    chart("ab_metro_cost.svg", "Price of answering 1,000 requests, USD (model calls at request time)", note, a,
          "usd_per_1000_requests", fmt=lambda v: f"${v:,.2f}")
    chart("ab_metro_latency.svg", "Median time to answer one request, ms", note, a, "latency_ms_p50",
          fmt=lambda v: f"{v:,.0f} ms" if v >= 10 else f"{v:.1f} ms")
    rows = [(_label(k), 1 - v["rows_in_reverse_order"]["same_dishes_share"], "B",
             pct(1 - v["rows_in_reverse_order"]["same_dishes_share"])) for k in _order(a)
            for v in [a[k]] if "rows_in_reverse_order" in v]
    rows = [("graph (same data, any order)", 0.0, "A", "0.0 %")] + rows
    hbar(out / "ab_metro_order.svg", "Requests whose dishes change when the same rows arrive in reverse order",
         note, rows, 1.0)
    made.append(out / "ab_metro_order.svg")

    c = json.loads((results / "ab_chains.json").read_text())
    a = c["arms"]
    note = (f"{c['chains']} real chains, {c['requests']} requests (one allergy, up to 40 printed menu lines); "
            "truth = the chain's own allergen table, not shown to either arm.")
    chart("ab_chains_allergen.svg", "Real chains: requests answered with a dish the chain declares to contain the allergen",
          note, a, "requests_with_a_violation_share")
    chart("ab_chains_useful.svg", "Real chains: requests answered with at least one dish free of the allergen", note, a,
          "requests_with_a_dish_the_diner_can_eat_share", vmax=1.0)
    return made
