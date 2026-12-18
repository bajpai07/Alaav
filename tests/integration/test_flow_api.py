"""Case flow end to end through the API handler, on the REAL test table (scheduler is a recording fake;
the real EventBridge Scheduler is exercised by scripts/smoke_test.py against the deployed stack)."""
import json

import pytest
from conftest import SAKET


def create(env, key, **over):
    body = dict(SAKET, **over)
    return env.call("POST", "/cases", body, headers={"idempotency-key": key})


def active_hold(env, case_id):
    c = env.engine.get_case(case_id)
    return env.engine.get_hold(c["active_hold_id"])


# ------------------------------------------------------------------ happy path
def test_create_case_matches_reserves_top_shelter_and_schedules_expiry(flow_env, tag, evidence):
    st, body = create(flow_env, f"{tag}-a")
    assert st == 201, body
    assert body["status"] == "IN_PROGRESS" and body["decision"] == "MATCHED"
    assert body["hold"]["shelter_id"] == "SYN-09" and body["hold"]["beds"] == 2 and body["hold"]["state"] == "HELD"
    assert "straight-line" in body["explanation"] and "beds available" in body["explanation"]
    s = flow_env.engine.get_shelter("SYN-09")
    assert (s["held"], s["available"]) == (2, 5)                         # 20 cap - 1 oos - 12 occ - 2 held
    flow_env.engine.assert_invariant("SYN-09")
    sch = flow_env.scheduler.created
    assert len(sch) == 1 and sch[0]["Name"] == f"alaav-hold-{body['hold']['hold_id']}"
    assert json.loads(sch[0]["Target"]["Input"]) == {"hold_id": body["hold"]["hold_id"], "expected_version": 1}
    assert body["hold"]["expires_at"] == flow_env.clock() + 90
    evidence.update(case=body["case_id"], shelter=body["hold"]["shelter_id"], explanation=body["explanation"])


def test_get_case_shows_plan_hold_and_audit_timeline(flow_env, tag):
    _, c = create(flow_env, f"{tag}-b")
    st, got = flow_env.call("GET", f"/cases/{c['case_id']}")
    assert st == 200 and got["case"]["status"] == "IN_PROGRESS"
    assert got["hold"]["shelter_id"] == "SYN-09"
    assert [e["type"] for e in got["events"]] == ["HOLD_CREATED"]
    assert got["plan"]["ranked"][0]["shelter_id"] == "SYN-09" and len(got["plan"]["ranked"]) == 2
    assert flow_env.call("GET", "/cases/C-doesnotexist")[0] == 404


def test_list_cases_uses_status_index_and_needs_control_role(flow_env, tag):
    create(flow_env, f"{tag}-c")
    assert flow_env.call("GET", "/cases", role="volunteer")[0] == 403
    import time
    for _ in range(20):                                # GSI is eventually consistent
        st, body = flow_env.call("GET", "/cases", role="control")
        if body and body["cases"]:
            break
        time.sleep(0.5)
    assert st == 200 and len(body["cases"]) == 1 and body["cases"][0]["status"] == "IN_PROGRESS"


def test_accept_confirms_and_moves_beds_to_occupied(flow_env, tag):
    _, c = create(flow_env, f"{tag}-d")
    hid = c["hold"]["hold_id"]
    st, r = flow_env.shelter_call("SYN-09", f"/shelters/SYN-09/holds/{hid}/accept")
    assert st == 200 and r["result"] == "applied" and r["state"] == "CONFIRMED"
    s = flow_env.engine.get_shelter("SYN-09")
    assert (s["held"], s["occupied"]) == (0, 14)
    assert flow_env.engine.get_case(c["case_id"])["status"] == "IN_PROGRESS"
    st, r2 = flow_env.shelter_call("SYN-09", f"/shelters/SYN-09/holds/{hid}/accept")      # duplicate delivery
    assert st == 200 and r2["result"] == "noop"
    flow_env.engine.assert_invariant("SYN-09")


