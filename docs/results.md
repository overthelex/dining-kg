# Results

Status on 2026-12-10. Tables with every number are in
[benchmark-tables.md](benchmark-tables.md); raw output is in `results/`.

| measurement | status |
|---|---|
| deterministic parsers (menu, hours, statement lines, day-2 changes) | done |
| models on escalated menu lines (synthetic, 400 lines, 10 models) | done |
| models on free-text requests (548 requests, 9 models) | done |
| real menus of 22 restaurants (no ground truth) | done |
| real allergen tables of 15 chains (ground truth from the restaurant) | done |
| end to end on one metro with real geography | done |
| Japanese and German allergen tables (8 chains, 826 items) | done |
| opening hours written as prose (550 texts, 9 models) | done |
| ambiguous statement lines settled without guessing | done |
| parser coverage of 2,396 real menus as model answers are promoted | done |

World used for the deterministic numbers: 106,279 real restaurant locations in
12 US metros (Overture Maps), 3,092,285 synthetic menu lines, 20,000 diners,
565,101 card-statement lines, 148,320 reservations.

## What is established so far

### 1. Deterministic code carries the synthetic world, and almost none of the real one

| input | handled by code alone | wrong when handled |
|---|---|---|
| synthetic menu lines | 70.7 % | 0 lines of 2.19 M with a missed allergen or diet bit |
| **real menu items (22 restaurants, 571 items)** | **0.7 %** | – |
| **real menu items (300 held-out restaurants of 2,396, 16,479 items)** | **2.3 %**, 26.9 % after learning from 800 other restaurants (§10) | – |
| opening-hours text | 88.0 % | 0 of 93,568 |
| card-statement lines | 75.1 % by name, 89.0 % with the bill, bookings and shared cuisine (§8) | 1 of 74,146 (a duplicate listing of the same venue) |
| free-text requests | 31.6 % (19 % of naturally worded ones) | 0 of 173 |

The second row is the most important number in this document. The synthetic
vocabulary is about 220 ingredients and 150 dishes; real menus use far more
("sheep's milk agnolotti", "tautog crudo"). On real menus the parser explains
4 items of 571, so at the start nearly every unique menu line goes to a model.
The parser's value in production is therefore not the starting coverage, it is:

- the contract (it never guesses, so what it resolves needs no review),
- everything that is not a menu line (hours, statement lines, price changes,
  structured requests) stays model-free from day one,
- coverage that grows as model answers are promoted into the lexicon: slowly
  on real menus (2.3 % to 26.9 % after 800 restaurants, §10), quickly on
  synthetic ones (one metro's answers cut escalations elsewhere from 29.9 %
  to 8.9 %, §6).

### 2. Models read what is written; they cannot know what is not written

400 synthetic lines the parser escalated. "Missed" = at least one true allergen
not flagged, among lines the model answered.

