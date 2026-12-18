"""Shared fixtures. Integration/concurrency tests run against the REAL DynamoDB table (no mocks).

Every test uses unique ids carrying a per-run tag; the whole tag is deleted at session end.
Results of the run are written to eval/results/test-run-latest.json (real data only).
"""
import json
import os
import platform
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest

os.environ.setdefault("AWS_PROFILE", "alaav")
os.environ.setdefault("AWS_REGION", "ap-southeast-2")
os.environ.setdefault("ALAAV_TABLE", "alaav-test")

ROOT = Path(__file__).resolve().parents[1]
RUN_TAG = "T" + uuid.uuid4().hex[:8]
_results = []
_started = datetime.now(timezone.utc)


_table_state = {}


def _count_items(eng):
    n, kw = 0, dict(Select="COUNT", ConsistentRead=True)
    while True:
        r = eng.table.scan(**kw)
        n += r["Count"]
        if "LastEvaluatedKey" not in r:
            return n
        kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]


def _purge_all(eng):
    kw, keys = dict(ProjectionExpression="PK, SK", ConsistentRead=True), []
    while True:
        r = eng.table.scan(**kw)
        keys += [{"PK": i["PK"], "SK": i["SK"]} for i in r["Items"]]
        if "LastEvaluatedKey" not in r:
            break
        kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]
    with eng.table.batch_writer() as bw:
        for k in keys:
            bw.delete_item(Key=k)
    return len(keys)


@pytest.fixture(scope="session")
def engine():
    """Real DynamoDB, but ONLY the dedicated test table. Refuses to run against anything else."""
    from alaav.engine import Engine
    name = os.environ["ALAAV_TABLE"]
    if not name.endswith("-test"):
        pytest.exit(f"REFUSING to run integration tests against table {name!r}: only '*-test' tables allowed",
                    returncode=3)
    eng = Engine(table_name=name, region=os.environ["AWS_REGION"], profile=os.environ.get("AWS_PROFILE"))
    _table_state["purged_before_run"] = _purge_all(eng)   # safe: dedicated test table, leftovers of a crashed run
    yield eng
    eng.test_cleanup(RUN_TAG)
    left = _count_items(eng)
    _table_state["items_left_after_run"] = left
    assert left == 0, f"test table {name} not empty after run: {left} items left"


@pytest.fixture
def tag():
    return RUN_TAG


@pytest.fixture
def uid():
    def make(prefix):
        return f"{RUN_TAG}-{prefix}-{uuid.uuid4().hex[:8]}"
    return make


@pytest.fixture
def evidence(request):
    d = {}
    request.node._evidence = d
    return d


@pytest.fixture
def shelter(engine, uid):
    """Factory for shelters. After EVERY scenario the capacity invariant is re-checked on each one."""
    created = []

    def make(capacity=5, category="FAMILY", out_of_service=0):
        sid = uid("S")
        engine.put_shelter(sid, category=category, capacity=capacity, out_of_service=out_of_service)
        created.append(sid)
        return sid

    yield make
    for sid in created:
        engine.assert_invariant(sid)


@pytest.fixture
def new_case(engine, uid):
    def make():
        cid = uid("C")
        engine.create_case(cid)
        return cid
    return make


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    if rep.when == "call" or (rep.when == "setup" and rep.outcome != "passed") or \
            (rep.when == "teardown" and rep.outcome != "passed"):
        _results.append({
            "test": item.nodeid, "phase": rep.when, "outcome": rep.outcome,
            "duration_s": round(rep.duration, 3),
            "evidence": getattr(item, "_evidence", {}),
            "failure": (str(rep.longrepr)[-1500:] if rep.outcome == "failed" else None),
        })


def pytest_sessionfinish(session, exitstatus):
    kinds = {("unit" if "tests/unit" in r["test"].replace("\\", "/") else "integration") for r in _results}
    if kinds != {"unit", "integration"}:
        return          # a partial run must never overwrite the "last full run" evidence file
    counts = {}
    for r in _results:
        counts[r["outcome"]] = counts.get(r["outcome"], 0) + 1
    out = {
        "suite": "all-tests",
        "note": "Real run against a real DynamoDB table; nothing here is hand-written.",
        "run_tag": RUN_TAG, "started_utc": _started.isoformat(),
        "finished_utc": datetime.now(timezone.utc).isoformat(),
        "region": os.environ["AWS_REGION"], "table": os.environ["ALAAV_TABLE"],
        "python": platform.python_version(), "exit_status": int(exitstatus),
        "table_state": _table_state, "counts": counts, "results": _results,
    }
    d = ROOT / "eval" / "results"
    d.mkdir(parents=True, exist_ok=True)
    (d / "test-run-latest.json").write_text(json.dumps(out, indent=2), encoding="utf-8")


