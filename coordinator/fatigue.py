"""Fatigue and safety limits (ticket 04, spec §2.2.4-5, §5.1, §5.4, Q-F1..Q-F4).

Pure and deterministic: the service collects a volunteer's work, rests and
check-ins from the point file; this module reads no clock, database or model.

A candidate task is checked by adding it to the volunteer's timeline and
reporting every limit the result breaks *that involves the candidate*. Later
tasks the volunteer is already assigned to count too, so a task slotted in
before them cannot push their day over a cap either.

Limits (all hard, all override the volunteer's own report, Q-V3):
  cold per shift   <= 4 h in the cold between warm rests (lower if the
                   volunteer's self-declared cold tolerance is lower)
  rest             after 4 h in the cold: >= 1 h at a heating point with a
                   hot meal before the next outdoor task
  cold per day     <= 8 h in the cold per calendar day
  24 h cap         <= 10 h worked in any 24 h
  rest day         one rest day after 3 consecutive working days
  heavy in a row   after 2 heavy tasks in a row the next is light (or a rest)
  energy           1-5 self-report at check-in, lowered by each task since
                   then (light -0, moderate -1, heavy -2 per 2 h started);
                   energy <= 2 blocks heavy tasks, energy 1 leaves only
                   seated tasks (or rest)

What counts as a break (it ends a cold shift and a run of heavy tasks): a
recorded warm rest (>= 1 h, heating point, hot meal) between the two pieces
of work, with no intervening work. An unrecorded gap does not prove a warm rest.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .catalog import CATALOG, HEAVY, LIGHT, MODERATE, TaskType

COLD_SHIFT_CAP_H = 4.0          # §2.2.4, Q-F1: per shift
COLD_DAY_CAP_H = 8.0            # Q-F1: per day
WORK_24H_CAP_H = 10.0           # Q-F3
MAX_CONSECUTIVE_DAYS = 3        # Q-F3: then one rest day
MIN_WARM_REST_H = 1.0           # Q-F2: at a heating point, with a hot meal
MAX_HEAVY_IN_A_ROW = 2          # §5.4
ENERGY_DROP_PER_2H = {LIGHT: 0, MODERATE: 1, HEAVY: 2}   # §5.4
ENERGY_NO_HEAVY_AT = 2          # §5.1: energy <= 2 blocks heavy tasks
ENERGY_SEATED_ONLY_AT = 1       # §5.4: energy 1 -> rest or a seated task
OVERDUE_AFTER = timedelta(minutes=30)        # Q-F4: alert the point lead
ESCALATE_AFTER = timedelta(minutes=30)       # then, still not back: emergency services


@dataclass(frozen=True)
class Work:
    task_id: str
    type_id: str
    start: datetime
    end: datetime
    effort: str
    cold: bool

    @property
    def hours(self) -> float:
        return max(0.0, (self.end - self.start).total_seconds() / 3600)


@dataclass(frozen=True)
class Rest:
    start: datetime
    end: datetime
    hot_meal: bool

    @property
    def qualifies(self) -> bool:
        """Q-F2: at least 1 h, with a hot meal (the site is a heating point by form)."""
        return self.hot_meal and (self.end - self.start) >= timedelta(hours=MIN_WARM_REST_H)


@dataclass(frozen=True)
class CheckIn:
    at: datetime
    energy: int


def work_from(task_id: str, ttype: TaskType, start: datetime, end: datetime) -> Work:
    return Work(task_id, ttype.id, start, end, ttype.effort, ttype.cold)


def _h(x: float) -> str:
    return f"{x:g}"


def _is_break(a: Work, b: Work, rests: Sequence[Rest]) -> bool:
    return any(r.qualifies and r.start >= a.end and r.end <= b.start for r in rests)


def _stretches(items: List[Work], rests: Sequence[Rest]) -> List[List[Work]]:
    """Split the sorted timeline at breaks."""
    out: List[List[Work]] = []
    for w in items:
        if out and not _is_break(out[-1][-1], w, rests):
            out[-1].append(w)
        else:
            out.append([w])
    return out


def _clip_hours(w: Work, lo: datetime, hi: datetime) -> float:
    s, e = max(w.start, lo), min(w.end, hi)
    return max(0.0, (e - s).total_seconds() / 3600)


def _days(w: Work) -> List[date]:
    last = (w.end - timedelta(microseconds=1)).date() if w.end > w.start else w.start.date()
    d, out = w.start.date(), []
    while d <= last:
        out.append(d)
        d += timedelta(days=1)
    return out


def estimated_energy(checkins: Sequence[CheckIn], work: Iterable[Work],
                     at: datetime) -> Optional[Tuple[int, int, CheckIn]]:
    """(estimate, reported, check-in) for a task starting at `at`, or None
    when the volunteer has not checked in by then. The estimate resets at
    every check-in and drops for each task done since (spec §5.4)."""
    before = [c for c in checkins if c.at <= at]
    if not before:
        return None
    ci = max(enumerate(before), key=lambda pair: (pair[1].at, pair[0]))[1]
    drop = 0
    for w in work:
        if w.start >= ci.at and w.end <= at:
            blocks = math.ceil(w.hours / 2) if w.hours > 0 else 0
            drop += ENERGY_DROP_PER_2H[w.effort] * blocks
    return max(1, ci.energy - drop), ci.energy, ci


def limit_violations(candidate: Work, ttype: TaskType, work: Sequence[Work], rests: Sequence[Rest],
                     checkins: Sequence[CheckIn], cold_tolerance_hours: float) -> List[str]:
    """Every limit the candidate task would break. Empty list: within limits."""
    others = [w for w in work if w.task_id != candidate.task_id]
    items = sorted(others + [candidate], key=lambda w: (w.start, w.end, w.task_id))
    reasons: List[str] = []

    # Energy (self-report, reduced by work since check-in).
    est = estimated_energy(checkins, others, candidate.start)
    if est is not None:
        energy, reported, _ = est
        note = f"energy {energy}" + (f" (reported {reported}, lowered by work since check-in)"
                                     if energy != reported else " (reported at check-in)")
        if energy <= ENERGY_SEATED_ONLY_AT and not ttype.seated:
            reasons.append(f"energy: {note}; only rest or a seated task")
        elif energy <= ENERGY_NO_HEAVY_AT and candidate.effort == HEAVY:
            reasons.append(f"energy: {note}; energy 2 or less blocks heavy tasks")

    # Inserting earlier work must not exhaust someone before a reserved task.
    for later in others:
        if later.start < candidate.end:
            continue
        prior = estimated_energy(checkins, others, later.start)
        projected = estimated_energy(checkins, items, later.start)
        if prior is None or projected is None or projected[0] >= prior[0]:
            continue
        energy = projected[0]
        if (energy <= ENERGY_SEATED_ONLY_AT and not CATALOG[later.type_id].seated
                or energy <= ENERGY_NO_HEAVY_AT and later.effort == HEAVY):
            reasons.append(f"energy: would leave energy {energy} before reserved task {later.task_id}")

    # Cold per shift and the rest rule.
    if candidate.cold:
        cap = min(COLD_SHIFT_CAP_H, cold_tolerance_hours)
        cap_note = (f"{_h(cap)} h cap" + (" (self-declared cold tolerance)"
                                          if cap < COLD_SHIFT_CAP_H else ""))
        for stretch in _stretches(items, rests):
            if candidate not in stretch:
                continue
            before = sum(w.hours for w in stretch if w.cold and w is not candidate
                         and w.start < candidate.start)
            total = sum(w.hours for w in stretch if w.cold)
            if before >= COLD_SHIFT_CAP_H:
                reasons.append(
                    f"rest: {_h(before)} h in the cold since the last warm rest; needs >= "
                    f"{_h(MIN_WARM_REST_H)} h at a heating point with a hot meal before the next outdoor task")
            elif total > cap:
                reasons.append(f"cold per shift: would make {_h(total)} h in the cold without a warm rest"
                               f" ({cap_note})")

        # Cold per calendar day.
        for d in _days(candidate):
            lo = datetime.combine(d, datetime.min.time())
            hi = lo + timedelta(days=1)
            total = sum(_clip_hours(w, lo, hi) for w in items if w.cold)
            if total > COLD_DAY_CAP_H:
                reasons.append(f"cold per day: would make {_h(round(total, 2))} h in the cold on {d}"
                               f" ({_h(COLD_DAY_CAP_H)} h cap)")

    # Hours worked in any 24 h window that overlaps the candidate.
    starts = {w.start for w in items} | {w.end - timedelta(hours=24) for w in items}
    worst = 0.0
    for lo in starts:
        hi = lo + timedelta(hours=24)
        if lo < candidate.end and candidate.start < hi or candidate.hours == 0 and lo <= candidate.start < hi:
            worst = max(worst, sum(_clip_hours(w, lo, hi) for w in items))
    if worst > WORK_24H_CAP_H:
        reasons.append(f"hours: would make {_h(round(worst, 2))} h worked within 24 h"
                       f" ({_h(WORK_24H_CAP_H)} h cap)")

    # Rest day after 3 consecutive working days.
    days = sorted({d for w in items for d in _days(w)})
    mine = set(_days(candidate))
    run: List[date] = []
    for d in days:
        run = run + [d] if run and d - run[-1] == timedelta(days=1) else [d]
        if len(run) > MAX_CONSECUTIVE_DAYS and mine & set(run):
            reasons.append(f"rest day: would be a {len(run)}th consecutive working day"
                           f" ({run[0]}..{run[-1]}); one rest day is due after {MAX_CONSECUTIVE_DAYS}")
            break

    # After 2 heavy tasks in a row, the next must be light.
    for stretch in _stretches(items, rests):
        for i in range(MAX_HEAVY_IN_A_ROW, len(stretch)):
            prev = stretch[i - MAX_HEAVY_IN_A_ROW:i]
            if all(w.effort == HEAVY for w in prev) and stretch[i].effort != LIGHT \
                    and candidate in prev + [stretch[i]]:
                ids = ", ".join(w.task_id for w in prev if w is not candidate) or "earlier tasks"
                reasons.append(f"heavy in a row: after {MAX_HEAVY_IN_A_ROW} heavy tasks in a row"
                               f" ({ids}) the next must be light or a rest")
                break
    return list(dict.fromkeys(reasons))
