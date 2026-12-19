"""HTTP API (API Gateway HTTP API, payload v2). Routing + auth + error mapping only; logic lives in alaav.flow.

CORS is configured on the API Gateway resource (explicit origins, no wildcard), not here.
Request bodies are never logged.
"""
import json
import os
import re
import sys

_SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src")
if os.path.isdir(_SRC) and _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from alaav.auth import authenticate                                  # noqa: E402
from alaav.errors import AlaavError                                  # noqa: E402
from alaav.geo import haversine_km                                   # noqa: E402
from alaav.log import log                                            # noqa: E402
from alaav.seed import reset_night                                   # noqa: E402

MAX_BODY = 4096
STATUS_FOR = {"VALIDATION_ERROR": 400, "UNAUTHORIZED": 401, "FORBIDDEN": 403, "RATE_LIMITED": 429,
              "HOLD_NOT_FOUND": 404, "CASE_NOT_FOUND": 404, "SHELTER_NOT_FOUND": 404, "NOT_FOUND": 404, "PAYLOAD_TOO_LARGE": 413,
              "METHOD_NOT_ALLOWED": 405, "CONFLICT_RETRY_EXHAUSTED": 503}
CONFLICTS = {"ILLEGAL_TRANSITION", "HOLD_EXPIRED", "CASE_STATE_CONFLICT", "INSUFFICIENT_CAPACITY",
             "INELIGIBLE_CATEGORY", "IDEMPOTENCY_KEY_REUSED", "REROUTE_CAP_EXCEEDED"}
SEG = r"[A-Za-z0-9_\-]{1,80}"
PUBLIC_SHELTER = ("shelter_id", "name", "category", "lat", "lng", "capacity", "available", "held", "occupied",
                  "out_of_service", "last_updated")
NOTICE = ("Demo data: occupancy is simulated. Shelter names and locations are synthetic. "
          "Distances are approx straight-line.")

ROUTES = [  # (method, regex, allowed roles, name)
    ("POST", r"/cases", {"volunteer", "control"}, "create_case"),
    ("GET", r"/cases", {"control"}, "list_cases"),
    ("GET", rf"/cases/(?P<case_id>{SEG})", {"volunteer", "control"}, "get_case"),
    ("GET", rf"/cases/(?P<case_id>{SEG})/candidates", {"control"}, "case_candidates"),
    ("POST", rf"/cases/(?P<case_id>{SEG})/assign", {"control"}, "assign_case"),
    ("GET", r"/shelters", {"volunteer", "control"}, "list_shelters"),
    ("POST", rf"/shelters/(?P<shelter_id>{SEG})/holds/(?P<hold_id>{SEG})/(?P<action>accept|decline)",
     {"shelter"}, "shelter_action"),
    ("GET", rf"/shelters/(?P<shelter_id>{SEG})/inbox", {"shelter"}, "shelter_inbox"),
    ("POST", r"/admin/reset-night", {"control"}, "reset_night"),
]


def _resp(status, body):
    return {"statusCode": status, "headers": {"content-type": "application/json", "cache-control": "no-store"},
            "body": json.dumps(body, default=str)}


def _err(e):
    status = STATUS_FOR.get(e.code, 409 if e.code in CONFLICTS else 500)
    if status == 500:
        return _resp(500, {"ok": False, "error": {"code": "INTERNAL", "message": "internal error", "details": {}}})
    return _resp(status, e.to_dict())


