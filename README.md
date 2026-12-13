# dining-kg

Restaurant recommendation for diners with allergies and diets, built on a
knowledge graph, and used here as a test bed: **do the main claims of the
CORAL paper hold on our data?**

Paper: *CORAL: An LLM-Native Harness for Production Recommender Systems*
(arXiv 2609.02730). It hands the tuning knobs of a production recommender to
an LLM agent that runs in a closed loop: every 3 days it reads what was
measured, proposes a change, and code makes the proposal feasible before it
is deployed. Our notes on the paper: [docs/coral.md](docs/coral.md).

## The system the claims are checked on

- **Menus are read once, in advance.** Code parses each menu line; a model is
  called only for lines code cannot explain, and the answer is stored.
- **Each dish is a fact with a source** in a knowledge graph: what it
  contains, and whether the restaurant declared it, printed the ingredients,
  or it was only guessed from the name.
- **A request is answered by code**: near the diner, open, nothing the diner
  must avoid, ranked by what they liked before. An allergic diner sees only
  dishes the restaurant vouched for; the rest is "ask the restaurant".
- **Data**: 106,279 restaurants at real locations with 3.09 million menu
  lines and known truth; allergen tables of 23 real chains; 2,396 real menus.
- **For the paper's loop**: one metro (Charleston, 1,786 restaurants) that
  changes for 40 cycles of 3 days in three worlds: menus, openings and
  closings, diners' tastes. 51,543 requests. The objective is 0.4 × suitable
  restaurants found + 0.3 × the list holds the diner's next visit + 0.3 ×
  value of the dishes shown.

## Verdict

| Claim of the paper | On our data | |
|---|---|---|
| The model proposes, code enforces the constraints | 0 cycles over budget, every step bounded, the safety rule never left to the model | **holds** |
| The loop is cheap | $0.013 per call, $6.20 for 480 calls over all runs | **holds** |
| A frozen configuration falls behind a changing world | it loses 0.023 of the objective per cycle against a reference that knows what changed | **holds** |
| An agent loop recovers that loss | it scores below the frozen configuration (0.7631 against 0.7690) | **does not hold** |
| The agent is what produces the gain | a rule without a model does the same or better in all four experiments on a changing world | **does not hold** |
| Per-segment allocation helps low-signal users | the headroom exists (55.1 % → 64.7 %) and no online loop captures it | **upper bound only** |
| Serving treatment per segment saves cost with the result unchanged | every cheaper assignment scores lower | **does not hold** |

The knowledge graph is the part that carries the result: it keeps dishes
with the diner's allergen out of the answer, and no setting of the loop
changes that.

## 1. The knowledge graph

![Requests from allergic diners answered with a dish that contains their allergen](docs/img/ab_metro_allergen.svg)

![Dishes shown to allergic diners that contain their allergen: embeddings against the graph](docs/img/ab2_metro_allergen.svg)

- **With the graph, no allergic diner was shown a dish with their allergen**
  in a world that stands still: 0 of 2,869 dishes. A model reading the raw
  menus showed one in 42–61 % of such requests (67–79 % on real chain menus);
  search on embeddings, in 90 %; embeddings with a trained filter, in 37 %.
- **A dish name is not evidence.** Against the chains' own tables every model
  misses a declared allergen on 61–71 % of dishes when only the name is
  printed, and on 3–7 % when the ingredients are.
- **In a world that changes, the graph is as safe as it is fresh.** Over 40
  cycles the frozen configuration showed 34 allergen dishes in 51,543
  requests, every one from a recipe that changed after the menu was read.
  Re-reading the menus shown to allergic diners brings it back to 0.
- **Serving costs nothing next to a model**: 3 ms per request, no model call;
  a model answering directly takes 2–6 s and $2–34 per 1,000 requests.
- **Safety costs choice.** 0.1 % of real menu items carry an allergen
  statement, so a strict answer is often "ask the restaurant".

Details: [docs/ab-test.md](docs/ab-test.md), [docs/ab-test-2.md](docs/ab-test-2.md).

## 2. Drift: does the loop keep up with a changing world?

![Objective by cycle](docs/img/drift_objective.svg)

| Policy | Objective | Cumulative shortfall | Allergen dishes |
|---|---|---|---|
| frozen, never revised | 0.7690 | 1.04 | 34 |
| rule on crawl shares, no model | 0.7697 | 1.01 | 24 |
| random steps, no model | 0.7598 | 1.41 | 83 |
| agent loop, gpt-5.4 | 0.7631 | 1.28 | 21 |
| reference that knows which menus changed | 0.7922 | 0.12 | |

