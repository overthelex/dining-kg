# Architecture

Restaurant recommendation over 15 million restaurants with changing menus, for
100,000 requests a day, where each answer must respect the diner's location,
order history and allergies. The design goal: **as much as possible is done by
deterministic code; a language model is called only for what code cannot
explain, once per unique input, and its answer is stored.**

Measured numbers are in [results.md](results.md). This document is the design.

## 1. What the load really is

| | count | consequence |
|---|---|---|
| restaurants | 15 M | fits in one partitioned relational store |
| dishes (≈ 30 per menu) | ≈ 450 M | the fact table; must be filtered by integer ops, not by joins through a graph |
| requests | 100,000 / day = 1.2 / s average, maybe 10–20 / s at peak | trivial for one node; the query path needs no cache tier and no model |
| menu changes | unknown; 3 % of restaurants a day ⇒ 450,000 menus, ≈ 1.1 M changed lines a day | **this is the real workload** |

The request stream is small. The system is an *ingest* system with a small
query front: almost all engineering and all model spend sit on keeping
450 million dish facts correct as menus change.

## 2. Principles

1. **Compile the graph, do not traverse it.** The knowledge graph (ingredient →
   parent class → allergen, sauce → components) is small and slow-changing. Its
   transitive closure is materialised into a bit mask per ingredient (16 base
   bits plus regional allergens, held in 32). A dish
   is then one integer; "safe for this diner" is `dish_mask & diner_mask == 0`.
2. **A parser never guesses.** Each parser either explains every token of its
   input or reports `escalate`. There is no confidence score to tune.
3. **A model is a pure function with a closed output vocabulary.** Two
   single-shot calls exist (menu line → ingredient ids; request text → filter
   JSON). No tools, no loops, no memory. Output is validated against the
   ontology; anything outside the vocabulary is dropped.
4. **Ask once.** Model calls are keyed by content hash and stored. The same
   line on 4,000 chain menus costs one call. A replay never calls a model.
5. **Fail closed.** A dish nobody could explain is invisible to every diner
   who has a restriction, and visible to diners who have none.
6. **Facts carry their source.** `declared` (the restaurant's own allergen
   statement) > `parser` (lexicon and gazetteer) > `llm` (inferred) > `unknown`.
   Policy decides which tiers an allergic diner may see (section 7).
7. **Every answer is reproducible.** Same index, same profile, same request ⇒
   same ordered list. Ties break on restaurant id.

## 3. Components

```mermaid
flowchart LR
  subgraph Sources
    S1[schema.org JSON-LD]
    S2[HTML / PDF text]
    S3[POS / partner feeds]
  end
  subgraph Ingest["Ingest (deterministic first)"]
    F[Fetch + per-source extractor] --> H{content hash<br/>seen before?}
    H -- yes --> X[skip]
    H -- no --> P[Menu parser<br/>lexicon + gazetteer + declarations]
    P -- resolved --> W[(dish facts)]
    P -- escalate --> L[LLM extractor<br/>1 call per unique line]
    L --> V[validate against ontology]
    V -- confident --> W
    V -- not confident --> U[unknown: fail closed]
    U --> W
    L -. answers .-> Q[review queue]
    Q -. promoted terms and dishes .-> O
  end
  O[(Ontology:<br/>ingredients, allergens,<br/>dish gazetteer)] --> P
  O --> C[compile: closure → bitmasks]
  C --> W
  W --> I[Serving index<br/>H3 cells · masks · ingredient ids]
  subgraph Query["Query (no model for structured requests)"]
    R[request] --> K{free text?}
    K -- no --> G
    K -- yes --> RP[rule parser]
    RP -- resolved --> G
    RP -- escalate --> LQ[LLM intent parser]
    LQ --> G[geo cells → mask filter → rank]
    I --> G
    TX[card statement lines] --> MR[merchant resolver] --> HP
    RV[reservations] --> HP
    HP[(visit history → profile)] --> G
    G --> A[top-k restaurants + safe dishes]
  end
  S1 & S2 & S3 --> F
```

Code map:

