"""Ticket 05: real service and in-process WSGI pair safety checks."""
import json
import sqlite3
from datetime import datetime

from coordinator import db
from coordinator.service import Coordinator, CoordinatorError
from tests.helpers import PointTestCase
from tests import test_web
from coordinator.web import make_app


class PairTest(PointTestCase):
    def setUp(self):
        super().setUp()
        self.now = datetime(2026, 12, 6, 10)
        self.c.clock = lambda: self.now

    def round(self, type_id='SEN-1', start='10:00', end='12:00'):
        return self.c.create_task('staff', type_id, starts_at=f'2026-12-06T{start}',
                                  ends_at=f'2026-12-06T{end}', street='Synthetic', building='1', stairwell='A')

    def ids(self, tid):
        return {v.id for v in self.c.check_eligibility(tid).eligible}

    def accept(self, tid, vid):
        self.c.propose(tid, 'staff')
        self.c.accept(tid, vid, 'lead')

    def test_pair_task_never_proposes_a_lone_eligible_person(self):
        a = self.volunteer(vetting='id_checked')
        tid = self.round()
        self.c.propose(tid, 'staff')
        self.assertEqual(json.loads(self.c.latest_proposal(tid)['candidates']), [])
        self.assertEqual(self.c.get_task(tid)['status'], 'open')
        self.assertIn('pair:', str(self.c.check_eligibility(tid).excluded[a]))
        self.volunteer(vetting='none')
        self.assertEqual(self.ids(tid), set())

    def test_both_partners_pass_all_gates(self):
        a = self.volunteer()
        tid = self.round('WAT-1')
        for fields, reason in [({'can_carry_20kg': False}, 'capacity'),
                               ({'can_climb_10_floors': False}, 'capacity'),
                               ({'availability': ['15:00-16:00']}, 'availability'),
                               ({'cold_tolerance_hours': 1}, 'cold')]:
            b = self.volunteer(**fields)
            result = self.c.check_eligibility(tid)
            self.assertEqual(result.eligible, [])
            self.assertIn(reason, str(result.excluded[b]))
        b = self.volunteer()
        self.c.check_in(b, 'staff', 2)
        self.assertEqual(self.ids(tid), set())
        self.assertIn('energy', str(self.c.check_eligibility(tid).excluded[b]))
        self.assertIn('pair:', str(self.c.check_eligibility(tid).excluded[a]))

    def test_verified_skills_and_vetting_required_for_both(self):
        a = self.volunteer(skills=['care_training'], verified_skills=['care_training'], vetting='id_checked')
        b = self.volunteer(skills=['care_training'], vetting='id_checked')
        tid = self.round('SEN-2')
        self.assertEqual(self.ids(tid), set())
        self.assertIn('not verified', str(self.c.check_eligibility(tid).excluded[b]))
        self.assertIn('pair:', str(self.c.check_eligibility(tid).excluded[a]))

    def test_accepts_two_with_human_audit_and_rechecks_partner(self):
        a, b = self.volunteer(), self.volunteer()
        tid = self.round('WAT-1')
        self.c.propose(tid, 'staff')
        self.assertEqual(self.c.conn.execute('SELECT COUNT(*) FROM assignments').fetchone()[0], 0)
        self.c.check_in(b, 'staff', 2)
        with self.assertRaises(CoordinatorError):
            self.c.accept(tid, a, 'lead')
        self.c.check_in(b, 'staff', 5)
        self.c.accept(tid, a, 'lead')
        self.assertEqual({m['volunteer_id'] for m in self.c.current_assignments(tid)}, {a, b})
        self.assertEqual(self.c.audit_log(tid)[-1]['payload']['partner_id'], b)
        self.assertEqual({m['accepted_by'] for m in self.c.current_assignments(tid)}, {'lead'})

    def test_shift_stays_together_and_prefers_experienced_with_new(self):
        a = self.volunteer(experience=['flood 2024'])
        veteran = self.volunteer(experience=['flood 2023'])
        new = self.volunteer()
        tid = self.round('WAT-1', end='11:00')
        self.assertEqual(self.c.check_eligibility(tid).ranking['partners'][a], new)
        self.accept(tid, a)
        self.c.start(tid, 'staff')
        self.now = datetime(2026, 12, 6, 11)
        self.c.complete(tid, 'staff')
        next_task = self.point_task(starts_at='2026-12-06T11:00', ends_at='2026-12-06T12:00')
        self.assertEqual(self.c.check_eligibility(next_task).ranking['partners'][a], new)
        self.accept(next_task, new)
        self.assertEqual({m['volunteer_id'] for m in self.c.current_assignments(next_task)}, {a, new})
        self.assertNotIn(veteran, {m['volunteer_id'] for m in self.c.current_assignments(next_task)})
        # A skill restriction on either member blocks both, including for a solo type.
        cook = self.point_task('FOOD-3', starts_at='2026-12-06T12:00', ends_at='2026-12-06T13:00')
        with self.c.conn:
            self.c.conn.execute('INSERT INTO volunteer_skills VALUES (?, ?, 0)', (a, 'kitchen'))
        self.assertNotIn(a, self.ids(cook))

    def test_partner_conflicts_and_actual_checkout_are_checked(self):
        a, b = self.volunteer(), self.volunteer()
        occupied = self.point_task()
        self.accept(occupied, b)
        tid = self.round('WAT-1')
        self.assertEqual(self.ids(tid), set())
        self.c.refuse(occupied, b, 'staff')
        self.accept(tid, a)
        self.c.check_in(b, 'staff', 2)
        with self.assertRaisesRegex(CoordinatorError, 'energy'):
            self.c.start(tid, 'staff')
        self.assertEqual(self.c.get_task(tid)['status'], 'assigned')
        self.assertEqual(self.c.conn.execute('SELECT COUNT(*) FROM checkouts').fetchone()[0], 0)

    def test_both_checkout_outcome_hours_and_alerts_are_recorded(self):
        a, b = self.volunteer(), self.volunteer()
        tid = self.round('WAT-1', end='11:00')
        self.accept(tid, a)
        self.c.start(tid, 'staff')
        self.now = datetime(2026, 12, 6, 11, 30)
        self.assertEqual({r['volunteer_id'] for r in self.c.check_overdue()}, {a, b})
        self.c.complete(tid, 'staff')
        for vid in (a, b):
            self.assertEqual(self.c.reliability(vid)['done'], 1)
            self.assertEqual(self.c.fatigue_status(vid)['hours_worked_24h'], 1.5)
        self.assertEqual(self.c.active_alerts(), [])

    def test_night_pair_and_light_for_each_including_crossing_dusk(self):
        for type_id in ('INFO-1', 'HEAT-2', 'SEN-4'):
            with self.subTest(type_id=type_id):
                # Separate point per type to avoid fixed pairs from other tests.
                a = self.volunteer(skills=['runner'], own_resources={'torch': True})
                b = self.volunteer(skills=['runner'])
                tid = self.round(type_id, start='15:30', end='16:30') if type_id != 'INFO-1' else self.c.create_task(
                    'staff', type_id, starts_at='2026-12-06T18:00', ends_at='2026-12-06T19:00', origin='A', destination='B')
                result = self.c.check_eligibility(tid)
                self.assertIn('night:', str(result.excluded[b]))
                self.c.record_light(b, 'staff', False, True)
                self.assertIn(a, self.ids(tid))
                self.assertIn(b, self.ids(tid))
                self.assertIn(a, self.c.check_eligibility(tid).ranking['partners'])

    def test_night_light_is_rechecked_at_approval_and_departure(self):
        a = self.volunteer(own_resources={'torch': True})
        tid = self.round('SEN-4', start='18:00', end='19:00')
        self.assertEqual(self.ids(tid), set())
        b = self.volunteer(own_resources={'charged_phone': True})
        self.c.propose(tid, 'staff')
        self.c.record_light(b, 'staff', False, False)
        with self.assertRaises(CoordinatorError):
            self.c.accept(tid, a, 'lead')
        self.c.record_light(b, 'staff', False, True)
        self.c.accept(tid, a, 'lead')
        self.c.record_light(b, 'staff', False, False)
        self.now = datetime(2026, 12, 6, 18)
        with self.assertRaisesRegex(CoordinatorError, 'night:'):
            self.c.start(tid, 'staff')
        self.assertEqual(self.c.conn.execute('SELECT COUNT(*) FROM checkouts').fetchone()[0], 0)

    def test_manual_and_actual_night_cannot_bypass_pairs(self):
        a = self.volunteer()
        tid = self.point_task('OTHER', description='Sort boxes outdoors', starts_at='2026-12-06T18:00', ends_at='2026-12-06T19:00')
        with self.assertRaises(CoordinatorError):
            self.c.assign_by_hand(tid, a, 'staff')
        day = self.round('SEN-4', end='11:00')
        self.accept(day, a)
        self.now = datetime(2026, 12, 6, 18)
        with self.assertRaisesRegex(CoordinatorError, 'pair'):
            self.c.start(day, 'staff')

    def test_either_partner_can_refuse_before_departure_without_penalty(self):
        a, b = self.volunteer(), self.volunteer()
        tid = self.round('WAT-1')
        self.accept(tid, a)
        self.c.refuse(tid, b, 'staff', 'cannot go')
        self.assertEqual(self.c.get_task(tid)['status'], 'open')
        for vid in (a, b):
            self.assertEqual(self.c.work(vid), [])
            self.assertEqual(self.c.reliability(vid)['closed'], 0)

    def test_worked_example_four_partial_round_and_return(self):
        a, b = self.volunteer(vetting='id_checked'), self.volunteer(vetting='id_checked')
        tid = self.round(end='11:00')
        done = self.c.add_address(tid, 'staff', 'Flat 1', 9, '2026-12-05T10:00')
        urgent = self.c.add_address(tid, 'staff', 'Flat 2', 8, '2026-12-05T11:30')
        recent = self.c.add_address(tid, 'staff', 'Flat 3', 2, '2026-12-06T09:00')
        unknown = self.c.add_address(tid, 'staff', 'Flat 4', 1)
        original = dict(self.c.get_task(tid))
        self.accept(tid, a)
        future = self.point_task(starts_at='2026-12-06T12:00', ends_at='2026-12-06T13:00')
        self.accept(future, b)
        self.c.start(tid, 'staff')
        self.c.confirm_address(tid, done, 'staff')
        self.now = datetime(2026, 12, 6, 10, 30)
        self.c.break_pair(tid, a, 'staff')
        self.assertEqual(self.c.get_task(tid)['status'], 'open')
        self.assertEqual(self.c.get_task(future)['status'], 'open')
        for key in ('created_at', 'starts_at', 'ends_at', 'street', 'type_id'):
            self.assertEqual(self.c.get_task(tid)[key], original[key])
        self.assertEqual(self.c.queue()[0]['last_not_done_reason'], 'pair_broken')
        self.assertEqual(self.c.queue()[0]['times_not_done'], 1)
        self.assertEqual({r['id']: (r['outcome'], r['priority']) for r in self.c.addresses(tid)},
                         {done: ('done', 9), urgent: ('not_done', 8), recent: ('not_done', 2), unknown: ('not_done', 1)})
        self.assertEqual({r[0] for r in self.c.conn.execute('SELECT address_id FROM pair_escalations')}, {urgent, unknown})
        self.assertIsNotNone(self.c.pending_return(b))
        self.assertIsNone(self.c.pending_return(a))
        self.assertNotIn(b, self.ids(tid))
        self.now = datetime(2026, 12, 6, 11, 30)
        self.assertEqual({r['volunteer_id'] for r in self.c.check_overdue()}, {b})
        self.assertEqual(self.c.fatigue_status(b)['hours_worked_24h'], 1.5)
        reopened = Coordinator.open(self.db_path, clock=lambda: self.now)
        self.addCleanup(reopened.conn.close)
        self.assertIsNotNone(reopened.pending_return(b))
        reopened.confirm_return(b, 'staff')
        self.assertEqual(reopened.active_alerts(), [])
        self.assertIsNone(self.c.pending_return(b))
        self.assertEqual(len(self.c.outcomes(tid)), 2)
        self.assertIn('pair.broken', [e['type'] for e in self.c.audit_log(tid)])
        self.assertIn('address.escalated', [e['type'] for e in self.c.audit_log(tid)])
        for table in ('shift_pairs', 'pair_ends', 'assignment_pairs', 'round_addresses',
                      'address_outcomes', 'pair_escalations', 'volunteer_returns'):
            self.assertGreater(self.c.conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0], 0)
            for sql in (f'DELETE FROM {table}', f'UPDATE {table} SET rowid=rowid'):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.c.conn.execute(sql)


    def test_new_pair_cannot_strand_a_future_solo_assignment(self):
        a, b = self.volunteer(), self.volunteer()
        solo = self.point_task(starts_at='2026-12-06T13:00', ends_at='2026-12-06T14:00')
        self.accept(solo, b)
        earlier = self.round('WAT-1', end='11:00')
        self.assertEqual(self.ids(earlier), set())
        self.c.refuse(solo, b, 'staff')
        self.assertEqual(self.ids(earlier), {a, b})

    def test_break_does_not_cancel_unrelated_reassigned_work(self):
        a, b = self.volunteer(), self.volunteer()
        unrelated = self.round('WAT-1')
        self.accept(unrelated, a)
        self.c.refuse(unrelated, a, 'staff')
        c, d = self.volunteer(), self.volunteer()
        self.accept(unrelated, c)
        current = self.round('WAT-1')
        self.accept(current, b)
        self.c.start(current, 'staff')
        self.c.break_pair(current, a, 'staff')
        self.assertEqual(self.c.get_task(unrelated)['status'], 'assigned')
        self.assertEqual({m['volunteer_id'] for m in self.c.current_assignments(unrelated)}, {c, d})

    def test_competing_assignment_cannot_double_book_either_member(self):
        a, b = self.volunteer(), self.volunteer()
        first, second = self.round('WAT-1'), self.round('WAT-1')
        self.c.propose(first, 'staff')
        self.c.propose(second, 'staff')
        other = Coordinator.open(self.db_path, clock=lambda: self.now)
        self.addCleanup(other.conn.close)
        check = other.check_eligibility
        def concurrent_check(tid):
            result = check(tid)
            if self.c.get_task(first)['status'] == 'proposed':
                self.c.accept(first, a, 'lead')
            return result
        other.check_eligibility = concurrent_check
        with self.assertRaises(CoordinatorError):
            other.accept(second, b, 'other lead')
        self.assertEqual(self.c.get_task(second)['status'], 'proposed')
        self.assertEqual(self.c.conn.execute('SELECT COUNT(*) FROM assignments').fetchone()[0], 2)

    def test_pair_break_is_one_atomic_transaction(self):
        a, b = self.volunteer(vetting='id_checked'), self.volunteer(vetting='id_checked')
        tid = self.round()
        self.c.add_address(tid, 'staff', 'Flat 1')
        self.accept(tid, a)
        self.c.start(tid, 'staff')
        self.c.conn.execute("CREATE TRIGGER reject_address BEFORE INSERT ON address_outcomes "
                            "BEGIN SELECT RAISE(ABORT, 'synthetic write failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.c.break_pair(tid, a, 'staff')
        self.assertEqual(self.c.get_task(tid)['status'], 'in_progress')
        self.assertEqual(self.c.outcomes(tid), [])
        self.assertEqual(self.c.conn.execute('SELECT COUNT(*) FROM pair_ends').fetchone()[0], 0)
        self.assertIsNone(self.c.pending_return(b))

    def test_upgrade_append_only_and_invalid_breaks_change_nothing(self):
        a, b = self.volunteer(), self.volunteer()
        tid = self.round('WAT-1')
        self.accept(tid, a)
        with self.assertRaises(CoordinatorError):
            self.c.break_pair(tid, b, 'staff')
        self.c.start(tid, 'staff')
        with self.assertRaises(CoordinatorError):
            self.c.break_pair(tid, 'unknown', 'staff')
        self.c.conn.execute('PRAGMA user_version=4')
        db.upgrade(self.c.conn)
        self.assertEqual(len(self.c.current_assignments(tid)), 2)
        self.c.break_pair(tid, a, 'staff')
        self.c.confirm_return(b, 'staff')
        for table in ('shift_pairs', 'assignment_pairs', 'pair_ends', 'volunteer_returns'):
            for operation in (f'DELETE FROM {table}', f'UPDATE {table} SET rowid=rowid'):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.c.conn.execute(operation)
        for table in ('round_addresses', 'address_outcomes', 'pair_escalations'):
            self.assertEqual(self.c.conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='trigger' AND name IN (?,?)",
                             (table + '_no_update', table + '_no_delete')).fetchone()[0], 2)



