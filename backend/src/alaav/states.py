"""Hold state machine (CLAUDE.md section 7). Pure data, no AWS. ACKNOWLEDGED is cut by decision.

d_* are per-bed deltas applied to the shelter counters in the same transaction as the state change.
Every row conserves beds: d_available + d_held + d_occupied == 0.
"""
from dataclasses import dataclass

HOLD_STATES = {"HELD", "CONFIRMED", "ARRIVED", "DECLINED", "EXPIRED", "RELEASED", "CANCELLED"}
CASE_STATES = {"NEW", "NEEDS_REVIEW", "MATCHED", "IN_PROGRESS", "RESOLVED", "FAILED", "CANCELLED"}
RESERVABLE_CASE_STATES = ("NEW", "MATCHED")


@dataclass(frozen=True)
class Spec:
    roles: frozenset          # who may trigger
    d_available: int
    d_held: int
    d_occupied: int
    case_status: str | None   # case status after the transition (None = unchanged)
    release_case_hold: bool   # clear case.active_hold_id (case goes back to re-planning)


def _s(roles, da, dh, do, case_status, release):
    return Spec(frozenset(roles), da, dh, do, case_status, release)


TRANSITIONS = {
    ("HELD", "CONFIRMED"): _s({"shelter"}, 0, -1, +1, None, False),
    ("HELD", "DECLINED"): _s({"shelter"}, +1, -1, 0, "MATCHED", True),
    ("HELD", "EXPIRED"): _s({"scheduler"}, +1, -1, 0, "MATCHED", True),
    ("HELD", "CANCELLED"): _s({"operator"}, +1, -1, 0, "MATCHED", True),
    ("CONFIRMED", "ARRIVED"): _s({"shelter"}, 0, 0, 0, "RESOLVED", False),
    ("CONFIRMED", "RELEASED"): _s({"operator", "scheduler"}, +1, 0, -1, "MATCHED", True),   # no-show
    ("CONFIRMED", "CANCELLED"): _s({"operator"}, +1, 0, -1, "MATCHED", True),
}
TARGETS = {to for _, to in TRANSITIONS}
# Transitions that count as a re-route attempt on the case
REROUTE_TO = {"DECLINED", "EXPIRED"}


# Case transition driven by a human: NEEDS_REVIEW -> MATCHED -> IN_PROGRESS in ONE transaction (the reserve
# transaction), so a case is never left half-moved. Only the control role may fire it. The re-route cap does not
# apply to it (the cap stops automatic loops, not a person's decision); capacity/version guards still do.
REVIEW_ASSIGN_FROM = "NEEDS_REVIEW"
REVIEW_ASSIGN_ROLES = frozenset({"control"})
