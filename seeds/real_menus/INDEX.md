# Real menus from Resy-bookable restaurants

Seed/test data for the menu-parsing benchmark. Fetched 2026-12-10 from each restaurant's own public website only (plain HTTP GET, generic User-Agent). resy.com was never fetched; the Resy URL is the reservation link found on the restaurant's own site (tracking query strings removed).

22 restaurants, 571 items.

| File | Name | City | Cuisine | Items | With description | With price | With marks | Format | Source URL | Resy URL |
|---|---|---|---|---|---|---|---|---|---|---|
| atoboy.json | Atoboy | New York, NY | Korean | 13 | 13 | 2 | 3 | pdf | https://www.atoboynyc.com/s/Atoboy-food-menus-Online-menu.pdf | https://resy.com/cities/ny/atoboy |
| bonnies.json | Bonnie's | Brooklyn, NY | Chinese (Cantonese American) | 21 | 21 | 21 | 10 | html | https://www.bonniesbrooklyn.com/menu | https://resy.com/cities/new-york-ny/venues/bonnies |
| cochon.json | Cochon | New Orleans, LA | Cajun / Southern | 23 | 0 | 23 | 0 | html | https://cochonrestaurant.com/menus/lunch-and-dinner/ | https://resy.com/cities/new-orleans-la/venues/cochon |
| cosme.json | Cosme | New York, NY | Mexican | 19 | 14 | 19 | 0 | html | https://cosmenyc.com/menu/ | https://resy.com/cities/new-york-ny/venues/cosme |
| daru.json | Daru | Washington, DC | Indian | 24 | 24 | 24 | 0 | html | https://www.darudc.com/menu | https://resy.com/cities/washington-dc/venues/daru |
| husk-nashville.json | Husk Nashville | Nashville, TN | Southern | 20 | 16 | 20 | 6 | pdf | https://husknashville.com/wp-content/uploads/2026/12/Supper-12.08.26.pdf | https://resy.com/cities/bna/husk-nashville |
| izakaya-rintaro.json | Rintaro | San Francisco, CA | Japanese (izakaya) | 27 | 27 | 27 | 0 | html | https://izakayarintaro.com/ | https://resy.com/cities/san-francisco-ca/venues/izakaya-rintaro |
| kalaya.json | Kalaya | Philadelphia, PA | Thai | 33 | 31 | 30 | 1 | pdf | https://www.kalayaphilly.com/s/Dinner-Menu-l3ej.pdf | https://resy.com/cities/philadelphia-pa/venues/kalaya |
| kismet.json | Kismet | Los Angeles, CA | Middle Eastern / Californian | 29 | 22 | 29 | 0 | html | https://www.kismetla.com/menu | https://resy.com/cities/la/kismet |
| launderette.json | Launderette | Austin, TX | New American | 24 | 23 | 20 | 0 | html | https://launderetteaustin.com/austin-launderette-food-menu | https://resy.com/cities/austin-tx/venues/launderette |
| le-coucou.json | Le Coucou | New York, NY | French | 26 | 26 | 26 | 2 | html | https://lecoucou.com/ | https://resy.com/cities/ny/le-coucou |
| lilia.json | Lilia | Brooklyn, NY | Italian | 29 | 0 | 0 | 0 | jsonld | https://www.lilianewyork.com/menu/ | https://resy.com/cities/new-york-ny/venues/lilia |
| madame-vo.json | Madame Vo | New York, NY | Vietnamese | 28 | 25 | 28 | 10 | html | https://www.madamevo.com/menu | https://resy.com/cities/ny/madame-vo-nyc |
| oxomoco.json | Oxomoco | Brooklyn, NY | Mexican | 18 | 18 | 18 | 0 | pdf | https://media-cdn.getbento.com/accounts/b1e144cb3a171e600846a08692ffc709/media/sZy9JCvIRC6XHW2mHS9P_Dinner%20Menu.pdf | https://resy.com/cities/ny/oxomoco |
| pizzeria-beddia.json | Pizzeria Beddia | Philadelphia, PA | Pizza | 15 | 2 | 15 | 0 | html | https://www.pizzeriabeddia.com/menu | https://resy.com/cities/philadelphia-pa/venues/pizzeria-beddia |
| safta.json | Safta | Denver, CO | Middle Eastern (Israeli) | 43 | 43 | 42 | 17 | html | https://www.eatwithsafta.com/safta-menu | https://resy.com/cities/denver-co/venues/safta |
| st-anselm.json | St. Anselm | Brooklyn, NY | Steakhouse | 28 | 26 | 2 | 0 | html | https://www.stanselm.net/menus | https://resy.com/cities/new-york-ny/venues/st-anselm |
| sunday-in-brooklyn.json | Sunday in Brooklyn | Brooklyn, NY | Brunch / American | 57 | 44 | 56 | 0 | jsonld | https://www.sundayinbrooklyn.com/menus/ | https://resy.com/cities/ny/sunday-in-brooklyn |
| superkhana-international.json | Superkhana International | Chicago, IL | Indian (Indian-American) | 30 | 22 | 22 | 19 | pdf | https://www.superkhanachicago.com/s/Dinner-Website-nf74.pdf | https://resy.com/cities/chi/superkhana-international |
| the-grey.json | The Grey | Savannah, GA | Southern | 20 | 20 | 20 | 0 | html | https://thegreyrestaurant.com/dinner/ | https://resy.com/cities/sav/the-grey-restaurant |
| the-ordinary.json | The Ordinary | Charleston, SC | Seafood | 28 | 21 | 24 | 11 | pdf | https://eattheordinary.com/wp-content/uploads/2026/12/TO-Dinner-12926-5.pdf | https://resy.com/cities/chs/the-ordinary |
| vedge.json | Vedge | Philadelphia, PA | Vegan | 16 | 16 | 16 | 0 | html | https://www.vedgerestaurant.com/dinner | https://resy.com/cities/philadelphia-pa/venues/vedge |

