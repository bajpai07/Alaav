"""Reservation engine against a REAL DynamoDB table. See CLAUDE.md section 6."""
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from alaav.errors import AlaavError

SHELTER = lambda sid: {"role": "shelter", "shelter_id": sid}
SCHEDULER = {"role": "scheduler"}
OPERATOR = {"role": "operator"}
FAMILY = ["FAMILY", "WOMEN"]


def reserve_all(engine, jobs, workers):
    """Fire all jobs at the same instant (barrier). Returns list of ('ok', result) / ('err', AlaavError)."""
    barrier = threading.Barrier(len(jobs))

    def run(job):
        barrier.wait()
        try:
            return ("ok", engine.reserve(**job))
        except AlaavError as e:
            return ("err", e)

    with ThreadPoolExecutor(max_workers=workers) as ex:
        return list(ex.map(run, jobs))


# ---------------------------------------------------------------- concurrency
def test_20_concurrent_holds_vs_5_beds(engine, shelter, new_case, uid, evidence):
    sid = shelter(capacity=5)
    jobs = [dict(case_id=new_case(), shelter_id=sid, beds=1, idem_key=uid("K"),
                 allowed_categories=FAMILY) for _ in range(20)]
    res = reserve_all(engine, jobs, workers=20)

    oks = [r for k, r in res if k == "ok"]
    errs = [r for k, r in res if k == "err"]
    codes = sorted({e.code for e in errs})
    evidence.update(attempted=20, beds=5, succeeded=len(oks), rejected=len(errs), reject_codes=codes,
                    transaction_attempts_winners=sum(r["attempts"] for r in oks),
                    transaction_attempts_losers=sum(e.details["attempts"] for e in errs),
                    requests_that_had_to_retry_on_contention=
                    sum(1 for r in oks if r["attempts"] > 1) + sum(1 for e in errs if e.details["attempts"] > 1))

    assert len(oks) == 5
    assert len(errs) == 15
    assert codes == ["INSUFFICIENT_CAPACITY"], f"rejections must be clean capacity rejections, got {codes}"
    s = engine.get_shelter(sid)
    assert s["available"] == 0 and s["held"] == 5          # never below 0
    holds = engine.list_holds_consistent(sid)
    active = [h for h in holds if h["state"] == "HELD"]
    assert len(active) == 5
    assert len({h["case_id"] for h in active}) == 5         # no duplicate active holds per case
    assert {h["hold_id"] for h in active} == {r["hold_id"] for r in oks}
    engine.assert_invariant(sid)


def test_same_case_many_concurrent_attempts_gives_one_active_hold(engine, shelter, new_case, uid, evidence):
    sid = shelter(capacity=10)
    cid = new_case()
    jobs = [dict(case_id=cid, shelter_id=sid, beds=2, idem_key=uid("K"), allowed_categories=FAMILY)
            for _ in range(10)]
    res = reserve_all(engine, jobs, workers=10)
    oks = [r for k, r in res if k == "ok"]
    codes = sorted({e.code for k, e in res if k == "err"})
    evidence.update(succeeded=len(oks), reject_codes=codes)
    assert len(oks) == 1
    assert codes == ["CASE_STATE_CONFLICT"]
    s = engine.get_shelter(sid)
    assert (s["available"], s["held"]) == (8, 2)
    assert len(engine.list_holds_consistent(sid)) == 1


# ---------------------------------------------------------------- idempotency
def test_same_idempotency_key_x10_sequential(engine, shelter, new_case, uid, evidence):
    sid, cid, key = shelter(capacity=5), new_case(), uid("K")
    rs = [engine.reserve(cid, sid, 2, key, FAMILY) for _ in range(10)]
    assert len({r["hold_id"] for r in rs}) == 1
    assert [r["replayed"] for r in rs] == [False] + [True] * 9
    s = engine.get_shelter(sid)
    evidence.update(requests=10, holds=len(engine.list_holds_consistent(sid)), available=s["available"])
    assert (s["available"], s["held"]) == (3, 2)             # exactly ONE decrement
    assert len(engine.list_holds_consistent(sid)) == 1
    assert len(engine.list_events(cid)) == 1                 # no duplicate audit event either


