"""CONFLICT_RETRY_EXHAUSTED path, proven with a fake DynamoDB client that ALWAYS reports contention.
No AWS involved. Shows: bounded retries, no retry storm, structured error, nothing written."""
import pytest
from botocore.exceptions import ClientError

from alaav import engine as eng_mod
from alaav.errors import AlaavError


class FakeClient:
    def __init__(self, behaviour):
        self.behaviour, self.calls, self.committed = behaviour, 0, []

    def transact_write_items(self, TransactItems):
        self.calls += 1
        out = self.behaviour(self.calls, TransactItems)
        if out == "commit":
            self.committed.append(TransactItems)
        return {}


class FakeTable:
    def __init__(self):
        self.puts, self.updates = [], []

    def put_item(self, **kw):
        self.puts.append(kw)

    def update_item(self, **kw):
        self.updates.append(kw)

    def get_item(self, **kw):
        return {}


def cancelled(*codes):
    return ClientError({"Error": {"Code": "TransactionCanceledException", "Message": "x"},
                        "CancellationReasons": [{"Code": c} for c in codes]}, "TransactWriteItems")


def make(behaviour, monkeypatch):
    sleeps = []
    monkeypatch.setattr(eng_mod.time, "sleep", lambda s: sleeps.append(s))
    e = eng_mod.Engine.__new__(eng_mod.Engine)
    e.table_name, e.client, e.table = "fake", FakeClient(behaviour), FakeTable()
    return e, sleeps


def always_conflict(n, items):
    raise cancelled("TransactionConflict", "None", "None", "None", "None")


def test_reserve_gives_up_cleanly_after_bounded_retries(monkeypatch):
    e, sleeps = make(always_conflict, monkeypatch)
    with pytest.raises(AlaavError) as ei:
        e.reserve("C1", "S1", 1, "K1", ["FAMILY"])
    err = ei.value.to_dict()
    assert err["error"]["code"] == "CONFLICT_RETRY_EXHAUSTED"
    assert err["ok"] is False and err["error"]["details"]["attempts"] == eng_mod.MAX_ATTEMPTS
    assert e.client.calls == eng_mod.MAX_ATTEMPTS               # bounded: no retry storm
    assert e.client.committed == []                              # no hold was created
    assert e.table.puts == [] and e.table.updates == []          # and nothing written outside the transaction
    assert len(sleeps) == eng_mod.MAX_ATTEMPTS - 1               # backed off between attempts, not after the last
    assert all(0 <= s <= 0.4 for s in sleeps)                    # jittered and capped
    print(f"\n  reserve: {e.client.calls} attempts, {len(sleeps)} jittered sleeps between them (max {max(sleeps):.3f}s), "
          f"committed={len(e.client.committed)} -> {err['error']['code']}")


def test_contention_mixed_with_condition_failure_is_still_retried_not_misread(monkeypatch):
    # the exact shape that once misclassified a replay as CASE_STATE_CONFLICT
    def mixed(n, items):
        raise cancelled("ConditionalCheckFailed", "TransactionConflict", "None", "ConditionalCheckFailed", "None")
    e, _ = make(mixed, monkeypatch)
    with pytest.raises(AlaavError) as ei:
        e.reserve("C1", "S1", 1, "K1", ["FAMILY"])
    assert ei.value.code == "CONFLICT_RETRY_EXHAUSTED"
    assert e.client.calls == eng_mod.MAX_ATTEMPTS


def test_clean_condition_failure_is_not_retried(monkeypatch):
    def cond(n, items):
        raise cancelled("ConditionalCheckFailed", "None", "None", "None", "None")
    e, sleeps = make(cond, monkeypatch)
    e.get_shelter = lambda sid: {"category": "FAMILY", "available": 0}
    with pytest.raises(AlaavError) as ei:
        e.reserve("C1", "S1", 1, "K1", ["FAMILY"])
    assert ei.value.code == "INSUFFICIENT_CAPACITY"
    assert e.client.calls == 1 and sleeps == []                  # never retry a non-retryable failure


def test_recovers_if_contention_clears_before_the_cap(monkeypatch):
    def flaky(n, items):
        if n < 4:
            raise cancelled("TransactionConflict", "None", "None", "None", "None")
        return "commit"
    e, _ = make(flaky, monkeypatch)
    r = e.reserve("C1", "S1", 1, "K1", ["FAMILY"])
    assert r["ok"] and r["attempts"] == 4 and len(e.client.committed) == 1


def test_throttling_client_errors_are_retried_with_the_same_cap(monkeypatch):
    def throttled(n, items):
        raise ClientError({"Error": {"Code": "ThrottlingException", "Message": "slow"}}, "TransactWriteItems")
    e, _ = make(throttled, monkeypatch)
    with pytest.raises(AlaavError) as ei:
        e.reserve("C1", "S1", 1, "K1", ["FAMILY"])
    assert ei.value.code == "CONFLICT_RETRY_EXHAUSTED" and e.client.calls == eng_mod.MAX_ATTEMPTS


def test_transition_gives_up_cleanly_too(monkeypatch):
    e, _ = make(always_conflict, monkeypatch)
    hold = {"hold_id": "H1", "state": "HELD", "version": 1, "beds": 1, "shelter_id": "S1", "case_id": "C1",
            "created_at": 1, "expires_at": 10**10}
    e.get_hold = lambda hid: hold
    with pytest.raises(AlaavError) as ei:
        e.transition("H1", "DECLINED", {"role": "shelter", "shelter_id": "S1"})
    assert ei.value.code == "CONFLICT_RETRY_EXHAUSTED"
    assert e.client.calls == eng_mod.MAX_ATTEMPTS and e.client.committed == []