# ------------------------------------------------------------------ decline / re-route
def test_decline_returns_beds_and_reroutes_to_next_shelter_excluding_the_decliner(flow_env, tag, evidence):
    _, c = create(flow_env, f"{tag}-e")
    h1 = c["hold"]["hold_id"]
    st, r = flow_env.shelter_call("SYN-09", f"/shelters/SYN-09/holds/{h1}/decline")
    assert st == 200 and r["result"] == "applied"
    assert r["reroute"]["outcome"] == "HELD" and r["reroute"]["hold"]["shelter_id"] == "SYN-08"
    assert flow_env.engine.get_shelter("SYN-09")["held"] == 0           # beds came back
    case = flow_env.engine.get_case(c["case_id"])
    assert case["status"] == "IN_PROGRESS" and case["reroutes"] == 1 and "SYN-09" in case["tried_shelters"]
    types = [(e["type"], e["to_state"]) for e in flow_env.engine.list_events(c["case_id"])]
    assert types == [("HOLD_CREATED", "HELD"), ("HOLD_TRANSITION", "DECLINED"), ("HOLD_CREATED", "HELD")]
    assert len(flow_env.scheduler.created) == 2                          # one schedule per hold
    for sid in ("SYN-08", "SYN-09"):
        flow_env.engine.assert_invariant(sid)
    evidence["route"] = ["SYN-09 declined", "SYN-08 held"]


def test_decline_twice_is_a_noop_and_does_not_reroute_twice(flow_env, tag):
    _, c = create(flow_env, f"{tag}-f")
    h1 = c["hold"]["hold_id"]
    flow_env.shelter_call("SYN-09", f"/shelters/SYN-09/holds/{h1}/decline")
    st, r = flow_env.shelter_call("SYN-09", f"/shelters/SYN-09/holds/{h1}/decline")
    assert st == 200 and r["result"] == "noop" and "reroute" not in r
    assert flow_env.engine.get_case(c["case_id"])["reroutes"] == 1
    assert len(flow_env.engine.list_events(c["case_id"])) == 3


def test_three_reroutes_then_escalate_to_needs_review(flow_env, tag, evidence):
    _, c = create(flow_env, f"{tag}-g")
    cid, route, last = c["case_id"], [c["hold"]["shelter_id"]], c
    for i in range(4):
        hold = active_hold(flow_env, cid)
        st, r = flow_env.shelter_call(hold["shelter_id"], f"/shelters/{hold['shelter_id']}/holds/{hold['hold_id']}/decline")
        assert st == 200, r
        if i < 3:
            assert r["reroute"]["outcome"] == "HELD"
            route.append(r["reroute"]["hold"]["shelter_id"])
        else:
            assert r["reroute"]["outcome"] == "ESCALATED" and r["reroute"]["reason"] == "REROUTE_CAP_EXCEEDED"
    case = flow_env.engine.get_case(cid)
    assert case["status"] == "NEEDS_REVIEW" and case["reroutes"] == 4 and "active_hold_id" not in case
    assert len(set(route)) == 4                                           # never the same shelter twice
    evts = [e["type"] for e in flow_env.engine.list_events(cid)]
    assert evts.count("HOLD_CREATED") == 4 and evts[-1] == "CASE_ESCALATED"
    for s in flow_env.engine.list_shelters():
        assert s["held"] == 0
        flow_env.engine.assert_invariant(s["shelter_id"])
    evidence.update(route=route, final_status=case["status"], reroutes=case["reroutes"])


# ------------------------------------------------------------------ expiry (stale-guard as before)
def test_expiry_event_expires_hold_and_reroutes(flow_env, tag):
    _, c = create(flow_env, f"{tag}-h")
    h1 = c["hold"]
    flow_env.clock.advance(91)
    out = flow_env.flow.expire(h1["hold_id"], 1)
    assert out["result"] == "applied" and out["reroute"]["hold"]["shelter_id"] == "SYN-08"
    assert flow_env.engine.get_hold(h1["hold_id"])["state"] == "EXPIRED"
    assert flow_env.engine.get_shelter("SYN-09")["held"] == 0