## Notes on the data

- `name` / `description` / `price` / `marks` are split out of the printed line; `raw` keeps the line as printed (or as extracted from the PDF), including the marks and price.
- JSON-LD (`jsonld`): Lilia and Sunday in Brooklyn publish schema.org `Menu` / `MenuSection` / `MenuItem` in the page. Sunday in Brooklyn puts the price inside the item name ("CHEESE FONDUE / 28").
- PDF menus (`pdftotext -layout`, then transcribed by hand from the extracted text): Oxomoco, The Ordinary, Husk Nashville, Superkhana International, Atoboy, Kalaya.
  - Husk: the PDF letter-spaces dish names ("S H R I M P & G R I T S"); `raw` keeps that, `name` is the de-spaced text.
  - Kalaya: four-column PDF whose text comes out interleaved; items were matched to their descriptions and sections from the layout view. The section of each item is a reconstruction, the wording is as printed.
  - Superkhana: marks legend printed on the menu: "veg= vegetarian V= vegan GF= Gluten Free H= Halal".
- Diet/allergen marks as printed: Bonnie's (V, VT, V*, VT*; legend "V - vegan | VT - vegetarian | *can be made V*, VT*"), Madame Vo (*GF, *V), Safta ((gf), * raw), Superkhana (veg, V, GF, H, "*Contains Anchovy"), The Ordinary / Husk / Atoboy / Le Coucou (* = raw or undercooked advisory), Kalaya ("(vegan option available)").
- Name-only or terse menus: Lilia (comma-list names, no descriptions, no prices), Cochon (one line per dish, no description), Pizzeria Beddia, Superkhana sauces, St. Anselm (no prices online), Atoboy (prix-fixe, no per-dish prices).
- Non-English / mixed-script content: Le Coucou (French names, English descriptions), Rintaro (romanized Japanese names, Japanese section headings), Bonnie's (romanized Cantonese names, Chinese-numeral section headings), Madame Vo, Kalaya, Kismet, Safta.
- Small menus (under 20 food items, saved as published): Atoboy (13), Pizzeria Beddia (15), Vedge (16), Oxomoco (18), Cosme (19).
- Only food sections were kept; wine, cocktail, beer, tea and merchandise sections were dropped. Launderette: Dinner and Dessert tabs only (Lunch and Brunch repeat many dishes). Sunday in Brooklyn: BRUNCH and SNOWDAY DINNER menus. Le Coucou: dinner à la carte and dessert (the prix-fixe lunch and group menus repeat the dishes without prices). Safta: DINNER and DESSERT tabs.
- Kismet's HTML menu page lists some summer produce; it is what the site served on the fetch date. The linked PDF menu is image-only and was not used.

## Tried and skipped

| Restaurant | Why skipped |
|---|---|
| Dirt Candy (New York, vegetarian) | Resy link present, but the site lists only a 5-course tasting menu as prose; too few items |
| Night + Market (Los Angeles, Thai) | Resy link present, menu pages carry no menu text (images / script) |
| Danji (New York, Korean) | Resy link present, menu page has no menu text without JavaScript |
| Kata Robata (Houston, Japanese) | Good PDF menu, but the site only embeds the Resy widget script, no resy.com venue URL to record |
| FIG (Charleston), Gramercy Tavern, L'Artusi, Fish Cheeks (New York) | Resy referenced only through a widget script or a shortened link; no resy.com venue URL on the site |
| Jack's Wife Freda, Rosemary's (New York), Odd Duck (Austin) | Resy link and readable menu found, not needed (enough New York / same cuisine already) |
| Izakaya Rintaro set-menu PDF | Used the à la carte HTML menu instead |
| Shukette (New York), Besharam and Copra (San Francisco), Lers Ros, Farmhouse Thai | Site answered 403 to a plain request; not retried |
| Kalaya old domain, Claro, Petit Trois, Soba Rasa, Langbaan | Homepage did not load (404 / no response) |
| Zahav, Maydan, Bavel, Dhamaka, Semma, Adda, Frenchette, Rezdôra, Sadelle's, Nami Nori, Buvette, Suerte, Nixta, Saffy's, Laser Wolf, République, Bestia, Gjelina, Pasjoli, Momotaro, Ghee, Badmaash, State Bird Provisions, Lula Cafe, Willa Jean, Avec, Daisies, Hai Hai, Canje, Loro, Musaafer, Mamnoon, Tzuco, Pig Beach, Hill Country, Kemuri Tatsu-ya, Joule, Revel, Han Oak, Eem, Som Saa | No resy.com link on the homepage (other booking system, or none visible) |
| Cote, Rasika, Sushi Noz, Sushi Nakazawa, Di An Di, Rubirosa | Not pursued (Resy link was for another location / an old blog link, or none found) |
