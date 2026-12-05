"""Ticket 08: real SQLite, request handler and offline CLI behavior."""
import json
import sqlite3
from datetime import datetime

from coordinator import db
from coordinator.service import Coordinator, CoordinatorError
from tests.helpers import FIXED_NOW, PointTestCase
from tests import test_web


class FuelTest(PointTestCase):
    def driver(self, fuel=0, **kwargs):
        return self.volunteer(skills=['driver'], own_resources={'car': True, 'fuel_litres': fuel}, **kwargs)

    def trip(self, type_id='MED-2', route=12, reserve=2, **kwargs):
        return self.c.create_task('staff', type_id, starts_at='2026-12-06T10:00',
            origin='Synthetic point', destination='Synthetic hospital', route_fuel_litres=route,
            reserve_fuel_litres=reserve, **kwargs)

    def test_worked_example_2_twenty_litres_medical_first_even_if_donation_proposed_first(self):
        a, b = self.driver(), self.driver()
        self.c.record_fuel('staff', 20)
        low = self.trip('LOG-1', route=8)
        high = self.trip()
        self.c.propose(low, 'staff')
        self.assertEqual(json.loads(self.c.latest_proposal(low)['candidates']), [])
        self.assertEqual(self.c.get_task(low)['status'], 'open')
        self.assertEqual(self.c.fuel_balance()['reserved_litres'], 0)
        request = self.c.fuel_requests()[0]
        self.assertEqual((request['task_id'], request['shortage_ml']), (low, 4000))
        self.c.propose(low, 'staff')
        self.assertEqual(len(self.c.fuel_requests()), 1)
        self.c.propose(high, 'staff')
        self.c.accept(high, a, 'lead')
        self.assertEqual(self.c.fuel_balance(), dict(account='shared', held_litres=20, reserved_litres=14, available_litres=6))
        self.assertFalse(self.c.check_eligibility(low).eligible)
        self.assertIsNone(self.c.get_task(low)['assigned_volunteer_id'])
        self.assertEqual(self.c.get_task(high)['assigned_volunteer_id'], a)
        self.assertTrue(any(e['type']=='fuel.requested' for e in self.c.audit_log(low)))

    def test_batch_same_unambiguous_result_and_no_automatic_acceptance(self):
        self.driver(); self.driver()
        self.c.record_fuel('staff', 20)
        low, high = self.trip('LOG-1', 8), self.trip()
        self.c.run_batches()
        self.assertEqual(json.loads(self.c.latest_proposal(low)['candidates']), [])
        self.assertTrue(json.loads(self.c.latest_proposal(high)['candidates']))
        self.assertEqual(self.c.fuel_balance()['reserved_litres'], 0)
        self.assertEqual(self.c.fuel_requests()[0]['shortage_ml'], 4000)
        self.assertIsNone(self.c.get_task(high)['assigned_volunteer_id'])

    def test_personal_plus_shared_reserve_then_settle_only_actual_consumption(self):
        a = self.driver(5)
        self.c.record_fuel('staff', 9)
        t = self.trip()
        self.c.propose(t, 'staff')
        with self.assertRaises(CoordinatorError):
            self.c.accept(t, a, '')
        self.assertEqual(self.c.fuel_balance()['reserved_litres'], 0)
        self.c.accept(t, a, 'lead')
        self.assertEqual(self.c.fuel_balance(a)['reserved_litres'], 5)
        self.assertEqual(self.c.fuel_balance()['reserved_litres'], 9)
        self.c.clock = lambda: datetime(2026, 12, 6, 10)
        self.c.start(t, 'staff')
        self.c.complete(t, 'staff')
        self.assertEqual(self.c.fuel_balance(a)['held_litres'], 0)
        self.assertEqual(self.c.fuel_balance()['held_litres'], 2)
        self.assertEqual(self.c.fuel_balance()['reserved_litres'], 0)
        with self.assertRaises(CoordinatorError):
            self.c.complete(t, 'staff')
        self.assertEqual(self.c.fuel_balance()['held_litres'], 2)

    def test_refusal_releases_all_and_repeated_measurement_never_adds_fuel(self):
        a = self.driver(14)
        t = self.trip()
        self.c.propose(t, 'staff'); self.c.accept(t, a, 'lead')
        self.c.check_in(a, 'staff', 4, fuel_litres=14)
        self.c.check_in(a, 'staff', 4, fuel_litres=14)
        self.assertEqual(self.c.fuel_balance(a)['available_litres'], 0)
        with self.assertRaises(CoordinatorError):
            self.c.check_in(a, 'staff', 4, fuel_litres=13)
        with self.assertRaises(CoordinatorError):
            self.c.record_fuel('staff', 13, a)
        self.c.refuse(t, a, 'staff')
        self.assertEqual(self.c.fuel_balance(a)['available_litres'], 14)
        self.assertEqual(self.c.reliability(a)['closed'], 0)

    def test_not_done_consumes_actual_fuel_and_requeues_without_reusing_spent_fuel(self):
        a = self.driver(14)
        t = self.trip()
        self.c.propose(t, 'staff'); self.c.accept(t, a, 'lead')
        self.c.clock = lambda: datetime(2026, 12, 6, 10)
        self.c.start(t, 'staff')
        with self.assertRaises(CoordinatorError):
            self.c.mark_not_done(t, 'staff', 'blocked road', fuel_used_litres=15)
        self.assertEqual(self.c.get_task(t)['status'], 'in_progress')
        self.assertEqual(self.c.fuel_balance(a)['reserved_litres'], 14)
        self.c.mark_not_done(t, 'staff', 'blocked road', fuel_used_litres=3)
        self.assertEqual(self.c.fuel_balance(a)['held_litres'], 11)
        self.assertEqual(self.c.get_task(t)['status'], 'open')
        self.c.propose(t, 'staff')
        self.assertFalse(self.c.check_eligibility(t).eligible)
        self.assertEqual(self.c.fuel_requests()[-1]['shortage_ml'], 3000)

    def test_stale_low_priority_proposal_and_changed_holdings_cannot_be_accepted(self):
        a = self.driver()
        self.c.record_fuel('staff', 20)
        low = self.trip('LOG-1', 8, deadline='2026-12-06T14:00')
        self.c.propose(low, 'staff')
        high = self.trip()
        with self.assertRaisesRegex(CoordinatorError, 'fuel'):
            self.c.accept(low, a, 'lead')
        self.assertEqual(self.c.fuel_balance()['reserved_litres'], 0)
        self.c.propose(high, 'staff')
        self.c.record_fuel('staff', 13)
        with self.assertRaisesRegex(CoordinatorError, 'fuel'):
            self.c.accept(high, a, 'lead')
        self.assertEqual(self.c.conn.execute('SELECT COUNT(*) FROM assignments').fetchone()[0], 0)

    def test_reservations_cover_future_nonoverlapping_tasks_and_survive_restart(self):
        a = self.driver(14)
        t = self.trip()
        self.c.propose(t, 'staff'); self.c.accept(t, a, 'lead')
        self.c.conn.close(); self.c = Coordinator.open(self.db_path, clock=lambda: FIXED_NOW)
        self.assertEqual(self.c.fuel_balance(a)['available_litres'], 0)
        later = self.c.create_task('staff', 'MED-2', starts_at='2026-12-06T13:00', origin='A', destination='B', route_fuel_litres=1)
        self.assertFalse(self.c.check_eligibility(later).eligible)
        for table in ('fuel_entries', 'fuel_reservations'):
            with self.assertRaises(sqlite3.IntegrityError):
                self.c.conn.execute(f'DELETE FROM {table}')
            self.c.conn.rollback()
        self.c.refuse(t, a, 'staff')
        for table in ('fuel_settlements',):
            with self.assertRaises(sqlite3.IntegrityError):
                self.c.conn.execute(f'UPDATE {table} SET used_ml=1')
            self.c.conn.rollback()

    def test_missing_route_and_invalid_inputs_fail_closed_all_driver_catalog_types(self):
        a = self.driver(100)
        for code in ('MED-2', 'LOG-1', 'FOOD-5'):
            t = self.trip(code, route=None)
            self.assertIn('fuel: route estimate required', ';'.join(self.c.check_eligibility(t).excluded[a]))
            self.c.set_route_fuel(t, 'staff', 3)
            self.assertEqual(self.c.get_task(t)['route_fuel_ml'], 3000)
        for bad in (-1, 'nan', 'inf', True, '0.0001', 'oops', '1e1000000000'):
            with self.subTest(bad=bad), self.assertRaises(CoordinatorError):
                self.c.record_fuel('staff', bad)
        with self.assertRaises(CoordinatorError):
            self.trip(reserve=0)
        with self.assertRaises(CoordinatorError):
            self.driver(float('nan'))

    def test_driver_reserve_and_personal_holdings_do_not_count_spent_intake(self):
        a = self.driver(4)
        t = self.trip(route=2)
        self.c.propose(t, 'staff'); self.c.accept(t, a, 'lead')
        self.c.clock = lambda: datetime(2026, 12, 6, 10)
        self.c.start(t, 'staff'); self.c.complete(t, 'staff', fuel_used_litres=4)
        self.assertEqual(self.c.get_volunteer(a).own_resources['fuel_litres'], 0)
        low = self.point_task('FOOD-4', starts_at='2026-12-06T12:00', ends_at='2026-12-06T13:00')
        self.assertIn(a, [v.id for v in self.c.check_eligibility(low).eligible])

    def test_existing_unreserved_driver_assignment_cannot_check_out(self):
        a = self.driver(20)
        t = self.trip()
        self.c.propose(t, 'staff'); self.c.accept(t, a, 'lead')
        # Legacy accepted assignments have no reservation facts.
        self.c.conn.execute('DROP TABLE fuel_settlements')
        self.c.conn.execute('DROP TABLE fuel_reservations')
        self.c.conn.execute('PRAGMA user_version=7'); self.c.conn.commit()
        self.c.conn.close(); self.c = Coordinator.open(self.db_path, clock=lambda: FIXED_NOW)
        with self.assertRaisesRegex(CoordinatorError, 'no full reservation'):
            self.c.start(t, 'staff')
        self.assertIsNone(self.c.checkout(t))
        self.c.refuse(t, a, 'staff')
        self.assertEqual(self.c.fuel_balance(a)['available_litres'], 20)

    def test_v7_migration_imports_intake_once_and_preserves_audit_and_unknown_routes(self):
        a = self.driver(20)
        t = self.trip(route=None)
        before = len(self.c.audit_log())
        # Reconstruct the ticket-07 shape, including its original resource declaration.
        for table in ('fuel_entries', 'fuel_settlements', 'fuel_reservations', 'fuel_requests'):
            self.c.conn.execute(f'DROP TABLE {table}')
        # Ticket 07 had no sync outbox triggers referencing these newer columns.
        for operation in ('insert', 'update'):
            self.c.conn.execute(f'DROP TRIGGER sync_capture_task_instances_{operation}')
        self.c.conn.execute('ALTER TABLE task_instances DROP COLUMN route_fuel_ml')
        self.c.conn.execute('ALTER TABLE task_instances DROP COLUMN reserve_fuel_ml')
        self.c.conn.execute('PRAGMA user_version=7'); self.c.conn.commit()
        self.c.conn.close(); self.c = Coordinator.open(self.db_path, clock=lambda: FIXED_NOW)
        self.assertEqual(self.c.fuel_balance(a)['held_litres'], 20)
        self.assertIsNone(self.c.get_task(t)['route_fuel_ml'])
        self.assertGreater(len(self.c.audit_log()), before)
        self.c.record_fuel('staff', 10, a)
        db.init_schema(self.c.conn, 'PT', 'Test point')
        self.assertEqual(self.c.fuel_balance(a)['held_litres'], 10)


