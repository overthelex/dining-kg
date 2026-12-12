"""The knowledge graph as tables in PostgreSQL, and the search over them.

``build`` writes one schema (default ``kg``) from a world and the ontology files:

  allergen            bit, id, kind                       the bit layout of every mask
  diet, regime        id, mask
  ingredient          id, name, mask, own_allergens, diet mask = closure over the edges below
  ingredient_edge     child, parent, kind (is_a | made_of)
  ingredient_surface  surface -> ingredient               the lexicon the parser matches
  dish_recipe         name -> cuisine, core, optional     the gazetteer of known dishes
  line_fact           one row per unique menu line (price ignored): ingredients, block mask, evidence
  dish                dish -> restaurant, line_fact, price; mask and evidence tier copied in for filtering
  restaurant          place, H3 cell, weekly opening masks
  meta                what was built from what

Facts come from the same pipeline as everywhere else (content hash -> parser -> stored model
answers -> unknown). ``build`` never calls a model: a line the parser cannot explain gets a
model answer only if one is already stored in ``.cache/llm.sqlite``.

``search`` answers the core of a request in one statement: restaurants within the radius
(H3 cells, then exact distance) that have at least ``MIN_SAFE_DISHES`` dishes the diner may be
shown. It applies the same visibility rule as ``recommend.Index`` (block mask, and for an allergy
only declared or listed evidence) and the same ranking for a diner with no history. Opening
hours, visit history and the ask-the-restaurant fallback are not ported; ``Index`` has them.
"""
from __future__ import annotations

import json
import math
import time
from collections import Counter

import h3

from . import ontology as O
from . import store
from .ingest import ALLERGEN_EVIDENCE_MAX_TIER, EVIDENCE_TIER, Ingestor
from .parsers.hours import parse_hours
from .recommend import CELL_KM, H3_RES, MIN_SAFE_DISHES

ANY_SLOT = (1 << 48) - 1
DDL = """
CREATE TABLE {s}.allergen (bit int PRIMARY KEY, id text UNIQUE NOT NULL, kind text NOT NULL);
CREATE TABLE {s}.diet (id text PRIMARY KEY, mask bigint NOT NULL);
CREATE TABLE {s}.regime (id text PRIMARY KEY, mask bigint NOT NULL);
CREATE TABLE {s}.ingredient (id text PRIMARY KEY, name text NOT NULL, mask bigint NOT NULL,
                             own_allergens text[] NOT NULL, diet text NOT NULL);
CREATE TABLE {s}.ingredient_edge (child text NOT NULL REFERENCES {s}.ingredient, parent text NOT NULL REFERENCES {s}.ingredient,
                                  kind text NOT NULL, PRIMARY KEY (child, parent, kind));
CREATE TABLE {s}.ingredient_surface (surface text PRIMARY KEY, ingredient text NOT NULL REFERENCES {s}.ingredient);
CREATE TABLE {s}.dish_recipe (name text PRIMARY KEY, display text NOT NULL, cuisine text NOT NULL,
                              core text[] NOT NULL, optional text[] NOT NULL, price double precision);
CREATE TABLE {s}.restaurant (id bigint PRIMARY KEY, name text, chain_id bigint, cuisine text, metro text,
                             lat double precision NOT NULL, lon double precision NOT NULL, h3_cell text NOT NULL,
                             price_tier int, rating double precision, on_platform boolean,
                             hours_known boolean NOT NULL, hours bigint[] NOT NULL, hours_maybe bigint[] NOT NULL);
CREATE TABLE {s}.line_fact (key text PRIMARY KEY, name text, name_norm text, ingredients text[] NOT NULL,
                            block_mask bigint NOT NULL, source text NOT NULL, evidence text NOT NULL,
                            tier smallint NOT NULL, listed boolean NOT NULL, unknown boolean NOT NULL);
CREATE TABLE {s}.dish (dish_id bigint PRIMARY KEY, restaurant_id bigint NOT NULL, line_key text NOT NULL,
                       price double precision, block_mask bigint NOT NULL, tier smallint NOT NULL, listed boolean NOT NULL);
CREATE TABLE {s}.meta (key text PRIMARY KEY, value jsonb NOT NULL);
"""
# What each index is for is said next to it; all of them serve ``search`` or keep the graph consistent.
INDEXES = """
-- place lookup: the request names a ring of H3 cells
CREATE INDEX restaurant_cell ON {s}.restaurant (h3_cell);
-- every dish of a restaurant with what the filter needs, without visiting the table
CREATE INDEX dish_by_restaurant ON {s}.dish (restaurant_id) INCLUDE (block_mask, tier, price);
-- the dishes an allergic diner may be shown at all (declared or listed evidence): a minority, kept apart
CREATE INDEX dish_vouched ON {s}.dish (restaurant_id) INCLUDE (block_mask, price) WHERE tier <= 1;
-- from a line to the dishes that print it (a menu change touches one line, many dishes)
CREATE INDEX dish_by_line ON {s}.dish (line_key);
-- walking the ontology upwards is the primary key (child first); this one walks it downwards
CREATE INDEX ingredient_edge_parent ON {s}.ingredient_edge (parent);
ALTER TABLE {s}.dish ADD FOREIGN KEY (restaurant_id) REFERENCES {s}.restaurant (id);
ALTER TABLE {s}.dish ADD FOREIGN KEY (line_key) REFERENCES {s}.line_fact (key);
"""


