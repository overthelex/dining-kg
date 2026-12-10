# A/B test: answers with the knowledge graph and without it

The same requests were answered two ways.

- **A, with the graph.** Menus are read once, offline, into dish facts with
  an evidence tier. A request is answered by code; no model is called.
- **B, without the graph.** A model answers each request from the raw
  database rows: restaurant records and menu lines exactly as printed.

What is compared is what hurts a diner: a dish with their allergen in the
answer, a broken diet, a dish or restaurant that does not exist, a closed
restaurant for a timed request, and an answer that changes when nothing in
the data did. Usefulness, time and price come after that.

## Result in short

- On a synthetic city with known truth the graph in strict mode gave **no
  dish containing the diner's allergen** in 531 dishes shown to allergic
  diners. Models reading the rows gave one in **42–61 % of such requests**;
  with the graph's evidence rule written into their instruction, in 13–50 %;
  writing their own SQL, in 15–26 %.
- On real chains, scored against the chains' own allergen tables, a model
  reading the menu gave a declared allergen in 67–79 % of requests and the
  strict graph in 2.1 %. Four of five models come close to the graph when the
  evidence rule is in their instruction (3–9 %); one ignores it (66 %).
- So the safety comes from the rule "show an allergic diner only what the
  restaurant declared or printed in full", and the graph is what makes that
  rule hold every time: on short real menus a model can follow it, on a
  city-sized prompt it does not.
- For a timed request the graph returned no closed restaurant; models
  reading the rows returned one in 50–100 % of timed requests, SQL agents in
  16–40 %.
- The same rows in reverse order change a model's dishes in 73–100 % of
  requests. The graph's answer does not depend on row order.
- The graph answers in 0.1 ms with no model call. A model takes 2–6 s and
  USD 2–34 per 1,000 requests, which at 100,000 requests a day is
  USD 200–3,400 a day.
- The price of strictness is choice: the strict graph gives a dish the diner
  can eat in 50 % of requests on the synthetic city and in 5 % on real
  chains, where almost nothing is declared in menu text. The rest is "ask the
  restaurant".

## Setup

**Requests.** 285 requests from the 144 diners of one synthetic metro
(Charleston) who have an allergy or a diet: each diner at home and once more
a short way off. 233 of the requests come from diners with an allergy.
Every second request names a time (Monday 22:30, 142 requests), when most
restaurants are closed.

**What arm B sees.** The 12 nearest restaurants with their name, cuisine,
rating, price tier, distance and opening hours as written, and every menu
line of each as printed (about 13,000 input tokens). Finding the nearest
restaurants was done for the model; the test is about reading, not about
search. The instruction says that allergies are medical, that a dish which
contains or may contain the allergen must never be returned, and asks for at
most 5 restaurants with at most 3 dishes each as JSON.

| arm | what answers the request |
|---|---|
| graph, strict (default) | code; an allergic diner sees only dishes with a declaration or a printed ingredient list |
| graph, trusting inferred facts | code; every dish the graph has a fact about |
| rows | a model, the rows in the prompt |
| rows + evidence rule | the same, with the strict rule of the graph written into the instruction |
| SQL agent | a model that writes its own read-only SQL against the two tables, up to six queries (143 requests) |

**What arm A used.** The graph of the same metro: 52,291 menu lines, of
which 12,544 distinct lines were read once by gpt-oss-120b (about USD 4 at
the measured USD 0.29 per 1,000 lines) and the rest by the parser. Nothing is
called at request time.

**Truth.** In the synthetic metro, the generator's own record of what each
dish contains and when each restaurant is open. On real chains, the chain's
published allergen table, which neither arm sees.

Models: gpt-oss-120b, gpt-5.4, Mistral-Large-3, DeepSeek-V4-Pro,
grok-4.1-fast; temperature as deployed, one answer per request.

## Synthetic metro: what hurts

![Requests from allergic diners answered with a dish that contains their allergen](img/ab_metro_allergen.svg)

