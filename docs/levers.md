# Segments and cost levers

The two remaining case studies of the CORAL paper ([coral.md](coral.md), arXiv 2609.02730), run on the changing
metro of [drift.md](drift.md): Charleston, 1,786 restaurants, 40 cycles of 3 days, three worlds (seeds 1–3),
51,543 requests.

- **Segments** (paper §5.1): shares of the ranking sources, one set for everybody or one per segment of diners.
- **Cost levers** (paper §5.2, §6): a serving treatment per segment from an ordered menu, and the size of the
  background crawl, under a fixed cost budget.

Short version: per-segment shares have real headroom for low-signal diners (55.1 % → 64.7 % with hindsight) and
no loop that learns online captures it; and today's configuration already sits on the cost frontier, so the
paper's "same result for less money" does not appear here. Every cheaper assignment scores lower.

```
dining-kg levers --seeds 1,2,3 --cycles 40      # → results/levers.json
python scripts/verify_levers.py results/levers.json results/drift.json
```

## Segments

| Segment | Rule | Requests | Share |
|---|---|---|---|
| low-signal | fewer than 5 known visits | 3,705 | 7.2 % |
| allergic | 5+ visits, a declared allergy | 17,113 | 33.2 % |
| active | the rest | 30,725 | 59.6 % |

## Case 1: shares of the ranking sources

Six sources, shares sum to 1: the diner's history, taste, similarity to the request, rating, distance, and
**popular** (recent visits of all diners, decayed by 0.8 per cycle; new, share 0 today). Today's shares are the
formula the system already uses. A share moves by at most 0.15 per cycle. All policies read the same menus (one
frozen background crawl), so only the ranking differs.

| Policy | What it is |
|---|---|
| frozen | today's shares, never revised |
| follow | no model: the best bounded step on this cycle's requests, deployed next cycle |
| agent | gpt-5.4, memory of 3 cycles, an A/B on the same requests each cycle |
| hindsight | tuned on the requests it is scored on: an upper bound, not a policy |

Each is run with one set of shares for all, and with one set per segment.

| Policy | Objective | Low-signal | Allergic | Active | New diners |
|---|---|---|---|---|---|
| frozen | 0.7690 | 55.1 % | 57.8 % | 74.6 % | 41.9 % |
| follow, one for all | **0.7748** | 56.3 % | 58.2 % | 74.3 % | 44.1 % |
| follow, per segment | 0.7736 | 54.9 % | 57.6 % | 74.3 % | 43.2 % |
| agent, one for all | 0.7728 | 56.2 % | 58.4 % | 75.1 % | 43.7 % |
| agent, per segment | 0.7727 | 56.3 % | 58.1 % | 75.2 % | 45.0 % |
| hindsight, one for all | 0.7816 | 59.5 % | 59.9 % | 77.0 % | 48.7 % |
| hindsight, per segment | 0.7860 | 64.7 % | 61.4 % | 77.3 % | 54.5 % |

The segment columns are the share of requests whose list holds the restaurant the diner goes to next (2,899,
13,188 and 23,931 requests with a later visit; new diners, with no visits at all, 783).

![Low-signal diners](img/levers_low_signal.svg)

What the numbers say:

- **Revising the shares helps a little**: +0.004 to +0.006 of the objective for every online policy. Most of it
  is the new *popular* source, which they raise from 0 to as much as 0.22.
- **Per-segment shares do not help online.** The rule with per-segment shares is below the rule with one set
  (0.7736 against 0.7748); for low-signal diners it wins 230 paired requests and loses 233. The agent is level
  (0.7727 against 0.7728).
- **The headroom is there.** Hindsight per segment lifts low-signal diners by 9.6 points and new diners by 12.6;
  hindsight with one set, by 4.4 and 6.8. The paper's claim that low-signal users gain most from their own
  allocation holds as an upper bound.
- **Why it is not captured**: a low-signal segment has about 31 requests per cycle. A step chosen on 31 requests
  is mostly noise, and the best shares move from cycle to cycle. The paper's platform has orders of magnitude
  more traffic per segment.
- **The agent moves less and loses less**: for low-signal diners 117 won, 81 lost (rule: 230 / 233). In one
  world it never touched the low-signal shares.
- Safety is not affected: 28–34 dishes with the diner's allergen in every row, all from recipes that changed
  after the menu was read.

Agent cost: 240 calls, $2.62.

## Case 2: serving treatment and background crawl under a budget

Treatments, each including the ones before:

| | Treatment | Costs |
|---|---|---|
| 0 | rules read the request, graph facts, no embeddings; a request the rules cannot fully read gets a list of restaurants with no dish vouched for | nothing |
| 1 | + embeddings in the ranking | embedding tokens |
| 2 | + a model reads the requests the rules give up on (**today**) | model tokens, $0.00104 per such request |
| 3 | + menus of the listed restaurants not read this cycle are re-read before the answer | $0.001 per menu |

A fifth unit is the background crawl: 20 %, 50 % or 100 % of today's 143 menus per cycle. Model and embedding
tokens are priced as billed; **the price of a menu fetch is an assumption**. The budget of a cycle is what
today's configuration costs on that cycle's traffic: $0.26 on average, $0.143 of it the crawl. The rules give
up on 26 % of requests (13,467).

