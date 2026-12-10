# Charts

What the knowledge graph buys, and how the models compare, in pictures. Every
chart is drawn from `results/*.json` by `dining-kg charts` (plain SVG, no
plotting library), so the pictures cannot drift from the numbers. The numbers
themselves, with method and caveats, are in [results.md](results.md) and
[benchmark-tables.md](benchmark-tables.md).

The side-by-side test of the graph against a model that reads the database
directly, with its own charts, is in [ab-test.md](ab-test.md).

## What the graph does

### Most menu lines never reach a model

![Where menu lines are settled](img/kg_parser_share.svg)

The parser settles 70.7 % of 3.09 million lines in 34 microseconds each and
resolves a line only when every word is explained, which is why it has no
missed allergen on the lines it resolves. Only the rest is sent to a model,
once per distinct line.

### A day of menu changes costs a few hundred model calls

![One day of menu changes](img/kg_daily_change.svg)

Of 8,004 lines that changed in one day, most are price changes. 1,463 have new
text and 578 need a model: 0.07 calls per changed line.

### The model's answers teach the parser

![Lines sent to a model before and after learning](img/kg_learning_loop.svg)

Terms and dishes a model explained in one metro are added to the ontology.
In a second metro the share of lines sent to a model falls from 29.9 % to
8.9 %, still with no missed allergen on resolved lines.

![Learning curve on real menus](img/kg_learning_curve.svg)

On real US menus the same loop starts much lower and climbs: after learning
from 800 restaurants the parser knows the dish name on 63 % of held-out lines
and reads 27 % of them in full. Real descriptions are sentences, and that is
what stops the rest (results §10).

### Strict evidence keeps allergens out of the answer

![Dishes that break a restriction](img/kg_e2e_violations.svg)

In strict mode a diner with an allergy sees only dishes with a declaration or
a printed ingredient list: no dish with their allergen in 3,230 shown. The
same graph without that rule shows 43. The 23 diet-only violations disappear
when diets get the strict rule too, at the price of fewer confirmed
restaurants.

![What an allergic diner still gets](img/kg_ingredient_lists.svg)

The price of strictness depends on what restaurants publish. With no printed
ingredient lists 18 % of truly safe dishes stay visible and one request in
five has no confirmed restaurant; when 15 % of restaurants print ingredients
that share falls to zero.

### History improves the list, and new places need their own mode

![Held-out visit in the top 10](img/kg_e2e_hit.svg)

![Never-visited restaurants in the list](img/kg_new_places.svg)

The diner's history roughly doubles the chance that a held-out visit is in
the top 10. For restaurants the diner has never been to, the profile helps
only when known places are left out of the list (55 % against 30 %).

## How the models compare

### Menu lines: reading is solved, recipe knowledge is not

![Missed allergens with intervals](img/models_menu_missed.svg)

When a line leaves ingredients out, every model misses an allergen on 8–21 %
of the lines it answers. Three groups are separate at 2,000 lines; within a
group the intervals overlap.

![Price against missed allergens](img/models_menu_price.svg)

Price does not buy safety: gpt-5.4 sits level with gpt-oss-120b at eleven
times the price, and the cheapest model misses the most.

### Real chain tables: a dish name is not evidence

![Chain allergen tables](img/models_chain_tables.svg)

Against the chains' own allergen tables every model, including the reasoning
one, misses a declared allergen on 61–71 % of items when only the name is
printed, and on 3–7 % when the ingredients are. This is the reason for the
strict rule above.

### Opening hours in prose

![Opening hours read with a wrong slot](img/models_hours.svg)

Two models read all 550 texts without a wrong slot. A wrongly open slot is
the costly mistake (a diner at a closed door); a wrongly closed one only hides
a restaurant.

### Free-text requests

![Requests read exactly](img/models_requests.svg)

The two cheapest models read the whole intent exactly most often. In the
pipeline rules read a request first and a model only sees what the rules
could not (results §3).
