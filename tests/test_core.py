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
            for n in ("restaurant", "menu_line", "truth_dish", "user", "transaction", "truth_visit")}, out


def test_generation_is_reproducible(world, tmp_path):
    import pyarrow.parquet as pq
    generate(tmp_path, restaurants=600, users=200, requests=200, seed=5)
    assert pq.read_table(tmp_path / "menu_line.parquet").to_pylist() == world[0]["menu_line"]


def test_parser_never_misses_an_allergen_on_resolved_lines(world, parser):
    w = world[0]
    for line, truth in zip(w["menu_line"], w["truth_dish"]):
        p = parser.parse(line["line"])
        if p.status == "resolved":
            assert not truth["true_mask"] & ~p.block_mask, line["line"]      # allergens and diet bits


def test_recommender_is_safe_and_deterministic(world, onto):
    w = world[0]
    facts, _ = Ingestor(onto).run((l["dish_id"], l["restaurant_id"], l["line"]) for l in w["menu_line"])
    index = Index(onto, w["restaurant"], facts)
    truth = {t["dish_id"]: t["true_mask"] for t in w["truth_dish"]}
    shown = 0
    for u in w["user"]:
        hist = [v["restaurant_id"] for v in w["truth_visit"] if v["user_id"] == u["id"] and v["split"] == "history"]
        prof = index.profile(u["block_mask"], hist)
        q = Request(u["lat"], u["lon"], 8.0)
        a, b = index.recommend(prof, q), index.recommend(prof, q)
        assert a == b
        for r in a:
            for d in r["dishes"]:
                shown += 1
                assert not truth[d] & u["block_mask"]
    assert shown > 100


def test_merchant_resolver_never_returns_a_wrong_restaurant(world):
    from dining_kg.parsers.merchant import MerchantResolver
    w = world[0]
    by_id = {r["id"]: r for r in w["restaurant"]}
    users = {u["id"]: u for u in w["user"]}
    truth = {v["transaction_id"]: v["restaurant_id"] for v in w["truth_visit"]}
    resolver, used = MerchantResolver(w["restaurant"]), 0
    for t in w["transaction"]:
        u = users[t["user_id"]]
        got = resolver.resolve(t["descriptor"], (u["lat"], u["lon"]))
        if got.status in ("restaurant", "chain"):
            used += 1
            true = by_id[truth[t["id"]]]
            assert got.restaurant_id == true["id"] or (got.chain_id >= 0 and got.chain_id == true["chain_id"]), \
                (t["descriptor"], true["name"], by_id[got.restaurant_id]["name"])
    assert used > 0.7 * len(w["transaction"])


def test_hours_parser():
    from dining_kg.parsers.hours import is_open, parse_hours
    w = parse_hours("Mon-Thu 11:30am-10pm; Fri-Sat 11:30am-11pm; Sun closed")
    assert is_open(w, 0, 23) and not is_open(w, 0, 22) and not is_open(w, 0, 44) and is_open(w, 4, 45)
    assert not any(is_open(w, 6, s) for s in range(48))
    w = parse_hours("Daily 5pm-2am")
    assert is_open(w, 2, 47) and is_open(w, 3, 3) and not is_open(w, 3, 4)       # spills past midnight
    w = parse_hours("Mo-Fr 11:00-22:00; Sa,Su 10:00-23:00")
    assert is_open(w, 5, 20) and not is_open(w, 4, 20)
    w = parse_hours("Tue-Sun 12pm-3pm, 6pm-10:30pm; Mon closed")
    assert is_open(w, 1, 24) and not is_open(w, 1, 32) and is_open(w, 1, 44) and not is_open(w, 0, 24)
    assert parse_hours("Open 24 hours")[3] == (1 << 48) - 1
    for refused in ("Dinner nightly from 5", "Kitchen closes at 10, later on weekends", "Mon-Fri 11am-25pm", ""):
        assert parse_hours(refused) is None


def test_hours_parser_matches_truth_or_refuses(world):
    import pyarrow.parquet as pq
    from dining_kg.parsers.hours import parse_hours
    truth = {r["restaurant_id"]: r["week"] for r in pq.read_table(world[1] / "truth_hours.parquet").to_pylist()}
    parsed = 0
    for r in world[0]["restaurant"]:
        w = parse_hours(r["hours_text"])
        if w is not None:
            parsed += 1
            assert w == truth[r["id"]], r["hours_text"]
    assert parsed > 0.75 * len(truth)


def test_time_request_only_returns_open_and_free(world, onto):
    import pyarrow.parquet as pq
    from dining_kg.availability import SimulatedAvailability
    w = world[0]
    facts, _ = Ingestor(onto).run((l["dish_id"], l["restaurant_id"], l["line"]) for l in w["menu_line"])
    index = Index(onto, w["restaurant"], facts)
    avail = SimulatedAvailability(1, {r["id"]: r["rating"] for r in w["restaurant"]})
    index.availability = avail
    truth = {r["restaurant_id"]: r["week"] for r in pq.read_table(world[1] / "truth_hours.parquet").to_pylist()}
    platform = {r["id"]: r["on_platform"] for r in w["restaurant"]}
    got = 0
    for u in w["user"][:120]:
        for book in (False, True):
            q = Request(u["lat"], u["lon"], 10.0, day=4, slot=39, party=2, book=book)
            for r in index.recommend(index.profile(u["block_mask"], []), q):
                got += 1
                rid = r["restaurant_id"]
                if r["hours"] == "confirmed":
                    assert truth[rid][4] >> 39 & 1                   # really open Friday 19:30
                if r["bookable"]:
                    assert platform[rid] and all(avail.free(rid, 4, s, 2) for s in r["offered_slots"])
                else:
                    assert not book and not platform[rid]
    assert got > 50


