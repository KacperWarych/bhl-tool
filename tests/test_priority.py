"""Ticket 06: actual queue, reservation, scheduling and approval behavior."""
import json
from datetime import timedelta

from coordinator import db
from coordinator.service import Coordinator, CoordinatorError
from tests.helpers import FIXED_NOW, PointTestCase
from tests import test_web


class PriorityTest(PointTestCase):
    def setUp(self):
        super().setUp()
        self.now = FIXED_NOW
        self.c.clock = lambda: self.now

    def plan(self, tid):
        return json.loads(self.c.latest_proposal(tid)['ranking'])

    def test_queue_highest_severity_deadline_age_and_stable_id(self):
        s = self.point_task('LOG-4')
        w = self.point_task('FOOD-4')
        # ORD-3 serves both N8 and K15: highest is K, never the first problem.
        k = self.c.create_task('staff', 'ORD-3', starts_at='2026-12-06T10:00',
            ends_at='2026-12-06T11:00', street='Synthetic', building='1', stairwell='A')
        k2 = self.point_task('HEAT-1')
        future = self.point_task('FOOD-4', deadline='2026-12-06T13:00')
        urgent = self.point_task('FOOD-4', deadline='2026-12-06T10:30')
        rows = self.c.queue()
        self.assertEqual([q['task']['id'] for q in rows], [urgent, k, k2, future, w, s])
        self.assertTrue(rows[0]['priority']['urgent'])
        self.assertIn('severity K', rows[1]['priority']['reason'])
        self.assertEqual([dict(q['task']) for q in rows], [dict(q['task']) for q in self.c.queue()])
        self.now += timedelta(minutes=5)
        younger = self.point_task('HEAT-1')
        self.assertLess([q['task']['id'] for q in self.c.queue()].index(k2),
                        [q['task']['id'] for q in self.c.queue()].index(younger))

    def test_reserves_gate_proposal_manual_assignment_and_stale_acceptance(self):
        medic = self.volunteer(skills=['medical_nurse'], verified_skills=['medical_nurse'])
        driver = self.volunteer(skills=['driver'], own_resources={'car': True, 'fuel_litres': 5})
        ordinary = self.volunteer()
        tid = self.point_task('FOOD-4')
        result = self.c.check_eligibility(tid)
        self.assertEqual([v.id for v in result.eligible], [ordinary])
        for vid in (medic, driver):
            self.assertIn('reserve:', ';'.join(result.excluded[vid]))
        other = self.point_task('OTHER', description='Sort donated blankets')
        with self.assertRaises(CoordinatorError):
            self.c.assign_by_hand(other, medic, 'lead')
        # K releases both reserves even without a deadline.
        k = self.point_task('HEAT-1')
        self.assertTrue({medic, driver} <= {v.id for v in self.c.check_eligibility(k).eligible})
        due = self.point_task('FOOD-4', deadline='2026-12-06T13:00')
        self.c.propose(due, 'staff')
        self.c.accept(due, driver, 'lead')
        self.assertEqual(self.c.get_task(due)['status'], 'assigned')
        # A stale proposal cannot spend the last remaining reserve.
        second = self.volunteer(skills=['medical_nurse'], verified_skills=['medical_nurse'])
        self.c.propose(tid, 'staff')
        self.c.propose(k, 'staff')
        self.c.accept(k, medic, 'lead')
        with self.assertRaisesRegex(CoordinatorError, 'reserve'):
            self.c.accept(tid, second, 'lead')

    def test_unverified_medic_and_driver_without_fuel_are_not_reserves(self):
        a = self.volunteer(skills=['medical_nurse'])
        b = self.volunteer(skills=['driver'], own_resources={'car': True, 'fuel_litres': 0})
        tid = self.point_task('FOOD-4')
        self.assertEqual({v.id for v in self.c.check_eligibility(tid).eligible}, {a, b})

    def test_batch_preserves_nurses_for_sen2_and_pair_members_are_held(self):
        nurses = [self.volunteer(skills=['medical_nurse'], verified_skills=['medical_nurse'],
                                 vetting='id_checked') for _ in range(2)]
        general = [self.volunteer() for _ in range(2)]
        water = self.point_task('WAT-2')  # older, same K severity
        sen = self.c.create_task('staff', 'SEN-2', starts_at='2026-12-06T10:00',
            ends_at='2026-12-06T11:00', street='Synthetic', building='1', stairwell='A')
        self.c.run_batches()
        self.assertIn(self.plan(water)['batch']['members'][0], general)
        self.assertEqual(set(self.plan(sen)['batch']['members']), set(nurses))
        self.assertIn('scarce skill', ';'.join(self.c.check_eligibility(water).excluded[nurses[0]]))
        for tid in (water, sen):
            self.assertIsNone(self.c.get_task(tid)['assigned_volunteer_id'])
        self.c.accept(sen, nurses[0], 'lead')
        self.assertEqual({a['volunteer_id'] for a in self.c.current_assignments(sen)}, set(nurses))
        self.assertIn('lead', self.c.audit_log(sen)[-1]['actor'])

    def test_hourly_holds_no_double_booking_restart_and_boundary(self):
        first, second = self.volunteer(), self.volunteer()
        a, b = self.point_task(), self.point_task()
        self.assertEqual(len(self.c.run_batches()), 2)
        self.assertEqual(self.plan(a)['batch']['members'], [first])
        self.assertEqual(self.plan(b)['batch']['members'], [second])
        with self.assertRaises(CoordinatorError):
            self.c.accept(b, first, 'lead')
        self.assertEqual(self.c.run_batches(), [])
        self.c.conn.close()
        self.c = Coordinator.open(self.db_path, clock=lambda: self.now)
        self.assertEqual(self.c.run_batches(), [])
        new = self.point_task()
        self.assertEqual(self.c.run_batches(), [])
        self.assertIsNone(self.c.latest_proposal(new))
        self.now = self.now.replace(hour=10, minute=0)
        self.assertEqual(len(self.c.run_batches()), 3)
        self.assertEqual(self.plan(new)['batch']['members'], [])
        self.c.accept(a, first, 'lead')
        self.c.accept(b, second, 'lead')
        self.assertEqual(self.c.conn.execute('SELECT COUNT(*) FROM assignments').fetchone()[0], 2)

    def test_immediate_deadline_bypasses_batch_and_retries_when_facts_change(self):
        self.c.run_batches()
        normal = self.point_task()
        urgent = self.point_task('FOOD-4', deadline='2026-12-06T10:30')
        self.assertEqual(self.plan(urgent)['batch']['mode'], 'immediate')
        self.assertEqual(self.plan(urgent)['batch']['members'], [])
        self.assertEqual(self.c.run_batches(), [])
        v = self.volunteer()
        self.assertEqual(len(self.c.run_batches()), 1)
        self.assertEqual(self.plan(urgent)['batch']['members'], [v])
        self.assertIsNone(self.c.latest_proposal(normal))
        self.assertEqual(self.c.run_batches(), [])
        with self.assertRaises(CoordinatorError):
            self.c.accept(urgent, v, '')
        self.c.accept(urgent, v, 'lead')
        self.c.start(urgent, 'staff')
        original = dict(self.c.get_task(urgent))
        self.c.mark_not_done(urgent, 'staff', 'no supplies')
        self.assertEqual(len(self.c.run_batches()), 1)
        current = self.c.get_task(urgent)
        for field in ('deadline', 'created_at', 'starts_at', 'type_id'):
            self.assertEqual(original[field], current[field])

    def test_crossing_deadline_window_is_immediate_without_new_hour(self):
        v = self.volunteer()
        tid = self.point_task('FOOD-4', deadline='2026-12-06T10:45')
        self.c.run_batches()
        self.assertEqual(self.plan(tid)['batch']['mode'], 'hourly')
        self.now += timedelta(minutes=15)
        self.assertEqual(len(self.c.run_batches()), 1)
        self.assertEqual(self.plan(tid)['batch']['mode'], 'immediate')
        self.assertEqual(self.plan(tid)['batch']['members'], [v])

    def test_urgent_task_preempts_unaccepted_lower_priority_batch_hold(self):
        v = self.volunteer()
        low = self.point_task('HEAT-1')
        self.c.run_batches()
        self.assertEqual(self.plan(low)['batch']['members'], [v])
        urgent = self.point_task('FOOD-4', deadline='2026-12-06T10:15')
        self.assertEqual(self.plan(urgent)['batch']['members'], [v])
        with self.assertRaises(CoordinatorError):
            self.c.accept(low, v, 'lead')
        self.c.accept(urgent, v, 'lead')

    def test_batch_keeps_a_free_reserve_after_a_k_task_uses_one_medic(self):
        first = self.volunteer(skills=['medical_nurse'], verified_skills=['medical_nurse'])
        second = self.volunteer(skills=['medical_nurse'], verified_skills=['medical_nurse'])
        k = self.point_task('HEAT-1')
        low = self.point_task('FOOD-4')
        self.c.run_batches()
        self.assertEqual(self.plan(k)['batch']['members'], [first])
        self.assertEqual(self.plan(low)['batch']['members'], [])
        self.assertIn('reserve:', ';'.join(self.c.check_eligibility(low).excluded[second]))

    def test_existing_v5_database_gains_nullable_deadline_without_losing_data(self):
        tid = self.point_task()
        self.c.conn.execute('ALTER TABLE task_instances DROP COLUMN deadline')
        self.c.conn.execute('PRAGMA user_version=5')
        self.c.conn.commit()
        self.c.conn.close()
        self.c = Coordinator.open(self.db_path, clock=lambda: self.now)
        self.assertIsNone(self.c.get_task(tid)['deadline'])
        self.assertEqual(self.c.conn.execute('PRAGMA user_version').fetchone()[0], db.SCHEMA_VERSION)

    def test_reinitializing_an_existing_point_also_upgrades_its_columns(self):
        tid = self.point_task()
        self.c.conn.execute('ALTER TABLE task_instances DROP COLUMN deadline')
        self.c.conn.execute('PRAGMA user_version=5')
        self.c.conn.commit()
        db.init_schema(self.c.conn, 'PT', 'Test point')
        self.assertIsNone(self.c.get_task(tid)['deadline'])
        self.point_task('FOOD-4', deadline='2026-12-06T13:00')

    def test_invalid_deadline_rejected_before_task_is_saved(self):
        for deadline in ('tomorrow', '2026-12-06T10:00+01:00'):
            with self.subTest(deadline=deadline), self.assertRaises(CoordinatorError):
                self.point_task(deadline=deadline)
        self.assertEqual(self.c.list_tasks(), [])


