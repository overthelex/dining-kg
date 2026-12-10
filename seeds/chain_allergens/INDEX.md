# Chain allergen ground truth

Menu item -> declared allergens, taken from the allergen tables each chain publishes on its own website (or the PDF/CDN/menu-matrix link its own site points to). Fetched 2026-12-10 with a plain HTTP client. Nothing was filled from memory: every item and mark comes from the fetched document; rows that could not be read reliably were dropped.

15 chains, 1795 items. Only LEON (74) and PizzaExpress (69) have a non-empty `description` (ingredient statements printed by the chain).

Allergen ids: milk, egg, peanut, tree_nut, soy, gluten, fish, crustacean, mollusc, sesame, celery, mustard, lupin, sulfite. An id that is not in a file's `covered` list is unknown for that chain, not absent. Each file's `legend` says how the source marks "contains" and "may contain" and how columns were mapped.

| Chain (file) | Country | Items | Covered allergens | Source URL | Document date | Spot-check |
|---|---|---|---|---|---|---|
| Bahama Breeze (`bahama-breeze.json`) | US | 85 | milk, egg, peanut, tree_nut, soy, gluten, fish, crustacean, mollusc, sesame | https://media.bahamabreeze.com/images/site/pdf/Bahama_Breeze_Allergen_Guide.pdf | Printed information is valid: May 4, 2026 | 5/5 match word-position dump (Crispy Conch Fritters, Spicy Habanero BBQ, Beef Empanadas, Coconut Shrimp, Crab and Three Cheese Dip). 0 rows dropped. |
| Benihana (`benihana.json`) | US | 98 | milk, egg, peanut, tree_nut, soy, gluten, fish, crustacean, mollusc, sesame | https://www.benihana.com/wp-content/uploads/2026/06/Benihana-Allergy-Guide.pdf | (none printed) | 5/5 match raw text / word positions (Tokyo Wings x3, Seaweed Salad, Miso Soup). Cells come from the PDF ruling-line grid. 0 rows dropped. |
| Franco Manca (`franco-manca.json`) | UK | 122 | milk, egg, peanut, tree_nut, soy, gluten, fish, crustacean, mollusc, sesame, celery, mustard, lupin, sulfite | https://www.francomanca.co.uk/wp-content/uploads/2026/11/FM-ALLERGEN-LIST-NOVEMBER-2026-v1.pdf | NOVEMBER 2026 V1 | 5/5 match word-position dump (ROCKET SIDE SALAD, MEAT 306, MEAT 328, KIDS MARGHERITA, GARLIC DIP). Grid cells; header row checked on every table. 7 rows dropped (cells with text but no tick; all in ingredient sections that are not included anyway). |
| Greggs (`greggs.json`) | UK | 150 | milk, egg, peanut, tree_nut, soy, gluten, fish, crustacean, mollusc, sesame, celery, mustard, lupin, sulfite | https://a.storyblok.com/f/94904/x/c38f77c7c1/allergen-guide.pdf | Version 15 27.10.26 | 5/5 match word-position dump (Sausage Roll, Scotch Pie, Margherita Pizza, Corned Beef Bake, Bacon & Cheese Wrap). Rotated header labels rebuilt per page and all 20 verified; marks assigned by x-position (tolerance 6 pt). 5 rows dropped (4 "GF" rows with a "Y" in the last column slightly off-centre, 1 two-line name) plus 2 names next to an unattached mark row. |
| LEON (`leon.json`) | UK | 74 | milk, egg, peanut, tree_nut, soy, gluten, fish, crustacean, mollusc, sesame, celery, mustard, lupin, sulfite | https://leon.co/menu/all-day | (none printed) | 5/5 consistent; allergens are an explicit tag list per dish in the page data (no table). |
| LongHorn Steakhouse (`longhorn-steakhouse.json`) | US | 108 | milk, egg, peanut, tree_nut, soy, gluten, fish, crustacean, mollusc, sesame | https://media.longhornsteakhouse.com/en_us/pdf/nutrition_allergen_guide.pdf | VALID AS OF 11/24/26 | 5/5 match word-position dump (LongHorn Salmon, Lemon Garlic Chicken, Flo's Filet, Fresh Steamed Broccoli, Redrock Grilled Shrimp). Multi-line names are grouped by vertical gap. 0 rows dropped. |
| Olive Garden (`olive-garden.json`) | US | 111 | milk, egg, peanut, tree_nut, soy, gluten, fish, crustacean, mollusc, sesame, sulfite | https://media.olivegarden.com/en_us/pdf/allergen_guide.pdf | US_112326 (footer code) | 5/5 match word-position dump (Calamari, Shrimp Fritto Misto, Chicken Tortelloni Alfredo, Italian Grilled Chicken Sandwich, Sautéed Shrimp). Layout is name line + mark line below; a mark line that falls on the next page is attached to the last name of the previous page (checked on Alfredo Sauce). 0 rows dropped. |
| P.F. Chang's (`pf-changs.json`) | US | 150 | milk, egg, peanut, tree_nut, soy, gluten, fish, crustacean, sesame, sulfite | https://www.pfchangs.com/docs/default-source/pdf/pfc-national-menu-allergens-holiday-2026.pdf | Revised October, 2026 | 5/5 rows match the `pdftotext -layout` row (Pork Dumplings Steamed, Egg Drop Soup, Key Lime Pie, Kung Pao Dragon Roll, Thai Peanut Salad). Marks assigned by x-position to header words (exact match, tolerance 4 pt); rows with any unassignable mark are dropped (1 dropped: a heading). |
| PizzaExpress (`pizza-express.json`) | UK | 150 | milk, egg, peanut, tree_nut, soy, gluten, fish, crustacean, mollusc, sesame, celery, mustard, lupin, sulfite | https://content-cdn.pizzaexpress.com/files/lj3txstz/production/13fc56df1fc780f7aa0a4d6bfc65c855bf8377e5.pdf | November 2026 V1 | 5/5 match word-position dump / grid (Dough Sticks, Mac & Cheese, Halloumi Bites, Calamari, Large Mixed Salad). Cells come from the PDF ruling-line grid; header letters verified on every page used. 3 rows dropped (two "cannot guarantee" rows, one drink). |
| Seasons 52 (`seasons-52.json`) | US | 81 | milk, egg, peanut, tree_nut, soy, gluten, fish, crustacean, mollusc, sesame | https://media.seasons52.com/images/site/ext/nutrition/Seasons52_Allergen_Guide.pdf | Valid: December 8, 2026 | 5/5 match word-position dump (Roasted Meatballs with Polenta, Field Greens, Wood-Grilled Kona-Crusted Lamb Loin, Loaded Potato Skillet, Peanut Butter Torte). 0 rows dropped. |
| TGI Fridays (`tgi-fridays.json`) | US | 149 | milk, egg, peanut, tree_nut, soy, gluten, fish, crustacean, sesame | https://tgifridays.com/wp-content/uploads/2026/02/TGI-Fridays-SYSTEM-ANI-Document-Q1-2026-Rollout-post-02.17.2027v1.pdf | NUTRITION AND ALLERGEN INFORMATION as of 02.17.2026v1 | 5/5 match word-position dump (Loaded Potato Skins, Al Pastor, Frank's RedHot Buffalo, Dragon-Glaze, Pan-Seared Pot Stickers). 1 row dropped (Whiskey-Glazed Burger: stray "X" in the row). |
| Wagamama (`wagamama.json`) | UK | 150 | milk, egg, peanut, tree_nut, soy, gluten, fish, crustacean, mollusc, sesame, celery, mustard, lupin, sulfite | https://menus.tenkites.com/wagamamauk/wagamamainternalallergymatrix | allergen information and dietary guide for november main menu | 18 november 2026 | 5/5 consistent; HTML source carries one explicit cell per allergen per dish (data-label-name + LabelValueYes/May/No), so there is no column alignment to get wrong. |
| Wahaca (`wahaca.json`) | UK | 103 | milk, egg, peanut, tree_nut, soy, gluten, fish, crustacean, mollusc, sesame, celery, mustard, lupin, sulfite | https://www.wahaca.co.uk/wp-content/uploads/2026/05/FOH-allergy-guides-Summer-menu-2026-V2-Spring-specials.pdf | WAH.SUM2026.V2 | 5/5 match word-position dump (Baja fish, Yellowfin tuna tostadas, Grilled chicken burrito, Crispy cauliflower bites, Guacamole). Grid cells; on two tables the rotated header letters were not extracted, the same 21-column grid was confirmed by x-positions. 0 rows dropped. |
| YO! Sushi (`yo-sushi.json`) | UK | 114 | milk, egg, peanut, tree_nut, soy, gluten, fish, crustacean, mollusc, sesame, celery, mustard, lupin, sulfite | https://menus.tenkites.com/yosushi/allergenpageyosushi | (none printed) | 5/5 consistent; same TenKites HTML structure as Wagamama (explicit per-cell labels). |
| Zizzi (`zizzi.json`) | UK | 150 | milk, egg, peanut, tree_nut, soy, gluten, fish, crustacean, mollusc, sesame, celery, mustard, lupin, sulfite | https://cdn.sanity.io/files/ysupxjc9/production/835d1021ad4328bf269ad7302c407e4281c2e64d.pdf/ZIZZI-UK-ALLERGEN-GUIDE_AUTUMN_SEP2026-V3-Bomboloni-Update-XMAS.pdf | 15.09.26 ZIZZI UK ALLERGEN GUIDE - AUTUMN 2026 - V3 | 5/5 match word-position dump / raw text (Mozzarella Arancini, Garlic Bread, Six Layer Lasagne, Primavera, Pollo Fritti). Grid cells; header row checked on every table. 0 rows dropped. |