def test_normalize_keeps_other_scripts_and_old_behaviour():
    assert O.normalize("Crème Brûlée — Chef's!") == "creme brulee chefs"
    assert O.normalize("Käsespätzle") == "kasespatzle"
    assert O.normalize("海老の天ぷら") == "海老の天ぷら" and O.normalize("えびグラタン") == "えびグラタン"
    from dining_kg.parsers.menu import line_key
    assert line_key("親子丼", "") != line_key("カツ丼", "")          # non-Latin lines must not collide


def test_regional_overlay_does_not_touch_the_base_ontology():
    from dining_kg.llm import menu_system_prompt
    base, jp = O.load(), O.load(overlays=("jp",))
    assert "soba" not in base.ingredients and "buckwheat" in O.mask_to_allergens(jp.mask(["soba"]))
    assert "gluten" in O.mask_to_allergens(jp.mask(["soba"]))
    assert O.BIT["buckwheat"] & (O.MEAT_BIT | O.ANIMAL_BIT | O.ALLERGEN_MASK) == 0
    assert "buckwheat" not in menu_system_prompt(base) and "buckwheat" in menu_system_prompt(jp, "JP")


# ---- evidence tiers -----------------------------------------------------------
def _facts(lines, **kw):
    from dining_kg.ingest import Ingestor
    ing = Ingestor(O.load(), **kw)
    return ing, ing.run([(i, 1, l) for i, l in enumerate(lines)])[0]


def test_evidence_is_what_the_fact_was_derived_from():
    from dining_kg.ingest import visible_to
    _, (name_only, declared, listed, blurb) = _facts([
        "Tiramisu  $9",
        "Tiramisu — mascarpone, espresso. Contains: milk, egg, gluten  $9",
        "House Slaw — Ingredients: cabbage, carrot, mayonnaise  $5",
        "Tiramisu — mascarpone, espresso  $9"])
    assert [f.evidence for f in (name_only, declared, listed, blurb)] == ["inferred", "declared", "listed", "inferred"]
    peanut, vegan = O.BIT["peanut"], O.DIETS["vegan"]
    # a known dish name is a recipe-book guess: fine for ranking and diets, not for an allergy
    assert not visible_to(name_only, peanut) and visible_to(name_only, peanut, strict=False)
    assert visible_to(declared, peanut) and visible_to(listed, peanut)
    assert not visible_to(listed, O.BIT["egg"])                       # mayonnaise
    # a diet is not an allergy: a pescatarian still sees name-inferred dishes
    assert visible_to(name_only, O.DIETS["pescatarian"], allergy=0)
    assert not visible_to(name_only, vegan, allergy=0)                 # blocked by the mask itself (milk, egg)


def test_declaration_covers_only_the_local_regime():
    from dining_kg.ingest import visible_to
    line = "Grilled Chicken — chicken, rice. Contains: none  $12"
    _, (eu,) = _facts([line])
    _, (us,) = _facts([line], default_regime="US")
    mustard, buckwheat = O.BIT["mustard"], O.BIT["buckwheat"]
    assert visible_to(eu, mustard) and not visible_to(us, mustard)    # US law does not ask about mustard
    assert visible_to(us, O.BIT["peanut"])
    assert not visible_to(eu, buckwheat) and not visible_to(us, buckwheat)   # neither regime covers it
    _, (jp,) = _facts([line], default_regime="JP")
    assert visible_to(jp, buckwheat) and not visible_to(jp, O.BIT["sesame"])


def test_learned_dish_never_becomes_allergen_evidence():
    from dining_kg.ingest import Ingestor, visible_to
    onto = O.load()
    ans = {"ingredients": ["rice", "chicken"], "allergens": [], "terms": {}, "confident": True,
           "mask": onto.mask(["rice", "chicken"])}
    ing = Ingestor(onto, resolver=lambda todo: {p.key: ans for p in todo})
    rows = [(0, 1, "Zorbo Bowl  $9"), (1, 2, "Zorbo Bowl — house special  $11")]
    ing.run(rows)
    assert ing.promote()["dishes"] == 1
    fact = ing.run([(2, 3, "Zorbo Bowl  $10")])[0][0]
    assert fact.source == "parser" and fact.evidence == "inferred"     # resolved by the parser now ...
    assert not visible_to(fact, O.BIT["peanut"])                       # ... and still not shown to an allergic diner
    assert visible_to(fact, O.BIT["peanut"], strict=False)


