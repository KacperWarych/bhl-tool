"""Ticket 15: scale report, staff-adopted check intervals, withdrawn tasks, bulk registry load."""
import io
import json
from contextlib import redirect_stdout
from datetime import datetime

from coordinator import cli, db
from coordinator.scale import scale_report, volunteer_rounds_per_day
from coordinator.service import Coordinator, CoordinatorError
from tests.helpers import PointTestCase

TIERS = [{'name': 'top', 'min_priority': 16, 'hours': 24},
         {'name': 'middle', 'min_priority': 10, 'hours': 48},
         {'name': 'low', 'min_priority': 0, 'hours': 72}]


def person(k, health='none', floor=1, alone=False, checked='2026-12-05T08:00'):
    return dict(name=f'Synthetic {k}', address=f'Synthetic Street 1 1, stairwell A, flat {k}', category='welfare_check',
                health=health, age=70, floor=floor, living_alone=alone, last_checked_at=checked)


class ScaleReportTest(PointTestCase):
    def test_rounds_follow_energy_and_hours(self):
        self.assertEqual(volunteer_rounds_per_day(['08:00-16:00'], 4), 3)    # energy-limited
        self.assertEqual(volunteer_rounds_per_day(['08:00-16:00'], 2), 2)    # 2 h cold, rest, 2 h cold
        self.assertEqual(volunteer_rounds_per_day(['08:00-11:00'], 4), 1)    # short window
        self.assertEqual(volunteer_rounds_per_day(['08:00-16:00'], 0), 0)

    def test_first_fitting_step_and_stretch_saves_only_stairwells_without_top_people(self):
        vols = [{'availability': ['08:00-16:00'], 'cold_tolerance_hours': 4}] * 4    # 12 slots, 6 rounds
        # Stairwell A has a top person; B and C only low-tier people.
        people = [(20, 'A'), (2, 'A'), (2, 'B'), (2, 'B'), (2, 'C'), (2, 'D'), (2, 'E'), (2, 'F'),
                  (2, 'G'), (2, 'H')]
        r = scale_report(people, vols)
        self.assertEqual([s['rounds_needed_per_day'] for s in r['steps']][:4], [8, 8, 5, 4])
        self.assertEqual(r['recommendation']['step'], 'low tier every 48 h')
        self.assertTrue(r['recommendation']['fits'])
        self.assertEqual(r['recommendation']['policy']['tiers'][2], {'name': 'low', 'min_priority': 0, 'hours': 48})

    def test_droppable_work_frees_capacity_first(self):
        vols = [{'availability': ['08:00-16:00'], 'cold_tolerance_hours': 4}] * 4
        people = [(20, k) for k in 'ABCDE']
        r = scale_report(people, vols, other_work_hours=8, droppable_hours=4)
        self.assertEqual([s['rounds_possible_per_day'] for s in r['steps']][:2], [4, 5])
        self.assertEqual(r['recommendation']['step'], 'drop ORD-3 and HEAT-4')
        self.assertEqual(r['recommendation']['policy']['dropped_types'], ['ORD-3', 'HEAT-4'])

    def test_point_report_reads_registry_and_changes_nothing(self):
        self.c.register_needs('ewa', [person(1, 'dependent', 8, True), person(2)])
        self.volunteer()
        report = self.c.point_scale_report()
        self.assertEqual(report['people'], 2)
        self.assertEqual(report['stairwells'], 1)
        self.assertIsNone(self.c.check_policy())