def _stored_answers(onto, model: str):
    """Resolver that only looks answers up; a line with no stored answer stays unknown."""
    from .llm import LLM
    llm = LLM()

    def resolve(parsed_lines):
        out = {}
        for p in parsed_lines:
            hit = llm.menu_get(model, onto, p.name, p.description, p.unresolved, None)
            if hit:
                out[p.key] = hit[1]
        return out
    return resolve


def _copy(con, table: str, rows) -> int:
    n = 0
    with con.cursor() as cur, cur.copy(f"COPY {table} FROM STDIN") as cp:
        for r in rows:
            cp.write_row(r)
            n += 1
    return n


def build(world, schema: str = "kg", model: str = "gpt-oss-120b", regime: str = "US") -> dict:
    t0 = time.time()
    world, onto, s = store.World.of(world), O.load(), store._ident(schema)
    ing = Ingestor(onto, default_regime=regime)
    # 1. every menu line: parse, keep one parse per unique line and (dish, restaurant, line, price) per dish
    lines = world.table("menu_line")
    uniq, dishes = {}, []
    for l in lines:
        p = ing.parser.parse(l["line"])
        uniq.setdefault(p.key, p)
        dishes.append((l["dish_id"], l["restaurant_id"], p.key, p.price))
    del lines
    # 2. unexplained lines: stored model answers only
    todo = [p for p in uniq.values() if p.status == "escalate"]
    ing.answers.update(_stored_answers(onto, model)(todo))
    facts = {k: ing.fact(0, 0, p) for k, p in uniq.items()}
    restaurants = world.table("restaurant")

    with store._connect() as con:
        con.execute(f"DROP SCHEMA IF EXISTS {s} CASCADE")
        con.execute(f"CREATE SCHEMA {s}")
        con.execute(DDL.format(s=s))
        bits = [(i, a, "allergen") for i, a in enumerate(O.ALLERGENS)]
        bits += [(14, "meat", "diet"), (15, "animal_product", "diet")]
        bits += [(O.BIT[a].bit_length() - 1, a, "regional_allergen") for a in O.REGIONAL_ALLERGENS]
        _copy(con, f"{s}.allergen", bits)
        _copy(con, f"{s}.diet", O.DIETS.items())
        _copy(con, f"{s}.regime", ((r, O.allergens_to_mask(a)) for r, a in O.REGIMES.items()))
        _copy(con, f"{s}.ingredient", ((i.id, (i.surfaces or [i.id.replace("_", " ")])[0], i.mask, i.allergens, i.diet)
                                       for i in onto.ingredients.values()))
        edges = {(i.id, p, "is_a") for i in onto.ingredients.values() for p in i.parents}
        edges |= {(i.id, c, "made_of") for i in onto.ingredients.values() for c in i.components}
        _copy(con, f"{s}.ingredient_edge", sorted(edges))
        _copy(con, f"{s}.ingredient_surface", sorted(onto.lexicon.items()))
        _copy(con, f"{s}.dish_recipe", ((n, d.name, d.cuisine, d.core, d.optional, d.price)
                                        for n, d in sorted(onto.gazetteer.items())))

        def rest_rows():
            for r in restaurants:
                week = parse_hours(r["hours_text"]) if r.get("hours_text") else None
                known = week is not None
                yield (r["id"], r["name"], r["chain_id"], r["cuisine"], r["metro"], r["lat"], r["lon"],
                       h3.latlng_to_cell(r["lat"], r["lon"], H3_RES), r["price_tier"], r["rating"], r["on_platform"],
                       known, list(week) if known else [0] * 7, [0] * 7 if known else [ANY_SLOT] * 7)
        n_rest = _copy(con, f"{s}.restaurant", rest_rows())
        _copy(con, f"{s}.line_fact", ((k, f.name, O.normalize(f.name), list(f.ingredients), f.block_mask, f.source,
                                       f.evidence, EVIDENCE_TIER.get(f.evidence, 3), f.listed, f.unknown)
                                      for k, f in facts.items()))
        _copy(con, f"{s}.dish", ((d, r, k, price, facts[k].block_mask, EVIDENCE_TIER.get(facts[k].evidence, 3),
                                  facts[k].listed) for d, r, k, price in dishes))
        con.execute(INDEXES.format(s=s))
        by_ev = Counter(facts[k].evidence for _, _, k, _ in dishes)
        from .llm import vocab_id
        meta = {
            "world": world.name, "regime": regime, "stored_answers_of": model, "vocabulary": vocab_id(onto),
            "restaurants": n_rest, "dishes": len(dishes), "unique_lines": len(facts),
            "ingredients": len(onto.ingredients), "edges": len(edges), "surfaces": len(onto.lexicon),
            "recipes": len(onto.gazetteer),
            "dishes_by_evidence": dict(sorted(by_ev.items())),
            "lines_by_source": dict(sorted(Counter(f.source for f in facts.values()).items())),
            "lines_without_a_stored_answer": sum(1 for p in todo if p.key not in ing.answers),
            "h3_resolution": H3_RES, "build_seconds": round(time.time() - t0, 1),
        }
        _copy(con, f"{s}.meta", ((k, json.dumps(v)) for k, v in meta.items()))
        con.commit()
        con.execute(f"ANALYZE {s}.restaurant"); con.execute(f"ANALYZE {s}.dish"); con.execute(f"ANALYZE {s}.line_fact")
    return meta


