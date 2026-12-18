"""Property-style tests (Hypothesis, dev-only). The matcher is a pure function: these must hold for ANY input."""
import copy
import json

from hypothesis import HealthCheck, given, settings, strategies as st

from alaav.eligibility import Group
from alaav.geo import haversine_km
from alaav.matcher import match

NOW = 1_800_000_000
SET = settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])

lat = st.floats(28.55, 28.70, allow_nan=False)      # compact area so most shelters are within 15 km
lng = st.floats(77.10, 77.30, allow_nan=False)


@st.composite
def clean_groups(draw):
    """Groups that SHOULD be auto-matchable: the interesting case for ranking properties."""
    kind = draw(st.sampled_from(["men", "women", "women_kids", "family", "dad_kids_family"]))
    n = draw(st.integers(1, 3))
    men, women, kids, rel = {"men": (n, 0, 0, None), "women": (0, n, 0, None), "women_kids": (0, 1, n, None),
                             "family": (1, 1, n - 1, "family"), "dad_kids_family": (1, 0, n, "family")}[kind]
    return Group(men=men, women=women, children=kids, relationship=rel, medical=False,
                 confidence=draw(st.sampled_from([0.8, 0.9, 1.0])), missing=(), lat=draw(lat), lng=draw(lng))


@st.composite
def messy_groups(draw):
    """Anything, including every review trigger."""
    located = draw(st.sampled_from([True] * 19 + [False]))
    return Group(
        men=draw(st.sampled_from([0, 0, 1, 2, 3, 5, 8])), women=draw(st.sampled_from([0, 0, 1, 1, 2, 4, 8])),
        children=draw(st.sampled_from([0, 0, 0, 1, 2, 3, 8])),
        relationship=draw(st.sampled_from([None, "family", "family", "unrelated"])),
        medical=draw(st.sampled_from([False] * 14 + [True])),
        confidence=draw(st.sampled_from([0.95, 0.9, 0.85, 0.8, 0.99, 0.79, 0.5, None])),
        missing=tuple(draw(st.sampled_from([[], [], [], [], ["landmark"], ["elderly"], ["location"], ["children"]]))),
        lat=draw(lat) if located else None, lng=draw(lng) if located else None)


groups = lambda: st.one_of(clean_groups(), clean_groups(), messy_groups())


@st.composite
def shelter_lists(draw):
    n = draw(st.integers(0, 14))
    out = []
    for i in range(n):
        cap = draw(st.sampled_from([0, 4, 10, 20, 30, 60]))
        oos = draw(st.sampled_from([0, 0, 0, 1, cap]).map(lambda v: min(v, cap)))
        held = draw(st.integers(0, cap - oos))
        occ = draw(st.integers(0, cap - oos - held))
        out.append(dict(shelter_id=f"S{draw(st.integers(0, 9999)):04d}-{i}", name=f"n{i}",
                        category=draw(st.sampled_from(["MEN", "WOMEN", "FAMILY", "SPECIAL"])),
                        lat=draw(lat), lng=draw(lng), capacity=cap, out_of_service=oos, held=held, occupied=occ,
                        available=cap - oos - held - occ, last_updated=NOW - draw(st.integers(0, 6 * 3600))))
    return out


@SET
@given(groups(), shelter_lists())
def test_deterministic_pure_and_serialisable(g, shelters):
    snapshot = copy.deepcopy(shelters)
    a, b = match(g, shelters, NOW), match(g, shelters, NOW)
    assert a == b
    assert shelters == snapshot                                    # inputs untouched
    assert json.loads(json.dumps(a)) == a


@SET
@given(groups(), shelter_lists(), st.randoms(use_true_random=False))
def test_input_order_never_changes_the_result(g, shelters, rnd):
    shuffled = shelters[:]
    rnd.shuffle(shuffled)
    assert match(g, shelters, NOW) == match(g, shuffled, NOW)


@SET
@given(groups(), shelter_lists())
def test_hard_safety_invariants_for_everything_ranked(g, shelters):
    res = match(g, shelters, NOW)
    assert res["decision"] in ("MATCHED", "NEEDS_REVIEW", "NO_MATCH")
    assert len(res["ranked"]) <= 2
    if res["decision"] != "MATCHED":
        assert res["ranked"] == []
    else:
        assert res["ranked"], "MATCHED must have at least one shelter"
    by_id = {s["shelter_id"]: s for s in shelters}
    for e in res["ranked"]:
        s = by_id[e["shelter_id"]]
        assert s["category"] != "SPECIAL"                          # never auto-assigned
        assert s["category"] in res["required_categories"]         # eligibility respected
        assert s["out_of_service"] < s["capacity"]                 # not closed
        assert s["available"] >= res["beds_needed"]                # fits
        assert e["eligible"] and e["rank"] in (1, 2)
        assert all(r["ok"] or r["code"] in ("STALE_OCCUPANCY", "LOW_CAPACITY_RISK") for r in e["reasons"])


@SET
@given(groups(), shelter_lists())
def test_review_triggers_are_never_auto_matched(g, shelters):
    res = match(g, shelters, NOW)
    total = g.men + g.women + g.children
    must_review = (g.medical or total > 6 or total == 0 or g.confidence is None or g.confidence < 0.8
                   or (g.children and not (g.men or g.women))
                   or (g.men and (g.women or g.children) and g.relationship != "family")
                   or g.lat is None or "location" in g.missing or "children" in g.missing)
    if must_review:
        assert res["decision"] == "NEEDS_REVIEW" and res["ranked"] == []


@SET
@given(groups(), shelter_lists())
def test_ranking_order_and_every_decision_has_reasons(g, shelters):
    res = match(g, shelters, NOW)
    if res["decision"] == "NEEDS_REVIEW":
        assert res["review_reasons"]
        return
    elig = [e for e in res["considered"] if e["eligible"]]
    assert sorted(e["rank"] for e in elig) == list(range(1, len(elig) + 1))
    key = lambda e: (e["stale"], round(e["distance_km"], 1), -e["available"], e["shelter_id"])
    ordered = sorted(elig, key=lambda e: e["rank"])
    assert ordered == sorted(ordered, key=key)                     # rank order == documented sort key
    for e in res["considered"]:
        assert e["reasons"], "every shelter decision must carry reasons"
        assert e["eligible"] == all(r["ok"] or r["code"] in ("STALE_OCCUPANCY", "LOW_CAPACITY_RISK")
                                    for r in e["reasons"])
        if not e["eligible"]:
            assert any(not r["ok"] for r in e["reasons"])


@SET
@given(groups(), shelter_lists())
def test_distance_reported_is_the_haversine_distance(g, shelters):
    res = match(g, shelters, NOW)
    for e in res["considered"]:
        s = next(s for s in shelters if s["shelter_id"] == e["shelter_id"])
        assert abs(e["distance_km"] - round(haversine_km(g.lat, g.lng, s["lat"], s["lng"]), 3)) < 1e-9
