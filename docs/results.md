# Results

Status on 2026-12-10. Tables with every number are in
[benchmark-tables.md](benchmark-tables.md); raw output is in `results/`.

| measurement | status |
|---|---|
| deterministic parsers (menu, hours, statement lines, day-2 changes) | done |
| models on escalated menu lines (synthetic, 400 lines, 10 models) | done |
| models on free-text requests (548 requests, 9 models) | done |
| real menus of 22 restaurants (no ground truth) | done |
| real allergen tables of 15 chains (ground truth from the restaurant) | running |
| end to end on one metro with real geography | queued |
| Japanese and German allergen tables | data being collected |

World used for the deterministic numbers: 106,279 real restaurant locations in
12 US metros (Overture Maps), 3,092,064 synthetic menu lines, 20,000 diners,
564,986 card-statement lines, 149,172 reservations.

## What is established so far

### 1. Deterministic code carries the synthetic world, and almost none of the real one

| input | handled by code alone | wrong when handled |
|---|---|---|
| synthetic menu lines | 70.7 % | 0 lines of 2.19 M with a missed allergen or diet bit |
| **real menu items (22 restaurants, 571 items)** | **0.7 %** | – |
| opening-hours text | 88.0 % | 0 of 93,500 |
| card-statement lines | 74.9 % | 1 of 74,880 (a duplicate listing of the same venue) |
| free-text requests | 31.6 % (19 % of naturally worded ones) | 0 of 173 |

The second row is the most important number in this document. The synthetic
vocabulary is about 220 ingredients and 150 dishes; real menus use far more
("sheep's milk agnolotti", "tautog crudo"). On real menus the parser explains
4 items of 571, so at the start nearly every unique menu line goes to a model.
The parser's value in production is therefore not the starting coverage, it is:

- the contract (it never guesses, so what it resolves needs no review),
- everything that is not a menu line (hours, statement lines, price changes,
  structured requests) stays model-free from day one,
- coverage that grows as model answers are promoted into the lexicon. How fast
  it grows on real menus is not measured yet.

### 2. Models read what is written; they cannot know what is not written

400 synthetic lines the parser escalated. "Missed" = at least one true allergen
not flagged, among lines the model answered.

| model | answered | missed when every ingredient is on the line | missed when the line leaves ingredients out | p50 | $ / 1,000 lines |
|---|---|---|---|---|---|
| grok-4.7 (minimal reasoning) | 98.8 % | 0.0 % | 1.3 % | 12.4 s | 7.04 |
| Mistral-Large-3 | 94.0 % | 0.0 % | 6.4 % | 1.6 s | 0.71 |
| DeepSeek-V4-Pro | 99.8 % | 0.0 % | 8.6 % | 1.7 s | not in the Azure price list |
| gpt-oss-120b | 99.3 % | 0.0 % | 12.6 % | 0.9 s | 0.30 |
| gpt-5-mini | 63.5 % | 0.0 % | 16.1 % | 1.3 s | 0.38 |
| gpt-5.4 | 90.3 % | 0.0 % | 16.2 % | 1.6 s | 3.31 |
| gpt-4o | 98.5 % | 0.0 % | 20.3 % | 1.4 s | 3.07 |
| grok-4.1-fast | 99.5 % | 1.1 % | 20.7 % | 1.1 s | 0.26 |
| gpt-5.4-mini | 97.8 % | 0.0 % | 21.8 % | 1.2 s | 0.98 |
| grok-4.20 | 100 % | 0.0 % | 22.6 % | 0.8 s | 1.39 |

- **Reading is solved.** When the ingredients are printed (held-out synonyms,
  typos, foreign words included), nine of ten models miss nothing.
