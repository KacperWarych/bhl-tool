"""Ticket 15: tabletop simulation, metrics and the independent limit audit.

The full exercise (500 volunteers, 5,000 people, 72 h) runs with
``python3 -m coordinator simulate``; these tests play a small synthetic city
through the same code so the suite stays fast.
"""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime

from coordinator import cli
from coordinator.service import Coordinator, init_point
from coordinator.simulation import (STAFF, BatteryBudget, ScenarioConfig, StandInRanker,
                                    build_city, hours_over_limits, run_tabletop)
from tests.helpers import PointTestCase

SMALL = dict(volunteers=50, needs=400, hours=26)


class TabletopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.result = run_tabletop(cls._tmp.name, ScenarioConfig(**SMALL))

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_metrics_reported_for_llm_off_and_on(self):
        self.assertEqual(set(self.result['modes']), {'off', 'stand-in'})
        for mode, r in self.result['modes'].items():
            m = r['metrics']
            with self.subTest(mode=mode):
                self.assertIsNotNone(m['high_priority_within_window_percent'])
                self.assertGreater(m['within_window_by_tier'][m['high_priority_tier']]['windows'], 0)
                self.assertGreater(m['open_to_accept_minutes']['accepted'], 0)
                self.assertIsNotNone(m['open_to_accept_minutes']['median'])
                self.assertIsNotNone(m['proposals_accepted_unchanged_percent'])
                self.assertGreater(m['checked_visits'], 0)
                self.assertGreater(r['battery']['rule_engine_wh'], 0)

    def test_zero_volunteer_hours_over_the_limits_in_either_mode(self):
        for mode, r in self.result['modes'].items():
            with self.subTest(mode=mode):
                self.assertEqual(r['metrics']['volunteer_hours_over_limits']['total'], 0)

    def test_model_mode_used_the_model_within_its_battery_budget(self):
        on = self.result['modes']['stand-in']['metrics']
        self.assertGreater(on['proposals_by_generator'].get('coordinator:local-llm-v1', 0), 0)
        self.assertGreater(on['model_battery']['inferences'], 0)
        self.assertLessEqual(on['model_battery']['model_wh'], 60)
        off = self.result['modes']['off']['metrics']
        self.assertEqual(set(off['proposals_by_generator']), {'coordinator:rules-v1'})
        self.assertIsNone(off['model_battery'])

    def test_every_assignment_was_accepted_by_the_simulated_human(self):
        for mode, r in self.result['modes'].items():
            conn = Coordinator.open(r['database']).conn
            self.addCleanup(conn.close)
            accepted_by = {row[0] for row in conn.execute('SELECT DISTINCT accepted_by FROM assignments')}
            self.assertEqual(accepted_by, {STAFF}, mode)
            policies = conn.execute('SELECT adopted_by FROM check_policies').fetchall()
            self.assertEqual([p[0] for p in policies], ['sim-coordinator'])

    def test_same_configuration_gives_the_same_scenario(self):
        with tempfile.TemporaryDirectory() as tmp:
            again = run_tabletop(tmp, ScenarioConfig(**SMALL), modes=('off',))
        first, second = self.result['modes']['off']['metrics'], again['modes']['off']['metrics']
        self.assertEqual(first, second)


class BatteryTest(unittest.TestCase):
    def test_empty_battery_falls_back_to_rules_and_stays_safe(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = ScenarioConfig(volunteers=30, needs=200, hours=14, battery_wh=0.4)   # ~4 inferences
            r = run_tabletop(tmp, cfg, modes=('stand-in',))['modes']['stand-in']['metrics']
        self.assertLessEqual(r['model_battery']['inferences'], 4)
        self.assertGreater(r['model_battery']['refused_battery_empty'], 0)
        self.assertTrue(any('battery' in reason for reason in r['model_fallbacks']))
        self.assertEqual(r['volunteer_hours_over_limits']['total'], 0)

    def test_budget_recharges(self):
        b = BatteryBudget(StandInRanker(1), ScenarioConfig(battery_wh=0.2, model_watts=36, seconds_per_inference=10))
        payload = {'task': {'type_id': 'SEN-1'}, 'candidates': [{'volunteer_id': 'X'}]}
        b.rank(payload)
        b.rank(payload)
        with self.assertRaises(Exception):
            b.rank(payload)
        b.recharge()
        self.assertEqual(b.rank(payload)['candidates'][0]['volunteer_id'], 'X')


class LimitAuditTest(PointTestCase):
    def test_audit_counts_paper_work_beyond_the_24h_cap(self):
        """Paper re-entry records what happened even past a limit; the audit must see it."""
        vid = self.volunteer()
        tid = self.point_task('INFO-2', starts_at='2026-12-06T10:00', ends_at='2026-12-06T12:00')
        self.c.propose(tid, 'staff')
        self.c.accept(tid, vid, 'lead')
        self.c.clock = lambda: datetime(2026, 12, 6, 23)
        self.c.reenter_confirmation(tid, 'staff', 'done', checked_out_at='2026-12-06T09:30',
                                    returned_at='2026-12-06T21:30', paper_ref='sheet 1')
        audit = hours_over_limits(self.c, datetime(2026, 12, 6, 23))
        self.assertEqual(audit['work_24h'], 2)
        self.assertEqual(audit['total'], 2)

    def test_audit_counts_cold_beyond_tolerance(self):
        vid = self.volunteer(cold_tolerance_hours=2)
        tid = self.point_task('WAT-2', starts_at='2026-12-06T10:00', ends_at='2026-12-06T12:00')
        self.c.propose(tid, 'staff')
        self.c.accept(tid, vid, 'lead')
        self.c.clock = lambda: datetime(2026, 12, 6, 15)
        self.c.reenter_confirmation(tid, 'staff', 'done', checked_out_at='2026-12-06T10:00',
                                    returned_at='2026-12-06T13:00', paper_ref='sheet 2')
        audit = hours_over_limits(self.c, datetime(2026, 12, 6, 15))
        self.assertEqual(audit['cold_per_shift'], 1)


class CityTest(unittest.TestCase):
    def test_city_is_synthetic_and_seeded(self):
        with tempfile.TemporaryDirectory() as tmp:
            ids = []
            for name in ('a', 'b'):
                path = os.path.join(tmp, name + '.sqlite')
                init_point(path, 'TT', 'Tabletop')
                c = Coordinator.open(path, clock=lambda: datetime(2026, 12, 7, 6))
                c.ranker = None
                build_city(c, ScenarioConfig(volunteers=20, needs=100))
                ids.append(([(v.name, v.home_street, v.availability, sorted(v.skills)) for v in c.list_volunteers()],
                            [(n['address'], n['priority'], n['last_checked_at']) for n in c.list_needs()]))
                c.conn.close()
        self.assertEqual(ids[0], ids[1])
        self.assertEqual(len(ids[0][0]), 20)
        self.assertEqual(len(ids[0][1]), 100)
        self.assertTrue(all(name.startswith('Sim volunteer') for name, *_ in ids[0][0]))


class SimulateCliTest(unittest.TestCase):
    def test_simulate_command_prints_both_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with redirect_stdout(out):
                code = cli.run(['simulate', '--volunteers', '20', '--needs', '120', '--hours', '10',
                                '--out', tmp, '--json'])
            self.assertEqual(code, 0)
            result = json.loads(out.getvalue())
            self.assertEqual(set(result['modes']), {'off', 'stand-in'})
            self.assertTrue(os.path.exists(os.path.join(tmp, 'tabletop-off.sqlite')))


if __name__ == '__main__':
    unittest.main()