class PairWebTest(PointTestCase):
    request = test_web.WebFlowTest.request

    def setUp(self):
        super().setUp()
        from tests.helpers import FIXED_NOW
        self.app = make_app(self.db_path, clock=lambda: FIXED_NOW)

    def test_pair_break_web_flow(self):
        a, b = self.volunteer(vetting='id_checked'), self.volunteer(vetting='id_checked')
        tid = self.c.create_task('staff', 'SEN-1', starts_at='2026-12-06T10:00', ends_at='2026-12-06T11:00',
                                 street='Synthetic', building='1', stairwell='A')
        url = '/tasks/' + tid
        form = {'actor': 'staff'}
        self.assertTrue(self.request('POST', url + '/add-address', dict(form, address='Flat <1>', priority='7'))[0].startswith('303'))
        self.request('POST', url + '/propose', form)
        html = self.request('GET', url)[2]
        self.assertIn(f'Pair: {a}', html)
        self.assertIn(b, html)
        self.assertIn('Accept assigns both', html)
        self.request('POST', url + '/accept', dict(form, volunteer_id=a))
        self.request('POST', url + '/start', form)
        status, _, html = self.request('POST', url + '/break-pair', dict(form, returned=a))
        self.assertTrue(status.startswith('303'), html)
        self.assertIn('Emergency services relay queue', self.request('GET', '/queue')[2])
        self.assertIn('stop round and return', self.request('GET', '/volunteers')[2])
        self.assertIn('Flat &lt;1&gt;', self.request('GET', url)[2])
        self.assertTrue(self.request('POST', f'/volunteers/{b}/return', form)[0].startswith('303'))
        self.assertIsNone(self.c.pending_return(b))
