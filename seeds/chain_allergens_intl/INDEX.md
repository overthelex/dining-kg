# Chain allergen ground truth, Japanese and German

Menu item -> declared allergens, taken from the allergen tables that chains publish on their own websites in Japanese (`ja/`) and German (`de/`). It extends the English set in `../chain_allergens/`. Fetched 2026-12-10 with a plain HTTP client (`curl`, User-Agent `Mozilla/5.0 (research-client)`). Nothing was filled from memory: every item name and every mark comes from the fetched document; rows that could not be read reliably were dropped. Item names are kept as printed in the original script. `name_en` is only a reading aid (the chain's own English where the document prints one, otherwise a plain gloss written for this set) and must not be used as ground truth.

8 chains, 826 items: Japanese 4 chains / 440 items, German 4 chains / 386 items. A non-empty `description` exists only for L'Osteria (83, component list of the dish) and BackWerk (41, product description printed on the page): 124 items, all German.

Allergen ids: milk, egg, peanut, tree_nut, soy, gluten, fish, crustacean, mollusc, sesame, celery, mustard, lupin, sulfite, plus the regional id buckwheat (Japanese files only). An id that is not in a file's `covered` list is unknown for that chain, not absent. Marked columns that have no id (beef, pork, chicken, gelatin, orange, kiwi, banana, peach, apple, yam, garlic, alcohol ...) are in each item's `other`; when such a column carries only a shared-line / shared-equipment mark the entry reads `<gloss> (may contain)`.

| Chain (file) | Country | Language | Items | Covered ids | Source URL | Document date | Spot-check |
|---|---|---|---|---|---|---|---|
| CoCo Ichibanya (`ja/coco-ichibanya.json`) | JP | ja | 119 | milk, egg, peanut, tree_nut, soy, gluten, fish, crustacean, mollusc, sesame, buckwheat | https://www.ichibanya.co.jp/menu/pdf/allergy.pdf | 2026年12月1日 現在 | All rows: every row has exactly 28 filled cells, and the 28 cells of each of the 140 single-line rows are identical, in order, to the same row in `pdftotext -layout` (independent extraction). 5/5 printed and compared (プチエビフライカレー, ソーセージ(4本)カレー, 【トッピング】ハンバーグ, 単品ポテト, かぼちゃと冬野菜スープカレー). Header order rebuilt from the vertical header glyphs on every page and asserted identical. Dropped: 1 row with 27 cells, 2 rows with unknown (不明) cells, 2 multi-line combo rows, 2 rows without a readable name; drinks left out. |
| MOS Burger (`ja/mos-burger.json`) | JP | ja | 111 | milk, egg, peanut, tree_nut, soy, gluten, fish, crustacean, mollusc, sesame, buckwheat | https://www.mos.jp/menu/pdf/allergy.pdf | 更新日 2026年11月11日 | All rows: 29 filled cells per row; 138/138 rows equal the `pdftotext -layout` row cell-for-cell. 5/5 printed and compared. Row bands come from the ruled lines, so multi-line names stay with their row. Dropped: 1 row with 28 cells; drinks and the MOS Cafe pages left out. |
| Kura Sushi (`ja/kura-sushi.json`) | JP | ja | 110 | milk, egg, peanut, tree_nut, soy, gluten, fish, crustacean, mollusc, sesame, buckwheat | https://www.kurasushi.co.jp/common/pdf/kura_allergen.pdf?20260406 | 2026年12月10日現在 | 5/5 match the raw mark positions (あぶりまぐろ中とろ, なめらかチョコプリン, えび天, 熟成漬けまぐろ, 超熟成とらふぐ（一貫）); the first 13 rows of page 1 were also compared with the rendered page. Sparse grid: marks assigned to the nearest header centre (all marks sit within 1 pt of a 23.4 pt pitch). Internal check: the "該当なし" tick never co-occurs with a mark. 0 rows dropped. |
| Tenya (`ja/tenya.json`) | JP | ja | 100 | milk, egg, peanut, tree_nut, soy, gluten, fish, crustacean, mollusc, sesame, buckwheat | https://www.tenya.jp/product_infomation/upfiles/allergen-shop.pdf?v=1602827 | 更新日 2026年11月12日 | 5/5 match the raw mark positions ((1人前)藪そば(冷), オールスター天ぷらとうどん（冷）, 名古屋コーチンの鶏天とろ玉天丼, 海鮮かき揚げ天丼 (小)うどんセット(温), ゼリー（ぶどう）). Horizontal header words; marks within 1 pt of a 63.4 pt pitch; every row has exactly 5 nutrition numbers. 0 rows dropped. |
| ALEX (`de/alex.json`) | DE | de | 120 | all 14 | https://www.dein-alex.de/fileadmin/user_upload/mabg/alex/_allgemein/ALEX_Speise-Karte_Mobile_2027_RZ.pdf and https://www.dein-alex.de/fileadmin/user_upload/mabg/alex/Allergene_Zusatzstoffe/2026-ALEX_Winter-Suesses.pdf | Stand:01.09.2026 (food card); Stand: 10.12.2026 (desserts card) | 5/5 match the `pdftotext -layout` line (Poké Tuna Bowl, Bienenstich, Kokos, Waffel mit Kirschen & Eis, ALEX Fries Deluxe). No columns: allergens are a text list per row. Page 2 of the food card has a hidden copy of page 1 in its text layer; it was subtracted by coordinates and the remaining rows were compared with the rendered page. |
| dean&david (`de/dean-and-david.json`) | DE (also valid for AT, LU, CH) | de | 110 | all 14 | https://deananddavid.com/wp-content/uploads/2026/09/2026-09-dd-Allergenliste-DE-gueltig-bis-Dezember-2026.pdf | gültig bis Dezember 2026 | 5/5 match tick x-centres and colours (Blueberry Muffin, Banana Walnut Bread, Veggie Buddha Bulgur Bowl, Smashed Avocado Mozarella, Pesto Chicken); two page crops compared with the rendering. Internal check: the Gluten and Nuts tick always agrees with the presence of a cereal / nut code in the next column. 9 rows dropped (8 curries with grey Sesam ticks tied to a note box, 1 toast with stray glyphs). |
| L'Osteria (`de/losteria.json`) | DE | de | 115 | all 14 | https://losteria.net/fileadmin/user_upload/speisekarten/Allergenkarte_DE_Stand_10.2026_de.pdf | Stand: 10.2026 | 5/5 match the `pdftotext -layout` row (Pizza Forza, Pizza Maria Funghi, Pizza Margherita, Burrata Caprese, Antipasti). Internal check: for 83 dishes the summary row equals the union of its component rows in all 15 allergen columns. Dropped: 2 dishes where it does not (Pizza Spinaci e Gorgonzola, Spaghetti Eis - Pistaziencreme), 1 blank row (Piccolo Duetto), 1 topping whose name wraps mid-word. |
| BackWerk (`de/backwerk.json`) | DE | de | 41 | all 14 (free list, see legend) | https://back-werk.de/de/sortiment (71 product pages from the site's sitemap) | (none printed) | 5/5 match the page source (Crunchy Chicken, Rustico Avocado-Hummus, Kaiserbrötchen, Chocolate Muffin, Baguette BBQ Chicken). No table: an explicit "Enthält" list per product. |

## Column alignment: how certain

- Fully certain (every cell filled, counted and cross-checked against a second extraction): CoCo Ichibanya, MOS Burger.
- No alignment involved (text list per item): ALEX, BackWerk.
- Sparse grids assigned by x-position, verified by header centres, a fixed pitch and spot-checks, plus an internal consistency check: Kura Sushi, Tenya, dean&david, L'Osteria. No mark was more than a few points from a column centre; rows with any off-grid mark were dropped. For L'Osteria the dish-vs-components check covers 83 of the 89 dish rows; the 26 topping rows and 6 dishes without component rows rely on the grid alone.
- Less than fully certain, by content rather than by alignment: ALEX. 17 rows print an empty cell and some of them cannot be allergen-free (Burrata Cremosa, The Ultimate Wagyu Burger, Churros Solo, Caesar Salad). They are recorded as printed (`contains: []`, raw says "nothing printed"). Consider excluding empty ALEX rows when scoring, or scoring them separately. The desserts card also has rows that look copied from a broad supplier statement (Apfelstrudel lists Krebstiere and Fische); recorded as printed.

## Notes for use

- Sampling: Kura Sushi (110 of 354 food rows) and Tenya (100 of 226) and dean&david (110 of 142) are a seeded spread across the printed categories (round-robin over categories, seed 20261210). All other chains are complete apart from dropped rows.
- Tenya is repetitive: most rows are set variants of the same tendon bowls (with soba / with udon, hot / cold). It is the main source of buckwheat marks: soba rows contain buckwheat, udon rows carry it as may_contain (shared noodle boiler).
- CoCo Ichibanya curries are listed "ポークソースをベースとした場合" (with the default pork sauce); the sauce's allergens are printed with their own symbols (○, ◎) and are part of contains. That condition is kept in `category`.
- MOS Burger and CoCo Ichibanya name cells are bilingual; `name` is the Japanese part only.
- Some items are sub-rows that need their category to make sense (CoCo Ichibanya 【トッピング】 rows, dean&david "Basic - ..." / "Extra - ..." ingredients, L'Osteria TOPPING rows, ALEX ice-cream flavours and dips).
- dean&david: ticks are counted as contains only when black. Light-grey ticks in the "Ei" column are a printed trace warning for test stores and are recorded as may_contain egg (19 items).
- L'Osteria `description` is built from the component rows printed under each dish (component names joined by ", "); the source has no prose description. BackWerk `description` is the text printed on the product page.
- Source typos are kept (L'Osteria "Proscuitto", "Insalat Caesare", "Pizza Silciliana"; dean&david "Cesar Chicken Wrap").

## Tried and skipped

| Chain | Reason |
|---|---|
| Saizeriya | Allergen information is an interactive site (allergy.saizeriya.co.jp), not a table; not pursued. |
| Gusto / Skylark group | Same: interactive allergen search (allergy.skylark.co.jp). |
| Sukiya, Yoshinoya, Ootoya | No allergen table or PDF link found on the fetched menu page; not pursued. |
| Matsuya, Royal Host, Marugame Seimen, Sushiro, Ringer Hut | An allergen page link exists on the menu page; not fetched or not parsed because four chains were already complete. |
| Torikizoku | Allergen PDF fetched (bilingual, 8 + 20 items); not parsed, four chains already complete. |
| Tenya takeaway table (`allergen.pdf`) | Fetched; the in-store table was used instead because it has the soba rows. |
| CoCo Ichibanya "Maker's Pier" page | Last page of the PDF is a single outlet's menu; left out. |
| Peter Pane | HTTP 403 on plain fetch. |
| Sausalitos, Kochlöffel | No response on plain fetch (connection failed). |
| Hans im Glück | Allergens only inside an interactive "Nährwertrechner"; no static table. |
| Vapiano, Block House, Maredo, Nordsee, Café Extrablatt, Ditsch | No allergen table or PDF found on the pages fetched (guessed allergen URLs returned 404 or pages without allergen data); not pursued. |
| Kamps | Assortment page mentions allergens per product but the listing fetched carries only a general cross-contamination notice; not pursued. |
| ALEX breakfast list (`ALEX_AuZ-Frühstück`) | Fetched; ingredient-level list with wrapped multi-line cells whose rows are centred against each other, not reliably attachable; not used. |
| BackWerk drinks | 30 of the 71 product pages are drinks; left out. |

## What a data model should know

### Japan

- The regime has two tiers, and the tables print them as two header groups: 特定原材料 (mandatory; 8 items: えび, かに, くるみ, 小麦, そば, 卵, 乳, 落花生) and 特定原材料に準ずるもの (recommended; 20 items). All four chains publish the full set, none stops at the mandatory 8, but the set differs per chain:
  - CoCo Ichibanya: 28 columns (8 + 20).
  - MOS Burger: 28 + an extra "魚介類" column, defined in the document as fish sauce / seafood extract whose species cannot be identified. That is a declared allergen class with no species and no counterpart in the EU-14 split into fish / crustaceans / molluscs.
  - Kura Sushi: 8 + 18 = 26 columns; the document says アーモンド, マカダミアナッツ and ピスタチオ are "準備中" (not yet covered). So tree_nut there means walnut and cashew only.
  - Tenya: 29 columns including ピスタチオ, which is "調査中" (under investigation) on every row.
  - The recommended list is a moving target (walnut became mandatory, almond / macadamia / cashew / pistachio are being added). A model needs "not covered by this document" as a state distinct from "not present", per allergen and per source.
- Granularity is by species, not by EU class: shrimp and crab are separate columns (both -> crustacean); squid and abalone are the only molluscs listed (octopus, clams, scallops and oysters are not regulated items, so a clam dish can have no mollusc mark); fish is only さけ, さば and いくら (tuna, eel, bonito are not items). Scoring "fish" or "mollusc" on Japanese menus against these tables will undercount by design.
- Buckwheat (そば) is mandatory and has no EU equivalent. Meat (牛肉, 豚肉, 鶏肉), ゼラチン and fruit (オレンジ, キウイフルーツ, バナナ, もも, りんご), やまいも are recommended items: they are not allergens in the EU sense and live in `other`.
- Celery, mustard, lupin and sulfite do not exist in the Japanese regime; they are never covered.
- "May contain" is expressed with a second symbol in the same grid, and each chain defines it differently:
  - Kura Sushi ▲ = made on the same line as products containing the allergen.
  - Tenya ▲ = "コンタミネーション", based on the manufacturer's information; for そば on udon rows it means a shared noodle boiler in the shop.
  - CoCo Ichibanya ▲ = shared factory line; and a cell can hold two symbols at once ("▲○" = trace from one component, ingredient of the sauce).
  - MOS Burger separates three routes: △ shared frying oil in the shop, ▽ shared utensils in the shop, ◇ shared factory equipment; cells can combine them ("△◇").
  - So cross-contact has a route (factory line / fryer oil / utensils / boiler) that a model may want to keep; here all routes collapse into `may_contain` and the symbols stay in `raw`.
- Marks of "contains" can also carry provenance: CoCo Ichibanya uses ○ / ◎ for allergens that come from the chosen curry sauce and ● for the rest, i.e. the declared set depends on a customer choice.
- Shop-level statements that are never marked per item appear on every document (all fried items share one fryer at CoCo Ichibanya; utensils and frying oil are not separated at Tenya; unintended mixing possible at Kura). The per-item grid is therefore not the whole cross-contact statement.
- Unknown is a printed value: "不明" (CoCo Ichibanya, limited items) and "調査中" (Tenya). Rows with 不明 were left out here.
- "該当なし" (Kura) is an explicit tick meaning the row has none of the listed items; an empty row and a "none" row are different things in that table.
- Tables are per menu context: Tenya publishes separate in-store and takeaway tables with different sets of dishes.

### Germany

- All four sources use the EU-14, but none prints them the same way:
  - ALEX: no grid, a text list of allergen names per dish, mixed in one cell with additive names (Konservierungsstoff, Farbstoff, Antioxidationsmittel ...). Its key letters allergens A-N and numbers additives 1-23; a parser must keep the two keys apart, and here they even share one cell.
  - dean&david: tick grid; gluten and nuts additionally coded per cereal (A1 Weizen ... A6 Kamut) and per nut (H1 Mandeln ... H8 Macadamianüsse).
  - L'Osteria: "x" grid, cereal and nut named in the cell, and "Spuren" as a cell value.
  - BackWerk: "Enthält" list per product, with a separate "Kann enthalten" field that is empty everywhere.
- Cereals and nuts are routinely named individually (Weizen, Roggen, Gerste, Hafer, Dinkel; Mandeln, Haselnüsse, Walnüsse, Kaschunüsse ...). A model that keeps the species under gluten / tree_nut loses nothing and can answer "contains barley".
- Milk is sometimes split: L'Osteria has separate LACTOSE and MILCHEIWEISS columns (both -> milk here). They can differ in principle (lactose-free dairy).
- Additives (Zusatzstoffe) are a separate legal labelling duty and appear next to the allergens. "geschwefelt" / "enthält Sulfite" may be printed as an additive while the allergen is "Schwefeldioxid und Sulfite"; in L'Osteria the additive text says "enthält Sulfite" and the SULFITE column has the x. Only the allergen column / term was used.
- "May contain" is mostly absent or explicitly excluded:
  - dean&david states that cross-contamination and supplier trace statements are not shown in the table; the only trace mark is the grey egg tick for grill items in test stores.
  - L'Osteria prints "Spuren" per ingredient and carries it up to the dish row; it is the only German source here with systematic may_contain.
  - ALEX and BackWerk have none; Kamps (skipped) prints a general "Spuren ... können nicht ausgeschlossen werden" notice.
  - So absence of may_contain in a German table usually means "not stated", not "no risk".
- Extra non-allergen columns are common and should not be confused with the 14: Knoblauch, Zwiebel, Alkohol, Rind ("evtl. unerwünscht"), vegetarisch / vegan, Schärfegrad, "geeignet für Schwangere", type of rennet (tierisches / mikrobielles Lab).
- Dish = sum of components is explicit in L'Osteria (a summary row per dish, one row per ingredient) and implicit in dean&david ("mit Dressing" / "ohne Dressing", "mit Sauce" / "ohne Sauce" rows, build-your-own ingredients). The same dish therefore has several declared allergen sets depending on options.
- A printed "Keine Allergene enthalten" (dean&david) is an explicit none, different from an empty cell (ALEX), which may simply be missing data.
- One document can be valid for several countries (dean&david: DE, AT, LU, CH).
