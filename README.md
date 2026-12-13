# dining-kg

Restaurant recommendation for diners with allergies and diets. This page is
the architecture our measurements lead to: which parts are needed, which data
structures, and whether a knowledge graph and embeddings earn their place.

Short answer: **a knowledge graph is needed**, as a small ontology plus a
table of dish facts with their source, not as a graph database.
**Embeddings are not needed for safety and add almost nothing to the
ranking.** What is worth building next is not tuning but menu freshness.

How the numbers were obtained, and the check of the CORAL paper's claims on
this data: [docs/about.md](docs/about.md).

## Architecture

1. **Menus are read once, in advance.** Code parses a menu line; if it cannot
   explain every word, one call to a cheap model (gpt-oss-120b is enough)
   maps the line to known ingredients, and the answer is stored for good. On
   real menus code alone explains 0.7 % of lines at the start and 27 % after
   learning, so a model at ingestion is necessary.
2. **A dish is a fact with a source.** What it contains, and the level of
   evidence: declared by the restaurant, ingredients printed, or guessed from
   the name. A name is not evidence: models miss a declared allergen on
   61–71 % of dishes when only the name is known, and on 3–7 % when the
   ingredients are printed.
3. **A request is answered by code, without a model.** Geo cells → open at
   that time → dish mask and diner mask do not intersect → ranking → live
   table check for the best few. 3 ms per request; a model answering directly
   takes 2–6 s and $2–34 per 1,000 requests.
4. **A model reads only the requests the rules give up on** (26 % of
   requests). The best-priced step we measured: +0.055 of the objective for
   $0.12 per cycle.
5. **A freshness layer.** 89 % of the loss in a changing world is menus not
   yet re-read. Two parts: a background crawl (it is also how new restaurants
   are found, so it cannot be cut) and re-reading the menus about to be shown
   to an allergic diner, which brings allergen dishes to zero at 3.1 × the
   spend.

## Data structures

| What | How it is stored |
|---|---|
| Ontology: 221 ingredients, 17 allergens, diets | a small graph, compiled into a bit mask per ingredient |
| Fact about a menu line | mask of contents, level of evidence, source; identical lines are stored once (3.09 million dishes → 1.74 million facts) |
| Restaurant | H3 cell, opening hours as 7 × 48 bits |
| Diner | mask of what they must avoid, counted preferences from their visits |
| Menu source | when it was last read, a sign that it changed |
| Model answers | a permanent store keyed by the hash of the line |
| Popularity | a decayed count of recent visits |

All of it is ordinary PostgreSQL tables with indexes. A search is one
statement, takes 2.6 ms, and returned exactly what the in-memory index
returns on all 288 checked requests ([docs/kg-database.md](docs/kg-database.md)).

## Knowledge graph: yes

![Requests from allergic diners answered with a dish that contains their allergen](docs/img/ab_metro_allergen.svg)

- With it no allergic diner was shown a dish with their allergen: 0 of 2,869
  dishes. A model reading the raw menus showed one in 42–61 % of such
  requests.
- Its weak point is freshness: in a world that changes for 40 cycles, 34 such
  dishes in 51,543 requests, every one from a recipe that changed after the
  menu was read.
- Strictness costs choice: 0.1 % of real menu items carry an allergen
  statement, so the answer is often "ask the restaurant". Collecting
  declarations gives more choice; trusting dish names does not.

## Embeddings: almost no

![Dishes shown to allergic diners that contain their allergen: embeddings against the graph](docs/img/ab2_metro_allergen.svg)

- **For allergens and filtering: no.** Search on embeddings showed a dish
  with the diner's allergen in 90 % of allergic requests, with a trained
  filter in 37 %, and missed 17.3 % of suitable restaurants against 2.6 % for
  the graph.
- **In the ranking, inside a list that is already safe: optional.** In a
  world that stands still it added 1.9 points on 134 requests; in a changing
  one, −0.001. It costs almost nothing and the benefit is not confirmed.
- **Not measured:** embeddings as a hint when mapping menu words to the
  ontology. The one place still worth testing.

## What not to build

- **An agent that turns the knobs.** In all four experiments on a changing
  world a rule without a model did as well or better. The split "a model
  proposes, code decides" stays.
- **Separate settings per segment of diners.** A segment has about 31
  requests per cycle, too few to learn from.

## What to build next

![Objective by cycle](docs/img/drift_objective.svg)

A signal that a menu changed: the page's modification date, a hash, a notice
from the restaurant. A reference that knows this recovers 89 % of the loss
with the same crawl budget, more than any other measure we tried.

## Limits

One synthetic world with real restaurant locations, one metro for the
changing-world runs, three worlds, an assumed price per menu fetch. The
allergen results on real data come from the allergen tables of 23 chains.

## Read more

- [docs/about.md](docs/about.md) — the measurements, the CORAL paper's claims checked on this data, how to run everything
- [docs/ab-test.md](docs/ab-test.md), [docs/ab-test-2.md](docs/ab-test-2.md) — the graph against a model and against embeddings
- [docs/drift.md](docs/drift.md), [docs/levers.md](docs/levers.md) — the changing world, segments and cost
- [docs/architecture.md](docs/architecture.md), [docs/kg-database.md](docs/kg-database.md) — the design and the tables
- [docs/results.md](docs/results.md) — every measurement with method and caveats

## License

Code and documentation: [MIT](LICENSE). The files under `seeds/` belong to
their publishers; see [docs/about.md](docs/about.md#license).