- **The drift is real**: the frozen configuration ends 1.04 below the best
  feasible one after 40 cycles, and 89 % of that is menus not yet re-read.
- **Neither the agent nor a rule recovers it.** The control units decide how
  the crawl budget is shared between kinds of source; the loss comes from not
  knowing *which* menus changed. A reference told that recovers 89 % of it.
- The agent showed the fewest allergen dishes and scored below doing nothing.

Details: [docs/drift.md](docs/drift.md).

## 3. Segments: do low-signal users gain from their own allocation?

![Low-signal diners](docs/img/levers_low_signal.svg)

- **In hindsight, yes**: shares tuned per segment put the next visit in the
  list for 64.7 % of low-signal diners against 55.1 % today.
- **Online, no**: per-segment shares score the same as one set for everybody
  (agent 0.7727 against 0.7728; rule 0.7736 against 0.7748). A low-signal
  segment has about 31 requests per cycle, too few to choose a step on.
- Revising the shares at all adds 0.004–0.006, and the rule without a model
  adds the most.

## 4. Cost: can a segment be served more cheaply with the result unchanged?

![Cost frontier](docs/img/levers_frontier.svg)

- **Today's configuration is on the frontier** of all 192 assignments
  (0.7690 at $0.26 per cycle). The nearest saving cuts 3 % of the spend and
  0.004 of the objective.
- **Within the budget every reallocation loses**: the best fixed one 0.7663,
  random steps 0.7610, the agent 0.7581. In one world of three the agent cut
  the background crawl, saw the result fall for 38 cycles and did not restore
  it.
- **More money does buy more**: re-reading menus before answering costs
  5.1 × as much and removes every stale and every allergen dish (0.7964).
- Embeddings cost almost nothing and add nothing; the model that reads
  requests the rules give up on is the best-priced step (+0.055 for $0.12).

Details: [docs/levers.md](docs/levers.md).

## 5. Is the agent needed?

The paper compares its agent with a hand-tuned configuration only. Every
experiment here also runs a policy with no model, given the same information.

| Experiment | Agent, gpt-5.4 | Best policy without a model | Nothing changed |
|---|---|---|---|
| Hybrid ranking weights, world standing still, held-out diners | 61.9 % | 60.0 % (random search) | 60.0 % |
| Crawl shares under drift | 0.7631 | 0.7697 (rule) | 0.7690 |
| Ranking shares, one set | 0.7728 | 0.7748 (rule) | 0.7690 |
| Ranking shares, per segment | 0.7727 | 0.7736 (rule) | 0.7690 |
| Treatments and crawl size under a budget | 0.7581 | 0.7610 (random steps) | 0.7690 |

The agent won once, on a world that stands still, by 1.9 points on 134
requests. In the four experiments on a changing world a rule or random steps
did as well or better, and under the cost budget changing nothing beat them all.

## Conclusions

1. **The paper's architecture is sound and we kept it**: a model may propose,
   only code decides. With it no run went over budget and no proposal could
   weaken the safety rule.
2. **Its results do not transfer to a system of this size.** The paper tunes
   a platform with millions of users and slack in its serving cost. Here a
   segment has tens of requests per cycle and every cheap treatment earns its
   cost, so there is nothing for the loop to find.
3. **What limits this system is knowledge, not tuning.** The loss under drift
   is stale menus; the fix is knowing which menus changed (or paying to
   re-read them), and no control unit of the loop does that.
4. **The knowledge graph does what the loop cannot**: it is the reason an
   allergic diner is not shown their allergen, at 3 ms and no model call. Its
   weak point is freshness, the same one.
5. **A baseline without a model belongs in every such experiment.** Without
   it the gain from revising ranking shares would have been credited to the
   agent.

Limits: one metro, three worlds, a synthetic change process, an assumed price
per menu fetch; differences of a few thousandths are within the spread
between worlds. All numbers can be recomputed with `scripts/verify_drift.py`
and `scripts/verify_levers.py`.

## Read more