## Notes for use

- US tables have no "may contain" marks except Benihana (fryer column, CC). Darden guides (Olive Garden, LongHorn, Bahama Breeze) flag fried/grilled items as a cross-contact risk for all allergens; that flag is kept in `raw` only.
- TGI Fridays: many fried items carry the same broad set (Egg, Fish, Milk, Sesame, Shellfish, Soy, Wheat). Recorded as printed; the PDF does not explain it (probably shared fryer). Consider this when scoring.
- Benihana: some rows look incomplete in the source itself (e.g. "Cheese Burger & Fries" has only the fryer mark). Recorded as printed. `O - <component>` (removable) is recorded as contains.
- P.F. Chang's and TGI Fridays have one combined "Shellfish" column: mapped to crustacean only, mollusc is not covered.
- Wahaca: asterisked (shared-fryer) dishes get may_contain = gluten, fish, milk, mustard, soy, sulfite, the list the guide prints for its fryers. Black and pink dots are both recorded as contains.
- Greggs: gluten is split into six cereal columns in the source; collapsed into one id.
- LEON `source_url` lists four menu pages; items come from the data embedded in those pages.
- PizzaExpress descriptions come from the chain's separate Ingredients List PDF (`description_source_url`), joined by exact dish name.
- For chains with more than 150 food rows (P.F. Chang's, PizzaExpress, Greggs, Wagamama, TGI Fridays, Zizzi) a seeded spread across categories was taken.
- A few names are sub-rows that only make sense with their category (e.g. Wagamama gyoza "chicken", Bahama Breeze cheese options, TGI Fridays wing sauces).

## Tried and skipped

| Chain | Reason |
|---|---|
| Chipotle | Allergen table is loaded by script from an API that needs a subscription key; not a plain fetch. |
| Five Guys, Shake Shack, Panda Express, Panera, IHOP, CAVA, Honest Burgers, Culver's, Texas Roadhouse, Red Robin, Cracker Barrel, Qdoba, Jersey Mike's, Denny's, Applebee's, Blaze Pizza, Potbelly, Jason's Deli, Raising Cane's, Bob Evans, Bojangles, Portillo's | HTTP 403 / bot wall on plain fetch. |
| Red Lobster | Redirects to a bot-validation page. |
| Bonefish Grill, Outback | HTTP 451. |
| The Cheesecake Factory | Published PDF is nutrition only, no allergen columns. |
| Sweetgreen | Nutrition page needs a location selection handled by script; no static table. |
| Chili's, Taco Bell (UK site), Noodles & Company, Ruby Tuesday | Site hands off to a third-party interactive tool (Nutritionix / MyMenu / widget), not a table on the chain's site. |
| Dishoom | Allergen page redirects to a third-party app. |
| Pret A Manger | Allergen page is rendered by script; no data in the fetched HTML. |
| Nando's (UK) | Menu page has no allergen data; allergen page returned 404. |
| Itsu | No allergen table found on fetched pages (404 on the allergen URL tried). |
| Moe's Southwest Grill, Buffalo Wild Wings, Pho (UK) | Allergen PDF fetched, but the marks are drawn icons with no text layer, so columns cannot be read reliably. |
| Bibibop | Table is small and ingredient-level, with a combined "Fish / Shellfish" column. |
| El Pollo Loco | Fetched PDF is a dense nutrition sheet; allergen part not reliably readable. |
| Yard House | PDF fetched; not parsed (three other Darden guides already included). |
| MOD Pizza, Jimmy John's, Freddy's, Pieology, ASK Italian, Prezzo, Rosa's Thai, Côte, Tortilla, Wetherspoon and others probed | No static allergen table or PDF link found in the fetched page (script-rendered or not located); not pursued. |