def test_same_idempotency_key_x10_concurrent(engine, shelter, new_case, uid, evidence):
    sid, cid, key = shelter(capacity=5), new_case(), uid("K")
    jobs = [dict(case_id=cid, shelter_id=sid, beds=2, idem_key=key, allowed_categories=FAMILY)
            for _ in range(10)]
    res = reserve_all(engine, jobs, workers=10)
    assert all(k == "ok" for k, _ in res), [str(r) for k, r in res if k == "err"]
    assert len({r["hold_id"] for _, r in res}) == 1
    assert sum(1 for _, r in res if not r["replayed"]) == 1
    s = engine.get_shelter(sid)
    evidence.update(requests=10, available=s["available"], held=s["held"])
    assert (s["available"], s["held"]) == (3, 2)


def test_idempotency_key_reused_with_different_params_is_rejected(engine, shelter, new_case, uid):
    sid, key = shelter(capacity=5), uid("K")
    engine.reserve(new_case(), sid, 1, key, FAMILY)
    with pytest.raises(AlaavError) as e:
        engine.reserve(new_case(), sid, 1, key, FAMILY)
    assert e.value.code == "IDEMPOTENCY_KEY_REUSED"
    assert engine.get_shelter(sid)["held"] == 1


# ---------------------------------------------------------------- eligibility / rejections
def test_ineligible_category_rejected_without_side_effects(engine, shelter, new_case, uid):
    sid = shelter(capacity=5, category="MEN")
    cid = new_case()
    with pytest.raises(AlaavError) as e:
        engine.reserve(cid, sid, 1, uid("K"), FAMILY)
    assert e.value.code == "INELIGIBLE_CATEGORY"
    assert engine.get_shelter(sid)["available"] == 5
    assert engine.get_case(cid)["status"] == "NEW"
    assert engine.list_events(cid) == []


def test_request_larger_than_available_is_rejected(engine, shelter, new_case, uid):
    sid = shelter(capacity=3, out_of_service=1)               # only 2 bookable
    with pytest.raises(AlaavError) as e:
        engine.reserve(new_case(), sid, 3, uid("K"), FAMILY)
    assert e.value.code == "INSUFFICIENT_CAPACITY"
    assert engine.get_shelter(sid)["available"] == 2


def test_input_validation(engine, shelter, new_case, uid):
    sid = shelter()
    for bad in (dict(beds=0), dict(beds=-1), dict(beds=1.5), dict(beds=True), dict(beds=999),
                dict(allowed_categories=[]), dict(allowed_categories=["NOPE"]),
                dict(idem_key=""), dict(case_id="bad id!")):
        kw = dict(case_id=new_case(), shelter_id=sid, beds=1, idem_key=uid("K"), allowed_categories=FAMILY)
        kw.update(bad)
        with pytest.raises(AlaavError) as e:
            engine.reserve(**kw)
        assert e.value.code == "VALIDATION_ERROR", bad
    assert engine.get_shelter(sid)["available"] == 5


# ---------------------------------------------------------------- lifecycle and release
def test_confirm_then_arrive_moves_beds_held_to_occupied(engine, shelter, new_case, uid):
    sid, cid = shelter(capacity=5), new_case()
    h = engine.reserve(cid, sid, 3, uid("K"), FAMILY)["hold_id"]
    engine.transition(h, "CONFIRMED", SHELTER(sid))
    s = engine.get_shelter(sid)
    assert (s["available"], s["held"], s["occupied"]) == (2, 0, 3)
    assert engine.get_case(cid)["status"] == "IN_PROGRESS"
    engine.transition(h, "ARRIVED", SHELTER(sid))
    s = engine.get_shelter(sid)
    assert (s["available"], s["held"], s["occupied"]) == (2, 0, 3)
    assert engine.get_case(cid)["status"] == "RESOLVED"
    engine.assert_invariant(sid)


def test_confirmed_no_show_release_returns_beds(engine, shelter, new_case, uid):
    sid, cid = shelter(capacity=5), new_case()
    h = engine.reserve(cid, sid, 2, uid("K"), FAMILY)["hold_id"]
    engine.transition(h, "CONFIRMED", SHELTER(sid))
    engine.transition(h, "RELEASED", OPERATOR)
    s = engine.get_shelter(sid)
    assert (s["available"], s["held"], s["occupied"]) == (5, 0, 0)
    assert engine.get_case(cid)["status"] == "MATCHED"


