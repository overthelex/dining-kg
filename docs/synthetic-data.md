# Synthetic data

`dining-kg generate` builds a seeded world with ground truth. Same arguments ⇒
identical files on any machine (checked on macOS arm64 and Linux x86-64).

## What is generated

Default world (`dining-kg generate`): 50,000 restaurants scattered around 25 US
metros. Published numbers use the real-geography world
(`dining-kg generate --places data/real/places.parquet`): every real eating
place of 12 US metros.

| file | rows (real-geography world) | content |
|---|---|---|
| `restaurant.parquet` | 106,279 | location, cuisine, price tier, rating, menu format, opening hours as printed text, whether it takes bookings through the platform |
| `menu_line.parquet` | 3,092,064 | **the only menu input the system sees**: one text line per dish |
| `truth_dish.parquet` | 3,092,064 | ground truth: canonical dish, full ingredient list, restriction mask, difficulty tags |
| `truth_hours.parquet` | 106,279 | ground truth week: 7 × 48 half-hour bits |
| `user.parquet` | 20,000 | home location near real restaurants; 35 % have 1–3 allergies; 12 % follow a diet |
| `transaction.parquet` | 564,986 | card-statement lines: descriptor, amount, day, hour. **No restaurant id.** |
| `reservation.parquet` | 149,172 | bookings through the platform: restaurant, day, hour, party size |
| `truth_visit.parquet` | 594,730 | which restaurant each visit really was; the last third of each diner's visits is held out |
| `request.parquet` | 20,000 | 70 % structured, 30 % free text with ground-truth intent; 60 % carry a date, time and party size |
| `menu_delta.parquet` | 7,962 | day-2 changes on 3 % of restaurants: reprice 60 %, add 20 %, remove 10 %, reword 10 % |

### Real geography

`scripts/fetch_overture_places.py` extracts eating places from Overture Maps
(release 2026-11-18.0, CDLA-Permissive-2.0) for New York, Chicago, Los Angeles,
Philadelphia, Miami, Austin, San Francisco, Washington, Nashville, New Orleans,
Honolulu and Charleston: 106,279 places with real coordinates, names and
categories. From it the world takes:

- **location and density** (a request in Manhattan sees thousands of candidates,
  one in Charleston a few hundred);
- **names**, which make statement-line resolution realistically ambiguous;
- **chains**: a name that occurs four or more times is a chain and shares one
  menu (1,321 chains);
- **cuisine**, mapped from the Overture category by keyword to the 11 cuisines
  of the ontology (a plain "restaurant" gets a weighted random one).

Menus, ratings, price tiers and hours remain synthetic. They are **not** the
menus of those real businesses, and `data/` is not committed.

### History: visits, not dishes

A card issuer knows where someone paid and booked, not what they ate. Each
diner makes 30 visits drawn from a hidden taste (3 favourite cuisines, a price
tier, 3 regular places). A visit appears as:

- a **card-statement line** (95 % of visits): processor prefix (`TST*`, `SQ *`,
  …), the name cut to 22 characters, sometimes with vowels squeezed out or a
  store number, then city and state. 4 % are delivery-aggregator lines that do
  not name the restaurant at all, 6 % name it after an aggregator prefix
  without a city;
- a **reservation** (25 % of visits), which carries the restaurant id.

### Opening hours and tables

Hours are printed in the styles restaurants use: `Mon-Thu 11:30am-10pm; Fri-Sat
11:30am-11pm; Sun closed`, OpenStreetMap style (`Mo-Fr 11:00-22:00`), split
service, closing after midnight, `Open 24 hours`; 12 % are free prose the
parser is meant to refuse ("Dinner nightly from 5"). A separate set of 400
prose texts with their true week (`synth/hours_prose.py`: complete, partial
and vague wordings) measures the hours model. Platform membership rises
with price tier (10 % of the cheapest, 85 % of the most expensive). Table
availability is a simulated live service: a pure function of restaurant, day,
half-hour and party size, busiest at 18:30–21:00, on weekends and at
highly rated places.

### Restaurants that print ingredient lists

