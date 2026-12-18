"""Evaluate the REAL extraction (Bedrock Nova 2 Lite) on eval/hinglish_samples.json (50 SYNTHETIC reports).

Reports, per field, how often the extraction matches the hand-written ground truth, and whether the report would
be routed correctly (AUTO assignment vs human REVIEW) by the deterministic rules. Failures are listed, not hidden.
Writes eval/results/extraction-latest.json. Takes ~1-2 minutes and a few cents of Bedrock usage.

    python scripts/run_extraction_eval.py [--profile alaav] [--region ap-southeast-2]
"""
import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import boto3
from botocore.config import Config

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from alaav.eligibility import classify                                    # noqa: E402
from alaav.extraction import MODEL_ID_DEFAULT, extract, to_case_payload   # noqa: E402
from alaav.flow import parse_case_payload                                 # noqa: E402

FIELDS = ["men", "women", "children", "medical_concern", "children_alone"]


def route_of(result):
    g, _ = parse_case_payload(to_case_payload(result, 28.6, 77.2))      # dummy GPS: routing here is about the report
    return ("REVIEW" if classify(g)["needs_review"] else "AUTO"), [r["code"] for r in classify(g)["review_reasons"]]


def pct(n, d):
    return None if d == 0 else round(100 * n / d, 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default="alaav")
    ap.add_argument("--region", default="ap-southeast-2")
    a = ap.parse_args()
    client = boto3.Session(profile_name=a.profile, region_name=a.region).client(
        "bedrock-runtime", config=Config(read_timeout=30, connect_timeout=5, retries={"max_attempts": 2, "mode": "standard"}))
    doc = json.loads((ROOT / "eval" / "hinglish_samples.json").read_text(encoding="utf-8"))
    samples = doc["samples"]
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(lambda s: extract(s["text"], client, MODEL_ID_DEFAULT), samples))

    unavailable = sum(1 for r in results if r.failure == "EXTRACTION_UNAVAILABLE")
    if unavailable >= max(1, len(results) // 5):
        # Do NOT save numbers: a service outage would be scored as "the model routed everything to review".
        print(f"ABORTED: {unavailable}/{len(results)} calls failed at the service (not the model's output). "
              "No results saved. Check Bedrock access, then re-run.")
        sys.exit(2)

    rows, field_ok, field_n = [], {f: 0 for f in FIELDS + ["relationship"]}, {f: 0 for f in FIELDS + ["relationship"]}
    route_ok = unsafe = annoying = failsafe = retried = overclaim = 0
    by_cat = {}
    for s, r in zip(samples, results):
        e, got = s["expected"], r.extraction.model_dump()
        route, reasons = route_of(r)
        row = {"id": s["id"], "category": s["category"], "text": s["text"], "expected": e, "got": got,
               "expected_route": s["expected_route"], "got_route": route, "review_reasons": reasons,
               "ok": r.ok, "attempts": r.attempts, "failure": r.failure, "latency_ms": r.latency_ms, "wrong_fields": []}
        failsafe += not r.ok
        retried += r.ok and r.attempts > 1
        if s["counts_scored"]:
            for f in FIELDS:
                field_n[f] += 1
                good = got[f] == e[f]
                field_ok[f] += good
                if not good:
                    row["wrong_fields"].append(f)
            if e["relationship"] != "unknown":                    # only where the report states the relationship
                field_n["relationship"] += 1
                good = got["relationship"] == e["relationship"]
                field_ok["relationship"] += good
                if not good:
                    row["wrong_fields"].append("relationship")
            mixed = e["men"] > 0 and (e["women"] > 0 or e["children"] > 0)
            if e["relationship"] == "unknown" and mixed and got["relationship"] == "family":
                overclaim += 1
                row["wrong_fields"].append("relationship(overclaimed family)")
        good_route = route == s["expected_route"]
        route_ok += good_route
        if not good_route:
            if s["expected_route"] == "REVIEW" and route == "AUTO":
                unsafe += 1
                row["error_kind"] = "UNSAFE: needed human review but would be auto-assigned"
            else:
                annoying += 1
                row["error_kind"] = "OVER-CAUTIOUS: sent to human review although it could be auto-assigned"
        c = by_cat.setdefault(s["category"], {"n": 0, "route_ok": 0})
        c["n"] += 1
        c["route_ok"] += good_route
        rows.append(row)

    n = len(samples)
    out = {
        "suite": "extraction-eval", "finished_utc": datetime.now(timezone.utc).isoformat(),
        "note": "REAL Bedrock calls on 50 SYNTHETIC hand-labelled reports. Nothing here is hand-edited.",
        "model": MODEL_ID_DEFAULT, "region": a.region, "samples": n, "seconds": round(time.time() - t0, 1),
        "field_accuracy_pct": {f: {"correct": field_ok[f], "of": field_n[f], "pct": pct(field_ok[f], field_n[f])}
                               for f in field_ok},
        "routing": {"correct": route_ok, "of": n, "pct": pct(route_ok, n),
                    "unsafe_auto_assign_when_review_needed": unsafe,
                    "over_cautious_review_when_auto_possible": annoying,
                    "overclaimed_family_on_mixed_group": overclaim},
        "reliability": {"failsafe_after_retry": failsafe, "needed_one_retry": retried},
        "routing_by_category": {k: dict(v, pct=pct(v["route_ok"], v["n"])) for k, v in by_cat.items()},
        "limitations": [
            "50 synthetic reports written by the developer: small sample, not real volunteer speech.",
            "Reports are typed text; Transcribe/voice errors are not included.",
            "Routing is computed from the extraction with the deterministic rules; the model's self-reported "
            "confidence is trusted as given (typically high), so low confidence rarely triggers review by itself.",
            "Prompt-injection samples test only the 4 attack styles listed in the data; this is not a full red-team.",
        ],
        "rows": rows,
    }
    (ROOT / "eval" / "results" / "extraction-latest.json").write_text(
        json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"model {MODEL_ID_DEFAULT}  samples {n}  {out['seconds']}s  fail-safe {failsafe}  retried {retried}")
    print("\nfield accuracy (counts_scored samples):")
    for f, v in out["field_accuracy_pct"].items():
        print(f"  {f:16s} {v['correct']:>2}/{v['of']:<2}  {v['pct']}%")
    r = out["routing"]
    print(f"\nrouting correct: {r['correct']}/{n} = {r['pct']}%   UNSAFE (auto when review needed): "
          f"{r['unsafe_auto_assign_when_review_needed']}   over-cautious: {r['over_cautious_review_when_auto_possible']}"
          f"   overclaimed family: {r['overclaimed_family_on_mixed_group']}")
    print("by category:", {k: f"{v['route_ok']}/{v['n']}" for k, v in out["routing_by_category"].items()})
    bad = [x for x in rows if x["wrong_fields"] or x["got_route"] != x["expected_route"] or not x["ok"]]
    print(f"\n{len(bad)} samples with any error:")
    for x in bad:
        g, e = x["got"], x["expected"]
        print(f"  {x['id']} [{x['category']}] route {x['expected_route']}->{x['got_route']} wrong={x['wrong_fields']} "
              f"exp m/w/c={e['men']}/{e['women']}/{e['children']} got={g['men']}/{g['women']}/{g['children']} "
              f"med={g['medical_concern']} rel={g['relationship']} conf={g['confidence']}\n      {x['text'][:110]}")


if __name__ == "__main__":
    main()
