from coordinator import db
"""Ticket 04: boundary checks and real service/WSGI/offline entry points."""
from datetime import datetime, timedelta
import sqlite3
import unittest

from coordinator.catalog import CATALOG
from coordinator.fatigue import CheckIn, Rest, estimated_energy, limit_violations, work_from
from coordinator.service import Coordinator, CoordinatorError
from coordinator.web import make_app
from tests.helpers import PointTestCase
from tests import test_web


def dt(value):
    return datetime.fromisoformat('2026-12-' + value)


def work(id, start, end, type='SEN-4'):
    return work_from(id, CATALOG[type], dt(start), dt(end))


class LimitTest(unittest.TestCase):
    def reasons(self, candidate, others=(), rests=(), checkins=(), tolerance=4):
        return '; '.join(limit_violations(candidate, CATALOG[candidate.type_id],
                                        others, rests, checkins, tolerance))

    def test_cold_shift_boundary_and_personal_tolerance(self):
        self.assertEqual(self.reasons(work('c', '06T08:00', '06T12:00')), '')
        self.assertIn('cold per shift', self.reasons(work('c', '06T08:00', '06T12:01')))
        self.assertIn('self-declared', self.reasons(work('c', '06T08:00', '06T10:01'), tolerance=2))

    def test_warm_rest_duration_meal_and_unrecorded_overnight_gap(self):
        past = [work('a', '06T04:00', '06T08:00')]
        candidate = work('b', '06T09:00', '06T10:00')
        for rest in ([], [Rest(dt('06T08:00'), dt('06T08:59'), True)],
                     [Rest(dt('06T08:00'), dt('06T09:00'), False)]):
            self.assertIn('rest:', self.reasons(candidate, past, rest))
        self.assertEqual(self.reasons(candidate, past, [Rest(dt('06T08:00'), dt('06T09:00'), True)]), '')
        self.assertIn('rest:', self.reasons(work('b', '07T08:00', '07T09:00'), past))

    def test_daily_cold_limit_across_warm_rests(self):
        past = [work('a', '06T00:00', '06T04:00'), work('b', '06T05:00', '06T09:00')]
        rests = [Rest(dt('06T04:00'), dt('06T05:00'), True), Rest(dt('06T09:00'), dt('06T10:00'), True)]
        self.assertEqual(self.reasons(past[-1], past[:1], rests), '')
        self.assertIn('cold per day', self.reasons(work('c', '06T10:00', '06T10:01'), past, rests))

    def test_rolling_work_cap_crosses_midnight_and_counts_future_assignments(self):
        past = [work('a', '05T20:00', '06T04:00', 'INFO-2')]
        self.assertEqual(self.reasons(work('b', '06T04:00', '06T06:00', 'INFO-2'), past), '')
        self.assertIn('hours:', self.reasons(work('b', '06T04:00', '06T06:01', 'INFO-2'), past))
        self.assertIn('hours:', self.reasons(work('b', '05T19:00', '05T22:01', 'INFO-2'),
                                            [work('a', '06T00:00', '06T08:00', 'INFO-2')]))

    def test_rest_day_and_midnight_work(self):
        past = [work(str(d), f'{d:02}T10:00', f'{d:02}T11:00', 'INFO-2') for d in (3, 4, 5)]
        self.assertIn('rest day:', self.reasons(work('c', '06T10:00', '06T11:00', 'INFO-2'), past))
        self.assertEqual(self.reasons(work('c', '07T10:00', '07T11:00', 'INFO-2'), past), '')
        self.assertIn('rest day:', self.reasons(work('c', '05T23:00', '06T01:00', 'INFO-2'), past[:2]))

    def test_two_heavy_tasks_require_light_or_rest(self):
        past = [work('a', '06T08:00', '06T09:00', 'WAT-1'), work('b', '06T09:00', '06T10:00', 'WAT-1')]
        for type in ('WAT-1', 'WAT-2'):
            self.assertIn('heavy in a row', self.reasons(work('c', '06T10:00', '06T11:00', type), past))
        self.assertEqual(self.reasons(work('c', '06T10:00', '06T11:00', 'SEN-4'), past), '')
        self.assertEqual(self.reasons(work('c', '06T11:00', '06T12:00', 'WAT-1'), past,
                                     [Rest(dt('06T10:00'), dt('06T11:00'), True)]), '')

    def test_energy_boundaries_decay_and_reset(self):
        for energy in (1, 2):
            self.assertIn('energy:', self.reasons(work('c', '06T10:00', '06T11:00', 'WAT-1'),
                                                 checkins=[CheckIn(dt('06T08:00'), energy)]))
        ci = [CheckIn(dt('06T08:00'), 5)]
        past = [work('a', '06T08:00', '06T10:01', 'WAT-1')]
        self.assertEqual(estimated_energy(ci, past, dt('06T10:01'))[0], 1)
        self.assertIn('only rest or a seated task', self.reasons(work('c', '06T11:00', '06T12:00'), past, checkins=ci))
        self.assertEqual(self.reasons(work('c', '06T11:00', '06T12:00', 'INFO-2'), past, checkins=ci), '')
        self.assertEqual(estimated_energy(ci + [CheckIn(dt('06T11:00'), 4)], past, dt('06T12:00'))[0], 4)
        self.assertEqual(estimated_energy([CheckIn(dt('06T08:00'), 5), CheckIn(dt('06T08:00'), 2)], [], dt('06T09:00'))[0], 2)

    def test_earlier_task_cannot_exhaust_reserved_heavy_assignment(self):
        later = work('reserved', '06T12:00', '06T13:00', 'WAT-1')
        candidate = work('c', '06T08:00', '06T10:01', 'FOOD-1')
        self.assertIn('before reserved task', self.reasons(candidate, [later],
                      checkins=[CheckIn(dt('06T08:00'), 4)]))


