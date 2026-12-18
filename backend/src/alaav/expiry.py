"""Hold expiry via one-time EventBridge Scheduler schedules (DynamoDB TTL is never used for this)."""
import json
from datetime import datetime, timezone

from .log import log


def build_schedule_request(cfg, hold_id, version, expires_at):
    """Pure description of the schedule. The payload carries ids and a version only: no personal data."""
    when = datetime.fromtimestamp(expires_at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    return {
        "Name": f"alaav-hold-{hold_id}",
        "GroupName": cfg.schedule_group,
        "ScheduleExpression": f"at({when})",
        "ScheduleExpressionTimezone": "UTC",
        "FlexibleTimeWindow": {"Mode": "OFF"},
        "ActionAfterCompletion": "DELETE",
        "Target": {"Arn": cfg.expiry_lambda_arn, "RoleArn": cfg.scheduler_role_arn,
                   "Input": json.dumps({"hold_id": hold_id, "expected_version": version})},
    }


def schedule_expiry(scheduler, cfg, hold_id, version, expires_at):
    """True if scheduled. Failure is NOT fatal: the hold exists and the 1-minute sweeper expires it anyway."""
    try:
        scheduler.create_schedule(**build_schedule_request(cfg, hold_id, version, expires_at))
        return True
    except Exception as e:                      # noqa: BLE001 - deliberately broad, logged by type only
        log("expiry_schedule_failed", hold_id=hold_id, error_type=type(e).__name__)
        return False
