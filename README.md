# dining-kg

Restaurant recommendation on a knowledge graph, built so that deterministic
parsers do the work and language models are called only for what parsers
cannot explain.

Target case: 15 million restaurants with changing menus, 100,000 requests a
day; each answer must respect the diner's location, history, allergies,
opening hours and table availability (the American Express dining scenario).

- [docs/architecture.md](docs/architecture.md) — the design
- [docs/results.md](docs/results.md) — what was measured and which models are sufficient
- [docs/ab-test.md](docs/ab-test.md) — **A/B test: the same requests answered with the graph and by a model
  reading the database directly** (allergens, diets, closed restaurants, invented dishes, stability, price)
- [docs/charts.md](docs/charts.md) — the same in charts: what the graph buys, how the models compare
- [docs/benchmark-tables.md](docs/benchmark-tables.md) — generated tables
- [docs/synthetic-data.md](docs/synthetic-data.md) — how the test world is built

## The idea in five lines

1. The ingredient/allergen graph is compiled into a bit mask per ingredient.
2. A menu line is parsed by code; if every token is explained, no model is involved.
3. Otherwise one model call maps the line to ontology ids; the answer is stored and never asked again.
4. A dish nobody could explain is hidden from every diner with a restriction.
5. A request is: geo cells → open at that time → `dish_mask & diner_mask == 0` → rank by counted
   preferences → check live table availability for the best few. No model.

## Headline numbers so far

![Requests from allergic diners answered with a dish that contains their allergen](docs/img/ab_metro_allergen.svg)

With the graph in strict mode no allergic diner was shown a dish with their allergen; a model
answering from the raw menu rows showed one in 42–61 % of such requests on a synthetic city and in
67–79 % on real chain menus. Full comparison: [docs/ab-test.md](docs/ab-test.md).

![Dishes shown to restricted diners that break the restriction](docs/img/kg_e2e_violations.svg)

![Real chain allergen tables: declared allergens missed](docs/img/models_chain_tables.svg)

More in [docs/charts.md](docs/charts.md).

- Code alone explains 70.7 % of synthetic menu lines with zero missed allergens, but only 0.7 % of
  real menu items: at the start nearly every real line needs a model.
- Models read printed ingredients almost perfectly (0 % missed) and miss an allergen on 6–23 % of
  lines that leave ingredients out (8–21 % on a 2,000-line sample with intervals). A slow reasoning
  model gets that near 1 % on synthetic recipes, but not on real menus (next point).
- gpt-oss-120b is sufficient for request parsing (89 % exact, 0.6 s, $0.23 per 1,000) and for
  mapping printed ingredients to the ontology.
- Against real chain allergen tables (15 English, 4 Japanese, 4 German chains) every model, the
  reasoning one and pairs of models included, and the parser's own recipe book, misses a declared allergen on roughly half to three quarters of items
  when only the dish name is known. A dish name is not allergen evidence; a declaration is.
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
pytest                                    # 34 tests, no network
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
