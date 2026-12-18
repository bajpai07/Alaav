import json
from pathlib import Path

from alaav.eligibility import CATEGORIES
from alaav.shelters import load_shelters

PATH = "data/shelters.json"
NOW = 1_800_000_000


def test_file_is_labelled_synthetic_everywhere():
    raw = json.loads(Path(PATH).read_text(encoding="utf-8"))
    assert raw["synthetic"] is True and "SYNTHETIC" in raw["_label"] and "SIMULATED" in raw["_label"]
    assert all(s["name"].startswith("SYNTHETIC") for s in raw["shelters"])


def test_ten_to_twelve_unique_shelters_in_delhi_area_with_valid_fields():
    sh = load_shelters(PATH, now=NOW)
    assert 10 <= len(sh) <= 12
    assert len({s["shelter_id"] for s in sh}) == len(sh)
    for s in sh:
        assert s["category"] in CATEGORIES
        assert 28.40 <= s["lat"] <= 28.90 and 76.85 <= s["lng"] <= 77.40, s["shelter_id"]


def test_capacity_invariant_holds_for_every_shelter_and_nothing_is_negative():
    for s in load_shelters(PATH, now=NOW):
        assert s["available"] + s["held"] + s["occupied"] + s["out_of_service"] == s["capacity"]
        assert min(s["available"], s["held"], s["occupied"], s["out_of_service"]) >= 0


def test_data_covers_the_cases_the_matcher_must_handle():
    sh = load_shelters(PATH, now=NOW)
    cats = {s["category"] for s in sh}
    assert cats == {"MEN", "WOMEN", "FAMILY", "SPECIAL"}
    assert any(s["out_of_service"] >= s["capacity"] for s in sh)             # a closed one
    assert any(NOW - s["last_updated"] > 7200 for s in sh)                   # a stale one