`dining-kg generate --ingredient-lists 0.15` makes that share of restaurants
(a chain counts once) print the full ingredient list of every dish:
`Pad Thai — Ingredients: rice noodles, shrimp, egg, peanut, fish sauce  $16`.
The choice is a hash of the restaurant, and the wording uses its own random
stream, so every other restaurant, diner and request is identical to the world
without the option. The default is 0; the real share is not known.

## Menu lines

Each restaurant uses one format:

| format | share | example |
|---|---|---|
| `jsonld` | 25 % | `{"@type":"MenuItem","name":"Tiramisu","description":"mascarpone, espresso","offers":{"price":"10.00"}}` |
| `dash` | 30 % | `Pad Thai — rice noodles, shrimp, egg  $16` |
| `prose` | 20 % | `Okonomiyaki. Braised cabbage with pork, flour, fried egg and mayo. 14` |
| `name_only` | 10 % | `Caesar Salad ........ 13.50` |
| `declared` | 15 % | `Fattoush — lettuce, tomato (Contains: Wheat)  $11` |

Difficulty is injected on purpose, and the parser has no access to how:

- **Omitted ingredients.** Each core ingredient is left out of the description
  with probability 0.25 (always, for name-only menus). The dish still contains
  it. This is the main real-world hazard.
- **Held-out dishes.** 49 real dishes (`synth/longtail.txt`) are absent from
  the parser's gazetteer; 18 % of dish picks come from them.
- **Held-out surface forms.** 90 terms (guanciale, gambas, nam pla, za'atar…)
  absent from the lexicon.
- **Typos.** Drop, swap or substitute one letter.
- **Name decorations.** "Chef's …", "House …", aliases.

`synth/longtail.txt` is read by the generator only. The parser reads
`ontology/` only. That separation is what makes the escalation rate and the
model comparison meaningful.

## Free-text requests

Built from independent slots (cuisine, allergen, diet, budget, distance, wanted
ingredient, ordering). Each slot has easy phrasings ("no nuts", "under $30",
"within 2 miles") and hard ones (third person, negation traps, number words,
venue types): "my son can't have sesame", "I love peanuts but my husband is
allergic to shellfish", "thirty bucks a head tops", "a trattoria".
150 further requests are template requests rewritten by gpt-5.4 into casual
chat language with the constraints kept (`bench_sets/query_eval.jsonl`).

## Real data

| set | size | ground truth | where |
|---|---|---|---|
| menus of restaurants bookable through Resy | 22 restaurants, 571 items | none | `seeds/real_menus/` |
| Resy profiles of those restaurants | 21 venues | – | `seeds/resy_profiles.json` |
| official allergen tables of chains (US, UK) | 15 chains, 1,795 items | **the chain's own declaration** | `seeds/chain_allergens/` |
| official allergen tables in Japanese and German | 8 chains, 826 items | the chain's own declaration | `seeds/chain_allergens_intl/` |
| real restaurant locations | 106,279 places | – | built by `scripts/fetch_overture_places.py` |

- Menus were fetched from each restaurant's **own** website. Resy, American
  Express's dining platform, publishes no menus, only a profile (cuisine, price
  tier, rating, review count, neighbourhood).
- Chain allergen tables come from each chain's own site. Each file records
  which allergens the table has a column for (`covered`): an allergen outside
  that list is unknown for the chain, not absent. Seven US chains cover 9–11
  allergens; eight UK chains cover all 14.
- Sites behind a bot wall, a login or a keyed API were skipped, not worked
  around; the skipped list is in each `INDEX.md`.

## Known gaps between this world and reality

- Vocabulary is ≈ 220 ingredients and ≈ 150 dishes; real menus are far wider.
  Measured: the parser resolves 70.7 % of synthetic lines and 0.7 % of real
  menu items.
- For known dishes the gazetteer recipe equals the truth; real kitchens vary.
- Restaurants' allergen declarations are assumed complete and correct.
- Unique-line ratio depends on how much chain menus really repeat.
- Diners' taste is three cuisines and a price tier; real preferences are richer.
- Statement descriptors follow documented patterns but are simulated.
