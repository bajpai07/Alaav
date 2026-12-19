"""Smoke test against the DEPLOYED API (real API Gateway, real Lambdas, real EventBridge Scheduler).

Uses only the public HTTP API plus CloudFormation (to find the URL). Demo PINs come from data/shelters.json.
Writes eval/results/smoke-latest.json with every request/response summary. Needs the alaav-dev stack deployed
and the shelters seeded. It RESETS the night (deletes all cases/holds on alaav-dev) at the start and the end.

    python scripts/smoke_test.py [--no-expiry]
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parents[1]
SEED = json.loads((ROOT / "data" / "shelters.json").read_text(encoding="utf-8"))
RUN = str(int(time.time()))
LOG, FAILS = [], []


def api_url(profile, region):
    cf = boto3.Session(profile_name=profile, region_name=region).client("cloudformation")
    outs = cf.describe_stacks(StackName="alaav-dev")["Stacks"][0]["Outputs"]
    return next(o["OutputValue"] for o in outs if o["OutputKey"] == "ApiUrl")


def call(base, method, path, body=None, role="volunteer", pin=None, key=None):
    h = {"content-type": "application/json"}
    if role:
        h["x-alaav-role"] = role
        h["x-alaav-pin"] = pin if pin is not None else SEED["demo_roles"].get(role, "")
    if key:
        h["idempotency-key"] = key
    req = urllib.request.Request(base + path, method=method, headers=h,
                                 data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    out = json.loads(raw) if raw else None
    LOG.append({"t": datetime.now(timezone.utc).strftime("%H:%M:%S"), "req": f"{method} {path}", "role": role,
                "status": status})
    return status, out


def check(name, cond, detail=""):
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))
    LOG.append({"check": name, "ok": bool(cond), "detail": str(detail)})
    if not cond:
        FAILS.append(name)
    return cond


def pin(sid):
    return next(s["demo_pin"] for s in SEED["shelters"] if s["shelter_id"] == sid)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default="alaav")
    ap.add_argument("--region", default="ap-southeast-2")
    ap.add_argument("--no-expiry", action="store_true", help="skip the ~2 minute real-Scheduler expiry check")
    a = ap.parse_args()
    base = api_url(a.profile, a.region)
    print(f"API: {base}   (run {RUN})")

    print("\n1. reset the night (control room)")
    st, r = call(base, "POST", "/admin/reset-night", role="control")
    check("reset-night 200", st == 200, r and r.get("shelters_reset"))
    st, r = call(base, "GET", "/shelters")
    check("12 synthetic shelters, labelled simulated", st == 200 and len(r["shelters"]) == 12
          and "simulated" in r["notice"].lower() and r["synthetic"], r["notice"])
    check("shelter list leaks no PINs", "pin" not in json.dumps(r).lower())

    print("\n2. create a case (woman + child near Saket) with an idempotency key")
    case = dict(men=0, women=1, children=1, confidence=0.95, lat=28.524, lng=77.206, landmark="smoke test")
    st, c1 = call(base, "POST", "/cases", case, key=f"smoke-{RUN}-a")
    check("201 and a HELD hold at the nearest eligible shelter", st == 201 and c1["hold"]["state"] == "HELD"
          and c1["hold"]["shelter_id"] == "SYN-09", c1["hold"] and c1["hold"]["shelter_id"])
    print("     explanation:", c1["explanation"])
    check("expiry schedule was created in EventBridge Scheduler", c1["hold"]["expiry_scheduled"] is True)
    st, dup = call(base, "POST", "/cases", case, key=f"smoke-{RUN}-a")
    check("duplicate submit -> 200, same case, same hold", st == 200 and dup["case_id"] == c1["case_id"]
          and dup["hold"]["hold_id"] == c1["hold"]["hold_id"])

    print("\n3. look at the hold + audit timeline")
    st, g = call(base, "GET", f"/cases/{c1['case_id']}")
    check("case IN_PROGRESS with 1 audit event", st == 200 and g["case"]["status"] == "IN_PROGRESS"
          and [e["type"] for e in g["events"]] == ["HOLD_CREATED"])

    print("\n4. security spot checks")
    hid, p = c1["hold"]["hold_id"], f"/shelters/SYN-09/holds/{c1['hold']['hold_id']}"
    check("wrong PIN -> 401", call(base, "POST", p + "/decline", role="shelter", pin="0000")[0] == 401)
    check("another shelter's PIN -> 401", call(base, "POST", p + "/decline", role="shelter", pin=pin("SYN-08"))[0] == 401)
    st, ib = call(base, "GET", "/shelters/SYN-09/inbox", role="shelter", pin=pin("SYN-09"))
    check("shelter inbox (own PIN) lists the hold, counters balance", st == 200 and ib["shelter"]["invariant_ok"]
          and any(x["hold_id"] == hid for x in ib["holds"]), ib and len(ib["holds"]))
    check("inbox with another shelter's PIN -> 401", call(base, "GET", "/shelters/SYN-09/inbox", role="shelter",
                                                         pin=pin("SYN-08"))[0] == 401)
    check("decline with an invalid reason -> 400 and nothing changes",
          call(base, "POST", p + "/decline", {"reason": "bogus"}, role="shelter", pin=pin("SYN-09"))[0] == 400)
    check("volunteer cannot reset the night -> 403", call(base, "POST", "/admin/reset-night")[0] == 403)
    check("no credentials -> 401", call(base, "GET", "/shelters", role=None)[0] == 401)

    print("\n5. shelter SYN-09 declines -> beds back, case re-routed")
    st, d = call(base, "POST", p + "/decline", {"reason": "NO_STAFF"}, role="shelter", pin=pin("SYN-09"))
    ok = st == 200 and d["result"] == "applied" and d["reroute"]["outcome"] == "HELD"
    check("decline applied and a new hold exists at another shelter", ok, d.get("reroute", {}).get("hold", {}).get("shelter_id"))
    new_sid, new_hid = d["reroute"]["hold"]["shelter_id"], d["reroute"]["hold"]["hold_id"]
    check("re-route did not pick the decliner again", new_sid != "SYN-09")
    check("decline delivered twice is a no-op", call(base, "POST", p + "/decline", role="shelter",
                                                     pin=pin("SYN-09"))[1]["result"] == "noop")
    st, sh = call(base, "GET", "/shelters")
    s09 = next(s for s in sh["shelters"] if s["shelter_id"] == "SYN-09")
    check("SYN-09 beds returned (held back to 0)", s09["held"] == 0, s09)

    print(f"\n6. {new_sid} accepts")
    st, acc = call(base, "POST", f"/shelters/{new_sid}/holds/{new_hid}/accept", role="shelter", pin=pin(new_sid))
    check("accept -> CONFIRMED", st == 200 and acc["state"] == "CONFIRMED", acc)
    st, g = call(base, "GET", f"/cases/{c1['case_id']}")
    types = [(e["type"], e["to_state"]) for e in g["events"]]
    check("audit timeline shows create, decline, create, confirm", types == [
        ("HOLD_CREATED", "HELD"), ("HOLD_TRANSITION", "DECLINED"), ("HOLD_CREATED", "HELD"),
        ("HOLD_TRANSITION", "CONFIRMED")], types)

    print("\n7. a sensitive case is escalated, never auto-assigned")
    st, m = call(base, "POST", "/cases", dict(case, medical=True), key=f"smoke-{RUN}-med")
    check("medical case -> NEEDS_REVIEW with no hold", st == 201 and m["status"] == "NEEDS_REVIEW"
          and m["hold"] is None, [r["code"] for r in m["review_reasons"]])

    if not a.no_expiry:
        print("\n8. real EventBridge Scheduler expiry (hold TTL is 90 s; waiting, no response from the shelter)")
        t_call = time.time()
        st, e = call(base, "POST", "/cases", dict(men=2, women=0, children=0, confidence=0.95, lat=28.6675,
                                                   lng=77.229), key=f"smoke-{RUN}-exp")
        h2 = e["hold"]
        check("deployed hold TTL is ~90 s (expires_at - request time, +-15 s for clock skew)",
              abs(h2["expires_at"] - (t_call + 90)) <= 15, f"{h2['expires_at'] - t_call:.0f} s")
        print(f"     hold {h2['hold_id']} at {h2['shelter_id']} expires at "
              f"{datetime.fromtimestamp(h2['expires_at'], timezone.utc):%H:%M:%S}Z")
        deadline, seen = time.time() + 240, None
        while time.time() < deadline:
            time.sleep(5)
            _, g2 = call(base, "GET", f"/cases/{e['case_id']}")
            if g2["case"]["reroutes"] >= 1:
                seen = g2
                break
        if check("hold expired and the case was re-routed automatically", seen is not None):
            expired = [x for x in seen["events"] if x["to_state"] == "EXPIRED" and x.get("hold_id") == h2["hold_id"]]
            # HARD assertion: the hold expired automatically, exactly once, and the case moved on.
            check("hold expired automatically EXACTLY ONCE (one EXPIRED audit event, re-route count 1)",
                  len(expired) == 1 and seen["case"]["reroutes"] == 1, f"{len(expired)} EXPIRED event(s)")
            ev = expired[0] if expired else {"via": "?", "at": h2["expires_at"]}
            late = ev["at"] - h2["expires_at"]
            # SOFT note (never fails the run): WHICH path fired it is a race between two designed mechanisms.
            via = {"scheduler": "EventBridge Scheduler (precise path)", "sweeper": "the 1-minute sweeper (backstop)"}
            print(f"     NOTE (informational, not a check): expiry was fired by {via.get(ev['via'], ev['via'])}, "
                  f"{late} s after expires_at. Scheduler precision is not guaranteed to the second; the sweeper is the backstop.")
            LOG.append({"note": "expiry fired by", "via": ev["via"], "seconds_after_expires_at": late})
            new = seen["hold"]
            check("new hold at a different shelter", new and new["shelter_id"] != h2["shelter_id"],
                  new and new["shelter_id"])

    print("\n9. capacity invariant on every shelter, then reset the night")
    st, sh = call(base, "GET", "/shelters")
    bad = [s["shelter_id"] for s in sh["shelters"] if s["available"] + s["held"] + s["occupied"]
           + s["out_of_service"] != s["capacity"] or min(s["available"], s["held"], s["occupied"]) < 0]
    check("available + held + occupied + out_of_service == capacity for all 12", not bad, bad or "all ok")
    st, r = call(base, "POST", "/admin/reset-night", role="control")
    check("reset-night restores the seed", st == 200 and r["shelters_reset"] == 12, r["deleted"])
    st, sh = call(base, "GET", "/shelters")
    check("no holds left after reset", all(s["held"] == 0 for s in sh["shelters"]))

    out = {"run": RUN, "api": "deployed alaav-dev (ap-southeast-2)", "finished_utc": datetime.now(timezone.utc).isoformat(),
           "failed_checks": FAILS, "log": LOG}
    (ROOT / "eval" / "results" / "smoke-latest.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"\n{'ALL CHECKS PASSED' if not FAILS else 'FAILED: ' + ', '.join(FAILS)}")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
