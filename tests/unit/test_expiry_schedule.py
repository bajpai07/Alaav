"""Pure: how a hold's one-time EventBridge Scheduler schedule is described. No AWS."""
import json
from datetime import datetime, timezone

from alaav.config import Config
from alaav.expiry import build_schedule_request

CFG = Config(table="t", region="ap-southeast-2", hold_seconds=90,
             expiry_lambda_arn="arn:aws:lambda:ap-southeast-2:111122223333:function:alaav-expiry-dev",
             scheduler_role_arn="arn:aws:iam::111122223333:role/alaav-scheduler", schedule_group="default",
             allowed_origins=())


def test_schedule_request_shape():
    expires = int(datetime(2026, 12, 18, 12, 34, 56, tzinfo=timezone.utc).timestamp())
    r = build_schedule_request(CFG, "H-abc123", 1, expires)
    assert r["Name"] == "alaav-hold-H-abc123" and len(r["Name"]) <= 64
    assert r["ScheduleExpression"] == "at(2026-12-18T12:34:56)"
    assert r["ScheduleExpressionTimezone"] == "UTC"
    assert r["FlexibleTimeWindow"] == {"Mode": "OFF"}
    assert r["ActionAfterCompletion"] == "DELETE"
    assert r["Target"]["Arn"] == CFG.expiry_lambda_arn and r["Target"]["RoleArn"] == CFG.scheduler_role_arn
    assert json.loads(r["Target"]["Input"]) == {"hold_id": "H-abc123", "expected_version": 1}


def test_payload_carries_no_personal_data():
    r = build_schedule_request(CFG, "H-x", 1, 1_800_000_000)
    assert set(json.loads(r["Target"]["Input"])) == {"hold_id", "expected_version"}


def test_hold_seconds_default_is_demo_90_and_env_configurable(monkeypatch):
    monkeypatch.setenv("TABLE_NAME", "t"); monkeypatch.setenv("AWS_REGION", "ap-southeast-2")
    monkeypatch.delenv("HOLD_SECONDS", raising=False)
    assert Config.from_env().hold_seconds == 90
    monkeypatch.setenv("HOLD_SECONDS", "600")
    assert Config.from_env().hold_seconds == 600
