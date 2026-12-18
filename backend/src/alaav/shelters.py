"""Load the SYNTHETIC shelter list (data/shelters.json) into the same shape the DynamoDB META item has."""
import json
import math
from pathlib import Path

from .eligibility import CATEGORIES
from .errors import AlaavError

REQUIRED = ("shelter_id", "name", "lat", "lng", "category", "capacity", "out_of_service", "held", "occupied",
            "updated_minutes_ago")


def load_shelters(path, now):
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    out, seen = [], set()
    for s in raw["shelters"]:
        missing = [k for k in REQUIRED if k not in s]
        if missing:
            raise AlaavError("VALIDATION_ERROR", f"shelter {s.get('shelter_id')} missing {missing}")
        if s["category"] not in CATEGORIES or s["shelter_id"] in seen:
            raise AlaavError("VALIDATION_ERROR", f"bad category or duplicate id: {s['shelter_id']}")
        if not all(math.isfinite(s[k]) for k in ("lat", "lng")):
            raise AlaavError("VALIDATION_ERROR", f"bad coordinates: {s['shelter_id']}")
        seen.add(s["shelter_id"])
        avail = s["capacity"] - s["held"] - s["occupied"] - s["out_of_service"]
        if avail < 0:
            raise AlaavError("VALIDATION_ERROR", f"counters exceed capacity: {s['shelter_id']}")
        item = {k: v for k, v in s.items() if k not in ("updated_minutes_ago", "demo_pin")}   # never carry PINs
        item.update(available=avail, last_updated=now - s["updated_minutes_ago"] * 60, synthetic=True)
        out.append(item)
    return out
