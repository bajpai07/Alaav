import copy
import json

import pytest
from alaav.eligibility import Group
from alaav.matcher import match
from alaav.shelters import load_shelters

NOW = 1_800_000_000
LAT, LNG = 28.6300, 77.2200


def S(sid, category="FAMILY", lat=LAT, lng=LNG, capacity=20, available=10, oos=0, ago_min=10, name=None):
    return dict(shelter_id=sid, name=name or f"Shelter {sid}", category=category, lat=lat, lng=lng,
                capacity=capacity, available=available, held=0, occupied=capacity - available - oos,
                out_of_service=oos, last_updated=NOW - ago_min * 60)


def grp(**kw):
    base = dict(men=0, women=1, children=1, relationship=None, medical=False, confidence=0.95,
                missing=(), lat=LAT, lng=LNG)
    base.update(kw)
    return Group(**base)


def ids(res):
    return [e["shelter_id"] for e in res["ranked"]]


def ev(res, sid):
    return next(e for e in res["considered"] if e["shelter_id"] == sid)


def codes(e, ok=None):
    return [r["code"] for r in e["reasons"] if ok is None or r["ok"] is ok]


# ----- eligibility of shelters
def test_special_shelter_is_never_auto_assigned_even_if_perfect():
    res = match(grp(), [S("SP", category="SPECIAL", available=20)], NOW)
    assert res["decision"] == "NO_MATCH" and res["ranked"] == []
    e = ev(res, "SP")
    assert not e["eligible"] and "SPECIAL_NEVER_AUTO" in codes(e, False)


def test_special_never_chosen_when_alternatives_exist_and_is_farther_or_closer():
    res = match(grp(), [S("SP", "SPECIAL", lat=LAT, lng=LNG), S("F1", lat=LAT + 0.05)], NOW)
    assert ids(res) == ["F1"]


def test_fully_out_of_service_shelter_is_skipped():
    res = match(grp(), [S("OOS", capacity=20, available=0, oos=20), S("OK", lat=LAT + 0.02)], NOW)
    assert ids(res) == ["OK"]
    assert "OUT_OF_SERVICE" in codes(ev(res, "OOS"), False)


def test_category_mismatch_is_rejected_with_a_readable_reason():
    res = match(grp(men=2, women=0, children=0), [S("M", "MEN"), S("W", "WOMEN"), S("F", "FAMILY")], NOW)
    assert ids(res) == ["M"]
    for sid in ("W", "F"):
        e = ev(res, sid)
        assert "CATEGORY_MISMATCH" in codes(e, False)
        assert "MEN" in next(r["text"] for r in e["reasons"] if r["code"] == "CATEGORY_MISMATCH")


def test_not_enough_beds_is_rejected_and_says_how_many():
    res = match(grp(women=2, children=3), [S("A", available=4), S("B", available=5, lat=LAT + 0.1)], NOW)
    assert ids(res) == ["B"]
    t = next(r["text"] for r in ev(res, "A")["reasons"] if r["code"] == "INSUFFICIENT_BEDS")
    assert "4" in t and "5" in t


def test_too_far_is_rejected():
    res = match(grp(), [S("FAR", lat=LAT + 0.3)], NOW)                   # ~33 km
    assert res["decision"] == "NO_MATCH" and "TOO_FAR" in codes(ev(res, "FAR"), False)


# ----- ranking: distance, then beds, then shelter_id
def test_closer_shelter_ranks_first():
    res = match(grp(), [S("NEAR", lat=LAT + 0.01), S("MID", lat=LAT + 0.03), S("FAR", lat=LAT + 0.06)], NOW)
    assert ids(res) == ["NEAR", "MID"]                                     # top 2 only
    assert [ev(res, s)["rank"] for s in ("NEAR", "MID", "FAR")] == [1, 2, 3]


def test_equal_distance_more_available_beds_wins():
    res = match(grp(), [S("A", available=5), S("B", available=9), S("C", available=7)], NOW)
    assert ids(res) == ["B", "C"]


def test_full_tie_is_broken_by_shelter_id():
    res = match(grp(), [S("Z"), S("M"), S("A")], NOW)
    assert ids(res) == ["A", "M"]


def test_distance_within_100m_is_a_tie_so_beds_decide():
    res = match(grp(), [S("A", lat=LAT + 0.0002, available=4), S("B", lat=LAT + 0.0003, available=8)], NOW)
    assert ids(res) == ["B", "A"]