- [docs/ab-test.md](docs/ab-test.md) — the A/B test: graph against a model reading the database
- [docs/ab-test-2.md](docs/ab-test-2.md) — A/B test 2: search on embeddings against the graph (missed restaurants, wrong dishes), with a hybrid
- [docs/coral.md](docs/coral.md) — the CORAL paper: what it does and what was taken from it
- [docs/drift.md](docs/drift.md) — drift: a metro that changes for 40 cycles, and how far a frozen configuration, rules and an agent loop fall behind
- [docs/levers.md](docs/levers.md) — segments and cost levers: ranking shares per segment of diners, and a serving treatment per segment under a cost budget
- [docs/charts.md](docs/charts.md) — all results as charts
- [docs/kg-database.md](docs/kg-database.md) — the graph as PostgreSQL tables: schema, indexes, search timings
- [docs/results.md](docs/results.md) — every measurement, with method, caveats and which model is enough for what
- [docs/architecture.md](docs/architecture.md) — the design
- [docs/synthetic-data.md](docs/synthetic-data.md) — how the test world is built
- [docs/benchmark-tables.md](docs/benchmark-tables.md) — generated tables

---

Everything below is detail about the system itself.

## How it works, more precisely

1. The ingredient/allergen graph is compiled into a bit mask per ingredient.
2. A menu line is parsed by code; if every token is explained, no model is involved.
3. Otherwise one model call maps the line to ontology ids; the answer is stored and never asked again.
4. A dish nobody could explain is hidden from every diner with a restriction.
5. A request is: geo cells → open at that time → `dish_mask & diner_mask == 0` → rank by counted
   preferences → check live table availability for the best few. No model.

## Numbers

![Dishes shown to restricted diners that break the restriction](docs/img/kg_e2e_violations.svg)

![Real chain allergen tables: declared allergens missed](docs/img/models_chain_tables.svg)

- Code alone explains 70.7 % of synthetic menu lines with zero missed allergens, but only 0.7 % of
  real menu items: at the start nearly every real line needs a model.
- Models read printed ingredients almost perfectly (0 % missed) and miss an allergen on 6–23 % of
  lines that leave ingredients out (8–21 % on a 2,000-line sample with intervals). A slow reasoning
  model gets that near 1 % on synthetic recipes, but not on real menus (next point).
- gpt-oss-120b is sufficient for request parsing (89 % exact, 0.6 s, $0.23 per 1,000) and for
  mapping printed ingredients to the ontology.
- Against real chain allergen tables (15 English, 4 Japanese, 4 German chains) every model, the
  reasoning one and pairs of models included, and the parser's own recipe book, misses a declared
  allergen on roughly half to three quarters of items when only the dish name is known. A dish name is not allergen evidence; a declaration is.
- So a diner with an allergy is shown only dishes backed by a declaration or a printed ingredient
  list (strict mode, the default): 0 allergy violations end to end, at the cost of most of the choice
  until declarations are collected. No request comes back empty: restaurants without vouched-for
  dishes are offered as "ask the restaurant". If 15 % of restaurants printed ingredient lists, every
  allergic diner would get a full list of confirmed places.
- Serving is about 3 ms per request with no model; history from card-statement lines puts a held-out
  visit in the top 10 for 85 % of diners (44 % without history). 89 % of statement lines feed the
  profile without a guess. For restaurants the diner has never visited the profile helps in a
  separate "somewhere new" mode (55 % against 30 %), not in the normal list.
- On 2,396 real menus the parser starts at 2 % of lines and reaches 27 % after learning from 800
  restaurants; restaurants print almost no allergen information in menu text (0.1 % of items).
- Opening hours written as prose are read by a model into "stated open / possible / stated closed";
  gpt-5.4 and gpt-4o made no wrong statement in 550 texts.
- Details and caveats: [docs/results.md](docs/results.md).

## Layout

```
src/dining_kg/
  ontology/        ingredients.txt, dishes.txt, regional overlays, closure → bitmasks
  parsers/menu.py      menu line → ingredients, allergens, or "escalate"
  parsers/query.py     free-text request → filters, or "escalate"
  parsers/hours.py     opening-hours text → 7 × 48-bit week
  parsers/merchant.py  card-statement line → restaurant
  llm.py           the two model functions, stored answers, routed batching, output validation
  ingest.py        hash → parser → model → fail closed; learning loop
  recommend.py     H3 index, profile from visits, ranking, rank-then-check availability
  store.py         where a world is read from: a folder of Parquet files or a PostgreSQL schema
  kg.py            the graph as PostgreSQL tables (ontology, dish facts, H3 cells) and one-statement search
  availability.py  simulated live reservation service
  synth/           synthetic world with ground truth (seeded, reproducible)
  bench.py         measurements → results/*.json
scripts/           fetch_overture_places.py (real restaurant locations)
seeds/             real menus, Resy profiles, chain allergen tables
bench_sets/        fixed evaluation sets used for the model comparison
results/           raw benchmark output
```