SEARCH = """
WITH cand AS (
  SELECT r.id, r.rating, d.km
  FROM {s}.restaurant r,
       LATERAL (SELECT 12742 * asin(sqrt(0.5 - cos(radians(r.lat - %(lat)s)) / 2
                       + cos(radians(%(lat)s)) * cos(radians(r.lat)) * (1 - cos(radians(r.lon - %(lon)s))) / 2)) AS km) d
  WHERE r.h3_cell = ANY(%(cells)s) AND d.km <= %(radius)s
    AND (%(cuisines)s::text[] IS NULL OR r.cuisine = ANY(%(cuisines)s))
), top AS (
  SELECT c.id, c.km, c.rating, n.safe,
         round((0.15 * c.rating / 5.0 + 0.15 * exp(-c.km / 2.5) + 0.10)::numeric, 6) AS score
  FROM cand c
  CROSS JOIN LATERAL (SELECT count(*) AS safe FROM {s}.dish d
                      WHERE d.restaurant_id = c.id AND d.block_mask & %(block)s = 0 {tier}
                        AND (%(max_price)s::float8 IS NULL OR coalesce(d.price, 0) <= %(max_price)s)) n
  WHERE n.safe >= %(min_safe)s
  ORDER BY score DESC, c.id
  LIMIT %(k)s
)
SELECT t.id, t.score::float8, round(t.km::numeric, 3)::float8, t.rating, t.safe,
       ARRAY(SELECT x.dish_id FROM (
                SELECT DISTINCT ON (f.name_norm) d.dish_id, d.tier
                FROM {s}.dish d JOIN {s}.line_fact f ON f.key = d.line_key
                WHERE d.restaurant_id = t.id AND d.block_mask & %(block)s = 0 {tier}
                  AND (%(max_price)s::float8 IS NULL OR coalesce(d.price, 0) <= %(max_price)s)
                ORDER BY f.name_norm, d.tier, d.dish_id) x
             ORDER BY x.tier, x.dish_id LIMIT 3)
FROM top t ORDER BY t.score DESC, t.id
"""


def search(con, lat: float, lon: float, radius_km: float = 5.0, block_mask: int = 0, allergy_mask: int | None = None,
           strict: bool = True, cuisines=(), max_price: float | None = None, k: int = 10, schema: str = "kg") -> list[dict]:
    """Restaurants a diner with these restrictions can eat at, best first. ``con`` is a psycopg connection."""
    allergy = block_mask & O.ALL_ALLERGEN_MASK if allergy_mask is None else allergy_mask
    ring = h3.grid_disk(h3.latlng_to_cell(lat, lon, H3_RES), int(math.ceil(radius_km / CELL_KM)) + 1)
    tier = f"AND d.tier <= {ALLERGEN_EVIDENCE_MAX_TIER}" if strict and allergy else ""
    rows = con.execute(SEARCH.format(s=store._ident(schema), tier=tier), {
        "lat": lat, "lon": lon, "radius": radius_km, "cells": sorted(ring), "block": block_mask,
        "cuisines": list(cuisines) or None, "max_price": max_price, "min_safe": MIN_SAFE_DISHES, "k": k}).fetchall()
    return [{"restaurant_id": r[0], "score": r[1], "distance_km": r[2], "rating": r[3], "safe_dishes": r[4],
             "dishes": list(r[5])} for r in rows]
