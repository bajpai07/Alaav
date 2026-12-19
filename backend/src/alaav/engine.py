"""Reservation engine: DynamoDB TransactWriteItems, conditional writes, idempotency, audit.

Core principle: no cached value is trusted. Capacity is re-validated INSIDE every transaction.
Item layout is in CLAUDE.md section 15 (hold key is HOLD#<hold_id>; idempotency is its own item).
"""
import random
import re
import time
import uuid
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Attr
from botocore.config import Config
from botocore.exceptions import ClientError

from . import states
from .errors import AlaavError

CATEGORIES = {"MEN", "WOMEN", "FAMILY", "SPECIAL"}
ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,80}$")
PRIVACY_TTL_S = 24 * 3600
MAX_BEDS = 50
MAX_REROUTES = 3        # after the 3rd re-route fails, the case is escalated (enforced inside the transactions)
MAX_ATTEMPTS = 12
RETRYABLE_CANCEL = {"TransactionConflict", "ThrottlingError", "ProvisionedThroughputExceeded"}
RETRYABLE_CLIENT = {"ThrottlingException", "ProvisionedThroughputExceededException", "RequestLimitExceeded",
                    "TransactionInProgressException", "InternalServerError", "ServiceUnavailable"}


def _clean(v):
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_clean(x) for x in v]
    return v