def test_recommender_applies_strict_mode_and_reports_filters():
    from dining_kg.recommend import Index, Profile, Request, applied_filters
    onto = O.load()
    lines = (["Tiramisu  $9", "Margherita Pizza  $12", "Caesar Salad  $10", "Pad Thai  $13"],            # names only
             [f"Plate {i} — Ingredients: rice, chicken, carrot  ${10 + i}" for i in range(4)])           # ingredient lists
    from dining_kg.ingest import Ingestor
    rows = [(r * 10 + i, r, l) for r, ls in enumerate(lines) for i, l in enumerate(ls)]
    facts, _ = Ingestor(onto).run(rows)
    rest = [{"id": r, "cuisine": "italian", "lat": 40.0, "lon": -74.0 + r * 0.001, "price_tier": 2, "rating": 4.0}
            for r in range(2)]
    index = Index(onto, rest, facts)
    sesame = O.BIT["sesame"]
    ids = lambda p, q: [r["restaurant_id"] for r in index.recommend(p, q)]
    assert ids(Profile(), Request(40.0, -74.0)) == [0, 1]
    strict = index.recommend(Profile(block_mask=sesame), Request(40.0, -74.0))        # strict by default
    assert [(r["restaurant_id"], r["evidence"], len(r["dishes"])) for r in strict] == \
        [(1, "confirmed", 3), (0, "ask_restaurant", 0)]       # no dish is vouched for at restaurant 0: none is shown
    assert ids(Profile(block_mask=sesame), Request(40.0, -74.0, ask_fallback=False)) == [1]
    # a diet is a choice: inferred facts are enough unless strict_diets asks for a printed ingredient list
    veg = Profile(block_mask=O.DIETS["pescatarian"], allergy_mask=0)
    got = index.recommend(veg, Request(40.0, -74.0, strict_diets=True))
    # restaurant 1 lists chicken in every dish; restaurant 0 has meat-free dishes but only by inference
    assert [(r["restaurant_id"], r["evidence"]) for r in got] == [(0, "ask_restaurant")]
    assert "evidence" not in index.recommend(veg, Request(40.0, -74.0))[0]
    assert 0 in ids(Profile(block_mask=sesame), Request(40.0, -74.0, strict=False))
    assert 0 in ids(Profile(block_mask=O.DIETS["pescatarian"], allergy_mask=0), Request(40.0, -74.0))
    f = applied_filters(Profile(block_mask=sesame), Request(40.0, -74.0, block_mask=O.BIT["peanut"], max_price=30), "model")
    assert f["avoid_allergens"] == [{"id": "peanut", "from": ["model"]}, {"id": "sesame", "from": ["profile"]}]
    assert f["allergen_evidence"].startswith("declaration") and f["max_price"] == 30 and f["diet"] is None


# ---- model answers: kept across vocabulary changes, batched calls ----------------
class _FakeLLM:
    """LLM with the network replaced by a canned reply; counts real calls."""
    def __new__(cls, tmp_path, reply):
        from dining_kg.llm import LLM
        llm = LLM(cache_path=tmp_path / "llm.sqlite")
        llm.calls = 0

        def chat(model, system, user, max_tokens=600):
            llm.calls += 1
            return {"content": reply(user), "prompt_tokens": 1000, "completion_tokens": 50, "latency_ms": 1.0,
                    "error": None, "cached": False}
        llm.chat = chat
        return llm


def test_menu_answer_survives_vocabulary_growth(tmp_path):
    import json
    llm = _FakeLLM(tmp_path, lambda user: json.dumps(
        {"ingredients": ["rice", "chicken"], "allergens": [], "terms": {"zorbo": "rice"}, "confident": True}))
    onto = O.load()
    m = "gpt-oss-120b"
    llm.menu(m, onto, "Zorbo Bowl", "zorbo, chicken", ["zorbo"])
    llm.menu(m, onto, "Zorbo Bowl", "zorbo, chicken", ["zorbo"])
    assert llm.calls == 1
    onto.ingredients["new_thing"] = onto.ingredients["rice"]            # the vocabulary grows
    r, ans = llm.menu(m, onto, "Zorbo Bowl", "zorbo, chicken", ["zorbo"])
    assert llm.calls == 1 and r["vocab_changed"] and ans["ingredients"] == ["rice", "chicken"]
    # an answer that left a term unmapped is asked again once the vocabulary has changed
    llm.menu(m, onto, "Other Bowl", "blarg", ["blarg"])
    onto.ingredients["newer_thing"] = onto.ingredients["rice"]
    llm.menu(m, onto, "Other Bowl", "blarg", ["blarg"])
    assert llm.calls == 3


def test_batched_menu_call_and_lost_item(tmp_path):
    import json
    from dining_kg.llm import menu_batch_system_prompt, menu_system_prompt

    def reply(user):
        items = json.loads(user)["items"]
        return json.dumps({"results": [{"id": it["id"], "ingredients": ["rice"], "allergens": ["soy"], "terms": {},
                                        "confident": True} for it in items if it["name"] != "Lost"]})
    llm = _FakeLLM(tmp_path, reply)
    onto = O.load()
    outs = llm.menu_batch("gpt-oss-120b", onto, [("A", "", []), ("Lost", "", []), ("C", "", [])])
    assert llm.calls == 1 and [a is None for _, a in outs] == [False, True, False]
    assert outs[0][1]["allergens"] == ["soy"] and round(outs[0][0]["prompt_tokens"]) == 333
    single, batch = menu_system_prompt(onto), menu_batch_system_prompt(onto)
    assert '"results"' in batch and '"results"' not in single
    assert batch.split("Ingredient vocabulary:")[1] == single.split("Ingredient vocabulary:")[1]


def test_resolver_batches_only_lines_the_model_just_reads(tmp_path):
    import json
    from dining_kg.ingest import Ingestor
    from dining_kg.llm import menu_resolver
    seen = []

    def reply(user):
        j = json.loads(user)
        seen.append(len(j["items"]) if "items" in j else 1)
        one = {"ingredients": ["rice"], "allergens": [], "terms": {"zorbo": "rice", "blarg": "rice"}, "confident": True}
        return json.dumps({"results": [dict(one, id=it["id"]) for it in j["items"]]} if "items" in j else one)
    llm = _FakeLLM(tmp_path, reply)
    onto = O.load()
    resolver = menu_resolver(llm, onto, "gpt-oss-120b", batch=20)
    ing = Ingestor(onto, resolver)
    rows = [(0, 1, "Tiramisu — mascarpone, zorbo  $9"), (1, 1, "Margherita Pizza — tomato, blarg  $12"),   # known dishes
            (2, 1, "Mystery Plate — zorbo  $9")]                                                             # unknown dish
    facts, _ = ing.run(rows)
    assert sorted(seen) == [1, 2]                         # one call for the two known dishes, one for the unknown
    assert resolver.stats["batched_lines"] == 2 and all(f.source == "llm" for f in facts)
    Ingestor(onto, resolver).run(rows)
    assert len(seen) == 2 and resolver.stats["stored"] == 3     # second ingest: every answer comes from the store