def test_late_expiry_event_cannot_release_an_accepted_hold(flow_env, tag):
    _, c = create(flow_env, f"{tag}-i")
    hid = c["hold"]["hold_id"]
    flow_env.shelter_call("SYN-09", f"/shelters/SYN-09/holds/{hid}/accept")
    flow_env.clock.advance(500)
    out = flow_env.flow.expire(hid, 1)                                   # stale event from the original schedule
    assert out["result"] == "noop"
    assert flow_env.engine.get_hold(hid)["state"] == "CONFIRMED"
    assert flow_env.engine.get_shelter("SYN-09")["occupied"] == 14
    assert flow_env.engine.get_case(c["case_id"])["reroutes"] == 0


def test_expiry_event_for_deleted_hold_is_a_noop(flow_env):
    assert flow_env.flow.expire("H-gone", 1)["result"] == "noop"


def test_sweeper_expires_holds_whose_schedule_never_fired(flow_env, tag):
    flow_env.scheduler.fail = True                                       # scheduler down: hold still created
    st, c = create(flow_env, f"{tag}-j")
    assert st == 201 and c["hold"]["expiry_scheduled"] is False
    flow_env.scheduler.fail = False
    flow_env.clock.advance(95)
    out = flow_env.flow.sweep()
    assert out["expired"] == 1
    case = flow_env.engine.get_case(c["case_id"])
    assert case["status"] == "IN_PROGRESS" and case["reroutes"] == 1 and case["active_hold_id"] != c["hold"]["hold_id"]


def test_sweeper_replans_a_case_stuck_without_a_hold(flow_env, tag):
    _, c = create(flow_env, f"{tag}-k")
    hid = c["hold"]["hold_id"]
    # crash window: decline committed, process died before re-reserving
    flow_env.engine.transition(hid, "DECLINED", {"role": "shelter", "shelter_id": "SYN-09"})
    assert flow_env.engine.get_case(c["case_id"])["status"] == "MATCHED"
    flow_env.clock.advance(40)
    import time
    for _ in range(20):                                                  # GSI1 is eventually consistent
        out = flow_env.flow.sweep()
        if out["replanned"]:
            break
        time.sleep(0.5)
    assert out["replanned"] == 1
    case = flow_env.engine.get_case(c["case_id"])
    assert case["status"] == "IN_PROGRESS" and active_hold(flow_env, c["case_id"])["shelter_id"] == "SYN-08"


# ------------------------------------------------------------------ never trust cached capacity
def test_stale_capacity_view_falls_through_to_the_next_candidate(flow_env, tag, monkeypatch):
    e = flow_env.engine
    real = e.list_shelters()                                             # snapshot says SYN-09 has beds
    e.table.update_item(Key={"PK": "SHELTER#SYN-09", "SK": "META"},      # ...but reality: it just filled up
                        UpdateExpression="SET available = :z, occupied = occupied + available",
                        ExpressionAttributeValues={":z": 0})
    monkeypatch.setattr(e, "list_shelters", lambda: real)
    st, c = create(flow_env, f"{tag}-l")
    assert st == 201 and c["hold"]["shelter_id"] == "SYN-08"             # transaction refused SYN-09, flow moved on


def test_no_eligible_shelter_escalates_with_reason(flow_env, tag):
    for s in flow_env.engine.list_shelters():
        flow_env.engine.table.update_item(Key={"PK": f"SHELTER#{s['shelter_id']}", "SK": "META"},
                                          UpdateExpression="SET available = :z, occupied = occupied + available",
                                          ExpressionAttributeValues={":z": 0})
    st, c = create(flow_env, f"{tag}-m")
    assert st == 201 and c["status"] == "NEEDS_REVIEW" and c["decision"] == "NO_MATCH" and c["hold"] is None
    assert "escalate" in c["explanation"].lower()
    assert flow_env.engine.list_events(c["case_id"])[-1]["type"] == "CASE_ESCALATED"


