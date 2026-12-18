"""Seed / reset the SYNTHETIC shelter data. Idempotent. Occupancy is SIMULATED."""
import json
from pathlib import Path

from botocore.exceptions import ClientError

from boto3.dynamodb.conditions import Attr

from .auth import hash_pin
from .engine import _to_ddb
from .errors import AlaavError

KEEP_PREFIXES = ("SHELTER#", "ROLE#")


def _full_item(s, now):
    avail = s["capacity"] - s["held"] - s["occupied"] - s["out_of_service"]
    return _to_ddb({
        "PK": f"SHELTER#{s['shelter_id']}", "SK": "META", "shelter_id": s["shelter_id"], "name": s["name"],
        "lat": s["lat"], "lng": s["lng"], "category": s["category"], "capacity": s["capacity"],
        "available": avail, "held": s["held"], "occupied": s["occupied"], "out_of_service": s["out_of_service"],
        "version": 0, "last_updated": now - s["updated_minutes_ago"] * 60, "synthetic": True,
        "pin_hash": hash_pin(f"shelter:{s['shelter_id']}", s["demo_pin"]),
        "seed_occupied": s["occupied"], "seed_out_of_service": s["out_of_service"],
        "seed_minutes": s["updated_minutes_ago"]})


def seed_shelters(engine, path, now, force_counters=False):
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    created = updated = reset = 0
    if force_counters and engine._scan_all(FilterExpression=Attr("PK").begins_with("HOLD#"),
                                           ProjectionExpression="PK"):
        # zeroing counters while hold records exist would break available+held+occupied+oos == capacity
        raise AlaavError("ACTIVE_HOLDS_EXIST", "refusing to reset counters while holds exist; use reset-night")
    for s in raw["shelters"]:
        item = _full_item(s, int(now))
        if force_counters:
            existed = engine.get_shelter(s["shelter_id"]) is not None
            engine.table.put_item(Item=item)
            if existed:
                reset += 1
            else:
                created += 1
            continue
        try:
            engine.table.put_item(Item=item, ConditionExpression="attribute_not_exists(PK)")
            created += 1
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            # exists: refresh static attributes only; live counters (available/held/occupied) are never touched
            engine.table.update_item(
                Key={"PK": item["PK"], "SK": "META"},
                UpdateExpression="SET #n = :n, lat = :la, lng = :ln, pin_hash = :p, synthetic = :t, "
                                 "seed_occupied = :so, seed_out_of_service = :soos, seed_minutes = :sm",
                ExpressionAttributeNames={"#n": "name"},
                ExpressionAttributeValues={":n": item["name"], ":la": item["lat"], ":ln": item["lng"],
                                           ":p": item["pin_hash"], ":t": True, ":so": item["seed_occupied"],
                                           ":soos": item["seed_out_of_service"], ":sm": item["seed_minutes"]})
            updated += 1
    for role in ("volunteer", "control"):
        engine.table.put_item(Item={"PK": f"ROLE#{role}", "SK": "META", "role": role,
                                    "pin_hash": hash_pin(f"role:{role}", raw["demo_roles"][role])})
    return {"created": created, "updated": updated, "counters_reset": reset}


def reset_night(engine, now):
    """Delete all cases/holds/idempotency/audit/lockout items and put every shelter back to its seed counters.
    Admin-only. Run when idle: it is not transactional across the whole table."""
    deleted = {"cases": 0, "holds": 0, "idem": 0, "events": 0, "other": 0}
    victims = []
    for i in engine._scan_all(ProjectionExpression="PK, SK"):
        pk = i["PK"]
        if pk.startswith(KEEP_PREFIXES):
            continue
        victims.append({"PK": pk, "SK": i["SK"]})
        if pk.startswith("CASE#"):
            deleted["events" if i["SK"].startswith("EVT#") else "cases"] += 1
        elif pk.startswith("HOLD#"):
            deleted["holds"] += 1
        elif pk.startswith("IDEM#"):
            deleted["idem"] += 1
        else:
            deleted["other"] += 1
    with engine.table.batch_writer() as bw:
        for k in victims:
            bw.delete_item(Key=k)
    n = 0
    for s in engine.list_shelters():
        engine.table.update_item(
            Key={"PK": f"SHELTER#{s['shelter_id']}", "SK": "META"},
            UpdateExpression="SET held = :z, occupied = :so, out_of_service = :oos, available = :av, "
                             "#v = #v + :one, last_updated = :lu",
            ExpressionAttributeNames={"#v": "version"},
            ExpressionAttributeValues={":z": 0, ":so": s["seed_occupied"], ":oos": s["seed_out_of_service"],
                                       ":av": s["capacity"] - s["seed_occupied"] - s["seed_out_of_service"],
                                       ":one": 1, ":lu": int(now) - s["seed_minutes"] * 60})
        n += 1
    return {"deleted": deleted, "shelters_reset": n}