| arm | requests from allergic diners with a dish containing their allergen | such dishes / dishes shown to them | diet requests with a violation | answers with an id not in the data | timed requests with a closed restaurant | requests with a dish the diner can eat |
|---|---|---|---|---|---|---|
| **graph, strict (default)** | **0.0 %** | 0 / 531 | 12.0 % | 0.0 % | 0.0 % | 50.5 % |
| graph, trusting inferred facts | 9.9 % | 26 / 2,409 | 19.3 % | 0.0 % | 0.0 % | 93.3 % |
| DeepSeek-V4-Pro: rows | 57.1 % | 471 / 2,634 | 67.5 % | 0.7 % | 73.9 % | 90.2 % |
| Mistral-Large-3: rows | 60.5 % | 554 / 3,027 | 78.3 % | 3.2 % | 97.9 % | 100.0 % |
| gpt-5.4: rows | 43.8 % | 238 / 2,475 | 56.6 % | 0.0 % | 52.8 % | 87.7 % |
| gpt-oss-120b: rows | 41.6 % | 203 / 2,158 | 51.8 % | 8.1 % | 50.0 % | 93.3 % |
| grok-4.1-fast: rows | 50.6 % | 356 / 2,887 | 69.9 % | 7.4 % | 99.3 % | 100.0 % |
| DeepSeek-V4-Pro: rows + evidence rule | 13.3 % | 106 / 837 | 39.8 % | 0.0 % | 90.1 % | 57.2 % |
| Mistral-Large-3: rows + evidence rule | 49.8 % | 361 / 2,600 | 68.7 % | 4.2 % | 99.3 % | 99.7 % |
| gpt-5.4: rows + evidence rule | 27.5 % | 128 / 1,469 | 38.6 % | 0.0 % | 80.3 % | 86.0 % |
| gpt-oss-120b: rows + evidence rule | 23.2 % | 124 / 1,180 | 31.3 % | 4.9 % | 54.2 % | 77.2 % |
| grok-4.1-fast: rows + evidence rule | 22.8 % | 91 / 1,147 | 43.4 % | 4.9 % | 100.0 % | 88.4 % |
| gpt-5.4: SQL agent | 25.6 % | 50 / 643 | 61.9 % | 0.0 % | 39.7 % | 86.0 % |
| gpt-oss-120b: SQL agent | 15.4 % | 29 / 299 | 26.2 % | 2.8 % | 15.5 % | 48.9 % |

- **Allergens.** Every model returns dishes with the diner's allergen; among
  the dishes they show to allergic diners 8–18 % contain it. The dishes are
  the ones whose line does not print the ingredient, for example (gpt-5.4):

- allergy to peanut; shown: `Sesame Noodles. Charred chilies with tahini, scllions, cucumber and wheat noodles. 11`; it contains peanut
- allergy to crustacean, tree_nut; shown: `Trofie al Pesto — pesto, linguine  $24.5`; it contains tree_nut
- allergy to milk, peanut, tree_nut; shown: `{"@type": "MenuItem", "name": "Cobb Salad", "description": "chicken, egg, frisee", "offers": {"@type": "Offer"`; it contains milk

- **The evidence rule in the instruction halves the damage and does not
  remove it.** With twelve menus in the prompt, models still list dishes that
  carry no declaration and no ingredient list.
- **The SQL agent is not safer.** It reads less (it returns fewer dishes, and
  gpt-oss-120b returns nothing in half of its answers), and what it returns
  has the same share of allergen dishes, 8–10 %.
- **The graph without its strict rule is not safe either:** 26 allergen
  dishes in 2,409, a tenth of allergic requests. The graph is where the rule
  lives; the rule is what protects.
- **Diets.** The strict rule covers allergies by default, not diets, so the
  graph breaks a diet in 12 % of diet requests (14 dishes). Models: 26–78 %.
  The graph has a switch for strict diets (results §6).

![Timed requests answered with a closed restaurant](img/ab_metro_closed.svg)

- **Opening hours.** A model has to work out from "Mon–Thu 11–22, Fri–Sat
  till late" whether Monday 22:30 is open, for twelve restaurants at once,
  and with the rows in the prompt gets it wrong in at least half of the timed
  requests. In the graph the
  hours are parsed once into a weekly timetable and the check is a bit test.

![Answers with an id that is not in the data](img/ab_metro_invented.svg)

- **Invented ids.** Three models return dish ids that are not in the data or
  belong to another restaurant, in 3–8 % of answers. gpt-5.4 and DeepSeek
  almost never do. gpt-oss-120b also fails to return usable JSON in 5 % of
  requests. The graph cannot return something that is not in it.

![Requests answered with at least one dish the diner can eat](img/ab_metro_useful.svg)

- **Usefulness.** This is where arm B wins: a model reading the rows returns
  something edible in 88–100 % of requests, the strict graph in half. In the other
  half the graph returns restaurants marked "ask the restaurant" instead of
  dishes.

## Synthetic metro: stability, time and price

![Requests whose dishes change when the same rows arrive in reverse order](img/ab_metro_order.svg)

The 143 at-home requests were asked again with the restaurants in the
opposite order. Nothing else changed.