def test_operator_cancel_from_held_returns_beds(engine, shelter, new_case, uid):
    sid, cid = shelter(capacity=5), new_case()
    h = engine.reserve(cid, sid, 2, uid("K"), FAMILY)["hold_id"]
    engine.transition(h, "CANCELLED", OPERATOR)
    assert engine.get_shelter(sid)["available"] == 5


def test_decline_returns_beds_atomically_and_second_delivery_is_noop(engine, shelter, new_case, uid, evidence):
    sid, cid = shelter(capacity=5), new_case()
    h = engine.reserve(cid, sid, 2, uid("K"), FAMILY)["hold_id"]
    r1 = engine.transition(h, "DECLINED", SHELTER(sid))
    r2 = engine.transition(h, "DECLINED", SHELTER(sid))      # duplicate delivery
    s = engine.get_shelter(sid)
    evidence.update(first=r1["result"], second=r2["result"], available=s["available"], held=s["held"])
    assert r1["result"] == "applied" and r2["result"] == "noop"
    assert (s["available"], s["held"]) == (5, 0)             # returned once, not twice
    assert engine.get_hold(h)["state"] == "DECLINED"
    c = engine.get_case(cid)
    assert c["status"] == "MATCHED" and "active_hold_id" not in c and c["reroutes"] == 1
    assert len(engine.list_events(cid)) == 2                 # HOLD_CREATED + DECLINED (noop writes nothing)


def test_expiry_returns_beds_and_second_delivery_is_noop(engine, shelter, new_case, uid):
    sid, cid, t0 = shelter(capacity=5), new_case(), 1_000_000
    r = engine.reserve(cid, sid, 2, uid("K"), FAMILY, now=t0, hold_seconds=600)
    h, ver = r["hold_id"], r["version"]
    assert engine.transition(h, "EXPIRED", SCHEDULER, expected_version=ver, now=t0 + 601)["result"] == "applied"
    assert engine.transition(h, "EXPIRED", SCHEDULER, expected_version=ver, now=t0 + 650)["result"] == "noop"
    s = engine.get_shelter(sid)
    assert (s["available"], s["held"]) == (5, 0)


def test_expiry_before_deadline_is_noop(engine, shelter, new_case, uid):
    sid, cid, t0 = shelter(), new_case(), 1_000_000
    r = engine.reserve(cid, sid, 1, uid("K"), FAMILY, now=t0, hold_seconds=600)
    out = engine.transition(r["hold_id"], "EXPIRED", SCHEDULER, expected_version=r["version"], now=t0 + 100)
    assert out["result"] == "noop" and out["reason"] == "NOT_YET_EXPIRED"
    assert engine.get_hold(r["hold_id"])["state"] == "HELD"


def test_stale_expiry_cannot_release_confirmed_hold(engine, shelter, new_case, uid, evidence):
    sid, cid, t0 = shelter(capacity=5), new_case(), 1_000_000
    r = engine.reserve(cid, sid, 2, uid("K"), FAMILY, now=t0, hold_seconds=600)
    h, v_held = r["hold_id"], r["version"]
    engine.transition(h, "CONFIRMED", SHELTER(sid), now=t0 + 60)
    late = engine.transition(h, "EXPIRED", SCHEDULER, expected_version=v_held, now=t0 + 9999)
    s = engine.get_shelter(sid)
    evidence.update(late_expiry_result=late["result"], reason=late.get("reason"),
                    hold_state=engine.get_hold(h)["state"], occupied=s["occupied"])
    assert late["result"] == "noop"
    assert engine.get_hold(h)["state"] == "CONFIRMED"
    assert (s["available"], s["held"], s["occupied"]) == (3, 0, 2)
    # even with the *current* version the state guard still refuses (CONFIRMED is not HELD)
    again = engine.transition(h, "EXPIRED", SCHEDULER, expected_version=engine.get_hold(h)["version"], now=t0 + 9999)
    assert again["result"] == "noop"
    assert engine.get_shelter(sid)["occupied"] == 2


def test_expired_hold_cannot_be_confirmed_even_before_scheduler_runs(engine, shelter, new_case, uid):
    sid, cid, t0 = shelter(), new_case(), 1_000_000
    h = engine.reserve(cid, sid, 1, uid("K"), FAMILY, now=t0, hold_seconds=600)["hold_id"]
    with pytest.raises(AlaavError) as e:
        engine.transition(h, "CONFIRMED", SHELTER(sid), now=t0 + 601)
    assert e.value.code == "HOLD_EXPIRED"
    assert engine.get_hold(h)["state"] == "HELD"