class SafetyServiceTest(PointTestCase):
    def setUp(self):
        super().setUp()
        self.now = dt('06T08:00')
        self.c.clock = lambda: self.now
        self.vid = self.volunteer(own_resources={"torch": True})

    def task(self, type='INFO-2', start='06T08:00', end='06T10:00'):
        return self.c.create_task('staff', type, starts_at=dt(start), ends_at=dt(end),
                                  street='Lipowa', building='1', stairwell='A', site='Aid point',
                                  description='Sort donated blankets' if type == 'OTHER' else '')

    def assign(self, tid):
        self.c.propose(tid, 'staff')
        self.c.accept(tid, self.vid, 'lead')

    def test_cap_never_proposed_and_high_self_report_cannot_override_it(self):
        self.c.check_in(self.vid, 'staff', 5)
        tid = self.task('SEN-4', end='06T12:01')
        self.c.propose(tid, 'staff')
        self.assertEqual(self.c.latest_proposal(tid)['candidates'], '[]')
        self.assertIn('cold per shift', str(self.c.check_eligibility(tid).excluded))

    def test_energy_rechecked_on_acceptance_start_and_manual_assignment(self):
        self.volunteer(own_resources={"torch": True})  # eligible WAT-1 partner
        tid = self.task('WAT-1')
        self.c.propose(tid, 'staff')
        self.c.check_in(self.vid, 'staff', 2)
        with self.assertRaisesRegex(CoordinatorError, 'energy'):
            self.c.accept(tid, self.vid, 'lead')
        self.c.check_in(self.vid, 'staff', 5)
        self.c.accept(tid, self.vid, 'lead')
        self.c.check_in(self.vid, 'staff', 1)
        with self.assertRaisesRegex(CoordinatorError, 'energy'):
            self.c.start(tid, 'staff')
        other = self.task('OTHER', start='06T11:00', end='06T12:00')
        with self.assertRaisesRegex(CoordinatorError, 'energy'):
            self.c.assign_by_hand(other, self.vid, 'lead')

    def test_actual_return_hours_rest_validation_and_audit(self):
        self.volunteer(own_resources={'torch': True}, availability=['08:00-12:00'])
        tid = self.task('SEN-4', end='06T12:00')
        self.assign(tid)
        self.c.start(tid, 'staff')
        self.now = dt('06T12:00')
        self.c.complete(tid, 'staff')
        self.assertEqual(self.c.fatigue_status(self.vid)['hours_in_cold_today'], 4)
        self.now = dt('06T13:00')
        next_task = self.task('SEN-4', '06T13:00', '06T14:00')
        self.c.check_in(self.vid, 'staff', 5)
        self.assertIn('rest:', str(self.c.check_eligibility(next_task).excluded))
        with self.assertRaisesRegex(CoordinatorError, 'working'):
            self.c.record_rest(self.vid, 'staff', started_at=dt('06T11:00'), ended_at=dt('06T12:00'), site='Heating point', hot_meal=True)
        self.c.record_rest(self.vid, 'staff', started_at=dt('06T12:00'), ended_at=dt('06T13:00'), site='Heating point', hot_meal=True)
        self.assertEqual([v.id for v in self.c.check_eligibility(next_task).eligible], [self.vid])
        self.assertIn('volunteer.rested', [e['type'] for e in self.c.audit_log()])
        for table in ('checkins', 'rests', 'checkouts'):
            with self.assertRaises(sqlite3.IntegrityError):
                self.c.conn.execute(f'DELETE FROM {table}')

    def test_actual_checkout_window_cannot_bypass_limits(self):
        self.volunteer(own_resources={'torch': True})
        tid = self.task('WAT-1', start='06T10:00', end='06T12:00')
        self.assign(tid)
        with self.assertRaisesRegex(CoordinatorError, 'cold per shift'):
            self.c.start(tid, 'staff', expected_return=dt('06T13:00'))
        self.assertEqual(self.c.get_task(tid)['status'], 'assigned')
        self.assertIsNone(self.c.checkout(tid))

    def test_overdue_exact_threshold_escalation_once_and_return(self):
        tid = self.task()
        self.assign(tid)
        self.c.start(tid, 'staff', dt('06T10:00'))
        self.now = dt('06T10:29')
        self.assertEqual(self.c.check_overdue(), [])
        self.now = dt('06T10:30')
        self.assertEqual([a['level'] for a in self.c.check_overdue()], ['point_lead'])
        self.assertEqual(self.c.check_overdue(), [])
        self.now = dt('06T10:59')
        self.assertEqual(self.c.check_overdue(), [])
        self.now = dt('06T11:00')
        self.assertEqual([a['level'] for a in self.c.check_overdue()], ['emergency_services'])
        self.assertEqual(len(self.c.active_alerts()), 2)
        self.c.complete(tid, 'staff')
        self.assertEqual(self.c.active_alerts(), [])
        self.assertEqual(self.c.check_overdue(), [])
        self.assertEqual(len([e for e in self.c.audit_log() if e['type'] == 'alert.overdue']), 2)
        with self.assertRaises(sqlite3.IntegrityError):
            self.c.conn.execute('DELETE FROM alerts')

    def test_return_before_threshold_prevents_alerts(self):
        tid = self.task()
        self.assign(tid)
        self.c.start(tid, 'staff')
        self.now = dt('06T10:29')
        self.c.complete(tid, 'staff')
        self.now = dt('06T12:00')
        self.assertEqual(self.c.check_overdue(), [])

    def test_retry_keeps_previous_attempt_in_work_totals(self):
        self.volunteer(own_resources={'torch': True})
        tid = self.task('SEN-4')
        self.assign(tid)
        self.c.start(tid, 'staff')
        self.now = dt('06T10:00')
        self.c.mark_not_done(tid, 'staff', 'No answer')
        self.assertEqual(len(self.c.work(self.vid, exclude_pending_task=tid)), 1)
        self.assertEqual(self.c.fatigue_status(self.vid)['hours_worked_24h'], 2)

    def test_schema_upgrade_preserves_existing_volunteers(self):
        for table in ('alerts', 'checkouts', 'rests', 'checkins'):
            self.c.conn.execute(f'DROP TABLE {table}')
        self.c.conn.execute('PRAGMA user_version = 3')
        self.c.conn.commit()
        upgraded = Coordinator.open(self.db_path, clock=lambda: self.now)
        try:
            self.assertEqual(upgraded.get_volunteer(self.vid).id, self.vid)
            self.assertEqual(upgraded.conn.execute('PRAGMA user_version').fetchone()[0], db.SCHEMA_VERSION)
            upgraded.check_in(self.vid, 'staff', 3)
        finally:
            upgraded.conn.close()

    def test_server_polls_overdue_without_a_browser_request(self):
        from unittest.mock import patch, MagicMock
        from coordinator.web import serve
        tid = self.task()
        self.assign(tid)
        self.c.start(tid, 'staff')
        self.now = dt('06T11:00')
        server = MagicMock()
        server.__enter__.return_value = server
        server.handle_request.side_effect = KeyboardInterrupt
        monitor = Coordinator.open(self.db_path, clock=lambda: self.now)
        with patch('wsgiref.simple_server.make_server', return_value=server), \
                patch('coordinator.web.Coordinator.open', return_value=monitor), patch('builtins.print'):
            with self.assertRaises(KeyboardInterrupt):
                serve(self.db_path)
        self.assertEqual(len(self.c.active_alerts()), 2)
        self.assertEqual(server.timeout, 1)

    def test_web_checkin_rest_checkout_and_alerts(self):
        self.app = make_app(self.db_path, clock=lambda: self.now)
        request = lambda *args: test_web.WebFlowTest.request(self, *args)
        status, _, _ = request('POST', f'/volunteers/{self.vid}/check-in', {'actor': 'staff', 'energy': '2'})
        self.assertTrue(status.startswith('303'))
        tid = self.task('WAT-1')
        request('POST', f'/tasks/{tid}/propose', {'actor': 'staff'})
        self.assertIn('energy', request('GET', f'/tasks/{tid}')[2])
        status, _, _ = request('POST', f'/volunteers/{self.vid}/check-in', {'actor': 'staff', 'energy': '9'})
        self.assertTrue(status.startswith('400'))
        tid = self.task()
        self.assign(tid)
        status, _, _ = request('POST', f'/tasks/{tid}/start', {'actor': 'staff', 'expected_return': '2026-12-06T10:00'})
        self.assertTrue(status.startswith('303'))
        self.now = dt('06T10:30')
        html = request('GET', '/volunteers')[2]
        self.assertIn('point lead', html)
        self.assertIn('Staff must relay', html)
        self.now = dt('06T11:00')
        self.assertIn('emergency services', request('GET', '/tasks')[2])
        request('POST', f'/tasks/{tid}/done', {'actor': 'staff'})
        self.now = dt('06T12:00')
        status, _, _ = request('POST', f'/volunteers/{self.vid}/rest', {'actor': 'staff', 'started_at': '2026-12-06T11:00', 'ended_at': '2026-12-06T12:00', 'site': 'Heating point', 'hot_meal': 'yes'})
        self.assertTrue(status.startswith('303'))
        self.assertNotIn('Overdue:', request('GET', '/volunteers')[2])


if __name__ == '__main__':
    unittest.main()