def test_stale_occupancy_is_demoted_below_fresh_even_when_closer():
    res = match(grp(), [S("STALE", lat=LAT + 0.001, ago_min=130), S("FRESH", lat=LAT + 0.05, ago_min=5)], NOW)
    assert ids(res) == ["FRESH", "STALE"]
    assert "STALE_OCCUPANCY" in codes(ev(res, "STALE"))
    assert ev(res, "STALE")["stale"] is True and ev(res, "FRESH")["stale"] is False


def test_staleness_boundary_is_strictly_more_than_two_hours():
    res = match(grp(), [S("EXACT", ago_min=120), S("OVER", ago_min=121, lat=LAT - 0.001)], NOW)
    assert ev(res, "EXACT")["stale"] is False and ev(res, "OVER")["stale"] is True


def test_low_capacity_is_flagged_but_not_a_rejection():
    res = match(grp(women=1, children=0), [S("LOW", available=2)], NOW)
    assert ids(res) == ["LOW"] and "LOW_CAPACITY_RISK" in codes(ev(res, "LOW"))


# ----- review / no match
def test_review_cases_return_no_shelters_at_all():
    res = match(grp(men=1, women=1, children=0, relationship="unrelated"), [S("F")], NOW)
    assert res["decision"] == "NEEDS_REVIEW" and res["ranked"] == [] and res["considered"] == []
    assert res["review_reasons"] and "MIXED_GROUP_NOT_CONFIRMED_FAMILY" in [r["code"] for r in res["review_reasons"]]


def test_no_shelters_at_all_is_no_match():
    res = match(grp(), [], NOW)
    assert res["decision"] == "NO_MATCH" and "no eligible shelter" in res["explanation"].lower()


# ----- explanation
def test_explanation_names_shelter_distance_beds_and_freshness():
    res = match(grp(), [S("A", lat=LAT + 0.018, available=4, ago_min=8, name="Shelter A")], NOW)
    exp = res["ranked"][0]["explanation"]
    assert exp.startswith("Shelter A:") and "family eligible" in exp
    assert "km" in exp and "4 beds available" in exp and "updated 8 min ago" in exp
    assert res["explanation"].startswith("1. Shelter A") or "Shelter A" in res["explanation"]


# ----- purity
def test_does_not_mutate_inputs_and_is_json_serialisable():
    shelters = [S("A"), S("B", "MEN")]
    g = grp()
    before = copy.deepcopy(shelters)
    r1 = match(g, shelters, NOW)
    assert shelters == before
    assert json.loads(json.dumps(r1)) == r1


def test_input_order_does_not_matter():
    shelters = [S(c, lat=LAT + i * 0.0001, available=3 + i) for i, c in enumerate("ABCDEF")]
    a = match(grp(), shelters, NOW)
    b = match(grp(), list(reversed(shelters)), NOW)
    assert a == b


def test_same_input_same_output_100_times():
    shelters = [S(c, lat=LAT + (i % 3) * 0.01) for i, c in enumerate("ABCDEFGH")]
    first = json.dumps(match(grp(), shelters, NOW), sort_keys=True)
    assert all(json.dumps(match(grp(), shelters, NOW), sort_keys=True) == first for _ in range(100))


# ----- the synthetic data file
def data():
    return load_shelters("data/shelters.json", now=NOW)


def test_data_men_near_kashmere_gate():
    res = match(grp(men=2, women=0, children=0, lat=28.6675, lng=77.2290), data(), NOW)
    assert res["decision"] == "MATCHED"
    assert ids(res)[0] == "SYN-01"
    assert "SYN-07" not in ids(res) and "OUT_OF_SERVICE" in codes(ev(res, "SYN-07"), False)
    assert "SYN-12" not in ids(res) and "SPECIAL_NEVER_AUTO" in codes(ev(res, "SYN-12"), False)
    assert "STALE_OCCUPANCY" in codes(ev(res, "SYN-03"))


def test_data_woman_and_child_near_saket():
    res = match(grp(women=1, children=1, lat=28.524, lng=77.206), data(), NOW)
    assert ids(res)[0] == "SYN-09" and ids(res)[1] == "SYN-08"
    assert all(ev(res, i)["category"] in ("WOMEN", "FAMILY") for i in ids(res))


def test_data_every_scenario_never_returns_special_or_empty_shelter():
    for lat, lng in [(28.6675, 77.229), (28.524, 77.206), (28.588, 77.25), (28.738, 77.114), (28.592, 77.046)]:
        for kw in (dict(men=2, women=0, children=0), dict(women=1, children=2), dict(men=1, women=1, children=1,
                                                                                    relationship="family")):
            res = match(grp(lat=lat, lng=lng, **kw), data(), NOW)
            for e in res["ranked"]:
                assert e["category"] != "SPECIAL" and e["available"] >= res["beds_needed"]