# --------------------------------------------------------------------------- flow / API fixtures
class FakeScheduler:
    """Stands in for EventBridge Scheduler in integration tests (the REAL one is exercised by the deployed smoke test)."""

    def __init__(self):
        self.created, self.fail = [], False

    def create_schedule(self, **kw):
        if self.fail:
            raise RuntimeError("scheduler unavailable (simulated)")
        self.created.append(kw)
        return {"ScheduleArn": "arn:fake"}


class Clock:
    def __init__(self):
        self.now = int(time.time())

    def __call__(self):
        return self.now

    def advance(self, s):
        self.now += s


class FakeExtractor:
    """Stands in for the Bedrock extraction step. `result` is what it returns; `delegate` can route the text
    through the REAL extract() with a fake Bedrock client instead (to test fail-safe / injection paths)."""

    def __init__(self):
        from alaav.extraction import Extraction, ExtractionResult
        self.calls, self.delegate = [], None
        self.result = ExtractionResult(True, Extraction(
            men=0, women=1, children=1, relationship="family", location_text="Saket metro", medical_concern=False,
            children_alone=False, notes_en="Woman with one child.", confidence=0.95), 1, None, 3, "fake")

    def __call__(self, text):
        self.calls.append(text)
        return self.delegate(text) if self.delegate else self.result


class FlowEnv:
    def __init__(self, engine):
        import json as _json
        from alaav.config import Config
        from alaav.flow import Flow
        from handlers import api as api_mod
        self.engine, self.clock, self.scheduler = engine, Clock(), FakeScheduler()
        self.cfg = Config(table=engine.table_name, region=os.environ["AWS_REGION"], hold_seconds=90,
                          expiry_lambda_arn="arn:aws:lambda:test:0:function:expiry",
                          scheduler_role_arn="arn:aws:iam::0:role/scheduler", schedule_group="default",
                          allowed_origins=("http://localhost:5173",))
        self.extractor = FakeExtractor()
        self.flow = Flow(engine, self.scheduler, self.cfg, self.clock, extractor=self.extractor)
        self.api = api_mod.make_handler(engine, self.flow, self.cfg, self.clock)
        self.seed = _json.loads((ROOT / "data" / "shelters.json").read_text(encoding="utf-8"))
        self.logs = []

    def pin(self, role):
        return self.seed["demo_roles"][role]

    def shelter_pin(self, sid):
        return next(s["demo_pin"] for s in self.seed["shelters"] if s["shelter_id"] == sid)

    def call(self, method, path, body=None, role="volunteer", pin=None, headers=None, query=""):
        import json as _json
        h = {"content-type": "application/json"}
        if role:
            h["x-alaav-role"] = role
            h["x-alaav-pin"] = pin if pin is not None else (self.pin(role) if role in ("volunteer", "control") else "")
        h.update(headers or {})
        event = {"version": "2.0", "rawPath": path, "rawQueryString": query, "headers": h,
                 "requestContext": {"http": {"method": method, "path": path}, "requestId": "test-req"},
                 "body": None if body is None else (body if isinstance(body, str) else _json.dumps(body)),
                 "isBase64Encoded": False}
        r = self.api(event, None)
        return r["statusCode"], (_json.loads(r["body"]) if r.get("body") else None)

    def shelter_call(self, sid, path, pin=None):
        return self.call("POST", path, role="shelter", pin=pin if pin is not None else self.shelter_pin(sid),
                         headers={"x-alaav-shelter": sid})


# a family-eligible group near Saket: SYN-09 is closest, SYN-08 next
SAKET = dict(men=0, women=1, children=1, relationship=None, medical=False, confidence=0.95,
             lat=28.524, lng=77.206, landmark="near test landmark")


@pytest.fixture
def flow_env(engine):
    """Fresh seeded state on the dedicated test table; fully purged afterwards."""
    from alaav.seed import seed_shelters
    _purge_all(engine)
    env = FlowEnv(engine)
    seed_shelters(engine, ROOT / "data" / "shelters.json", now=env.clock())
    yield env
    _purge_all(engine)
