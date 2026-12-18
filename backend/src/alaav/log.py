"""Structured JSON logs with an ALLOW-LIST of fields. Request bodies, landmarks and any free text can never be
logged by accident: unknown keys are dropped."""
import json
import sys

ALLOWED = {"event", "request_id", "method", "route", "status", "case_id", "hold_id", "shelter_id", "code",
           "outcome", "result", "reroutes", "count", "decision", "error_type", "expiry_scheduled", "role",
           "expired", "replanned", "attempts"}


def log(event, **fields):
    rec = {"event": event}
    rec.update({k: v for k, v in fields.items() if k in ALLOWED and k != "event"})
    print(json.dumps(rec, default=str), file=sys.stdout, flush=True)
