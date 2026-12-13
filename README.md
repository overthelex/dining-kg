# dining-kg

Restaurant recommendation for diners with allergies and diets, built on a
knowledge graph. Code does the work; language models are used only to read
what code cannot, once, offline.

## The task

A card company wants to recommend restaurants to its customers: 15 million
restaurants whose menus keep changing, 100,000 requests a day. Each answer
has to fit where the diner is, what they like, whether the place is open and
has a table, and above all what they must not eat. Recommending a dish with
peanuts to a diner with a peanut allergy is the mistake that must not happen.

## What we built

The obvious way is to hand the menus to a language model and ask it what the
diner can eat. We built the other way and compared the two.

1. **Menus are read once, in advance.** A parser reads every menu line. If it
   can explain every word, the line is settled by code. If not, one model
   call translates the line into known ingredients, and the answer is stored.
2. **Each dish becomes a fact with a source.** What it contains, and how we
   know: the restaurant declared it, the ingredients were printed, or it was
   only guessed from the dish name.
3. **A request is answered by code, without a model.** Near the diner, open
   at that time, nothing the diner must avoid, ranked by what they liked
   before.
4. **A diner with an allergy sees only dishes the restaurant vouched for**
   (a declaration or a printed ingredient list). Everything else becomes
   "ask the restaurant" instead of a guess.

## What we measured

- **A synthetic world with known truth:** 106,000 restaurants at real
  locations, 3 million menu lines, diners with allergies, diets and visit
  histories. Since we generated it, we know what is in every dish.
- **Real data where truth exists:** published allergen tables of 23 restaurant
  chains (US, UK, Japan, Germany) and 2,396 real US menus.
- **Ten models** deployed on Azure, from cheap open ones to the largest,
  each on the same fixed sets of menu lines, requests and opening-hours texts.
- **An A/B test:** the same requests answered with the graph and by a model
  reading the database directly.

The number we care about most: how often a diner with an allergy is shown a
dish that contains their allergen.

## What we found

![Requests from allergic diners answered with a dish that contains their allergen](docs/img/ab_metro_allergen.svg)

1. **With the graph, no allergic diner was shown a dish with their
   allergen.** A model answering from the raw menus showed one in 42–61 % of
   such requests on the synthetic city, and in 67–79 % on real chain menus.
2. **A dish name is not evidence.** Against the chains' own allergen tables
   every model misses a declared allergen on 61–71 % of dishes when only the
   name is printed, and on 3–7 % when the ingredients are. A more expensive
   model, a reasoning model or two models together do not change this.
3. **Models are good at reading and bad at knowing.** They read printed
   ingredients almost without error, so that is what we use them for. A
   cheap open model (gpt-oss-120b) is enough for it.
4. **The graph is fast and cheap to serve.** An answer takes about 3 ms with
   no model call. A model answering directly takes 2–6 seconds and USD 2–34
   per 1,000 requests, often returns restaurants that are closed at the
   requested time, and changes its answer when the same data arrives in another
   order.
5. **Safety costs choice.** Restaurants publish little: in real menu text
   0.1 % of dishes carry an allergen statement. So a strict answer is often
   "ask the restaurant". If 15 % of restaurants printed ingredient lists,
   every allergic diner in our test city would get a full list of confirmed
   places. Collecting declarations is the way to more choice; trusting dish
   names is not.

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

Everything below is detail.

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