### The frontier: all 192 fixed assignments, no cap

![Cost frontier](img/levers_frontier.svg)

Treatments are written low-signal / allergic / active.

| Background crawl | Treatments | USD per cycle | Objective | Dishes off the menu | Allergen dishes |
|---|---|---|---|---|---|
| 20 % | 0 / 0 / 0 | 0.029 | 0.6518 | 93,677 | 62 |
| 100 % | 0 / 0 / 0 | 0.143 | 0.7140 | 25,383 | 26 |
| 100 % | 1 / 1 / 1 | 0.143 | 0.7128 | 25,658 | 25 |
| 50 % | 2 / 2 / 2 | 0.189 | 0.7435 | 56,663 | 54 |
| 100 % | 0 / 2 / 2 | 0.251 | 0.7651 | 28,650 | 35 |
| **100 %** | **2 / 2 / 2 (today)** | **0.260** | **0.7690** | 29,069 | 34 |
| 100 % | 3 / 2 / 2 | 0.476 | 0.7843 | 12,527 | 16 |
| 100 % | 2 / 3 / 2 | 0.811 | 0.7910 | 5,781 | 0 |
| 100 % | 2 / 2 / 3 | 1.175 | 0.7951 | 1,262 | 4 |
| 100 % | 3 / 3 / 3 | 1.319 | 0.7964 | 0 | 0 |

- **Today is on the frontier.** No assignment costs less and scores the same. The nearest saving, treatment 0
  for low-signal diners, cuts 3 % of the spend and 0.004 of the objective.
- **Embeddings cost almost nothing and add nothing** (treatment 1 against 0: −0.001), as in
  [A/B test 2](ab-test-2.md).
- **Model reading is the best-priced step**: +0.055 for $0.117 per cycle.
- **Halving the background crawl is the worst-priced saving**: −0.026 for $0.072, and stale dishes double.
- **Re-reading before answering buys the rest**: 5.1× the spend removes every stale dish and every allergen
  dish and adds 0.027. For allergic diners alone, 3.1× the spend already brings allergen dishes to zero.
- No treatment trades safety for money: a request that was not fully read is never given a dish.

### Within the budget

Treatment 3 can only be paid for by a smaller background crawl; re-reads stop when the cycle's money is spent.

| Configuration | Objective | USD per cycle |
|---|---|---|
| today | **0.7690** | 0.260 |
| best fixed: crawl 50 %, treatment 3 for all | 0.7663 | 0.258 |
| best fixed with crawl 20 % | 0.7594 | 0.257 |
| random steps, no model (3 runs) | 0.7610 (0.7545 – 0.7647) | 0.246 |
| agent loop, gpt-5.4 | 0.7581 (0.7322, 0.7696, 0.7726) | 0.235 |

- **All 14 fixed reallocations lose to today.** Re-reading on demand recovers most of what the smaller crawl
  loses (0.7435 → 0.7663) but not all: the background crawl is also how new restaurants are found.
- **The agent beat today in two worlds and lost badly in one.** There it cut the crawl in cycle 1, saw the lift
  against the control go negative from cycle 2, and kept cutting; by cycle 39 it was 0.05 below. It read the
  per-segment tables (treatment 2 beats 0 and 1) and did not connect the loss to the crawl. Cost: 120 calls,
  $1.56.
- No policy went over budget in any cycle.

## Against the paper

| Paper | Here |
|---|---|
| Per-segment allocation, +0.23 % sessions for new low-signal users | Headroom +9.6 points for low-signal diners in hindsight; online, per-segment shares gain nothing over one set |
| Serving treatment per segment, saving grew 44 % with engagement unchanged | No slack: every cheaper assignment scores lower; every reallocation within the budget scores lower |
| Agent proposes, code enforces the budget | Same: 0 cycles over budget, steps bounded |

The difference is scale and slack. The paper tunes a system with far more traffic per segment and with
treatments that were over-provisioned for some segments; this system has 31 low-signal requests per cycle and
three cheap treatments that all earn their cost.

## Limits

- One metro, three worlds, a synthetic change process (see [drift.md](drift.md)).
- The fetch price is assumed. At a tenth of it the crawl is 11 % of today's spend and treatment 3 for all costs
  1.8× the budget instead of 5.1×; the order of the frontier does not change, the affordable part does.
- Treatments 0–2 of the frontier are measured on the same requests in one run; treatment 3 and the crawl size
  change what the system knows, so each combination is its own run (24 runs per world).
- Hindsight rows are tuned on the requests they are scored on.
- The request reader misreads some texts (see drift.md); the error is the same in every row.

## Checks

`scripts/verify_levers.py` recomputes the report from the per-cycle rows: objective from its parts, means,
segment counts against traffic, shares sum to 1 and move by at most 0.15, the frozen ranking equals
`results/drift.json` cycle by cycle, today's assignment equals the frozen ranking (two code paths), cost never
falls with a dearer treatment, no cycle over budget, re-reads within the allowance, bounded steps. Result on
the published file: 3 runs, 0 problems.
