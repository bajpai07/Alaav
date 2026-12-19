"""Shelter inbox / login check / decline reason, through the API handler on the REAL test table."""
import time

from conftest import SAKET


def create(env, key, **over):
    return env.call("POST", "/cases", dict(SAKET, **over), headers={"idempotency-key": key})


def inbox(env, sid, pin=None, expect_holds=None):
    """GSI2 is eventually consistent: poll briefly for the expected number of holds."""
    for _ in range(30):
        st, body = env.call("GET", f"/shelters/{sid}/inbox", role="shelter",
                            pin=pin if pin is not None else env.shelter_pin(sid))
        if st != 200 or expect_holds is None or len(body["holds"]) == expect_holds:
            return st, body
        time.sleep(0.4)
    return st, body


def test_inbox_lists_active_hold_with_summary_distance_and_capacity(flow_env, tag):
    _, c = create(flow_env, f"{tag}-i1")
    st, b = inbox(flow_env, "SYN-09", expect_holds=1)
    assert st == 200, b
    h = b["holds"][0]
    assert h["hold_id"] == c["hold"]["hold_id"] and h["state"] == "HELD" and not h["expired"]
    assert (h["men"], h["women"], h["children"], h["beds"]) == (0, 1, 1, 2)
    assert h["distance_km"] is not None and h["distance_km"] < 3
    assert h["case_ref"] == c["case_id"][-8:].upper()
    s = b["shelter"]
    assert (s["held"], s["available"], s["occupied"], s["out_of_service"], s["capacity"]) == (2, 5, 12, 1, 20)
    assert s["invariant_ok"] is True
    assert "pin" not in str(b).lower() and "landmark" not in str(b).lower()      # no secrets / free text
    assert b["server_time"] == flow_env.clock()


def test_inbox_marks_a_hold_past_its_deadline_as_expired(flow_env, tag):
    create(flow_env, f"{tag}-i2")
    inbox(flow_env, "SYN-09", expect_holds=1)
    flow_env.clock.advance(91)
    _, b = inbox(flow_env, "SYN-09")
    assert b["holds"][0]["expired"] is True
    hid = b["holds"][0]["hold_id"]
    st, r = flow_env.shelter_call("SYN-09", f"/shelters/SYN-09/holds/{hid}/accept")
    assert st == 409 and r["error"]["code"] == "HOLD_EXPIRED"                    # UI state matches the server rule


def test_inbox_requires_the_shelters_own_pin(flow_env, tag):
    assert flow_env.call("GET", "/shelters/SYN-09/inbox", role="shelter", pin="0000")[0] == 401
    assert flow_env.call("GET", "/shelters/SYN-09/inbox", role="shelter", pin=flow_env.shelter_pin("SYN-08"))[0] == 401
    assert flow_env.call("GET", "/shelters/SYN-09/inbox", role="volunteer")[0] == 403
    assert flow_env.call("GET", "/shelters/SYN-99/inbox", role="shelter", pin="1")[0] == 401


def test_decline_reason_is_optional_validated_and_audited(flow_env, tag):
    _, c = create(flow_env, f"{tag}-i3")
    hid = c["hold"]["hold_id"]
    path = f"/shelters/SYN-09/holds/{hid}/decline"
    pin = flow_env.shelter_pin("SYN-09")
    st, r = flow_env.call("POST", path, {"reason": "DROP TABLE"}, role="shelter", pin=pin)
    assert st == 400 and r["error"]["code"] == "VALIDATION_ERROR"
    assert flow_env.call("POST", path, {"reason": "FULL", "x": 1}, role="shelter", pin=pin)[0] == 400
    assert flow_env.engine.get_hold(hid)["state"] == "HELD"                      # bad input changed nothing
    st, r = flow_env.call("POST", path, {"reason": "FULL"}, role="shelter", pin=pin)
    assert st == 200 and r["result"] == "applied"
    ev = [e for e in flow_env.engine.list_events(c["case_id"]) if e.get("to_state") == "DECLINED"]
    assert len(ev) == 1 and ev[0]["reason"] == "FULL"
    flow_env.engine.assert_invariant("SYN-09")


def test_decline_without_a_body_still_works(flow_env, tag):
    _, c = create(flow_env, f"{tag}-i4")
    st, r = flow_env.shelter_call("SYN-09", f"/shelters/SYN-09/holds/{c['hold']['hold_id']}/decline")
    assert st == 200 and r["result"] == "applied"
    ev = [e for e in flow_env.engine.list_events(c["case_id"]) if e.get("to_state") == "DECLINED"]
    assert "reason" not in ev[0]


def test_confirmed_hold_stays_in_inbox_as_confirmed(flow_env, tag):
    _, c = create(flow_env, f"{tag}-i5")
    inbox(flow_env, "SYN-09", expect_holds=1)
    flow_env.shelter_call("SYN-09", f"/shelters/SYN-09/holds/{c['hold']['hold_id']}/accept")
    for _ in range(30):
        _, b = inbox(flow_env, "SYN-09")
        if b["holds"] and b["holds"][0]["state"] == "CONFIRMED":
            break
        time.sleep(0.4)
    assert b["holds"][0]["state"] == "CONFIRMED" and b["shelter"]["occupied"] == 14
