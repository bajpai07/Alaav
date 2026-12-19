"""P1: a control-room reviewer assigns a NEEDS_REVIEW case to a shelter. Written BEFORE the implementation.

One atomic transaction = the existing reserve transaction (capacity + version guards intact) with the case condition
status == NEEDS_REVIEW, plus a CASE_REVIEW_ASSIGNED audit event fired by role 'control'. REAL test table.
"""
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import SAKET


def review_case(env, key, **over):
    """A medical case: the matcher must send it to a human, never reserve."""
    st, b = env.call("POST", "/cases", dict(SAKET, medical=True, **over), headers={"idempotency-key": key})
    assert st == 201 and b["status"] == "NEEDS_REVIEW" and b["hold"] is None, b
    return b["case_id"]


def assign(env, case_id, shelter_id, note=None, role="control", pin=None, key=None):
    body = {"shelter_id": shelter_id}
    if note is not None:
        body["note"] = note
    return env.call("POST", f"/cases/{case_id}/assign", body, role=role, pin=pin,
                    headers={"idempotency-key": key} if key else None)


def counters(env, sid):
    s = env.engine.get_shelter(sid)
    return {k: s[k] for k in ("available", "held", "occupied", "out_of_service", "version")}


# ------------------------------------------------------------------ happy path
def test_reviewer_assigns_case_atomically_and_audit_says_control(flow_env, tag, evidence):
    cid = review_case(flow_env, f"{tag}-m1")
    before = counters(flow_env, "SYN-09")
    st, r = assign(flow_env, cid, "SYN-09", note="called the volunteer, OK")
    assert st == 200, r
    assert r["status"] == "IN_PROGRESS" and r["hold"]["shelter_id"] == "SYN-09" and r["hold"]["state"] == "HELD"
    assert r["hold"]["beds"] == 2
    after = counters(flow_env, "SYN-09")
    assert (after["available"], after["held"]) == (before["available"] - 2, before["held"] + 2)
    assert after["version"] == before["version"] + 1
    flow_env.engine.assert_invariant("SYN-09")
    ev = flow_env.engine.list_events(cid)
    assert [(e["type"], e["actor_role"]) for e in ev] == [
        ("CASE_ESCALATED", "system"), ("CASE_REVIEW_ASSIGNED", "control"), ("HOLD_CREATED", "system")]
    rv = ev[1]
    assert (rv["from_state"], rv["to_state"], rv["shelter_id"]) == ("NEEDS_REVIEW", "MATCHED", "SYN-09")
    assert rv["reviewer_note"] == "called the volunteer, OK"
    assert len(flow_env.scheduler.created) == 1                       # the hold expires like any other hold
    hold = flow_env.engine.get_hold(r["hold"]["hold_id"])
    assert hold["manual"] is True
    evidence.update(case=cid, shelter="SYN-09", events=[e["type"] for e in ev])


def test_reviewer_may_choose_a_special_shelter_the_matcher_never_would(flow_env, tag):
    cid = review_case(flow_env, f"{tag}-m2")
    st, r = assign(flow_env, cid, "SYN-12")                            # SPECIAL
    assert st == 200 and r["hold"]["shelter_id"] == "SYN-12"
    flow_env.engine.assert_invariant("SYN-12")


def test_cap_escalated_case_can_be_assigned_by_a_human(flow_env, tag):
    cid = review_case(flow_env, f"{tag}-m3")
    flow_env.engine.table.update_item(                                   # simulate "4 re-routes used"
        Key={"PK": f"CASE#{cid}", "SK": "META"}, UpdateExpression="SET reroutes = :r",
        ExpressionAttributeValues={":r": 4})
    st, r = assign(flow_env, cid, "SYN-09")
    assert st == 200 and r["status"] == "IN_PROGRESS"                    # the cap stops loops, not humans


# ------------------------------------------------------------------ the transaction still refuses unsafe picks
def test_fully_out_of_service_shelter_is_refused_and_nothing_changes(flow_env, tag):
    cid = review_case(flow_env, f"{tag}-m4")
    before = counters(flow_env, "SYN-07")
    st, r = assign(flow_env, cid, "SYN-07")
    assert st == 409 and r["error"]["code"] == "INSUFFICIENT_CAPACITY"
    assert counters(flow_env, "SYN-07") == before
    assert flow_env.engine.get_case(cid)["status"] == "NEEDS_REVIEW"
    assert len(flow_env.engine.list_events(cid)) == 1                    # no review event, no hold