def make_handler(engine, flow, cfg, clock):
    def parse_body(event):
        raw = event.get("body")
        if raw is None or raw == "":
            return None
        if event.get("isBase64Encoded"):
            raise AlaavError("VALIDATION_ERROR", "base64 bodies are not accepted")
        if len(raw.encode("utf-8")) > MAX_BODY:
            raise AlaavError("PAYLOAD_TOO_LARGE", f"body exceeds {MAX_BODY} bytes")
        try:
            return json.loads(raw)
        except ValueError:
            raise AlaavError("VALIDATION_ERROR", "body is not valid JSON")

    def route(event):
        method = event["requestContext"]["http"]["method"].upper()
        path = event["rawPath"].rstrip("/") or "/"
        path_matched = False
        for m, rx, roles, name in ROUTES:
            mt = re.fullmatch(rx, path)
            if mt:
                path_matched = True
                if m == method:
                    return name, roles, mt.groupdict()
        raise AlaavError("METHOD_NOT_ALLOWED" if path_matched else "NOT_FOUND",
                         "method not allowed" if path_matched else "no such route")

    def handle(event, context=None):
        rid = (event.get("requestContext") or {}).get("requestId", "-")
        name, status = "-", 500
        try:
            name, roles, p = route(event)
            h = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
            role = h.get("x-alaav-role")
            if role not in roles:                                  # role first: 403 before any PIN work
                if role:
                    raise AlaavError("FORBIDDEN", "role not allowed for this route")
                raise AlaavError("UNAUTHORIZED", "missing credentials")
            actor = authenticate(engine, role, h.get("x-alaav-pin"), clock(), shelter_id=p.get("shelter_id"))
            r = globals()["_" + name](event, h, p, actor, engine, flow, cfg, clock, parse_body)
            status = r["statusCode"]
            return r
        except AlaavError as e:
            r = _err(e)
            status = r["statusCode"]
            return r
        except Exception as e:                                     # noqa: BLE001 - never leak internals/bodies
            log("unhandled_error", request_id=rid, route=name, error_type=type(e).__name__)
            return _resp(500, {"ok": False, "error": {"code": "INTERNAL", "message": "internal error",
                                                      "details": {}}})
        finally:
            log("request", request_id=rid, method=event["requestContext"]["http"]["method"], route=name,
                status=status)

    return handle


# ------------------------------------------------------------------ route implementations
def _create_case(event, h, p, actor, engine, flow, cfg, clock, parse_body):
    view = flow.submit_case(parse_body(event), idem_key=h.get("idempotency-key"))
    return _resp(201 if view.pop("created") else 200, view)


def _list_cases(event, h, p, actor, engine, flow, cfg, clock, parse_body):
    q = dict(x.split("=", 1) for x in event.get("rawQueryString", "").split("&") if "=" in x)
    statuses = [q["status"]] if q.get("status") else ["NEW", "NEEDS_REVIEW", "MATCHED", "IN_PROGRESS", "RESOLVED",
                                                      "FAILED", "CANCELLED"]
    if not all(s.isupper() and s.replace("_", "").isalpha() for s in statuses):
        raise AlaavError("VALIDATION_ERROR", "bad status filter")
    names = {s["shelter_id"]: s["name"] for s in engine.list_shelters()}
    cases = []
    for s in statuses:
        for c in engine.list_cases_by_status(s):
            i = c.get("input") or {}
            hold = engine.get_hold(c["active_hold_id"]) if c.get("active_hold_id") else None
            cases.append({"case_id": c["case_id"], "status": c["status"], "created_at": c["created_at"],
                          "reroutes": c.get("reroutes", 0), "active_hold_id": c.get("active_hold_id"),
                          "men": i.get("men", 0), "women": i.get("women", 0), "children": i.get("children", 0),
                          "medical": bool(i.get("medical")), "lat": i.get("lat"), "lng": i.get("lng"),
                          "shelter_id": hold["shelter_id"] if hold else None,
                          "shelter_name": names.get(hold["shelter_id"]) if hold else None,
                          "hold_state": hold["state"] if hold else None,
                          "hold_expires_at": hold["expires_at"] if hold else None,
                          "explanation": c.get("explanation", "")})
    return _resp(200, {"cases": sorted(cases, key=lambda c: c["created_at"], reverse=True), "server_time": clock()})


def _case_candidates(event, h, p, actor, engine, flow, cfg, clock, parse_body):
    return _resp(200, flow.review_options(p["case_id"]))


def _assign_case(event, h, p, actor, engine, flow, cfg, clock, parse_body):
    body = parse_body(event)
    if not isinstance(body, dict) or set(body) - {"shelter_id", "note"}:
        raise AlaavError("VALIDATION_ERROR", "body must be an object with 'shelter_id' and optional 'note'")
    return _resp(200, flow.assign_review(p["case_id"], body.get("shelter_id"), body.get("note")))


def _get_case(event, h, p, actor, engine, flow, cfg, clock, parse_body):
    view = flow.case_view(p["case_id"])
    if view is None:
        raise AlaavError("CASE_NOT_FOUND", "no such case")
    case = engine.get_case(p["case_id"])
    keys = ("type", "from_state", "to_state", "actor_role", "via", "shelter_id", "hold_id", "beds", "reasons", "at",
            "hold_version", "reason") + (("reviewer_note",) if actor["role"] == "control" else ())
    events = [{k: e.get(k) for k in keys if e.get(k) is not None or k in ("from_state", "to_state")}
              for e in engine.list_events(p["case_id"])]
    return _resp(200, {"case": {"case_id": view["case_id"], "status": view["status"], "reroutes": view["reroutes"],
                                "tried_shelters": view["tried_shelters"], "input": case["input"]},
                       "hold": view["hold"], "plan": case.get("plan"), "extraction": case.get("extraction"),
                       "events": events})