class FuelWebTest(PointTestCase):
    request = test_web.WebFlowTest.request

    def setUp(self):
        super().setUp()
        self.app = test_web.make_app(self.db_path, clock=lambda: FIXED_NOW)

    def test_web_route_holdings_accept_and_close(self):
        a = self.volunteer(skills=['driver'], own_resources={'car': True})
        self.assertTrue(self.request('POST', '/fuel', {'actor': 'staff', 'litres': '20'})[0].startswith('303'))
        status, headers, _ = self.request('POST', '/tasks', dict(actor='staff', type_id='MED-2',
            starts_at='2026-12-06T10:00', origin='Synthetic A', destination='Synthetic B', route_fuel_litres='12', reserve_fuel_litres='2'))
        self.assertTrue(status.startswith('303'), status)
        url = headers['Location']
        self.assertIn('Fuel route: 12.0', self.request('GET', url)[2])
        self.request('POST', url+'/propose', {'actor': 'staff'})
        self.assertTrue(self.request('POST', url+'/accept', {'actor': 'lead', 'volunteer_id': a})[0].startswith('303'))
        self.assertIn('<td>14</td>', self.request('GET', '/fuel')[2])
        self.assertTrue(self.request('POST', url+'/start', {'actor': 'staff'})[0].startswith('303'))
        self.assertIn('Actual fuel used', self.request('GET', url)[2])
        self.assertTrue(self.request('POST', url+'/done', {'actor': 'staff', 'fuel_used_litres': '11'})[0].startswith('303'))
        self.assertEqual(self.c.fuel_balance()['available_litres'], 9)
        self.assertIn('fuel.settled', self.request('GET', '/audit')[2])

    def test_web_check_in_route_update_shortage_and_invalid_measurements(self):
        a = self.volunteer(skills=['driver'], own_resources={'car': True})
        self.assertTrue(self.request('POST', f'/volunteers/{a}/check-in', {'actor': 'staff', 'energy': '4', 'fuel_litres': '1'})[0].startswith('303'))
        t = self.c.create_task('staff', 'MED-2', starts_at='2026-12-06T10:00', origin='A', destination='B')
        self.assertTrue(self.request('POST', f'/tasks/{t}/route-fuel', {'actor':'staff', 'route_litres':'12'})[0].startswith('303'))
        self.request('POST', f'/tasks/{t}/propose', {'actor':'staff'})
        html = self.request('GET', '/fuel')[2]
        self.assertIn('shortage 13 l', html)
        self.assertIn('No message is delivered', html)
        for form in ({'actor':'staff','litres':'nan'}, {'actor':'','litres':'20'}):
            self.assertTrue(self.request('POST', '/fuel', form)[0].startswith('400'))
        self.assertEqual(self.c.fuel_balance()['held_litres'], 0)
