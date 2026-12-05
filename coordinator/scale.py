"""Scale report and staff-adopted check intervals (ticket 15, worked example 6).

The coordinator never stretches a check on its own. ``scale_report`` compares
the SEN-1 rounds the registry needs with the rounds the registered volunteers
can walk inside the hard limits, and recommends the first step of a fixed ladder
that fits: drop ORD-3 and HEAT-4 first, then stretch the lowest priority tier to
48 h and 72 h, then the middle tier. The top tier always keeps daily checks.
Nothing changes until a named staff member adopts a policy; until then every
SEN-1 person is checked against 24 h and escalated after it (ticket 07).

Why rounds and not visits: a round is a pair in one stairwell for up to 2 h
(8 flats at 15 min). Each round costs a volunteer one energy point whatever its
length (ticket 04: moderate work −1 per started 2 h), so a volunteer reporting
energy 4 walks at most 3 rounds a day. A stairwell needs a round as often as the
shortest interval among its people; one round also checks its other people.
Stretching a lower tier therefore only saves rounds in stairwells without
top-priority people.

Pure arithmetic, no clock, no model. The figures are synthetic planning
assumptions, printed with the report.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .eligibility import parse_window
from .fatigue import (COLD_DAY_CAP_H, COLD_SHIFT_CAP_H, ENERGY_SEATED_ONLY_AT, MIN_WARM_REST_H,
                      WORK_24H_CAP_H)

DEFAULT_INTERVAL_H = 24
MAX_INTERVAL_H = 72
DROPPABLE_TYPES = ("ORD-3", "HEAT-4")          # dropped first (spec §7 example 6, ticket 15)
# Tiers by the ticket-07 priority score (higher first). Staff can choose others.
DEFAULT_TIERS = (("top", 16), ("middle", 10), ("low", 0))
FLATS_PER_ROUND = 8                            # one stairwell, 15 min per flat
ROUND_HOURS = 2.0
TYPICAL_ENERGY = 4                             # assumed check-in report for planning
ROUNDS_PER_VOLUNTEER = TYPICAL_ENERGY - ENERGY_SEATED_ONLY_AT   # moderate rounds before energy 1


@dataclass(frozen=True)
class Tier:
    name: str
    min_priority: int
    hours: int

    def as_dict(self):
        return {"name": self.name, "min_priority": self.min_priority, "hours": self.hours}


def volunteer_hours_per_day(availability: Sequence[str], cold_tolerance_hours: float) -> float:
    """Outdoor hours one volunteer can give a day inside the hard limits.

    Bounded by their availability windows (minus a warm rest once the cold cap
    per shift is reached), the cold cap per shift (or lower self-declared
    tolerance) twice a day, the 8 h cold cap per day and the 10 h cap per 24 h.
    """
    window = sum((e - s) / 60 for s, e in (parse_window(w) for w in availability))
    shift = min(COLD_SHIFT_CAP_H, max(0.0, float(cold_tolerance_hours)))
    if shift <= 0:
        return 0.0
    if window <= shift:
        return round(window, 2)
    return round(min(window - MIN_WARM_REST_H, 2 * shift, COLD_DAY_CAP_H, WORK_24H_CAP_H), 2)


def volunteer_rounds_per_day(availability: Sequence[str], cold_tolerance_hours: float) -> int:
    """Rounds one volunteer can walk a day: energy-limited, and hours-limited."""
    hours = volunteer_hours_per_day(availability, cold_tolerance_hours)
    return min(ROUNDS_PER_VOLUNTEER, math.floor(hours / ROUND_HOURS + 1e-9))


def tier_of(priority: int, tiers: Sequence[Tier]) -> Tier:
    return next(t for t in sorted(tiers, key=lambda t: -t.min_priority) if priority >= t.min_priority)


def validate_tiers(tiers: Iterable[dict]) -> List[Tier]:
    from .service import CoordinatorError
    try:
        out = [Tier(str(t["name"]).strip(), int(t["min_priority"]), int(t["hours"])) for t in tiers]
    except (KeyError, TypeError, ValueError):
        raise CoordinatorError("each tier needs a name, a whole-number min_priority and hours")
    out.sort(key=lambda t: -t.min_priority)
    if not out or any(not t.name for t in out):
        raise CoordinatorError("give at least one named tier")
    if len({t.min_priority for t in out}) != len(out) or len({t.name for t in out}) != len(out):
        raise CoordinatorError("tier names and minimum priorities must be distinct")
    if out[-1].min_priority != 0:
        raise CoordinatorError("the lowest tier must start at priority 0 so every person has an interval")
    if out[0].hours != DEFAULT_INTERVAL_H:
        raise CoordinatorError("the top priority tier keeps daily (24 h) checks")
    if any(not DEFAULT_INTERVAL_H <= t.hours <= MAX_INTERVAL_H for t in out):
        raise CoordinatorError(f"check intervals must be {DEFAULT_INTERVAL_H}–{MAX_INTERVAL_H} h")
    if any(lo.hours < hi.hours for hi, lo in zip(out, out[1:])):
        raise CoordinatorError("a lower priority tier cannot be checked more often than a higher one")
    return out


def _ladder(tiers: Sequence[Tier]):
    """Fixed order of relaxations: drop ORD-3/HEAT-4, then stretch from the bottom tier up."""
    hours = {t.name: DEFAULT_INTERVAL_H for t in tiers}
    yield "all tiers daily", dict(hours), False
    yield "drop ORD-3 and HEAT-4", dict(hours), True
    for t in sorted(tiers, key=lambda t: t.min_priority)[:-1]:   # never the top tier
        for h in (48, 72):
            hours[t.name] = h
            yield f"{t.name} tier every {h} h", dict(hours), True


def scale_report(people: Sequence[Tuple[int, object]], volunteers: Sequence[dict], *,
                 tiers: Sequence[tuple] = DEFAULT_TIERS, other_work_hours: float = 0.0,
                 droppable_hours: float = 0.0) -> dict:
    """Recommend what to drop or stretch so SEN-1 rounds fit volunteer capacity.

    ``people``: (ticket-07 priority score, stairwell key) per SEN-1 person; a key of
    None groups people into stairwells of 8 in the order given.
    ``volunteers``: dicts with ``availability`` and ``cold_tolerance_hours``.
    ``other_work_hours``: volunteer-hours a day of other catalog work, of which
    ``droppable_hours`` are ORD-3 and HEAT-4.
    """
    base = [Tier(name, min_p, DEFAULT_INTERVAL_H) for name, min_p in tiers]
    validate_tiers(t.as_dict() for t in base)
    counts: Dict[str, int] = {t.name: 0 for t in base}
    stairwells: Dict[object, List[str]] = {}
    for i, (priority, place) in enumerate(people):
        tier = tier_of(priority, base).name
        counts[tier] += 1
        stairwells.setdefault(place if place is not None else ("group", i // FLATS_PER_ROUND), []).append(tier)
    slots = sum(volunteer_rounds_per_day(v["availability"], v["cold_tolerance_hours"]) for v in volunteers)
    steps, chosen = [], None
    for label, hours, dropped in _ladder(base):
        other = other_work_hours - (droppable_hours if dropped else 0.0)
        capacity = max(0, math.floor((slots - other / ROUND_HOURS) / 2))
        demand = math.ceil(sum(math.ceil(len(members) / FLATS_PER_ROUND) * DEFAULT_INTERVAL_H
                               / min(hours[t] for t in members) for members in stairwells.values()))
        step = {"step": label, "intervals_h": hours, "dropped_types": list(DROPPABLE_TYPES) if dropped else [],
                "rounds_needed_per_day": demand, "rounds_possible_per_day": capacity,
                "fits": demand <= capacity}
        steps.append(step)
        if chosen is None and step["fits"]:
            chosen = step
    final = chosen or steps[-1]
    policy = {"tiers": [Tier(t.name, t.min_priority, final["intervals_h"][t.name]).as_dict() for t in base],
              "dropped_types": final["dropped_types"]}
    shortfall = max(0, final["rounds_needed_per_day"] - final["rounds_possible_per_day"])
    return {
        "people": len(people), "volunteers": len(volunteers), "stairwells": len(stairwells),
        "tier_counts": counts, "volunteer_round_slots_per_day": slots,
        "other_work_hours_per_day": round(other_work_hours, 1),
        "assumptions": {
            "round": f"a pair, one stairwell, up to {FLATS_PER_ROUND} flats in {ROUND_HOURS:g} h",
            "rounds_per_volunteer": f"≤{ROUNDS_PER_VOLUNTEER} a day (energy {TYPICAL_ENERGY} at check-in, "
                                    "−1 per round), fewer when the limits leave less than 2 h a round",
            "limits": f"cold ≤{COLD_SHIFT_CAP_H:g} h per shift (or tolerance), ≤{COLD_DAY_CAP_H:g} h a day, "
                      f"≤{WORK_24H_CAP_H:g} h per 24 h; pairs",
            "note": "synthetic planning figures, not measurements"},
        "steps": steps,
        "recommendation": {
            "step": final["step"], "policy": policy, "fits": final["fits"],
            "unserved_rounds_per_day": shortfall,
            "action": ("adopt this check policy (a named staff decision)" if final["fits"] else
                       f"even at the widest policy {shortfall} rounds a day go unwalked: adopt it, keep the "
                       "top tier first, relay unserved urgent people to services and request volunteers from HQ")},
    }


def format_scale_report(r: dict) -> str:
    a = r["assumptions"]
    lines = [f"Scale report: {r['people']} people needing SEN-1 checks in {r['stairwells']} stairwells, "
             f"{r['volunteers']} volunteers",
             "Tiers (by priority score): " + ", ".join(f"{k} {v}" for k, v in r["tier_counts"].items()),
             f"Volunteer round slots a day inside the limits: {r['volunteer_round_slots_per_day']}; "
             f"other work: {r['other_work_hours_per_day']:g} volunteer-hours a day",
             f"Assumptions: {a['round']}; {a['rounds_per_volunteer']}; {a['limits']}. {a['note']}.", ""]
    for s in r["steps"]:
        mark = "fits" if s["fits"] else "short"
        lines.append(f"  {s['step']:<28} needs {s['rounds_needed_per_day']:>5} rounds/day, "
                     f"can walk {s['rounds_possible_per_day']:>5}: {mark}")
    rec = r["recommendation"]
    lines += ["", f"Recommendation: {rec['step']}",
              "  " + "; ".join(f"{t['name']} (priority ≥{t['min_priority']}) every {t['hours']} h"
                               for t in rec["policy"]["tiers"]),
              "  dropped first: " + (", ".join(rec["policy"]["dropped_types"]) or "nothing"),
              f"  {rec['action']}",
              "Nothing changes until a named staff member adopts a check policy."]
    return "\n".join(lines)


class CheckPolicyOperations:
    """Append-only, staff-adopted check intervals. The latest adoption is in force."""

    def check_policy(self) -> Optional[dict]:
        row = self.conn.execute("SELECT * FROM check_policies ORDER BY id DESC LIMIT 1").fetchone()
        if row is None:
            return None
        return dict(row, tiers=json.loads(row["tiers"]), dropped_types=json.loads(row["dropped_types"]))

    def check_interval_hours(self, priority: int, check_type: str = "SEN-1", policy=None) -> int:
        """SEN-2 (oxygen, ventilators) is never stretched."""
        policy = self.check_policy() if policy is None else policy
        if check_type != "SEN-1" or not policy:
            return DEFAULT_INTERVAL_H
        for t in sorted(policy["tiers"], key=lambda t: -t["min_priority"]):
            if priority >= t["min_priority"]:
                return t["hours"]
        return DEFAULT_INTERVAL_H

    def dropped_types(self) -> List[str]:
        policy = self.check_policy()
        return policy["dropped_types"] if policy else []

    def adopt_check_policy(self, actor: str, tiers: Iterable[dict], dropped_types: Iterable[str] = (),
                           note: str = "") -> int:
        from .service import CoordinatorError, _required_text
        actor = _required_text(actor, "staff name")
        valid = validate_tiers(tiers)
        dropped = sorted({d.strip().upper() for d in dropped_types if d.strip()})
        if not set(dropped) <= set(DROPPABLE_TYPES):
            raise CoordinatorError("only " + " and ".join(DROPPABLE_TYPES) + " can be dropped")
        payload = {"tiers": [t.as_dict() for t in valid], "dropped_types": dropped, "note": (note or "").strip()}
        with self.conn:
            pid = self.conn.execute(
                "INSERT INTO check_policies (tiers, dropped_types, note, adopted_by, adopted_at) VALUES (?,?,?,?,?)",
                (json.dumps(payload["tiers"]), json.dumps(dropped), payload["note"], actor, self._now())).lastrowid
            self._event(actor, "check_policy.adopted", "check_policy", str(pid), payload)
        return pid

    def point_scale_report(self, tiers: Sequence[tuple] = DEFAULT_TIERS, horizon_h: int = 24) -> dict:
        """The scale report for this point's registry, volunteers and waiting work."""
        from datetime import datetime, timedelta
        from .catalog import CATALOG
        from .pairs import needs_pair
        people = []
        for n in self.list_needs():
            if n["check_type"] != "SEN-1":
                continue
            # One stairwell is "street building, stairwell X" in the address; without it, the address.
            people.append((n["priority"], n["address"].rsplit(", flat", 1)[0]))
        vols = [{"availability": v.availability, "cold_tolerance_hours": v.cold_tolerance_hours}
                for v in self.list_volunteers()]
        now = self.clock()
        other = droppable = 0.0
        for t in self.conn.execute(
                "SELECT * FROM task_instances WHERE type_id != 'SEN-1' AND status IN ('open','proposed','assigned') "
                "AND starts_at < ? AND ends_at > ?", ((now + timedelta(hours=horizon_h)).isoformat(timespec="minutes"),
                                                      now.isoformat(timespec="minutes"))):
            ttype = CATALOG[t["type_id"]]
            hours = (datetime.fromisoformat(t["ends_at"]) - datetime.fromisoformat(t["starts_at"])).total_seconds() / 3600
            hours *= 2 if needs_pair(t, ttype) else 1
            other += hours
            droppable += hours if t["type_id"] in DROPPABLE_TYPES else 0.0
        return scale_report(people, vols, tiers=tiers, other_work_hours=other, droppable_hours=droppable)