class CheckPolicyTest(PointTestCase):
    def test_validation(self):
        bad = [
            [dict(TIERS[0], hours=48)] + TIERS[1:],                    # top tier must stay daily
            TIERS[:2] + [dict(TIERS[2], hours=96)],                    # at most 72 h
            TIERS[:2] + [dict(TIERS[2], min_priority=3)],              # everyone needs an interval
            [TIERS[0], dict(TIERS[1], hours=72), dict(TIERS[2], hours=48)],   # lower tier more often
            [TIERS[0], dict(TIERS[1], name='top')] + TIERS[2:],        # duplicate names
        ]
        for tiers in bad:
            with self.subTest(tiers=tiers), self.assertRaises(CoordinatorError):
                self.c.adopt_check_policy('lead', tiers)
        with self.assertRaises(CoordinatorError):
            self.c.adopt_check_policy('lead', TIERS, ['SEN-1'])
        with self.assertRaises(CoordinatorError):
            self.c.adopt_check_policy(' ', TIERS)
        self.assertIsNone(self.c.check_policy())

    def test_latest_policy_wins_and_is_append_only(self):
        self.c.adopt_check_policy('lead', TIERS, ['ORD-3'])
        self.c.adopt_check_policy('lead', [dict(t, hours=24) for t in TIERS])
        self.assertEqual(self.c.check_interval_hours(2), 24)
        self.assertEqual(self.c.dropped_types(), [])
        with self.assertRaises(Exception):
            self.c.conn.execute('DELETE FROM check_policies')
        self.assertEqual(self.c.check_interval_hours(2, 'SEN-2', self.c.check_policy()), 24)

    def test_dropped_types_pause_batch_planning_only(self):
        self.volunteer()
        ord3 = self.c.create_task('staff', 'ORD-3', starts_at='2026-12-06T10:00', ends_at='2026-12-06T11:00',
                                  street='Synthetic', building='1', stairwell='A')
        heat1 = self.point_task('HEAT-1')
        self.c.adopt_check_policy('lead', TIERS, ['ORD-3', 'HEAT-4'])
        proposals = self.c.run_batches()
        self.assertIsNone(self.c.latest_proposal(ord3))
        self.assertIsNotNone(self.c.latest_proposal(heat1))
        self.assertEqual(len(proposals), 1)
        self.c.propose(ord3, 'staff')     # a human can still ask for it
        self.assertIsNotNone(self.c.latest_proposal(ord3))

    def test_paper_due_times_and_pair_break_follow_the_interval(self):
        self.c.clock = lambda: datetime(2026, 12, 5, 9)
        top, low = self.c.register_needs('ewa', [person(1, 'dependent', 8, True), person(2)])
        self.c.adopt_check_policy('lead', TIERS)
        due = {r['source']: r['due_by'] for r in self.c.pending_checks()}
        self.assertEqual(due[f'registry {top}'], '2026-12-06T08:00')
        self.assertEqual(due[f'registry {low}'], '2026-12-08T08:00')
        # A pair break 26 h after the low-tier check does not relay it (72 h interval).
        self.c.clock = lambda: datetime(2026, 12, 6, 10)
        a, b = self.volunteer(vetting='id_checked'), self.volunteer(vetting='id_checked')
        tid = self.c.create_task('staff', 'SEN-1', starts_at='2026-12-06T10:00', ends_at='2026-12-06T11:00',
                                 street='Synthetic Street 1', building='1', stairwell='A')
        self.c.link_need(tid, low, 'staff')
        self.c.propose(tid, 'staff')
        self.c.accept(tid, a, 'lead')
        self.c.start(tid, 'staff')
        self.c.break_pair(tid, a, 'staff')
        self.assertEqual(self.c.conn.execute('SELECT COUNT(*) FROM pair_escalations').fetchone()[0], 0)


class WithdrawTest(PointTestCase):
    def test_withdraw_unassigned_only_and_final(self):
        vid = self.volunteer()
        tid = self.point_task()
        self.c.propose(tid, 'staff')
        self.c.withdraw(tid, 'staff', 'time block began with nobody assigned')
        self.assertEqual(self.c.get_task(tid)['status'], 'withdrawn')
        self.assertNotIn(tid, [q['task']['id'] for q in self.c.queue()])
        for action in (lambda: self.c.propose(tid, 'staff'), lambda: self.c.accept(tid, vid, 'lead'),
                       lambda: self.c.withdraw(tid, 'staff', 'again')):
            with self.assertRaises(CoordinatorError):
                action()
        assigned = self.point_task()
        self.c.propose(assigned, 'staff')
        self.c.accept(assigned, vid, 'lead')
        with self.assertRaises(CoordinatorError):
            self.c.withdraw(assigned, 'staff', 'no')
        with self.assertRaises(CoordinatorError):
            self.c.withdraw(self.point_task(), 'staff', ' ')
        event = [e for e in self.c.audit_log(tid) if e['type'] == 'task.withdrawn'][0]
        self.assertEqual((event['actor'], event['payload']['status_from']), ('staff', 'proposed'))

    def test_withdrawn_round_releases_its_people_for_a_new_round(self):
        self.c.clock = lambda: datetime(2026, 12, 5, 9)
        (nid,) = self.c.register_needs('ewa', [person(1)])
        place = dict(street='Synthetic Street 1', building='1', stairwell='A')
        first = self.c.create_task('staff', 'SEN-1', starts_at='2026-12-05T10:00', ends_at='2026-12-05T11:00', **place)
        self.c.link_need(first, nid, 'staff')
        self.c.withdraw(first, 'staff', 'nobody took it')
        self.assertIn(f'registry {nid}', [r['source'] for r in self.c.pending_checks()])
        second = self.c.create_task('staff', 'SEN-1', starts_at='2026-12-05T12:00', ends_at='2026-12-05T13:00', **place)
        self.c.link_need(second, nid, 'staff')

    def test_older_point_file_gains_the_withdrawn_edge(self):
        self.c.conn.executescript("""
            DROP TRIGGER task_status_transition;
            CREATE TRIGGER task_status_transition BEFORE UPDATE OF status ON task_instances
            WHEN NEW.status != OLD.status AND (OLD.status || '>' || NEW.status) NOT IN ('open>proposed')
            BEGIN SELECT RAISE(ABORT, 'invalid task status transition'); END;
            DROP TABLE check_policies;
            PRAGMA user_version = 12;""")
        self.c.conn.close()
        self.c = Coordinator.open(self.db_path, clock=lambda: datetime(2026, 12, 6, 9, 30))
        self.assertEqual(self.c.conn.execute('PRAGMA user_version').fetchone()[0], db.SCHEMA_VERSION)
        tid = self.point_task()
        self.c.withdraw(tid, 'staff', 'upgrade check')
        self.assertIsNone(self.c.check_policy())


