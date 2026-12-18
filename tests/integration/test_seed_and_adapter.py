"""Seeding is idempotent and the matcher can run on shelters read back from DynamoDB (alaav-test)."""
import json
from pathlib import Path

import pytest
from alaav.errors import AlaavError

from alaav.eligibility import Group
from alaav.matcher import match
from alaav.seed import seed_shelters
from alaav.shelters import load_shelters

DATA = Path("data/shelters.json")
FIELDS = ("shelter_id", "name", "category", "lat", "lng", "capacity", "available", "held", "occupied",
          "out_of_service")


def test_seed_creates_all_shelters_and_roles_and_never_stores_plain_pins(flow_env):
    e = flow_env.engine
    got = {s["shelter_id"]: s for s in e.list_shelters()}
    assert len(got) == 12 and all(s["synthetic"] is True for s in got.values())
    raw = json.dumps([e.get_shelter(i) for i in got]) + json.dumps(e._get("ROLE#control"))
    for s in flow_env.seed["shelters"]:
        assert s["demo_pin"] not in json.dumps(e.get_shelter(s["shelter_id"]))   # only hashes in the table
    assert "9753" not in raw and e._get("ROLE#control")["pin_hash"]


def test_seed_twice_is_idempotent(flow_env):
    e = flow_env.engine
    before = sorted(e.list_shelters(), key=lambda s: s["shelter_id"])
    r = seed_shelters(e, DATA, now=flow_env.clock())
    after = sorted(e.list_shelters(), key=lambda s: s["shelter_id"])
    assert r == {"created": 0, "updated": 12, "counters_reset": 0}
    assert [{k: s[k] for k in FIELDS} for s in before] == [{k: s[k] for k in FIELDS} for s in after]


def test_reseeding_does_not_wipe_live_counters_unless_forced(flow_env):
    e = flow_env.engine
    flow_env.call("POST", "/cases", dict(men=0, women=1, children=1, relationship=None, confidence=0.9,
                                         lat=28.524, lng=77.206))
    held_before = e.get_shelter("SYN-09")["held"]
    assert held_before == 2
    seed_shelters(e, DATA, now=flow_env.clock())
    assert e.get_shelter("SYN-09")["held"] == 2                      # preserved
    with pytest.raises(AlaavError) as ei:                            # forced reset is refused while holds exist
        seed_shelters(e, DATA, now=flow_env.clock(), force_counters=True)
    assert ei.value.code == "ACTIVE_HOLDS_EXIST" and e.get_shelter("SYN-09")["held"] == 2
    e.assert_invariant("SYN-09")
    flow_env.call("POST", "/admin/reset-night", role="control")      # the supported way: deletes holds too
    r = seed_shelters(e, DATA, now=flow_env.clock(), force_counters=True)
    assert r["counters_reset"] == 12 and e.get_shelter("SYN-09")["held"] == 0
    e.assert_invariant("SYN-09")


def test_matcher_on_shelters_read_from_dynamodb_equals_matcher_on_file(flow_env):
    e, now = flow_env.engine, flow_env.clock()
    g = Group(women=1, children=1, confidence=0.95, lat=28.524, lng=77.206)
    from_db = match(g, e.list_shelters(), now)
    from_file = match(g, load_shelters(DATA, now=now), now)
    # same decision, same ranking, same reasons (only last_updated rounding could differ: same `now` here)
    assert from_db["decision"] == "MATCHED"
    assert [x["shelter_id"] for x in from_db["ranked"]] == [x["shelter_id"] for x in from_file["ranked"]]
    assert [x["shelter_id"] for x in from_db["ranked"]][:2] == ["SYN-09", "SYN-08"]
    assert from_db["ranked"][0]["reasons"] == from_file["ranked"][0]["reasons"]


def test_adapter_returns_no_pin_fields_and_matcher_never_sees_them(flow_env):
    for s in flow_env.engine.list_shelters():
        assert not any("pin" in k.lower() for k in s)
