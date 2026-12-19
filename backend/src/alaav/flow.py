"""Case orchestration (CLAUDE.md sections 2, 6, 8). The matcher PROPOSES; the engine's transactions DECIDE.

Nothing here touches inventory directly. Every bed movement goes through Engine.reserve / Engine.transition.
"""
import hashlib
import re
import uuid

from . import engine as eng_mod
from .eligibility import Group
from .errors import AlaavError
from .expiry import schedule_expiry
from .extraction import summary as extraction_summary
from .extraction import to_case_payload, validate_report_text
from .log import log
from .matcher import match, review_candidates

TEXT_FIELDS = {"text", "lat", "lng"}
FIELDS = {"men", "women", "children", "relationship", "medical", "confidence", "missing", "lat", "lng", "landmark"}
KEY_RE = re.compile(r"^[A-Za-z0-9_\-]{1,60}$")
CAPACITY_CODES = ("INSUFFICIENT_CAPACITY", "INELIGIBLE_CATEGORY", "SHELTER_NOT_FOUND")
DECLINE_REASONS = {"FULL", "NO_STAFF", "NOT_SUITABLE", "OTHER"}   # optional, audit only
PLAN_ROUNDS = 3
STUCK_AFTER_S = 30


def parse_case_payload(d):
    """Strict: unknown fields are rejected (so free text cannot be smuggled in). Returns (Group, stored_input)."""
    if not isinstance(d, dict):
        raise AlaavError("VALIDATION_ERROR", "body must be a JSON object")
    extra = sorted(set(d) - FIELDS)
    if extra:
        raise AlaavError("VALIDATION_ERROR", f"unknown fields: {extra}", fields=extra)
    missing = d.get("missing", [])
    if not isinstance(missing, list) or len(missing) > 10 or not all(isinstance(m, str) and len(m) <= 30 for m in missing):
        raise AlaavError("VALIDATION_ERROR", "missing must be a list of up to 10 short strings", field="missing")
    landmark = d.get("landmark", "")
    if not isinstance(landmark, str) or len(landmark) > 80:
        raise AlaavError("VALIDATION_ERROR", "landmark must be a string of at most 80 characters", field="landmark")
    lat, lng = d.get("lat"), d.get("lng")
    if isinstance(lat, (int, float)) and not isinstance(lat, bool):
        lat = round(float(lat), 3)               # coarse location (~110 m): privacy
    if isinstance(lng, (int, float)) and not isinstance(lng, bool):
        lng = round(float(lng), 3)
    # typed/structured input is certain by construction; Phase 5 extraction supplies a real confidence
    g = Group(men=d.get("men", 0), women=d.get("women", 0), children=d.get("children", 0),
              relationship=d.get("relationship"), medical=d.get("medical", False),
              confidence=d.get("confidence", 1.0), missing=tuple(missing), lat=lat, lng=lng)
    stored = {"men": g.men, "women": g.women, "children": g.children, "relationship": g.relationship,
              "medical": g.medical, "confidence": g.confidence, "missing": list(g.missing), "lat": g.lat,
              "lng": g.lng, "landmark": landmark}
    return g, stored


def group_from_case(case):
    i = case["input"]
    return Group(men=i["men"], women=i["women"], children=i["children"], relationship=i.get("relationship"),
                 medical=i["medical"], confidence=i.get("confidence"), missing=tuple(i.get("missing", [])),
                 lat=i.get("lat"), lng=i.get("lng"))


def _plan_summary(res):
    return {"decision": res["decision"], "explanation": res["explanation"], "beds_needed": res["beds_needed"],
            "required_categories": res["required_categories"],
            "review_reasons": [{"code": r["code"], "text": r["text"]} for r in res["review_reasons"]],
            "ranked": [{"rank": e["rank"], "shelter_id": e["shelter_id"], "name": e["name"],
                        "distance_km": e["distance_km"], "available": e["available"],
                        "explanation": e["explanation"]} for e in res["ranked"]],
            # every shelter the matcher looked at, eligible or not, with its reasons (control-room "why")
            "considered": [{"shelter_id": e["shelter_id"], "name": e["name"], "eligible": e["eligible"],
                            "rank": e["rank"], "distance_km": e["distance_km"], "available": e["available"],
                            "stale": e["stale"], "explanation": e["explanation"]} for e in res.get("considered", [])]}


