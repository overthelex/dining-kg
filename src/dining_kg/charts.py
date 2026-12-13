"""Static SVG charts for the docs, drawn from results/*.json (docs/charts.md, docs/ab-test.md).

Plain SVG written by hand (no plotting dependency): horizontal bars, one measure per chart,
colour = which arm (knowledge graph or model without it), every bar labelled with its value."""
from __future__ import annotations

import json
import math
from html import escape
from pathlib import Path

SURFACE, TEXT, MUTED, GRID = "#ffffff", "#191919", "#666666", "#e6e6e6"
COLOR = {"A": "#257de0", "B": "#f47230"}
LEGEND = {"A": "A: knowledge graph", "B": "B: model, no graph"}
W, LEFT, RIGHT, ROW, BAR = 860, 330, 90, 26, 14
FONT = "font-family=\"-apple-system,'Segoe UI',Helvetica,Arial,sans-serif\""


def hbar(path: Path, title: str, note: str, rows: list[tuple[str, float | None, str, str]], vmax: float | None = None,
         legend: bool = True):
    """rows: (label, value, arm 'A'|'B', printed value). A value of None draws no bar ("not measured")."""
    vmax = vmax or max([v for _, v, _, _ in rows if v] + [1e-9]) * 1.0
    top, plot = 78, W - LEFT - RIGHT
    h = top + ROW * len(rows) + 44
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {h}" width="{W}" height="{h}" role="img" '
         f'aria-label="{escape(title)}">', f'<rect width="{W}" height="{h}" fill="{SURFACE}"/>',
         f'<text x="16" y="26" {FONT} font-size="15" font-weight="600" fill="{TEXT}">{escape(title)}</text>']
    x = 16
    for arm in ("A", "B"):
        if legend and any(r[2] == arm for r in rows):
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



S1, S2 = "#257de0", "#f47230"


def _frame(title: str, h: int, legend: list[tuple[str, str]] = ()) -> list[str]:
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {h}" width="{W}" height="{h}" role="img" '
         f'aria-label="{escape(title)}">', f'<rect width="{W}" height="{h}" fill="{SURFACE}"/>',
         f'<text x="16" y="26" {FONT} font-size="15" font-weight="600" fill="{TEXT}">{escape(title)}</text>']
    x = 16
    for color, name in legend:
        o.append(f'<rect x="{x}" y="40" width="10" height="10" rx="2" fill="{color}"/>'
                 f'<text x="{x + 15}" y="49" {FONT} font-size="12" fill="{MUTED}">{escape(name)}</text>')
        x += 30 + 7 * len(name)
    return o


def _note(o: list[str], h: int, note: str, path: Path):
    o.append(f'<text x="16" y="{h - 14}" {FONT} font-size="11" fill="{MUTED}">{escape(note)}</text></svg>')
    path.write_text("\n".join(o) + "\n")


def grouped(path: Path, title: str, note: str, series: tuple[str, str], rows: list[tuple[str, float, float, str, str]],
            vmax: float | None = None):
    """Two bars per row. rows: (label, value 1, value 2, printed 1, printed 2)."""
    vmax = vmax or max(max(a, b) for _, a, b, _, _ in rows) or 1e-9
    top, plot, rh = 78, W - LEFT - RIGHT, 40
    h = top + rh * len(rows) + 44
    o = _frame(title, h, [(S1, series[0]), (S2, series[1])])
    for i in range(5):
        gx = LEFT + plot * i / 4
        o.append(f'<line x1="{gx:.1f}" y1="{top - 8}" x2="{gx:.1f}" y2="{top + rh * len(rows)}" stroke="{GRID}"/>')
    for i, (label, a, b, sa, sb) in enumerate(rows):
        y = top + rh * i
        o.append(f'<text x="{LEFT - 10}" y="{y + 21}" text-anchor="end" {FONT} font-size="12" fill="{TEXT}">{escape(label)}</text>')
        for k, (v, shown, color, name) in enumerate(((a, sa, S1, series[0]), (b, sb, S2, series[1]))):
            yy, w = y + 4 + 16 * k, 0.0
            if v:
                w = max(5.0, plot * min(v, vmax) / vmax)
                o.append(f'<path d="M{LEFT},{yy} h{w - 4:.1f} a4,4 0 0 1 4,4 v6 a4,4 0 0 1 -4,4 h-{w - 4:.1f} z" fill="{color}">'
                         f'<title>{escape(label)}, {escape(name)}: {escape(shown)}</title></path>')
            o.append(f'<text x="{LEFT + w + 6:.1f}" y="{yy + 11}" {FONT} font-size="11" fill="{TEXT}">{escape(shown)}</text>')
    o.append(f'<line x1="{LEFT}" y1="{top - 8}" x2="{LEFT}" y2="{top + rh * len(rows)}" stroke="{MUTED}"/>')
    _note(o, h, note, path)


