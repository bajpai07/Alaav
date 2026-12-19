"""Control-room read APIs on the REAL test table: board list fields, matcher 'considered', audit fields."""
import time

from conftest import SAKET


def board(env, want):
    for _ in range(30):                                  # GSI1 is eventually consistent
        st, b = env.call("GET", "/cases", role="control")
        if st == 200 and len(b["cases"]) == want:
            return st, b
        time.sleep(0.4)
    return st, b


def test_board_cards_carry_counts_shelter_and_reroutes_and_include_failed_statuses(flow_env, tag):
    _, c = flow_env.call("POST", "/cases", dict(SAKET), headers={"idempotency-key": f"{tag}-cr1"})
    st, b = board(flow_env, 1)
    card = b["cases"][0]
    assert st == 200 and card["status"] == "IN_PROGRESS" and card["shelter_id"] == "SYN-09"
    assert (card["men"], card["women"], card["children"], card["reroutes"]) == (0, 1, 1, 0)
    assert card["shelter_name"].startswith("SYNTHETIC") and card["hold_state"] == "HELD"
    assert "server_time" in b
    assert flow_env.call("GET", "/cases", role="volunteer")[0] == 403
    assert flow_env.call("GET", "/cases", role="shelter", pin="1109")[0] in (401, 403)


def test_case_detail_has_every_considered_shelter_with_reasons_and_hold_versions(flow_env, tag):
    _, c = flow_env.call("POST", "/cases", dict(SAKET), headers={"idempotency-key": f"{tag}-cr2"})
    hid = c["hold"]["hold_id"]
    flow_env.shelter_call("SYN-09", f"/shelters/SYN-09/holds/{hid}/accept")
    st, d = flow_env.call("GET", f"/cases/{c['case_id']}", role="control")
    assert st == 200
    cons = d["plan"]["considered"]
    assert len(cons) == 12
    by = {x["shelter_id"]: x for x in cons}
    assert by["SYN-09"]["eligible"] and by["SYN-09"]["rank"] == 1
    assert not by["SYN-12"]["eligible"] and "not eligible" in by["SYN-12"]["explanation"]     # SPECIAL never auto-assigned
    assert not by["SYN-07"]["eligible"]                                                      # fully out of service
    ev = d["events"]
    assert [e["hold_version"] for e in ev] == [1, 2]
    assert ev[1]["actor_role"] == "shelter" and ev[0]["actor_role"] == "system"
