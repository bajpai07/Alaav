"""Shared fixtures. Integration/concurrency tests run against the REAL DynamoDB table (no mocks).

Every test uses unique ids carrying a per-run tag; the whole tag is deleted at session end.
Results of the run are written to eval/results/reservation-engine-latest.json (real data only).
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
os.environ.setdefault("ALAAV_TABLE", "alaav-dev")

ROOT = Path(__file__).resolve().parents[1]
RUN_TAG = "T" + uuid.uuid4().hex[:8]
_results = []
_started = datetime.now(timezone.utc)


@pytest.fixture(scope="session")
def engine():
    from alaav.engine import Engine
    eng = Engine(table_name=os.environ["ALAAV_TABLE"], region=os.environ["AWS_REGION"],
                 profile=os.environ.get("AWS_PROFILE"))
    yield eng
    eng.test_cleanup(RUN_TAG)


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
    if not _results:
        return
    counts = {}
    for r in _results:
        counts[r["outcome"]] = counts.get(r["outcome"], 0) + 1
    out = {
        "suite": "reservation-engine",
        "note": "Real run against a real DynamoDB table; nothing here is hand-written.",
        "run_tag": RUN_TAG, "started_utc": _started.isoformat(),
        "finished_utc": datetime.now(timezone.utc).isoformat(),
        "region": os.environ["AWS_REGION"], "table": os.environ["ALAAV_TABLE"],
        "python": platform.python_version(), "exit_status": int(exitstatus),
        "counts": counts, "results": _results,
    }
    d = ROOT / "eval" / "results"
    d.mkdir(parents=True, exist_ok=True)
    (d / "reservation-engine-latest.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