| model | answered | missed when every ingredient is on the line | missed when the line leaves ingredients out | p50 | $ / 1,000 lines |
|---|---|---|---|---|---|
| grok-4.7 (minimal reasoning) | 98.8 % | 0.0 % | 1.3 % | 12.4 s | 7.04 |
| Mistral-Large-3 | 94.0 % | 0.0 % | 6.4 % | 1.6 s | 0.71 |
| DeepSeek-V4-Pro | 99.8 % | 0.0 % | 8.6 % | 1.7 s | 2.14 (0.51 with the provider's prompt cache, §9) |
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

**The same on 2,000 lines** (a fresh sample, six models; 95 % intervals):

| model | answered | missed, every ingredient on the line | missed, ingredients left out | $ / 1,000 lines |
|---|---|---|---|---|
| Mistral-Large-3 | 89.7 % | 0.0 % (0–0.8) | 7.7 % (6.3–9.2) | 0.66 |
| DeepSeek-V4-Pro | 99.6 % | 0.0 % (0–0.7) | 10.1 % (8.7–11.8) | 2.14 |
| gpt-5.4 | 91.0 % | 0.0 % (0–0.8) | 14.4 % (12.6–16.4) | 3.29 |
| gpt-oss-120b | 99.1 % | 0.0 % (0–0.7) | 15.1 % (13.3–17.0) | 0.29 |
| grok-4.1-fast | 97.5 % | 0.2 % (0–1.1) | 20.7 % (18.7–22.9) | 0.25 |
| gpt-5.4-mini | 98.4 % | 0.2 % (0–1.1) | 21.0 % (19.0–23.2) | 0.99 |

The order of the 400-line table holds and three groups are now separate:
Mistral and DeepSeek (8–10 %), gpt-oss-120b and gpt-5.4 (14–15 %),
grok-4.1-fast and gpt-5.4-mini (21 %). Within a group the intervals overlap.
Mistral pays for its place by declining 10 % of lines. "Price does not buy
safety" holds: gpt-5.4 is level with gpt-oss-120b at eleven times the price.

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
| DeepSeek-V4-Pro | 87.8 % | 4.9 % | 1.54 s | 2.17 |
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
allergen tables in §5 give that.

### 5. Against the restaurants' own declarations, a dish name is not enough

15 chains, 1,795 items from their official allergen tables (US and UK). Only
143 items come with a printed ingredient list; the rest are a name.

| model | gave a confident answer | allergen recall | precision | items with a missed allergen: name only | … with ingredients printed |
|---|---|---|---|---|---|
| Mistral-Large-3 | 76.7 % | 64.5 % | 75.5 % | 61.4 % | 3.5 % |
| grok-4.7 (minimal reasoning) | 73.5 % | 61.8 % | 81.1 % | 64.1 % | 7.0 % |
| DeepSeek-V4-Pro | 86.4 % | 61.4 % | 78.3 % | 64.5 % | 5.6 % |
| gpt-oss-120b | 69.6 % | 55.7 % | 80.5 % | 68.6 % | 6.3 % |
| gpt-5.4-mini | 78.6 % | 53.8 % | 79.1 % | 70.1 % | 5.5 % |
| grok-4.1-fast | 87.4 % | 49.6 % | 79.9 % | 71.3 % | 7.0 % |
| deterministic parser, on the 9.6 % it resolves | – | 55.7 % | 91.6 % | 77.3 % (172 items) | – |

Every model misses a declared allergen on 61–71 % of items it answers from
the name alone, and on 3–7 % when the ingredients are printed:

- **Reasoning does not help here.** grok-4.7, which missed 1.3 % on synthetic
  recipes (§2), misses 64 % of name-only items like the rest, at $6.41 per
  1,000 items and 11 s each: a recipe it can reason out is still not this
  kitchen's declaration.
- **Two readers do not help either.** Counting an allergen when either of two
  models names it:

  | pair (items both answered) | answered | recall | precision | missed, name only | missed, ingredients printed | $ / 1,000 |
  |---|---|---|---|---|---|---|
  | gpt-oss-120b + Mistral-Large-3 | 64.2 % | 67.5 % | 75.1 % | 58.3 % | 3.5 % | 1.12 |
  | Mistral-Large-3 + DeepSeek-V4-Pro (20 lines per call) | 72.0 % | 68.2 % | 75.0 % | 57.5 % | 3.5 % | 1.56 |
  | gpt-oss-120b + DeepSeek-V4-Pro (20 lines per call) | 65.9 % | 61.2 % | 79.6 % | 64.7 % | 5.6 % | 1.11 |
  | Mistral-Large-3 + grok-4.7 | 66.9 % | 70.6 % | 75.2 % | 55.2 % | 3.5 % | 7.20 |

  The best pair still misses on 55 % of name-only items, and on printed
  ingredients no pair beats Mistral alone (3.5 %). A second reader buys 3–6
  points of recall on names and nothing where it would matter.
- **Answers cut off at the output limit were the "unusable" ones.** 6.5 % of
  gpt-oss-120b's answers (116 items, all with long printed ingredient lists)
  stopped at 600 output tokens: the model lists every term it cannot map, or
  spends the limit reasoning. Such a line is now asked once more with room
  to finish (`LLM.menu`); unusable answers fell to 0 % for every model, at
  $0.33 instead of $0.30 per 1,000 items for gpt-oss-120b. grok-4.7 needed
  the second call on 46 % of items.

Why the misses happen (looked at in detail for gpt-oss-120b on its first
1,136 answered items):

- **About half of the misses are allergens no home recipe contains.** Recall
  for mustard is 5 %, sulfite 14 %, sesame 26 %, soy 33 %, against gluten 78 %
  and milk 67 %. Soy in a cheesecake or in ranch dressing is one supplier's
  oil or lecithin.
- **Chains declare shared equipment as "contains".** At one US chain onion
  rings carry fish, crustacean and sesame; at another almost every item
  carries soy and sesame (97 % of its items were "missed").
- **The more a kitchen declares, the surer the miss:** 36 % of items with one
  declared allergen, 99–100 % with five or more. Items with none were never
  spoiled.
- Models know this is guesswork: they decline 13–37 % of these items.

**The deterministic parser fails the same way.** On the 172 chain items it
"resolved" (a known dish name, every token explained), it missed a declared
allergen on 77 %. Its guarantee is "consistent with the ontology's recipe",
and a recipe book is not this kitchen. The synthetic zero does not transfer.

What this changes:

- A fact derived from a dish **name**, by code or by a model, is not allergen
  evidence. Only a declaration, or a printed ingredient list, is.
- So the evidence tiers need one more distinction than the first design had:
  `declared` > `listed ingredients` (parser or model) > `inferred from the
  name` (parser gazetteer or model). The last tier is hidden from diners with
  an allergy (built: architecture §7).
- The realistic product for allergic diners at the start is therefore
  restaurants that publish a declaration or full ingredient lists; everything
  else is "ask the restaurant".

### 6. End to end, one metro with real geography

Charleston: 1,786 real locations, 52,291 dishes, 338 diners (144 requests with
a restriction), menus read by the parser and gpt-oss-120b (12,544 lines).

| variant | dishes shown that violate an allergy | … a diet | truly safe dishes still visible | requests with no confirmed restaurant | confirmed restaurants in the top 10 | p50 |
|---|---|---|---|---|---|---|
| ground truth (upper bound) | 0 | 0 | 100 % | 0 % | 10.0 | 4.1 ms |
| **parser + model, strict (the default)** | **0** | 23 of 3,230 | 18.1 % | 21.5 % | 7.6 | 2.9 ms |
| … with strict diets as well | 0 | 0 | 18.1 % | 41.0 % | 5.6 | 2.9 ms |
| parser + model, inferred facts trusted | 43 of 4,234 | 32 | 95.4 % | 0 % | 10.0 | 3.2 ms |
| parser only, strict | 0 | 0 | 16.0 % | 21.5 % | 7.6 | 2.9 ms |
| parser only, inferred facts trusted | 0 | 0 | 70.6 % | 0 % | 10.0 | 3.2 ms |

Strict = a diner with an allergy sees only dishes backed by the restaurant's
declaration or a printed ingredient list, and a US declaration vouches for
the US allergen list only (architecture §7).

- **Strict mode removes every allergy violation and most of the choice.** Only
  13.5 % of dishes in this world carry a declaration and none prints an
  ingredient list, so 18.1 % of the truly safe dishes stay visible. Trusting
  inferred facts shows 43 allergy-violating dishes on synthetic menus, where
  inference is far easier than on real ones.
- **No request comes back empty.** When fewer than ten restaurants have a
  vouched-for dish, the list is filled with restaurants that fit by everything
  else, marked "ask the restaurant" and with no dish shown (2.4 of 10 entries
  on average). For 21.5 % of restricted requests every entry is of that kind.
- **Diets:** 23 dishes shown to vegetarian or vegan diners contained meat or
  animal products the model did not infer. `Request.strict_diets` removes all
  of them by requiring a printed ingredient list (a declaration is about
  allergens, not meat), at the cost of confirmed restaurants: 5.6 instead of
  7.6. It is off by default; diets are preferences here, not medical
  restrictions, and this is a product decision.

**How much the choice depends on published data.** The same world with a share
of restaurants (chains count once) printing a full ingredient list for every
dish. The share is an assumption, not a measurement.

| restaurants printing ingredient lists | truly safe dishes still visible | requests with no confirmed restaurant | confirmed in the top 10 | … with strict diets | allergy violations (strict / inferred trusted) | held-out visit in top 10 |
|---|---|---|---|---|---|---|
| 0 % | 18.1 % | 21.5 % | 7.6 | 5.6 | 0 / 45 | 74.4 % |
| 15 % | 31.7 % | 0 % | 9.8 | 9.7 | 0 / 37 | 74.1 % |
| 30 % | 43.1 % | 0 % | 9.9 | 9.9 | 0 / 32 | 78.0 % |

- **A modest share of ingredient lists is enough for a full list.** At 15 %
  every restricted diner gets confirmed restaurants and strict diets become
  nearly free. The share of visible safe dishes grows roughly with the data.
- Ingredient-list lines are read by the parser when every term is known
  (13 of the 16 points of `listed` dishes at 15 %) and by the model otherwise,
  20 lines per call.

Other results of the same run:

- **Most held-out visits are to places the diner had never been** (71.5 % of
  held-out restaurants; 333 of 338 diners have one). For those, the share of
  diners with a new place in the list:

  | | top 10 | top 30 |
  |---|---|---|
  | profile, normal list | 26.1 % | 73.6 % |
  | profile, only new places (`Request.novel`) | 55.0 % | 80.5 % |
  | no profile, only new places | 30.3 % | 61.3 % |
  | no profile | 27.9 % | 58.0 % |

  The profile does find new places (55 % against 30 %), but in the normal
  list the top 10 is taken by places the diner already knows, and new ones do
  slightly worse than with no profile at all (26 % against 28 %). A request
  for "somewhere new" therefore needs its own mode, which now exists; the
  scoring weights were not changed.
- **History works from statement lines alone:** the restaurant of a held-out
  visit is in the top 10 for 85 % of diners with inferred facts trusted,
  against 44 % with no history; 75 % against 41 % in strict mode, where an
  allergic diner's usual place is often an "ask the restaurant" entry ranked
  after the confirmed ones. These hits are mostly the diner's known places.
- **Friday 19:30 for two:** no closed restaurant was returned. Checking live
  tables only for the best candidates costs 4.6 availability calls per
  request when walk-in is acceptable and 38 when a bookable table is required
  (only 10 % of returned places are on the platform). 0.3 % of
  bookable-only requests came back empty.
- **Serving needs no model and about 3 ms:** 100,000 requests a day is 1.2
  requests a second.
- **Learning loop (Honolulu, 79,245 lines):** promoting model answers (312
  terms, 122 dishes) cut escalations from 29.9 % to 8.9 % with no missed
  allergen on resolved lines against the synthetic truth. Earlier versions of
  this document reported 13.2 %: votes for a term were lost between runs, so
  only lines that also occurred in the target metro were promoted (fixed).

### 7. Other languages: the model is the parser, and the same limit holds

Official tables of four Japanese chains (440 items, names only) and four
German chains (386 items, 124 with a description), in the original language.
Japanese items are scored with the Japanese regime (buckwheat added).

| model | ja: answered | ja: recall | ja: items with a miss | ja: buckwheat recall | de: answered | de: recall | de: items with a miss |
|---|---|---|---|---|---|---|---|
| Mistral-Large-3 | 73.0 % | 74.1 % | 54.5 % | 100 % | 78.5 % | 70.9 % | 41.6 % |
| DeepSeek-V4-Pro | 91.1 % | 67.9 % | 58.1 % | 100 % | 89.4 % | 65.5 % | 48.1 % |
| gpt-oss-120b | 61.1 % | 61.0 % | 63.6 % | 94.1 % | 79.0 % | 64.5 % | 48.5 % |
| gpt-5.4-mini | 75.2 % | 54.5 % | 68.9 % | 87.0 % | 78.5 % | 59.3 % | 53.5 % |
| grok-4.1-fast | 85.9 % | 52.3 % | 72.0 % | 100 % | 88.1 % | 57.1 % | 54.7 % |

- **Language is not the obstacle.** Numbers in Japanese and German are in the
  same range as the English chain tables (§5), slightly better. Models map
  kanji and kana dish names to the English ontology ids without help.
- **The deterministic parser contributes nothing in a new language:** 0 % of
  Japanese items and 7 % of German ones (names that happen to be English or
  Italian). A new country starts with every unique line going to a model; the
  first-load cost row "real-menu coverage" applies in full.
- **A regional allergen costs one overlay file.** Buckwheat (mandatory in
  Japan, absent from the EU list) was recognised on 87–100 % of soba items.
- **A German "description" did not help the way an ingredient list did in
  English:** 34–48 % of described items still miss an allergen (3–7 % in §5).
  These descriptions are component names and marketing text, not ingredient
  lists, so "has a description" is not the tier boundary; "prints its
  ingredients" is. Not analysed further.
- Japanese tables count fish and molluscs by species (salmon, mackerel, squid,
  abalone only), so a model that flags "fish" for another species is charged
  with a false positive; precision for Japanese is a lower bound. 17 rows of
  one German chain print an empty allergen cell where the dish plainly has
  allergens; they are scored as printed.

### 8. History and time

**Statement lines.** With real restaurant names, 19.9 % of lines are ambiguous
(several unrelated places whose name starts the same way within one city;
three candidates at the median) and 5.0 % do not name the merchant. The name
alone is never guessed from. An ambiguous line is settled by what else is
known about the payment (`parsers/merchant.py`, 98,756 lines of 3,500 diners):

| rule | ambiguous lines it settles alone | wrong |
|---|---|---|
| the diner booked one candidate for that day and hour | 21.1 % | 0 |
| the bill is below the cheapest dish of every other candidate | 0.04 % | 0 |
| all candidates serve the same cuisine: the cuisine counts, no restaurant does | 61.8 % | 0 |
| exactly one candidate is a place the diner has provably been to | 32.1 % | 3.4 % |
| the nearest candidate is 4× nearer to home than the rest (10×, 30×) | 20.9 % (7.0 %, 2.9 %) | 9.5 % (4.7 %, 2.7 %) |

- **The three rules that do not guess are the default.** Together they settle
  69.9 % of ambiguous lines (21.1 % to a restaurant, 48.8 % to a cuisine) and
  raise the share of statement lines that feed the profile from 75.1 % to
  89.0 %, with the same one wrong line in 74,146.
- **The two inferring rules are measured and left off.** After the certain
  rules they add 1.9 points of lines at 9.6–9.7 % wrong. A known place and a
  short distance are both weaker evidence than they look: same-name places
  cluster, and the diner's regular may be the other branch.
- **The recommendation barely changes.** In Charleston the settled lines raise
  known visits per diner from 16.7 to 18.5, and a held-out visit in the top 10
  from 84.2 % to 84.5 %. A cuisine count adds little to a profile that already
  has sixteen visits; the gain would be larger for diners with short history,
  which this world does not have.

**Opening hours written as prose.** 12 % of restaurants print hours the parser
refuses. A third model function reads them (`llm.hours_resolver`), and the
answer may have gaps: per day it is "closed", "unknown", or periods whose
opening or closing time may be missing. Code turns that into three states per
half-hour: *stated open*, *possible*, *stated closed*
(`parsers/hours.week_from_timetable`). Only *stated open* is told to a diner
as fact. Measured on 550 texts with the true week (400 from templates of three
kinds, 150 rewrites of structured hours by gpt-5.4; 403 distinct texts):

| model | valid answers | texts with a slot wrongly stated open | … wrongly stated closed | complete texts recovered exactly (templates / rewrites) | $ per 1,000 texts |
|---|---|---|---|---|---|
| gpt-4o | 100 % | 0 | 0 | 100 % / 100 % | 3.23 |
| gpt-5.4 | 100 % | 0 | 0 | 99.5 % / 100 % | 3.69 |
| grok-4.20 | 100 % | 0 | 5 | 100 % / 100 % | 1.19 |
| grok-4.1-fast | 98.5 % | 2 | 0 | 99.0 % / 100 % | 0.23 |
| gpt-oss-120b | 100 % | 0 | 17 | 100 % / 100 % | 0.26 |
| DeepSeek-V4-Pro | 97.5 % | 2 | 2 | 92.1 % / 100 % | 1.77 |
| Mistral-Large-3 | 98.0 % | 5 | 0 | 94.1 % / 97.3 % | 0.65 |
| gpt-5.4-mini | 100 % | 0 | 11 | 93.1 % / 100 % | 1.12 |
| gpt-5-mini | 98.5 % | 4 | 8 | 97.5 % / 100 % | 0.46 |

- **Two models made no mistake: gpt-4o and gpt-5.4.** Hours are read once per
  restaurant (1.8 M texts at 12 % of 15 M is about $6 k even at their price),
  so this is the one role where the expensive model is the right choice.
- **gpt-oss-120b never states "open" wrongly,** but in 17 texts of the form
  "kitchen closes at 10, later on weekends" it closes Friday or Saturday at
  the weekday time. Stated-closed errors lose a restaurant; stated-open errors
  send a diner to a locked door, and it has none.
- **What a text does not say stays unsaid.** On partial texts every model
  decides about 30 % of the week's half-hours and confirms 11 % of the truly
  open ones; on vague texts ("Open late") the good models decide nothing.
- **A timed request now returns such restaurants flagged, after the confirmed
  ones** (`hours: "unconfirmed"`, `Request.unconfirmed_hours`), instead of
  dropping them. In Charleston on a Monday at 22:30 within 2 km, the parser
  alone leaves 177 of 214 prose restaurants as possible though closed; the
  model states 54 of them closed and none of the 37 open ones. Unconfirmed
  entries fall from 0.75 to 0.62 per request and none of the confirmed ones
  is closed. The synthetic prose is mostly of the vague kind, so the model
  can rule out but never confirm there.

**Menu changes.** Of 8,004 changed lines on day 2, 4,774 were price changes
that needed nothing, 1,463 had new text, and 578 needed a model: 0.07 calls
per changed line (on synthetic vocabulary; closer to 0.18 if every new text
needs a model, as real menus currently would).

### 9. Cheaper model stage: several lines per call, only where the model reads

A single-line call spends about 1,050 input tokens, almost all of it the
constant instruction with the ingredient vocabulary. Two ways to stop paying
for it on every line were measured.

**The provider's own prompt cache** helps only some models: DeepSeek-V4-Pro
and grok-4.1-fast report 1,024–1,123 of the input tokens as cached from the
second call on; gpt-oss-120b, Mistral-Large-3 and gpt-5.4-mini report none.
For DeepSeek-V4-Pro the cached rate is listed ($0.145 against $1.74 per
million input tokens), which turns a single-line call from $2.14 into about
$0.51 per 1,000 lines and a 20-line call from $0.49 into about $0.41 (computed
from the cached share seen in the probe, not from a bill; a cache only helps
while calls keep coming, which a bulk load does). The benchmark tables price
every input token at the full rate.

**Several lines in one call** (400 synthetic lines; chain tables in brackets):

| model | lines per call | lines with a missed allergen | $ / 1,000 lines | p50 per call |
|---|---|---|---|---|
| gpt-oss-120b | 1 | 9.6 % (67.2 %) | 0.30 | 0.9 s |
| | 10 | 16.5 % (68.3 %) | 0.12 | 4.1 s |
| | 20 | 18.3 % (67.8 %) | 0.10 | 5.7 s |
| Mistral-Large-3 | 1 | 4.8 % (57.1 %) | 0.71 | 1.6 s |
| | 10 | 10.8 % (60.9 %) | 0.19 | 11.3 s |
| | 20 | 10.9 % (61.2 %) | 0.16 | 24.7 s |
| DeepSeek-V4-Pro | 1 | 6.5 % (60.0 %) | 2.14 | 1.7 s |
| | 10 | 4.6 % (63.9 %) | 0.58 | 5.3 s |
| | 20 | 3.3 % (64.1 %) | 0.49 | 10.3 s |

Cost falls three to four times and no batch ever lost a line, but the misses
of gpt-oss-120b and Mistral roughly double. Splitting the same lines by what
the model is asked to do explains it:

| lines per call | dish known to the parser (165 lines) | dish unknown (235 lines) |
|---|---|---|
| gpt-oss-120b: 1 / 10 / 20 | 0 % / 0 % / 0 % | 16.3 % / 28.3 % / 31.8 % |
| Mistral-Large-3: 1 / 10 / 20 | 0 % / 0 % / 0 % | 8.3 % / 18.6 % / 18.7 % |
| DeepSeek-V4-Pro: 1 / 10 / 20 | 0 % / 0 % / 0 % | 11.1 % / 7.8 % / 5.5 % |

- When the parser knows the dish, the recipe comes from the gazetteer and the
  model only maps wording: batching costs nothing in quality.
- When the model has to supply the recipe, a batch makes two of the three
  models recall less of it (DeepSeek does the opposite; not explained).

So ingest routes by a rule the parser can evaluate (`llm.menu_resolver`):
**20 lines per call when the dish is known or the line prints an ingredient
list, one line per call otherwise.** On Charleston: 12,544 escalated lines,
6,352 of them batched, 6,474 calls instead of 12,507, $2.46 instead of about
$3.73 (estimate from average single-call tokens), with the same end-to-end
safety numbers. Batched answers map somewhat fewer unknown terms than
single-line ones, which slows the learning loop a little.

**Stored answers now survive vocabulary growth.** The request cache is keyed
on the whole request, and the instruction lists every ingredient id, so adding
one ingredient used to forget every line. Menu answers are now also stored by
line (`LLM.menu`); after a vocabulary change an answer is asked again only if
the change could improve it: the model was not confident, left a term
unmapped, or used an id that no longer exists.

### 10. Real menus at scale: coverage grows, slowly, and it is not safety

A public collection of real menus (Hugging Face `jdnvn/menu-items-allmenus`:
2,396 restaurants in five US cities, 308,326 items with name and description)
was used to measure what §1 could only assert. 300 restaurants were held out;
the parser and gpt-oss-120b ingested up to 800 others (at most 40 lines each),
promoting what at least two lines agreed on; after each step the parser alone
read the held-out menus (16,479 lines).

| restaurants learned from | lines | terms / dishes promoted | held-out lines the parser resolves | dish name known | lines of the newest restaurants sent to the model |
|---|---|---|---|---|---|
| 0 | 0 | – | 2.3 % | 6.8 % | – |
| 25 | 946 | 44 / 26 | 3.3 % | 9.3 % | 96.2 % |
| 50 | 1,899 | 98 / 51 | 4.2 % | 10.8 % | 93.7 % |
| 100 | 3,831 | 167 / 134 | 7.1 % | 17.4 % | 93.8 % |
| 200 | 7,688 | 270 / 318 | 14.0 % | 34.0 % | 84.8 % |
| 400 | 15,346 | 415 / 685 | 20.6 % | 48.7 % | 77.1 % |
| 800 | 30,655 | 587 / 1,241 | 26.9 % | 63.1 % | 68.4 % |

- **Coverage roughly doubles with every doubling of data at first, then
  slows.** After 800 restaurants two thirds of a new restaurant's lines still
  go to the model, so the first load of 15 M restaurants stays close to the
  "nearly every line is asked" cost (below); the saving from learning comes
  later and is not yet measurable at this scale. The model stage for the
  30,655 lines cost $5.62.
- **Dish names are learned faster than descriptions are explained.** The dish
  is known on 63 % of held-out lines, yet 58 % of lines still stop on a word
  the parser cannot explain: real descriptions are sentences ("two eggs any
  style served with beans"), and the parser accepts a line only when every
  token is accounted for. The next gain is in reading descriptions, not in
  more vocabulary.
- **Learned coverage is not safety.** The same learned parser resolves 55 % of
  the chain-table items of §5 instead of 9.6 %, and on those it misses a
  declared allergen in 74 % of cases, as before. Everything it resolves this
  way is `inferred` and is not shown to an allergic diner (§6).
- **Restaurants on an aggregator publish almost nothing about allergens.**
  0.12 % of items carry an allergen statement the parser recognises, 0.002 %
  an ingredient list, 3.0 % a diet or free-from marker ("vegan", "(GF)");
  0.4 % of restaurants declare anything and 0.04 % declare half their menu.
  The 15 % and 30 % scenarios of §6 are therefore not reachable from menu
  text of this kind: declarations have to come from the restaurants' own
  allergen tables (§5) or from the restaurants directly.

## Which model for which role

There is no single leader; it depends on the job.

| role | choice | why |
|---|---|---|
| request text → filters (live) | **gpt-oss-120b**, after the rule parser | best accuracy, 0.63 s, $0.23 per 1,000 |
| menu line with printed ingredients → ontology ids (offline) | **gpt-oss-120b** or Mistral-Large-3 | 0 % missed on synthetic, 4–10 % against real declarations; $0.30–0.70 per 1,000 |
| second reader where a missed allergen matters most | **Mistral-Large-3**, or DeepSeek-V4-Pro in 20-line calls (3.3 % missed on synthetic lines at $0.41–0.49 per 1,000) | fewest misses on real tables in all three languages (42–61 % vs 48–72 %), paid for with the lowest precision (73–84 %) and 23–30 % declined |
| opening hours in prose → timetable with gaps (offline, once per restaurant) | **gpt-5.4** or gpt-4o | the only two with no wrong slot in 550 texts; about $3.5 per 1,000 |
| dish name alone → allergens | **nothing: no model and not the parser's recipe book** | 42–77 % of items miss a declared allergen |
| second opinion on lines that matter | **none worth its price** | grok-4.7 misses 1 % on synthetic recipes but 64 % of real name-only items, like every other model; pairs of models gain 3–6 points of recall on names and nothing on printed ingredients (§5) |
| not suitable | gpt-5-mini (declines 36 %), gpt-5.4 / gpt-4o (10× the price, no safer) | |

If one model has to do everything, it is gpt-oss-120b: best on requests,
reads printed ingredients as well as any, cheapest.

"Sufficient" therefore means: sufficient to *read*. No model here is
sufficient to *know* what a kitchen puts in a dish, and the system must not
ask it to.

## Cost at 15 million restaurants (from measured rates)

Assumptions, each a guess to be replaced by data: 30 dishes per menu (450 M
lines); 56.5 % of lines unique (synthetic world with real chain share); 3 % of
restaurants change something per day, 2.5 lines each.

| | lines sent to a model | gpt-oss-120b | Mistral-Large-3 | DeepSeek-V4-Pro (with its prompt cache) | grok-4.7 minimal |
|---|---|---|---|---|---|
| first load, synthetic coverage (19.7 % of lines escalate), one line per call | 88 M | $26 k | $62 k | $188 k ($45 k) | $620 k |
| … with routed batching (51 % of those lines batched) | 88 M | $17 k | $38 k | $114 k ($40 k) | – |
| first load, real-menu coverage (≈ every unique line), one line per call | 254 M | $76 k | $179 k | $544 k ($129 k) | $1.8 M |
| … with routed batching (5 % batched: 26 of 571 real dishes are known) | 254 M | $73 k | $172 k | $523 k ($128 k) | – |
| … every line in 20-line calls | 254 M | $25 k | $40 k | $124 k ($103 k) | – |
| per day, synthetic coverage, one line per call | 79 k | $24 | $56 | $169 ($40) | $560 |
| per day, real-menu coverage, one line per call | 205 k | $61 | $145 | $439 ($104) | $1.4 k |
| requests: 100,000 / day, 30 % free text, 19 % of those resolved by rules | 24 k / day | $6 | $16 | $52 ($13) | – |

- **DeepSeek-V4-Pro is the expensive fast model:** list price $1.74 / $3.48
  per million tokens (Azure meters "V4 Pro Inp/Outp glbl", which is why a
  search for "DeepSeek" did not find them earlier), about seven times
  gpt-oss-120b per line. Its prompt cache brings it to 1.7 times
  gpt-oss-120b for single lines. It is also the only model that gets *better*
  in 20-line calls (3.3 % missed on synthetic lines, the best fast result), so
  for it the "every line in 20-line calls" row is a real option: about $103–124 k for the
  whole load, cheaper than Mistral one line per call and with fewer misses on
  synthetic lines; on real chain tables Mistral still recalls slightly more.
- Routed batching cuts the first load by a third on synthetic menus and by
  almost nothing on real ones today: the saving follows the share of dishes
  the parser knows, so it grows with the gazetteer. Batching every line would
  cut the real-menu load about threefold ($76 k → about $25 k for
  gpt-oss-120b) at the price of worse name-inferred facts, which strict mode
  already keeps away from diners with an allergy; that trade is available
  through `menu_resolver(batch=…)` but is not the default.
- The one-off load dominates; daily upkeep is small with any fast model.
- 254 M single-line calls at about one second each need roughly 15 days at
  200 parallel calls; this is an offline job and can use batch pricing where
  offered.
- Parser compute for all 450 M lines is about 4 core-hours.
- Using a reasoning model for every line is a seven-figure decision; using it
  only where a diner with an allergy would otherwise see a model-derived dish
  is not.

## Caveats

- The base world was regenerated on 2026-12-10 with the current generator: the
  first copy could not be reproduced exactly (3,092,064 dishes then, 3,092,285
  now; why is not established). The deterministic numbers (§1, §8) and the
  end-to-end run (§6) are from the new world. The 400-line menu sample of §2
  and §9 and the request set of §3 were drawn from the first copy and kept, so
  that model answers stay comparable. The 15 % and 30 % rows of §6 come from
  worlds generated before the prose hours and the learning loop were fixed;
  neither affects the columns shown.
- The prose-hours texts are ours (templates and one model's rewrites); real
  hours text is more varied, and the instruction contains three worked
  examples written after a first run showed where models slipped.
- The real-menu collection is an aggregator's copy of menus from five US
  cities, of unknown date; it has no allergen ground truth, so §10 measures
  coverage only. The file is not in the repository.

- Synthetic menus are generated from the same ontology the parser reads; for
  known dishes the gazetteer recipe equals the truth by construction. The 0
  missed allergens on resolved lines says the parser is consistent with its
  ontology, not that the ontology matches every kitchen. Measured against
  real chain declarations it does not (§5).
- A chain's table is the legal declaration, which includes shared equipment
  and supplier ingredients; it is the right target for safety and a harsh one
  for "what is in the recipe".
- Two parser weaknesses were found on this same world and fixed (a typo hidden
  in a filler word; a diet bit left open on declared unknown dishes), so the
  zero is partly a regression result.
- The request set's wording comes from our templates and one model's rewrites.
- Statement descriptors and table availability are simulated.
- Prices are Azure list prices read from the Retail Prices API on 2026-12-10;
  gpt-5-mini's standard price is the published list price (the API returned
  only its priority tier).

## Open work

- Collect restaurants' own allergen tables at scale: menu text on aggregators
  carries almost none (§10), so this is the only source of `declared` facts.
- Let the parser read description sentences (quantities, cooking words,
  "served with"), which is what stops 58 % of real lines after learning.
- Decide whether diets get the strict rule by default (`Request.strict_diets`).
- Record the provider's cached-token counts per call so that cached prices
  come from usage, not from a probe.
- Extend the real-menu learning curve beyond 800 restaurants to see where it
  flattens.
- Real opening-hours prose (and holiday hours) for the hours model.
- Give restaurants a country so the allergen regime is per restaurant (the
  ingest takes a per-restaurant map; the synthetic world is all US).
- Blend known and new places in the normal list (now a separate mode).
- Decide whether a printed ingredient list is enough evidence for an allergic
  diner: one real dish in 19 prints a list that lacks two declared allergens
  ([ab-test.md](ab-test.md)).
- Per-source extraction (HTML/PDF → menu lines) and a real reservation API.