| component | file |
|---|---|
| ontology, closure, bitmasks | `src/dining_kg/ontology/` (`ingredients.txt`, `dishes.txt`) |
| menu parser | `src/dining_kg/parsers/menu.py` |
| request parser | `src/dining_kg/parsers/query.py` |
| card-statement line → restaurant | `src/dining_kg/parsers/merchant.py` |
| opening-hours text → weekly bitmap | `src/dining_kg/parsers/hours.py` |
| live table availability (simulated service) | `src/dining_kg/availability.py` |
| the two model functions, cache, validation | `src/dining_kg/llm.py` |
| ingest stages, fail-closed policy, learning loop | `src/dining_kg/ingest.py` |
| serving index, profile, ranking | `src/dining_kg/recommend.py` |
| synthetic world | `src/dining_kg/synth/` |
| measurements | `src/dining_kg/bench.py` |

## 4. The knowledge graph

```mermaid
flowchart TD
  D[Dish instance<br/>at a restaurant] -- mentions --> I1[ingredient: ghee]
  D -- is the canonical dish --> GD[gazetteer dish: Butter Chicken]
  GD -- core ingredient --> I2[ingredient: cream]
  I1 -- is_a --> B[butter] -- is_a --> DA[dairy] -- carries --> AL([allergen: milk])
  S[pesto] -- made_of --> PN[pine nut] -- is_a --> TN[tree nut] -- carries --> AL2([allergen: tree_nut])
  S -- made_of --> PA[parmesan] -- is_a --> CH[cheese] -- is_a --> DA
  D -- served by --> R[Restaurant] -- located in --> H[H3 cell]
  U[Diner] -- must avoid --> AL
  U -- visited: card transaction or reservation --> R
```

Two layers with very different sizes and lifecycles:

- **Ontology layer** (ingredients, classes, compound sauces, allergens, the
  dish gazetteer, surface forms). Hundreds of nodes in this repository,
  10⁴–10⁵ in production. Lives in version control as reviewed text; every
  change is a diff. This is where the "graph" matters, and it is compiled.
- **Instance layer** (restaurants, dish instances, diners, orders). Hundreds of
  millions of rows. Relational, partitioned by geography. A dish row stores the
  *result* of the graph: `block_mask`, ingredient ids, source tier.

A graph database is not needed on the request path. The only multi-hop
question, "does this dish contain something this diner must avoid, through any
chain of is-a / made-of", is answered at ingest time and stored as 16 bits:
14 allergens (EU-14, a superset of the US nine) plus two diet bits (meat,
other animal product). Vegan, vegetarian and pescatarian are just masks over
those bits.

Allergen law differs by country, so the mask has room for regional allergens
above those 16 bits and the ontology takes regional overlays: Japan and Korea
require buckwheat to be labelled, which the EU list does not contain
(`ontology/ingredients_jp.txt` adds it without touching the base file). A
restaurant's declaration covers only its local regime (`ontology.REGIMES`); an
allergen outside that regime is *unknown* for that restaurant, never "absent".

When the ontology changes, only lines whose resolved ingredients or dish touch
the changed nodes are re-derived (the facts keep ingredient ids, so this is an
indexed lookup, not a re-parse of 450 M lines).

### Production schema (Postgres + PostGIS/H3)

```sql
restaurant(id, name, chain_id, cuisine, price_tier, rating, lat, lon, h3_7 bigint)  -- partition by h3 res-3 parent
menu_line(restaurant_id, line_key bytea, raw text, price numeric, first_seen, last_seen)
line_fact(line_key bytea primary key,            -- one row per unique line text, shared by all restaurants
          ingredients smallint[], block_mask int, source text, unknown bool,
          ontology_version int, parser_version int, model text, prompt_hash bytea)
llm_call(request_hash bytea primary key, model, response jsonb, tokens_in, tokens_out, created)
diner(id, block_mask int, ...)
card_transaction(id, diner_id, descriptor text, amount, ts, resolved_restaurant_id, resolution text)
reservation(id, diner_id, restaurant_id, ts, party_size)
```

`line_fact` is keyed by content, not by restaurant: chains and popular dishes
collapse, and a price change does not touch it.

## 5. Ingest

Stages, cheapest first; a line stops at the first stage that explains it.

1. **Per-source extractor.** Turns a page, feed or PDF into menu lines. JSON-LD
   and partner feeds are read directly. For HTML this is a per-site selector
   config. Writing such a config for a new site is the one place where an
   *agent* is appropriate: it runs once per source, offline, produces a config
   a person can review, and from then on the extractor is plain code. (Designed,
   not built in this repository; the benchmark starts from menu lines.)
2. **Change detection.** `line_key = hash(normalised name + description)`, price
   excluded. Known key ⇒ nothing to do.
