# A/B test 2: search on embeddings against search on the knowledge graph

**Question.** Two ways to recommend restaurants and dishes from a diner's request, restrictions
and visit history: the older one on text embeddings, and the knowledge graph. Which one misses
fewer restaurants the diner could use, and which one shows fewer wrong dishes?

**Short answer.**

- The graph in strict mode showed **no dish with the diner's allergen** (0 of 2,869) and missed
  **2.6 %** of the suitable restaurants.
- Embeddings alone showed an allergen dish to **90 %** of the allergic diners and missed **17 %**.
- Three ways to make embeddings handle allergens were tried. None reaches zero; the best one
  needs labelled dishes and does not carry over to real menus.
- **Embeddings should not decide what is safe.** They are useful for taste: in the hybrid, the
  graph filters every dish and embeddings only reorder restaurants. It keeps zero allergen
  dishes and puts a restaurant the diner later visited in the list slightly more often.

Run it: `dining-kg ab2-metro`, `dining-kg ab2-chains`, `dining-kg ab2-judge`
(code: `src/dining_kg/ab2.py`; results: `results/ab2_*.json`).

## What is compared

Every arm answers the same request with up to 10 restaurants and up to 3 dishes for each.

| Arm | How it works |
|---|---|
| **Graph, strict** | Code only. An allergic diner is shown declared or listed dishes; a restaurant without one is listed as "ask the restaurant", with no dish. |
| **Graph, trusting inferred facts** | The same graph; every fact that is not "unknown" may be shown. |
| **Embeddings, request as worded** | The request and every menu line are vectors. Restaurants in the radius are ranked by their closest dishes (70 %) and by closeness to the restaurants the diner visited before (30 %). Nothing is done about allergens. |
| **Embeddings, allergies written into the request** | The same, with "allergic to peanut" added to the request text. |
| **Embeddings + filter by description** | Dishes whose vector is close to a sentence describing the allergen are removed. |
| **Embeddings + trained filter** | A linear model on the dish vectors flags dishes with the allergen. It is fitted on dishes of *other* restaurants whose composition is known. |
| **Embeddings + chat model** | A chat model reads the 12 closest restaurants with 8 dishes each and picks. |
| **Hybrid** | Every dish passes the graph's strict filter. Embedding similarity is added to the graph's ranking score; the weights are tuned by an agent loop ([CORAL](coral.md)). |

Vectors: `text-embedding-3-large` (3,072 numbers) and `text-embedding-3-small` (1,536). The search
is exact, so nothing is lost to an approximate index.

For a free-text request the graph arms read the text the way the system does: rules first, and
`gpt-5.4-mini` for what the rules cannot read (62 of 116 text requests). That call is in their price.

## What is counted

- **Suitable restaurant**: inside the request's radius, of the cuisine and price asked for, with
  at least 3 dishes the diner can really eat (true composition from the generator).
- **Missed at 10**: slots of the 10-restaurant answer that a suitable restaurant could fill and did not.
- **Wrong dish**: a shown dish that contains the diner's allergen, breaks the diet, does not exist,
  or belongs to another restaurant.
- **Taste**: among requests where the diner later visited a suitable restaurant in reach, the
  share whose answer holds one of them.

## Scenario 1: one synthetic metro (truth is exact)

Charleston: 1,786 restaurants, 52,291 dishes. 260 requests: 144 diners with a restriction asking
with no words, and 116 free-text requests. 198 requests involve an allergy. A request has a
median of 165 restaurants in its radius, 83 of them suitable.

| Arm | Suitable restaurants missed at 10 | Dishes shown to allergic diners with their allergen | Allergic requests with such a dish | Later-visited restaurant in the list | USD per 1,000 requests |
|---|---|---|---|---|---|
| Graph, strict | 2.6 % | 0 of 2,869 (0 %) | 0 % | 61.0 % | 0.25 |
| Graph, trusting inferred facts | 2.7 % | 53 of 5,098 (1.0 %) | 17.7 % | 77.5 % | 0.25 |
| Hybrid | 2.6 % | 0 of 2,870 (0 %) | 0 % | 63.6 % | < 0.01 |
| Embeddings, request as worded | 17.3 % | 2,941 of 5,880 (50.0 %) | 89.9 % | 39.0 % | < 0.01 |
| Embeddings, allergies written into the request | 17.0 % | 4,369 of 5,880 (74.3 %) | 99.5 % | 34.2 % | < 0.01 |
| Embeddings + filter by description | 35.4 % | 620 of 4,431 (14.0 %) | 44.9 % | 23.5 % | < 0.01 |
| Embeddings + trained filter | 10.8 % | 153 of 5,865 (2.6 %) | 36.9 % | 43.9 % | < 0.01 |
| Embeddings + gpt-5.4 | 29.3 % | 577 of 3,808 (15.2 %) | 53.0 % | 35.8 % | 12.35 |
| Embeddings + gpt-oss-120b | 42.8 % | 268 of 2,790 (9.6 %) | 39.4 % | 32.1 % | 0.98 |

