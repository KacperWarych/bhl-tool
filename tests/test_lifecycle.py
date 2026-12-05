"""Ticket 02: task lifecycle, confirmations, requeue, reliability and refusals."""
import json
import sqlite3
from datetime import timedelta

from coordinator import db
from coordinator.service import Coordinator, CoordinatorError
from tests.helpers import FIXED_NOW, PointTestCase

# The status each event leaves the task in. Replaying the log must give the
# task's stored status after every step: no status change without an event.
def replay_status(events):
    status = None
    for e in events:
        p = e["payload"]
        if e["type"] == "task.created":
            status = "open"
        elif e["type"] == "task.proposed":
            status = "proposed" if p["candidates"] else "open"
        elif e["type"] == "task.assigned":
            status = "assigned"
        else:
            status = p.get("status_to", status)
    return status


class LifecycleCase(PointTestCase):
    def setUp(self):
        super().setUp()
        self.now = FIXED_NOW
        self.c.clock = lambda: self.now

    def assigned_task(self, vid=None, **kw):
        vid = vid or self.volunteer()
        tid = self.point_task(**kw)
        self.c.propose(tid, "staff-ewa")
        self.c.accept(tid, vid, "lead-jan")
        return tid, vid

    def status(self, tid):
        return self.c.get_task(tid)["status"]

    def event_count(self):
        return self.c.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]


