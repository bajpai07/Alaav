"""DEMO-ONLY role/PIN auth. NOT production authentication (CLAUDE.md section 3 and 11).

PINs are stored only as SHA-256 hashes (salted by subject) in DynamoDB and are checked server-side. A 4-digit PIN is
brute-forceable offline if the table leaks; the lockout below only slows online guessing.
"""
import hashlib
import hmac

from .errors import AlaavError

LOCK_AFTER = 5
WINDOW_S = 60


def hash_pin(subject, pin):
    return hashlib.sha256(f"alaav-demo-pin:{subject}:{pin}".encode()).hexdigest()


def authenticate(engine, role, pin, now, shelter_id=None):
    """Return {"role": ..., "shelter_id": ...} or raise UNAUTHORIZED / RATE_LIMITED."""
    if role in ("volunteer", "control"):
        subject, item = f"role:{role}", engine._get(f"ROLE#{role}")
    elif role == "shelter" and shelter_id:
        subject, item = f"shelter:{shelter_id}", engine.get_shelter(shelter_id)
    else:
        raise AlaavError("UNAUTHORIZED", "missing or invalid credentials")
    if item is None or not isinstance(pin, str) or not pin or len(pin) > 32:
        raise AlaavError("UNAUTHORIZED", "missing or invalid credentials")   # unknown subject: write nothing

    fail = engine._get(f"PINFAIL#{subject}")
    if fail and fail["fails"] >= LOCK_AFTER and now - fail["window_start"] < WINDOW_S:
        raise AlaavError("RATE_LIMITED", "too many wrong PINs; wait a minute", retry_after_s=WINDOW_S)

    if hmac.compare_digest(hash_pin(subject, pin), item.get("pin_hash", "")):
        return {"role": role, "shelter_id": shelter_id if role == "shelter" else None}

    key = {"PK": f"PINFAIL#{subject}", "SK": "META"}
    if fail and now - fail["window_start"] < WINDOW_S:
        engine.table.update_item(Key=key, UpdateExpression="ADD fails :one", ExpressionAttributeValues={":one": 1})
    else:
        engine.table.put_item(Item=dict(key, fails=1, window_start=now, ttl=now + 3600))
    raise AlaavError("UNAUTHORIZED", "missing or invalid credentials")