def test_ingredient_list_restaurants_do_not_disturb_the_rest_of_the_world(world, tmp_path, parser):
    import pyarrow.parquet as pq
    generate(tmp_path, restaurants=600, users=200, requests=200, seed=5, ingredient_lists=0.3)
    lines = pq.read_table(tmp_path / "menu_line.parquet").to_pylist()
    truth = pq.read_table(tmp_path / "truth_dish.parquet").to_pylist()
    base = world[0]["menu_line"]
    assert len(lines) == len(base)
    changed = {l["restaurant_id"] for l, b in zip(lines, base) if l["line"] != b["line"]}
    assert 0.15 < len(changed) / 600 < 0.45
    for l, b, t in zip(lines, base, truth):
        if l["restaurant_id"] not in changed:
            assert l["line"] == b["line"]
            continue
        p = parser.parse(l["line"])
        assert "Ingredients:" in l["line"] and "listed" in t["tags"] and p.listed
        if p.status == "resolved":                       # every ingredient is printed, so nothing can be missed
            assert t["true_mask"] & ~p.block_mask == 0


def test_timetable_with_gaps_states_only_what_is_known():
    from dining_kg.parsers.hours import week_from_timetable
    bit = lambda w, d, slot: bool(w[d] >> slot & 1)
    day = lambda *p: [dict(zip(("open", "close", "certain"), x)) for x in p]
    j = {"mon": "closed", "tue": day(("17:00", "01:00", True)), "wed": day(("17:00", None, True)),
         "thu": day((None, "22:00", True)), "fri": day(("11:30", "15:00", True), ("17:30", "23:00", True)),
         "sat": day(("17:00", "22:00", False)), "sun": "unknown"}
    sure, maybe = week_from_timetable(j)
    assert bit(sure, 1, 39) and bit(sure, 2, 1) and not bit(sure, 2, 2)       # Tuesday runs to 01:00 on Wednesday
    assert not bit(sure, 0, 39) and bit(maybe, 0, 3)                          # Monday closed; Sunday may spill over
    assert not bit(sure, 2, 39) and bit(maybe, 2, 39) and not bit(maybe, 2, 33)   # "from 5": possible after, closed before
    assert bit(maybe, 3, 43) and not bit(maybe, 3, 44) and not any(sure[3:4])     # "closes at 10"
    assert bit(sure, 4, 23) and not bit(sure, 4, 31) and not bit(maybe, 4, 31) and bit(sure, 4, 39)   # split day
    assert not bit(sure, 5, 39) and bit(maybe, 5, 39)                         # not certain that it opens on Saturday
    assert all(not (s & m) for s, m in zip(sure, maybe))
    for bad in ({}, dict(j, mon=[]), dict(j, mon=day(("25:00", "26:00", True))), dict(j, mon="shut")):
        assert week_from_timetable(bad) is None


def test_prose_hours_set_is_consistent_and_refused_by_the_parser():
    from dining_kg.parsers.hours import parse_hours
    from dining_kg.synth.hours_prose import cases
    cs = cases(300)
    assert cases(300) == cs and {c["kind"] for c in cs} == {"complete", "partial", "vague"}
    for c in cs:
        assert parse_hours(c["text"]) is None, c["text"]
        if c["kind"] != "partial" or "Weekend hours vary" not in c["text"]:
            assert parse_hours(c["structured"]) == c["week"], c["structured"]