def test_confirm_after_real_expiry_is_illegal(engine, shelter, new_case, uid):
    sid, cid, t0 = shelter(), new_case(), 1_000_000
    r = engine.reserve(cid, sid, 1, uid("K"), FAMILY, now=t0, hold_seconds=600)
    engine.transition(r["hold_id"], "EXPIRED", SCHEDULER, expected_version=r["version"], now=t0 + 601)
    with pytest.raises(AlaavError) as e:
        engine.transition(r["hold_id"], "CONFIRMED", SHELTER(sid), now=t0 + 602)
    assert e.value.code == "ILLEGAL_TRANSITION"


def test_confirm_vs_expiry_race_exactly_one_wins(engine, shelter, new_case, uid, evidence):
    wins = {"CONFIRMED": 0, "EXPIRED": 0}
    sid = shelter(capacity=20)
    for i in range(12):
        cid, t0 = new_case(), int(time.time()) - 1000
        r = engine.reserve(cid, sid, 1, uid("K"), FAMILY, now=t0, hold_seconds=10)  # already past deadline for expiry
        h = r["hold_id"]
        barrier = threading.Barrier(2)
        delay = random.uniform(0, 0.5)     # sweep the interleaving instead of always the same order

        def confirm():
            barrier.wait()
            try:   # confirm uses a clock BEFORE expiry so it is legal on its own
                return engine.transition(h, "CONFIRMED", SHELTER(sid), now=t0 + 1)
            except AlaavError as e:
                return {"result": "error", "code": e.code}

        def expire():
            barrier.wait()
            time.sleep(delay)
            return engine.transition(h, "EXPIRED", SCHEDULER, expected_version=r["version"], now=t0 + 20)

        with ThreadPoolExecutor(2) as ex:
            f1, f2 = ex.submit(confirm), ex.submit(expire)
            a, b = f1.result(), f2.result()
        final = engine.get_hold(h)["state"]
        wins[final] += 1
        if final == "CONFIRMED":
            assert (a["result"], b["result"]) == ("applied", "noop"), (a, b)
        else:
            assert (a.get("code"), b["result"]) == ("ILLEGAL_TRANSITION", "applied"), (a, b)
        engine.assert_invariant(sid)
    evidence.update(rounds=12, **wins)


# ---------------------------------------------------------------- illegal transitions
@pytest.mark.parametrize("path,bad,code", [
    ([], "ARRIVED", "ILLEGAL_TRANSITION"),                      # HELD -> ARRIVED
    ([], "RELEASED", "ILLEGAL_TRANSITION"),                     # HELD -> RELEASED
    (["CONFIRMED"], "DECLINED", "ILLEGAL_TRANSITION"),
    (["CONFIRMED"], "EXPIRED", "ILLEGAL_TRANSITION"),
    (["CONFIRMED", "ARRIVED"], "CANCELLED", "ILLEGAL_TRANSITION"),
    (["DECLINED"], "CONFIRMED", "ILLEGAL_TRANSITION"),
    (["CANCELLED"], "CONFIRMED", "ILLEGAL_TRANSITION"),
    ([], "HELD", "ILLEGAL_TRANSITION"),
    ([], "BOGUS", "VALIDATION_ERROR"),
])
def test_illegal_transitions_return_structured_errors(engine, shelter, new_case, uid, path, bad, code):
    sid, cid = shelter(capacity=5), new_case()
    h = engine.reserve(cid, sid, 2, uid("K"), FAMILY)["hold_id"]
    actor = {"CANCELLED": OPERATOR}
    for step in path:
        engine.transition(h, step, actor.get(step, SHELTER(sid)))
    before = (engine.get_shelter(sid), engine.get_hold(h))
    n_events = len(engine.list_events(cid))
    with pytest.raises(AlaavError) as e:
        engine.transition(h, bad, SHELTER(sid))
    d = e.value.to_dict()
    assert d["ok"] is False and d["error"]["code"] == code and d["error"]["message"]
    assert (engine.get_shelter(sid), engine.get_hold(h)) == before   # no side effects
    assert len(engine.list_events(cid)) == n_events                  # no audit for rejected