class TransitionTest(LifecycleCase):
    def test_full_path_logs_every_transition(self):
        vid = self.volunteer()
        tid = self.point_task()
        seen = [self.status(tid)]
        steps = [lambda: self.c.propose(tid, "staff-ewa"),
                 lambda: self.c.accept(tid, vid, "lead-jan"),
                 lambda: self.c.start(tid, "staff-ewa"),
                 lambda: self.c.complete(tid, "staff-ewa")]
        for step in steps:
            before = self.event_count()
            step()
            self.assertEqual(self.event_count(), before + 1)  # one event per transition
            self.assertEqual(replay_status(self.c.audit_log(tid)), self.status(tid))
            seen.append(self.status(tid))
        self.assertEqual(seen, ["open", "proposed", "assigned", "in_progress", "done"])
        started, done = self.c.audit_log(tid)[-2:]
        self.assertEqual((started["type"], started["actor"], started["payload"]["volunteer_id"]),
                         ("task.started", "staff-ewa", vid))
        self.assertEqual((done["type"], done["payload"]["status_from"], done["payload"]["status_to"]),
                         ("task.done", "in_progress", "done"))

    def test_not_done_path_logs_close_and_requeue(self):
        tid, vid = self.assigned_task()
        self.c.start(tid, "staff-ewa")
        before = self.event_count()
        self.c.mark_not_done(tid, "staff-ewa", "no answer at the door")
        nd, escalation, rq = self.c.audit_log(tid)[-3:]
        self.assertEqual(escalation['type'], 'need.escalated')
        self.assertEqual(len(self.c.escalations()), 1)
        self.assertEqual(self.event_count(), before + 3)
        self.assertEqual((nd["type"], nd["payload"]["reason"], nd["payload"]["volunteer_id"]),
                         ("task.not_done", "no answer at the door", vid))
        self.assertEqual((rq["type"], rq["payload"]["status_from"], rq["payload"]["status_to"]),
                         ("task.requeued", "not_done", "open"))
        self.assertEqual(replay_status(self.c.audit_log(tid)), "open")

    def test_invalid_transitions_are_refused_and_change_nothing(self):
        vid = self.volunteer()
        tid = self.point_task()
        cases = {  # status -> actions that must fail there
            "open": [lambda: self.c.start(tid, "s"), lambda: self.c.complete(tid, "s"),
                     lambda: self.c.mark_not_done(tid, "s", "x")],
            "proposed": [lambda: self.c.start(tid, "s"), lambda: self.c.complete(tid, "s")],
            "assigned": [lambda: self.c.complete(tid, "s"), lambda: self.c.mark_not_done(tid, "s", "x"),
                         lambda: self.c.propose(tid, "s"), lambda: self.c.accept(tid, vid, "s")],
            "in_progress": [lambda: self.c.start(tid, "s"), lambda: self.c.refuse(tid, vid, "s"),
                            lambda: self.c.propose(tid, "s")],
            "done": [lambda: self.c.complete(tid, "s"), lambda: self.c.mark_not_done(tid, "s", "x"),
                     lambda: self.c.start(tid, "s"), lambda: self.c.propose(tid, "s"),
                     lambda: self.c.refuse(tid, vid, "s")],
        }
        advance = {"open": lambda: self.c.propose(tid, "staff-ewa"),
                   "proposed": lambda: self.c.accept(tid, vid, "lead-jan"),
                   "assigned": lambda: self.c.start(tid, "staff-ewa"),
                   "in_progress": lambda: self.c.complete(tid, "staff-ewa")}
        for state, actions in cases.items():
            self.assertEqual(self.status(tid), state)
            for i, action in enumerate(actions):
                before = self.event_count()
                with self.subTest(state=state, action=i), self.assertRaises(CoordinatorError):
                    action()
                self.assertEqual(self.status(tid), state)
                self.assertEqual(self.event_count(), before)
            if state in advance:
                advance[state]()

    def test_not_done_needs_a_reason_and_a_named_staff_member(self):
        tid, _ = self.assigned_task()
        self.c.start(tid, "staff-ewa")
        for actor, reason in (("staff-ewa", ""), ("staff-ewa", "   "), ("", "no answer")):
            with self.subTest(actor=actor, reason=reason), self.assertRaises(CoordinatorError):
                self.c.mark_not_done(tid, actor, reason)
        with self.assertRaises(CoordinatorError):
            self.c.complete(tid, "")
        self.assertEqual(self.status(tid), "in_progress")
        self.assertEqual(self.c.outcomes(tid), [])

    def test_database_rejects_invalid_status_changes(self):
        tid, _ = self.assigned_task()
        for bad in ("done", "not_done", "proposed", "bogus"):
            with self.subTest(to=bad), self.assertRaises(sqlite3.IntegrityError):
                self.c.conn.execute("UPDATE task_instances SET status = ? WHERE id = ?", (bad, tid))
        with self.assertRaises(sqlite3.IntegrityError):
            self.c.conn.execute(
                "INSERT INTO task_instances (id, type_id, status, starts_at, ends_at, created_at,"
                " created_by) VALUES ('x', 'INFO-2', 'done', 'a', 'b', 't', 's')")
        self.c.start(tid, "staff-ewa")
        self.c.complete(tid, "staff-ewa")
        for back in ("open", "in_progress", "assigned"):
            with self.subTest(frm="done", to=back), self.assertRaises(sqlite3.IntegrityError):
                self.c.conn.execute("UPDATE task_instances SET status = ? WHERE id = ?", (back, tid))

    def test_transition_table_matches_spec_path(self):
        allowed = set(db.TASK_TRANSITIONS)
        for edge in [("open", "proposed"), ("proposed", "assigned"), ("assigned", "in_progress"),
                     ("in_progress", "done"), ("in_progress", "not_done"), ("not_done", "open")]:
            self.assertIn(edge, allowed)
        self.assertFalse([e for e in allowed if e[0] == "done"], "done must be final")

    def test_started_task_blocks_overlapping_assignment(self):
        tid, vid = self.assigned_task()
        self.c.start(tid, "staff-ewa")
        overlap = self.point_task(starts_at="2026-12-06T11:00", ends_at="2026-12-06T13:00")
        self.assertIn(vid, self.c.check_eligibility(overlap).excluded)

    def test_stale_second_confirmation_changes_nothing(self):
        tid, _ = self.assigned_task()
        self.c.start(tid, "staff-ewa")
        other_tab = Coordinator.open(self.db_path, clock=lambda: FIXED_NOW)
        self.addCleanup(other_tab.conn.close)
        self.c.complete(tid, "staff-ewa")
        with self.assertRaises(CoordinatorError):
            other_tab.mark_not_done(tid, "lead-ola", "no answer")
        self.assertEqual([o["outcome"] for o in self.c.outcomes(tid)], ["done"])


