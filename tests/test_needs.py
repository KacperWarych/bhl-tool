"""Ticket 07: registry priority, minimal volunteer output and emergency routing."""
from datetime import datetime, timedelta
import json
import sqlite3

from coordinator import db
from coordinator.needs import priority_score
from coordinator.service import Coordinator, CoordinatorError
from coordinator.web import make_app
from tests.helpers import PointTestCase
from tests import test_web


class NeedsTest(PointTestCase):
    def setUp(self):
        super().setUp()
        self.now = datetime(2026, 12, 6, 10)
        self.c.clock = lambda: self.now

    def need(self, **overrides):
        fields = dict(name='Synthetic Person <A>', address='Synthetic 12 / 3', category='welfare_check',
                      health='dependent', age=82, floor=8, living_alone=True,
                      last_checked_at='2026-12-06T09:00')
        fields.update(overrides)
        return self.c.register_need('intake-staff', **fields)

    def round(self):
        return self.c.create_task('staff', 'SEN-1', starts_at='2026-12-06T10:00',
            ends_at='2026-12-06T11:00', street='Synthetic', building='12', stairwell='A')

    def assign(self, tid):
        a, b = self.volunteer(vetting='id_checked'), self.volunteer(vetting='id_checked')
        self.c.propose(tid, 'staff')
        self.c.accept(tid, a, 'lead')
        return a, b

    def test_priority_uses_all_four_fields_and_orders_registry(self):
        low = self.need(health='none', age=40, floor=0, living_alone=False)
        high = self.need()
        self.assertEqual(self.c.get_need(high)['priority'], 21)
        self.assertEqual(self.c.get_need(high)['priority_parts'],
                         dict(health=8, age=2, floor=8, living_alone=3))
        self.assertEqual([n['id'] for n in self.c.list_needs()], [high, low])
        for fields, expected in [(('none', 64, 0, False), 0), (('vulnerable', 65, 1, True), 9),
                                  (('dependent', 80, 80, False), 20)]:
            self.assertEqual(priority_score(*fields)[0], expected)
        self.assertEqual(self.c.audit_log(high)[0]['actor'], 'intake-staff')

    def test_invalid_input_and_diagnoses_are_not_accepted(self):
        for override in (dict(health='diabetes'), dict(category='diagnosis'), dict(age=-1),
                         dict(age=131), dict(floor=1.5), dict(living_alone='unknown'),
                         dict(last_checked_at='2026-12-07T10:00'),
                         dict(last_checked_at='2026-12-06T09:00+01:00')):
            with self.subTest(override=override), self.assertRaises(CoordinatorError):
                self.need(**override)
        with self.assertRaises(TypeError):
            self.need(diagnosis='private diagnosis')
        self.assertEqual(self.c.list_needs(), [])

    def test_exact_24h_not_overdue_then_watcher_catches_restart_once(self):
        nid = self.need(last_checked_at='2026-12-05T10:00')
        self.assertEqual(self.c.escalations(), [])
        self.now += timedelta(seconds=1)
        other = Coordinator.open(self.db_path, clock=lambda: self.now)
        self.addCleanup(other.conn.close)
        cases = other.escalations()
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0]['need_id'], nid)
        self.assertEqual(cases[0]['address'], 'Synthetic 12 / 3')
        self.assertEqual(cases[0]['actor'], 'coordinator:needs-watch')
        other.check_needs()
        self.c.check_needs()
        self.assertEqual(len(self.c.escalations()), 1)
        self.assertEqual(len([e for e in self.c.audit_log(nid) if e['type'] == 'need.escalated']), 1)

    def test_unknown_history_conservative_and_24h_rule_only_sen1(self):
        unknown = self.need(last_checked_at=None)
        self.need(check_type='SEN-2', last_checked_at='2026-12-01T10:00')
        self.assertEqual([e['need_id'] for e in self.c.escalations()], [unknown])

    def test_checked_visit_refreshes_timer_but_unsafe_status_needs_human_clearance(self):
        nid = self.need()
        for result in ('no_answer', 'person_unwell', 'beyond_competence'):
            self.c.record_visit(nid, 'visit-staff', result)
        self.assertEqual(len(self.c.escalations()), 3)
        self.c.record_visit(nid, 'visit-staff', 'checked')
        self.assertEqual(self.c.get_need(nid)['last_checked_at'], '2026-12-06T10:00:00')
        self.assertEqual(len(self.c.escalations()), 3)
        for e in self.c.escalations():
            with self.assertRaises(CoordinatorError):
                self.c.resolve_escalation(e['id'], '', 'handled')
            with self.assertRaises(CoordinatorError):
                self.c.resolve_escalation(e['id'], 'lead', '')
            self.c.resolve_escalation(e['id'], 'lead', 'Services confirmed safe follow-up by radio')
        self.assertEqual(self.c.escalations(), [])
        self.assertEqual(self.c.conn.execute('SELECT COUNT(*) FROM task_instances').fetchone()[0], 0)
        self.now += timedelta(hours=24)
        self.assertEqual(self.c.escalations(), [])
        self.now += timedelta(seconds=1)
        self.assertEqual(len(self.c.escalations()), 1)

    def test_linked_round_uses_priority_and_done_updates_check_history(self):
        nid, tid = self.need(), self.round()
        aid = self.c.link_need(tid, nid, 'staff')
        self.assertEqual(self.c.addresses(tid)[0]['priority'], 21)
        self.assign(tid)
        self.c.start(tid, 'staff')
        self.now += timedelta(minutes=30)
        self.c.confirm_address(tid, aid, 'staff')
        self.c.complete(tid, 'staff')
        self.assertEqual(self.c.get_need(nid)['last_checked_at'], '2026-12-06T10:30:00')
        self.assertEqual(self.c.conn.execute('SELECT COUNT(*) FROM need_visits').fetchone()[0], 1)

    def test_unsafe_address_cannot_be_silently_completed_or_reassigned(self):
        nid, tid = self.need(), self.round()
        aid = self.c.link_need(tid, nid, 'staff')
        self.assign(tid)
        self.c.start(tid, 'staff')
        self.c.confirm_address(tid, aid, 'staff', 'person_unwell')
        with self.assertRaises(CoordinatorError):
            self.c.complete(tid, 'staff')
        self.c.mark_not_done(tid, 'staff', 'person unwell')
        self.c.propose(tid, 'staff')
        self.assertEqual(json.loads(self.c.latest_proposal(tid)['candidates']), [])
        with self.assertRaises(CoordinatorError):
            self.c.link_need(self.round(), nid, 'staff')
        self.assertTrue(all('emergency services' in str(r) for r in self.c.check_eligibility(tid).excluded.values()))

    def test_stale_proposal_and_accepted_task_cannot_cross_24h_boundary(self):
        nid, tid = self.need(last_checked_at='2026-12-05T10:00'), self.round()
        self.c.link_need(tid, nid, 'staff')
        a, b = self.assign(tid)
        self.now += timedelta(seconds=1)
        with self.assertRaisesRegex(CoordinatorError, 'emergency services'):
            self.c.start(tid, 'staff')
        self.assertEqual(self.c.get_task(tid)['status'], 'assigned')
        self.assertEqual(self.c.conn.execute('SELECT COUNT(*) FROM checkouts').fetchone()[0], 0)

    def test_stale_proposal_rechecks_emergency_at_human_acceptance(self):
        nid, tid = self.need(last_checked_at='2026-12-05T10:00'), self.round()
        self.c.link_need(tid, nid, 'staff')
        a, b = self.volunteer(vetting='id_checked'), self.volunteer(vetting='id_checked')
        self.c.propose(tid, 'staff')
        self.now += timedelta(seconds=1)
        with self.assertRaises(CoordinatorError):
            self.c.accept(tid, a, 'lead')
        self.assertEqual(self.c.conn.execute('SELECT COUNT(*) FROM assignments').fetchone()[0], 0)

    def test_safety_recheck_cannot_commit_a_failed_assignment(self):
        nid, tid = self.need(), self.round()
        self.c.link_need(tid, nid, 'staff')
        a, b = self.volunteer(vetting='id_checked'), self.volunteer(vetting='id_checked')
        self.c.propose(tid, 'staff')
        self.c.conn.execute("CREATE TRIGGER reject_assignment BEFORE INSERT ON assignments "
                            "BEGIN SELECT RAISE(ABORT, 'synthetic write failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.c.accept(tid, a, 'lead')
        self.assertEqual(self.c.get_task(tid)['status'], 'proposed')
        self.assertIsNone(self.c.get_task(tid)['assigned_volunteer_id'])
        self.assertEqual(self.c.conn.execute('SELECT COUNT(*) FROM assignments').fetchone()[0], 0)

    def test_old_route_addresses_also_escalate_after_24h(self):
        tid = self.round()
        aid = self.c.add_address(tid, 'staff', 'Synthetic old route', 1, '2026-12-05T09:59')
        case = self.c.escalations()[0]
        self.assertEqual(case['address_id'], aid)
        self.assertEqual(case['task_id'], tid)

    def test_task_outcomes_route_unsafe_reasons_in_english_and_polish(self):
        for reason in ('no answer at the door', 'person unwell', 'beyond competence', 'brak odpowiedzi', 'źle się czuje'):
            tid = self.point_task()
            a = self.volunteer()
            self.c.propose(tid, 'staff')
            self.c.accept(tid, a, 'lead')
            self.c.start(tid, 'staff')
            self.c.mark_not_done(tid, 'staff', reason)
            self.assertTrue(any(e['task_id'] == tid for e in self.c.escalations()))
            self.assertEqual(self.c.get_task(tid)['status'], 'open')

    def test_visit_and_escalation_are_atomic_and_immutable(self):
        nid = self.need()
        self.c.conn.execute("CREATE TRIGGER reject_escalation BEFORE INSERT ON needs_escalations "
                            "BEGIN SELECT RAISE(ABORT, 'synthetic disk failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.c.record_visit(nid, 'staff', 'no_answer')
        self.assertEqual(self.c.conn.execute('SELECT COUNT(*) FROM need_visits').fetchone()[0], 0)
        self.assertEqual(len(self.c.audit_log(nid)), 1)
        self.c.conn.execute('DROP TRIGGER reject_escalation')
        self.c.record_visit(nid, 'staff', 'no_answer')
        self.c.resolve_escalation(self.c.escalations()[0]['id'], 'lead', 'Services confirmed safe')
        for table in ('needs', 'need_visits', 'needs_escalations', 'escalation_resolutions'):
            for sql in (f'DELETE FROM {table}', f'UPDATE {table} SET rowid=rowid'):
                with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError):
                    self.c.conn.execute(sql)

    def test_v6_file_upgrades_without_losing_existing_routes_or_events(self):
        tid = self.round()
        aid = self.c.add_address(tid, 'staff', 'Old synthetic address', 7)
        before = self.c.audit_log()
        self.c.conn.execute('ALTER TABLE round_addresses DROP COLUMN need_id')
        self.c.conn.execute('PRAGMA user_version=6')
        self.c.conn.commit()
        other = Coordinator.open(self.db_path, clock=lambda: self.now)
        self.addCleanup(other.conn.close)
        self.assertEqual(other.conn.execute('PRAGMA user_version').fetchone()[0], db.SCHEMA_VERSION)
        self.assertEqual(other.addresses(tid)[0]['id'], aid)
        self.assertIsNone(other.addresses(tid)[0]['need_id'])
        self.assertEqual(other.audit_log(), before)


class NeedsWebTest(PointTestCase):
    request = test_web.WebFlowTest.request
    need = NeedsTest.need
    round = NeedsTest.round

    def setUp(self):
        super().setUp()
        self.now = datetime(2026, 12, 6, 10)
        self.c.clock = lambda: self.now

    def test_registry_visit_relay_and_minimal_volunteer_sheet(self):
        self.app = make_app(self.db_path, clock=lambda: self.now)
        status, _, _ = self.request('POST', '/needs', dict(actor='staff', name='Synthetic <Person>',
            address='Synthetic 12', category='welfare_check', health='dependent', age='82', floor='8',
            living_alone='yes', last_checked_at='2026-12-06T09:00', check_type='SEN-1', diagnosis='ignored secret'))
        self.assertTrue(status.startswith('303'), status)
        nid = self.c.list_needs()[0]['id']
        tid = self.round()
        self.assertTrue(self.request('POST', f'/needs/{nid}/link', dict(actor='staff', task_id=tid))[0].startswith('303'))
        for url in ('/volunteer-needs', f'/tasks/{tid}/route'):
            html = self.request('GET', url)[2]
            self.assertIn('Synthetic &lt;Person&gt;', html)
            self.assertIn('welfare_check', html)
            for secret in ('dependent', '82', 'living_alone', 'priority', 'ignored secret', '/audit', '/needs'):
                self.assertNotIn(secret, html)
        self.assertEqual(set(self.c.volunteer_needs()[0]), {'address', 'name', 'category'})
        for result in ('no_answer', 'person_unwell', 'beyond_competence'):
            self.assertTrue(self.request('POST', f'/needs/{nid}/visit', dict(actor='staff', result=result))[0].startswith('303'))
        html = self.request('GET', '/queue')[2]
        self.assertIn('Emergency services relay queue', html)
        self.assertIn('Synthetic 12', html)
        self.assertIn('Staff must relay', html)
        self.assertEqual(len(self.c.escalations()), 3)

    def test_web_request_watcher_raises_without_manual_escalation_check(self):
        self.app = make_app(self.db_path, clock=lambda: self.now)
        nid = self.need(last_checked_at='2026-12-05T10:00')
        self.now += timedelta(minutes=1)
        self.assertTrue(self.request('GET', '/tasks')[0].startswith('200'))
        self.assertEqual(self.c.conn.execute('SELECT need_id FROM needs_escalations').fetchone()[0], nid)
