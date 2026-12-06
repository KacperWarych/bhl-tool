"""Coordinator service: the only write path used by the CLI and the web UI.

Principle (spec §1, §5.5): the agent proposes, the human decides. Nothing is
assigned until a named staff member accepts, and every proposal and
acceptance is written to the append-only event log.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable, Dict, Iterable, List, Optional

from . import db, fatigue
from .sync import SyncOperations
from .paper import PaperOperations
from .scale import CheckPolicyOperations
from .voice import VoiceOperations
from .procedures import ProcedureOperations
from .local_llm import LocalRanker, ModelUnavailable, validate_output
from .fuel import FuelOperations, millilitres
from .lilit import LilitOperations
from .needs import NeedsOperations, emergency_reason
from .priority import PriorityOperations, priority
from .pairs import PairOperations, after_dark, needs_pair
from .catalog import CATALOG, HEAVY, POINT, ROUND, SKILLS, TRIP, VETTING_LEVELS, TaskType
from .eligibility import Volunteer, ineligibility_reasons, parse_window
from .fatigue import CheckIn, Rest, Work, limit_violations, work_from
from .ranking import (FAIRNESS_WINDOW_HOURS, SEN_CONTINUITY, RankingContext, TaskPlace,
                      is_unpleasant, rank)
from .safety import EXCLUDED_CODES, EXCLUSIONS, ExcludedTaskError, assert_permitted

GENERATOR = "coordinator:rules-v1"   # who proposes: the deterministic rule engine
WATCHER = "coordinator:overdue-watch"  # who raises overdue alerts (ticket 04)
ALERT_RECIPIENTS = {"point_lead": "point lead",
                    "emergency_services": "emergency services (relay by radio or phone)"}
RESOURCE_KEYS = ("car", "fuel_litres", "bike", "radio", "power_station", "gas_cooker", "torch", "charged_phone")


class CoordinatorError(ValueError):
    """A request staff can fix (missing field, wrong state, unknown id)."""


@dataclass
class EligibilityResult:
    task: sqlite3.Row
    ttype: TaskType
    eligible: List[Volunteer]               # in rank order (ticket 03)
    excluded: Dict[str, List[str]]
    ranking: dict                           # coordinator.ranking.rank output


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="minutes")


def parse_time(value, field: str) -> datetime:
    if isinstance(value, datetime):
        return value.replace(second=0, microsecond=0)
    try:
        return datetime.fromisoformat(str(value).strip()).replace(second=0, microsecond=0)
    except ValueError:
        raise CoordinatorError(f"{field}: expected a date and time like 2026-12-05T14:00, got {value!r}")


def _required_text(value, field: str) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not text:
        raise CoordinatorError(f"{field} is required")
    return text


def _required_bool(value, field: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("yes", "y", "true", "1", "tak"):
        return True
    if isinstance(value, str) and value.strip().lower() in ("no", "n", "false", "0", "nie"):
        return False
    raise CoordinatorError(f"{field} is required (yes or no)")


class Coordinator(LilitOperations, CheckPolicyOperations, PaperOperations, SyncOperations, VoiceOperations, ProcedureOperations, FuelOperations, NeedsOperations, PriorityOperations, PairOperations):
    def __init__(self, conn: sqlite3.Connection, clock: Callable[[], datetime] = datetime.now):
        if not db.is_initialized(conn):
            raise CoordinatorError("database is not initialised; run the init command first")
        db.upgrade(conn)
        self.conn = conn
        self.clock = clock
        self.ranker = LocalRanker.from_env()
        self.point_id = db.get_meta(conn, "point_id")
        self.point_name = db.get_meta(conn, "point_name")
        self.is_hq = db.get_meta(conn, 'role') == 'hq'
        self._sync_state = {'capture': True, 'importing': False}
        conn.create_function('bhl_capture', 0, lambda: int(self._sync_state['capture']))
        latest = conn.execute('SELECT MAX(at) FROM sync_changes WHERE origin=?', (self.point_id,)).fetchone()[0]
        self._sync_last = datetime.fromisoformat(latest) if latest else datetime.min
        conn.create_function('bhl_now', 0, self._sync_now)
        if self.is_hq:
            # Database boundary: even direct SQL on this service connection
            # cannot mutate operations or turn HQ into a controlling point.
            def authorize(action, table, column, database, trigger):
                if action in (sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE):
                    if not (self._sync_state['importing'] and table in ('sync_changes', 'events', 'sqlite_sequence')):
                        return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK
            self._hq_authorizer = authorize
            conn.set_authorizer(authorize)

    @classmethod
    def open(cls, path: str, clock: Callable[[], datetime] = datetime.now) -> "Coordinator":
        return cls(db.connect(path), clock)

    # -- helpers ---------------------------------------------------------
    def _sync_now(self) -> str:
        # Preserve causal order for successive writes even within one clock tick.
        self._sync_last = max(self.clock(), self._sync_last + timedelta(microseconds=1))
        return self._sync_last.isoformat(timespec='microseconds')

    def _now(self) -> str:
        return self.clock().isoformat(timespec="seconds")

    def _event(self, actor: str, type: str, entity_type: str, entity_id: str, payload: dict) -> None:
        db.append_event(self.conn, point_id=self.point_id, at=self._now(), actor=actor,
                        type=type, entity_type=entity_type, entity_id=entity_id, payload=payload)

    def ask_agent(self, actor: str, question: str) -> dict:
        from .agent import ask
        return ask(self, actor, question)

    # -- volunteers ------------------------------------------------------
    def register_volunteer(self, actor: str, *, name, contact, home_street,
                           skills: Optional[Iterable[str]], can_carry_20kg,
                           can_climb_10_floors, cold_tolerance_hours,
                           availability: Optional[Iterable[str]],
                           home_building: str = "", home_stairwell: str = "",
                           verified_skills: Iterable[str] = (), vetting: str = "none",
                           languages: Iterable[str] = (), experience: Iterable[str] = (),
                           own_resources: Optional[dict] = None, constraints: str = "",
                           voice_intake_id: str = "", voice_confirmed: bool = False) -> str:
        actor = _required_text(actor, "staff name")
        if voice_intake_id:
            if voice_confirmed is not True:
                raise CoordinatorError('Staff must confirm the voice intake before saving.')
            self.get_voice_draft(voice_intake_id)
        name = _required_text(name, "name")
        contact = _required_text(contact, "contact")
        home_street = _required_text(home_street, "home location (street)")
        if skills is None or isinstance(skills, str):
            raise CoordinatorError("skills are required (an explicit empty list means 'no listed skills')")
        skills = sorted({s.strip() for s in skills if s.strip()})
        unknown = [s for s in skills if s not in SKILLS]
        if unknown:
            raise CoordinatorError(f"unknown skill(s): {', '.join(unknown)}; known: {', '.join(SKILLS)}")
        verified = {s.strip() for s in verified_skills if s.strip()}
        if not verified <= set(skills):
            raise CoordinatorError("verified skills must also be listed as skills")
        carry = _required_bool(can_carry_20kg, "physical capacity: can carry 20 kg")
        climb = _required_bool(can_climb_10_floors, "physical capacity: can climb 10 floors")
        if cold_tolerance_hours in (None, ""):
            raise CoordinatorError("physical capacity: cold tolerance hours is required")
        try:
            cold = float(cold_tolerance_hours)
        except (TypeError, ValueError):
            raise CoordinatorError("physical capacity: cold tolerance hours must be a number")
        if cold < 0:
            raise CoordinatorError("physical capacity: cold tolerance hours cannot be negative")
        if isinstance(availability, str):
            raise CoordinatorError("availability must be a list of windows like ['08:00-16:00']")
        windows = [w.strip() for w in (availability or []) if w.strip()]
        if not windows:
            raise CoordinatorError("availability is required (e.g. 08:00-16:00)")
        for w in windows:
            try:
                parse_window(w)
            except ValueError as e:
                raise CoordinatorError(str(e))
        if vetting not in VETTING_LEVELS:
            raise CoordinatorError(f"vetting must be one of {', '.join(VETTING_LEVELS)}")
        resources = dict(own_resources or {})
        bad = [k for k in resources if k not in RESOURCE_KEYS]
        if bad:
            raise CoordinatorError(f"unknown resource(s): {', '.join(bad)}")
        if 'fuel_litres' in resources:
            resources['fuel_litres'] = millilitres(resources['fuel_litres']) / 1000
        languages = [l.strip() for l in languages if l.strip()]
        experience = [e.strip() for e in experience if e.strip()]

        # Joins an open transaction (ticket 16: completing a Lilit sign-up links it atomically).
        with nullcontext() if self.conn.in_transaction else self.conn:
            # Serialize replay checks with the registration write, including other laptops' requests.
            if voice_intake_id:
                self.conn.execute("UPDATE meta SET value=value WHERE key='point_id'")
            if voice_intake_id and self.conn.execute(
                    'SELECT 1 FROM voice_confirmations WHERE intake_id=?', (voice_intake_id,)).fetchone():
                raise CoordinatorError('This voice intake has already been confirmed.')
            vid = db.next_id(self.conn, "volunteers", "V")
            self.conn.execute(
                "INSERT INTO volunteers (id, name, contact, home_street, home_building,"
                " home_stairwell, can_carry_20kg, can_climb_10_floors, cold_tolerance_hours,"
                " availability, vetting, languages, experience, own_resources, constraints,"
                " registered_at, registered_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (vid, name, contact, home_street, (home_building or "").strip(),
                 (home_stairwell or "").strip(), int(carry), int(climb), cold,
                 json.dumps(windows), vetting, json.dumps(languages, ensure_ascii=False),
                 json.dumps(experience, ensure_ascii=False),
                 json.dumps(resources, sort_keys=True), (constraints or "").strip(),
                 self._now(), actor))
            self.conn.executemany(
                "INSERT INTO volunteer_skills VALUES (?, ?, ?)",
                [(vid, s, int(s in verified)) for s in skills])
            if 'fuel_litres' in resources:
                self._fuel_entry(vid, millilitres(resources['fuel_litres']), actor, 'intake')
            # The event names fields, not contact details or free text, to keep
            # personal data out of the audit payload. Ticket 13 transports the
            # registry separately inside authenticated encrypted containers.
            self._event(actor, "volunteer.registered", "volunteer", vid, {
                "skills": skills, "verified_skills": sorted(verified), "vetting": vetting,
            })
            if voice_intake_id:
                self.conn.execute('INSERT INTO voice_confirmations VALUES (?,?,?,?)',
                                  (voice_intake_id, vid, actor, self._now()))
                draft = self.get_voice_draft(voice_intake_id)
                self._event(actor, 'voice.confirmed', 'volunteer', vid,
                            {'intake_id': voice_intake_id, 'backend': draft['backend'],
                             'drafted_by': draft['actor'], 'drafted_at': draft['created_at'],
                             'intake_seconds': round(draft['audio_seconds'] + draft['processing_seconds'] +
                                 max(0, (self.clock() - datetime.fromisoformat(draft['created_at'])).total_seconds()), 3)})
        return vid

    def get_volunteer(self, vid: str) -> Volunteer:
        row = self.conn.execute("SELECT * FROM volunteers WHERE id = ?", (vid,)).fetchone()
        if row is None:
            raise CoordinatorError(f"unknown volunteer {vid}")
        return self._volunteer(row)

    def list_volunteers(self) -> List[Volunteer]:
        rows = self.conn.execute("SELECT * FROM volunteers ORDER BY id").fetchall()
        return [self._volunteer(r) for r in rows]

    def _volunteer(self, row: sqlite3.Row) -> Volunteer:
        skills = {r["skill"]: bool(r["verified"]) for r in self.conn.execute(
            "SELECT skill, verified FROM volunteer_skills WHERE volunteer_id = ?", (row["id"],))}
        resources = json.loads(row['own_resources'])
        available_fuel = self._fuel_available(row['id'])
        if 'fuel_litres' in resources or available_fuel:
            resources['fuel_litres'] = available_fuel / 1000
        return Volunteer(
            id=row["id"], name=row["name"], contact=row["contact"],
            home_street=row["home_street"], home_building=row["home_building"],
            home_stairwell=row["home_stairwell"], can_carry_20kg=bool(row["can_carry_20kg"]),
            can_climb_10_floors=bool(row["can_climb_10_floors"]),
            cold_tolerance_hours=row["cold_tolerance_hours"],
            availability=json.loads(row["availability"]), skills=skills,
            vetting=row["vetting"], languages=json.loads(row["languages"]),
            experience=json.loads(row["experience"]),
            own_resources=resources, constraints=row["constraints"])

    # -- task instances --------------------------------------------------
    def create_task(self, actor: str, type_id: str, *, starts_at, ends_at=None,
                    duration_minutes=None, description: str = "", street: str = "",
                    building: str = "", stairwell: str = "", site: str = "",
                    origin: str = "", destination: str = "", deadline=None,
                    route_fuel_litres=None, reserve_fuel_litres=2) -> str:
        actor = _required_text(actor, "staff name")
        type_id = (type_id or "").strip().upper()
        if type_id in EXCLUDED_CODES:
            raise ExcludedTaskError([e for e in EXCLUSIONS if e.code == type_id])
        ttype = CATALOG.get(type_id)
        if ttype is None:
            raise CoordinatorError(f"unknown task type {type_id!r}; only catalog types can be created")
        fields = {k: (v or "").strip() for k, v in dict(
            description=description, street=street, building=building, stairwell=stairwell,
            site=site, origin=origin, destination=destination).items()}
        assert_permitted(*fields.values())
        if ttype.manual_only and not fields["description"]:
            raise CoordinatorError("an OTHER task needs a description")

        route_ml = (millilitres(route_fuel_litres, 'route litres', positive=True)
                    if route_fuel_litres not in (None, '') else None)
        reserve_ml = millilitres(reserve_fuel_litres, 'reserve litres', positive=True)
        if route_ml is not None and not ttype.needs_car:
            raise CoordinatorError('route fuel is only for driver tasks')
        due = parse_time(deadline, "deadline") if deadline not in (None, "") else None
        if due is not None and due.tzinfo is not None:
            raise CoordinatorError("deadline: use the point's local time without a timezone")
        start = parse_time(starts_at, "start")
        if ttype.unit == TRIP:
            for f in ("origin", "destination"):
                if not fields[f]:
                    raise CoordinatorError(f"a transport task is one trip: {f} is required")
            if ends_at in (None, ""):
                minutes = int(duration_minutes or ttype.default_minutes)
                end = start + timedelta(minutes=minutes)
            else:
                end = parse_time(ends_at, "end")
        else:
            if ends_at in (None, ""):
                raise CoordinatorError("end of the time block is required")
            end = parse_time(ends_at, "end")
            if ttype.unit == ROUND:
                for f in ("street", "building", "stairwell"):
                    if not fields[f]:
                        raise CoordinatorError(f"a round is a stairwell plus a time block: {f} is required")
            elif ttype.unit == POINT and not fields["site"]:
                fields["site"] = self.point_name
        if end <= start:
            raise CoordinatorError("the task must end after it starts")

        with self.conn:
            tid = db.next_id(self.conn, "task_instances", "T")
            self.conn.execute(
                "INSERT INTO task_instances (id, type_id, status, description, street, building,"
                " stairwell, site, origin, destination, starts_at, ends_at, created_at, created_by, deadline)"
                " VALUES (?, ?, 'open', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (tid, ttype.id, fields["description"], fields["street"], fields["building"],
                 fields["stairwell"], fields["site"], fields["origin"], fields["destination"],
                 _iso(start), _iso(end), self._now(), actor, _iso(due) if due else None))
            self.conn.execute('UPDATE task_instances SET route_fuel_ml=?, reserve_fuel_ml=? WHERE id=?', (route_ml, reserve_ml, tid))
            self._event(actor, "task.created", "task", tid, {
                "type_id": ttype.id, "unit": ttype.unit, "route_fuel_ml": route_ml, "reserve_fuel_ml": reserve_ml,
                "starts_at": _iso(start), "ends_at": _iso(end), "deadline": _iso(due) if due else None, **fields})
        if due is not None and due <= self.clock() + timedelta(hours=1) and not ttype.manual_only:
            # Immediate proposal only, never automatic acceptance.
            self.propose(tid, GENERATOR, batch={'hour': self.clock().isoformat(timespec='hours'),
                                               'mode': 'immediate', 'priority': priority(self.get_task(tid), self.clock())[1]})
        return tid

    def get_task(self, tid: str) -> sqlite3.Row:
        row = self.conn.execute("SELECT * FROM task_instances WHERE id = ?", (tid,)).fetchone()
        if row is None:
            raise CoordinatorError(f"unknown task {tid}")
        return row

    def list_tasks(self) -> List[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM task_instances ORDER BY id").fetchall()

    def _checked_task(self, tid: str):
        """Load a task and re-screen it; guards rows written outside this service."""
        task = self.get_task(tid)
        ttype = CATALOG.get(task["type_id"])
        if ttype is None or task["type_id"] in EXCLUDED_CODES:
            raise ExcludedTaskError([e for e in EXCLUSIONS if e.code == task["type_id"]] or list(EXCLUSIONS))
        assert_permitted(task["description"], task["street"], task["building"], task["stairwell"],
                         task["site"], task["origin"], task["destination"])
        return task, ttype

    # -- matching --------------------------------------------------------
    def _overlapping_assignments(self, task: sqlite3.Row) -> Dict[str, List[str]]:
        """volunteer id -> other assigned tasks whose time block overlaps this one."""
        busy: Dict[str, List[str]] = {}
        for row in self.conn.execute(
                "SELECT t.id, a.volunteer_id AS assigned_volunteer_id FROM task_instances t"
                " JOIN assignments a ON a.task_id=t.id LEFT JOIN task_outcomes o ON o.assignment_id=a.id"
                " LEFT JOIN refusals r ON r.assignment_id=a.id"
                " WHERE status IN ('assigned', 'in_progress')"
                " AND t.id != ? AND starts_at < ? AND ends_at > ? AND o.id IS NULL AND r.id IS NULL ORDER BY t.id",
                (task["id"], task["ends_at"], task["starts_at"])):
            busy.setdefault(row["assigned_volunteer_id"], []).append(row["id"])
        return busy

    def check_eligibility(self, tid: str) -> EligibilityResult:
        task, ttype = self._checked_task(tid)
        start, end = parse_time(task["starts_at"], "start"), parse_time(task["ends_at"], "end")
        busy = self._overlapping_assignments(task)
        refused = self.refused_by(tid)
        eligible, excluded, blocked = [], {}, {}
        emergency = self.task_emergency(tid)
        volunteers = self.list_volunteers()
        allocation = self.allocation_exclusions(task, ttype, volunteers)
        fuel_allowance = self.fuel_allowance(task) if ttype.needs_car else None
        for v in volunteers:
            reasons = ineligibility_reasons(v, ttype, start, end) + allocation.get(v.id, [])
            if v.id in busy:
                reasons.append("conflict: already assigned to overlapping " + ", ".join(busy[v.id]))
            if v.id in refused:
                reasons.append("refused: declined this task")
            if emergency:
                reasons.append('emergency services handling required; no volunteer assignment')
            reasons += self.fuel_reasons(task, ttype, v.id, fuel_allowance)
            reasons += self.fatigue_reasons(v, task, ttype)
            if after_dark(task, ttype) and not any(v.own_resources.get(k) is True for k in ('torch', 'charged_phone')):
                reasons.append('night: needs a torch or charged phone')
            if self.pending_return(v.id):
                reasons.append('pair_broken: stop and return; confirm return before reassignment')
            if reasons:
                excluded[v.id] = reasons
                blocked[v.id] = (v, reasons)
            else:
                eligible.append(v)
        partners = self.pair_options(task, ttype, eligible)
        for v in list(eligible):
            if (needs_pair(task, ttype) or self.shift_pair(v.id, task)) and v.id not in partners:
                reasons = ['pair: no eligible shift partner']
                excluded[v.id] = reasons
                blocked[v.id] = (v, reasons)
                eligible.remove(v)
        ranking = rank(ttype, eligible, blocked, self.ranking_context(task, ttype))
        ranking['partners'] = partners
        ranking['priority'] = priority(task, self.clock())[1]
        by_id = {v.id: v for v in eligible}
        eligible = [by_id[c["volunteer_id"]] for c in ranking["candidates"]]
        return EligibilityResult(task, ttype, eligible, excluded, ranking)

    def ranked_candidates(self, tid: str) -> EligibilityResult:
        """Model suggestions cannot bypass the hard filter or alter pair membership."""
        initial = self.check_eligibility(tid)
        if self.ranker is None or not initial.eligible or initial.ttype.manual_only:
            return initial
        payload = {
            'task': {'type_id': initial.ttype.id, 'effort': initial.ttype.effort},
            'rules': initial.ranking['rules'],
            # Deliberately omit names, contacts, raw constraints and excluded people.
            'candidates': [dict(row, partner_id=initial.ranking['partners'].get(row['volunteer_id']))
                           for row in initial.ranking['candidates']],
        }
        identity = self.ranker.identity
        try:
            output = self.ranker.rank(payload)
            rows, dropped = validate_output(output, {v.id for v in initial.eligible})
            failure = None
        except ModelUnavailable as exc:
            rows, dropped, failure = [], [], str(exc)
        # Re-read safety facts after inference, even on failure. Never ask the model
        # during acceptance/check-out; those paths always use the hard rules.
        fresh = self.check_eligibility(tid)
        allowed = {v.id: v for v in fresh.eligible}
        kept = []
        for row in rows:
            vid = row['volunteer_id']
            if (vid not in allowed or initial.ranking['partners'].get(vid) !=
                    fresh.ranking['partners'].get(vid)):
                dropped.append(vid)
            else:
                kept.append(row)
        seen = {row['volunteer_id'] for row in kept}
        final = kept + [row for row in fresh.ranking['candidates'] if row['volunteer_id'] not in seen]
        final = [dict(row, rank=i + 1) for i, row in enumerate(final)]
        fresh.ranking['model'] = dict(identity, status='used' if kept else 'fallback',
            failure=failure, submitted_ids=[v.id for v in initial.eligible],
            returned_ranking=rows, dropped=dropped)
        fresh.ranking['source'] = 'local_llm' if kept else 'rules'
        fresh.ranking['candidates'] = final
        fresh.eligible = [allowed[row['volunteer_id']] for row in final]
        return fresh

    # -- fatigue and safety (ticket 04) -----------------------------------
    def work(self, vid: str, exclude_pending_task: str = "") -> List[Work]:
        """The volunteer's work: every assignment not refused. Checked-out work
        uses the real check-out and return times (still out: until the expected
        return or now, whichever is later); work not started yet uses the
        planned time block."""
        now = self.clock().replace(microsecond=0)
        out = []
        for r in self.conn.execute(
                "SELECT a.id AS assignment_id, t.id, t.type_id, t.starts_at, t.ends_at, co.checked_out_at,"
                " co.expected_return_at, CASE WHEN o.reason='pair_broken' THEN vr.at ELSE o.closed_at END AS closed_at FROM assignments a"
                " JOIN task_instances t ON t.id = a.task_id"
                " LEFT JOIN refusals rf ON rf.assignment_id = a.id"
                " LEFT JOIN checkouts co ON co.assignment_id = a.id"
                " LEFT JOIN task_outcomes o ON o.assignment_id = a.id"
                " LEFT JOIN volunteer_returns vr ON vr.assignment_id = a.id"
                " WHERE a.volunteer_id = ? AND rf.id IS NULL ORDER BY a.id", (vid,)):
            if r["id"] == exclude_pending_task and not r["closed_at"]:
                continue
            if r["checked_out_at"]:
                start = datetime.fromisoformat(r["checked_out_at"])
                end = (datetime.fromisoformat(r["closed_at"]) if r["closed_at"]
                       else max(now, datetime.fromisoformat(r["expected_return_at"])))
            else:
                start, end = datetime.fromisoformat(r["starts_at"]), datetime.fromisoformat(r["ends_at"])
            out.append(work_from(f"{r['id']}#{r['assignment_id']}", CATALOG[r["type_id"]], start, end))
        return out

    def rests(self, vid: str) -> List[Rest]:
        return [Rest(datetime.fromisoformat(r["started_at"]), datetime.fromisoformat(r["ended_at"]),
                     bool(r["hot_meal"])) for r in self.conn.execute(
                "SELECT * FROM rests WHERE volunteer_id = ? ORDER BY started_at", (vid,))]

    def checkins(self, vid: str) -> List[CheckIn]:
        return [CheckIn(datetime.fromisoformat(r["checked_in_at"]), r["energy"]) for r in self.conn.execute(
            "SELECT * FROM checkins WHERE volunteer_id = ? ORDER BY checked_in_at, id", (vid,))]

    def fatigue_reasons(self, v: Volunteer, task: sqlite3.Row, ttype: TaskType) -> List[str]:
        """Limits this task would break for this volunteer (empty: within limits)."""
        candidate = work_from(task["id"], ttype, datetime.fromisoformat(task["starts_at"]),
                              datetime.fromisoformat(task["ends_at"]))
        return limit_violations(candidate, ttype, self.work(v.id, exclude_pending_task=task["id"]), self.rests(v.id),
                                self.checkins(v.id), v.cold_tolerance_hours)

    def energy_at(self, vid: str, at: datetime) -> Optional[int]:
        est = fatigue.estimated_energy(self.checkins(vid), self.work(vid), at)
        return est[0] if est else None

    def check_in(self, volunteer_id: str, actor: str, energy, fuel_litres=None) -> int:
        """Shift check-in: the volunteer's own 1-5 energy report. It resets the
        energy estimate; the hour caps still apply whatever is reported."""
        actor = _required_text(actor, "staff name")
        self.get_volunteer(volunteer_id)
        try:
            energy = int(str(energy).strip())
        except (TypeError, ValueError):
            raise CoordinatorError("energy is required: a self-report from 1 (exhausted) to 5")
        if not 1 <= energy <= 5:
            raise CoordinatorError("energy must be from 1 (exhausted) to 5")
        measured = millilitres(fuel_litres) if fuel_litres not in (None, '') else None
        self.conn.execute('BEGIN IMMEDIATE')
        with self.conn:
            if measured is not None:
                balance = self.fuel_balance(volunteer_id)
                if measured < round(balance['reserved_litres'] * 1000):
                    raise CoordinatorError('fuel measurement cannot be below active reservations')
                self._fuel_entry(volunteer_id, measured-round(balance['held_litres']*1000), actor, 'check-in measurement')
            cur = self.conn.execute(
                "INSERT INTO checkins (volunteer_id, checked_in_at, energy, recorded_by) VALUES (?, ?, ?, ?)",
                (volunteer_id, self._now(), energy, actor))
            self._event(actor, "volunteer.checked_in", "volunteer", volunteer_id, {"energy": energy})
        return cur.lastrowid

    def record_rest(self, volunteer_id: str, actor: str, *, started_at, ended_at, site: str,
                    hot_meal) -> int:
        """A rest that has happened, at a heating point. It ends a cold shift
        when it lasted at least 1 h and included a hot meal (Q-F2)."""
        actor = _required_text(actor, "staff name")
        self.get_volunteer(volunteer_id)
        site = _required_text(site, "rest site (heating point)")
        assert_permitted(site)
        meal = _required_bool(hot_meal, "hot meal")
        start, end = parse_time(started_at, "rest start"), parse_time(ended_at, "rest end")
        if end <= start:
            raise CoordinatorError("the rest must end after it starts")
        if end > self.clock():
            raise CoordinatorError("record a rest once it has happened (its end is in the future)")
        clash = [w.task_id for w in self.work(volunteer_id) if w.start < end and start < w.end]
        if clash:
            raise CoordinatorError(f"{volunteer_id} was working then ({', '.join(clash)}); not a rest")
        rest = Rest(start, end, meal)
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO rests (volunteer_id, started_at, ended_at, site, hot_meal, recorded_by,"
                " recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (volunteer_id, _iso(start), _iso(end), site, int(meal), actor, self._now()))
            self._event(actor, "volunteer.rested", "volunteer", volunteer_id, {
                "started_at": _iso(start), "ended_at": _iso(end), "site": site,
                "hot_meal": meal, "counts_as_warm_rest": rest.qualifies})
        return cur.lastrowid

    def fatigue_status(self, vid: str) -> dict:
        """Derived figures for staff (spec §4.3); never typed in."""
        now = self.clock().replace(microsecond=0)
        work = [w for w in self.work(vid) if w.start <= now]
        day0 = datetime.combine(now.date(), datetime.min.time())

        def clip(w: Work, lo: datetime, hi: datetime) -> float:
            return max(0.0, (min(w.end, hi) - max(w.start, lo)).total_seconds() / 3600)

        est = fatigue.estimated_energy(self.checkins(vid), work, now)
        rests = [r for r in self.rests(vid) if r.qualifies]
        return {
            "energy": est[0] if est else None,
            "energy_reported": est[1] if est else None,
            "hours_worked_24h": round(sum(clip(w, now - timedelta(hours=24), now) for w in work), 2),
            "hours_in_cold_today": round(sum(clip(w, day0, now) for w in work if w.cold), 2),
            "heavy_tasks_today": sum(1 for w in work if w.effort == HEAVY and w.start >= day0),
            "last_warm_rest_at": _iso(max(r.end for r in rests)) if rests else None,
        }

    def check_overdue(self) -> List[dict]:
        """Q-F4: a volunteer not back 30 min after the expected return raises an
        alert to the point lead; still not back 30 min after that, it escalates
        to the emergency services. Each level fires once and is logged. Returns
        the alerts raised by this call."""
        if self.is_hq:
            return []
        now = self.clock().replace(microsecond=0)
        raised = []
        out = self.conn.execute(
            "SELECT co.* FROM checkouts co JOIN task_instances t ON t.id = co.task_id"
            " LEFT JOIN task_outcomes o ON o.assignment_id = co.assignment_id"
            " LEFT JOIN volunteer_returns vr ON vr.assignment_id=co.assignment_id"
            " WHERE (o.id IS NULL AND t.status = 'in_progress') OR (o.reason='pair_broken' AND vr.assignment_id IS NULL)"
            " ORDER BY co.expected_return_at, co.id").fetchall()
        for co in out:
            with self.conn:
                raised += self._raise_overdue(co, now)
        return raised

    def _raise_overdue(self, co: sqlite3.Row, now: datetime) -> List[dict]:
        """Raise each alert level due by `now` for one check-out, once (no transaction)."""
        raised = []
        expected = datetime.fromisoformat(co["expected_return_at"])
        due = {"point_lead": expected + fatigue.OVERDUE_AFTER,
               "emergency_services": expected + fatigue.OVERDUE_AFTER + fatigue.ESCALATE_AFTER}
        for level in ("point_lead", "emergency_services"):
            if now < due[level]:
                break
            payload = {"volunteer_id": co["volunteer_id"], "assignment_id": co["assignment_id"],
                       "level": level, "recipient": ALERT_RECIPIENTS[level],
                       "expected_return_at": co["expected_return_at"], "due_at": _iso(due[level]),
                       "minutes_overdue": int((now - expected).total_seconds() // 60)}
            cur = self.conn.execute(
                "INSERT OR IGNORE INTO alerts (assignment_id, task_id, volunteer_id, level,"
                " due_at, raised_at) VALUES (?, ?, ?, ?, ?, ?)",
                (co["assignment_id"], co["task_id"], co["volunteer_id"], level,
                 _iso(due[level]), self._now()))
            if cur.rowcount == 1:
                self._event(WATCHER, "alert.overdue", "task", co["task_id"], payload)
                raised.append(dict(payload, task_id=co["task_id"]))
        return raised

    def active_alerts(self) -> List[dict]:
        """Raised alerts whose volunteer is still not back (task not confirmed)."""
        rows = self.conn.execute(
            "SELECT al.*, co.expected_return_at FROM alerts al"
            " JOIN checkouts co ON co.assignment_id = al.assignment_id"
            " LEFT JOIN task_outcomes o ON o.assignment_id = al.assignment_id"
            " LEFT JOIN volunteer_returns vr ON vr.assignment_id=al.assignment_id"
            " WHERE o.id IS NULL OR (o.reason='pair_broken' AND vr.assignment_id IS NULL) ORDER BY al.due_at, al.id").fetchall()
        return [dict(r, recipient=ALERT_RECIPIENTS[r["level"]]) for r in rows]

    def ranking_context(self, task: sqlite3.Row, ttype: TaskType) -> RankingContext:
        """History for the fallback ranker, read from this point's file only.
        Depends on stored rows and the task's own time block, so the same file
        always gives the same ranking (only a still-out, overdue task's end
        moves with the clock)."""
        place = TaskPlace(task["street"], task["building"], task["stairwell"]) \
            if ttype.unit == ROUND else TaskPlace()
        ctx = RankingContext(place)
        task_start = datetime.fromisoformat(task["starts_at"])
        for (vid,) in self.conn.execute("SELECT DISTINCT volunteer_id FROM checkins ORDER BY 1"):
            energy = self.energy_at(vid, task_start)
            if energy is not None:
                ctx.energy[vid] = energy
        if ttype.effort != HEAVY:
            ctx.heavy_waiting = [r["id"] for r in self.conn.execute(
                "SELECT id, type_id FROM task_instances WHERE status IN ('open', 'proposed')"
                " AND id != ? AND starts_at < ? AND ends_at > ? ORDER BY id",
                (task["id"], task["ends_at"], task["starts_at"]))
                if CATALOG[r["type_id"]].effort == HEAVY]
        if ttype.id in SEN_CONTINUITY and place.street:
            # familiar_addresses (spec §4.3): done SEN-1/2 visits to this stairwell.
            marks = ",".join("?" * len(SEN_CONTINUITY))
            for r in self.conn.execute(
                    "SELECT o.volunteer_id, COUNT(*) AS n FROM task_outcomes o"
                    " JOIN task_instances t ON t.id = o.task_id"
                    f" WHERE o.outcome = 'done' AND t.type_id IN ({marks}) AND t.id != ?"
                    " AND lower(trim(t.street)) = lower(trim(?))"
                    " AND lower(trim(t.building)) = lower(trim(?))"
                    " AND lower(trim(t.stairwell)) = lower(trim(?))"
                    " GROUP BY o.volunteer_id",
                    (*sorted(SEN_CONTINUITY), task["id"], place.street, place.building, place.stairwell)):
                ctx.familiar_visits[r["volunteer_id"]] = r["n"]
        if is_unpleasant(ttype):
            since = _iso(parse_time(task["starts_at"], "start") - timedelta(hours=FAIRNESS_WINDOW_HOURS))
            for r in self.conn.execute(
                    "SELECT a.volunteer_id, t.type_id FROM assignments a"
                    " JOIN task_instances t ON t.id = a.task_id"
                    " LEFT JOIN refusals r ON r.assignment_id = a.id"
                    " WHERE r.id IS NULL AND t.id != ? AND t.starts_at >= ? AND t.starts_at < ?",
                    (task["id"], since, task["starts_at"])):
                if is_unpleasant(CATALOG[r["type_id"]]):
                    ctx.unpleasant_recent[r["volunteer_id"]] = ctx.unpleasant_recent.get(r["volunteer_id"], 0) + 1
        return ctx

    def propose(self, tid: str, actor: str, *, transaction=True, batch=None) -> str:
        """Record a safety-filtered ranking, with optional local inference. Assigns nobody."""
        actor = _required_text(actor, "staff name")
        result = self.ranked_candidates(tid)
        if result.ttype.manual_only:
            raise CoordinatorError("OTHER tasks are never proposed automatically; assign one by hand")
        if result.task["status"] not in ("open", "proposed"):
            raise CoordinatorError(f"task {tid} is {result.task['status']}, not open")
        generator = "coordinator:local-llm-v1" if result.ranking.get('source') == 'local_llm' else GENERATOR
        candidates = [v.id for v in result.eligible]
        if batch is not None:
            first = candidates[0] if candidates else None
            partner = result.ranking['partners'].get(first)
            result.ranking['batch'] = dict(batch, members=([first] + ([partner] if partner else [])) if first else [])
        with self.conn if transaction else nullcontext():
            self._request_fuel(result.task, actor)
            pid = db.next_id(self.conn, "proposals", "P")
            self.conn.execute(
                "INSERT INTO proposals (id, task_id, generator, requested_by, created_at,"
                " candidates, excluded, ranking) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (pid, tid, generator, actor, self._now(), json.dumps(candidates),
                 json.dumps(result.excluded, sort_keys=True),
                 json.dumps(result.ranking, sort_keys=True, ensure_ascii=False)))
            self.conn.execute("UPDATE task_instances SET status = ? WHERE id = ?",
                              ("proposed" if candidates else "open", tid))
            self._event(actor, "task.proposed", "task", tid, {
                "proposal_id": pid, "proposed_by": generator, "requested_by": actor,
                "candidates": candidates, "excluded": result.excluded,
                "ranking": result.ranking})
        return pid

    def latest_proposal(self, tid: str) -> Optional[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM proposals WHERE task_id = ? ORDER BY rowid DESC LIMIT 1",
            (tid,)).fetchone()

    def accept(self, tid: str, volunteer_id: str, actor: str) -> int:
        """A human accepts one candidate from the latest proposal."""
        actor = _required_text(actor, "staff name")
        result = self.check_eligibility(tid)
        if result.ttype.manual_only:
            raise CoordinatorError("OTHER tasks are assigned by hand, not from a proposal")
        if result.task["status"] != "proposed":
            raise CoordinatorError(f"task {tid} is {result.task['status']}; run the eligibility check first")
        proposal = self.latest_proposal(tid)
        if volunteer_id not in json.loads(proposal["candidates"]):
            raise CoordinatorError(f"{volunteer_id} was not proposed for {tid}")
        if volunteer_id not in {v.id for v in result.eligible}:
            # Data changed since the proposal; re-check rather than trust it.
            raise CoordinatorError(f"{volunteer_id} is no longer eligible: "
                                   + "; ".join(result.excluded.get(volunteer_id, [])))
        partner = json.loads(proposal['ranking']).get('partners', {}).get(volunteer_id)
        if result.ranking['partners'].get(volunteer_id) != partner:
            raise CoordinatorError('pair changed since proposal; propose again')
        return self._assign(tid, volunteer_id, actor, proposal["id"], proposal["generator"], "proposed", partner)

    def assign_by_hand(self, tid: str, volunteer_id: str, actor: str) -> int:
        """Q-T1: an OTHER task is always chosen and assigned by a human."""
        actor = _required_text(actor, "staff name")
        task, ttype = self._checked_task(tid)
        if not ttype.manual_only:
            raise CoordinatorError("only OTHER tasks are assigned by hand; run the eligibility check")
        if task["status"] != "open":
            raise CoordinatorError(f"task {tid} is {task['status']}, not open")
        v = self.get_volunteer(volunteer_id)
        clash = self._overlapping_assignments(task).get(volunteer_id)
        if clash:
            raise CoordinatorError(f"{volunteer_id} is already assigned to overlapping {', '.join(clash)}")
        limits = self.fatigue_reasons(v, task, ttype)
        if limits:
            # Safety limits bind hand assignment too (ticket 04).
            raise CoordinatorError(f"{volunteer_id} cannot take {tid}: " + "; ".join(limits))
        result = self.check_eligibility(tid)
        if volunteer_id not in {v.id for v in result.eligible}:
            raise CoordinatorError('; '.join(result.excluded.get(volunteer_id, [])))
        return self._assign(tid, volunteer_id, actor, None, f"human:{actor}", "open",
                            result.ranking['partners'].get(volunteer_id))

    def _assign(self, tid: str, vid: str, actor: str, proposal_id: Optional[str],
                proposed_by: str, from_status: str, partner: Optional[str] = None) -> int:
        at = self._now()
        with self.conn:
            # Conditional transition: a second staff member accepting the same task at
            # the same moment (another browser tab or laptop) changes no row and fails.
            changed = self.conn.execute(
                "UPDATE task_instances SET status = 'assigned', assigned_volunteer_id = ?"
                " WHERE id = ? AND status = ? AND assigned_volunteer_id IS NULL",
                (vid, tid, from_status)).rowcount
            if changed != 1:
                raise CoordinatorError(f"task {tid} was changed by someone else; reload it")
            checked = self.check_eligibility(tid)
            if vid not in {v.id for v in checked.eligible} or checked.ranking['partners'].get(vid) != partner:
                raise CoordinatorError('eligibility or pair changed; propose again')
            cur = self.conn.execute(
                "INSERT INTO assignments (task_id, volunteer_id, proposal_id, proposed_by,"
                " accepted_by, accepted_at) VALUES (?, ?, ?, ?, ?, ?)",
                (tid, vid, proposal_id, proposed_by, actor, at))
            lead_id = cur.lastrowid
            if partner:
                task = self.get_task(tid)
                fixed = self.shift_pair(vid, task)
                if fixed:
                    pair_id = fixed['id']
                else:
                    end = max(datetime.fromisoformat(task['ends_at']),
                              datetime.fromisoformat(task['starts_at']) + timedelta(hours=4))
                    pair_id = self.conn.execute(
                        'INSERT INTO shift_pairs(first_id,second_id,starts_at,ends_at,actor) VALUES (?,?,?,?,?)',
                        (vid, partner, task['starts_at'], _iso(end), actor)).lastrowid
                    self._event(actor, 'pair.formed', 'pair', str(pair_id),
                                {'members': [vid, partner], 'starts_at': task['starts_at'], 'ends_at': _iso(end)})
                partner_id = self.conn.execute(
                    'INSERT INTO assignments(task_id,volunteer_id,proposal_id,proposed_by,accepted_by,accepted_at) '
                    'VALUES (?,?,?,?,?,?)', (tid, partner, proposal_id, proposed_by, actor, at)).lastrowid
                self.conn.execute('INSERT INTO assignment_pairs VALUES (?,?,?)', (lead_id, partner_id, pair_id))
            self._reserve_fuel(self.get_task(tid), vid, lead_id, actor)
            self._event(actor, "task.assigned", "task", tid, {
                "volunteer_id": vid, "proposal_id": proposal_id,
                "proposed_by": proposed_by, "accepted_by": actor,
                **({"partner_id": partner} if partner else {})})
        return lead_id

    # -- lifecycle (ticket 02) --------------------------------------------
    # assigned → in_progress → done | not_done(reason) → requeued (open).
    # Every status change is a conditional UPDATE (so a stale browser tab
    # changes nothing) and writes one event in the same transaction. The
    # task_status_transition trigger in db.py rejects any other edge.

    def current_assignment(self, tid: str) -> sqlite3.Row:
        task = self.get_task(tid)
        row = self.conn.execute(
            "SELECT * FROM assignments WHERE task_id = ? AND volunteer_id = ?"
            " ORDER BY id DESC LIMIT 1", (tid, task["assigned_volunteer_id"])).fetchone()
        if task["assigned_volunteer_id"] is None or row is None:
            raise CoordinatorError(f"task {tid} is {task['status']}; nobody is assigned")
        return row

    def _move(self, tid: str, from_status: str, to_status: str, *, volunteer_id: Optional[str],
              clear_volunteer: bool = False) -> None:
        sql = "UPDATE task_instances SET status = ?"
        if clear_volunteer:
            sql += ", assigned_volunteer_id = NULL"
        changed = self.conn.execute(
            sql + " WHERE id = ? AND status = ? AND assigned_volunteer_id IS ?",
            (to_status, tid, from_status, volunteer_id)).rowcount
        if changed != 1:
            raise CoordinatorError(f"task {tid} was changed by someone else; reload it")

    def _require_status(self, task: sqlite3.Row, *allowed: str, doing: str) -> None:
        if task["status"] not in allowed:
            raise CoordinatorError(
                f"cannot {doing}: task {task['id']} is {task['status']}"
                f" (allowed from {' or '.join(allowed)})")

    def start(self, tid: str, actor: str, expected_return=None) -> None:
        """Check-out: the assigned volunteer leaves to do the task. The expected
        return defaults to the end of the time block (when leaving outside it: now
        plus the task's planned length). 30 min after it, an overdue alert
        fires (ticket 04)."""
        actor = _required_text(actor, "staff name")
        task, ttype = self._checked_task(tid)
        self._require_status(task, "assigned", doing="start the task")
        a = self.current_assignment(tid)
        now = self.clock().replace(second=0, microsecond=0)
        if expected_return in (None, ""):
            expected = self.default_expected_return(task, now)
        else:
            expected = parse_time(expected_return, "expected return")
            if expected <= now:
                raise CoordinatorError("the expected return must be later than now")
        if self.task_emergency(tid):
            raise CoordinatorError('emergency services handling required; cannot start volunteer task')
        if ttype.needs_car:
            reservation = self.conn.execute('SELECT COALESCE(SUM(r.amount_ml),0) FROM fuel_reservations r '
                'LEFT JOIN fuel_settlements s ON s.reservation_id=r.id WHERE r.assignment_id=? AND s.reservation_id IS NULL', (a['id'],)).fetchone()[0]
            if task['route_fuel_ml'] is None or reservation < task['route_fuel_ml'] + task['reserve_fuel_ml']:
                raise CoordinatorError('fuel: trip has no full reservation; refuse, estimate route and propose again')
        actual = dict(task, starts_at=_iso(now), ends_at=_iso(expected))
        members = self.current_assignments(tid)
        if needs_pair(actual, ttype) and len(members) != 2:
            raise CoordinatorError('actual check-out requires a pair; refuse and propose again')
        for member in members:
            v = self.get_volunteer(member['volunteer_id'])
            fixed = self.shift_pair(v.id, actual)
            if fixed and not {fixed['first_id'], fixed['second_id']} <= {m['volunteer_id'] for m in members}:
                raise CoordinatorError('actual check-out would split a shift pair; refuse and propose again')
            limits = ineligibility_reasons(v, ttype, now, expected) + self.fatigue_reasons(v, actual, ttype)
            if after_dark(actual, ttype) and not any(v.own_resources.get(k) is True for k in ('torch', 'charged_phone')):
                limits.append('night: needs a torch or charged phone')
            conflicts = [w.task_id for w in self.work(v.id, exclude_pending_task=tid)
                         if w.start < expected and now < w.end]
            if conflicts:
                limits.append('conflict: actual check-out overlaps ' + ', '.join(conflicts))
            if limits:
                raise CoordinatorError(f'{v.id} cannot start {tid}: ' + '; '.join(limits)
                                       + '. Record a refusal to put the task back in the queue.')
        with self.conn:
            self._record_start(tid, actor, a, members, expected)

    def default_expected_return(self, task: sqlite3.Row, left_at: datetime) -> datetime:
        """End of the time block when leaving inside it, else departure plus the planned length."""
        planned_start = datetime.fromisoformat(task["starts_at"])
        planned_end = datetime.fromisoformat(task["ends_at"])
        return (planned_end if planned_start <= left_at < planned_end
                else left_at + (planned_end - planned_start))

    def _record_start(self, tid: str, actor: str, a: sqlite3.Row, members: List[sqlite3.Row],
                      expected: datetime, extra: Optional[dict] = None) -> None:
        """The check-out write shared by live start and paper re-entry (no transaction)."""
        self._move(tid, "assigned", "in_progress", volunteer_id=a["volunteer_id"])
        for member in members:
            self.conn.execute(
                "INSERT INTO checkouts (assignment_id, task_id, volunteer_id, checked_out_at,"
                " expected_return_at, recorded_by) VALUES (?, ?, ?, ?, ?, ?)",
                (member["id"], tid, member["volunteer_id"], self._now(), _iso(expected), actor))
        self._event(actor, "task.started", "task", tid, {
            "volunteer_id": a["volunteer_id"], "assignment_id": a["id"],
            "expected_return_at": _iso(expected),
            "status_from": "assigned", "status_to": "in_progress",
            **({"members": [m["volunteer_id"] for m in members]} if len(members) == 2 else {}),
            **(extra or {})})

    def checkout(self, tid: str) -> Optional[sqlite3.Row]:
        """The check-out of the task's current or latest assignment, if any."""
        return self.conn.execute(
            "SELECT co.* FROM checkouts co WHERE co.task_id = ? ORDER BY co.id DESC LIMIT 1",
            (tid,)).fetchone()

    def complete(self, tid: str, actor: str, fuel_used_litres=None) -> None:
        """Confirmation: the task was done."""
        self._close(tid, actor, "done", "", fuel_used_litres=fuel_used_litres)

    def mark_not_done(self, tid: str, actor: str, reason: str, fuel_used_litres=None) -> None:
        """Confirmation: not done. The task goes back to the queue (spec §2.2.6)."""
        if (reason or '').strip() == 'pair_broken':
            raise CoordinatorError('use the pair-break action and identify the returned partner')
        self._close(tid, actor, "not_done", reason, fuel_used_litres=fuel_used_litres)

    def _close(self, tid: str, actor: str, outcome: str, reason: str, returned_ids=None, transaction=True, fuel_used_litres=None) -> None:
        actor = _required_text(actor, "staff name")
        reason = (reason or "").strip()
        if outcome == "not_done" and not reason:
            raise CoordinatorError("a not-done result needs a reason (e.g. 'no answer at the door')")
        task = self.get_task(tid)
        self._require_status(task, "in_progress", doing=f"close the task as {outcome}")
        if outcome == 'done' and any(emergency_reason(a['reason']) for a in self.addresses(tid) if a['outcome'] != 'done'):
            raise CoordinatorError('unsafe address result cannot be marked done; confirm not done and relay to services')
        a = self.current_assignment(tid)
        vid, at = a["volunteer_id"], self._now()
        with self.conn if transaction else nullcontext():
            used_ml = (millilitres(fuel_used_litres, 'fuel used litres') if fuel_used_litres not in (None, '')
                       else task['route_fuel_ml'] or 0)
            self._settle_fuel(tid, actor, used_ml)
            self._move(tid, "in_progress", outcome, volunteer_id=vid)
            for member in self.current_assignments(tid):
                self.conn.execute(
                    "INSERT INTO task_outcomes (task_id, assignment_id, volunteer_id, outcome, reason,"
                    " closed_by, closed_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (tid, member["id"], member["volunteer_id"], outcome, reason, actor, at))
                if returned_ids is None or member['volunteer_id'] in returned_ids:
                    self.conn.execute('INSERT INTO volunteer_returns VALUES (?,?,?)', (member['id'], at, actor))
            alerts = [r[0] for r in self.conn.execute(
                "SELECT level FROM alerts WHERE assignment_id = ? ORDER BY id", (a["id"],))]
            # The confirmation is the volunteer's return (check-in after the task).
            self._event(actor, f"task.{outcome}", "task", tid, {
                "volunteer_id": vid, "assignment_id": a["id"], "reason": reason,
                "status_from": "in_progress", "status_to": outcome,
                "reliability": self.reliability(vid),
                "returned_ids": sorted(returned_ids) if returned_ids is not None else [m['volunteer_id'] for m in self.current_assignments(tid)],
                "returned_at": at if returned_ids is None else None,
                "overdue_alerts_cleared": alerts if returned_ids is None else []})
            if outcome == 'not_done' and emergency_reason(reason):
                self._raise_escalation(actor, emergency_reason(reason), task_id=tid,
                                       key=f"task-outcome:{a['id']}")
                for address in self.addresses(tid):
                    if address['outcome'] != 'done' and address['need_id']:
                        result = ('no_answer' if emergency_reason(reason) == 'no answer'
                                  else 'person_unwell' if emergency_reason(reason) == 'person unwell'
                                  else 'beyond_competence')
                        self._record_visit(address['need_id'], actor, result)
            if outcome == 'done':
                for address in self.addresses(tid):
                    if address['outcome'] != 'done':
                        self.conn.execute("INSERT INTO address_outcomes(address_id,outcome,reason,at,actor) VALUES (?,'done','',?,?)",
                                          (address['id'], at, actor))
                        if address['need_id']:
                            self._record_visit(address['need_id'], actor, 'checked')
            if outcome == "not_done":
                # Same task instance back in the queue: its type, place, time
                # block and created_at (queue age) are untouched.
                self._move(tid, "not_done", "open", volunteer_id=vid, clear_volunteer=True)
                self._event(actor, "task.requeued", "task", tid, {
                    "reason": reason, "queued_since": task["created_at"],
                    "times_not_done": self._times_not_done(tid),
                    "status_from": "not_done", "status_to": "open"})

    def refuse(self, tid: str, volunteer_id: str, actor: str, reason: str = "", transaction=True) -> None:
        """Q-F5: a volunteer declines. Recorded as a refusal, never as not_done,
        so it does not touch reliability. The volunteer is not proposed for
        this task again."""
        actor = _required_text(actor, "staff name")
        reason = (reason or "").strip()
        task = self.get_task(tid)
        self.get_volunteer(volunteer_id)
        if volunteer_id in self.refused_by(tid):
            raise CoordinatorError(f"{volunteer_id} has already refused {tid}")
        proposal_id, assignment_id = None, None
        if task["status"] == "proposed":
            proposal = self.latest_proposal(tid)
            if volunteer_id not in json.loads(proposal["candidates"]):
                raise CoordinatorError(f"{volunteer_id} was not proposed for {tid}")
            stage, proposal_id, status_to = "proposal", proposal["id"], "proposed"
        elif task["status"] == "assigned" and volunteer_id in {a["volunteer_id"] for a in self.current_assignments(tid)}:
            a = next(a for a in self.current_assignments(tid) if a["volunteer_id"] == volunteer_id)
            stage, proposal_id, assignment_id, status_to = "assignment", a["proposal_id"], a["id"], "open"
        else:
            raise CoordinatorError(
                f"{volunteer_id} cannot refuse {tid} now: only a proposed candidate, or the assigned"
                " volunteer before starting, can refuse; a started task closes as done or not done")
        members = self.current_assignments(tid) if stage == "assignment" else []
        with self.conn if transaction else nullcontext():
            if stage == "assignment":
                self._settle_fuel(tid, actor, 0)
                self._move(tid, "assigned", "open", volunteer_id=task['assigned_volunteer_id'], clear_volunteer=True)
                for member in members:
                    if member['volunteer_id'] != volunteer_id:
                        self.conn.execute("INSERT INTO refusals(task_id,volunteer_id,stage,proposal_id,assignment_id,reason,recorded_by,recorded_at) VALUES (?,?,'assignment',?,?,?,?,?)",
                                          (tid, member['volunteer_id'], proposal_id, member['id'], 'pair partner declined', actor, self._now()))
            self.conn.execute(
                "INSERT INTO refusals (task_id, volunteer_id, stage, proposal_id, assignment_id,"
                " reason, recorded_by, recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (tid, volunteer_id, stage, proposal_id, assignment_id, reason, actor, self._now()))
            self._event(actor, "task.refused", "task", tid, {
                "volunteer_id": volunteer_id, "stage": stage, "proposal_id": proposal_id,
                "assignment_id": assignment_id, "reason": reason,
                "status_from": task["status"], "status_to": status_to})

    def withdraw(self, tid: str, actor: str, reason: str) -> None:
        """Withdraw a task nobody was assigned to, e.g. a round whose time block passed
        unassigned. Final: its people go back to planning in a new round (ticket 15)."""
        actor = _required_text(actor, "staff name")
        reason = _required_text(reason, "reason for withdrawing")
        task = self.get_task(tid)
        self._require_status(task, "open", "proposed", doing="withdraw the task")
        with self.conn:
            self._move(tid, task["status"], "withdrawn", volunteer_id=None)
            self._event(actor, "task.withdrawn", "task", tid, {
                "reason": reason, "status_from": task["status"], "status_to": "withdrawn",
                "addresses": [a["id"] for a in self.addresses(tid)]})

    def refused_by(self, tid: str) -> set:
        return {r[0] for r in self.conn.execute(
            "SELECT volunteer_id FROM refusals WHERE task_id = ?", (tid,))}

    def reliability(self, vid: str) -> dict:
        """spec §4.3: done ÷ assigned, closed tasks only. Refusals and tasks
        still assigned or in progress are not counted. None until the first
        task closes."""
        done, closed = self.conn.execute(
            "SELECT COALESCE(SUM(outcome = 'done'), 0), COUNT(*) FROM task_outcomes"
            " WHERE volunteer_id = ?", (vid,)).fetchone()
        refusals = self.conn.execute(
            "SELECT COUNT(*) FROM refusals WHERE volunteer_id = ?", (vid,)).fetchone()[0]
        return {"done": done, "closed": closed, "refusals": refusals,
                "reliability": round(done / closed, 3) if closed else None}

    def outcomes(self, tid: str) -> List[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM task_outcomes WHERE task_id = ? ORDER BY id", (tid,)).fetchall()

    def _times_not_done(self, tid: str) -> int:
        return self.conn.execute(
            "SELECT COUNT(*) FROM task_outcomes o WHERE task_id = ? AND outcome = 'not_done' "
            "AND NOT EXISTS (SELECT 1 FROM assignment_pairs p WHERE p.partner_id=o.assignment_id)",
            (tid,)).fetchone()[0]

    def queue(self) -> List[dict]:
        """Waiting tasks in explained deadline/severity/age order (ticket 06)."""
        now = self.clock()
        out = []
        for t in self.conn.execute(
                "SELECT * FROM task_instances WHERE status IN ('open', 'proposed')"
                " ORDER BY created_at, id"):
            last = self.conn.execute(
                "SELECT reason, closed_at FROM task_outcomes WHERE task_id = ?"
                " AND outcome = 'not_done' ORDER BY id DESC LIMIT 1", (t["id"],)).fetchone()
            age = now - datetime.fromisoformat(t["created_at"])
            out.append({
                "task": t, "queued_since": t["created_at"],
                "age_minutes": max(0, int(age.total_seconds() // 60)),
                "times_not_done": self._times_not_done(t["id"]),
                "last_not_done_reason": last["reason"] if last else None,
                "last_not_done_at": last["closed_at"] if last else None,
                "priority": priority(t, now)[1],
            })
        return sorted(out, key=lambda q: priority(q["task"], now)[0])

    # -- audit -----------------------------------------------------------
    def audit_log(self, entity_id: Optional[str] = None) -> List[dict]:
        sql = "SELECT * FROM events"
        args: tuple = ()
        if entity_id:
            sql += " WHERE entity_id = ?"
            args = (entity_id,)
        rows = self.conn.execute(sql + " ORDER BY seq", args).fetchall()
        return [dict(r, payload=json.loads(r["payload"])) for r in rows]


def init_point(path: str, point_id: str, point_name: str, *, hq=False) -> None:
    point_id = _required_text(point_id, "point id")
    conn = db.connect(path)
    try:
        existing_role = db.get_meta(conn, 'role') if db.is_initialized(conn) else None
        if hq and db.is_initialized(conn) and existing_role != 'hq':
            raise CoordinatorError('Create a separate fresh store for read-only HQ.')
        db.init_schema(conn, point_id, _required_text(point_name, "point name"))
        if hq:
            with conn:
                conn.execute("INSERT OR IGNORE INTO meta VALUES ('role','hq')")
    finally:
        conn.close()