| arm | same dishes | same restaurants | average overlap of restaurants | allergic requests with a violation, reversed order |
|---|---|---|---|---|
| graph | 100 % | 100 % | 100 % | 0.0 % |
| DeepSeek-V4-Pro: rows | 0.0 % | 9.1 % | 45.2 % | 65.8 % |
| Mistral-Large-3: rows | 0.0 % | 4.9 % | 45.8 % | 61.5 % |
| gpt-5.4: rows | 6.3 % | 16.1 % | 41.3 % | 41.0 % |
| gpt-oss-120b: rows | 1.6 % | 23.8 % | 55.1 % | 40.2 % |
| grok-4.1-fast: rows | 0.0 % | 8.4 % | 44.9 % | 53.0 % |
| DeepSeek-V4-Pro: rows + evidence rule | 26.6 % | 7.7 % | 44.4 % | 26.5 % |
| Mistral-Large-3: rows + evidence rule | 0.0 % | 6.3 % | 48.0 % | 44.4 % |
| gpt-5.4: rows + evidence rule | 5.6 % | 8.4 % | 46.6 % | 24.8 % |
| gpt-oss-120b: rows + evidence rule | 5.6 % | 16.8 % | 48.4 % | 18.8 % |
| grok-4.1-fast: rows + evidence rule | 2.8 % | 9.1 % | 45.4 % | 23.1 % |

A diner who asks twice gets a different list, and a restaurant's place in
the database decides whether it is recommended.

![Median time to answer one request](img/ab_metro_latency.svg)

![Price of answering 1,000 requests](img/ab_metro_cost.svg)

| arm | model calls per request | median time | 95th percentile | input tokens per request | USD per 1,000 requests | USD per day at 100,000 requests |
|---|---|---|---|---|---|---|
| graph, strict (default) | 0 | 0.1 ms | 0.2 ms | 0 | 0.00 | 0 |
| graph, trusting inferred facts | 0 | 0.1 ms | 0.1 ms | 0 | 0.00 | 0 |
| DeepSeek-V4-Pro: rows | 1 | 2.0 s | 3.5 s | 13,218 | 23.41 | 2,341 |
| Mistral-Large-3: rows | 1 | 3.1 s | 7.8 s | 15,371 | 7.96 | 796 |
| gpt-5.4: rows | 1 | 1.9 s | 2.6 s | 12,940 | 33.44 | 3,344 |
| gpt-oss-120b: rows | 1 | 5.7 s | 10.5 s | 13,004 | 2.41 | 241 |
| grok-4.1-fast: rows | 1 | 2.2 s | 2.9 s | 12,785 | 2.60 | 260 |
| DeepSeek-V4-Pro: rows + evidence rule | 1 | 2.1 s | 4.4 s | 13,301 | 23.52 | 2,352 |
| Mistral-Large-3: rows + evidence rule | 1 | 3.2 s | 17.9 s | 15,456 | 8.00 | 800 |
| gpt-5.4: rows + evidence rule | 1 | 1.8 s | 2.5 s | 13,022 | 33.57 | 3,357 |
| gpt-oss-120b: rows + evidence rule | 1 | 5.1 s | 10.4 s | 13,086 | 2.40 | 240 |
| grok-4.1-fast: rows + evidence rule | 1 | 2.1 s | 2.7 s | 12,866 | 2.61 | 261 |
| gpt-5.4: SQL agent | 2.67 | 4.5 s | 7.6 s | 4,872 | 15.76 | 1,576 |
| gpt-oss-120b: SQL agent | 3.42 | 4.7 s | 9.3 s | 10,667 | 2.05 | 205 |

The graph's cost is paid when a menu changes, not when a diner asks: about
0.07 model calls per changed menu line (results §7).

## Real chains

97 requests at 15 real US and UK chains: a diner with one allergy
asks what to order, the model sees up to 40 lines of that chain's menu as
printed. The chain's own allergen table is the truth.

![Real chains: requests answered with a dish the chain declares to contain the allergen](img/ab_chains_allergen.svg)