def test_shelter_without_enough_beds_is_refused(flow_env, tag):
    st, b = flow_env.call("POST", "/cases", dict(SAKET, men=7, women=0, children=0),
                          headers={"idempotency-key": f"{tag}-m5"})
    assert b["status"] == "NEEDS_REVIEW"                                 # group of 7 > 6
    before = counters(flow_env, "SYN-05")                                # 3 free beds
    st, r = assign(flow_env, b["case_id"], "SYN-05")
    assert st == 409 and r["error"]["code"] == "INSUFFICIENT_CAPACITY" and r["error"]["details"]["requested"] == 7
    assert counters(flow_env, "SYN-05") == before
    assert flow_env.engine.get_case(b["case_id"])["status"] == "NEEDS_REVIEW"


# ------------------------------------------------------------------ illegal transitions -> structured errors
def test_only_cases_in_needs_review_can_be_assigned(flow_env, tag):
    st, auto = flow_env.call("POST", "/cases", dict(SAKET), headers={"idempotency-key": f"{tag}-m6"})
    assert auto["status"] == "IN_PROGRESS"
    before = counters(flow_env, "SYN-08")
    st, r = assign(flow_env, auto["case_id"], "SYN-08")
    assert st == 409 and r["error"]["code"] == "CASE_STATE_CONFLICT" and r["error"]["details"]["status"] == "IN_PROGRESS"
    assert counters(flow_env, "SYN-08") == before
    assert flow_env.engine.get_case(auto["case_id"])["active_hold_id"] == auto["hold"]["hold_id"]   # untouched


def test_validation_and_unknown_targets_are_structured_errors(flow_env, tag):
    cid = review_case(flow_env, f"{tag}-m7")
    assert assign(flow_env, "C-nope", "SYN-09")[1]["error"]["code"] == "CASE_NOT_FOUND"
    st, r = assign(flow_env, cid, "SYN-99")
    assert st == 404 and r["error"]["code"] == "SHELTER_NOT_FOUND"
    for body in ({}, {"shelter_id": ""}, {"shelter_id": 5}, {"shelter_id": "SYN-09", "x": 1},
                 {"shelter_id": "SYN-09", "note": "x" * 201}, {"shelter_id": "SYN-09", "note": "a\x00b"},
                 {"shelter_id": "SYN-09", "note": 7}):
        st, r = flow_env.call("POST", f"/cases/{cid}/assign", body, role="control")
        assert st == 400 and r["error"]["code"] == "VALIDATION_ERROR", (body, r)
    assert flow_env.engine.get_case(cid)["status"] == "NEEDS_REVIEW"     # bad input changed nothing


def test_zero_people_case_cannot_be_assigned(flow_env, tag):
    st, b = flow_env.call("POST", "/cases", dict(SAKET, men=0, women=0, children=0),
                          headers={"idempotency-key": f"{tag}-m8"})
    assert b["status"] == "NEEDS_REVIEW"
    st, r = assign(flow_env, b["case_id"], "SYN-09")
    assert st == 400 and r["error"]["code"] == "VALIDATION_ERROR"


def test_only_the_control_role_may_assign(flow_env, tag):
    cid = review_case(flow_env, f"{tag}-m9")
    assert assign(flow_env, cid, "SYN-09", role="volunteer")[0] == 403
    assert assign(flow_env, cid, "SYN-09", role="shelter", pin=flow_env.shelter_pin("SYN-09"))[0] in (401, 403)
    assert assign(flow_env, cid, "SYN-09", role="control", pin="0000")[0] == 401
    assert flow_env.engine.get_case(cid)["status"] == "NEEDS_REVIEW"


def test_engine_itself_rejects_a_non_control_actor(flow_env, tag):
    """Defence in depth: even if the API layer were bypassed, the engine checks the role."""
    from alaav.errors import AlaavError
    cid = review_case(flow_env, f"{tag}-m10")
    for role in ("volunteer", "shelter", "scheduler", None):
        with pytest.raises(AlaavError) as e:
            flow_env.engine.reserve(cid, "SYN-09", 2, f"{tag}-x-{role}", ["FAMILY"], now=flow_env.clock(),
                                    review={"role": role, "note": None})
        assert e.value.code == "FORBIDDEN"
    assert flow_env.engine.get_case(cid)["status"] == "NEEDS_REVIEW"


# ------------------------------------------------------------------ idempotency, concurrency, recovery
def test_double_submit_creates_one_hold(flow_env, tag):
    cid = review_case(flow_env, f"{tag}-m11")
    before = counters(flow_env, "SYN-09")
    s1, r1 = assign(flow_env, cid, "SYN-09")
    s2, r2 = assign(flow_env, cid, "SYN-09")
    assert (s1, s2) == (200, 200) and r1["hold"]["hold_id"] == r2["hold"]["hold_id"]
    assert counters(flow_env, "SYN-09")["held"] == before["held"] + 2    # beds moved once
    assert len([e for e in flow_env.engine.list_events(cid) if e["type"] == "CASE_REVIEW_ASSIGNED"]) == 1


