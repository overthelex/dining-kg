# dining-kg

Restaurant recommendation on a knowledge graph, built so that deterministic
parsers do the work and language models are called only for what parsers
cannot explain.

Target case: 15 million restaurants with changing menus, 100,000 requests a
day; each answer must respect the diner's location, order history and
allergies (the American Express dining scenario).

- [docs/architecture.md](docs/architecture.md) — the design
- [docs/results.md](docs/results.md) — what was measured and which models are sufficient
- [docs/benchmark-tables.md](docs/benchmark-tables.md) — generated tables
- [docs/synthetic-data.md](docs/synthetic-data.md) — how the test world is built

## The idea in five lines

1. The ingredient/allergen graph is compiled into a 16-bit mask per ingredient.
2. A menu line is parsed by code; if every token is explained, no model is involved.
3. Otherwise one model call maps the line to ontology ids; the answer is stored and never asked again.
4. A dish nobody could explain is hidden from every diner with a restriction.
5. A request is: geo cells → `dish_mask & diner_mask == 0` → rank by counted preferences. No model.

## Layout

```
src/dining_kg/
  ontology/      ingredients.txt, dishes.txt, closure → bitmasks
  parsers/       menu.py (menu lines), query.py (free-text requests)
  llm.py         the two model functions, content-addressed cache, output validation
  ingest.py      hash → parser → model → fail closed; learning loop
  recommend.py   H3 index, profile from order history, ranking
  synth/         synthetic world with ground truth (seeded, reproducible)
  bench.py       measurements → results/*.json
seeds/           22 real menus from restaurants' own sites + their Resy profiles
bench_sets/      fixed evaluation sets used for the model comparison
results/         raw benchmark output
```

## Run

```bash
python -m venv .venv && . .venv/bin/activate && pip install -e '.[dev]'
pytest                                    # 16 tests, no network
dining-kg generate                        # 50,000 restaurants, 1.44 M dishes → data/world (≈ 75 MB, not committed)
dining-kg bench-parser                    # no model
dining-kg bench-delta                     # no model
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
dining-kg bench-query                     # rule parser and models on free-text requests
dining-kg bench-e2e   --models gpt-5.4-mini,gpt-oss-120b
dining-kg bench-real  --models gpt-5.4,gpt-5.4-mini,gpt-oss-120b
dining-kg report                          # → docs/benchmark-tables.md
```

Or in a container (this is how the published numbers were produced):

```bash
docker build -t dining-kg . && docker run -d --name dining-kg -v "$PWD":/work dining-kg
docker exec dining-kg dining-kg generate
```

All model calls are stored in `.cache/llm.sqlite`; rerunning a benchmark
replays stored answers and costs nothing.
