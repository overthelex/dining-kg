# Drift: a city that changes, and how far each way of tuning falls behind

The CORAL paper ([notes](coral.md)) says a recommender's best configuration moves with the world, and measures a tuning
loop by the cumulative shortfall against the best feasible configuration (its equation 2):

    shortfall = sum over cycles t of  J_t(best feasible configuration at t) - J_t(configuration deployed at t)

Both A/B tests in this repository were run on a world that stands still. This one makes the world move and measures that
sum. Command: `dining-kg drift` (three worlds, 40 cycles of three days each, about 40 minutes and $2 of model calls).
Numbers: `results/drift.json`. Code: `src/dining_kg/drift.py`.

## Short answer

- **Standing still costs 2.3 points of the objective per cycle on average** (0.769 against 0.792), and the cost comes
  almost entirely from menus the system has not re-read: 29,069 shown dishes were no longer on the menu (2.8 % of all
  shown dishes), 4,315 listed restaurants had closed, and 34 dishes contained the diner's allergen because the recipe
  had changed since the last crawl.
- **89 % of the gap is a crawling problem, not a ranking problem.** A reference that only knows *which* menus changed,
  with ranking left alone, closes 0.93 of the 1.04 shortfall. Re-tuning the ranking weights every cycle in hindsight
  adds 0.12.