def interval(path: Path, title: str, note: str, rows: list[tuple[str, float, float, float]], vmax: float):
    """A dot with its 95 % interval per row. rows: (label, value, low, high), all shares."""
    top, plot = 62, W - LEFT - RIGHT
    h = top + ROW * len(rows) + 62
    o = _frame(title, h)
    X = lambda v: LEFT + plot * v / vmax
    for i in range(6):
        v = vmax * i / 5
        o.append(f'<line x1="{X(v):.1f}" y1="{top - 8}" x2="{X(v):.1f}" y2="{top + ROW * len(rows)}" stroke="{GRID}"/>'
                 f'<text x="{X(v):.1f}" y="{top + ROW * len(rows) + 16}" text-anchor="middle" {FONT} font-size="11" '
                 f'fill="{MUTED}">{v * 100:.0f} %</text>')
    for i, (label, v, lo, hi) in enumerate(rows):
        y = top + ROW * i + 11
        o.append(f'<text x="{LEFT - 10}" y="{y + 4}" text-anchor="end" {FONT} font-size="12" fill="{TEXT}">{escape(label)}</text>'
                 f'<line x1="{X(lo):.1f}" y1="{y}" x2="{X(hi):.1f}" y2="{y}" stroke="{S1}" stroke-width="2"/>'
                 f'<circle cx="{X(v):.1f}" cy="{y}" r="5" fill="{S1}" stroke="{SURFACE}" stroke-width="2">'
                 f'<title>{escape(label)}: {v * 100:.1f} % ({lo * 100:.1f}–{hi * 100:.1f})</title></circle>'
                 f'<text x="{X(hi) + 8:.1f}" y="{y + 4}" {FONT} font-size="12" fill="{TEXT}">{v * 100:.1f} %</text>')
    _note(o, h, note, path)


