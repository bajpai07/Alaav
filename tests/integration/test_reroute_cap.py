"""Re-route cap (CLAUDE.md section 6): enforced INSIDE the DynamoDB transactions, on the case item."""
import pytest
from alaav.engine import MAX_REROUTES
from alaav.errors import AlaavError

FAMILY = ["FAMILY", "WOMEN"]
SHELTER = lambda sid: {"role": "shelter", "shelter_id": sid}


def test_cap_constant_is_three():
    assert MAX_REROUTES == 3


def test_fourth_decline_escalates_case_inside_the_same_transaction(engine, shelter, new_case, uid, evidence):
    sids = [shelter(capacity=5) for _ in range(5)]
    cid = new_case()
    statuses = []
    for i in range(4):
        h = engine.reserve(cid, sids[i], 1, uid("K"), FAMILY)["hold_id"]
        engine.transition(h, "DECLINED", SHELTER(sids[i]))
        c = engine.get_case(cid)
        statuses.append((c["reroutes"], c["status"]))
    evidence["reroutes_and_status_after_each_decline"] = statuses
    assert statuses == [(1, "MATCHED"), (2, "MATCHED"), (3, "MATCHED"), (4, "NEEDS_REVIEW")]
    c = engine.get_case(cid)
    assert set(c["tried_shelters"]) == set(sids[:4]) and "active_hold_id" not in c
    assert c["GSI1PK"] == "STATUS#NEEDS_REVIEW"
    evts = [(e["type"], e["to_state"]) for e in engine.list_events(cid)]
    assert evts[-2:] == [("HOLD_TRANSITION", "DECLINED"), ("CASE_ESCALATED", None)]
    # beds from all four holds were returned atomically
    for sid in sids[:4]:
        assert engine.get_shelter(sid)["available"] == 5


def test_reserve_transaction_itself_refuses_when_cap_is_exceeded(engine, shelter, new_case, uid):
    """Bypass every application-level check: force a reservable-looking case with reroutes > cap and hand a
    reserve straight to DynamoDB. The transaction condition on the CASE item must refuse it."""
    sid, cid = shelter(capacity=5), new_case()
    engine.table.update_item(Key={"PK": f"CASE#{cid}", "SK": "META"},
                             UpdateExpression="SET reroutes = :r, #s = :m",
                             ExpressionAttributeNames={"#s": "status"},
                             ExpressionAttributeValues={":r": MAX_REROUTES + 1, ":m": "MATCHED"})
    with pytest.raises(AlaavError) as e:
        engine.reserve(cid, sid, 1, uid("K"), FAMILY)
    assert e.value.code == "REROUTE_CAP_EXCEEDED"
    assert engine.get_shelter(sid)["available"] == 5 and engine.list_holds_consistent(sid) == []


def test_case_at_exactly_the_cap_may_still_reserve(engine, shelter, new_case, uid):
    sid, cid = shelter(capacity=5), new_case()
    engine.table.update_item(Key={"PK": f"CASE#{cid}", "SK": "META"},
                             UpdateExpression="SET reroutes = :r, #s = :m",
                             ExpressionAttributeNames={"#s": "status"},
                             ExpressionAttributeValues={":r": MAX_REROUTES, ":m": "MATCHED"})
    assert engine.reserve(cid, sid, 1, uid("K"), FAMILY)["ok"]


def test_expiry_also_counts_as_a_reroute_and_records_the_shelter(engine, shelter, new_case, uid):
    sid, cid, t0 = shelter(), new_case(), 1_000_000
    r = engine.reserve(cid, sid, 1, uid("K"), FAMILY, now=t0, hold_seconds=10)
    engine.transition(r["hold_id"], "EXPIRED", {"role": "scheduler"}, expected_version=r["version"], now=t0 + 11)
    c = engine.get_case(cid)
    assert c["reroutes"] == 1 and sid in c["tried_shelters"]


def test_operator_cancel_does_not_count_as_a_reroute(engine, shelter, new_case, uid):
    sid, cid = shelter(), new_case()
    h = engine.reserve(cid, sid, 1, uid("K"), FAMILY)["hold_id"]
    engine.transition(h, "CANCELLED", {"role": "operator"})
    c = engine.get_case(cid)
    assert c["reroutes"] == 0 and "tried_shelters" not in c