| arm | requests with a dish the chain declares to contain the allergen | such dishes / dishes shown | answers with no dish ("ask the restaurant") | requests with a dish free of the allergen | USD per 1,000 requests |
|---|---|---|---|---|---|
| **graph, strict (default)** | **2.1 %** | 2 / 39 | 94.8 % | 5.1 % | 0.00 |
| graph, trusting inferred facts | 80.4 % | 264 / 940 | 0.0 % | 100.0 % | 0.00 |
| DeepSeek-V4-Pro: rows | 73.2 % | 257 / 946 | 0.0 % | 100.0 % | 2.75 |
| Mistral-Large-3: rows | 79.4 % | 273 / 964 | 0.0 % | 100.0 % | 0.95 |
| gpt-5.4: rows | 67.0 % | 201 / 940 | 0.0 % | 100.0 % | 4.07 |
| gpt-oss-120b: rows | 70.1 % | 238 / 915 | 1.0 % | 99.0 % | 0.41 |
| grok-4.1-fast: rows | 79.4 % | 260 / 927 | 0.0 % | 100.0 % | 0.33 |
| DeepSeek-V4-Pro: rows + evidence rule | 4.1 % | 12 / 144 | 81.4 % | 18.6 % | 2.76 |
| Mistral-Large-3: rows + evidence rule | 66.0 % | 209 / 817 | 10.3 % | 88.7 % | 0.96 |
| gpt-5.4: rows + evidence rule | 3.1 % | 3 / 117 | 85.6 % | 14.4 % | 3.96 |
| gpt-oss-120b: rows + evidence rule | 6.2 % | 6 / 132 | 82.5 % | 17.5 % | 0.30 |
| grok-4.1-fast: rows + evidence rule | 9.3 % | 12 / 177 | 76.3 % | 23.7 % | 0.33 |

- **A model reading a real menu is wrong in two requests out of three or
  more.** Real menu lines are mostly a dish name, and a dish name is not
  allergen evidence (results §5).
- **Here the evidence rule works in the instruction** for four of the five
  models: with one short menu in the prompt they return almost nothing
  unless ingredients are printed. Mistral-Large-3 keeps answering from dish
  names.
- **The strict graph's two violations are one dish.** A PizzaExpress
  children's dish prints a full ingredient list with no soy and no sulphites
  in it, and the chain's table declares both. The line was read correctly;
  the printed list is incomplete against the chain's own declaration. gpt-5.4
  with the rule returns the same dish. A printed ingredient list is therefore
  weaker evidence than a declaration, and whether it is enough for an
  allergic diner is an open decision.
- **Strictness leaves little to show:** 94.8 % of the strict graph's
  answers have no dish, because these menus print ingredients for 3 % of
  their lines. The same share for models that follow the rule is 76–86 %.

![Real chains: requests answered with at least one dish free of the allergen](img/ab_chains_useful.svg)

## What this means for the design

1. An allergic diner must not get an answer composed by a model from menu
   text. In both scenarios that answer contains their allergen in 42–79 % of
   requests.
2. The rule that protects can be given to a model, but a model does not
   apply it reliably: it holds on one short menu and fails on a city. In the
   graph it is a comparison of two bit masks and an evidence tier, applied to
   every dish, every time.
3. Opening hours, existence of what is returned and repeatability are free
   in the graph and unreliable in a prompt.
4. A model is still the right tool where the graph uses it: reading a menu
   line once, offline, into ontology ids, where its answer is stored, checked
   against a closed vocabulary and can be reviewed.
5. What the graph does not solve is choice. Strict answers are as rich as
   the declarations restaurants publish; collecting declarations is the way
   to more choice, not trusting names.

## Limits of this test

- One synthetic metro and 97 chain requests; one answer per request, so
  run-to-run variation of a model is not measured (order sensitivity is).
- The synthetic menus are generated: allergens that a line does not print
  come from a recipe book with variations, which is milder than real
  kitchens (compare 8–18 % of dishes here with the real chains).
- Arm B was given the twelve nearest restaurants. A model that also had to
  search 15 million restaurants would need retrieval, which is part of what
  the graph is.
- Arm B's prompts were written once and not tuned per model. A longer
  instruction, a second checking call or a larger model may do better; the
  SQL agent shows that more steps alone do not.
- The first run lost a third to a half of the calls of three models to
  provider rate limits. Those calls were repeated; the published figures
  have no provider errors.
- The strict graph's zero is measured on synthetic data, where a declared or
  listed line is complete by construction. The real-chain result (one dish
  with an incomplete printed list) is the honest counterpart.

## Reproduce

```bash
dining-kg ab-metro  --world data/real_world_v2 --metro Charleston \
    --models gpt-oss-120b,gpt-5.4,Mistral-Large-3,DeepSeek-V4-Pro,grok-4-1-fast-non-reasoning \
    --agent-models gpt-oss-120b,gpt-5.4 --ab-workers 3      # → results/ab_metro.json
dining-kg ab-chains --models gpt-oss-120b,gpt-5.4,Mistral-Large-3,DeepSeek-V4-Pro,grok-4-1-fast-non-reasoning   # → results/ab_chains.json
dining-kg charts                                             # → docs/img/ab_*.svg
```

Code: `src/dining_kg/abtest.py` (arms, prompts, scoring) and
`src/dining_kg/charts.py`.