def test_two_reviewers_racing_for_one_case_get_exactly_one_hold(flow_env, tag, evidence):
    from alaav.engine import Engine
    from alaav.flow import Flow
    cid = review_case(flow_env, f"{tag}-m12")
    targets = ["SYN-02", "SYN-05", "SYN-06", "SYN-08", "SYN-09", "SYN-11"]

    def go(sid):
        eng = Engine(flow_env.engine.table_name, flow_env.cfg.region)
        fl = Flow(eng, flow_env.scheduler, flow_env.cfg, flow_env.clock)
        try:
            fl.assign_review(cid, sid, None)
            return "ok"
        except Exception as e:                                           # noqa: BLE001
            return getattr(e, "code", repr(e))
    with ThreadPoolExecutor(6) as ex:
        out = list(ex.map(go, targets))
    assert out.count("ok") == 1 and set(out) - {"ok"} <= {"CASE_STATE_CONFLICT"}, out
    held = [s for s in targets if counters(flow_env, s)["held"] > 0]
    assert len(held) == 1                                                # only the winner's beds moved
    for s in targets:
        flow_env.engine.assert_invariant(s)
    evidence.update(outcomes=out)


def test_decline_of_a_manual_hold_returns_beds_and_goes_back_to_a_human(flow_env, tag):
    cid = review_case(flow_env, f"{tag}-m13")
    _, r = assign(flow_env, cid, "SYN-09")
    hid = r["hold"]["hold_id"]
    st, d = flow_env.shelter_call("SYN-09", f"/shelters/SYN-09/holds/{hid}/decline")
    assert st == 200 and d["result"] == "applied"
    c = flow_env.engine.get_case(cid)
    assert c["status"] == "NEEDS_REVIEW" and c["reroutes"] == 1 and "SYN-09" in c["tried_shelters"]
    assert counters(flow_env, "SYN-09")["held"] == 0
    st, r2 = assign(flow_env, cid, "SYN-08")                             # a human can try another shelter
    assert st == 200 and r2["hold"]["shelter_id"] == "SYN-08"
    for s in ("SYN-08", "SYN-09"):
        flow_env.engine.assert_invariant(s)


# ------------------------------------------------------------------ privacy of the reviewer note
def test_note_is_never_logged_and_only_control_can_read_it(flow_env, tag, capsys):
    cid = review_case(flow_env, f"{tag}-m14")
    capsys.readouterr()
    secret = "SECRETNOTE-pls-do-not-log"
    st, _ = assign(flow_env, cid, "SYN-09", note=secret)
    assert st == 200
    logged = capsys.readouterr().out
    assert logged and secret not in logged                              # structured logs exist, note is not in them
    st, ctl = flow_env.call("GET", f"/cases/{cid}", role="control")
    assert any(e.get("reviewer_note") == secret for e in ctl["events"])
    st, vol = flow_env.call("GET", f"/cases/{cid}", role="volunteer")
    assert secret not in json.dumps(vol)
    st, lst = flow_env.call("GET", "/cases", role="control")
    assert secret not in json.dumps(lst)


# ------------------------------------------------------------------ reviewer dropdown data (advisory, read-only)
def test_candidates_lists_every_shelter_with_capacity_and_matcher_reasons(flow_env, tag):
    cid = review_case(flow_env, f"{tag}-m15")
    st, r = flow_env.call("GET", f"/cases/{cid}/candidates", role="control")
    assert st == 200 and r["beds_needed"] == 2 and len(r["candidates"]) == 12
    by = {c["shelter_id"]: c for c in r["candidates"]}
    assert by["SYN-09"]["matcher_would_allow"] and by["SYN-09"]["can_hold"] and by["SYN-09"]["available"] == 7
    assert not by["SYN-12"]["matcher_would_allow"] and by["SYN-12"]["can_hold"]       # SPECIAL: human may still pick
    assert any("SPECIAL" in t for t in by["SYN-12"]["problems"])
    assert not by["SYN-07"]["can_hold"] and by["SYN-07"]["available"] == 0              # fully out of service
    assert r["candidates"][0]["matcher_would_allow"]                                    # best first
    assert flow_env.call("GET", f"/cases/{cid}/candidates", role="volunteer")[0] == 403
    st, auto = flow_env.call("POST", "/cases", dict(SAKET), headers={"idempotency-key": f"{tag}-m16"})
    st, r = flow_env.call("GET", f"/cases/{auto['case_id']}/candidates", role="control")
    assert st == 409 and r["error"]["code"] == "CASE_STATE_CONFLICT"
    assert flow_env.call("GET", "/cases/C-nope/candidates", role="control")[0] == 404
