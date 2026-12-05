"""Tabletop simulation (ticket 15, spec Q-K1/Q-K2).

A synthetic city is loaded into an ordinary point file, and a scenario is
played through the *real* service: the hourly batch proposes, a simulated
staff member accepts (or picks another candidate), volunteers check out and
return, rounds close as done or not done, rests and check-ins are recorded.
Every safety rule, the fuel ledger, escalations and the audit log run exactly
as in operation. The simulation only stands in for people.

The same city runs twice: with the model off, and with a model on a battery
budget. No model is bundled, so "on" uses a stand-in ranker that deliberately
ignores the rule order (a worst case for safety, not a measure of model quality),
unless ``llm='local'`` uses the provisioned local runtime from the environment.

Everything is synthetic and seeded: the same configuration gives the same city
and the same scenario. Names, addresses and figures are invented.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import time
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

from .catalog import CATALOG
from .eligibility import fits_availability, parse_window
from .fatigue import COLD_DAY_CAP_H, COLD_SHIFT_CAP_H, MAX_CONSECUTIVE_DAYS, WORK_24H_CAP_H
from .local_llm import LocalRanker, ModelUnavailable
from .scale import DEFAULT_TIERS, FLATS_PER_ROUND, Tier, tier_of

STAFF = "sim-staff"                 # the simulated human who accepts proposals
COORDINATOR_STAFF = "sim-coordinator"
VISIT_MINUTES = 15
FIRST_SLOT_HOUR, LAST_SLOT_HOUR = 8, 19     # rounds start 08:00–19:00 and end by 21:00
PLAN_AHEAD = timedelta(hours=2)         # rounds are opened 2 h ahead: two batches can fill them
PULL_FORWARD = timedelta(hours=16)      # spare pairs take stairwells falling due within 16 h
REVISIT_SHARE = 0.25                    # neighbours join a round after a quarter of their interval
CHECK_IN_AHEAD = 120                    # minutes before their window volunteers report energy
WINDOWS = ("08:00-16:00", "09:00-17:00", "10:00-18:00", "12:00-20:00", "08:00-20:00", "14:00-22:00")


@dataclass
class ScenarioConfig:
    volunteers: int = 500
    needs: int = 5000
    hours: int = 48
    seed: int = 15
    start: datetime = datetime(2026, 12, 7, 6, 0)     # Day 2 of the blackout, 06:00
    llm: str = "off"                 # off | stand-in | local
    adopt_policy: bool = True        # staff adopt the scale report's recommendation at start
    reviews_per_hour: int = 120      # proposals staff can review in an hour
    unreachable_share: float = 0.06  # staff know this share of volunteers can't be reached today
    not_done_share: float = 0.03     # rounds that come back not done (locked door, no access)
    battery_wh: float = 60.0         # 50–70 Wh laptop battery (section H)
    model_watts: float = 45.0        # extra draw while the model infers
    seconds_per_inference: float = 8.0
    laptop_watts: float = 12.0       # baseline draw for the rule engine's CPU time
    shared_fuel_litres: float = 120.0


# -- deterministic helpers ----------------------------------------------------
def _h(*parts) -> float:
    """A stable number in [0, 1) from the parts (no global random state)."""
    digest = hashlib.sha256(":".join(map(str, parts)).encode()).hexdigest()
    return int(digest[:12], 16) / 16 ** 12


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="minutes")


# -- model stand-ins -------------------------------------------------------------
class StandInRanker:
    """Not a model. Orders eligible IDs by a hash, ignoring the rule ranking, to show
    the hard rules alone keep people safe whatever order a model returns."""
    identity = {"runtime": "simulation stand-in (no inference)", "model": "rule-order-ignored"}

    def __init__(self, seed: int):
        self.seed = seed

    def rank(self, payload):
        ids = [c["volunteer_id"] for c in payload["candidates"]]
        key = payload["task"]["type_id"] + ":" + ",".join(sorted(ids))
        ids.sort(key=lambda vid: _h(self.seed, key, vid))
        return {"candidates": [{"volunteer_id": vid, "reason": "stand-in order (simulation)"} for vid in ids]}


class BatteryBudget:
    """Gives the model a fixed share of one battery charge a day. When it is used up,
    proposals fall back to the rules (recorded in the proposal) until the recharge."""

    def __init__(self, inner, cfg: ScenarioConfig):
        self.inner, self.cfg = inner, cfg
        self.used_wh = self.total_wh = 0.0
        self.calls = self.refused = 0

    @property
    def identity(self):
        return dict(self.inner.identity, battery_wh=self.cfg.battery_wh)

    def recharge(self):
        self.used_wh = 0.0

    def rank(self, payload):
        cost = self.cfg.model_watts * self.cfg.seconds_per_inference / 3600
        if self.used_wh + cost > self.cfg.battery_wh:
            self.refused += 1
            raise ModelUnavailable("battery budget for the model used up; rules only until recharge")
        self.used_wh += cost
        self.total_wh += cost
        self.calls += 1
        return self.inner.rank(payload)


# -- the synthetic city -------------------------------------------------------
def city_layout(needs: int):
    """Streets of 6 buildings with 3 stairwells; about 8 people per stairwell."""
    stairwells = max(1, math.ceil(needs / FLATS_PER_ROUND))
    streets = max(1, math.ceil(stairwells / 18))
    return [f"Synthetic Street {i + 1:02d}" for i in range(streets)]


def build_city(c, cfg: ScenarioConfig) -> dict:
    rng = random.Random(cfg.seed)
    streets = city_layout(cfg.needs)
    now = c.clock()
    for i in range(cfg.volunteers):
        skills, verified, resources = [], [], {}
        if rng.random() < 0.15:
            skills.append("driver")
            resources.update(car=True, fuel_litres=rng.choice((0, 5, 10, 20)))
        for skill, share in (("first_aid_course", 0.10), ("medical_nurse", 0.03), ("kitchen", 0.08),
                             ("osp_member", 0.03), ("runner", 0.05), ("cyclist", 0.04)):
            if rng.random() < share:
                skills.append(skill)
                if skill in ("first_aid_course", "medical_nurse"):
                    verified.append(skill)
        if rng.random() < 0.85:
            resources["torch"] = True
        c.register_volunteer(
            COORDINATOR_STAFF, name=f"Sim volunteer {i + 1:03d}", contact=f"sim-{i + 1:03d}",
            home_street=rng.choice(streets), home_building=str(rng.randint(1, 6)),
            home_stairwell="ABC"[rng.randint(0, 2)], skills=skills, verified_skills=verified,
            can_carry_20kg=rng.random() < 0.75, can_climb_10_floors=rng.random() < 0.7,
            cold_tolerance_hours=rng.choice((2, 3, 4, 4, 4)), availability=[rng.choice(WINDOWS)],
            vetting=rng.choices(("none", "id_checked", "vouched_by_org"), (5, 85, 10))[0],
            experience=["SEN-1 rounds 2024"] if rng.random() < 0.4 else [], own_resources=resources)
    rows = []
    for i in range(cfg.needs):
        stairwell = i // FLATS_PER_ROUND
        street = streets[stairwell // 18]
        building, letter = stairwell % 18 // 3 + 1, "ABC"[stairwell % 3]
        rows.append(dict(
            name=f"Sim person {i + 1:04d}", address=f"{street} {building}, stairwell {letter}, flat {i % 8 + 1}",
            category="welfare_check", health=rng.choices(("none", "vulnerable", "dependent"), (50, 35, 15))[0],
            age=rng.randint(65, 95), floor=rng.randint(0, 10), living_alone=rng.random() < 0.7,
            last_checked_at=_iso(now - timedelta(minutes=rng.randint(0, 20 * 60)))))
    c.register_needs(COORDINATOR_STAFF, rows)
    c.record_fuel(COORDINATOR_STAFF, cfg.shared_fuel_litres)
    return {"streets": len(streets), "volunteers": cfg.volunteers, "needs": cfg.needs}


def _place(address: str):
    """'Synthetic Street 01 3, stairwell B, flat 2' -> (street, building, stairwell)."""
    head, stair, _ = address.split(", ")
    street, building = head.rsplit(" ", 1)
    return street, building, stair.split()[-1]


# -- the scenario ---------------------------------------------------------------
class Scenario:
    def __init__(self, c, cfg: ScenarioConfig):
        self.c, self.cfg = c, cfg
        self.now = cfg.start
        c.clock = lambda: self.now
        self.end = cfg.start + timedelta(hours=cfg.hours)
        self.battery = None
        if cfg.llm == "stand-in":
            self.battery = BatteryBudget(StandInRanker(cfg.seed), cfg)
        elif cfg.llm == "local":
            ranker = LocalRanker.from_env() or LocalRanker(os.environ.get("BHL_LLM_BIN", "llama-completion"),
                                                           os.environ.get("BHL_LLM_MODEL", ""))
            self.battery = BatteryBudget(ranker, cfg)
        c.ranker = self.battery
        self.cold_since_rest: Dict[str, float] = {}
        self.reviews = {"accepted_unchanged": 0, "accepted_other": 0, "left_unassigned": 0, "stale": 0}
        self.start_failures = 0
        self.escalations_resolved = 0
        self.withdrawn = 0
        self.stale_reasons: Dict[str, int] = {}
        self.policy = None

    # Staff routines ---------------------------------------------------------
    def adopt_policy(self):
        report = self.c.point_scale_report()
        if self.cfg.adopt_policy:
            rec = report["recommendation"]["policy"]
            self.c.adopt_check_policy(COORDINATOR_STAFF, rec["tiers"], rec["dropped_types"],
                                      note="tabletop: adopted from the scale report")
        self.policy = self.c.check_policy()
        return report

    def daily_tasks(self, day: datetime):
        """A fixed day of other catalog work, so checks compete for volunteers."""
        c, d = self.c, day.date().isoformat()
        plan = [("WAT-2", 9, 13), ("WAT-2", 13, 17), ("HEAT-1", 8, 12), ("HEAT-1", 12, 16),
                ("HEAT-1", 16, 20), ("INFO-2", 8, 12), ("INFO-2", 12, 16), ("INFO-2", 16, 20),
                ("FOOD-3", 10, 13), ("FOOD-1", 11, 14), ("WAT-3", 10, 12), ("LOG-4", 9, 13),
                ("MED-5", 9, 13), ("MED-5", 13, 17), ("HEAT-4", 10, 12), ("ORD-3", 10, 12)]
        for type_id, a, b in plan:
            place = (dict(street="Synthetic Street 01", building="1", stairwell="A")
                     if CATALOG[type_id].unit == "round" else {})
            c.create_task(COORDINATOR_STAFF, type_id, starts_at=f"{d}T{a:02d}:00", ends_at=f"{d}T{b:02d}:00", **place)
        for k, hour in enumerate((8, 10, 12, 14)):
            c.create_task(COORDINATOR_STAFF, "MED-2", starts_at=f"{d}T{hour:02d}:00", origin="Point",
                          destination=f"Synthetic dialysis unit {k + 1}", route_fuel_litres=6, reserve_fuel_litres=2)

    def check_ins(self):
        for v in self.c.list_volunteers():
            # Volunteers report their energy by radio or at the point before their window,
            # so the batch planning their first round sees today's figure.
            start = max(6 * 60, parse_window(v.availability[0])[0] - CHECK_IN_AHEAD)
            if (self.now.hour * 60 + self.now.minute) == start:
                energy = (2, 3, 4, 4, 5, 5)[int(_h(self.cfg.seed, v.id, self.now.date()) * 6)]
                self.c.check_in(v.id, STAFF, energy)

    def plan_rounds(self):
        """Open stairwell rounds for the slot 2 h ahead (simulated staff planning)."""
        slot = self.now + PLAN_AHEAD
        if not FIRST_SLOT_HOUR <= slot.hour <= LAST_SLOT_HOUR:
            return 0
        c = self.c
        linked = {r[0] for r in c.conn.execute(
            "SELECT a.need_id FROM round_addresses a JOIN task_instances t ON t.id=a.task_id "
            "WHERE a.need_id IS NOT NULL AND t.status IN ('open','proposed','assigned','in_progress')")}
        blocked = {r[0] for r in c.conn.execute(
            "SELECT e.need_id FROM needs_escalations e LEFT JOIN escalation_resolutions r "
            "ON r.escalation_id=e.id WHERE r.escalation_id IS NULL AND e.need_id IS NOT NULL")}
        # Which stairwells get a round in this slot, in order:
        # 1. just in time: waiting for the next slot (and one retry if nobody takes it)
        #    would end the round after someone's check falls due;
        # 2. then, while free pairs remain, the stairwells falling due soonest within
        #    16 h, so the people due overnight (no rounds 21:00–08:00) are spread over the day.
        # A round costs the same energy for one flat as for eight (per started 2 h), so
        # it also takes in the stairwell's people past a quarter of their interval.
        nxt = (slot + timedelta(hours=1) if slot.hour < LAST_SLOT_HOUR else
               datetime.combine(slot.date() + timedelta(days=1), datetime.min.time()) + timedelta(hours=FIRST_SLOT_HOUR))
        latest_start = nxt + timedelta(hours=1)          # one retry
        stairwells: Dict[tuple, list] = {}
        for n in c.list_needs():
            if n["id"] in linked or n["id"] in blocked:
                continue
            hours = c.check_interval_hours(n["priority"], n["check_type"], self.policy)
            last = datetime.fromisoformat(n["last_checked_at"])
            stairwells.setdefault(_place(n["address"]), []).append(
                (last + timedelta(hours=hours), -n["priority"], n["id"], last, hours))
        urgent, soon = [], []
        for place, people in stairwells.items():
            people.sort()
            first = people[0][0]
            if first - timedelta(hours=2) > slot + PULL_FORWARD:
                continue
            members = [p[2] for p in people if p[0] - timedelta(hours=2) <= latest_start
                       or slot - p[3] >= timedelta(hours=p[4] * REVISIT_SHARE)]
            (urgent if first - timedelta(hours=2) <= latest_start else soon).append((first, place, members))
        due = sorted(urgent) + sorted(soon)
        # Staff do not open more rounds than free pairs can take this slot: volunteers
        # available for the whole 2 h, not busy then, with an energy estimate of 2 or more.
        busy = {r[0] for r in c.conn.execute(
            "SELECT DISTINCT a.volunteer_id FROM assignments a JOIN task_instances t ON t.id=a.task_id "
            "LEFT JOIN refusals r ON r.assignment_id=a.id LEFT JOIN task_outcomes o ON o.assignment_id=a.id "
            "WHERE r.id IS NULL AND o.id IS NULL AND t.starts_at < ? AND t.ends_at > ?",
            (_iso(slot + timedelta(hours=2)), _iso(slot)))}
        free = sum(1 for v in c.list_volunteers()
                   if v.id not in busy and fits_availability(v.availability, slot, slot + timedelta(hours=2))
                   and (c.energy_at(v.id, slot) or 0) >= 2)
        waiting = c.conn.execute("SELECT COUNT(*) FROM task_instances WHERE type_id='SEN-1' "
                                 "AND status IN ('open','proposed')").fetchone()[0]
        budget = max(0, free // 2 - waiting)
        created = 0
        for _, place, members in due:
            for k in range(0, len(members), FLATS_PER_ROUND):
                if created >= budget:
                    return created
                chunk = members[k:k + FLATS_PER_ROUND]
                minutes = math.ceil(len(chunk) * VISIT_MINUTES / 30) * 30
                tid = c.create_task(COORDINATOR_STAFF, "SEN-1", starts_at=_iso(slot),
                                    ends_at=_iso(slot + timedelta(minutes=minutes)),
                                    street=place[0], building=place[1], stairwell=place[2])
                for nid in chunk:
                    c.link_need(tid, nid, COORDINATOR_STAFF)
                created += 1
        return created

    def review(self):
        """The simulated human: accept the first proposed volunteer (and partner) they can
        reach. Who is unreachable is fixed per volunteer and day, independent of rank."""
        c, reviewed = self.c, 0
        for entry in c.queue():
            task = entry["task"]
            if task["status"] != "proposed":
                continue
            if reviewed >= self.cfg.reviews_per_hour:
                break
            reviewed += 1
            proposal = c.latest_proposal(task["id"])
            candidates = json.loads(proposal["candidates"])
            partners = json.loads(proposal["ranking"]).get("partners", {})
            reachable = lambda vid: vid is None or _h(self.cfg.seed, "away", vid, self.now.date()) >= self.cfg.unreachable_share
            choice = next((vid for vid in candidates if reachable(vid) and reachable(partners.get(vid))), None)
            if choice is None:
                self.reviews["left_unassigned"] += 1
                continue
            try:
                c.accept(task["id"], choice, STAFF)
            except Exception as exc:   # stale proposal: a fresh one comes with the next batch
                self.reviews["stale"] += 1
                self.stale_reasons[str(exc)[:70]] = self.stale_reasons.get(str(exc)[:70], 0) + 1
                continue
            self.reviews["accepted_unchanged" if choice == candidates[0] else "accepted_other"] += 1

    def start_due(self):
        c = self.c
        for t in c.conn.execute("SELECT * FROM task_instances WHERE status='assigned' AND starts_at <= ? "
                                "ORDER BY starts_at, id", (_iso(self.now),)).fetchall():
            try:
                c.start(t["id"], STAFF)
            except Exception as exc:
                # Cannot leave safely (e.g. a late start would break a limit): back to the queue.
                self.start_failures += 1
                c.refuse(t["id"], t["assigned_volunteer_id"], STAFF, reason=f"could not leave: {str(exc)[:120]}")

    def close_due(self):
        c = self.c
        for co in c.conn.execute(
                "SELECT t.id, t.type_id, MAX(co.expected_return_at) AS back, MIN(co.checked_out_at) AS left_at "
                "FROM task_instances t JOIN checkouts co ON co.task_id=t.id WHERE t.status='in_progress' "
                "GROUP BY t.id HAVING back <= ? ORDER BY back, t.id", (_iso(self.now),)).fetchall():
            members = [m["volunteer_id"] for m in c.current_assignments(co["id"])]
            if _h(self.cfg.seed, "outcome", co["id"], co["left_at"]) < self.cfg.not_done_share:
                c.mark_not_done(co["id"], STAFF, "stairwell locked, no access")
            else:
                c.complete(co["id"], STAFF)
            hours = (datetime.fromisoformat(co["back"]) - datetime.fromisoformat(co["left_at"])).total_seconds() / 3600
            if CATALOG[co["type_id"]].cold:
                for vid in members:
                    self.cold_since_rest[vid] = self.cold_since_rest.get(vid, 0) + hours

    def record_rests(self):
        """A volunteer back from the cold who spent the last full hour at the point (no
        work at all) warmed up with a hot meal: staff record that rest after it happened."""
        start = self.now - timedelta(hours=1)
        for vid in [v for v, h in self.cold_since_rest.items() if h > 0]:
            try:
                self.c.record_rest(vid, STAFF, started_at=start, ended_at=self.now,
                                   site="Synthetic heating point", hot_meal=True)
                self.cold_since_rest[vid] = 0
            except Exception:
                pass    # still out, or worked during that hour: not a rest

    def withdraw_stale(self):
        """Staff withdraw work nobody took before its time block began; the people in a
        withdrawn round go back to planning."""
        for t in self.c.conn.execute("SELECT id FROM task_instances WHERE status IN ('open','proposed') "
                                     "AND starts_at <= ? ORDER BY id", (_iso(self.now),)).fetchall():
            self.c.withdraw(t["id"], STAFF, "time block began with nobody assigned")
            self.withdrawn += 1

    def services_follow_up(self):
        """Emergency services (simulated) confirm handling 2 h after a relay."""
        c = self.c
        for e in c.conn.execute(
                "SELECT e.id, e.at FROM needs_escalations e LEFT JOIN escalation_resolutions r "
                "ON r.escalation_id=e.id WHERE r.escalation_id IS NULL").fetchall():
            if datetime.fromisoformat(e["at"]) + timedelta(hours=2) <= self.now:
                c.resolve_escalation(e["id"], STAFF, "Synthetic exercise: services confirmed follow-up")
                self.escalations_resolved += 1

    def run(self) -> dict:
        c = self.c
        t0, cpu0 = time.perf_counter(), time.process_time()
        # The day's other work exists before staff read the scale report.
        self.daily_tasks(self.now)
        report = self.adopt_policy()
        while self.now < self.end:
            if self.now.hour == 6 and self.now.minute == 0 and self.now != self.cfg.start:
                self.daily_tasks(self.now)
                if self.battery:
                    self.battery.recharge()     # one charge a day from a car 12 V socket
            self.close_due()
            self.check_ins()
            if self.now.minute == 0:
                self.record_rests()
                self.withdraw_stale()
                c.check_needs()
                self.services_follow_up()
                self.plan_rounds()
                c.run_batches()
                self.review()
            self.start_due()
            self.now += timedelta(minutes=15)
        cpu = time.process_time() - cpu0
        wall = time.perf_counter() - t0
        return {"scale_report": report, "metrics": metrics(c, self), "cpu_seconds": round(cpu, 1),
                "wall_seconds": round(wall, 1)}


# -- metrics ------------------------------------------------------------------
def _percentile(values, q):
    if not values:
        return None
    values = sorted(values)
    return values[min(len(values) - 1, max(0, math.ceil(q * len(values)) - 1))]


def _windows_met(c, end: datetime, policy) -> dict:
    """Per tier, two readings of "served within the window":

    - checks: of the check windows that closed during the run (a person's interval
      after their previous confirmed check), the share with a confirmed check in time;
    - people: the share of people never left unchecked longer than their interval.
    A check counts when its round is confirmed (the round's end), the conservative time.
    """
    tiers = [Tier(**t) for t in policy["tiers"]] if policy else [Tier(n, m, 24) for n, m in DEFAULT_TIERS]
    initial = {r["id"]: r["last_checked_at"] for r in c.conn.execute("SELECT id, last_checked_at FROM needs")}
    visits: Dict[str, List[str]] = {}
    for r in c.conn.execute("SELECT need_id, at FROM need_visits WHERE result='checked' ORDER BY at"):
        visits.setdefault(r["need_id"], []).append(r["at"])
    out = {t.name: {"people": 0, "people_within": 0, "windows": 0, "windows_met": 0, "interval_h": t.hours}
           for t in tiers}
    for n in c.conn.execute("SELECT id, priority FROM needs WHERE check_type='SEN-1'"):
        tier = tier_of(n["priority"], tiers)
        interval = timedelta(hours=tier.hours)
        row = out[tier.name]
        checks = [datetime.fromisoformat(initial[n["id"]])] + [datetime.fromisoformat(v) for v in visits.get(n["id"], [])]
        times = checks + [end]
        row["people"] += 1
        row["people_within"] += max(b - a for a, b in zip(times, times[1:])) <= interval
        for prev, nxt in zip(checks, checks[1:] + [None]):
            if prev + interval > end:
                break                       # this window had not closed by the end of the run
            row["windows"] += 1
            row["windows_met"] += nxt is not None and nxt <= prev + interval
    for row in out.values():
        row["percent"] = round(100 * row["windows_met"] / row["windows"], 1) if row["windows"] else None
        row["people_percent"] = round(100 * row["people_within"] / row["people"], 1) if row["people"] else None
    return out


def hours_over_limits(c, until: datetime) -> dict:
    """Independent audit of the recorded work against the hard limits (target 0).

    Recomputed from check-outs, returns and rests, not from the guard code: hours
    in the cold beyond each shift cap (between qualifying warm rests) and the daily
    cold cap, hours beyond 10 in any 24 h, and hours on a 4th consecutive day.
    """
    totals = {"cold_per_shift": 0.0, "cold_per_day": 0.0, "work_24h": 0.0, "rest_day": 0.0}
    for v in c.list_volunteers():
        work = sorted((w for w in c.work(v.id) if w.start < until), key=lambda w: w.start)
        work = [type(w)(w.task_id, w.type_id, w.start, min(w.end, until), w.effort, w.cold) for w in work]
        if not work:
            continue
        rests = [r for r in c.rests(v.id) if r.qualifies]
        cap = min(COLD_SHIFT_CAP_H, v.cold_tolerance_hours)
        stretch = 0.0
        for prev, w in zip([None] + work, work):
            if prev is not None and any(r.start >= prev.end and r.end <= w.start for r in rests):
                totals["cold_per_shift"] += max(0.0, stretch - cap)
                stretch = 0.0
            stretch += w.hours if w.cold else 0.0
        totals["cold_per_shift"] += max(0.0, stretch - cap)
        per_day: Dict[date, float] = {}
        worked_day: Dict[date, float] = {}
        for w in work:
            t = w.start
            while t < w.end:
                nxt = min(w.end, datetime.combine(t.date() + timedelta(days=1), datetime.min.time()))
                hours = (nxt - t).total_seconds() / 3600
                worked_day[t.date()] = worked_day.get(t.date(), 0) + hours
                if w.cold:
                    per_day[t.date()] = per_day.get(t.date(), 0) + hours
                t = nxt
        totals["cold_per_day"] += sum(max(0.0, h - COLD_DAY_CAP_H) for h in per_day.values())
        worst = 0.0
        for lo in [w.start for w in work]:
            hi = lo + timedelta(hours=24)
            inside = sum(max(0.0, (min(w.end, hi) - max(w.start, lo)).total_seconds() / 3600) for w in work)
            worst = max(worst, inside - WORK_24H_CAP_H)
        totals["work_24h"] += worst
        run = 0
        for d in sorted(worked_day):
            run = run + 1 if run and (d - timedelta(days=1)) in worked_day else 1
            if run > MAX_CONSECUTIVE_DAYS:
                totals["rest_day"] += worked_day[d]
    totals = {k: round(v, 2) for k, v in totals.items()}
    totals["total"] = round(sum(totals.values()), 2)
    return totals


def _open_to_accept_minutes(c) -> List[float]:
    """Minutes from a task opening (created, requeued or released by refusal) to acceptance."""
    opened: Dict[str, datetime] = {}
    out = []
    for e in c.conn.execute("SELECT type, entity_id, occurred_at AS at, payload FROM events WHERE entity_type='task' "
                            "AND type IN ('task.created','task.requeued','task.refused','task.assigned') ORDER BY seq"):
        at = datetime.fromisoformat(e["at"])
        if e["type"] in ("task.created", "task.requeued"):
            opened[e["entity_id"]] = at
        elif e["type"] == "task.refused":
            if json.loads(e["payload"]).get("status_to") == "open":
                opened[e["entity_id"]] = at
        elif e["entity_id"] in opened:
            out.append((at - opened.pop(e["entity_id"])).total_seconds() / 60)
    return out


def metrics(c, s: Optional[Scenario] = None) -> dict:
    end = s.end if s else c.clock()
    policy = c.check_policy()
    windows = _windows_met(c, end, policy)
    top = max(windows, key=lambda name: next(t["min_priority"] for t in (policy["tiers"] if policy else
              [{"name": n, "min_priority": m} for n, m in DEFAULT_TIERS]) if t["name"] == name))
    waits = _open_to_accept_minutes(c)
    accepted = c.conn.execute(
        "SELECT a.volunteer_id, p.candidates FROM assignments a JOIN proposals p ON p.id=a.proposal_id "
        "WHERE NOT EXISTS (SELECT 1 FROM assignment_pairs x WHERE x.partner_id=a.id)").fetchall()
    unchanged = sum(1 for a in accepted if json.loads(a["candidates"])[:1] == [a["volunteer_id"]])
    sources = dict(c.conn.execute("SELECT generator, COUNT(*) FROM proposals GROUP BY generator").fetchall())
    model_failures = {}
    for (ranking,) in c.conn.execute("SELECT ranking FROM proposals WHERE ranking LIKE '%\"model\"%'"):
        failure = (json.loads(ranking).get("model") or {}).get("failure")
        if failure:
            model_failures[failure] = model_failures.get(failure, 0) + 1
    outcomes = dict(c.conn.execute("SELECT outcome, COUNT(*) FROM task_outcomes o WHERE NOT EXISTS "
                                   "(SELECT 1 FROM assignment_pairs x WHERE x.partner_id=o.assignment_id) "
                                   "GROUP BY outcome").fetchall())
    escalations = dict(c.conn.execute("SELECT reason, COUNT(*) FROM needs_escalations GROUP BY reason").fetchall())
    return {
        "high_priority_tier": top,
        "high_priority_within_window_percent": windows[top]["percent"],
        "high_priority_people_never_late_percent": windows[top]["people_percent"],
        "within_window_by_tier": windows,
        "volunteer_hours_over_limits": hours_over_limits(c, end),
        "open_to_accept_minutes": {
            "accepted": len(waits), "median": _percentile(waits, 0.5), "p90": _percentile(waits, 0.9),
            "max": max(waits) if waits else None},
        "proposals_accepted_unchanged_percent": round(100 * unchanged / len(accepted), 1) if accepted else None,
        "accepted_proposals": len(accepted),
        "proposals_by_generator": sources,
        "model_fallbacks": model_failures,
        "task_outcomes": outcomes,
        "sen1_rounds_done_per_day": {d: n for d, n in c.conn.execute(
            "SELECT substr(o.closed_at,1,10), COUNT(*) FROM task_outcomes o JOIN task_instances t ON t.id=o.task_id "
            "WHERE t.type_id='SEN-1' AND o.outcome='done' AND NOT EXISTS (SELECT 1 FROM assignment_pairs x "
            "WHERE x.partner_id=o.assignment_id) GROUP BY 1 ORDER BY 1")},
        "checked_visits": c.conn.execute("SELECT COUNT(*) FROM need_visits WHERE result='checked'").fetchone()[0],
        "escalations": escalations,
        "staff_reviews": dict(s.reviews) if s else None,
        "start_failures_requeued": s.start_failures if s else None,
        "withdrawn_unassigned": s.withdrawn if s else None,
        "model_battery": ({"inferences": s.battery.calls, "refused_battery_empty": s.battery.refused,
                           "model_wh": round(s.battery.total_wh, 1)} if s and s.battery else None),
    }


def run_tabletop(directory: str, cfg: ScenarioConfig, modes=("off", "stand-in")) -> dict:
    """Build the same city once per mode and play the scenario in each."""
    from .service import Coordinator, init_point
    results = {}
    for mode in modes:
        path = os.path.join(directory, f"tabletop-{mode}.sqlite")
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(path + suffix):
                os.remove(path + suffix)
        init_point(path, "TT", "Tabletop point")
        mode_cfg = ScenarioConfig(**dict(asdict(cfg), llm=mode))
        c = Coordinator.open(path, clock=lambda: mode_cfg.start)
        try:
            c.ranker = None
            build_city(c, mode_cfg)
            result = Scenario(c, mode_cfg).run()
            cpu = result["cpu_seconds"]
            result["battery"] = {
                "rule_engine_wh": round(cpu * mode_cfg.laptop_watts / 3600, 2),
                "model_wh": (result["metrics"]["model_battery"] or {}).get("model_wh", 0.0),
                "battery_wh_per_day": mode_cfg.battery_wh}
            result["database"] = path
            results[mode] = result
        finally:
            c.conn.close()
    return {"config": {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in asdict(cfg).items()},
            "modes": results}


def format_tabletop(result: dict) -> str:
    cfg = result["config"]
    lines = [f"Tabletop: {cfg['volunteers']} volunteers, {cfg['needs']} people in need, "
             f"{cfg['hours']} h from {cfg['start']} (seed {cfg['seed']}), battery only", ""]
    first = next(iter(result["modes"].values()))
    from .scale import format_scale_report
    lines += [format_scale_report(first["scale_report"]), ""]
    for mode, r in result["modes"].items():
        m = r["metrics"]
        w = m["open_to_accept_minutes"]
        lines += [f"== LLM {mode} ==",
                  f"  high-priority ({m['high_priority_tier']}) checks done within their window: "
                  f"{m['high_priority_within_window_percent']}% "
                  f"(people never left past their window: {m['high_priority_people_never_late_percent']}%)",
                  "  by tier: " + "; ".join(
                      f"{k} ({v['interval_h']} h) {v['percent']}% of {v['windows']} windows, "
                      f"{v['people_percent']}% of {v['people']} people" for k, v in m["within_window_by_tier"].items()),
                  f"  volunteer hours over the limits: {m['volunteer_hours_over_limits']['total']:g} "
                  f"({', '.join(f'{k} {v:g}' for k, v in m['volunteer_hours_over_limits'].items() if k != 'total')})",
                  f"  task opening to acceptance: median {w['median']} min, p90 {w['p90']} min, "
                  f"max {w['max']} min ({w['accepted']} acceptances)",
                  f"  proposals accepted unchanged: {m['proposals_accepted_unchanged_percent']}% "
                  f"of {m['accepted_proposals']}",
                  f"  proposals by generator: {m['proposals_by_generator']}",
                  f"  model fallbacks: {m['model_fallbacks'] or 'none'}",
                  f"  SEN-1 rounds done per day (measured): {m['sen1_rounds_done_per_day']}; the scale report "
                  f"estimated {next(st['rounds_possible_per_day'] for st in r['scale_report']['steps'] if st['step'] == r['scale_report']['recommendation']['step'])} a day",
                  f"  outcomes: {m['task_outcomes']}; checked visits {m['checked_visits']}; "
                  f"escalations {m['escalations'] or 'none'}",
                  f"  staff reviews: {m['staff_reviews']}; failed check-outs requeued: {m['start_failures_requeued']}; "
                  f"withdrawn unassigned: {m['withdrawn_unassigned']}",
                  f"  battery: rule engine {r['battery']['rule_engine_wh']} Wh (CPU {r['cpu_seconds']} s), "
                  f"model {r['battery']['model_wh']} Wh of {r['battery']['battery_wh_per_day']:g} Wh a day; "
                  f"wall {r['wall_seconds']} s", f"  point file: {r['database']}", ""]
    return "\n".join(lines)
