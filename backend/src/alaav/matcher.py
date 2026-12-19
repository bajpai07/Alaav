"""Deterministic shelter matching. NO LLM, no randomness, no clock, no I/O: same input => same output.

Order of rank: (occupancy not stale) -> distance (0.1 km buckets) -> more available beds -> shelter_id.
`available` here is the caller's cached view: it is only used to PROPOSE. The reservation
transaction re-validates capacity itself and may still reject.
Every shelter, eligible or not, carries a reason list so the control room can show why.
"""
from .eligibility import Group, classify
from .errors import AlaavError
from .geo import haversine_km

MAX_DISTANCE_KM = 15.0
STALE_AFTER_S = 2 * 3600
LOW_CAPACITY = 3
TOP_N = 2
NEEDED = ("shelter_id", "name", "category", "lat", "lng", "capacity", "available", "out_of_service",
          "last_updated")


def _r(code, ok, text, warning=False):
    return {"code": code, "ok": ok, "text": text, "warning": warning}


def _beds(n):
    return f"{n} bed available" if n == 1 else f"{n} beds available"


def _evaluate(g, s, need, required, now):
    d = round(haversine_km(g.lat, g.lng, s["lat"], s["lng"]), 3)
    ago = max(0, (now - s["last_updated"]) // 60)
    stale = (now - s["last_updated"]) > STALE_AFTER_S
    rs = []
    cat = s["category"]
    if cat == "SPECIAL":
        rs.append(_r("SPECIAL_NEVER_AUTO", False, "SPECIAL shelters are never assigned automatically"))
    elif cat in required:
        rs.append(_r("CATEGORY_OK", True, f"{cat.lower()} eligible"))
    else:
        rs.append(_r("CATEGORY_MISMATCH", False,
                     f"category {cat} is not eligible; this group needs {' or '.join(required)}"))
    if s["out_of_service"] >= s["capacity"]:
        rs.append(_r("OUT_OF_SERVICE", False, "shelter is fully out of service"))
    if s["available"] >= need:
        rs.append(_r("BEDS_OK", True, f"{_beds(s['available'])}"))
    else:
        rs.append(_r("INSUFFICIENT_BEDS", False, f"only {s['available']} beds available, need {need}"))
    if d > MAX_DISTANCE_KM:
        rs.append(_r("TOO_FAR", False, f"{d:.1f} km straight-line is beyond the {MAX_DISTANCE_KM:g} km limit"))
    else:
        rs.append(_r("WITHIN_RANGE", True, f"{d:.1f} km straight-line"))
    if stale:
        rs.append(_r("STALE_OCCUPANCY", False, f"occupancy updated {ago} min ago (older than "
                     f"{STALE_AFTER_S // 60} min, ranked lower)", warning=True))
    else:
        rs.append(_r("FRESH_OCCUPANCY", True, f"occupancy updated {ago} min ago"))
    if s["available"] < LOW_CAPACITY:
        rs.append(_r("LOW_CAPACITY_RISK", False, f"only {s['available']} beds left: fallback may fail",
                     warning=True))
    eligible = all(r["ok"] or r["warning"] for r in rs)
    return {"shelter_id": s["shelter_id"], "name": s["name"], "category": cat, "eligible": eligible,
            "rank": None, "distance_km": d, "available": s["available"], "updated_minutes_ago": ago,
            "stale": stale, "reasons": rs, "explanation": ""}


def _explain(e):
    if e["eligible"]:
        order = {"CATEGORY_OK": 0, "WITHIN_RANGE": 1, "BEDS_OK": 2}
        parts = [r["text"] for r in sorted((r for r in e["reasons"] if r["code"] in order),
                                           key=lambda r: order[r["code"]])]
        parts.append(next(r["text"] for r in e["reasons"] if r["code"] in ("FRESH_OCCUPANCY", "STALE_OCCUPANCY")))
        text = f"{e['name']}: " + "; ".join(parts) + "."
        warns = [r["text"] for r in e["reasons"] if r["warning"] and r["code"] != "STALE_OCCUPANCY"]
        return text + (" Warning: " + "; ".join(warns) + "." if warns else "")
    return f"{e['name']}: not eligible - " + "; ".join(r["text"] for r in e["reasons"] if not r["ok"]
                                                       and not r["warning"]) + "."


def match(group, shelters, now, top_n=TOP_N):
    if not isinstance(group, Group):
        raise AlaavError("VALIDATION_ERROR", "group must be a Group")
    if type(now) is not int:
        raise AlaavError("VALIDATION_ERROR", "now must be an int (epoch seconds)")
    for s in shelters:
        miss = [k for k in NEEDED if k not in s]
        if miss:
            raise AlaavError("VALIDATION_ERROR", f"shelter {s.get('shelter_id')} missing {miss}")
    c = classify(group)
    base = {"beds_needed": c["beds_needed"], "required_categories": c["required_categories"],
            "review_reasons": c["review_reasons"], "ranked": [], "considered": [],
            "params": {"max_distance_km": MAX_DISTANCE_KM, "stale_after_min": STALE_AFTER_S // 60,
                       "top_n": top_n, "rank_key": ["stale", "distance_km(0.1 buckets)", "-available", "shelter_id"]}}
    if c["needs_review"]:
        base.update(decision="NEEDS_REVIEW",
                    explanation="Needs human review: " + "; ".join(r["text"] for r in c["review_reasons"]) + ".")
        return base

    evals = [_evaluate(group, s, c["beds_needed"], c["required_categories"], now)
             for s in sorted(shelters, key=lambda s: s["shelter_id"])]
    elig = sorted((e for e in evals if e["eligible"]),
                  key=lambda e: (e["stale"], round(e["distance_km"], 1), -e["available"], e["shelter_id"]))
    for i, e in enumerate(elig, 1):
        e["rank"] = i
    for e in evals:
        e["explanation"] = _explain(e)
    base["considered"] = elig + [e for e in evals if not e["eligible"]]
    base["ranked"] = elig[:top_n]
    if not elig:
        base.update(decision="NO_MATCH", explanation=f"No eligible shelter with {c['beds_needed']} free "
                    f"bed(s) within {MAX_DISTANCE_KM:g} km. Escalate to a human.")
    else:
        lines = [f"Reserve first - {elig[0]['explanation']}"]
        if len(elig) > 1 and top_n > 1:
            lines.append(f"Fallback - {elig[1]['explanation']}")
        base.update(decision="MATCHED", explanation=" ".join(lines))
    return base


def review_candidates(group, shelters, now):
    """ADVISORY list for a human reviewer (control room dropdown). Not used for any automatic decision.

    Applies the normal category/capacity/distance/staleness rules as if the review reasons did not exist, and shows
    the matcher's reasons per shelter. `can_hold` says whether the reservation transaction could accept it right
    now on the cached numbers (enough free beds); the transaction re-checks and has the final word. SPECIAL is
    listed and selectable: choosing it is exactly what human review is for."""
    from dataclasses import replace
    if not isinstance(group, Group):
        raise AlaavError("VALIDATION_ERROR", "group must be a Group")
    need = group.men + group.women + group.children
    mixed = group.men > 0 and (group.women > 0 or group.children > 0)
    required = ["MEN"] if group.men and not (group.women or group.children) else \
        ["FAMILY"] if mixed else ["WOMEN", "FAMILY"]
    out = []
    for s in sorted(shelters, key=lambda s: s["shelter_id"]):
        located = group.lat is not None and group.lng is not None
        g = group if located else replace(group, lat=s["lat"], lng=s["lng"])
        e = _evaluate(g, s, max(need, 1), required, now)
        reasons = [r for r in e["reasons"] if not (not located and r["code"] in ("WITHIN_RANGE", "TOO_FAR"))]
        problems = [r["text"] for r in reasons if not r["ok"] or r["warning"]]
        out.append({"shelter_id": s["shelter_id"], "name": s["name"], "category": s["category"],
                    "available": s["available"], "capacity": s["capacity"], "out_of_service": s["out_of_service"],
                    "distance_km": round(e["distance_km"], 1) if located else None,
                    "matcher_would_allow": all(r["ok"] or r["warning"] for r in reasons),
                    "can_hold": s["available"] >= need and need >= 1,
                    "reasons": [r["text"] for r in reasons], "problems": problems})
    out.sort(key=lambda c: (not c["matcher_would_allow"], not c["can_hold"],
                            c["distance_km"] if c["distance_km"] is not None else 1e9, c["shelter_id"]))
    return {"beds_needed": need, "advisory_categories": required, "candidates": out}