class Flow:
    def __init__(self, engine, scheduler, cfg, clock, extractor=None):
        """extractor: callable(text) -> ExtractionResult (the ONLY place a model is involved)."""
        self.eng, self.scheduler, self.cfg, self.clock = engine, scheduler, cfg, clock
        self.extractor = extractor

    # ---------------------------------------------------------------- views
    def hold_view(self, hold_id):
        h = self.eng.get_hold(hold_id)
        if h is None:
            return None
        sh = self.eng.get_shelter(h["shelter_id"]) or {}
        return {"hold_id": h["hold_id"], "shelter_id": h["shelter_id"], "shelter_name": sh.get("name"),
                "beds": h["beds"], "state": h["state"], "version": h["version"], "expires_at": h["expires_at"],
                "expiry_scheduled": h.get("expiry_scheduled")}

    def case_view(self, case_id):
        c = self.eng.get_case(case_id)
        if c is None:
            return None
        plan = c.get("plan") or {}
        return {"case_id": case_id, "status": c["status"], "decision": plan.get("decision"),
                "explanation": plan.get("explanation", ""), "review_reasons": plan.get("review_reasons", []),
                "reroutes": c.get("reroutes", 0), "tried_shelters": sorted(c.get("tried_shelters", [])),
                "extraction": c.get("extraction"),
                "hold": self.hold_view(c["active_hold_id"]) if c.get("active_hold_id") else None}

    # ---------------------------------------------------------------- submit
    def _structured_from_text(self, payload, case_id, idem_key):
        """Raw-report mode: validate everything BEFORE any model call; GPS is the location."""
        extra = sorted(set(payload) - TEXT_FIELDS)
        if extra:
            raise AlaavError("VALIDATION_ERROR", f"'text' cannot be combined with: {extra}", fields=extra)
        text = validate_report_text(payload["text"])
        lat, lng = payload.get("lat"), payload.get("lng")
        parse_case_payload({"lat": lat, "lng": lng})          # validates lat/lng only (counts default to 0)
        if idem_key and self.eng.get_case(case_id) is not None:
            return None, None                                  # duplicate submit: do not call the model again
        if self.extractor is None:
            raise AlaavError("VALIDATION_ERROR", "raw text reports are not enabled on this deployment")
        res = self.extractor(text)
        log("extraction", outcome="ok" if res.ok else "failed", attempts=res.attempts, code=res.failure or "-")
        return parse_case_payload(to_case_payload(res, lat, lng))[1], extraction_summary(res)

    def submit_case(self, payload, idem_key=None):
        if idem_key is not None and not KEY_RE.match(idem_key):
            raise AlaavError("VALIDATION_ERROR", "idempotency-key must match [A-Za-z0-9_-]{1,60}")
        case_id = f"C-{idem_key}" if idem_key else f"C-{uuid.uuid4().hex[:16]}"
        now = self.clock()
        meta = None
        if isinstance(payload, dict) and "text" in payload:
            stored, meta = self._structured_from_text(payload, case_id, idem_key)
            if stored is None:
                view = self.case_view(case_id)
                view["created"] = False
                return view
        else:
            _, stored = parse_case_payload(payload)
        extra = {"input": stored}
        if meta is not None:
            extra["extraction"] = meta
        _, created = self.eng.create_case(case_id, now, extra=extra)
        if created:
            log("case_created", case_id=case_id)
            self.plan(case_id)
        view = self.case_view(case_id)
        view["created"] = created
        return view

    # ---------------------------------------------------------------- plan = match + reserve (+ escalate)
    def plan(self, case_id):
        now = self.clock()
        case = self.eng.get_case(case_id)
        if case is None or case["status"] not in ("NEW", "MATCHED"):
            return {"outcome": "NOOP", "status": case and case["status"]}
        group = group_from_case(case)
        excluded = set(case.get("tried_shelters", []))
        reroutes = int(case.get("reroutes", 0))
        for _ in range(PLAN_ROUNDS):
            res = match(group, [s for s in self.eng.list_shelters() if s["shelter_id"] not in excluded], now)
            plan = _plan_summary(res)
            self.eng.set_case_plan(case_id, plan, now)
            if res["decision"] != "MATCHED":
                codes = [r["code"] for r in res["review_reasons"]] or ["NO_ELIGIBLE_SHELTER"]
                self.eng.escalate_case(case_id, codes, now)
                log("case_escalated", case_id=case_id, decision=res["decision"])
                return {"outcome": "ESCALATED", "reason": codes[0]}
            for cand in res["ranked"]:
                sid = cand["shelter_id"]
                try:
                    r = self.eng.reserve(case_id, sid, res["beds_needed"], f"{case_id}-r{reroutes}-{sid}",
                                         res["required_categories"], now=now, hold_seconds=self.cfg.hold_seconds)
                except AlaavError as e:
                    if e.code in CAPACITY_CODES:
                        excluded.add(sid)           # the cached view was stale; the transaction said no
                        continue
                    if e.code == "REROUTE_CAP_EXCEEDED":
                        self.eng.escalate_case(case_id, ["REROUTE_CAP_EXCEEDED"], now)
                        return {"outcome": "ESCALATED", "reason": "REROUTE_CAP_EXCEEDED"}
                    if e.code == "CASE_STATE_CONFLICT":
                        return {"outcome": "NOOP", "reason": "CASE_MOVED_ON"}
                    raise
                if not r["replayed"]:
                    ok = schedule_expiry(self.scheduler, self.cfg, r["hold_id"], r["version"], r["expires_at"])
                    self.eng.set_hold_expiry_scheduled(r["hold_id"], ok)
                    log("hold_created", case_id=case_id, hold_id=r["hold_id"], shelter_id=sid, expiry_scheduled=ok)
                return {"outcome": "HELD", "hold": self.hold_view(r["hold_id"])}
        self.eng.escalate_case(case_id, ["ALL_CANDIDATES_FAILED"], now)
        return {"outcome": "ESCALATED", "reason": "ALL_CANDIDATES_FAILED"}

    # ---------------------------------------------------------------- shelter actions / expiry
    def _after_release(self, case_id):
        case = self.eng.get_case(case_id)
        if case and case["status"] == "NEEDS_REVIEW":       # the transaction itself hit the re-route cap
            self.eng.set_case_plan(case_id, {
                "decision": "NEEDS_REVIEW", "review_reasons": [{"code": "REROUTE_CAP_EXCEEDED", "text":
                    f"{eng_mod.MAX_REROUTES} re-routes already failed"}],
                "explanation": f"Re-route cap reached ({eng_mod.MAX_REROUTES} re-routes): needs human review.",
                "ranked": []}, self.clock())
            log("case_escalated", case_id=case_id, decision="REROUTE_CAP_EXCEEDED")
            return {"outcome": "ESCALATED", "reason": "REROUTE_CAP_EXCEEDED"}
        return self.plan(case_id)

    # ---------------------------------------------------------------- human review (control room)
    def assign_review(self, case_id, shelter_id, note, idem_key=None):
        """A reviewer picks the shelter for a NEEDS_REVIEW case. Any category is allowed (SPECIAL included: that is the
        point of human review); the engine transaction still refuses a shelter without enough free beds. The note is
        stored on the audit event only, never logged."""
        if not isinstance(shelter_id, str) or not eng_mod.ID_RE.match(shelter_id):
            raise AlaavError("VALIDATION_ERROR", "shelter_id is required", field="shelter_id")
        if note is not None:
            if not isinstance(note, str) or len(note) > 200 or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", note):
                raise AlaavError("VALIDATION_ERROR", "note must be text of at most 200 characters", field="note")
            note = note.strip() or None
        case = self.eng.get_case(case_id)
        if case is None:
            raise AlaavError("CASE_NOT_FOUND", "no such case", case_id=case_id)
        if self.eng.get_shelter(shelter_id) is None:
            raise AlaavError("SHELTER_NOT_FOUND", "no such shelter", shelter_id=shelter_id)
        i = case["input"]
        beds = i["men"] + i["women"] + i["children"]
        if beds < 1:
            raise AlaavError("VALIDATION_ERROR", "no people were counted in this case; it cannot be assigned")
        key = "MAN-" + hashlib.sha1(f"{case_id}|{shelter_id}|{case.get('reroutes', 0)}".encode()).hexdigest()[:24]
        r = self.eng.reserve(case_id, shelter_id, beds, key, sorted(eng_mod.CATEGORIES), now=self.clock(),
                             hold_seconds=self.cfg.hold_seconds, review={"role": "control", "note": note})
        if not r["replayed"]:
            ok = schedule_expiry(self.scheduler, self.cfg, r["hold_id"], r["version"], r["expires_at"])
            self.eng.set_hold_expiry_scheduled(r["hold_id"], ok)
            log("case_review_assigned", case_id=case_id, hold_id=r["hold_id"], shelter_id=shelter_id,
                expiry_scheduled=ok)
        view = self.case_view(case_id)
        view["replayed"] = r["replayed"]
        return view

    def review_options(self, case_id):
        case = self.eng.get_case(case_id)
        if case is None:
            raise AlaavError("CASE_NOT_FOUND", "no such case", case_id=case_id)
        if case["status"] != "NEEDS_REVIEW":
            raise AlaavError("CASE_STATE_CONFLICT", "case is not waiting for review", case_id=case_id,
                             status=case["status"])
        return review_candidates(group_from_case(case), self.eng.list_shelters(), self.clock())

    def accept(self, shelter_id, hold_id):
        return self.eng.transition(hold_id, "CONFIRMED", {"role": "shelter", "shelter_id": shelter_id},
                                   now=self.clock())

    def decline(self, shelter_id, hold_id, reason=None):
        if reason is not None and reason not in DECLINE_REASONS:
            raise AlaavError("VALIDATION_ERROR", f"reason must be one of {sorted(DECLINE_REASONS)}", field="reason")
        out = self.eng.transition(hold_id, "DECLINED",
                                  {"role": "shelter", "shelter_id": shelter_id, "reason": reason}, now=self.clock())
        if out["result"] == "applied":
            out["reroute"] = self._after_release(self.eng.get_hold(hold_id)["case_id"])
        return out

    def expire(self, hold_id, expected_version, via="scheduler"):
        try:
            out = self.eng.transition(hold_id, "EXPIRED", {"role": "scheduler", "via": via},
                                      expected_version=expected_version, now=self.clock())
        except AlaavError as e:
            if e.code == "HOLD_NOT_FOUND":                  # e.g. night was reset: nothing to expire
                return {"result": "noop", "reason": "HOLD_NOT_FOUND"}
            raise
        if out["result"] == "applied":
            out["reroute"] = self._after_release(self.eng.get_hold(hold_id)["case_id"])
        log("hold_expiry_event", hold_id=hold_id, result=out["result"])
        return out

    # ---------------------------------------------------------------- safety net (runs every minute)
    def sweep(self):
        now = self.clock()
        expired = 0
        for h in self.eng.list_expired_holds(now):
            if self.expire(h["hold_id"], h["version"], via="sweeper").get("result") == "applied":
                expired += 1
        replanned = 0
        for status in ("NEW", "MATCHED"):                   # case with no active hold for too long = crash window
            for c in self.eng.list_cases_by_status(status):
                if c.get("active_hold_id") or now - c.get("updated_at", c["created_at"]) < STUCK_AFTER_S:
                    continue
                if self.plan(c["case_id"])["outcome"] != "NOOP":
                    replanned += 1
        log("sweep", expired=expired, replanned=replanned)
        return {"expired": expired, "replanned": replanned}
