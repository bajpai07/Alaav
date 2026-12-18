"""Seed data/shelters.json (SYNTHETIC shelters, SIMULATED occupancy, DEMO-ONLY PINs) into a DynamoDB table.

Idempotent: re-running refreshes static attributes and never touches live counters. Resetting counters needs
`POST /admin/reset-night` (it also deletes holds), or --force-counters on an EMPTY table.

    python scripts/seed_shelters.py                       # alaav-dev, ap-southeast-2, profile alaav
    python scripts/seed_shelters.py --table alaav-dev --force-counters
"""
import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from alaav.engine import Engine          # noqa: E402
from alaav.seed import seed_shelters     # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--table", default="alaav-dev")
    ap.add_argument("--region", default="ap-southeast-2")
    ap.add_argument("--profile", default="alaav")
    ap.add_argument("--force-counters", action="store_true")
    a = ap.parse_args()
    eng = Engine(a.table, a.region, a.profile)
    result = seed_shelters(eng, ROOT / "data" / "shelters.json", now=int(time.time()),
                           force_counters=a.force_counters)
    print(f"seeded {a.table} ({a.region}): {result}")


if __name__ == "__main__":
    main()