@pytest.mark.parametrize("over,code", [
    (dict(medical=True), "MEDICAL_CONCERN"),
    (dict(men=1, women=1, children=0, relationship="unrelated"), "MIXED_GROUP_NOT_CONFIRMED_FAMILY"),
    (dict(men=0, women=0, children=2), "CHILDREN_ALONE"),
    (dict(men=7, women=0, children=0), "GROUP_TOO_LARGE"),
    (dict(confidence=0.5), "LOW_CONFIDENCE"),
])
def test_sensitive_cases_escalate_and_never_get_a_hold(flow_env, tag, over, code):
    st, c = create(flow_env, f"{tag}-n-{code}", **over)
    assert st == 201 and c["status"] == "NEEDS_REVIEW" and c["decision"] == "NEEDS_REVIEW" and c["hold"] is None
    assert code in [r["code"] for r in c["review_reasons"]]
    assert flow_env.scheduler.created == []
    assert all(s["held"] == 0 for s in flow_env.engine.list_shelters())


# ------------------------------------------------------------------ idempotency / validation
def test_duplicate_submit_with_same_idempotency_key_creates_one_case_and_one_hold(flow_env, tag):
    results = [create(flow_env, f"{tag}-o") for _ in range(5)]
    assert results[0][0] == 201 and all(st == 200 for st, _ in results[1:])
    assert len({b["case_id"] for _, b in results}) == 1
    assert len({b["hold"]["hold_id"] for _, b in results}) == 1
    assert flow_env.engine.get_shelter("SYN-09")["held"] == 2
    assert len(flow_env.scheduler.created) == 1


@pytest.mark.parametrize("bad", [
    dict(men=-1), dict(men="2"), dict(lat=200), dict(lat=None), dict(relationship="cousin"),
    dict(unknown_field=1), dict(landmark="x" * 200), dict(missing="location"), dict(medical="yes"),
])
def test_invalid_case_input_is_400_with_structured_error_and_creates_nothing(flow_env, tag, bad):
    st, body = create(flow_env, f"{tag}-p", **bad)
    assert st == 400 and body["ok"] is False and body["error"]["code"] == "VALIDATION_ERROR"
    assert flow_env.engine.list_events(f"C-{tag}-p") == [] and flow_env.engine.get_case(f"C-{tag}-p") is None


def test_malformed_and_oversized_bodies(flow_env, tag):
    assert flow_env.call("POST", "/cases", "{not json", headers={"idempotency-key": f"{tag}-q"})[0] == 400
    assert flow_env.call("POST", "/cases", "[1,2]", headers={"idempotency-key": f"{tag}-q"})[0] == 400
    assert flow_env.call("POST", "/cases", "x" * 10_000, headers={"idempotency-key": f"{tag}-q"})[0] == 413
    assert flow_env.call("POST", "/cases", dict(SAKET), headers={"idempotency-key": "bad key!"})[0] == 400


def test_location_is_stored_coarsely(flow_env, tag):
    _, c = create(flow_env, f"{tag}-r", lat=28.5241234, lng=77.2064321)
    case = flow_env.engine.get_case(c["case_id"])
    assert (case["input"]["lat"], case["input"]["lng"]) == (28.524, 77.206)


# ------------------------------------------------------------------ security / privacy
def test_endpoints_require_the_right_role_and_pin(flow_env, tag):
    h = {"idempotency-key": f"{tag}-s"}
    assert flow_env.call("POST", "/cases", dict(SAKET), role=None, headers=h)[0] == 401
    assert flow_env.call("POST", "/cases", dict(SAKET), pin="0000", headers=h)[0] == 401
    assert flow_env.call("POST", "/cases", dict(SAKET), role="shelter", pin="1109", headers=h)[0] == 403
    assert flow_env.call("GET", "/shelters", role="volunteer")[0] == 200
    assert flow_env.call("POST", "/admin/reset-night", role="volunteer")[0] == 403
    assert flow_env.call("GET", "/nope")[0] == 404
    assert flow_env.call("DELETE", "/cases")[0] in (404, 405)


