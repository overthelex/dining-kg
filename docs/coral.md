# CORAL: what the paper does and what we took from it

Paper: *CORAL: An LLM-Native Harness for Production Recommender Systems*, Meta AI,
arXiv 2609.02730 (3 September 2026).

## What the paper does

A production recommender has "control units": numbers that people normally tune by hand through
A/B experiments. The paper hands two kinds of them to an LLM agent:

1. **Retrieval budget.** How many candidates each retrieval source may return, under a fixed
   total budget.
2. **Serving treatment per user segment.** Which (cheaper or richer) serving path a segment of
   users gets.

The agent runs in a closed loop. Every k = 3 days it:

- reads the measured outcome of the configuration it deployed last time;
- reads its own memory of the last m = 3 cycles (what it saw, how it judged it, what it decided);
- uses tools: analysis of metrics, lookup of past cycles, attribution of a metric change to a
  unit, and a **constrained optimizer**;
- proposes a change with a written rationale.

The proposal is never deployed as written. The constrained optimizer projects it onto the
feasible set (the budget must add up, steps are bounded), so the model reasons and code
guarantees the constraints. The result is measured in a live A/B experiment, and the loop repeats.

## Results they report

| Measure | Result |
|---|---|
| Watch time | +0.15 % |
| Video-viewing sessions, all users | +0.16 % |
| Sessions, new users with little history | +0.23 % |
| Second use case (serving treatment) | capacity saving grew 44 % in round 2, engagement statistically unchanged |
| Cost of the agent | tens of dollars: about 10 model calls per cycle |

## Strong points

- **The split of work is right.** The model proposes; deterministic code enforces the constraints.
  This is the same split this project uses: a model may read a menu line, but only code decides
  what an allergic diner is shown.
- **Short memory, written down.** Three cycles of observation, assessment and decision are enough
  for the agent to see the effect of its own moves, and the log is an audit trail.
- **Measured in production**, on millions of users, not offline.
- **Cheap.** The loop costs almost nothing next to the system it tunes.

## Weak points

- **No baseline optimizer.** The paper compares the agent with the hand-tuned configuration, not
  with random search, Bayesian optimization or a bandit given the same number of experiments. So
  it does not show that an LLM is needed for the result.
- **Small effects without intervals.** +0.15 % may be real at their scale, but no confidence
  intervals or run-to-run variation are given.
- **Absolute numbers are hidden.** Only relative changes are published.
- **k and m are not studied.** Three days and three cycles are stated, not tuned.
- **No way to check a change before deployment.** Every evaluation is a live experiment; there is
  no offline test, and nothing is said about what happens when a proposal hurts users.
- **The objective is engagement.** Nothing in the loop is a hard safety constraint; a domain where
  one wrong answer is a medical event needs one.

## What we took from it

The hybrid arm of [A/B test 2](ab-test-2.md) uses the loop on a small scale:

| CORAL | Here |
|---|---|
| Control units: source budgets, serving treatment | `w_embed`, `w_taste` (weight of embedding similarity in the ranking), `fallback_slots`, `show_inferred` |
| Objective: sessions, watch time | share of suitable restaurants found + share of requests whose list holds a restaurant the diner later visited |
| Constraint: total budget | **zero dishes with the diner's allergen**; a unit that breaks it is removed from the feasible set |
| Constrained optimizer | `_project`: bounded step, clamp to range, guard |
| Memory of 3 cycles | the last 3 cycles (configuration, outcome) are in the prompt |
| Live A/B per cycle | the configuration is measured on the training half of the diners |

Two things the paper does not do are added: the result is reported on diners the loop never saw
(the held-out half), and **random search with the same number of measured configurations** is run
next to the agent. The numbers are in [A/B test 2](ab-test-2.md#the-hybrid-and-the-tuning-loop).

## Drift, measured

The paper's own yardstick, the cumulative shortfall against the best feasible configuration while the world changes,
was not measured by the A/B tests above: their world stands still. [drift.md](drift.md) makes one metro change for 40
cycles (menus, openings and closings, diners' tastes, the embedding model) and runs a frozen configuration, two rules,
random steps and an agent loop with this paper's structure against references that know what changed. Result: the
frozen configuration loses 2.3 points of the objective per cycle, 89 % of it to menus not yet re-read; neither the
rules nor the agent loop recover it, because the control units decide how the crawl budget is shared, not which menus
changed. The agent loop showed the fewest allergen dishes and scored below the frozen configuration.

## Segments and cost levers, measured

The paper's other two case studies, per-segment allocation and serving treatment under a cost budget, are run on
the same changing metro in [levers.md](levers.md). Per-segment ranking shares have headroom for low-signal diners
(55.1 % to 64.7 % of requests whose list holds the next visit, with hindsight), and neither a rule nor the agent
loop captures it online: a segment has about 31 requests per cycle. On cost, today's configuration is on the
frontier of all 192 assignments: every cheaper one scores lower, and every reallocation within the budget, by fixed
assignment, random steps or the agent loop, scores lower on average.