3. **Deterministic parser.** Splits name, description and price; reads a
   "Contains: …" declaration if present; matches description fragments against
   the lexicon (longest match, plural folding, edit-distance-1 repair for words
   of six letters or more); looks the dish name up in the gazetteer.
   - `contains` = closure of ingredients written on the line, plus declaration
   - `may contain` = closure of the canonical dish's core ingredients (the dish
     is Pad Thai, so peanut and fish sauce are assumed even if not printed)
   - Resolved only if **every** fragment is explained **and** the dish is known
     (or the restaurant declared its allergens). Otherwise `escalate`.
4. **LLM extractor.** One call per unique escalated line: name, description and
   the fragments the parser could not explain go in; ingredient ids from the
   closed vocabulary, allergens, a term → ingredient mapping and a `confident`
   flag come out. The answer is OR-ed with what the parser already established:
   a model can add an allergen, never remove one.
5. **Fail closed.** No confident answer ⇒ `unknown`, all restriction bits set.
6. **Learning loop.** Stored answers are mined: a surface form that several
   lines map to the same ingredient, with no disagreement, becomes a lexicon
   entry; a dish name seen on several lines becomes a gazetteer entry whose
   core is the union of the answers. After review they are ordinary ontology
   rows, and the next occurrence is handled by the parser. Model spend
   therefore falls over time. This step is the second offline "agent-like"
   role: an ontology curator proposing diffs for a person to accept.

### How the model stage is called

- **One line, or twenty.** A line whose dish the parser knows (the recipe
  comes from the gazetteer) or that prints an ingredient list is a reading
  job: such lines go 20 per call, which costs a third as much and loses
  nothing. A line whose recipe the model must supply goes alone, because
  batching doubled missed allergens there (results §9). The parser decides,
  so the routing is deterministic.
- **Answers are stored per line, not per request.** The instruction contains
  the ingredient vocabulary, so the request text changes whenever the
  vocabulary grows. A stored answer is reused across vocabulary versions
  unless the new version could improve it (not confident, unmapped term, or a
  removed id); its `allergens` list never depends on the vocabulary.

## 6. Query

```mermaid
sequenceDiagram
  participant App
  participant API
  participant Rules as Rule parser
  participant LLM as LLM intent parser
  participant Idx as Serving index
  participant Avail as Reservation platform (live)
  App->>API: lat, lon, diner id, filters or free text
  alt structured filters (chips in the app)
    API->>Idx: request
  else free text
    API->>Rules: text
    alt every word explained
      Rules->>API: intent
    else
      Rules->>LLM: whole text
      LLM->>API: intent JSON (validated, cached by text)
    end
    API->>Idx: request
  end
  Note over Idx: 1. H3 disk around the point → candidate restaurants<br/>2. exact distance, cuisine, price, open-at-that-time filters<br/>3. dish_mask & (diner_mask | request_mask) == 0<br/>4. score = cuisine affinity + repeat visits + rating + distance + price fit
  loop best-ranked first, until k are found
    Idx->>Avail: free table near that time for this party?
    Avail->>Idx: offered slots, or none
  end
  Idx->>App: top-k restaurants, each with its best safe dishes and bookable times
```

- **History is visits, not dishes.** A card issuer sees a statement line
  (merchant descriptor, amount, time) and, through its reservation platform, a
  booking. Neither says what was eaten. So the profile is built at restaurant
  level, and dish-level taste is not modelled.
- **Merchant resolution** turns `TST* GOLDEN TABLE TRATTO NEW YORK NY` into a
  restaurant id with code: strip the processor prefix, store number, city and
  state; match the (possibly truncated, possibly vowel-squeezed) name as a
  prefix among restaurants of that city. One hit ⇒ that restaurant. Several
  hits of one chain ⇒ the chain (cuisine and price tier are the same; the
  nearest branch is taken). An aggregator line that names no merchant ⇒ not
  used. Several unrelated hits ⇒ the name decides nothing, and the line is
  settled only by other evidence that cannot be wrong: a booking by the same
  diner for that day and hour, a bill smaller than the cheapest dish of every
  other candidate, or all candidates serving the same cuisine (then the visit
  counts for the cuisine and for no restaurant). "The diner's regular place"
  and "the nearest one" exist as optional rules; they are wrong in 3–10 % of
  cases and are off by default.
- **Profile** is counting, not learning: cuisine frequencies, most common price
  tier, and how often each restaurant was visited. It can be explained to the
  diner line by line.
