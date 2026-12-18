import math

import pytest
from alaav.eligibility import Group, classify
from alaav.errors import AlaavError

LAT, LNG = 28.63, 77.22


def g(men=0, women=0, children=0, relationship=None, medical=False, confidence=0.95, missing=(), lat=LAT, lng=LNG):
    return Group(men=men, women=women, children=children, relationship=relationship, medical=medical,
                 confidence=confidence, missing=tuple(missing), lat=lat, lng=lng)


def codes(c):
    return [r["code"] for r in c["review_reasons"]]


# ----- category rules (CLAUDE.md section 8)
def test_men_only_need_men_shelter():
    c = classify(g(men=3))
    assert (c["needs_review"], c["required_categories"], c["beds_needed"]) == (False, ["MEN"], 3)


def test_women_only_may_use_women_or_family():
    c = classify(g(women=2))
    assert not c["needs_review"] and c["required_categories"] == ["WOMEN", "FAMILY"]


def test_women_with_children_may_use_women_or_family():
    c = classify(g(women=1, children=2))
    assert not c["needs_review"] and c["required_categories"] == ["WOMEN", "FAMILY"] and c["beds_needed"] == 3


def test_confirmed_family_with_men_and_women_needs_family_shelter():
    c = classify(g(men=1, women=1, children=2, relationship="family"))
    assert not c["needs_review"] and c["required_categories"] == ["FAMILY"] and c["beds_needed"] == 4


def test_man_with_children_confirmed_family_goes_to_family():
    c = classify(g(men=1, children=2, relationship="family"))
    assert not c["needs_review"] and c["required_categories"] == ["FAMILY"]


# ----- human review triggers
@pytest.mark.parametrize("rel", ["unrelated", None])
def test_mixed_men_and_women_not_confirmed_family_goes_to_human(rel):
    c = classify(g(men=1, women=1, relationship=rel))
    assert c["needs_review"] and "MIXED_GROUP_NOT_CONFIRMED_FAMILY" in codes(c)
    assert c["required_categories"] == []


def test_man_with_children_not_confirmed_family_goes_to_human():
    c = classify(g(men=1, children=1, relationship=None))
    assert c["needs_review"] and "MIXED_GROUP_NOT_CONFIRMED_FAMILY" in codes(c)


def test_children_alone():
    c = classify(g(children=2))
    assert c["needs_review"] and "CHILDREN_ALONE" in codes(c)


def test_medical_concern():
    assert "MEDICAL_CONCERN" in codes(classify(g(men=1, medical=True)))


@pytest.mark.parametrize("n,review", [(6, False), (7, True)])
def test_group_size_limit_is_more_than_six(n, review):
    c = classify(g(men=n))
    assert c["needs_review"] is review and (("GROUP_TOO_LARGE" in codes(c)) is review)


@pytest.mark.parametrize("conf,review", [(0.8, False), (0.79, True), (0.0, True), (1.0, False), (None, True)])
def test_confidence_threshold(conf, review):
    c = classify(g(men=1, confidence=conf))
    assert c["needs_review"] is review
    if review:
        assert "LOW_CONFIDENCE" in codes(c)


def test_critical_missing_fields_force_review_but_noncritical_do_not():
    assert "MISSING_CRITICAL_FIELDS" in codes(classify(g(men=1, missing=["location"])))
    assert "MISSING_CRITICAL_FIELDS" in codes(classify(g(men=1, missing=["children"])))
    assert not classify(g(men=1, missing=["landmark", "elderly"]))["needs_review"]


def test_no_gps_forces_review():
    assert "NO_LOCATION" in codes(classify(g(men=1, lat=None, lng=None)))


def test_zero_people_forces_review():
    assert "NO_PEOPLE" in codes(classify(g()))


def test_all_reasons_are_reported_not_just_the_first():
    c = classify(g(children=8, medical=True, confidence=0.5))
    assert {"CHILDREN_ALONE", "MEDICAL_CONCERN", "GROUP_TOO_LARGE", "LOW_CONFIDENCE"} <= set(codes(c))
    assert all(r["text"] for r in c["review_reasons"])


# ----- validation
@pytest.mark.parametrize("bad", [
    dict(men=-1), dict(men=1.5), dict(men=True), dict(men="2"), dict(women=-3), dict(children=10**6),
    dict(confidence=1.2), dict(confidence=-0.1), dict(confidence=float("nan")), dict(relationship="cousin"),
    dict(medical="yes"), dict(lat=91, lng=0), dict(lat=0, lng=181), dict(lat=float("nan"), lng=0),
    dict(lat=28.6, lng=None),
])
def test_invalid_input_is_a_structured_error(bad):
    kw = dict(men=1)
    kw.update(bad)
    with pytest.raises(AlaavError) as e:
        classify(g(**kw))
    assert e.value.code == "VALIDATION_ERROR"