def test_wrong_actor_is_forbidden(engine, shelter, new_case, uid):
    sid, other, cid = shelter(), shelter(), new_case()
    h = engine.reserve(cid, sid, 1, uid("K"), FAMILY)["hold_id"]
    for actor, to in [(SHELTER(other), "CONFIRMED"), (SHELTER(other), "DECLINED"),
                      (OPERATOR, "CONFIRMED"), (SCHEDULER, "DECLINED"), (SHELTER(sid), "CANCELLED"),
                      ({"role": "volunteer"}, "CONFIRMED"), ({}, "CONFIRMED")]:
        with pytest.raises(AlaavError) as e:
            engine.transition(h, to, actor)
        assert e.value.code == "FORBIDDEN", (actor, to)
    assert engine.get_hold(h)["state"] == "HELD"


def test_unknown_hold(engine):
    with pytest.raises(AlaavError) as e:
        engine.transition("H-doesnotexist", "CONFIRMED", SHELTER("x"))
    assert e.value.code == "HOLD_NOT_FOUND"


# ---------------------------------------------------------------- audit
def test_every_transition_writes_exactly_one_audit_event(engine, shelter, new_case, uid, evidence):
    sid, cid = shelter(capacity=5), new_case()
    h = engine.reserve(cid, sid, 1, uid("K"), FAMILY)["hold_id"]
    engine.transition(h, "CONFIRMED", SHELTER(sid))
    engine.transition(h, "ARRIVED", SHELTER(sid))
    evts = engine.list_events(cid)
    seq = [(e["type"], e["from_state"], e["to_state"], e["actor_role"]) for e in evts]
    evidence["events"] = seq
    assert seq == [("HOLD_CREATED", None, "HELD", "system"),
                   ("HOLD_TRANSITION", "HELD", "CONFIRMED", "shelter"),
                   ("HOLD_TRANSITION", "CONFIRMED", "ARRIVED", "shelter")]
    assert all(e["hold_id"] == h for e in evts)
    assert [e["hold_version"] for e in evts] == [1, 2, 3]


def test_audit_for_decline_expire_cancel_release(engine, shelter, new_case, uid):
    sid = shelter(capacity=10)
    for to, path, actor in [("DECLINED", [], SHELTER(sid)), ("CANCELLED", [], OPERATOR),
                            ("RELEASED", ["CONFIRMED"], OPERATOR)]:
        cid = new_case()
        h = engine.reserve(cid, sid, 1, uid("K"), FAMILY)["hold_id"]
        for p in path:
            engine.transition(h, p, SHELTER(sid))
        engine.transition(h, to, actor)
        evts = engine.list_events(cid)
        assert len(evts) == 1 + len(path) + 1
        assert evts[-1]["to_state"] == to
    cid, t0 = new_case(), 1_000_000
    r = engine.reserve(cid, sid, 1, uid("K"), FAMILY, now=t0, hold_seconds=5)
    engine.transition(r["hold_id"], "EXPIRED", SCHEDULER, expected_version=r["version"], now=t0 + 6)
    assert engine.list_events(cid)[-1]["to_state"] == "EXPIRED"


def test_db_level_guard_blocks_stale_expiry_even_if_app_checks_were_bypassed(engine, shelter, new_case, uid, evidence):
    """Simulates the real race: an expiry computed from a STALE snapshot (hold was HELD v1) arrives after
    the shelter confirmed. We skip the application pre-checks and hand the stale transaction straight to
    DynamoDB: the conditional update itself must refuse it."""
    from alaav import states
    sid, cid, t0 = shelter(capacity=5), new_case(), 1_000_000
    r = engine.reserve(cid, sid, 2, uid("K"), FAMILY, now=t0, hold_seconds=600)
    stale = engine.get_hold(r["hold_id"])                       # snapshot while HELD, version 1
    engine.transition(r["hold_id"], "CONFIRMED", SHELTER(sid), now=t0 + 1)
    items = engine._transition_items(stale, "EXPIRED", states.TRANSITIONS[("HELD", "EXPIRED")], "scheduler", t0 + 700)
    codes, _ = engine._transact(items)
    evidence["reason_codes"] = codes
    assert codes is not None and "ConditionalCheckFailed" in codes
    s = engine.get_shelter(sid)
    assert (s["available"], s["held"], s["occupied"]) == (3, 0, 2)
    assert engine.get_hold(r["hold_id"])["state"] == "CONFIRMED"
