import json
import random

import pytest

from dining_kg import ontology as O
from dining_kg.ingest import Ingestor
from dining_kg.llm import extract_json, read_menu_answer, read_query_answer
from dining_kg.parsers.menu import MenuParser
from dining_kg.parsers.query import QueryParser
from dining_kg.recommend import Index, Request
from dining_kg.synth.generate import generate
from dining_kg.synth.queries import make_query


@pytest.fixture(scope="module")
def onto():
    return O.load()


@pytest.fixture(scope="module")
def parser(onto):
    return MenuParser(onto)


def allergens(mask):
    return set(O.mask_to_allergens(mask))


def test_closure_inherits_through_is_a_and_made_of(onto):
    assert allergens(onto.mask(["ghee"])) == {"milk"}                 # ghee is_a butter is_a dairy
    assert allergens(onto.mask(["pesto"])) == {"tree_nut", "milk"}    # made_of pine_nut, parmesan
    assert allergens(onto.mask(["worcestershire"])) == {"fish"}       # made_of anchovy
    assert {"soy", "gluten"} <= allergens(onto.mask(["teriyaki"]))    # made_of soy_sauce
    assert onto.mask(["bacon"]) & O.MEAT_BIT and onto.mask(["honey"]) & O.ANIMAL_BIT


def test_resolved_line_with_explicit_ingredients(parser):
    p = parser.parse("Pad Thai — rice noodles, shrimp, egg, peanuts  $16")
    assert p.status == "resolved" and p.price == 16.0
    assert {"crustacean", "egg", "peanut", "fish", "soy"} <= allergens(p.block_mask)  # fish, soy from the gazetteer


def test_name_only_uses_gazetteer_prior(parser):
    p = parser.parse("Caesar Salad ........ 13.50")
    assert p.status == "resolved" and {"fish", "egg", "milk", "gluten"} <= allergens(p.may_mask)


def test_jsonld(parser):
    line = json.dumps({"@type": "MenuItem", "name": "Tiramisu", "description": "mascarpone, espresso",
                       "offers": {"price": "10.00"}})
    p = parser.parse(line)
    assert p.status == "resolved" and p.price == 10.0 and "egg" in allergens(p.block_mask)


def test_unknown_dish_and_unknown_term_escalate(parser):
    assert parser.parse("Chawanmushi 11").reason == "unknown_dish"
    p = parser.parse("Margherita Pizza - tomato, fior di latte, basil $17")
    assert p.status == "escalate" and p.reason == "unknown_term" and p.unresolved


def test_typo_hidden_in_a_filler_word_is_not_accepted(parser):
    # "four" is a filler word; the line must not be resolved on the strength of it
    assert parser.parse("Coq au Vin - bacon, butter, red wine, four  $33").status == "escalate"


def test_fuzzy_repairs_single_edit(parser):
    p = parser.parse("Greek Salad - tomatoes, cucmber, feta, olives $13")
    assert p.status == "resolved" and "cucumber" in p.ingredients


def test_declaration_is_authoritative(parser):
    p = parser.parse("Fattoush — lettuce, tomato (Contains: Wheat)  $11")
    assert p.status == "resolved" and allergens(p.contains_mask) == {"gluten"}


def test_price_change_keeps_the_key(parser):
    assert parser.parse("Tiramisu ... 10.00").key == parser.parse("Tiramisu ... 11.50").key


def test_unknown_dish_is_hidden_from_restricted_diners_only(onto):
    facts, stats = Ingestor(onto).run([(1, 1, "Chawanmushi 11")])
    assert facts[0].unknown and facts[0].block_mask & O.BIT["egg"] and stats.by_source["unknown"] == 1


def test_query_rules(onto):
    qp = QueryParser(onto)
    q = qp.parse("Looking for italian food, no nuts, under $30, within 2 miles")
    assert q.status == "resolved"
    assert q.intent == {"cuisines": ["italian"], "exclude_cuisines": [], "exclude_allergens": ["peanut", "tree_nut"],
                        "diets": [], "max_price": 30, "radius_km": 3.2, "want": [], "sort": None}
    assert qp.parse("my son can't have sesame").status == "escalate"
    assert qp.parse("I love peanuts but my husband is allergic to sesame").status == "escalate"


def test_rule_parser_is_never_wrong_when_it_claims_resolved(onto):
    qp, rng = QueryParser(onto), random.Random(3)
    resolved = 0
    for _ in range(3000):
        text, intent, _ = make_query(rng)
        p = qp.parse(text)
        if p.status == "resolved":
            resolved += 1
            assert p.intent == intent, text
    assert resolved > 500


def test_answer_readers_reject_out_of_vocabulary(onto):
    assert extract_json('noise {"a": {"b": 1}} tail') == {"a": {"b": 1}}
    a = read_menu_answer(onto, '{"ingredients": ["tofu", "unobtainium"], "allergens": ["soy", "x"], "terms": {"yuba": "tofu"}}')
    assert a["ingredients"] == ["tofu"] and a["allergens"] == ["soy"] and a["confident"]
    assert read_menu_answer(onto, "sorry") is None
    q = read_query_answer(onto, '{"cuisines": ["italian", "martian"], "radius_km": 3.21, "sort": "price"}')
    assert q["cuisines"] == ["italian"] and q["radius_km"] == 3.2 and q["sort"] is None


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    import pyarrow.parquet as pq
    out = tmp_path_factory.mktemp("world")
    generate(out, restaurants=600, users=200, requests=200, seed=5)
    return {n: pq.read_table(out / f"{n}.parquet").to_pylist()
            for n in ("restaurant", "menu_line", "truth_dish", "user", "order")}, out


def test_generation_is_reproducible(world, tmp_path):
    import pyarrow.parquet as pq
    generate(tmp_path, restaurants=600, users=200, requests=200, seed=5)
    assert pq.read_table(tmp_path / "menu_line.parquet").to_pylist() == world[0]["menu_line"]


def test_parser_never_misses_an_allergen_on_resolved_lines(world, parser):
    w = world[0]
    for line, truth in zip(w["menu_line"], w["truth_dish"]):
        p = parser.parse(line["line"])
        if p.status == "resolved":
            assert not truth["true_mask"] & O.ALLERGEN_MASK & ~p.block_mask, line["line"]


def test_recommender_is_safe_and_deterministic(world, onto):
    w = world[0]
    facts, _ = Ingestor(onto).run((l["dish_id"], l["restaurant_id"], l["line"]) for l in w["menu_line"])
    index = Index(onto, w["restaurant"], facts)
    truth = {t["dish_id"]: t["true_mask"] for t in w["truth_dish"]}
    shown = 0
    for u in w["user"]:
        hist = [(o["restaurant_id"], o["dish_id"]) for o in w["order"]
                if o["user_id"] == u["id"] and o["split"] == "history"]
        prof = index.profile(u["block_mask"], hist)
        q = Request(u["lat"], u["lon"], 8.0)
        a, b = index.recommend(prof, q), index.recommend(prof, q)
        assert a == b
        for r in a:
            for d in r["dishes"]:
                shown += 1
                assert not truth[d] & u["block_mask"]
    assert shown > 100