def _list_shelters(event, h, p, actor, engine, flow, cfg, clock, parse_body):
    now = clock()
    out = []
    for s in sorted(engine.list_shelters(), key=lambda s: s["shelter_id"]):
        d = {k: s[k] for k in PUBLIC_SHELTER}
        d["updated_minutes_ago"] = max(0, (now - s["last_updated"]) // 60)
        out.append(d)
    return _resp(200, {"synthetic": True, "notice": NOTICE, "shelters": out})


def _shelter_action(event, h, p, actor, engine, flow, cfg, clock, parse_body):
    if p["action"] == "accept":
        return _resp(200, flow.accept(p["shelter_id"], p["hold_id"]))
    body = parse_body(event) if event.get("body") else {}
    if not isinstance(body, dict) or set(body) - {"reason"}:
        raise AlaavError("VALIDATION_ERROR", "body may only contain 'reason'")
    return _resp(200, flow.decline(p["shelter_id"], p["hold_id"], body.get("reason")))


def _shelter_inbox(event, h, p, actor, engine, flow, cfg, clock, parse_body):
    """Also serves as the shelter 'login check': authenticate() already verified this shelter's PIN."""
    now = clock()
    sh = engine.get_shelter(p["shelter_id"])
    if sh is None:
        raise AlaavError("NOT_FOUND", "no such shelter")
    cap = {k: sh[k] for k in ("capacity", "available", "held", "occupied", "out_of_service")}
    ok = all(v >= 0 for v in cap.values()) and (
        cap["available"] + cap["held"] + cap["occupied"] + cap["out_of_service"] == cap["capacity"])
    holds = []
    for hd in sorted(engine.list_shelter_holds(p["shelter_id"]), key=lambda x: x["expires_at"]):
        if hd["state"] not in ("HELD", "CONFIRMED"):
            continue
        case = engine.get_case(hd["case_id"]) or {}
        i = case.get("input") or {}
        dist = None
        if isinstance(i.get("lat"), (int, float)) and isinstance(i.get("lng"), (int, float)):
            dist = round(haversine_km(i["lat"], i["lng"], sh["lat"], sh["lng"]), 1)
        holds.append({"hold_id": hd["hold_id"], "case_ref": hd["case_id"][-8:].upper(), "state": hd["state"],
                      "beds": hd["beds"], "expires_at": hd["expires_at"], "expired": hd["state"] == "HELD" and now >= hd["expires_at"],
                      "men": i.get("men", 0), "women": i.get("women", 0), "children": i.get("children", 0),
                      "relationship": i.get("relationship"), "medical": bool(i.get("medical")),
                      "distance_km": dist})
    return _resp(200, {"shelter": {"shelter_id": sh["shelter_id"], "name": sh["name"], "category": sh["category"],
                                   **cap, "last_updated": sh["last_updated"],
                                   "invariant_ok": ok},
                       "holds": holds, "server_time": now, "notice": NOTICE})


def _reset_night(event, h, p, actor, engine, flow, cfg, clock, parse_body):
    return _resp(200, reset_night(engine, clock()))


# ------------------------------------------------------------------ Lambda entry point
_cached = None


def handler(event, context):
    global _cached
    if _cached is None:
        import time

        import boto3
        from alaav.config import Config
        from alaav.engine import Engine
        from alaav.flow import Flow
        cfg = Config.from_env()
        engine = Engine(cfg.table, cfg.region)
        from botocore.config import Config as BotoConfig
        from alaav.extraction import extract
        bedrock = boto3.client("bedrock-runtime", region_name=cfg.region,
                               config=BotoConfig(read_timeout=10, connect_timeout=3, retries={"max_attempts": 1}))
        flow = Flow(engine, boto3.client("scheduler", region_name=cfg.region), cfg, lambda: int(time.time()),
                    extractor=lambda text: extract(text, bedrock, cfg.bedrock_model_id))
        _cached = make_handler(engine, flow, cfg, lambda: int(time.time()))
    return _cached(event, context)