- **Dishes shown** for a restaurant are its safe dishes ordered by evidence
  (declared, then parser, then model) — not by taste, which is unknown.
- **Opening hours** are a fact in the graph. The printed text ("Mon-Thu
  11:30am-10pm; Sun closed", OpenStreetMap style, split service, past
  midnight) is parsed by code into 7 × 48 bits, one per half-hour of the week;
  "open on Friday at 19:30" is a single bit test. Text the parser does not
  fully understand ("Dinner nightly from 5") goes to the hours model once.
  Its answer is a timetable that may have gaps (a day is closed, unknown, or
  a list of periods with an opening or closing time possibly missing), and
  code turns it into two weeks of bits: *stated open* and *possible*. A slot
  in neither is stated closed. A request that names a time returns the
  restaurants stated open first; those merely possible follow, marked
  `hours: "unconfirmed"`; those stated closed are left out. With no model
  answer every slot of such a restaurant is merely possible.
- **Table availability is not a fact in the graph.** It changes with every
  booking, so it is a live lookup against the reservation platform. To keep
  that cheap it is asked only after ranking, for the best candidates in order,
  until k restaurants with a free table within ±1 hour are found. A restaurant
  that is not on the platform is returned as "open, walk-in" unless the diner
  asked for bookable places only. Date, time and party size arrive as
  structured fields from pickers in the app, never from free text.
- **A restaurant qualifies** only if it has at least three dishes that pass
  the mask, so a diner is never sent somewhere with a single safe side dish.
- **The diner's stored restrictions always apply**; a request can add
  restrictions, never remove them.
- **Text requests.** A missed restriction in a request is the dangerous error
  on this path. The rule parser's contract (resolved means every word was
  explained) keeps it from silently dropping "my son can't have sesame": it
  does not understand the sentence, so it escalates.

## 7. Trust tiers and the allergy policy

The benchmark shows why tiers are needed: when a menu line leaves an
ingredient out, no reader, human or model, can know this kitchen's recipe.
Models read what is written almost perfectly and still miss allergens that
are simply not on the page (see results).

Measured against the official allergen tables of 23 chains in three
languages, this applies to code as much as to models: from a dish name alone
five models miss a declared allergen on 42–72 % of items, and the parser's
own recipe book on 77 % of the chain items it resolves. What matters is not
*who* derived the fact but *from what*.

