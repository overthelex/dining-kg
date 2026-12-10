# Synthetic data

`dining-kg generate` builds a seeded world with ground truth. Same arguments ⇒
identical files on any machine (checked: macOS arm64 and Linux x86-64 produced
the same 1,440,946 lines).

## What is generated

| file | rows (default) | content |
|---|---|---|
| `restaurant.parquet` | 50,000 | 25 US metros weighted by size, Gaussian scatter; cuisine, price tier, rating, menu format; 25 % belong to 312 chains that share one menu |
| `menu_line.parquet` | 1,440,946 | **the only menu input the system sees**: one text line per dish |
| `truth_dish.parquet` | 1,440,946 | ground truth: canonical dish, full ingredient list, 16-bit mask, difficulty tags |
| `user.parquet` | 20,000 | home location; 35 % have 1–3 allergies (weighted by real-world prevalence order); 12 % follow a diet |
| `order.parquet` | ≈ 595,000 | 30 orders per user drawn from a hidden taste (3 favourite cuisines, 10 favourite ingredients, a price tier), never violating the user's restrictions; first 20 are history, the rest are held out |
| `request.parquet` | 20,000 | 70 % structured (what an app with filter chips sends), 30 % free text with ground-truth intent |
| `menu_delta.parquet` | ≈ 3,700 | day-2 changes on 3 % of restaurants: reprice 60 %, add 20 %, remove 10 %, reword 10 % |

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

`seeds/real_menus/` holds 22 current menus (571 items) of restaurants that take
reservations through Resy, American Express's dining platform. Menus were
fetched from each restaurant's **own** website; Resy itself publishes no menus,
only a profile (cuisine, price tier, rating, review count, neighbourhood),
recorded in `seeds/resy_profiles.json`. Real menus have no ground truth; they
are used to measure how far the synthetic world is from reality (parser
coverage) and how much models agree with each other.

## Known gaps between this world and reality

- Vocabulary is ≈ 220 ingredients and ≈ 150 dishes; real menus are far wider,
  so real parser coverage starts much lower (measured in results).
- For known dishes the gazetteer recipe equals the truth; real kitchens vary.
- Restaurants' allergen declarations are assumed complete and correct.
- Unique-line ratio depends on the chain share, which is a guess.