def test_shelter_pin_is_checked_server_side_per_shelter(flow_env, tag):
    _, c = create(flow_env, f"{tag}-t")
    hid = c["hold"]["hold_id"]
    p = f"/shelters/SYN-09/holds/{hid}"
    assert flow_env.shelter_call("SYN-09", p + "/accept", pin="0000")[0] == 401         # wrong pin
    assert flow_env.shelter_call("SYN-09", p + "/accept", pin=flow_env.shelter_pin("SYN-08"))[0] == 401  # other shelter's pin
    assert flow_env.call("POST", p + "/accept", role="control")[0] == 403               # control room is not a shelter
    # SYN-08 authenticates as itself but the hold belongs to SYN-09 (path mismatch is caught by the engine)
    st, body = flow_env.shelter_call("SYN-08", f"/shelters/SYN-08/holds/{hid}/accept")
    assert st == 403 and body["error"]["code"] == "FORBIDDEN"
    assert flow_env.engine.get_hold(hid)["state"] == "HELD"


def test_repeated_wrong_pins_lock_out_then_recover(flow_env, tag):
    _, c = create(flow_env, f"{tag}-u")
    p = f"/shelters/SYN-09/holds/{c['hold']['hold_id']}/accept"
    codes = [flow_env.shelter_call("SYN-09", p, pin="0000")[0] for _ in range(5)]
    assert codes == [401] * 5
    assert flow_env.shelter_call("SYN-09", p)[0] == 429                                  # even the right PIN is refused
    flow_env.clock.advance(61)
    assert flow_env.shelter_call("SYN-09", p)[0] == 200


def test_shelter_list_has_labels_and_never_leaks_pins(flow_env):
    st, body = flow_env.call("GET", "/shelters")
    assert st == 200 and len(body["shelters"]) == 12 and body["synthetic"] is True
    assert "simulated" in body["notice"].lower()
    dumped = json.dumps(body).lower()
    assert "pin" not in dumped and "hash" not in dumped


def test_request_content_is_never_logged(flow_env, tag, capsys):
    secret = "SECRET-LANDMARK-TEXT-XYZ"
    create(flow_env, f"{tag}-v", landmark=secret)
    flow_env.call("GET", "/shelters")
    out = capsys.readouterr()
    assert secret not in out.out + out.err
    lines = [json.loads(l) for l in out.out.splitlines() if l.startswith("{")]
    assert lines and all("landmark" not in l and "body" not in l for l in lines)


# ------------------------------------------------------------------ reset night
def test_reset_night_clears_cases_and_restores_seed_counters(flow_env, tag):
    _, c = create(flow_env, f"{tag}-w")
    hid = c["hold"]["hold_id"]
    flow_env.shelter_call("SYN-09", f"/shelters/SYN-09/holds/{hid}/accept")
    create(flow_env, f"{tag}-w2", men=2, women=0, children=0, lat=28.6675, lng=77.229)
    st, r = flow_env.call("POST", "/admin/reset-night", role="control")
    assert st == 200 and r["deleted"]["cases"] >= 2 and r["shelters_reset"] == 12
    assert flow_env.engine.get_case(c["case_id"]) is None and flow_env.engine.get_hold(hid) is None
    for s in flow_env.engine.list_shelters():
        raw = next(x for x in flow_env.seed["shelters"] if x["shelter_id"] == s["shelter_id"])
        assert (s["held"], s["occupied"], s["out_of_service"]) == (0, raw["occupied"], raw["out_of_service"])
        flow_env.engine.assert_invariant(s["shelter_id"])
    assert flow_env.engine.get_case(c["case_id"]) is None
    # roles survive the reset: the control room can still log in
    assert flow_env.call("GET", "/shelters", role="control")[0] == 200