## Run

```bash
python -m venv .venv && . .venv/bin/activate && pip install -e '.[dev]'
pytest                                    # 47 tests, no network (two need a database and are skipped without it)
dining-kg generate                        # 50,000 restaurants, 1.44 M dishes → data/world (≈ 75 MB, not committed)
dining-kg bench-parser                    # no model
dining-kg bench-delta                     # no model
dining-kg bench-hours                     # no model
dining-kg bench-merchant                  # no model
dining-kg bench-hours-model               # models on prose opening hours
dining-kg bench-coverage                  # real menus: parser coverage as answers are promoted
dining-kg demo --metro Charleston         # one recommendation, no model
```

Model benchmarks need Azure AI Foundry deployments and a `.env` (not committed):

```
AZURE_LEXAI_ENDPOINT=https://<resource>.cognitiveservices.azure.com/
AZURE_LEXAI_KEY=...
AZURE_IVIA_ENDPOINT=...
AZURE_IVIA_KEY=...
```

```bash
dining-kg bench-menu  --n 400             # every model in llm.MODELS on escalated menu lines
dining-kg bench-menu  --batch 20 --models gpt-oss-120b    # several lines per call
dining-kg bench-query                     # rule parser and models on free-text requests
dining-kg bench-e2e   --models gpt-5.4-mini,gpt-oss-120b
dining-kg bench-real  --models gpt-5.4,gpt-5.4-mini,gpt-oss-120b
dining-kg bench-gold  --models gpt-oss-120b,Mistral-Large-3    # real chain allergen tables
dining-kg bench-gold-intl --models gpt-oss-120b,Mistral-Large-3   # the same in Japanese and German
dining-kg report                          # → docs/benchmark-tables.md
dining-kg ab-metro  --metro Charleston --models gpt-oss-120b,gpt-5.4    # A/B: graph vs a model reading rows
dining-kg ab-chains --models gpt-oss-120b,gpt-5.4                       # the same on real chains
dining-kg drift                           # a metro that changes for 40 cycles → results/drift.json (docs/drift.md)
dining-kg levers                          # segments and cost levers on the same metro → results/levers.json (docs/levers.md)
dining-kg charts                          # → docs/img/*.svg (docs/charts.md, docs/ab-test.md)
```

Or in a container (this is how the published numbers were produced):

```bash
docker build -t dining-kg . && docker run -d --name dining-kg -v "$PWD":/work dining-kg
docker exec dining-kg dining-kg generate
# real geography (downloads ~5 MB of extracted places from Overture's public bucket):
docker exec dining-kg sh -c "pip install duckdb && python scripts/fetch_overture_places.py"
docker exec dining-kg dining-kg generate --out data/real_world --restaurants 200000 --places data/real/places.parquet
```

All model calls are stored in `.cache/llm.sqlite`; rerunning a benchmark
replays stored answers and costs nothing.

### Reading the world from PostgreSQL

A world is either a folder of Parquet files or a schema in a PostgreSQL
database; every command that takes `--world` accepts both.

```bash
pip install -e '.[pg]'
echo 'DINING_PG_DSN=postgresql://<user>:<password>@<host>:<port>/<database>' >> .env
dining-kg db-load --world data/world      # copies the folder into schema "world" (replaces it)
dining-kg demo --world pg:world --metro Charleston
dining-kg bench-parser --world data/world # a folder still works
```

With `DINING_PG_DSN` set and no `--world`, commands read schema
`real_world_v2`; without it they read `data/world` as before. `db-load` keeps
the row order of every file, and every read is ordered the same way, so a run
on the database repeats a run on the files: for the 106,279-restaurant world
all ten tables compare equal column by column, and `demo` prints the same
output from both.

### The graph in PostgreSQL

```bash
dining-kg kg-build                        # ontology, dish facts and H3 cells → schema "kg" (no model calls)
dining-kg kg-search --lat 32.78 --lon -79.93 --allergens peanut
python scripts/kg_check.py Charleston     # SQL search against the index in memory, timings, plan
```

On the 106,279-restaurant world the build takes 5 minutes; a search takes
2.6 ms (median) and returns exactly what the index in memory returns on all
288 checked requests. Tables, indexes and what is not ported yet:
[docs/kg-database.md](docs/kg-database.md).

## License

Code and documentation: [MIT](LICENSE). The files under `seeds/` are excerpts
of restaurants' own published menus and allergen tables, kept with their
source links for measurement; they belong to their publishers and are not
covered by the MIT license.
