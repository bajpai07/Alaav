"""Who may go where, and when a human must decide. Pure code, no LLM, no I/O (CLAUDE.md section 8).

Group fields are the MATCHER's input contract. Phase 5 extraction must map to it
(men = adults - women; the spec's `adults` field is ambiguous about whether it includes women).
"""
import math
from dataclasses import dataclass

from .errors import AlaavError

CATEGORIES = {"MEN", "WOMEN", "FAMILY", "SPECIAL"}
RELATIONSHIPS = {None, "family", "unrelated"}
MAX_GROUP_FOR_AUTO = 6              # more than this -> human review
MIN_CONFIDENCE = 0.8                # below this -> human review
CRITICAL_FIELDS = {"location", "men", "women", "children"}
MAX_COUNT = 100


def _bad(field, msg):
    raise AlaavError("VALIDATION_ERROR", f"{field}: {msg}", field=field)


def _count(field, v):
    if type(v) is not int or not 0 <= v <= MAX_COUNT:
        _bad(field, f"must be an int in 0..{MAX_COUNT}")


@dataclass(frozen=True)
class Group:
    men: int = 0
    women: int = 0
    children: int = 0
    relationship: str | None = None      # "family" | "unrelated" | None (unknown)
    medical: bool = False
    confidence: float | None = None      # extraction confidence 0..1; None = unknown
    missing: tuple = ()
    lat: float | None = None
    lng: float | None = None

    def __post_init__(self):
        for f in ("men", "women", "children"):
            _count(f, getattr(self, f))
        if self.relationship not in RELATIONSHIPS:
            _bad("relationship", "must be 'family', 'unrelated' or None")
        if type(self.medical) is not bool:
            _bad("medical", "must be a bool")
        if self.confidence is not None and (
                isinstance(self.confidence, bool) or not isinstance(self.confidence, (int, float))
                or not math.isfinite(self.confidence) or not 0 <= self.confidence <= 1):
            _bad("confidence", "must be a number in 0..1 or None")
        if (self.lat is None) != (self.lng is None):
            _bad("lat/lng", "give both or neither")
        if self.lat is not None:
            for f, lim in (("lat", 90), ("lng", 180)):
                v = getattr(self, f)
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or abs(v) > lim:
                    _bad(f, f"must be a finite number within +-{lim}")
        if not isinstance(self.missing, tuple) or not all(isinstance(m, str) for m in self.missing):
            _bad("missing", "must be a tuple of strings")


def _r(code, text):
    return {"code": code, "text": text}


def classify(g: Group):
    """-> {needs_review, review_reasons[], required_categories[], beds_needed, group_size}"""
    size = g.men + g.women + g.children
    reasons = []
    if size == 0:
        reasons.append(_r("NO_PEOPLE", "no people counted in the report"))
    if g.children and not (g.men or g.women):
        reasons.append(_r("CHILDREN_ALONE", "children reported with no adult: needs a person to decide"))
    if g.medical:
        reasons.append(_r("MEDICAL_CONCERN", "medical concern reported: not for automatic placement"))
    if size > MAX_GROUP_FOR_AUTO:
        reasons.append(_r("GROUP_TOO_LARGE", f"{size} people is more than {MAX_GROUP_FOR_AUTO}: needs a person"))
    if g.confidence is None or g.confidence < MIN_CONFIDENCE:
        c = "unknown" if g.confidence is None else f"{g.confidence:.2f}"
        reasons.append(_r("LOW_CONFIDENCE", f"extraction confidence {c} is below {MIN_CONFIDENCE}"))
    crit = sorted(set(g.missing) & CRITICAL_FIELDS)
    if crit:
        reasons.append(_r("MISSING_CRITICAL_FIELDS", "missing critical fields: " + ", ".join(crit)))
    if g.lat is None:
        reasons.append(_r("NO_LOCATION", "no GPS/pin location: cannot rank shelters"))

    mixed = g.men > 0 and (g.women > 0 or g.children > 0)
    if mixed and g.relationship != "family":
        why = "reported as unrelated" if g.relationship == "unrelated" else "relationship unknown"
        reasons.append(_r("MIXED_GROUP_NOT_CONFIRMED_FAMILY",
                          f"men together with women/children but not confirmed as one family ({why})"))

    required = []
    if not reasons:
        if g.men and not (g.women or g.children):
            required = ["MEN"]
        elif mixed:
            required = ["FAMILY"]
        else:
            required = ["WOMEN", "FAMILY"]
    return {"needs_review": bool(reasons), "review_reasons": reasons, "required_categories": required,
            "beds_needed": size, "group_size": size}