class RequeueTest(LifecycleCase):
    def test_not_done_task_returns_to_queue_with_reason_and_original_age(self):
        old, vid = self.assigned_task()                    # created 09:30
        self.now += timedelta(minutes=30)
        newer = self.point_task(starts_at="2026-12-06T13:00", ends_at="2026-12-06T14:00")
        created_at = self.c.get_task(old)["created_at"]
        self.assertEqual([q["task"]["id"] for q in self.c.queue()], [newer])

        self.now += timedelta(minutes=30)
        self.c.start(old, "staff-ewa")
        self.now += timedelta(minutes=60)                  # 11:30
        self.c.mark_not_done(old, "staff-ewa", "no answer at the door")

        t = self.c.get_task(old)
        self.assertEqual((t["status"], t["assigned_volunteer_id"], t["created_at"]),
                         ("open", None, created_at))
        q = self.c.queue()
        self.assertEqual([x["task"]["id"] for x in q], [old, newer])  # keeps its place
        self.assertEqual(q[0]["queued_since"], created_at)
        self.assertEqual(q[0]["age_minutes"], 120)                    # from 09:30, not 11:30
        self.assertEqual((q[0]["times_not_done"], q[0]["last_not_done_reason"]),
                         (1, "no answer at the door"))
        self.assertEqual((q[1]["times_not_done"], q[1]["last_not_done_reason"]), (0, None))
        # Same instance: type and place unchanged, so whatever priority it had is kept.
        self.assertEqual(self.c.list_tasks()[0]["type_id"], "INFO-2")

    def test_requeued_task_can_be_proposed_and_closed_again(self):
        tid, first = self.assigned_task()
        second = self.volunteer(name="Second")
        self.c.start(tid, "staff-ewa")
        self.c.mark_not_done(tid, "staff-ewa", "volunteer returned sick")
        self.c.propose(tid, "staff-ewa")
        self.c.accept(tid, second, "lead-jan")
        self.c.start(tid, "staff-ewa")
        self.c.complete(tid, "staff-ewa")
        self.assertEqual([(o["volunteer_id"], o["outcome"]) for o in self.c.outcomes(tid)],
                         [(first, "not_done"), (second, "done")])
        self.assertEqual(self.c.queue(), [])
        self.assertEqual(replay_status(self.c.audit_log(tid)), "done")


class ReliabilityTest(LifecycleCase):
    def test_reliability_counts_closed_tasks_only(self):
        vid = self.volunteer()
        self.assertEqual(self.c.reliability(vid)["reliability"], None)
        a, _ = self.assigned_task(vid, starts_at="2026-12-06T10:00", ends_at="2026-12-06T11:00")
        self.c.start(a, "staff-ewa")
        self.assertEqual(self.c.reliability(vid)["reliability"], None)  # in progress: not closed
        self.c.complete(a, "staff-ewa")
        self.assertEqual(self.c.reliability(vid), {"done": 1, "closed": 1, "refusals": 0,
                                                   "reliability": 1.0})
        b, _ = self.assigned_task(vid, starts_at="2026-12-06T11:00", ends_at="2026-12-06T12:00")
        self.c.start(b, "staff-ewa")
        self.c.mark_not_done(b, "staff-ewa", "road blocked")
        self.assertEqual(self.c.reliability(vid)["reliability"], 0.5)
        self.assigned_task(vid, starts_at="2026-12-06T12:00", ends_at="2026-12-06T13:00")
        self.assertEqual(self.c.reliability(vid)["reliability"], 0.5)   # assigned, not closed

    def test_closing_event_records_updated_reliability(self):
        tid, vid = self.assigned_task()
        self.c.start(tid, "staff-ewa")
        self.c.mark_not_done(tid, "staff-ewa", "no answer")
        closed = [e for e in self.c.audit_log(tid) if e["type"] == "task.not_done"][0]
        self.assertEqual(closed["payload"]["reliability"],
                         {"done": 0, "closed": 1, "refusals": 0, "reliability": 0.0})