class BulkNeedsTest(PointTestCase):
    def test_bulk_load_is_validated_and_atomic(self):
        self.c.clock = lambda: datetime(2026, 12, 5, 9)
        with self.assertRaises(CoordinatorError):
            self.c.register_needs('ewa', [person(1), dict(person(2), age=200)])
        self.assertEqual(self.c.list_needs(), [])
        ids = self.c.register_needs('ewa', [person(1), person(2, checked=None)])
        self.assertEqual(len(ids), 2)
        # Unknown history escalates at once, exactly as single registration.
        self.assertEqual([e['need_id'] for e in self.c.escalations() if e.get('need_id')], [ids[1]])


class ScaleCliTest(PointTestCase):
    def cli(self, *args):
        out = io.StringIO()
        self.c.conn.close()
        with redirect_stdout(out):
            code = cli.run(['--db', self.db_path, *args])
        self.c = Coordinator.open(self.db_path, clock=lambda: datetime(2026, 12, 6, 9, 30))
        return code, out.getvalue()

    def test_report_adopt_show_and_withdraw(self):
        self.c.register_needs('ewa', [person(1, 'dependent', 8, True), person(2)])
        self.volunteer()
        tid = self.point_task()
        code, out = self.cli('scale-report')
        self.assertEqual(code, 0)
        self.assertIn('Recommendation:', out)
        self.assertIn('Nothing changes until a named staff member adopts', out)
        code, out = self.cli('check-policy')
        self.assertIn('No check policy adopted', out)
        code, _ = self.cli('adopt-check-policy', '--tiers', 'top:16:24,middle:10:48,low:0:72',
                           '--drop', 'ORD-3', '--as', 'lead Ewa')
        self.assertEqual(code, 0)
        self.assertEqual(self.c.check_policy()['adopted_by'], 'lead Ewa')
        self.assertEqual(self.cli('adopt-check-policy', '--tiers', 'top:16', '--as', 'x')[0], 2)
        self.assertEqual(self.cli('adopt-check-policy', '--from-report', '--as', 'lead Ewa')[0], 0)
        code, out = self.cli('check-policy')
        self.assertEqual(json.loads(out)['adopted_by'], 'lead Ewa')
        code, out = self.cli('withdraw', tid, '--reason', 'time passed', '--as', 'staff')
        self.assertEqual(code, 0)
        self.assertEqual(self.c.get_task(tid)['status'], 'withdrawn')


class ScaleWebTest(PointTestCase):
    def test_task_page_withdraws_and_needs_page_shows_the_policy(self):
        from tests.test_web import WebFlowTest
        from coordinator.web import make_app
        self.app = make_app(self.db_path, clock=lambda: datetime(2026, 12, 6, 9, 30))
        request = lambda *a: WebFlowTest.request(self, *a)
        tid = self.point_task()
        _, _, html = request('GET', f'/tasks/{tid}')
        self.assertIn('Withdraw', html)
        status, _, _ = request('POST', f'/tasks/{tid}/withdraw', {'actor': 'staff-ewa', 'reason': 'time passed'})
        self.assertTrue(status.startswith('303'), status)
        self.assertEqual(self.c.get_task(tid)['status'], 'withdrawn')
        _, _, html = request('GET', '/needs')
        self.assertIn('within 24 h (no check policy adopted)', html)
        self.c.adopt_check_policy('lead Ewa', TIERS, ['ORD-3'])
        _, _, html = request('GET', '/needs')
        self.assertIn('Check policy adopted by lead Ewa', html)
        self.assertIn('low (priority ≥0) every 72 h', html)
        self.assertIn('Paused in batch planning: ORD-3', html)