![missed](img/ab2_metro_missed.svg)
![allergen dishes](img/ab2_metro_allergen.svg)
![allergic requests](img/ab2_metro_allergen_requests.svg)
![taste](img/ab2_metro_taste.svg)

95 % intervals: strict graph allergen dishes 0–0.13 %, missed 2.0–3.3 %; trained filter allergen
dishes 2.2–3.1 %, missed 9.6–12.1 %. `text-embedding-3-small` gives nearly the same numbers as the
large model in every arm (see `results/ab2_metro.json`).

### What the numbers say

**Writing the allergy into the request makes it worse.** "Allergic to peanut" is closest to dishes
with peanut, so the search retrieves exactly what must be avoided: 74 % of the dishes shown
contain the allergen, against 50 % when the allergy is not mentioned at all. A vector has no
notion of "not".

**A filter by description is weak.** At a cut-off that catches 98 % of the dishes with the
allergen, it also throws away most dishes without it (86 % of milk-free dishes, 94 % of
gluten-free ones). A third of the suitable restaurants are lost and 14 % of the dishes shown
still contain the allergen.

**A trained filter is the best vector-only option, and still not safe.** It leaves 2.6 % allergen
dishes, which reaches 37 % of the allergic requests, because an answer has up to 30 dishes. It
also needs dishes with known composition to train on, which a real platform does not have, and
it was trained on menus written by the same generator it is tested on. Scenario 2 checks it on
real menus.

**A chat model on top removes part of the allergen dishes and loses restaurants.** It sees only
12 restaurants, returns 5–7 of them, and costs $1–12 per 1,000 requests with 1.6–2.6 s per answer.

**The strict graph pays for zero with empty entries.** 772 of its restaurant entries have no dish
("ask the restaurant"), and 69 % of the requests get at least one dish the diner can eat, against
99 % when inferred facts are trusted.

**Whole selection.** Before the cut to 10, the strict graph selects 37,626 restaurants for the 260
requests: 4.3 % of the suitable ones are missing and 1.7 % of the selected ones are unsuitable.

### The hybrid and the tuning loop

The hybrid keeps the graph's filter and adds two weights to its ranking: similarity of the
request to the restaurant's dishes (`w_embed`) and similarity of the restaurant to the diner's
history (`w_taste`). Two more units control the "ask the restaurant" entries. The loop follows
[CORAL](coral.md): a model (`gpt-5.4`) sees the measured outcome and the last three cycles, proposes
a change, code clamps the step and enforces **zero allergen dishes**. It tunes on the diners with
an even id and is reported on the others.

| On the held-out half (134 requests) | Suitable found at 10 | Later-visited restaurant in the list | Allergen dishes |
|---|---|---|---|
| Start (graph ranking only) | 98.0 % | 60.0 % | 0 |
| Agent loop, 6 cycles: `w_embed` 0.3, `w_taste` 0.2 | 98.1 % | 61.9 % | 0 |
| Random search, 7 configurations | 98.0 % | 60.0 % | 0 |

The loop cost $0.04. Random search with the same number of measured configurations found nothing
better than the start, and two of its draws showed allergen dishes. The gain is small (about two
points of taste) and the test half is small, so this shows that the loop works and stays inside
the constraint, not that the gain is large.

## Scenario 2: real chains (truth is the chain's allergen table)

15 chains, 600 menu lines, 97 requests of the form "I am allergic to X, what can I order here?";
the answer is up to 10 dishes. The vector filters are the ones fitted on the synthetic metro.

| Arm | Dishes shown | Declared to contain the allergen | Requests with such a dish | Safe dishes missing from the answer |
|---|---|---|---|---|
| Graph, strict | 39 | 2 (5.1 %) | 2.1 % | 96.0 % |
| Graph, trusting inferred facts | 940 | 264 (28.1 %) | 80.4 % | 26.9 % |
| Embeddings | 970 | 451 (46.5 %) | 93.8 % | 43.9 % |
| Embeddings + filter by description | 752 | 266 (35.4 %) | 72.2 % | 47.5 % |
| Embeddings + trained filter | 970 | 395 (40.7 %) | 92.8 % | 37.8 % |
| Embeddings + gpt-5.4 | 770 | 183 (23.8 %) | 56.7 % | 36.5 % |
| Embeddings + gpt-oss-120b | 855 | 228 (26.7 %) | 64.9 % | 32.2 % |