class PriorityWebTest(PointTestCase):
    request = test_web.WebFlowTest.request

    def setUp(self):
        super().setUp()
        self.app = test_web.make_app(self.db_path, clock=lambda: FIXED_NOW)

    def test_deadline_form_queue_batch_and_human_acceptance(self):
        v = self.volunteer()
        status, headers, _ = self.request('POST', '/tasks', {
            'actor': 'staff', 'type_id': 'FOOD-4', 'starts_at': '2026-12-06T10:00',
            'ends_at': '2026-12-06T11:00', 'deadline': '2026-12-06T10:15'})
        self.assertTrue(status.startswith('303'))
        tid = headers['Location'].split('/')[-1]
        self.assertEqual(self.c.get_task(tid)['status'], 'proposed')
        _, _, html = self.request('GET', headers['Location'])
        self.assertIn('Batch recommendation (pending human approval)', html)
        self.assertIn('2026-12-06T10:15', html)
        _, _, html = self.request('GET', '/queue')
        self.assertIn('deadline within 1 h', html)
        status, _, _ = self.request('POST', '/batch')
        self.assertTrue(status.startswith('303'))
        self.assertIsNone(self.c.get_task(tid)['assigned_volunteer_id'])
        status, _, _ = self.request('POST', f'/tasks/{tid}/accept', {'actor': 'lead', 'volunteer_id': v})
        self.assertTrue(status.startswith('303'))
        self.assertEqual(self.c.get_task(tid)['assigned_volunteer_id'], v)