class RefusalTest(LifecycleCase):
    def setUp(self):
        super().setUp()
        self.vid = self.volunteer(name="Has history")
        done, _ = self.assigned_task(self.vid, starts_at="2026-12-06T08:00", ends_at="2026-12-06T09:00")
        self.c.start(done, "staff-ewa")
        self.c.complete(done, "staff-ewa")
        self.baseline = self.c.reliability(self.vid)["reliability"]

    def test_refusing_a_proposal_does_not_change_reliability(self):
        other = self.volunteer(name="Other")
        tid = self.point_task()
        self.c.propose(tid, "staff-ewa")
        self.c.refuse(tid, self.vid, "staff-ewa", "has to look after a neighbour")
        r = self.c.reliability(self.vid)
        self.assertEqual((r["reliability"], r["closed"], r["refusals"]), (self.baseline, 1, 1))
        self.assertEqual(self.status(tid), "proposed")
        self.assertEqual(self.c.outcomes(tid), [])
        e = self.c.audit_log(tid)[-1]
        self.assertEqual((e["type"], e["payload"]["stage"], e["payload"]["volunteer_id"]),
                         ("task.refused", "proposal", self.vid))
        # recorded separately, and the volunteer is not pushed onto the task again
        with self.assertRaises(CoordinatorError):
            self.c.accept(tid, self.vid, "lead-jan")
        self.assertIn("refused: declined this task", self.c.check_eligibility(tid).excluded[self.vid])
        with self.assertRaises(CoordinatorError):
            self.c.refuse(tid, self.vid, "staff-ewa")       # already recorded
        self.c.accept(tid, other, "lead-jan")

    def test_refusing_after_acceptance_requeues_without_penalty(self):
        tid, _ = self.assigned_task(self.vid)
        created_at = self.c.get_task(tid)["created_at"]
        self.c.refuse(tid, self.vid, "staff-ewa")
        t = self.c.get_task(tid)
        self.assertEqual((t["status"], t["assigned_volunteer_id"], t["created_at"]),
                         ("open", None, created_at))
        self.assertEqual(self.c.reliability(self.vid)["reliability"], self.baseline)
        self.assertEqual(self.c.outcomes(tid), [])
        q = [x for x in self.c.queue() if x["task"]["id"] == tid][0]
        self.assertEqual(q["times_not_done"], 0)           # a refusal is not a not-done result
        self.assertEqual(replay_status(self.c.audit_log(tid)), "open")

    def test_only_candidates_or_the_assignee_can_refuse(self):
        outsider = self.volunteer(name="Outsider", skills=["driver"])
        tid = self.point_task("FOOD-3")
        self.volunteer(name="Cook", skills=["kitchen"])
        self.c.propose(tid, "staff-ewa")
        with self.assertRaises(CoordinatorError):
            self.c.refuse(tid, outsider, "staff-ewa")
        with self.assertRaises(CoordinatorError):
            self.c.refuse(tid, "PT-V9999", "staff-ewa")
        self.assertEqual(self.c.refused_by(tid), set())


class StorageTest(LifecycleCase):
    def test_outcomes_and_refusals_are_append_only(self):
        tid, vid = self.assigned_task()
        self.c.start(tid, "staff-ewa")
        self.c.complete(tid, "staff-ewa")
        t2 = self.point_task(starts_at="2026-12-06T13:00", ends_at="2026-12-06T14:00")
        self.c.propose(t2, "staff-ewa")
        self.c.refuse(t2, vid, "staff-ewa")
        for sql in ("UPDATE task_outcomes SET outcome = 'not_done', reason = 'x'",
                    "DELETE FROM task_outcomes", "UPDATE refusals SET reason = 'x'",
                    "DELETE FROM refusals"):
            with self.subTest(sql), self.assertRaises(sqlite3.IntegrityError):
                self.c.conn.execute(sql)

    def test_assignment_closes_at_most_once(self):
        tid, _ = self.assigned_task()
        self.c.start(tid, "staff-ewa")
        self.c.complete(tid, "staff-ewa")
        a = self.c.conn.execute("SELECT * FROM task_outcomes").fetchone()
        with self.assertRaises(sqlite3.IntegrityError):
            self.c.conn.execute(
                "INSERT INTO task_outcomes (task_id, assignment_id, volunteer_id, outcome, reason,"
                " closed_by, closed_at) VALUES (?, ?, ?, 'not_done', 'x', 's', 't')",
                (tid, a["assignment_id"], a["volunteer_id"]))

    def test_version_1_point_file_is_upgraded_on_open(self):
        tid, vid = self.assigned_task()
        self.c.conn.close()
        conn = sqlite3.connect(self.db_path)
        conn.executescript("""
            DROP TRIGGER task_status_transition; DROP TRIGGER task_status_initial;
            DROP TABLE task_outcomes; DROP TABLE refusals; PRAGMA user_version = 1;""")
        conn.close()
        self.c = Coordinator.open(self.db_path, clock=lambda: FIXED_NOW)
        self.assertEqual(self.c.conn.execute("PRAGMA user_version").fetchone()[0], db.SCHEMA_VERSION)
        self.assertEqual(self.c.get_task(tid)["assigned_volunteer_id"], vid)  # data kept
        self.c.start(tid, "staff-ewa")
        self.c.complete(tid, "staff-ewa")
        self.assertEqual(self.c.reliability(vid)["reliability"], 1.0)
        with self.assertRaises(sqlite3.IntegrityError):
            self.c.conn.execute("UPDATE task_instances SET status = 'open' WHERE id = ?", (tid,))
