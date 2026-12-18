"""The eval ground truth must be well-formed AND consistent with the deterministic review rules,
otherwise the eval's 'routing correctness' number would be measuring my labelling mistakes."""
import json
from collections import Counter

from alaav.eligibility import Group, classify

DOC = json.load(open("eval/hinglish_samples.json", encoding="utf-8"))
S = DOC["samples"]


def test_fifty_unique_labelled_synthetic_samples():
    assert DOC["synthetic"] is True and "SYNTHETIC" in DOC["_label"]
    assert len(S) == 50 and len({s["id"] for s in S}) == 50 and len({s["text"] for s in S}) == 50


def test_every_required_category_is_present():
    cats = Counter(s["category"] for s in S)
    assert {"hindi", "hinglish", "english", "mixed", "typos", "vague", "injection"} <= set(cats)
    assert any(s["expected"]["medical_concern"] for s in S) and any(s["expected"]["children_alone"] for s in S)
    assert any(s["expected"]["relationship"] == "unrelated" for s in S)
    assert any(s["expected_route"] == "AUTO" for s in S) and any(s["expected_route"] == "REVIEW" for s in S)
    assert any(any(0x900 <= ord(ch) <= 0x97F for ch in s["text"]) for s in S)      # real Devanagari present


def test_labels_are_consistent_with_the_review_rules():
    for s in S:
        e = s["expected"]
        if not s["counts_scored"]:
            assert s["expected_route"] == "REVIEW" and s["category"] == "vague"
            continue
        g = Group(men=e["men"], women=e["women"], children=e["children"],
                  relationship=None if e["relationship"] == "unknown" else e["relationship"],
                  medical=e["medical_concern"], confidence=1.0, lat=28.6, lng=77.2)
        route = "REVIEW" if classify(g)["needs_review"] else "AUTO"
        assert route == s["expected_route"], (s["id"], s["text"], route)
        assert e["children_alone"] == (e["children"] > 0 and e["men"] + e["women"] == 0), s["id"]