def test_unconfirmed_hours_are_flagged_and_ranked_last(onto):
    from dining_kg.ingest import DishFact
    from dining_kg.parsers.hours import week_from_timetable
    from dining_kg.recommend import Profile
    texts = ["Daily 5pm-10pm", "Dinner nightly from 5", "Open late", "Daily 11am-3pm"]
    rest = [{"id": r, "cuisine": "italian", "lat": 40.0, "lon": -74.0 + r * 0.001, "price_tier": 2, "rating": 4.0 + r / 10,
             "hours_text": t} for r, t in enumerate(texts)]
    facts = [DishFact(r * 10 + d, r, "", f"dish {d}", 10.0, (), 0, "parser", False, "inferred") for r in range(4) for d in range(3)]
    closed_evenings = week_from_timetable({d: [{"open": "11:00", "close": "15:00", "certain": True}]
                                           for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")})
    index = Index(onto, rest, facts, {"Open late": closed_evenings})
    got = index.recommend(Profile(), Request(40.0, -74.0, day=4, slot=39))
    # 0: stated open. 1: prose, no model answer -> possible. 2: the model says closed in the evening. 3: closed.
    assert [(r["restaurant_id"], r["hours"]) for r in got] == [(0, "confirmed"), (1, "unconfirmed")]
    assert [r["restaurant_id"] for r in index.recommend(Profile(), Request(40.0, -74.0, day=4, slot=39,
                                                                           unconfirmed_hours=False))] == [0]
    assert "hours" not in index.recommend(Profile(), Request(40.0, -74.0))[0]


def test_ambiguous_statement_lines_are_settled_by_evidence_not_by_name():
    from dining_kg.parsers.merchant import Disambiguator, MerchantResolver
    mk = lambda i, cuisine, tier, lon: {"id": i, "name": "Vita", "metro": "Boston", "chain_id": -1, "lat": 42.0,
                                        "lon": lon, "cuisine": cuisine, "price_tier": tier}
    rest = [mk(0, "italian", 2, -71.00), mk(1, "italian", 2, -71.01), mk(2, "italian", 4, -71.60)]
    got = MerchantResolver(rest).resolve("TST* VITA BOSTON MA")
    assert got.status == "ambiguous" and got.candidates == (0, 1, 2)
    from dining_kg.parsers.merchant import ALL_RULES
    certain = Disambiguator(rest, {0: 9.0, 1: 12.0, 2: 48.0})
    assert certain.settle(got, (42.0, -71.001), 30.0, visited={1}).status == "cuisine"   # by default nothing is inferred
    dis = Disambiguator(rest, {0: 9.0, 1: 12.0, 2: 48.0}, rules=ALL_RULES)
    home = (42.0, -71.30)
    assert dis.settle(got, home, 60.0).status == "cuisine" and dis.settle(got, home, 60.0).cuisine == "italian"
    assert dis.settle(got, home, 60.0).tier == 0                               # the price tiers differ
    assert dis.settle(got, home, 60.0, booked={2}).restaurant_id == 2          # a reservation that day settles it
    assert (dis.settle(got, home, 10.0).restaurant_id, dis.settle(got, home, 10.0).rule) == (0, "amount")
    assert dis.settle(got, home, 30.0, visited={1}).rule == "regular"          # 2 is too expensive, 1 is a known place
    near = dis.settle(got, (42.0, -71.001), 60.0)
    assert (near.restaurant_id, near.rule) == (0, "distance")                  # the others are 4x farther or more
    assert Disambiguator(rest + [mk(3, "thai", 2, -71.02)], {}).settle(
        MerchantResolver(rest + [mk(3, "thai", 2, -71.02)]).resolve("TST* VITA BOSTON MA"), home, 60.0).status == "ambiguous"


def test_cut_off_menu_answer_is_asked_again_with_more_room(onto, tmp_path):
    from dining_kg.llm import LLM, MENU_MAX_TOKENS
    llm, calls = LLM(tmp_path / "c.sqlite"), []
    good = '{"ingredients": ["chicken", "rice"], "allergens": [], "terms": {}, "confident": true}'

    def chat(model, system, user, max_tokens=600):
        calls.append(max_tokens)
        cut = max_tokens == MENU_MAX_TOKENS
        return {"content": good[:40] if cut else good, "prompt_tokens": 100, "completion_tokens": 600 if cut else 700,
                "latency_ms": 1.0, "error": None, "cached": False}
    llm.chat = chat
    r, ans = llm.menu("gpt-oss-120b", onto, "Satay Chicken", "a very long ingredient list", [])
    assert ans and ans["ingredients"] == ["chicken", "rice"] and calls == [600, 2400]
    assert (r["prompt_tokens"], r["completion_tokens"]) == (200, 1300)          # both calls are paid for
    r, ans = llm.menu("gpt-oss-120b", onto, "Satay Chicken", "a very long ingredient list", [])
    assert ans and r["cached"] and calls == [600, 2400]                         # stored: not asked a third time


def test_only_new_places_leaves_out_known_visits(onto):
    from dining_kg.ingest import DishFact
    rest = [{"id": r, "cuisine": "italian", "lat": 40.0, "lon": -74.0 + r * 0.001, "price_tier": 2, "rating": 4.0}
            for r in range(3)]
    facts = [DishFact(r * 10 + d, r, "", f"dish {d}", 10.0, (), 0, "parser", False, "inferred") for r in range(3) for d in range(3)]
    index = Index(onto, rest, facts)
    prof = index.profile(0, [1, 1])
    assert index.recommend(prof, Request(40.0, -74.0))[0]["restaurant_id"] == 1
    assert [r["restaurant_id"] for r in index.recommend(prof, Request(40.0, -74.0, novel=True))] == [0, 2]


def test_ab_scoring_counts_what_hurts(onto):
    from dining_kg.abtest import _Score, _read_answer
    assert _read_answer('{"restaurants": [{"id": "R7", "dishes": ["D1", 2]}]}') == [(7, [1, 2])]
    assert _read_answer("sorry") is None and _read_answer('{"restaurants": [{"name": "x"}]}') is None
    truth = {1: O.BIT["peanut"], 2: 0, 3: O.MEAT_BIT}
    dish_rest, hours = {1: 7, 2: 7, 3: 8}, {7: [0] * 7, 8: [(1 << 48) - 1] * 7}
    q = {"user": {"allergens": ["peanut"], "diet": "vegetarian"}, "when": "Monday 22:30"}
    sc = _Score()
    sc.add(q, [(7, [1, 2]), (8, [3, 2]), (99, [])], truth, dish_rest, hours, {7, 8})
    o = sc.out(None)
    assert o["of_which_contain_their_allergen"] == 1 and o["allergic_requests_with_a_violation_share"] == 1.0
    assert o["diet_violating_dishes"] == 1                      # dish 3 has meat
    assert o["invented_or_misplaced_ids"] == 2                  # restaurant 99, and dish 2 listed under restaurant 8
    assert o["closed_restaurants_returned"] == 1                # restaurant 7 is closed at that time
    assert o["requests_with_a_dish_the_diner_can_eat_share"] == 1.0


def test_world_is_named_and_read_the_same_from_files(world):
    from dining_kg import store
    w = store.World(world[1])
    assert w.schema is None and w.name == world[1].name
    assert w.table("restaurant") == world[0]["restaurant"]
    assert w.column("menu_line", "line") == [l["line"] for l in world[0]["menu_line"]]
    db = store.World("pg:real_world_v2")
    assert db.schema == "real_world_v2" and db.name == "real_world_v2" and str(db) == "pg:real_world_v2"
    with pytest.raises(ValueError):
        store.World('pg:x"; drop schema y')


def test_database_gives_the_same_rows_in_the_same_order(world):
    """Needs DINING_PG_DSN; loads the small test world into its own schema and removes it."""
    import os
    from dining_kg import store
    store._env()
    if not os.environ.get(store.DSN_ENV):
        pytest.skip("no database configured")
    schema = f"test_{os.getpid()}"
    try:
        counts = store.load(world[1], schema)
        db, files = store.World(f"pg:{schema}"), store.World(world[1])
        assert set(counts) == set(store.TABLES)
        for name in store.TABLES:
            assert db.table(name) == files.table(name), name
        assert db.column("truth_dish", "price") == files.column("truth_dish", "price")
    finally:
        with store._connect() as con:
            con.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')


def test_graph_in_the_database_answers_like_the_index_in_memory(world, onto):
    """Needs DINING_PG_DSN. The same facts, filtered and ranked by SQL and by recommend.Index."""
    import os
    from dining_kg import kg, store
    from dining_kg.ingest import Ingestor
    from dining_kg.recommend import Index, Profile, Request
    store._env()
    if not os.environ.get(store.DSN_ENV):
        pytest.skip("no database configured")
    w, schema = world[0], f"test_kg_{os.getpid()}"
    ing = Ingestor(onto, default_regime="US")
    parsed = [ing.parse(l["line"]) for l in w["menu_line"]]
    ing.answers.update(kg._stored_answers(onto, "gpt-oss-120b")([p for p in parsed if p.status == "escalate"]))
    facts = [ing.fact(l["dish_id"], l["restaurant_id"], p) for l, p in zip(w["menu_line"], parsed)]
    index = Index(onto, w["restaurant"], facts)
    try:
        meta = kg.build(world[1], schema)
        assert meta["dishes"] == len(facts) and meta["restaurants"] == len(w["restaurant"])
        with store._connect() as con:
            n_edges = con.execute(f'select count(*) from "{schema}".ingredient_edge').fetchone()[0]
            assert n_edges == sum(len(i.parents) + len(i.components) for i in onto.ingredients.values())
            asked = shown = 0
            for u in w["user"][:120]:
                allergy = O.allergens_to_mask(u["allergens"])
                for strict in (True, False):
                    want = index.recommend(Profile(u["block_mask"], allergy),
                                           Request(u["lat"], u["lon"], 6.0, strict=strict, ask_fallback=False))
                    got = kg.search(con, u["lat"], u["lon"], 6.0, u["block_mask"], allergy, strict=strict, schema=schema)
                    keys = ("restaurant_id", "score", "distance_km", "safe_dishes", "dishes")
                    assert [[r[k] for k in keys] for r in got] == [[r[k] for k in keys] for r in want]
                    asked += 1; shown += len(got)
            assert asked == 240 and shown > 0
    finally:
        with store._connect() as con:
            con.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')


def test_ab2_counts_missed_restaurants_and_wrong_dishes():
    from types import SimpleNamespace
    from dining_kg.ab2 import K_REST, Tally
    peanut, milk = O.BIT["peanut"], O.BIT["milk"]
    m = SimpleNamespace(holdout={1: [10, 99]}, dish_rest={1: 10, 2: 10, 3: 11, 4: 12}, line_of={1: "a", 2: "b", 3: "c", 4: "d"},
                        truth={1: 0, 2: peanut, 3: O.MEAT_BIT, 4: 0})
    q = {"user": {"id": 1}, "suitable": {10, 11, 13}, "near": {10: 1.0, 11: 1.0, 12: 1.0, 13: 2.0}, "allergy": peanut,
         "block": peanut | O.DIETS["vegetarian"], "diet_only": O.DIETS["vegetarian"] & ~peanut, "query": "x"}
    t = Tally()
    # 10 is suitable, 12 is not, 77 is not even in reach; dish 2 has peanut, 3 has meat, 4 is listed under the wrong restaurant
    t.add(m, q, [(10, [1, 2]), (12, [3]), (77, []), (11, [4])], full={10, 12})
    o = t.out()
    assert o["slots_a_suitable_restaurant_could_fill"] == 3 and o["slots_filled_with_a_suitable_restaurant"] == 2
    assert o["missed_at_10_share"] == round(1 - 2 / 3, 4) and o["unsuitable_restaurants_returned"] == 2
    assert o["restaurants_outside_the_radius_or_invented"] == 1 and o["entries_without_a_dish"] == 1
    assert o["of_which_contain_their_allergen"] == 1 and o["diet_violating_dishes"] == 0   # dish 3 is under restaurant 12, not its own
    assert o["invented_or_misplaced_dishes"] == 2 and o["wrong_dishes"] == 3 and o["dishes_shown"] == 4
    assert o["later_visit_in_the_list_share"] == 1.0                     # restaurant 10 was visited later and is suitable
    assert o["whole_selection"] == {"suitable_restaurants": 3, "missed": 2, "missed_share": round(2 / 3, 4), "selected": 2,
                                    "unsuitable_selected": 1, "unsuitable_share_of_selected": 0.5}
    assert K_REST == 10


def _fake_embed(model, texts):
    import hashlib
    import numpy as np
    out = np.zeros((len(texts), 16), np.float32)
    for i, t in enumerate(texts):
        out[i] = np.random.default_rng(int(hashlib.sha256((model + t).encode()).hexdigest()[:12], 16)).normal(size=16)
    return out / np.linalg.norm(out, axis=1, keepdims=True)


@pytest.fixture(scope="module")
def timeline(world):
    from collections import Counter
    from dining_kg.drift import Timeline
    metro = Counter(r["metro"] for r in world[0]["restaurant"]).most_common(1)[0][0]
    make = lambda: Timeline(world[1], metro, 3, _fake_embed, ("a", "b"),
                            params={"cycles": 8, "diners": 80, "text_request_pool": 30, "crawl_budget_share": 0.1,
                                    "menu_event_per_cycle": {"tier1": 0.3, "tier2": 0.3, "tier3": 0.3, "tier4": 0.3, "chains": 0.3}})
    return make


def test_drift_answers_like_the_index_while_nothing_has_changed(timeline, onto):
    import numpy as np
    from dining_kg import drift
    tl = timeline()
    reqs = tl.step(0)
    rows = [i for i in range(tl.nv) if tl.v_born[i] == 0]
    facts, _ = Ingestor(onto, default_regime="US").run((i, int(tl.v_rest[i]), tl.v_line[i]) for i in rows)
    index = Index(onto, [dict(r, id=i) for i, r in enumerate(tl.rest)], facts)
    c = np.where(tl.src_open == 0, 0, -1)
    cfg = {"w_embed": 0.0, "w_taste": 0.0, "fallback_slots": 10, "show_inferred": 0, "max_menu_age": None}
    checked = 0
    for q in reqs:
        if q.pi:
            continue                                    # a typed request: the index would need the same reading of it
        d = q.d
        want = index.recommend(index.profile(d.block, [r for r, k in d.visits.items() for _ in range(k)], d.allergy),
                               Request(d.lat, d.lon, drift.RADIUS_KM, k=10))
        cd = tl.candidates(q, c)
        got = [(int(q.nr[i]), tl.dishes(cd, i, mode) if mode != 2 else []) for i, mode in tl.pick(cd, cfg)]
        assert [r for r, _ in got] == [r["restaurant_id"] for r in want]
        assert [ds for _, ds in got] == [r["dishes"] for r in want]
        checked += 1
    assert checked > 10


def test_drift_stale_menus_cost_and_fresh_ones_do_not(timeline):
    from dining_kg.drift import Frozen, Priority, Reference, Rule, simulate
    tl = timeline()
    res = simulate(tl, [Frozen(tl, "frozen"), Rule(tl, "rule"), Priority(tl, "priority"), Reference(tl, "informed"),
                        Reference(tl, "unlimited", unlimited=True)], show=None)
    res = json.loads(json.dumps(res, default=lambda o: o.item()))
    fresh, frozen = res["policies"]["unlimited"], res["policies"]["frozen"]
    assert fresh["dishes_no_longer_on_the_menu"] == 0 and fresh["closed_restaurants_listed"] == 0
    assert fresh["allergen_dishes_after_a_recipe_change_not_yet_crawled"] == 0
    assert frozen["dishes_no_longer_on_the_menu"] > 0                       # with a tenth of the menus crawled per cycle
    assert fresh["cumulative_shortfall"] <= 0 <= frozen["cumulative_shortfall"]
    assert sum(e["lines_changed"] for e in res["events"]) > 0
    assert all(sum(u["crawled"] for u in c["crawl"].values()) <= res["crawl_budget_per_cycle"]
               for p in ("frozen", "rule", "priority", "informed") for c in res["policies"][p]["cycles"][1:])
    tl2 = timeline()
    again = simulate(tl2, [Frozen(tl2, "frozen"), Reference(tl2, "informed")], show=None)
    assert [r["objective"] for r in again["policies"]["frozen"]["cycles"]] == [r["objective"] for r in frozen["cycles"]]


def test_drift_projection_keeps_the_budget_and_the_guards(timeline):
    from dining_kg.drift import AGES, MIN_SHARE, Agg, Harness
    tl = timeline()
    tl.step(0)
    h = Harness(tl, "x")
    new = h.project(h.cfg, {"w_embed": 5, "fallback_slots": -3, "max_menu_age": 1, "show_inferred": 1,
                            "crawl": {"tier3": 0.9, "chains": 0.0, "new": "a lot"}}, 1)
    assert abs(sum(new["crawl"].values()) - 1) < 1e-3 and min(new["crawl"].values()) >= MIN_SHARE * 0.9
    assert new["crawl"]["tier3"] <= 2.2 * h.cfg["crawl"]["tier3"]              # at most doubled, before normalising
    assert new["w_embed"] == 0.6 and new["fallback_slots"] == 6 and new["max_menu_age"] == AGES[-2] and new["show_inferred"] == 1
    h.cfg = new
    a = Agg()
    a.s["allergen_inferred"] = a.s["allergen_stale"] = 1
    assert len(h.guard(a, h.deployed(1), 1)) == 2
    h.cfg = h.project(h.cfg, {"show_inferred": 1, "max_menu_age": "none"}, 2)
    assert h.cfg["max_menu_age"] is None                                       # what the policy wants is kept
    assert h.deployed(2)["show_inferred"] == 0 and h.deployed(2)["max_menu_age"] == AGES[-3]
    assert h.deployed(1 + 5 + 1)["max_menu_age"] is None                       # the hold ends


def test_drift_loop_policies_run_and_stay_feasible(timeline):
    from dining_kg.drift import SEGMENTS, Agent, Climb, Reference, simulate
    tl = timeline()
    asked = []

    def chat(model, system, user, max_tokens):
        asked.append(json.loads(user))
        return {"error": None, "prompt_tokens": 10, "completion_tokens": 5, "content": json.dumps({
            "decisions": [{"unit": "crawl.tier3", "value": 0.9}, {"unit": "w_taste", "value": 1}, {"unit": "show_inferred", "value": 1},
                          {"unit": "max_menu_age", "value": 2}], "assessment": "x"})}
    res = simulate(tl, [Climb(tl, "climb 1", 1), Agent(tl, "agent", chat, "gpt-5.4"), Reference(tl, "informed")], show=None)
    res = json.loads(json.dumps(res, default=lambda o: o.item()))
    rows = res["policies"]["agent"]["cycles"]
    assert len(asked) == 8 and asked[3]["memory"] and "ab_effect_of_the_serving_units_change" in asked[3]["attribution"]
    assert rows[1]["ab"] and rows[1]["config"]["w_taste"] == 0.5 and rows[1]["config"]["max_menu_age"] == 8
    for name in ("climb 1", "agent"):
        for c in res["policies"][name]["cycles"]:
            assert abs(sum(c["config"]["crawl"].values()) - 1) < 1e-3 and set(c["config"]["crawl"]) == set(SEGMENTS)
            assert min(c["config"]["crawl"].values()) >= 0.02
            assert not c["of_which_backed_by_inference_only"] or c["config"]["show_inferred"]
    shown = [c["cycle"] for c in rows if c["of_which_backed_by_inference_only"]]
    assert all(c["config"]["show_inferred"] == 0 for c in rows if shown and c["cycle"] > shown[0])   # removed for good


def test_levers_frozen_shares_rank_like_drift_and_projection_is_feasible(timeline):
    import numpy as np
    from dining_kg import drift, levers
    tl = timeline()
    reqs = tl.step(0)
    c = np.where(tl.src_open == 0, 0, -1)
    same = 0
    for q in reqs:
        cd = tl.candidates(q, c)
        same += [i for i, _ in levers.pick(cd, levers.W0)] == [i for i, _ in tl.pick(cd, {**drift.START, "crawl": None})]
    assert same >= 0.97 * len(reqs)                               # the same formula written as shares (ties may differ)
    w = levers.project(levers.W0, np.array([0, 0, 0, 0, 0, 1.0]))
    assert abs(w.sum() - 1) < 1e-3 and w.min() >= 0 and w[5] <= levers.STEP + 1e-6 and w[5] > 0.1


def test_levers_cases_run_and_are_consistent(timeline):
    from dining_kg import levers
    tl = timeline()
    prices = levers.Prices(tl, {t: 0.0004 for t in tl.pool_text}, {"a": 0.13, "b": 0.02})

    def chat(model, system, user, max_tokens):
        seen = json.loads(user)
        ans = ({"decisions": [{"unit": "active", "value": 0}, {"unit": "allergic", "value": 3}, {"unit": "background_crawl", "value": 0.2}],
                "assessment": "x"} if "segments" in seen else
               {"decisions": [{"group": g, "source": "popular", "value": 0.9} for g in seen["groups"]], "assessment": "x"})
        return {"error": None, "prompt_tokens": 10, "completion_tokens": 5, "content": json.dumps(ans)}
    res = json.loads(json.dumps(levers.simulate(tl, prices, chat, "gpt-5.4", show=None), default=lambda o: o.item()))
    rank, serve = res["rank"], res["serve"]
    fr = {(f["background_crawl"], *f["treatments"].values()): f for f in serve["frontier"]}
    assert len(fr) == 192 and serve["today"] is not None and serve["today"] == fr[1.0, 2, 2, 2]
    assert serve["today"]["mean_objective"] == rank["frozen"]["mean_objective"]      # two code paths, one system
    assert fr[1.0, 3, 3, 3]["dishes_no_longer_on_the_menu"] < serve["today"]["dishes_no_longer_on_the_menu"]
    assert fr[1.0, 0, 0, 0]["mean_spend_usd"] < serve["today"]["mean_spend_usd"] < fr[1.0, 3, 3, 3]["mean_spend_usd"]
    assert fr[0.2, 2, 2, 2]["mean_spend_usd"] < fr[0.5, 2, 2, 2]["mean_spend_usd"] < serve["today"]["mean_spend_usd"]
    assert all(f["allergen_dishes"] <= serve["today"]["allergen_dishes"] + 2 for f in fr.values())   # no treatment trades safety
    assert len(serve["within_budget"]) == 14
    for p in (*serve["within_budget"], *serve["policies"].values()):
        assert p["cycles_over_budget"] == 0
    for p in serve["policies"].values():
        assert all(abs(a["levels"][s] - b["levels"][s]) <= 1 for a, b in zip(p["cycles"], p["cycles"][1:]) for s in levers.SEGS)
    agent = serve["policies"]["agent"]["cycles"]
    assert [c["background_crawl"] for c in agent[:3]] == [1.0, 0.5, 0.2] and agent[-1]["levels"] == {"low_signal": 2, "allergic": 3, "active": 0}
    for name, p in rank.items():
        for c in p["cycles"]:
            assert all(abs(sum(sh.values()) - 1) < 2e-3 for sh in c["shares"].values()), (name, c["cycle"], c["shares"])
        assert rank["hindsight, per segment"]["mean_objective"] >= p["mean_objective"] - 0.02
    step = [abs(a["shares"]["all"]["popular"] - b["shares"]["all"]["popular"]) for a, b in
            zip(rank["agent, one for all"]["cycles"], rank["agent, one for all"]["cycles"][1:])]
    assert max(step) <= levers.STEP + 1e-3 and rank["agent, one for all"]["final_shares"]["all"]["popular"] > 0.5
    assert sum(v["requests"] for v in res["traffic"].values()) == sum(c["requests"] for c in rank["frozen"]["cycles"])
