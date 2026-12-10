#!/usr/bin/env python
"""Extract real restaurant locations for 12 US metros from Overture Maps "places".

Source : Overture Maps Foundation, theme=places/type=place (GeoParquet on public S3,
         anonymous access): s3://overturemaps-us-west-2/release/<RELEASE>/theme=places/type=place/
License: CDLA-Permissive-2.0 (https://cdla.dev/permissive-2-0/) -- attribution: Overture Maps Foundation.

Output : data/real/places.parquet with columns
         id, name, lat, lon, metro, category, alt_categories, locality, region, confidence
         (de-duplicated by id, sorted by metro, id).

Run from /work:  python scripts/fetch_overture_places.py

Schema notes (release 2026-11-18.0): the old `categories` struct is gone. Category now lives in
`taxonomy` STRUCT(primary, hierarchy[], alternates[]) plus a coarse `basic_category`.
`category` in the output = taxonomy.primary, `alt_categories` = taxonomy.alternates.
"""
import os
import time

import duckdb

RELEASE = "2026-11-18.0"
SOURCE = f"s3://overturemaps-us-west-2/release/{RELEASE}/theme=places/type=place/*.parquet"
OUT = "data/real/places.parquet"
MIN_CONFIDENCE = 0.6
THREADS = 6

# metro -> (lon_min, lat_min, lon_max, lat_max), states kept inside the box.
# Boxes are disjoint. The state list trims neighbours that a rectangle cannot avoid
# (Jersey City/Hoboken, Camden, Arlington ...); rows with a null region are kept.
BOXES = {
    "New York":      ((-74.26, 40.49, -73.70, 40.92), ["NY"]),        # all five boroughs
    "Chicago":       ((-87.94, 41.64, -87.52, 42.03), ["IL"]),
    "Los Angeles":   ((-118.52, 33.95, -118.15, 34.14), ["CA"]),      # Santa Monica -> downtown / East LA
    "San Francisco": ((-122.52, 37.70, -122.35, 37.84), ["CA"]),
    "Austin":        ((-97.94, 30.10, -97.56, 30.52), ["TX"]),
    "Charleston":    ((-80.10, 32.70, -79.80, 32.92), ["SC"]),        # peninsula, West Ashley, Mt Pleasant, N. Charleston
    "Honolulu":      ((-157.96, 21.25, -157.65, 21.40), ["HI"]),      # Oahu south shore, airport -> Hawaii Kai
    "Nashville":     ((-86.97, 36.00, -86.55, 36.32), ["TN"]),
    "Philadelphia":  ((-75.28, 39.87, -74.96, 40.14), ["PA"]),
    "Washington":    ((-77.12, 38.79, -76.91, 39.00), ["DC"]),
    "New Orleans":   ((-90.14, 29.87, -89.90, 30.08), ["LA"]),
    "Miami":         ((-80.32, 25.70, -80.11, 25.90), ["FL"]),        # Miami + Miami Beach
}

# Eating places = everything under food_and_drink > restaurant, plus food_and_drink > casual_eatery
# except the non-meal sub-branches below. Bars (alcoholic_beverage_venue) and coffee/tea/juice
# (non_alcoholic_beverage_venue) are excluded by not being in either branch.
CASUAL_EATERY_EXCLUDED_L3 = ["dessert_shop", "candy_store", "popcorn_shop", "food_court"]
EXCLUDED_PRIMARY = ["internet_cafe", "casual_eatery"]
CLOSED_STATUSES = ["permanently_closed", "temporarily_closed", "closed"]


def sql_list(xs):
    return "(" + ", ".join("'" + x + "'" for x in xs) + ")"


def main():
    t0 = time.time()
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs; INSTALL spatial; LOAD spatial;")
    con.execute(f"SET s3_region='us-west-2'; SET threads={THREADS}; SET enable_object_cache=true;")
    con.execute("""CREATE TABLE raw (id VARCHAR, name VARCHAR, lat DOUBLE, lon DOUBLE, metro VARCHAR,
               category VARCHAR, alt_categories VARCHAR[], locality VARCHAR, region VARCHAR,
               confidence DOUBLE)""")
    for metro, ((x0, y0, x1, y1), states) in BOXES.items():
        t = time.time()
        con.execute(f"""
            INSERT INTO raw
            SELECT id,
                   names."primary"                                   AS name,
                   ST_Y(geometry)                                    AS lat,
                   ST_X(geometry)                                    AS lon,
                   '{metro}'                                         AS metro,
                   taxonomy."primary"                                AS category,
                   coalesce(taxonomy.alternates, []::VARCHAR[])      AS alt_categories,
                   addresses[1].locality                             AS locality,
                   regexp_replace(addresses[1].region, '^US-', '')   AS region,
                   confidence
            FROM read_parquet('{SOURCE}')
            WHERE bbox.xmin >= {x0} AND bbox.xmax <= {x1}
              AND bbox.ymin >= {y0} AND bbox.ymax <= {y1}
              AND taxonomy.hierarchy[1] = 'food_and_drink'
              AND (taxonomy.hierarchy[2] = 'restaurant'
                   OR (taxonomy.hierarchy[2] = 'casual_eatery'
                       AND coalesce(taxonomy.hierarchy[3], '') NOT IN {sql_list(CASUAL_EATERY_EXCLUDED_L3)}
                       AND taxonomy."primary" NOT IN {sql_list(EXCLUDED_PRIMARY)}))
              AND confidence >= {MIN_CONFIDENCE}
              AND (operating_status IS NULL OR operating_status NOT IN {sql_list(CLOSED_STATUSES)})
              AND names."primary" IS NOT NULL
              AND (addresses[1].region IS NULL
                   OR regexp_replace(addresses[1].region, '^US-', '') IN {sql_list(states)})
        """)
        n = con.execute(f"SELECT count(*) FROM raw WHERE metro = '{metro}'").fetchall()[0][0]
        print(f"{metro:14s} {n:7d} rows  {time.time() - t:6.1f}s", flush=True)

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    con.execute(f"""
        COPY (
            SELECT * FROM raw
            QUALIFY row_number() OVER (PARTITION BY id ORDER BY metro) = 1
            ORDER BY metro, id
        ) TO '{OUT}' (FORMAT PARQUET, COMPRESSION ZSTD)
    """)
    wall = time.time() - t0

    def show(title, q):
        print(f"\n== {title}")
        for row in con.execute(q).fetchall():
            print("  " + " | ".join(str(v) for v in row))

    print(f"\nrelease {RELEASE}   wall time {wall:.1f}s   file {OUT}  {os.path.getsize(OUT)} bytes")
    show("total rows / distinct ids", f"SELECT count(*), count(DISTINCT id) FROM '{OUT}'")
    show("rows per metro", f"SELECT metro, count(*) FROM '{OUT}' GROUP BY 1 ORDER BY 1")
    show("top 70 categories", f"SELECT category, count(*) c FROM '{OUT}' GROUP BY 1 ORDER BY c DESC, 1 LIMIT 70")
    show("null locality / null region / null confidence / empty alt_categories",
         f"SELECT sum((locality IS NULL)::INT), sum((region IS NULL)::INT), "
         f"sum((confidence IS NULL)::INT), sum((len(alt_categories) = 0)::INT) FROM '{OUT}'")
    show("schema", f"DESCRIBE SELECT * FROM '{OUT}'")


if __name__ == "__main__":
    main()
