# The knowledge graph in PostgreSQL

The graph used to exist only in memory: the ontology was compiled from text
files and the dish facts were recomputed by every run. `dining-kg kg-build`
writes it into one PostgreSQL schema, and `kg.search` answers the core of a
request with one statement. Code: `src/dining_kg/kg.py`.

## Tables (schema `kg`)

| Layer | Table | One row is | Rows (world `real_world_v2`) |
|---|---|---|---|
| Ontology | `allergen` | a bit of the restriction mask (14 EU allergens, 2 diet bits, regional allergens) | 17 |
| | `diet`, `regime` | a diet or a national allergen regime as a mask | 5, 3 |
| | `ingredient` | an ingredient with its mask: the closure over the edges below | 221 |
| | `ingredient_edge` | `is_a` or `made_of` between two ingredients | 197 |
| | `ingredient_surface` | a spelling the parser recognises → ingredient | 468 |
| | `dish_recipe` | a known dish name → core and optional ingredients | 154 |
| Facts | `line_fact` | a unique menu line (price ignored): ingredients, block mask, evidence, source | 1,744,743 |
| | `dish` | a dish: restaurant, its line, price; mask and evidence tier copied in | 3,092,285 |
| Place and time | `restaurant` | a restaurant: coordinates, H3 cell (resolution 7), weekly opening masks | 106,279 |
| | `meta` | what the graph was built from | 16 |

A fact is stored once per unique line and referenced by every dish that prints
it: 3.09 M dishes share 1.74 M lines. The mask and the evidence tier are copied
into `dish` so that filtering a restaurant's dishes never leaves the index.

## How it is built

```bash
dining-kg kg-build                 # from the default world; --world, --schema to change
```

The same pipeline as everywhere else: content hash → deterministic parser →
stored model answer → unknown. **The build never calls a model.** A line the
parser cannot explain gets a model answer only if one is already stored in
`.cache/llm.sqlite`; otherwise it stays `unknown` and is hidden from every
diner with a restriction.

On the whole world (2 cores, 8 GB): 5 min 17 s, peak memory 2.8 GB.

| Dishes by evidence | |
|---|---|
| declared (the restaurant's own allergen statement) | 442,760 |
| inferred (dish name, description, model knowledge) | 1,984,131 |
| unknown | 665,394 |

Of the 1.74 M unique lines the parser explained 904,167, a declaration settled
303,279, a stored model answer 14,744, and 522,553 are unknown. 591,534 lines
were sent to no model yet: answering them is a paid run and was not part of
the build.

## Indexes

| Index | What it serves |
|---|---|
| `restaurant (h3_cell)` | place lookup: a request names a ring of H3 cells |
| `dish (restaurant_id) INCLUDE (block_mask, tier, price)` | all dishes of a restaurant with everything the filter needs |
| `dish (restaurant_id) INCLUDE (block_mask, price) WHERE tier <= 1` | only the dishes an allergic diner may be shown (declared or listed evidence) — 14 % of dishes here |
| `dish (line_key)` | from a line to the dishes that print it (a menu change touches one line, many dishes) |
| `ingredient_edge (parent)` | walking the ontology downwards; upwards is the primary key |
| primary keys | `line_fact (key)` is the content hash, so a line is never stored twice |

Not built: a GIN index on `line_fact.ingredients`. It is needed only for
"dishes with this ingredient" and nothing asks that yet. The older index on
`restaurant (lat, lon)` in the world schema does not help a radius search;
the H3 cell does.

## Search

`kg.search(con, lat, lon, radius_km, block_mask, allergy_mask, strict, cuisines, max_price, k)`
or `dining-kg kg-search --lat … --lon … --allergens peanut,milk`.

One statement: restaurants in the H3 ring, exact distance, then for each the
count of dishes with `block_mask & diner's mask = 0` (and, for an allergy in
strict mode, declared or listed evidence only); at least three such dishes;
ranked as `recommend.Index` ranks a diner with no history; up to three dishes
to show, best-evidenced first.

Checked against the index in memory (`scripts/kg_check.py`, Charleston: 1,786
restaurants, 52,291 dishes, 144 diners with a restriction, radius 5 km):

| Mode | Requests | Identical to the index | p50 | p95 | max |
|---|---|---|---|---|---|
| strict | 144 | 144 | 2.6 ms | 7.6 ms | 13.6 ms |
| trust inferred | 144 | 144 | 3.8 ms | 6.5 ms | 7.5 ms |

Identical means the same restaurants in the same order with the same scores,
distances, dish counts and dishes shown. The plan uses `restaurant_cell`,
`dish_vouched` and `line_fact_pkey` and has no sequential scan. The times are
on the database host itself and include the client round trip.

## Not ported

Opening hours at a requested time (the masks are stored, the filter is not
written), the diner's visit history in the ranking, "somewhere new", the
ask-the-restaurant fallback and a required ingredient. `recommend.Index` has
all of them, and the benchmarks and the A/B test still run on it.