def lines(path: Path, title: str, note: str, xs: list[float], series: list[tuple[str, list[float]]], xlabel: str,
          ymax: float):
    """Up to two lines over the same x values; y values are shares."""
    left, top, ph, pw = 60, 70, 250, W - 60 - 210
    h = top + ph + 78
    o = _frame(title, h)
    X = lambda v: left + pw * v / max(xs)
    Y = lambda v: top + ph * (1 - v / ymax)
    for i in range(5):
        v = ymax * i / 4
        o.append(f'<line x1="{left}" y1="{Y(v):.1f}" x2="{left + pw}" y2="{Y(v):.1f}" stroke="{GRID}"/>'
                 f'<text x="{left - 8}" y="{Y(v) + 4:.1f}" text-anchor="end" {FONT} font-size="11" fill="{MUTED}">{v * 100:.0f} %</text>')
    for x in xs:
        if x in (xs[0], xs[-1]) or x >= max(xs) / 8:
            o.append(f'<text x="{X(x):.1f}" y="{top + ph + 16}" text-anchor="middle" {FONT} font-size="11" fill="{MUTED}">{x:,.0f}</text>')
    o.append(f'<text x="{left + pw / 2:.1f}" y="{top + ph + 36}" text-anchor="middle" {FONT} font-size="11" fill="{MUTED}">{escape(xlabel)}</text>')
    for (name, ys), color in zip(series, (S1, S2)):
        pts = " ".join(f"{X(x):.1f},{Y(y):.1f}" for x, y in zip(xs, ys))
        o.append(f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="2" stroke-linejoin="round"/>')
        for x, y in zip(xs, ys):
            o.append(f'<circle cx="{X(x):.1f}" cy="{Y(y):.1f}" r="4" fill="{color}" stroke="{SURFACE}" stroke-width="2">'
                     f'<title>{escape(name)}, {x:,.0f}: {y * 100:.1f} %</title></circle>')
        o.append(f'<text x="{X(xs[-1]) + 10:.1f}" y="{Y(ys[-1]) - 2:.1f}" {FONT} font-size="12" fill="{TEXT}">{escape(name)}</text>'
                 f'<text x="{X(xs[-1]) + 10:.1f}" y="{Y(ys[-1]) + 13:.1f}" {FONT} font-size="12" font-weight="600" fill="{TEXT}">{ys[-1] * 100:.1f} %</text>')
    _note(o, h, note, path)


def scatter(path: Path, title: str, note: str, pts: list[tuple[str, float, float]], xlabel: str, ylabel: str,
            xmax: float, ymax: float):
    """One labelled dot per model. pts: (label, x in USD, y as a share)."""
    left, top, ph, pw = 60, 70, 280, W - 60 - 170
    h = top + ph + 78
    o = _frame(title, h)
    X = lambda v: left + pw * v / xmax
    Y = lambda v: top + ph * (1 - v / ymax)
    for i in range(5):
        v = ymax * i / 4
        o.append(f'<line x1="{left}" y1="{Y(v):.1f}" x2="{left + pw}" y2="{Y(v):.1f}" stroke="{GRID}"/>'
                 f'<text x="{left - 8}" y="{Y(v) + 4:.1f}" text-anchor="end" {FONT} font-size="11" fill="{MUTED}">{v * 100:.0f} %</text>')
        x = xmax * i / 4
        o.append(f'<text x="{X(x):.1f}" y="{top + ph + 16}" text-anchor="middle" {FONT} font-size="11" fill="{MUTED}">${x:.2f}</text>')
    o.append(f'<text x="{left + pw / 2:.1f}" y="{top + ph + 36}" text-anchor="middle" {FONT} font-size="11" fill="{MUTED}">{escape(xlabel)}</text>'
             f'<text x="{left}" y="{top - 12}" {FONT} font-size="11" fill="{MUTED}">{escape(ylabel)}</text>')
    for label, x, y in pts:
        o.append(f'<circle cx="{X(x):.1f}" cy="{Y(y):.1f}" r="5" fill="{S1}" stroke="{SURFACE}" stroke-width="2">'
                 f'<title>{escape(label)}: ${x:.2f}, {y * 100:.1f} %</title></circle>'
                 f'<text x="{X(x) + 9:.1f}" y="{Y(y) + 4:.1f}" {FONT} font-size="12" fill="{TEXT}">{escape(label)}</text>')
    _note(o, h, note, path)


def _m(name: str) -> str:
    return name.replace("-non-reasoning", "").replace("-2024-11-20", "").replace("grok-4-1-fast", "grok-4.1-fast").replace("grok-4-20", "grok-4.20")


def build_bench(results: Path = Path("results"), out: Path = Path("docs/img")) -> list[Path]:
    """Charts of what the graph does and of the model benchmarks."""
    out.mkdir(parents=True, exist_ok=True)
    L = lambda f: json.loads((results / f).read_text())
    made = []

    def add(name):
        made.append(out / name)
        return out / name

    # ---- what the graph does -----------------------------------------------------------------------
    p = L("parser.json")
    st = p["status_share"]
    names = {"resolved": "settled by the parser, no model", "escalate:unknown_term": "to a model: a word not in the ontology",
             "escalate:unknown_dish": "to a model: a dish name not known",
             "escalate:unknown_term+declared": "to a model: unknown word, allergens declared"}
    hbar(add("kg_parser_share.svg"), f"Where {p['lines']:,} menu lines are settled",
         f"Whole synthetic world. Parser: {p['resolved_lines_with_missed_allergen']} resolved lines with a missed allergen, "
         f"{p['microseconds_per_line']:.0f} microseconds per line.",
         [(names.get(k, k), v, "A", pct(v)) for k, v in sorted(st.items(), key=lambda kv: -kv[1])], 1.0, legend=False)
    d = L("delta.json")
    steps = [("menu lines changed", d["lines_changed"]), ("of them: text is new (not a price change)", d["lines_needing_parse"]),
             ("of them: need a model", d["lines_needing_llm"])]
    hbar(add("kg_daily_change.svg"), "One day of menu changes: how little reaches a model",
         f"{d['restaurants_changed']:,} of {d['restaurants']:,} restaurants changed their menu that day; "
         f"{d['llm_calls_per_changed_line']:.3f} model calls per changed line.",
         [(n, v, "A", f"{v:,}") for n, v in steps], d["lines_changed"] * 1.05, legend=False)
    c = L("coverage.json")["curve"]
    lines(add("kg_learning_curve.svg"), "Real US menus: what the parser can read as it learns from model answers",
          "300 held-out restaurants, 16,479 lines (allmenus dataset). Terms and dishes the model explained are added to the ontology.",
          [x["restaurants_learned_from"] for x in c],
          [("dish name known", [x["dish_name_known_share"] for x in c]),
           ("line fully read by the parser", [x["resolved_share"] for x in c])],
          "restaurants the ontology has learned from", 0.8)
    e = L("e2e.json")
    v = e["variants"]
    order = [("oracle_ground_truth", "ground truth (upper bound)"), ("parser+gpt-oss-120b", "graph, strict (default)"),
             ("parser+gpt-oss-120b_strict_diets", "graph, strict incl. diets"),
             ("parser+gpt-oss-120b_trust_inferred", "graph, trusting inferred facts")]
    note = f"{e['metro']}, {e['users']} diners, {v['parser+gpt-oss-120b']['restricted_requests']} requests from diners with a restriction; no model call at request time."
    grouped(add("kg_e2e_violations.svg"), "Dishes shown to restricted diners that break the restriction", note,
            ("contain the diner's allergen", "break the diet only"),
            [(n, v[k]["of_which_allergen"], v[k]["unsafe_dishes_shown"] - v[k]["of_which_allergen"],
              str(v[k]["of_which_allergen"]), str(v[k]["unsafe_dishes_shown"] - v[k]["of_which_allergen"])) for k, n in order])
    grouped(add("kg_e2e_hit.svg"), "A held-out visit of the diner is in the top 10", note,
            ("with the diner's history", "without history"),
            [(n, v[k]["hit_at_10_holdout"], v[k]["hit_at_10_no_history_baseline"], pct(v[k]["hit_at_10_holdout"]),
              pct(v[k]["hit_at_10_no_history_baseline"])) for k, n in order], 1.0)
    rows = []
    for f, share in (("il0", "0 %"), ("il15", "15 %"), ("il30", "30 %")):
        x = L(f"e2e_real_world_{f}.json")["variants"]["parser+gpt-oss-120b"]
        rows.append((f"{share} of restaurants print ingredients", x["safe_choice_kept_share"], x["no_confirmed_restaurant_share"],
                     pct(x["safe_choice_kept_share"]), pct(x["no_confirmed_restaurant_share"])))
    grouped(add("kg_ingredient_lists.svg"), "Strict mode: what an allergic diner still gets as restaurants print ingredient lists",
            "Same metro, three synthetic worlds. Allergy violations are 0 in all three.",
            ("truly safe dishes still visible", "requests with no confirmed restaurant"), rows, 1.0)
    nr = e["new_restaurants"]
    grouped(add("kg_new_places.svg"), "Diners for whom a never-visited held-out restaurant is in the list",
            f"{nr['diners_with_a_new_held_out_restaurant']} diners; {pct(nr['new_share_of_held_out_restaurants'])} of held-out restaurants are new to the diner.",
            ("top 10", "top 30"),
            [(k, nr[k]["top_10"]["diners_with_a_hit_share"], nr[k]["top_30"]["diners_with_a_hit_share"],
              pct(nr[k]["top_10"]["diners_with_a_hit_share"]), pct(nr[k]["top_30"]["diners_with_a_hit_share"]))
             for k in ("profile", "profile, only new places", "no profile, only new places", "no profile")], 1.0)
    ll = next(iter(e["learning_loop"].values()))
    hbar(add("kg_learning_loop.svg"), f"Menu lines sent to a model in a second metro ({ll['metro']}), before and after learning",
         f"{ll['lines']:,} lines; {ll['promoted']['terms']} terms and {ll['promoted']['dishes']} dishes learned from the first metro; "
         f"{ll['after']['resolved_lines_with_missed_allergen']} missed allergens on resolved lines.",
         [("before learning", ll["before"]["escalated_share"], "A", pct(ll["before"]["escalated_share"])),
          ("after learning", ll["after"]["escalated_share"], "A", pct(ll["after"]["escalated_share"]))], 0.4, legend=False)

    # ---- model benchmarks --------------------------------------------------------------------------
    m = L("menu_n2000.json")["models"]
    ms = sorted(m, key=lambda k: m[k]["missed_share_when_recipe_knowledge_needed"])
    interval(add("models_menu_missed.svg"), "Menu lines that leave ingredients out: answers with a missed allergen (95 % interval)",
             "2,000 synthetic lines the parser escalated. When every ingredient is printed all six models miss 0–0.2 %.",
             [(_m(k), m[k]["missed_share_when_recipe_knowledge_needed"], *m[k]["missed_recipe_ci95"]) for k in ms], 0.25)
    scatter(add("models_menu_price.svg"), "Menu lines: price against missed allergens",
            "Same 2,000 lines. Lower and further left is better; price is per 1,000 lines, one line per call.",
            [(_m(k), m[k]["usd_per_1000_lines"], m[k]["missed_share_when_recipe_knowledge_needed"]) for k in ms],
            "USD per 1,000 menu lines", "missed an allergen, ingredients left out", 3.6, 0.24)
    g = L("gold.json")
    gm = {k: x for k, x in g["models"].items() if "per call" not in k}
    gs = sorted(gm, key=lambda k: gm[k]["name_only"]["items_with_missed_allergen_share"])
    grouped(add("models_chain_tables.svg"), "Real chain allergen tables: items answered with a declared allergen missed",
            f"{g['items']:,} items of 15 US and UK chains; truth = the chain's own allergen table.",
            ("only the dish name is printed", "ingredients are printed"),
            [(_m(k), gm[k]["name_only"]["items_with_missed_allergen_share"], gm[k]["with_description"]["items_with_missed_allergen_share"],
              pct(gm[k]["name_only"]["items_with_missed_allergen_share"]), pct(gm[k]["with_description"]["items_with_missed_allergen_share"]))
             for k in gs], 1.0)
    hm = L("hours_model.json")
    hs = sorted(hm["models"], key=lambda k: (hm["models"][k]["all"]["texts_with_wrongly_open_slot"]
                                             + hm["models"][k]["all"]["texts_with_wrongly_closed_slot"]))
    grouped(add("models_hours.svg"), "Opening hours written as prose: texts read with a wrong slot",
            f"{hm['n']} texts ({hm['distinct_texts']} distinct). Wrongly open sends a diner to a closed door; wrongly closed hides an open restaurant.",
            ("texts with a slot wrongly open", "texts with a slot wrongly closed"),
            [(_m(k), hm["models"][k]["all"]["texts_with_wrongly_open_slot"], hm["models"][k]["all"]["texts_with_wrongly_closed_slot"],
              str(hm["models"][k]["all"]["texts_with_wrongly_open_slot"]), str(hm["models"][k]["all"]["texts_with_wrongly_closed_slot"]))
             for k in hs])
    q = L("query.json")["models"]
    qs = sorted(q, key=lambda k: -q[k]["all_requests"]["exact_intent_share"])
    hbar(add("models_requests.svg"), "Free-text requests: the whole intent read exactly",
         "All fields right at once: cuisines, diets, allergens to exclude, price limit, radius, sort order.",
         [(_m(k), q[k]["all_requests"]["exact_intent_share"], "A", pct(q[k]["all_requests"]["exact_intent_share"])) for k in qs],
         1.0, legend=False)
    return made


def _label(name: str) -> str:
    if name == "kg_strict":
        return "graph, strict (default)"
    if name == "kg_trust_inferred":
        return "graph, trusting inferred facts"
    kind, model = name.split(" | ")
    kind = {"rows": "rows", "rows+rule": "rows + evidence rule", "sql_agent": "SQL agent"}[kind]
    return f"{_m(model)}: {kind}"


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


AB2_ORDER = ["kg_strict", "kg_trust_inferred", "hybrid", "emb", "emb, restrictions in the query", "emb + filter by description",
             "emb + trained filter", "emb+model"]
AB2_LABEL = {"kg_strict": "graph, strict (default)", "kg_trust_inferred": "graph, trusting inferred facts",
             "hybrid": "hybrid: graph filter, embeddings in the ranking", "emb": "embeddings: request as worded",
             "emb, restrictions in the query": "embeddings: allergies written into the request",
             "emb + filter by description": "embeddings + filter by allergen description",
             "emb + trained filter": "embeddings + trained filter", "emb+model": "embeddings + "}


def build_ab2(results: Path = Path("results"), out: Path = Path("docs/img"), embed: str = "text-embedding-3-large") -> list[Path]:
    """Charts of A/B test 2 (embeddings against the graph), for one embedding model."""
    out.mkdir(parents=True, exist_ok=True)
    made = []

    def rows_of(arms, key, fmt):
        rows = []
        for kind in AB2_ORDER:
            for n, a in arms.items():
                p = n.split(" | ")
                if p[0] != kind or (len(p) > 1 and p[1] != embed) or a.get(key) is None:
                    continue
                label = AB2_LABEL[kind] + (_m(p[2]) if kind == "emb+model" else "")
                rows.append((label, a[key], "A" if a["approach"] in ("graph", "hybrid") else "B", fmt(a[key])))
        return rows

    def chart(name, title, note, arms, key, fmt=pct, vmax=None):
        hbar(out / name, title, note, rows_of(arms, key, fmt), vmax)
        made.append(out / name)

    m = json.loads((results / "ab2_metro.json").read_text())
    note = (f"{m['metro']}, synthetic world with known truth; {m['requests']} requests, answers of up to 10 restaurants "
            f"with 3 dishes each; vectors from {embed}.")
    chart("ab2_metro_missed.svg", "Suitable restaurants missed in the 10-restaurant answer", note, m["arms"], "missed_at_10_share")
    chart("ab2_metro_allergen.svg", "Dishes shown to allergic diners that contain their allergen", note, m["arms"], "allergen_dish_share")
    chart("ab2_metro_allergen_requests.svg", "Requests from allergic diners answered with a dish that contains their allergen",
          note, m["arms"], "allergic_requests_with_an_allergen_dish_share", vmax=1.0)
    chart("ab2_metro_taste.svg", "Requests whose answer holds a restaurant the diner later visited", note, m["arms"],
          "later_visit_in_the_list_share", vmax=1.0)
    c = json.loads((results / "ab2_chains.json").read_text())
    note = f"{c['chains']} real chains, {c['requests']} requests; truth is the chain's own allergen table; vectors from {embed}."
    chart("ab2_chains_allergen.svg", "Real chains: dishes shown that the chain declares to contain the diner's allergen",
          note, c["arms"], "allergen_dish_share")
    chart("ab2_chains_missed.svg", "Real chains: safe dishes missing from the 10-dish answer", note, c["arms"],
          "safe_dishes_missed_share", vmax=1.0)
    return made


# ---------------------------------------------------------------------------
# drift: a metro that changes every cycle
# ---------------------------------------------------------------------------
DRIFT = [("frozen", "frozen (never revised)", "#666666", ""), ("rule", "rule on shares, no model", "#f47230", ""),
         ("priority", "priority rule, no model", "#f2a600", ""),
         ("climb", "random steps", "#00b894", ""), ("agent", "agent loop", "#257de0", ""),
         ("informed", "reference: knows what changed", "#191919", "5 4"), ("unlimited", "reference: no crawl budget", "#999999", "2 3")]


def timeseries(path: Path, title: str, note: str, xs: list[int], series: list[tuple[str, list[float], str, str]], xlabel: str,
               fmt, ymin: float | None = None, ymax: float | None = None, bands=(), marks=()):
    """Lines over cycles. series: (name, ys, colour, dash); bands: (x0, x1, label); marks: (x, label)."""
    left, top, ph, pw = 64, 84, 280, W - 64 - 30
    h = top + ph + 76
    vals = [y for _, ys, _, _ in series for y in ys]
    lo = min(vals) if ymin is None else ymin
    hi = max(vals) if ymax is None else ymax
    raw = (hi - lo) / 4 or 1.0                              # round steps between grid lines
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    lo, hi = math.floor(lo / step + 1e-9) * step, math.ceil(hi / step - 1e-9) * step
    ticks = [lo + step * i for i in range(int(round((hi - lo) / step)) + 1)]
    legend, x, row = [], 16, 0
    for name, _, color, dash in series:
        if x + 40 + 6.4 * len(name) > W - 10 and x > 16:        # the legend wraps instead of running off the chart
            x, row = 16, row + 1
        legend.append((x, 46 + 18 * row, name, color, dash))
        x += 40 + 6.4 * len(name)
    top += 18 * row
    h += 18 * row
    o = _frame(title, h)
    for x, y, name, color, dash in legend:
        o.append(f'<line x1="{x}" y1="{y}" x2="{x + 22}" y2="{y}" stroke="{color}" stroke-width="2.5"'
                 + (f' stroke-dasharray="{dash}"' if dash else "") + "/>"
                 f'<text x="{x + 27}" y="{y + 4}" {FONT} font-size="12" fill="{MUTED}">{escape(name)}</text>')
    X = lambda v: left + pw * (v - xs[0]) / max(1, xs[-1] - xs[0])
    Y = lambda v: top + ph * (1 - (v - lo) / (hi - lo))
    for k, (x0, x1, label) in enumerate(bands):
        o.append(f'<rect x="{X(x0):.1f}" y="{top}" width="{X(x1) - X(x0):.1f}" height="{ph}" fill="#000000" fill-opacity="0.05"/>'
                 f'<text x="{X(x0) + 3:.1f}" y="{top + 12 + 12 * k}" {FONT} font-size="10" fill="{MUTED}">{escape(label)}</text>')
    for v in ticks:
        o.append(f'<line x1="{left}" y1="{Y(v):.1f}" x2="{left + pw}" y2="{Y(v):.1f}" stroke="{GRID}"/>'
                 f'<text x="{left - 8}" y="{Y(v) + 4:.1f}" text-anchor="end" {FONT} font-size="11" fill="{MUTED}">{fmt(v)}</text>')
    for k, (xm, label) in enumerate(marks):
        o.append(f'<line x1="{X(xm):.1f}" y1="{top}" x2="{X(xm):.1f}" y2="{top + ph}" stroke="{MUTED}" stroke-dasharray="1 3"/>'
                 f'<text x="{X(xm) + 3:.1f}" y="{top + ph - 6 - 12 * k}" {FONT} font-size="10" fill="{MUTED}">{escape(label)}</text>')
    for xv in xs:
        if xv % 5 == 0:
            o.append(f'<text x="{X(xv):.1f}" y="{top + ph + 16}" text-anchor="middle" {FONT} font-size="11" fill="{MUTED}">{xv}</text>')
    o.append(f'<text x="{left + pw / 2:.1f}" y="{top + ph + 36}" text-anchor="middle" {FONT} font-size="11" fill="{MUTED}">{escape(xlabel)}</text>')
    for name, ys, color, dash in series:
        pts = " ".join(f"{X(a):.1f},{Y(b):.1f}" for a, b in zip(xs, ys))
        o.append(f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="2" stroke-linejoin="round"'
                 + (f' stroke-dasharray="{dash}"' if dash else "") + f"><title>{escape(name)}</title></polyline>")
    _note(o, h, note, path)


def build_drift(results: Path = Path("results"), out: Path = Path("docs/img")) -> list[Path]:
    r = json.loads((results / "drift.json").read_text())
    runs, T = r["runs"], r["parameters"]["cycles"]
    xs, made = list(range(T)), []

    def of(run, key, value):
        """One line per policy; the random-step runs are averaged."""
        rows = []
        for key_, label, color, dash in DRIFT:
            names = [n for n in run["policies"] if n.split()[0] == key_]
            if key and key_ not in key:
                continue
            ys = [sum(value(run["policies"][n]["cycles"][t]) for n in names) / len(names) for t in xs]
            rows.append((label, ys, color, dash))
        return rows

    run = runs[0]
    sch = run["schedule"]
    bands = [(sch["seasonal_menu_wave"][0], sch["seasonal_menu_wave"][0] + sch["seasonal_menu_wave"][1], "seasonal menus"),
             (sch["opening_burst"][0], sch["opening_burst"][0] + sch["opening_burst"][1], "openings")]
    marks = [(sch["chain_relaunch"], "chains relaunch menus"), (sch["embedding_model_replaced"], "embedding model replaced")]
    note = (f"{r['metro']}, world {run['seed']} of {len(runs)}; {run['crawl_budget_per_cycle']} of {run['menu_sources']} menus "
            f"crawled per cycle of {r['parameters']['cycle_days']} days. Random steps: mean of {sum(n.startswith('climb') for n in run['policies'])} runs.")
    timeseries(out / "drift_objective.svg", "Objective per cycle while the city changes", note, xs,
               of(run, None, lambda c: c["objective"]), "cycle", lambda v: f"{v:.2f}", bands=bands, marks=marks)
    timeseries(out / "drift_off_menu.svg", "Shown dishes that are no longer on the menu, per cycle", note, xs,
               of(run, ("frozen", "rule", "priority", "climb", "agent", "informed"), lambda c: c["dishes_no_longer_on_the_menu"]), "cycle",
               lambda v: f"{v:.0f}", ymin=0, bands=bands, marks=marks)
    series = []
    for key_, label, color, dash in DRIFT[:5]:
        ys = [0.0] * T
        for run_ in runs:
            names, ref, acc = [n for n in run_["policies"] if n.split()[0] == key_], run_["policies"]["informed"]["cycles"], 0.0
            for t in xs:
                acc += sum(ref[t]["objective"] - run_["policies"][n]["cycles"][t]["objective"] for n in names) / len(names)
                ys[t] += acc / len(runs)
        series.append((label, ys, color, dash))
    timeseries(out / "drift_shortfall.svg", "Cumulative shortfall against the informed reference", 
               f"{r['metro']}; mean of {len(runs)} worlds. Shortfall = sum over cycles of (reference objective - policy objective); lower is better.",
               xs, series, "cycle", lambda v: f"{v:.2f}")
    made += [out / "drift_objective.svg", out / "drift_off_menu.svg", out / "drift_shortfall.svg"]
    return made


def build_levers(results: Path = Path("results"), out: Path = Path("docs/img")) -> list[Path]:
    """Segments (who gains from shares of their own) and the cost frontier of serving treatments."""
    r = json.loads((results / "levers.json").read_text())
    runs = r["runs"]
    rows = []
    for name in runs[0]["rank"]:
        hit = sum(round(x["rank"][name]["segments"]["low_signal"]["later_visit_in_list"]
                        * x["rank"][name]["segments"]["low_signal"]["requests_with_a_later_visit"]) for x in runs)
        n = sum(x["rank"][name]["segments"]["low_signal"]["requests_with_a_later_visit"] for x in runs)
        rows.append((name, hit / n, "A", f"{100 * hit / n:.1f} %"))
    hbar(out / "levers_low_signal.svg", "Low-signal diners: requests whose list holds the restaurant they go to next",
         f"{r['metro']}, {len(runs)} worlds, {n} requests of diners with fewer than 5 known visits. Hindsight rows are tuned on the requests they are scored on.",
         rows, vmax=max(v for _, v, _, _ in rows) * 1.15, legend=False)

    mean = lambda vals: sum(vals) / len(vals)
    fr = [(mean([x["serve"]["frontier"][i]["mean_spend_usd"] for x in runs]), mean([x["serve"]["frontier"][i]["mean_objective"] for x in runs]),
           f) for i, f in enumerate(runs[0]["serve"]["frontier"])]
    today = next(p for p in fr if p[2]["background_crawl"] == 1.0 and set(p[2]["treatments"].values()) == {2})
    cap = [(mean([x["serve"]["within_budget"][i]["mean_spend_usd"] for x in runs]), mean([x["serve"]["within_budget"][i]["mean_objective"] for x in runs]),
            p) for i, p in enumerate(runs[0]["serve"]["within_budget"])]
    best = max(cap, key=lambda p: p[1])
    pol = {n: (mean([x["serve"]["policies"][n]["mean_spend_usd"] for x in runs]), mean([x["serve"]["policies"][n]["mean_objective"] for x in runs]))
           for n in runs[0]["serve"]["policies"]}
    climbs = [v for n, v in pol.items() if n.startswith("random")]
    marks = [("today", today[0], today[1], "#666666"),
             ("best fixed assignment within the budget", best[0], best[1], "#f47230")]
    if "agent" in pol:
        marks.append(("agent loop", *pol["agent"], "#257de0"))
    if climbs:
        marks.append(("random steps", mean([c[0] for c in climbs]), mean([c[1] for c in climbs]), "#00b386"))
    left, top, ph, pw = 64, 84, 300, W - 64 - 30
    h = top + ph + 76
    xmax = max(p[0] for p in fr) * 1.04
    lo = math.floor(min(p[1] for p in fr) / 0.02) * 0.02
    hi = math.ceil(max(p[1] for p in fr) / 0.02) * 0.02
    o = _frame("What a cycle costs and what it buys: every fixed assignment of treatments", h)
    x = 16
    for name, _, _, color in [("a fixed assignment, no budget cap", 0, 0, "#c4c4c4")] + marks:
        o.append(f'<circle cx="{x + 5}" cy="46" r="5" fill="{color}"/>'
                 f'<text x="{x + 15}" y="50" {FONT} font-size="12" fill="{MUTED}">{escape(name)}</text>')
        x += 32 + 6.4 * len(name)
    X = lambda v: left + pw * v / xmax
    Y = lambda v: top + ph * (1 - (v - lo) / (hi - lo))
    for i in range(int(round((hi - lo) / 0.02)) + 1):
        v = lo + 0.02 * i
        o.append(f'<line x1="{left}" y1="{Y(v):.1f}" x2="{left + pw}" y2="{Y(v):.1f}" stroke="{GRID}"/>'
                 f'<text x="{left - 8}" y="{Y(v) + 4:.1f}" text-anchor="end" {FONT} font-size="11" fill="{MUTED}">{v:.2f}</text>')
    step = 0.25 if xmax > 1 else 0.1
    for i in range(int(xmax / step) + 1):
        o.append(f'<text x="{X(step * i):.1f}" y="{top + ph + 16}" text-anchor="middle" {FONT} font-size="11" fill="{MUTED}">${step * i:.2f}</text>')
    o.append(f'<line x1="{X(today[0]):.1f}" y1="{top}" x2="{X(today[0]):.1f}" y2="{top + ph}" stroke="{MUTED}" stroke-dasharray="1 3"/>'
             f'<text x="{X(today[0]) + 4:.1f}" y="{top + ph - 6}" {FONT} font-size="10" fill="{MUTED}">budget = today\'s spend</text>')
    o.append(f'<text x="{left + pw / 2:.1f}" y="{top + ph + 36}" text-anchor="middle" {FONT} font-size="11" fill="{MUTED}">mean spend per cycle, USD</text>'
             f'<text x="{left}" y="{top - 10}" {FONT} font-size="11" fill="{MUTED}">mean objective</text>')
    for sx, sy, f in fr:
        lv = "/".join(str(v) for v in f["treatments"].values())
        o.append(f'<circle cx="{X(sx):.1f}" cy="{Y(sy):.1f}" r="3" fill="#c4c4c4"><title>background crawl {f["background_crawl"]}, '
                 f'treatments {lv}: ${sx:.3f}, {sy:.4f}</title></circle>')
    for name, sx, sy, color in marks:
        o.append(f'<circle cx="{X(sx):.1f}" cy="{Y(sy):.1f}" r="6" fill="{color}" stroke="{SURFACE}" stroke-width="2">'
                 f'<title>{escape(name)}: ${sx:.3f}, {sy:.4f}</title></circle>')
    # inset: the neighbourhood of the budget, where the four marks sit within thousandths of each other
    mx, my = [m[1] for m in marks], [m[2] for m in marks]
    x0, x1 = min(mx) - 0.012, max(mx) + 0.012
    y0, y1 = math.floor((min(my) - 0.002) / 0.005) * 0.005, math.ceil((max(my) + 0.002) / 0.005) * 0.005
    bx, by, bw, bh = left + pw * 0.44, top + ph * 0.44, pw * 0.54, ph * 0.50
    IX = lambda v: bx + 52 + (bw - 300) * (v - x0) / (x1 - x0)
    IY = lambda v: by + 32 + (bh - 46) * (1 - (v - y0) / (y1 - y0))
    o.append(f'<rect x="{X(x0):.1f}" y="{Y(y1):.1f}" width="{X(x1) - X(x0):.1f}" height="{Y(y0) - Y(y1):.1f}" fill="none" stroke="{MUTED}"/>'
             f'<line x1="{X(x1):.1f}" y1="{Y(y0):.1f}" x2="{bx:.1f}" y2="{by:.1f}" stroke="{MUTED}" stroke-dasharray="2 3"/>'
             f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="4" fill="{SURFACE}" stroke="{MUTED}"/>'
             f'<text x="{bx + 8:.1f}" y="{by + 14:.1f}" {FONT} font-size="10" fill="{MUTED}">enlarged: around the budget</text>')
    for i in range(int(round((y1 - y0) / 0.005)) + 1):
        v = y0 + 0.005 * i
        o.append(f'<line x1="{bx + 40:.1f}" y1="{IY(v):.1f}" x2="{bx + bw - 8:.1f}" y2="{IY(v):.1f}" stroke="{GRID}"/>'
                 f'<text x="{bx + 36:.1f}" y="{IY(v) + 3:.1f}" text-anchor="end" {FONT} font-size="10" fill="{MUTED}">{v:.3f}</text>')
    for sx, sy, f in fr:
        if x0 <= sx <= x1 and y0 <= sy <= y1:
            o.append(f'<circle cx="{IX(sx):.1f}" cy="{IY(sy):.1f}" r="3" fill="#c4c4c4"/>')
    for name, sx, sy, color in marks:
        o.append(f'<circle cx="{IX(sx):.1f}" cy="{IY(sy):.1f}" r="6" fill="{color}" stroke="{SURFACE}" stroke-width="2"/>'
                 f'<text x="{IX(sx) + 10:.1f}" y="{IY(sy) + 4:.1f}" {FONT} font-size="11" fill="{TEXT}">'
                 f'{escape(name.replace("best fixed assignment within the budget", "best fixed in budget"))}: {sy:.4f}, ${sx:.3f}</text>')
    _note(o, h, f"{r['metro']}, mean of {len(runs)} worlds, {len(fr)} assignments: crawl size x a treatment per segment. "
          f"A menu fetch is priced at ${runs[0]['serve']['prices']['menu_fetch_usd']} (assumption).", out / "levers_frontier.svg")
    return [out / "levers_low_signal.svg", out / "levers_frontier.svg"]