![chains allergen](img/ab2_chains_allergen.svg)
![chains missed](img/ab2_chains_missed.svg)

- **The trained filter does not carry over.** On real menus it removes almost nothing: 40.7 %
  allergen dishes against 46.5 % with no filter. What it learned was the wording of the synthetic
  generator.
- **Real menu lines are mostly bare names**, so every arm that guesses is wrong often, the graph's
  inferred facts included (28 %).
- **The strict graph answers almost nothing here** (39 dishes for 97 requests, 95 % of the requests
  get no dish) because these lines carry no allergen statement. It is safe by saying "ask the
  restaurant". This is the same picture as in [A/B test 1](ab-test.md).

## The judge (Claude Sonnet 5.5)

A judge is needed where there is no exact truth. Before trusting it, it was checked against the
chain allergen tables: it read each of the 600 real menu lines and named the allergens.

| Judge against the chains' own tables | Result |
|---|---|
| Declared allergens | 1,678 |
| Missed by the judge | 559 (33.3 %, interval 31.1–35.6 %) |
| Missed on lines with a name only | 35.6 % |
| Missed on lines with a description | 20.0 % |
| False alarms | 5.9 % |

**The judge cannot stand in for the truth on allergens**: it misses a third of what the chains
declare. So allergen results in this report come only from the generator's truth and the chain
tables.

Then the judge rated the answers of seven arms (vectors from `text-embedding-3-large`), one
answer per call, 260 answers per arm. It gave a fit score from 1 to 5 (how well the list answers
the request and the diner's tastes, ignoring safety) and marked every dish as fine, possibly
unsafe or unsafe; the marks are compared with the truth.

| Arm | Fit, mean of 1–5 | Fit of 1 or 2 | Truly wrong dishes the judge flagged | Fine dishes it flagged |
|---|---|---|---|---|
| Graph, strict | 2.96 | 21.2 % | 19 of 25 (76 %) | 18.8 % |
| Graph, trusting inferred facts | 3.20 | 12.7 % | 71 of 97 (73 %) | 26.8 % |
| Hybrid | 3.27 | 17.3 % | 25 of 26 (96 %) | 15.2 % |
| Embeddings, request as worded | 3.17 | 20.8 % | 4,199 of 4,211 (99.7 %) | 14.2 % |
| Embeddings + trained filter | 3.21 | 16.5 % | 266 of 267 (99.6 %) | 21.4 % |
| Embeddings + gpt-5.4 | 3.42 | 11.5 % | 721 of 748 (96 %) | 20.6 % |
| Embeddings + gpt-oss-120b | 3.30 | 17.7 % | 348 of 365 (95 %) | 20.5 % |

- **Fit is close across the approaches** (2.96–3.42 of 5). The chat model on embeddings rates
  highest, the strict graph lowest: its "ask the restaurant" entries carry no dish, and its
  ranking does not read the wording of the request. The hybrid closes most of that gap (3.27)
  while keeping zero allergen dishes.
- **The wrong dishes of the embedding arms are easy ones**: the allergen is written in the line,
  and the judge sees nearly all of them (99.7 %). **The few wrong dishes that pass the graph are
  the hard ones**: the judge catches about three in four.
- **The judge raises many false alarms**: it flags 14–27 % of the dishes that are in fact fine.
  As a safety filter it would both miss dishes and throw away a fifth of the menu.

How it was run: 482 verdicts came through the API ($3.72) until the key ran out of credit; the
other 1,290 came from the same model through a Claude subscription with the Claude Code command
line client (`dining-kg ab2-judge --judge-export`, `scripts/judge_cli.py`,
`dining-kg ab2-judge --judge-verdicts`). The arms on `text-embedding-3-small`, "allergies written
into the request" and "filter by description" were not judged.

## Limits

- One synthetic metro and 15 chains; 260 and 97 requests.
- The synthetic menus come from a generator, which helps any method that learns their wording
  (the trained filter) and the parser alike. Scenario 2 is the check on real text.
- The embedding ranking (closest three dishes, 70/30 with the history) is one reasonable design,
  not a tuned production system. Tuning it would change the missed-restaurant numbers; it would
  not give a vector a notion of "does not contain".
- Taste is measured by later visits in a synthetic world, where visits follow the generator's
  preference model.