- **Recipe knowledge is not.** When the line names a dish and leaves
  ingredients out, fast models miss an allergen on 6–23 % of lines. The misses
  are real recipe variations (bonito in okonomiyaki, pine nuts in kibbeh, egg
  in a Reuben's dressing), not parsing mistakes. No prompt fixes this: the
  information is not on the page.
- **Reasoning helps, at a price.** grok-4.7 is the only model that gets this
  down to about 1 %, by reasoning for 400–1,000 tokens per line: 12 s and
  24× the cost of gpt-oss-120b. Its reasoning cannot be switched off;
  "minimal" halves the time of the default (24.8 s) with the same accuracy.
- **Price does not buy safety.** gpt-oss-120b ($0.30) misses less than gpt-5.4
  ($3.31) and gpt-4o ($3.07). OpenAI models are tuned towards precision here;
  Mistral and DeepSeek towards recall.
- **gpt-5-mini is unusable for this:** it declines to answer 36 % of lines.

Consequence for the design (already in [architecture.md](architecture.md) §7):
a model-derived fact is not shown to a diner with an allergy by default. The
model's job is mapping wording to ontology ids; the allergen truth has to come
from the restaurant's declaration.

### 3. Free-text requests: rules first, one cheap model for the rest

548 requests: 400 from templates, 148 rewritten into casual language by gpt-5.4.

| | exact intent | a restriction lost | p50 | $ / 1,000 requests |
|---|---|---|---|---|
| rule parser, on the 31.6 % it resolves | 100 % | 0 % | < 1 ms | 0 |
| gpt-oss-120b | 89.4 % | 2.0 % | 0.63 s | 0.23 |
| grok-4.1-fast | 89.4 % | 2.6 % | 1.24 s | 0.27 |
| DeepSeek-V4-Pro | 87.8 % | 4.9 % | 1.54 s | – |
| gpt-4o | 87.7 % | 1.7 % | 1.32 s | 3.15 |
| gpt-5.4 | 87.5 % | 5.9 % | 1.57 s | 3.42 |
| grok-4.20 | 85.4 % | 3.9 % | 0.85 s | 1.43 |
| gpt-5.4-mini | 85.1 % | 3.1 % | 1.47 s | 1.03 |
| Mistral-Large-3 | 84.4 % | 3.3 % | 1.39 s | 0.66 |
| gpt-5-mini | 74.2 % | 7.0 % | 1.29 s | 0.38 |

- The rule parser is exact whenever it claims to understand, and it hands over
  every sentence it does not ("my son can't have sesame").
- gpt-oss-120b is the best fit: top accuracy, half the latency of the rest,
  lowest price. For reference, grok-4.7 reached 95.4 % but at 4.1 s per
  request (13.6 s at p95), which rules it out for a live request.
- Many of the "restriction lost" cases are one labelling convention ("vegan
  options" as a diet versus a vegan restaurant as a cuisine: three of the
  first four logged misses for gpt-oss-120b); numbers and allergens are almost
  never wrong (allergen field 99.5 %, price and
  radius 100 % for gpt-oss-120b). The remaining risk is small but not zero, so
  the diner's stored restrictions always apply regardless of the text, and the
  parsed filters should be shown back to the diner as chips.

### 4. Real menus: models hesitate much more

571 real items, no ground truth; agreement is against the majority of five models.

| model | gave a confident answer | recall vs majority | precision vs majority |
|---|---|---|---|
| grok-4.1-fast | 93.9 % | 85.3 % | 93.8 % |
| gpt-oss-120b | 88.6 % | 86.2 % | 96.3 % |
| gpt-5.4-mini | 82.3 % | 89.6 % | 93.5 % |
| Mistral-Large-3 | 81.3 % | 97.6 % | 79.8 % |
| gpt-5.4 | 66.7 % | 90.2 % | 97.2 % |

On real, terse, chef-named dishes gpt-5.4 declines a third of the time, which
is the honest answer. Agreement between models is not correctness; the chain
allergen tables (running) give that.

### 5. History and time

- **Statement lines.** With real restaurant names, 19.9 % of lines are
  ambiguous (several unrelated places whose name starts the same way within
  one city) and 5.2 % do not name the merchant. Those lines are dropped rather
  than guessed, so the profile is built from three quarters of the visits.
- **Menu changes.** Of 7,962 changed lines on day 2, 4,764 were price changes
  that needed nothing, 1,451 had new text, and 562 needed a model: 0.07 calls
  per changed line (on synthetic vocabulary; closer to 0.18 if every new text
  needs a model, as real menus currently would).
- **Opening hours and tables.** Measured with the end-to-end run (queued).

## Which model for which role (interim)

| role | choice | why |
|---|---|---|
| request text → filters (live) | **gpt-oss-120b**, after the rule parser | best accuracy, 0.63 s, $0.23 per 1,000 |
| menu line → ontology ids (offline) | **gpt-oss-120b** for mapping what is written | reads perfectly, $0.30 per 1,000 lines, answers 99 % |
| menu line → allergens for allergic diners | **no fast model is sufficient**; grok-4.7 (minimal reasoning) only as a reviewer on the lines that matter, or better, the restaurant's declaration | 1 % vs 6–23 % missed |
| not suitable | gpt-5-mini (declines 36 %), gpt-5.4 / gpt-4o (10× the price, no safer) | |

This will be revisited when the chain allergen tables are scored: they are the
first measurement against truth that does not come from our own generator.

## Cost at 15 million restaurants (from measured rates)

Assumptions, each a guess to be replaced by data: 30 dishes per menu (450 M
lines); 56.5 % of lines unique (synthetic world with real chain share); 3 % of
restaurants change something per day, 2.5 lines each.

| | model calls | gpt-oss-120b | Mistral-Large-3 | grok-4.7 minimal |
|---|---|---|---|---|
| first load, synthetic coverage (19.7 % of lines escalate) | 88 M | $26 k | $62 k | $620 k |
| first load, real-menu coverage (≈ every unique line) | 254 M | $76 k | $179 k | $1.8 M |
| per day, synthetic coverage | 79 k | $24 | $56 | $560 |
| per day, real-menu coverage | 205 k | $61 | $145 | $1.4 k |
| requests: 100,000 / day, 30 % free text, 19 % of those resolved by rules | 24 k / day | $6 | $16 | – |

- The one-off load dominates; daily upkeep is small with any fast model.
- 254 M calls at about one second each need roughly 15 days at 200 parallel
  calls; this is a batch job and can use batch pricing where offered.
- Parser compute for all 450 M lines is about 4 core-hours.
- Using a reasoning model for every line is a seven-figure decision; using it
  only where a diner with an allergy would otherwise see a model-derived dish
  is not.

## Caveats

- Synthetic menus are generated from the same ontology the parser reads; for
  known dishes the gazetteer recipe equals the truth by construction. The 0
  missed allergens on resolved lines says the parser is consistent with its
  ontology, not that the ontology matches every kitchen.
- Two parser weaknesses were found on this same world and fixed (a typo hidden
  in a filler word; a diet bit left open on declared unknown dishes), so the
  zero is partly a regression result.
- The request set's wording comes from our templates and one model's rewrites.
- Statement descriptors and table availability are simulated.
- Prices are Azure list prices read from the Retail Prices API on 2026-12-10;
  gpt-5-mini's standard price is the published list price (the API returned
  only its priority tier); DeepSeek-V4-Pro had no listed price.