| source of the dish fact | may be shown to a diner with an allergy? |
|---|---|
| `declared` (restaurant's own allergen statement) | yes |
| printed ingredient list, read by the parser or a model | yes, with "confirm with the restaurant" wording |
| inferred from the dish name (parser gazetteer or model) | **no.** Used for diet filters, ranking and diners with no allergy |
| `unknown` | no |

In code: every `DishFact` carries `source` (who produced it: `declared`,
`parser`, `llm`, `unknown`) and `evidence` (from what: `declared`, `listed`,
`inferred`, `unknown`). `listed` means the line prints an explicit ingredient
list ("Ingredients: …"); a menu blurb or a known dish name is `inferred`.
`Index.recommend` applies the table when the diner has an allergy
(`Request.strict`, on by default). Three details matter:

- **An allergy is not a diet.** A vegetarian avoids fish without being
  allergic to it; profiles and requests carry the allergy part separately, and
  only that part triggers the evidence rule. Diet filters keep using inferred
  facts.
- **A declaration vouches for its own country's list only.** A US declaration
  says nothing about mustard, a European one nothing about buckwheat. Those
  bits are added to the dish's block mask at ingest (`Ingestor(regime_of=…)`),
  so the dish is hidden from a diner allergic to them: unknown, not absent.
- **Learning does not raise the tier.** A dish promoted from model answers
  makes the parser resolve the line, but the fact stays `inferred`.

- **Never an empty answer.** When strict mode leaves fewer than `k`
  restaurants, the list is filled with restaurants that fit by everything else
  and look suitable by inferred facts, marked `ask_restaurant` and carrying no
  dish: the system recommends the place without vouching for any plate.
- **Diets can opt into the same rule** (`Request.strict_diets`): only a
  printed ingredient list says there is no meat, since a declaration covers
  allergens only. Off by default.

The request path returns what was understood (`recommend.applied_filters`):
allergens and diet with their origin (profile, rules or model), budget,
radius, time, and which evidence rule applies, so that a restriction a model
dropped from the text is visible to the diner.

Strict mode is the default for allergens. The lasting fix is data, not a
better model: collect allergen declarations (many jurisdictions require them),
and let the model do what it is reliable at — mapping wording to ontology ids.

## 8. Where AI is, and is not

| role | kind | frequency | built here |
|---|---|---|---|
| menu line → ingredients | single LLM call, closed vocabulary, cached | once per unique unexplained line | yes |
| request text → filters | single LLM call, closed vocabulary, cached | only free-text requests the rules cannot explain | yes |
| new menu source → extractor config | offline agent, output reviewed | once per source | design only |
| ontology curator (promote terms and dishes) | offline, proposes diffs | batch | mechanical version built (`Ingestor.promote`) |
| opening hours in prose → timetable with gaps | single LLM call, fixed schema, cached | once per distinct text the parser refuses (12 % of restaurants) | yes |
| card-statement line → restaurant | **no model** | every transaction | yes |
| opening hours in a regular format, table availability | **no model** | every timed request | yes |
| ranking, filtering, geo, profile | **no model** | every request | yes |

No embedding search is used: preferences are counts over cuisines, price tiers
and visited restaurants, so scoring is exact arithmetic rather than nearest
neighbours in a learned space. Embeddings would be a reasonable later addition
for cold-start "more like this", outside the safety path.

## 9. Determinism and versioning

- Every `line_fact` records `ontology_version`, `parser_version`, and, for
  model-derived facts, `model` and `prompt_hash`. A fact can always be traced
  to the exact inputs that produced it.
- Model calls are made at temperature 0 (or the model's lowest reasoning
  setting) and stored; determinism does not depend on the model repeating
  itself, because it is never asked twice.
- Changing the model or the prompt creates new keys; old facts stay until
  re-derived, and the two can be diffed before switching.

## 10. Sizing for 15 M restaurants

- **Fact storage.** 450 M menu lines × ~120 bytes ≈ 55 GB raw; unique
  `line_fact` rows are a fraction of that (55 % unique in the synthetic world,
  which has 25 % chain restaurants; real ratios need measuring).
- **Serving index.** Per dish: mask 2 B, price 4 B, id 8 B, up to 14
  ingredient ids 28 B ≈ 42 B ⇒ ≈ 19 GB for 450 M dishes. Shard by H3 res-3
  region (a request touches one or two regions), or keep a per-restaurant
  histogram of distinct masks in memory (≈ 1 GB) for the filter and load dish
  rows only for the few hundred candidates.
- **Query compute.** One request touches a few hundred restaurants and ≈ 10⁴
  dishes: milliseconds on one core (measured). Two small replicas cover the
  load with headroom; no GPU, no vector store, no cache tier.
- **Ingest compute.** The parser handles ≈ 30,000 lines per second per core
  in Python (measured), so the full 450 M corpus is ≈ 4 core-hours, and a daily
  delta is minutes. Model cost is the only real variable and is computed from
  measured rates in the results.

## 11. Limits of this repository

- The synthetic world is generated from the same ontology the parser reads.
  Held-out surface forms, held-out dishes, typos and omitted ingredients keep
  the parser from being trivially perfect, but for *known* dishes the
  gazetteer recipe equals the ground truth by construction. Real kitchens
  vary; that is why real menus are measured separately and why tiers exist.
- Per-source extraction (HTML/PDF → lines) is not built.
- Availability is a simulated service (a pure function of restaurant, day,
  slot and party size). The real one is the reservation platform's API, with
  its own latency and rate limits; the rank-then-check loop is what bounds
  the number of calls. Holiday and seasonal hours are not modelled.
- Statement descriptors are simulated from documented patterns (processor
  prefixes, 22-character truncation, store numbers, aggregators); real ones
  are messier and need a merchant-id join where the network provides one.
- The lexicon is English. Japanese and German were measured with the model
  doing all the reading (the parser resolves 0 % and 7 %); per-language
  lexicons would have to grow from promoted model answers. Regional allergen
  regimes exist as data (`ontology.REGIMES`, a Japanese overlay with
  buckwheat) and are applied to declarations at ingest; restaurants carry no
  country field yet (one regime per ingest run), and Japanese word
  segmentation is not handled by the parser.
- Cross-contamination ("may contain traces"), substitutions and kitchen
  practices are out of scope.
- Commercial rules (partner offers, programme priority, popularity caps) are
  not modelled; they are extra terms in the score.
- The serving index is in-process NumPy; the Postgres schema above is the
  intended production form and is not exercised here.