def _to_ddb(v):
    """DynamoDB takes Decimal, not float; sets/tuples become lists."""
    if isinstance(v, float):
        return Decimal(str(v))
    if isinstance(v, dict):
        return {k: _to_ddb(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_to_ddb(x) for x in v]
    return v


def _sleep_backoff(attempt):
    # full jitter, capped: no retry storms; no point sleeping after the final attempt
    if attempt >= MAX_ATTEMPTS - 1:
        return
    time.sleep(random.uniform(0, min(0.4, 0.015 * (2 ** attempt))))


def _id(name, v):
    if not isinstance(v, str) or not ID_RE.match(v):
        raise AlaavError("VALIDATION_ERROR", f"{name} must match {ID_RE.pattern}", field=name)
    return v


class Engine:
    def __init__(self, table_name, region, profile=None):
        session = boto3.Session(profile_name=profile, region_name=region) if profile \
            else boto3.Session(region_name=region)
        cfg = Config(retries={"max_attempts": 3, "mode": "standard"}, max_pool_connections=64)
        self.ddb = session.resource("dynamodb", config=cfg)
        self.table = self.ddb.Table(table_name)
        self.client = self.ddb.meta.client      # accepts native python types (Decimal/int/str)
        self.table_name = table_name

    # ------------------------------------------------------------ plain reads (strongly consistent)
    def _get(self, pk, sk="META"):
        r = self.table.get_item(Key={"PK": pk, "SK": sk}, ConsistentRead=True)
        return _clean(r["Item"]) if "Item" in r else None

    def get_shelter(self, shelter_id):
        return self._get(f"SHELTER#{shelter_id}")

    def get_case(self, case_id):
        return self._get(f"CASE#{case_id}")

    def get_hold(self, hold_id):
        return self._get(f"HOLD#{hold_id}")

    def list_events(self, case_id):
        items, kw = [], dict(
            KeyConditionExpression="PK = :p AND begins_with(SK, :e)",
            ExpressionAttributeValues={":p": f"CASE#{case_id}", ":e": "EVT#"}, ConsistentRead=True)
        while True:
            r = self.table.query(**kw)
            items += r["Items"]
            if "LastEvaluatedKey" not in r:
                return [_clean(i) for i in sorted(items, key=lambda i: i["SK"])]
            kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]

    # ------------------------------------------------------------ setup helpers
    def put_shelter(self, shelter_id, category, capacity, out_of_service=0, now=None, **extra):
        _id("shelter_id", shelter_id)
        if category not in CATEGORIES or not (0 <= out_of_service <= capacity):
            raise AlaavError("VALIDATION_ERROR", "bad category/capacity")
        now = int(now if now is not None else time.time())
        item = dict(_to_ddb(extra), PK=f"SHELTER#{shelter_id}", SK="META", shelter_id=shelter_id, category=category,
                    capacity=capacity, available=capacity - out_of_service, held=0, occupied=0,
                    out_of_service=out_of_service, version=0, last_updated=now)
        self.table.put_item(Item=item)

    def create_case(self, case_id, now=None, status="NEW", extra=None):
        """Create a case. Returns (item, created). A second create with the same id returns the existing
        item and created=False (this is what makes duplicate submits idempotent)."""
        _id("case_id", case_id)
        now = int(now if now is not None else time.time())
        item = dict(_to_ddb(extra or {}), PK=f"CASE#{case_id}", SK="META", case_id=case_id, status=status,
                    created_at=now, updated_at=now, GSI1PK=f"STATUS#{status}", GSI1SK=f"{now:013d}",
                    reroutes=0, ttl=now + PRIVACY_TTL_S)
        try:
            self.table.put_item(Item=item, ConditionExpression="attribute_not_exists(PK)")
            return _clean(item), True
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            return self.get_case(case_id), False

    def set_case_plan(self, case_id, plan, now):
        """Informational: the matcher output + explanation shown in the UI. Not part of any invariant."""
        self.table.update_item(
            Key={"PK": f"CASE#{case_id}", "SK": "META"}, ConditionExpression="attribute_exists(PK)",
            UpdateExpression="SET #p = :p, explanation = :e, updated_at = :n",
            ExpressionAttributeNames={"#p": "plan"},
            ExpressionAttributeValues={":p": _to_ddb(plan), ":e": plan.get("explanation", ""), ":n": int(now)})

    def set_hold_expiry_scheduled(self, hold_id, ok):
        self.table.update_item(Key={"PK": f"HOLD#{hold_id}", "SK": "META"},
                               UpdateExpression="SET expiry_scheduled = :b",
                               ExpressionAttributeValues={":b": bool(ok)})

    def escalate_case(self, case_id, reason_codes, now):
        """NEW/MATCHED -> NEEDS_REVIEW + audit event, atomically. Returns False if the case had moved on."""
        now = int(now)
        items = [{"Update": {
            "Key": {"PK": f"CASE#{case_id}", "SK": "META"},
            "UpdateExpression": "SET #s = :s, GSI1PK = :g, updated_at = :n REMOVE active_hold_id",
            "ConditionExpression": "attribute_exists(PK) AND #s IN (:a, :b)",
            "ExpressionAttributeNames": {"#s": "status"},
            "ExpressionAttributeValues": {":s": "NEEDS_REVIEW", ":g": "STATUS#NEEDS_REVIEW", ":n": now,
                                          ":a": "NEW", ":b": "MATCHED"}}},
            self._audit_item(case_id, now, type="CASE_ESCALATED", from_state=None, to_state=None,
                             actor_role="system", reasons=list(reason_codes))]
        codes, _ = self._transact(items)
        return codes is None

    # ------------------------------------------------------------ reads used by the flow / sweeper / API
    def _scan_all(self, **kw):
        kw.setdefault("ConsistentRead", True)
        out = []
        while True:
            r = self.table.scan(**kw)
            out += r["Items"]
            if "LastEvaluatedKey" not in r:
                return [_clean(i) for i in out]
            kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]

    def list_shelters(self):
        """Consistent read of every shelter (demo scale: ~12). Never returns PIN hashes."""
        items = self._scan_all(FilterExpression=Attr("PK").begins_with("SHELTER#") & Attr("SK").eq("META"))
        return [{k: v for k, v in i.items() if k != "pin_hash"} for i in items]

    def list_shelter_holds(self, shelter_id):
        """Shelter inbox via GSI2 (eventually consistent; every ACTION is still validated by the transaction)."""
        _id("shelter_id", shelter_id)
        out, kw = [], dict(IndexName="GSI2", KeyConditionExpression="GSI2PK = :p",
                           ExpressionAttributeValues={":p": f"SHELTER#{shelter_id}"})
        while True:
            r = self.table.query(**kw)
            out += [_clean(i) for i in r["Items"] if i["PK"].startswith("HOLD#")]
            if "LastEvaluatedKey" not in r:
                return out
            kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]

    def list_expired_holds(self, now):
        return self._scan_all(FilterExpression=Attr("PK").begins_with("HOLD#") & Attr("state").eq("HELD")
                              & Attr("expires_at").lte(int(now)))

    def list_cases_by_status(self, status, limit=100):
        r = self.table.query(IndexName="GSI1", KeyConditionExpression="GSI1PK = :p",
                             ExpressionAttributeValues={":p": f"STATUS#{status}"}, Limit=limit,
                             ScanIndexForward=False)
        return [_clean(i) for i in r["Items"] if i["SK"] == "META"]

    # ------------------------------------------------------------ audit
    @staticmethod
    def _audit_item(case_id, now, seq=0, **f):
        ms = int(time.time() * 1000)     # seq orders several events written in the same transaction
        return {"Put": {"Item": dict(
            f, PK=f"CASE#{case_id}", SK=f"EVT#{ms:013d}#{seq:02d}#{uuid.uuid4().hex[:8]}", case_id=case_id,
            at=now, ttl=now + PRIVACY_TTL_S)}}

    # ------------------------------------------------------------ transaction runner
    def _transact(self, items):
        """Returns None on success; on cancellation returns the list of per-item reason codes."""
        for attempt in range(MAX_ATTEMPTS):
            try:
                self.client.transact_write_items(
                    TransactItems=[dict(i, **{k: dict(v, TableName=self.table_name) for k, v in i.items()})
                                   for i in items])
                return None, attempt + 1
            except ClientError as e:
                code = e.response["Error"]["Code"]
                if code == "TransactionCanceledException":
                    codes = [r.get("Code") for r in e.response.get("CancellationReasons", [])]
                    contended = any(c in RETRYABLE_CANCEL for c in codes)
                    # A condition failure is only trustworthy when no other item was in conflict: a
                    # conflicting item (e.g. the idempotency record) was NOT evaluated, so the combination
                    # can be misread (found by test: concurrent same-key replays looked like case conflicts).
                    if "ConditionalCheckFailed" in codes and not contended:
                        return codes, attempt + 1                      # real, non-retryable
                    if codes and all(c in (None, "None", "ConditionalCheckFailed") or c in RETRYABLE_CANCEL
                                     for c in codes) and contended:
                        _sleep_backoff(attempt)
                        continue
                    raise AlaavError("INTERNAL", "transaction cancelled", reasons=codes)
                if code in RETRYABLE_CLIENT:
                    _sleep_backoff(attempt)
                    continue
                raise
        raise AlaavError("CONFLICT_RETRY_EXHAUSTED", "too much contention, request not applied; safe to retry",
                         attempts=MAX_ATTEMPTS)

    # ------------------------------------------------------------ RESERVE (hold)
    def reserve(self, case_id, shelter_id, beds, idem_key, allowed_categories, now=None, hold_seconds=600,
                review=None):
        """review={"role": "control", "note": str|None} turns this into a human assignment of a NEEDS_REVIEW case
        (same transaction, same capacity guard; see states.REVIEW_ASSIGN_*)."""
        if review is not None and review.get("role") not in states.REVIEW_ASSIGN_ROLES:
            raise AlaavError("FORBIDDEN", "only the control role may assign a case from review")
        _id("case_id", case_id), _id("shelter_id", shelter_id), _id("idem_key", idem_key)
        if type(beds) is not int or not 1 <= beds <= MAX_BEDS:
            raise AlaavError("VALIDATION_ERROR", f"beds must be an int in 1..{MAX_BEDS}", field="beds")
        cats = list(allowed_categories or [])
        if not cats or not set(cats) <= CATEGORIES:
            raise AlaavError("VALIDATION_ERROR", "allowed_categories must be a non-empty subset of "
                             f"{sorted(CATEGORIES)}", field="allowed_categories")
        if type(hold_seconds) is not int or not 1 <= hold_seconds <= 3600:
            raise AlaavError("VALIDATION_ERROR", "hold_seconds must be 1..3600", field="hold_seconds")
        now = int(now if now is not None else time.time())
        hold_id = "H-" + uuid.uuid4().hex[:16]
        expires_at = now + hold_seconds
        cat_names = {f":c{i}": c for i, c in enumerate(cats)}

        if review is None:
            case_cond = ("attribute_exists(PK) AND #s IN (:s1, :s2) AND "
                         "(attribute_not_exists(reroutes) OR reroutes <= :maxr)")
        else:    # a human decision: only NEEDS_REVIEW (never races the auto-planner); the cap does not apply
            case_cond = "attribute_exists(PK) AND #s = :nr"
        case_vals = {":ip": "IN_PROGRESS", ":g1": "STATUS#IN_PROGRESS", ":h": hold_id, ":now": now}
        if review is None:
            case_vals.update({":maxr": MAX_REROUTES, ":s1": states.RESERVABLE_CASE_STATES[0],
                              ":s2": states.RESERVABLE_CASE_STATES[1]})
        else:
            case_vals[":nr"] = states.REVIEW_ASSIGN_FROM
        items = [
            {"Update": {   # 0: shelter capacity, re-validated here, never from cache
                "Key": {"PK": f"SHELTER#{shelter_id}", "SK": "META"},
                "UpdateExpression": "SET available = available - :n, held = held + :n, #v = #v + :one, "
                                    "last_updated = :now",
                "ConditionExpression": "attribute_exists(PK) AND available >= :n AND category IN ("
                                       + ",".join(cat_names) + ")",
                "ExpressionAttributeNames": {"#v": "version"},
                "ExpressionAttributeValues": dict(cat_names, **{":n": beds, ":one": 1, ":now": now})}},
            {"Put": {      # 1: idempotency key
                "Item": {"PK": f"IDEM#{idem_key}", "SK": "META", "hold_id": hold_id, "case_id": case_id,
                         "shelter_id": shelter_id, "beds": beds, "ttl": now + PRIVACY_TTL_S},
                "ConditionExpression": "attribute_not_exists(PK)"}},
            {"Put": {      # 2: the hold itself
                "Item": {"PK": f"HOLD#{hold_id}", "SK": "META", "hold_id": hold_id, "case_id": case_id,
                         "shelter_id": shelter_id, "beds": beds, "state": "HELD", "version": 1,
                         "created_at": now, "expires_at": expires_at, "idem_key": idem_key,
                         "GSI2PK": f"SHELTER#{shelter_id}", "GSI2SK": f"HELD#{now:013d}",
                         "ttl": now + PRIVACY_TTL_S},
                "ConditionExpression": "attribute_not_exists(PK)"}},
            {"Update": {   # 3: case must still be reservable (blocks a 2nd active hold for one case)
                "Key": {"PK": f"CASE#{case_id}", "SK": "META"},
                "UpdateExpression": "SET #s = :ip, GSI1PK = :g1, active_hold_id = :h, updated_at = :now",
                "ConditionExpression": case_cond,
                "ExpressionAttributeNames": {"#s": "status"},
                "ExpressionAttributeValues": case_vals}},
            self._audit_item(case_id, now, seq=1 if review else 0, type="HOLD_CREATED", hold_id=hold_id,
                             shelter_id=shelter_id, beds=beds, from_state=None, to_state="HELD",
                             actor_role="system", hold_version=1),
        ]
        if review is not None:
            items.append(self._audit_item(
                case_id, now, seq=0, type="CASE_REVIEW_ASSIGNED", from_state=states.REVIEW_ASSIGN_FROM,
                to_state="MATCHED", actor_role="control", via="api", shelter_id=shelter_id, hold_id=hold_id,
                beds=beds, **({"reviewer_note": review["note"]} if review.get("note") else {})))
            items[2]["Put"]["Item"]["manual"] = True       # the hold item
        codes, attempts = self._transact(items)
        try:
            return self._reserve_outcome(codes, attempts, hold_id, expires_at, case_id, shelter_id, beds,
                                         idem_key, cats)
        except AlaavError as e:
            e.details.setdefault("attempts", attempts)
            raise

    def _reserve_outcome(self, codes, attempts, hold_id, expires_at, case_id, shelter_id, beds, idem_key, cats):
        if codes is None:
            return {"ok": True, "replayed": False, "hold_id": hold_id, "state": "HELD", "version": 1,
                    "beds": beds, "expires_at": expires_at, "attempts": attempts}
        if codes[1] == "ConditionalCheckFailed":
            return self._replay(idem_key, case_id, shelter_id, beds, attempts)
        if codes[3] == "ConditionalCheckFailed":
            c = self.get_case(case_id)
            if c is None:
                raise AlaavError("CASE_NOT_FOUND", "no such case", case_id=case_id)
            if c["status"] in states.RESERVABLE_CASE_STATES and c.get("reroutes", 0) > MAX_REROUTES:
                raise AlaavError("REROUTE_CAP_EXCEEDED", f"case already used {MAX_REROUTES} re-routes",
                                 case_id=case_id, reroutes=c.get("reroutes"))
            raise AlaavError("CASE_STATE_CONFLICT", "case is not in a reservable state",
                             case_id=case_id, status=c["status"], active_hold_id=c.get("active_hold_id"))
        if codes[0] == "ConditionalCheckFailed":
            s = self.get_shelter(shelter_id)
            if s is None:
                raise AlaavError("SHELTER_NOT_FOUND", "no such shelter", shelter_id=shelter_id)
            if s["category"] not in cats:
                raise AlaavError("INELIGIBLE_CATEGORY", "shelter category not eligible for this case",
                                 shelter_category=s["category"], allowed=cats)
            raise AlaavError("INSUFFICIENT_CAPACITY", "not enough beds available", shelter_id=shelter_id,
                             requested=beds, available=s["available"])
        raise AlaavError("INTERNAL", "unclassified cancellation", reasons=codes)

    def _replay(self, idem_key, case_id, shelter_id, beds, attempts):
        idem = self._get(f"IDEM#{idem_key}")
        if idem is None:
            raise AlaavError("INTERNAL", "idempotency record missing")
        if (idem["case_id"], idem["shelter_id"], idem["beds"]) != (case_id, shelter_id, beds):
            raise AlaavError("IDEMPOTENCY_KEY_REUSED", "key was used with different parameters")
        h = self.get_hold(idem["hold_id"])
        return {"ok": True, "replayed": True, "hold_id": h["hold_id"], "state": h["state"],
                "version": h["version"], "beds": h["beds"], "expires_at": h["expires_at"], "attempts": attempts}

    # ------------------------------------------------------------ TRANSITIONS
    def transition(self, hold_id, to_state, actor, expected_version=None, now=None):
        """Validate + apply one hold transition atomically. Returns {"result": "applied"|"noop", ...}.

        noop = the world already is (or can no longer become) what the caller wants because of a
        duplicate/stale delivery; nothing is written. Illegal requests raise AlaavError.
        """
        _id("hold_id", hold_id)
        if to_state not in states.HOLD_STATES:
            raise AlaavError("VALIDATION_ERROR", f"unknown state {to_state}", field="to_state")
        now = int(now if now is not None else time.time())
        role = (actor or {}).get("role")

        for _ in range(4):
            h = self.get_hold(hold_id)
            if h is None:
                raise AlaavError("HOLD_NOT_FOUND", "no such hold", hold_id=hold_id)
            cur = h["state"]
            spec = states.TRANSITIONS.get((cur, to_state))

            # --- duplicate / stale delivery handling (idempotent, writes nothing)
            if cur == to_state and to_state in states.TARGETS:
                return {"result": "noop", "reason": f"ALREADY_{to_state}", "hold_id": hold_id,
                        "state": cur, "version": h["version"]}
            if expected_version is not None and h["version"] != expected_version:
                return {"result": "noop", "reason": "STALE_VERSION", "hold_id": hold_id, "state": cur,
                        "version": h["version"], "expected_version": expected_version}
            if spec is None:
                if role == "scheduler" and to_state == "EXPIRED":   # expiry event for a non-HELD hold
                    return {"result": "noop", "reason": f"NOT_HELD_IS_{cur}", "hold_id": hold_id,
                            "state": cur, "version": h["version"]}
                raise AlaavError("ILLEGAL_TRANSITION", f"{cur} -> {to_state} is not allowed",
                                 hold_id=hold_id, from_state=cur, to_state=to_state)

            # --- authorization
            if role not in spec.roles:
                raise AlaavError("FORBIDDEN", f"role {role!r} may not do {cur} -> {to_state}",
                                 allowed_roles=sorted(spec.roles))
            if role == "shelter" and actor.get("shelter_id") != h["shelter_id"]:
                raise AlaavError("FORBIDDEN", "shelter may only act on its own holds")

            # --- time rules
            if to_state == "EXPIRED" and now < h["expires_at"]:
                return {"result": "noop", "reason": "NOT_YET_EXPIRED", "hold_id": hold_id, "state": cur,
                        "version": h["version"], "expires_at": h["expires_at"]}
            if to_state == "CONFIRMED" and now >= h["expires_at"]:
                raise AlaavError("HOLD_EXPIRED", "hold deadline passed; it cannot be confirmed",
                                 hold_id=hold_id, expires_at=h["expires_at"])

            codes, attempts = self._transact(self._transition_items(h, to_state, spec, role, now,
                                                                       via=(actor or {}).get("via", "api"),
                                                                       reason=(actor or {}).get("reason")))
            if codes is None:
                return {"result": "applied", "hold_id": hold_id, "from_state": cur, "state": to_state,
                        "version": h["version"] + 1, "attempts": attempts}
            if codes[0] == "ConditionalCheckFailed" or codes[-1] == "ConditionalCheckFailed" \
                    or "ConditionalCheckFailed" in codes:
                continue        # someone else moved it first: re-read and re-decide (noop / illegal)
        raise AlaavError("CONFLICT_RETRY_EXHAUSTED", "hold kept changing underneath us; safe to retry")

    def _transition_items(self, h, to, spec, role, now, via="direct", reason=None):
        n, sid, cid, hid = h["beds"], h["shelter_id"], h["case_id"], h["hold_id"]
        hold_upd = {"Update": {
            "Key": {"PK": f"HOLD#{hid}", "SK": "META"},
            "UpdateExpression": "SET #st = :to, #v = #v + :one, GSI2SK = :g2, updated_at = :now, decided_by = :by, "
                                "decided_via = :via",
            "ConditionExpression": "#st = :from AND #v = :ver",
            "ExpressionAttributeNames": {"#st": "state", "#v": "version"},
            "ExpressionAttributeValues": {":to": to, ":from": h["state"], ":ver": h["version"], ":one": 1,
                                          ":g2": f"{to}#{h['created_at']:013d}", ":now": now, ":by": role,
                                          ":via": via}}}
        items = [hold_upd]
        if (spec.d_available, spec.d_held, spec.d_occupied) != (0, 0, 0):
            conds = ["attribute_exists(PK)"]
            if spec.d_held < 0:
                conds.append("held >= :n")
            if spec.d_occupied < 0:
                conds.append("occupied >= :n")
            items.append({"Update": {
                "Key": {"PK": f"SHELTER#{sid}", "SK": "META"},
                "UpdateExpression": "SET available = available + :da, held = held + :dh, "
                                    "occupied = occupied + :do, #v = #v + :one, last_updated = :now",
                "ConditionExpression": " AND ".join(conds),
                "ExpressionAttributeNames": {"#v": "version"},
                "ExpressionAttributeValues": {":da": spec.d_available * n, ":dh": spec.d_held * n,
                                              ":do": spec.d_occupied * n, ":one": 1, ":now": now, ":n": n}}})
        escalated = False
        if spec.case_status:
            status = spec.case_status
            vals = {":g1": None, ":now": now, ":h": hid}
            cond = "active_hold_id = :h"
            upd = "SET #s = :s, GSI1PK = :g1, updated_at = :now"
            add = ""
            if to in states.REROUTE_TO:
                # re-route accounting + cap, atomically with the state change (CLAUDE.md section 6)
                case = self.get_case(cid)
                r = int(case.get("reroutes", 0)) if case else 0
                escalated = r + 1 > MAX_REROUTES
                if escalated:
                    status = "NEEDS_REVIEW"
                upd += ", reroutes = :rnew"
                add = " ADD tried_shelters :ss"
                cond += " AND reroutes = :r"
                vals.update({":rnew": r + 1, ":r": r, ":ss": {sid}})
            vals.update({":s": status, ":g1": f"STATUS#{status}"})
            if spec.release_case_hold:
                upd += " REMOVE active_hold_id"
            items.append({"Update": {
                "Key": {"PK": f"CASE#{cid}", "SK": "META"}, "UpdateExpression": upd + add,
                "ConditionExpression": cond,
                "ExpressionAttributeNames": {"#s": "status"}, "ExpressionAttributeValues": vals}})
        items.append(self._audit_item(cid, now, type="HOLD_TRANSITION", hold_id=hid, shelter_id=sid, beds=n,
                                      from_state=h["state"], to_state=to, actor_role=role, via=via,
                                      hold_version=h["version"] + 1, **({"reason": reason} if reason else {})))
        if escalated:
            items.append(self._audit_item(cid, now, seq=1, type="CASE_ESCALATED", from_state=None, to_state=None,
                                          actor_role="system", hold_id=hid,
                                          reasons=["REROUTE_CAP_EXCEEDED"]))
        return items

    # ------------------------------------------------------------ verification helpers (used by tests)
    def list_holds_consistent(self, shelter_id):
        """TEST/DIAGNOSTIC ONLY: strongly consistent scan (GSIs are eventually consistent)."""
        items, kw = [], dict(
            FilterExpression=Attr("PK").begins_with("HOLD#") & Attr("shelter_id").eq(shelter_id),
            ConsistentRead=True)
        while True:
            r = self.table.scan(**kw)
            items += r["Items"]
            if "LastEvaluatedKey" not in r:
                return [_clean(i) for i in items]
            kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]

    def assert_invariant(self, shelter_id):
        """available + held + occupied + out_of_service == capacity, no negatives, and counters
        agree with the actual holds (held == sum HELD beds; occupied == sum CONFIRMED+ARRIVED beds)."""
        s = self.get_shelter(shelter_id)
        for k in ("available", "held", "occupied", "out_of_service"):
            assert s[k] >= 0, f"{k} negative: {s}"
        assert s["available"] + s["held"] + s["occupied"] + s["out_of_service"] == s["capacity"], s
        holds = self.list_holds_consistent(shelter_id)
        assert s["held"] == sum(h["beds"] for h in holds if h["state"] == "HELD"), (s, holds)
        baseline = s.get("seed_occupied", 0)      # SIMULATED people already inside at the start of the night
        assert s["occupied"] == baseline + sum(h["beds"] for h in holds if h["state"] in ("CONFIRMED", "ARRIVED")), (s, holds)
        by_case = {}
        for h in holds:
            if h["state"] in ("HELD", "CONFIRMED"):
                by_case[h["case_id"]] = by_case.get(h["case_id"], 0) + 1
        assert all(v == 1 for v in by_case.values()), f"duplicate active hold: {by_case}"

    def test_cleanup(self, tag):
        """Delete every item created by one test run (ids carry the run tag)."""
        flt = Attr("PK").contains(tag) | Attr("shelter_id").contains(tag)
        kw, keys = dict(FilterExpression=flt, ProjectionExpression="PK, SK", ConsistentRead=True), []
        while True:
            r = self.table.scan(**kw)
            keys += [{"PK": i["PK"], "SK": i["SK"]} for i in r["Items"]]
            if "LastEvaluatedKey" not in r:
                break
            kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]
        with self.table.batch_writer() as bw:
            for k in keys:
                bw.delete_item(Key=k)
