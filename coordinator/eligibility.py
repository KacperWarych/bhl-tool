"""Stage 1 hard filter (spec §5.1), deterministic and model-free.

Rules covered here: required skill (verified where Q-V2 demands it), vetting
level, own car for driver tasks, self-declared physical capacity for heavy
tasks, and availability for the task's time block. Task-level exclusions
(spec §2.3) are enforced by `coordinator.safety` before this runs.
The service adds fatigue and energy checks (ticket 04). The service also enforces shift pairs and night lighting (ticket 05).
The service enforces route fuel and reservations (ticket 08).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Tuple

from .catalog import HEAVY, VERIFICATION_REQUIRED, TaskType, vetting_rank


@dataclass
class Volunteer:
    id: str
    name: str
    contact: str
    home_street: str
    home_building: str
    home_stairwell: str
    can_carry_20kg: bool
    can_climb_10_floors: bool
    cold_tolerance_hours: float
    availability: List[str]
    skills: Dict[str, bool]          # skill -> verified
    vetting: str = "none"
    languages: List[str] = field(default_factory=list)
    experience: List[str] = field(default_factory=list)
    own_resources: Dict[str, object] = field(default_factory=dict)
    constraints: str = ""


def parse_window(window: str) -> Tuple[int, int]:
    """'HH:MM-HH:MM' -> minutes since midnight; end may wrap past midnight."""
    try:
        start_s, end_s = window.strip().split("-")
        start, end = _minutes(start_s), _minutes(end_s)
    except ValueError:
        raise ValueError(f"availability window must look like 08:00-16:00, got {window!r}")
    if end <= start:
        end += 24 * 60
    return start, end


def _minutes(hhmm: str) -> int:
    h, m = hhmm.strip().split(":")
    h, m = int(h), int(m)
    if not (0 <= h <= 24 and 0 <= m < 60) or (h == 24 and m):
        raise ValueError(hhmm)
    return h * 60 + m


def fits_availability(windows: List[str], starts_at: datetime, ends_at: datetime) -> bool:
    start = starts_at.hour * 60 + starts_at.minute
    end = start + int((ends_at - starts_at).total_seconds() // 60)
    for w in windows:
        ws, we = parse_window(w)
        for offset in (0, 24 * 60):  # a block after midnight may sit in a wrapping window
            if ws <= start + offset and end + offset <= we:
                return True
    return False


def has_skill(v: Volunteer, skill: str) -> bool:
    if skill == "languages":
        return bool(v.languages)
    if skill not in v.skills:
        return False
    return v.skills[skill] or skill not in VERIFICATION_REQUIRED


def ineligibility_reasons(v: Volunteer, ttype: TaskType,
                          starts_at: datetime, ends_at: datetime) -> List[str]:
    """Empty list means eligible. Each reason names the rule that excluded."""
    reasons: List[str] = []
    if ttype.skills_any and not any(has_skill(v, s) for s in ttype.skills_any):
        unverified = [s for s in ttype.skills_any
                      if s in v.skills and s in VERIFICATION_REQUIRED and not v.skills[s]]
        if unverified:
            reasons.append("skill: " + ", ".join(unverified)
                           + " declared but not verified (required for this task)")
        else:
            reasons.append("skill: needs one of " + ", ".join(ttype.skills_any))
    if vetting_rank(v.vetting) < vetting_rank(ttype.vetting_min):
        reasons.append(f"vetting: {v.vetting} is below required {ttype.vetting_min}")
    if ttype.needs_car and not v.own_resources.get("car"):
        reasons.append("resources: needs own car")
    if ttype.effort == HEAVY and not v.can_carry_20kg:
        reasons.append("capacity: heavy task, cannot carry 20 kg (self-declared)")
    if ttype.needs_climb and not v.can_climb_10_floors:
        reasons.append("capacity: cannot climb 10 floors (self-declared)")
    if not fits_availability(v.availability, starts_at, ends_at):
        reasons.append("availability: time block outside " + ", ".join(v.availability))
    return reasons