- **No way of tuning that we tried recovered the gap.** A rule that moves crawl budget to the units where crawls find
  changes is the best, and it is level with doing nothing (shortfall 1.01 against 1.04). The agent loop (gpt-5.4, one
  call per cycle, CORAL's prompt structure and memory) ends behind both (1.28).
- **The agent loop is the safest, not the best.** It showed the fewest allergen dishes (21 against 34 for the frozen
  configuration) and, with the rule, the fewest off-menu dishes (23,310 against 29,069), and paid for it by showing
  allergic diners fewer dishes. On the objective as we wrote it that trade loses.
- **Reacting helps during a shock and hurts in calm.** In the eight cycles from the start of the seasonal menu change
  the rule cut the shortfall by 30 % (0.26 against 0.37). Before and after it, the frozen, evenly spread crawl was better.

This does not reproduce CORAL's result that an agent loop beats a fixed configuration. The reason is specific and is
discussed [below](#why-nothing-beat-the-frozen-configuration).

## What changes

One metro (Charleston: 1,786 restaurants, 52,291 menu lines, 1,586 menu sources, a chain being one source). Each cycle
is three days, as in the paper. Everything below is drawn from a seed and is the same for every policy.

| What | How |
|---|---|
| Menus | a source has a menu event with chance 3 % (price tier 1), 5 %, 8 %, 12 % (tier 4), 2 % (chains) per cycle; an event is 1–4 operations: new price (5), new dish (2), dish removed (1), recipe changed under the same name and price (2) |
| Seasonal menus | for four cycles tier 3–4 restaurants change five times as often and replace 30–50 % of the menu at once |
| Chain relaunch | in one cycle half of the chains replace 30–50 % of the menu |
| Restaurants | 10 % of single restaurants open during the period (40 % of them in one three-cycle burst); 0.3 % close per cycle |
| Diners | 900 at the start, +1 % per cycle with no history; each visits 0.5 restaurants per cycle; 3 % per cycle change favourite cuisine; one cuisine comes into season (×2.5) and one goes out (×0.5) |
| Requests | 40 % of diners ask per cycle; the share of free-text requests grows from 30 % to 50 % |
| Upstream model | the embedding model is replaced once (large to small) |

Over 40 cycles about 26,000 menu lines change per world, 152 restaurants open and about 146 close, and the diner base
grows from 900 to about 1,240. The checker confirms the drawn event counts match these rates.

The system does not see the city. It sees each menu **as it was when last crawled**, and may crawl 143 sources per cycle
(10 %). A menu line read by the crawler goes through the same ingest as everywhere else in this repository (rules, then
the model for the rest), and requests are read the same way.

## What is tuned

| Control unit | Range | Meaning |
|---|---|---|
| `crawl.<unit>` | share of the budget, at least 0.02, at most doubled or halved per cycle | six units: single restaurants by price tier (4), chains, newly opened; inside a unit the oldest menus are crawled first |
| `w_embed` | 0..1, step 0.3 | weight of request-to-dish embedding similarity in the ranking |
| `w_taste` | 0..1, step 0.3 | weight of restaurant-to-visit-history similarity |
| `fallback_slots` | 0..10, step 4 | slots for restaurants with no vouched-for dish for an allergic diner (shown without a dish) |
| `show_inferred` | 0 / 1 | show dishes backed by inference only in those slots |
| `max_menu_age` | 1, 2, 4, 8 cycles, none | for an allergic diner, a menu crawled longer ago is not vouched for |

Objective, measured against the city as it really is in that cycle:

    J = 0.4 * suitable_found + 0.3 * later_visit_in_list + 0.3 * dish_value
    dish_value = (right dishes shown - 3 * wrong dishes shown) / dish slots

A wrong dish is off the menu, contains the diner's allergen, or breaks the diet. Two guards sit outside the policies, as
in the paper: after an allergen dish shown on inference `show_inferred` is removed for good; after an allergen dish
caused by an uncrawled recipe change `max_menu_age` is held one step lower for five cycles.

## Who tunes

| Policy | What it does |
|---|---|
| frozen | the starting configuration, never revised: crawl shares proportional to the number of sources, i.e. every menu re-read about every ten cycles |
| rule | crawl share of a unit follows (sources × share of its crawls that found a change); no model |
| priority | not bound to units: crawls the menus most likely to have changed, from the same measured rates; no model |
| random steps (×3) | two random bounded steps per cycle, kept if the objective did not fall; serving changes are judged by a same-requests A/B |
| agent | gpt-5.4 with CORAL's structure: measurements, per-unit crawl statistics, a same-requests A/B of its last serving change, memory of three cycles; proposes bounded changes, code projects them onto the feasible set |
| crawl-informed (reference) | is told which menus changed and crawls those first within the same budget; serving units stay at the start |
| informed (reference) | the same, and searches the serving units every cycle on that cycle's own requests |
| unlimited (reference) | every menu fresh every cycle |

## Results

Mean of three worlds, 40 cycles, 51,543 requests, about 1.03 million dishes shown per policy. Between worlds
the objective moves by at most ±0.002 for the frozen policy, the rule and the references, and by up to ±0.007 for the
priority rule, the agent and the random steps; the order of the first two against the rest is the same in all three.

| Policy | Mean objective | Shortfall | Dishes off the menu | Allergen dishes | Wrong dishes |
|---|---|---|---|---|---|
| frozen | 0.7690 | 1.04 | 29,069 | 34 | 3.2 % |
| rule | **0.7697** | **1.01** | 23,113 | 24 | 2.7 % |
| priority | 0.7623 | 1.31 | 29,316 | 26 | 3.3 % |
| random steps (mean of 3) | 0.7598 | 1.41 | 32,099 | 83 | 3.6 % |
| agent | 0.7631 | 1.28 | 23,310 | **21** | 2.8 % |
| crawl-informed (reference) | 0.7922 | 0.12 | 5,030 | 0 | 0.9 % |
| informed (reference) | 0.7951 | 0 | 4,934 | 0 | 0.9 % |
| unlimited (reference) | 0.7995 | −0.18 | 0 | 0 | 0.4 % |

Shortfall is against the informed reference. Allergen dishes of the frozen, rule, priority and agent policies are all of
one kind: the recipe changed and the menu had not been re-read. The random steps add 62 shown on inference (they try
`show_inferred` once per run; the guard then removes it).

![Objective per cycle](img/drift_objective.svg)

![Cumulative shortfall](img/drift_shortfall.svg)

![Dishes no longer on the menu](img/drift_off_menu.svg)

Shortfall against the crawl-informed reference by period (mean of three worlds):

| Period | frozen | rule | priority | agent |
|---|---|---|---|---|
| before the seasonal change (10–11 cycles) | **0.10** | 0.11 | 0.13 | 0.14 |
| seasonal change and the 4 cycles after (8 cycles) | 0.37 | **0.26** | 0.28 | 0.35 |
| the rest (21–22 cycles) | **0.46** | 0.53 | 0.79 | 0.67 |

## Why nothing beat the frozen configuration

1. **Even crawling is close to the best blind crawling.** The frozen shares re-read every menu at the same interval.
   For keeping a copy fresh this is a known result from web crawling (Cho and Garcia-Molina, 2003): visiting pages in
   proportion to how often they change is worse than visiting all of them equally, because the fastest-changing pages go
   stale again before anyone looks. The priority policy is that mistake in pure form: it kept tier-4 menus three cycles old on average and let
   tier-1 menus reach eleven (frozen: six for every tier). What separates the policies from the reference is not the
   allocation but knowing *which* menus changed, and no control unit carries that.
2. **The serving units have almost nothing to give.** Searching them every cycle in hindsight is worth 0.003 per cycle.
   Changes in taste, the growing share of text requests and the replacement of the embedding model moved the objective
   less than menu staleness did. CORAL's cases were the opposite: its units (retrieval shares, serving treatment per
   segment) had measured headroom.
3. **The agent chose safety the objective does not pay for.** After each stale-recipe incident it lowered `max_menu_age`
   further than the guard required and kept it low (one world: 20 of 40 cycles at the minimum). Fewer allergic diners saw
   an allergen dish; more saw no dish at all. It also moved crawl budget hard towards the tiers that changed last cycle
   and starved the others. Its same-requests A/B was negative in 14 of 25 serving changes and it fully reverted 5 of those the next cycle; the
   crawl shares have no such test at all, and their effect arrives cycles later.
4. **Forty cycles are 120 days.** The paper reports gains accumulated over months of production traffic with thousands
   of times more feedback per cycle; here a cycle is about 430 requests.

## What follows for this system

- Crawl evenly by default; switch to a change-following rule when the measured change rate of a unit jumps (the rule's
  gain during the seasonal change was 30 %).
- The lever that matters is a **change signal**, not a tuning loop: a cheap check (page hash, `Last-Modified`, sitemap
  date) that tells the crawler which menus changed is worth 0.93 of the 1.04 shortfall. The crawl-informed reference is
  what such a signal would give if it were perfect.
- The age rule for allergic diners needs its own price in the objective before anything tunes it; as written, hiding
  dishes from an allergic diner costs the same as hiding them from anyone.

## Checks

- The simulation at cycle 0, before anything changes, returns the same restaurants and dishes as the index used in the
  A/B tests (`test_drift_answers_like_the_index_while_nothing_has_changed`).
- After the runs an independent script (`python scripts/verify_drift.py results/drift.json`) recomputed every reported figure from the per-cycle rows of
  `results/drift.json`: objective from its parts, means, shortfall, totals, the allergen split, the crawl budget, the
  minimum share, the guards' holds, the event rates against the parameters, and that the unlimited reference never shows
  a stale dish. That check found one error in the harness (a crawl share could fall under the 0.02 minimum after
  normalisation); it was fixed and all three worlds were run again. No discrepancies remain.
- A second, separate run of the frozen policy and the informed reference reproduced their per-cycle series exactly.

## Limits

- Diners' visits do not depend on what was recommended, so there is no feedback loop from a bad answer to lost traffic,
  and the system knows every visit.
- Both references use knowledge no system has; the informed one also tunes on the requests it is scored on. They are
  upper bounds, and the shortfall overstates what a real system could recover.
- The agent is one model, one prompt, one run per world; the tools in the paper (retrieval over past decisions, a
  constrained optimiser) are reduced to a table of measurements and a projection step.
- Menus, events and their rates are synthetic. The rates are assumptions, not measurements of real restaurants.
- The system misreads some free-text requests (for example "vegan place" as a diet rather than a kind of restaurant).
  This lowers every policy equally. One request text refused by the model provider's content filter is read by a second
  model; an unread request would not be answered.
- Embeddings take no part in allergen decisions, as everywhere in this repository.
