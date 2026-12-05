"""Ticket 14: paper fallback. Real SQLite files, the real service and the WSGI app.

Each checkbox of the ticket has its own test class:
  PrintTest        rosters (with pairs), route sheets and pending checks print in black and white
  SameStateTest    re-entered confirmations give the state live entry gives
  BreachTest       limit breaches discovered on re-entry are flagged
"""
import contextlib
import io
import os
import re
import tempfile
import unittest
from datetime import datetime, timedelta

from coordinator import cli
from coordinator.service import Coordinator, CoordinatorError, init_point
from coordinator.web import STYLE, make_app
from tests import test_web
from tests.helpers import PointTestCase, volunteer_fields

DAY = '2026-12-06'


def at(hhmm, day=DAY):
    return datetime.fromisoformat(f'{day}T{hhmm}')


class Point:
    """One point database with a settable clock."""

    def __init__(self, tmp, name):
        self.path = os.path.join(tmp, f'{name}.sqlite')
        init_point(self.path, 'PT', 'Test point')
        self.now = at('09:00')
        self.c = Coordinator.open(self.path, clock=lambda: self.now)

    def volunteer(self, **kw):
        return self.c.register_volunteer('staff', **volunteer_fields(**kw))


# -- scenarios: (setup, live close kwargs) shared by live and paper points ------
def heavy_pair_round(p):
    """WAT-1 heavy pair round, 4 h in the cold; checked-in energy matters afterwards."""
    a, b = p.volunteer(), p.volunteer()
    for v in (a, b):
        p.c.check_in(v, 'staff', 5)
    tid = p.c.create_task('staff', 'WAT-1', starts_at=f'{DAY}T10:00', ends_at=f'{DAY}T14:00',
                          street='Synthetic', building='1', stairwell='A')
    p.c.propose(tid, 'staff')
    p.c.accept(tid, a, 'lead')
    follow = p.c.create_task('staff', 'SEN-4', starts_at=f'{DAY}T14:30', ends_at=f'{DAY}T14:50',
                             street='Synthetic', building='2', stairwell='B')
    return tid, follow, dict(outcome='done', returned='14:00')


def driver_trip(p):
    """MED-2 with personal and shared fuel; the next trip's fuel cap depends on settlement."""
    d = p.volunteer(skills=['driver'], own_resources={'car': True, 'fuel_litres': 5})
    p.volunteer(skills=['driver'], own_resources={'car': True})
    p.c.record_fuel('staff', 20)
    tid = p.c.create_task('staff', 'MED-2', starts_at=f'{DAY}T10:00', origin='Point',
                          destination='Hospital', route_fuel_litres=12, reserve_fuel_litres=2)
    p.c.propose(tid, 'staff')
    p.c.accept(tid, d, 'lead')
    follow = p.c.create_task('staff', 'LOG-1', starts_at=f'{DAY}T13:00', origin='Point',
                             destination='Depot', route_fuel_litres=14, reserve_fuel_litres=2)
    return tid, follow, dict(outcome='done', returned='11:30', fuel='9.5')


def checked_round(p):
    """SEN-1 pair round with a registry person last checked yesterday 12:00."""
    a, b = p.volunteer(vetting='id_checked'), p.volunteer(vetting='id_checked')
    nid = p.c.register_need('staff', name='Synthetic Person', address='Synthetic 12 / 3',
                            category='welfare_check', health='dependent', age=82, floor=8,
                            living_alone=True, last_checked_at='2026-12-05T12:00', check_type='SEN-1')
    tid = p.c.create_task('staff', 'SEN-1', starts_at=f'{DAY}T10:00', ends_at=f'{DAY}T11:00',
                          street='Synthetic', building='12', stairwell='A')
    p.c.link_need(tid, nid, 'staff')
    p.c.propose(tid, 'staff')
    p.c.accept(tid, a, 'lead')
    return tid, None, dict(outcome='done', returned='11:00')


def unanswered_round(p):
    """Same round, but nobody answered: not done, escalated, back in the queue."""
    tid, _, _ = checked_round(p)
    return tid, None, dict(outcome='not_done', returned='10:50', reason='no answer at the door')


SCENARIOS = {'heavy pair round (fatigue)': heavy_pair_round, 'driver trip (fuel)': driver_trip,
             'checked round (escalation avoided)': checked_round,
             'unanswered round (escalation raised)': unanswered_round}


def snapshot(p, tid, follow):
    """Everything live entry decides, read through the service at one clock."""
    c, rows = p.c, lambda sql, *a: [tuple(r) for r in c.conn.execute(sql, a)]
    vids = [v.id for v in c.list_volunteers()]
    state = {
        'task': tuple(c.get_task(tid))[:3] + (c.get_task(tid)['assigned_volunteer_id'],),
        'outcomes': rows('SELECT volunteer_id, outcome, reason, closed_at FROM task_outcomes ORDER BY id'),
        'checkouts': rows('SELECT volunteer_id, checked_out_at, expected_return_at FROM checkouts ORDER BY id'),
        'returns': rows('SELECT assignment_id, at FROM volunteer_returns ORDER BY assignment_id'),
        'fatigue': {v: c.fatigue_status(v) for v in vids},
        'energy': {v: c.energy_at(v, p.now) for v in vids},
        'reliability': {v: c.reliability(v) for v in vids},
        'fuel': [c.fuel_balance()] + [c.fuel_balance(v) for v in vids],
        'settlements': rows('SELECT * FROM fuel_settlements ORDER BY reservation_id'),
        'visits': rows('SELECT need_id, result, at FROM need_visits ORDER BY id'),
        'needs': [(n['id'], n['last_checked_at'], n['status']) for n in c.list_needs()],
        'address_outcomes': rows('SELECT address_id, outcome, reason, at FROM address_outcomes ORDER BY id'),
        # Relay entries compared by when they were raised; ids follow insertion order.
        'escalations': sorted((e['at'], e['source'], e.get('need_id') or '', e.get('task_id') or '', e['reason'])
                              for e in c.escalations()),
        'active_alerts': [(a['level'], a['due_at']) for a in c.active_alerts()],
        'queue': [(q['task']['id'], q['times_not_done'], q['last_not_done_reason']) for q in c.queue()],
    }
    if follow:
        r = c.check_eligibility(follow)
        state['follow_up'] = ([v.id for v in r.eligible], r.excluded)
    return state


class PointsCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.n = 0

    def tearDown(self):
        self.tmp.cleanup()

    def point(self):
        self.n += 1
        return Point(self.tmp.name, f'p{self.n}')


class SameStateTest(PointsCase):
    """Checkbox 2: a re-entered confirmation equals a live one, caps and escalations included."""

    def run_pair(self, scenario, started_live):
        live, paper = self.point(), self.point()
        tid, follow, close = scenario(live)
        self.assertEqual(scenario(paper)[0], tid)
        # Live: check-out at 10:00 and confirmation at the return time.
        live.now = at('10:00')
        live.c.start(tid, 'staff')
        live.now = at(close['returned'])
        if close['outcome'] == 'done':
            live.c.complete(tid, 'staff', close.get('fuel'))
        else:
            live.c.mark_not_done(tid, 'staff', close['reason'], close.get('fuel'))
        # Paper: the laptop goes off (after check-out, or before it); restart at 15:00.
        if started_live:
            paper.now = at('10:00')
            paper.c.start(tid, 'staff')
        live.now = paper.now = at('15:00')
        for p in (live, paper):      # the watcher: live it never stops, on paper it runs at restart
            p.c.check_overdue()
            p.c.check_needs()
        result = paper.c.reenter_confirmation(
            tid, 'staff', close['outcome'], returned_at=f"{DAY}T{close['returned']}",
            reason=close.get('reason', ''), checked_out_at=None if started_live else f'{DAY}T10:00',
            fuel_used_litres=close.get('fuel'), paper_ref='sheet 3')
        self.assertEqual(result['breaches'], [])
        live.now = paper.now = at('16:00')
        return snapshot(live, tid, follow), snapshot(paper, tid, follow), result

    def test_paper_reentry_matches_live_entry(self):
        for name, scenario in SCENARIOS.items():
            for started_live in (False, True):
                with self.subTest(name, started_live=started_live):
                    live, paper, _ = self.run_pair(scenario, started_live)
                    for key in live:
                        self.assertEqual(paper[key], live[key], key)

    def test_caps_and_escalations_actually_engage(self):
        # Guard against a vacuous comparison: each scenario changes the state it targets.
        live, paper, _ = self.run_pair(heavy_pair_round, False)
        self.assertEqual(paper['fatigue']['PT-V0001']['hours_in_cold_today'], 4.0)
        self.assertIn('rest:', str(paper['follow_up'][1]['PT-V0001']))
        live, paper, _ = self.run_pair(driver_trip, False)
        self.assertEqual(paper['fuel'][0]['held_litres'], 15.5)   # 9.5 l: 5 personal, 4.5 shared
        self.assertEqual(paper['fuel'][1]['held_litres'], 0)
        self.assertIn('fuel:', str(paper['follow_up'][1]['PT-V0001']))
        live, paper, result = self.run_pair(checked_round, True)
        self.assertEqual(paper['escalations'], [])
        self.assertEqual(paper['needs'][0][1], f'{DAY}T11:00:00')
        self.assertTrue(result['superseded_alerts'])         # raised on restart, cleared by the paper return
        self.assertTrue(result['superseded_escalations'])    # '>24 h' raised on restart, check was in time
        live, paper, _ = self.run_pair(unanswered_round, False)
        # Nobody answered, so the person stays unchecked and the 24 h watcher escalates too.
        self.assertEqual([e[4] for e in paper['escalations']], ['no answer', 'no_answer', 'unchecked >24h'])
        self.assertEqual(paper['queue'][0][1:], (1, 'no answer at the door'))

    def test_late_paper_check_keeps_the_escalation(self):
        p = self.point()
        tid, _, _ = checked_round(p)
        p.now = at('15:00')
        p.c.check_needs()
        result = p.c.reenter_confirmation(tid, 'staff', 'done', checked_out_at=f'{DAY}T12:10',
                                          returned_at=f'{DAY}T12:40')
        self.assertEqual(result['superseded_escalations'], [])
        self.assertIn('unchecked >24h', [e['reason'] for e in p.c.escalations()])

    def test_reentry_is_audited_and_validated(self):
        p = self.point()
        tid, _, _ = heavy_pair_round(p)
        p.now = at('15:00')
        for kwargs, message in [
                (dict(returned_at=f'{DAY}T16:00', checked_out_at=f'{DAY}T10:00'), 'future'),
                (dict(returned_at=f'{DAY}T14:00'), 'refusal'),
                (dict(returned_at=f'{DAY}T09:59', checked_out_at=f'{DAY}T10:00'), 'after the check-out'),
                (dict(returned_at=f'{DAY}T14:00', checked_out_at=f'{DAY}T08:00'), 'before the assignment')]:
            with self.assertRaisesRegex(CoordinatorError, message):
                p.c.reenter_confirmation(tid, 'staff', 'done', **kwargs)
        with self.assertRaisesRegex(CoordinatorError, 'reason'):
            p.c.reenter_confirmation(tid, 'staff', 'not_done', returned_at=f'{DAY}T14:00',
                                     checked_out_at=f'{DAY}T10:00')
        with self.assertRaisesRegex(CoordinatorError, 'staff name'):
            p.c.reenter_confirmation(tid, '', 'done', returned_at=f'{DAY}T14:00', checked_out_at=f'{DAY}T10:00')
        self.assertEqual(p.c.get_task(tid)['status'], 'assigned')
        p.c.reenter_confirmation(tid, 'staff-ewa', 'done', returned_at=f'{DAY}T14:00',
                                 checked_out_at=f'{DAY}T10:00', paper_ref='sheet 7')
        events = [e for e in p.c.audit_log(tid) if e['type'] in ('task.started', 'task.done', 'paper.reentered')]
        self.assertEqual([e['type'] for e in events], ['task.started', 'task.done', 'paper.reentered'])
        self.assertEqual(events[0]['payload']['source'], 'paper')
        self.assertEqual([e['occurred_at'] for e in events[:2]], [f'{DAY}T10:00:00', f'{DAY}T14:00:00'])
        self.assertEqual(events[2]['occurred_at'], f'{DAY}T15:00:00')   # when staff entered it
        self.assertEqual(p.c.paper_reentries()[0]['paper_ref'], 'sheet 7')
        with self.assertRaisesRegex(CoordinatorError, 'is done'):
            p.c.reenter_confirmation(tid, 'staff', 'done', returned_at=f'{DAY}T14:00')
        with self.assertRaises(Exception):
            p.c.conn.execute('DELETE FROM paper_reentries')

    def test_failed_reentry_changes_nothing(self):
        p = self.point()
        tid, _, _ = driver_trip(p)
        p.now = at('15:00')
        before = snapshot(p, tid, None)
        events = len(p.c.audit_log())
        with self.assertRaises(CoordinatorError):
            p.c.reenter_confirmation(tid, 'staff', 'done', checked_out_at=f'{DAY}T10:00',
                                     returned_at=f'{DAY}T11:00', fuel_used_litres='lots')
        self.assertEqual(snapshot(p, tid, None), before)
        self.assertEqual(len(p.c.audit_log()), events)
        self.assertEqual(p.c.get_task(tid)['status'], 'assigned')


class BreachTest(PointsCase):
    """Checkbox 3: work that broke a limit on paper is recorded as it happened and flagged."""

    def test_cold_shift_overrun_is_flagged(self):
        p = self.point()
        tid, _, _ = heavy_pair_round(p)
        p.now = at('18:00')
        r = p.c.reenter_confirmation(tid, 'staff', 'done', checked_out_at=f'{DAY}T10:00',
                                     returned_at=f'{DAY}T15:30')
        rules = {(b['volunteer_id'], b['rule']) for b in r['breaches']}
        self.assertEqual({('PT-V0001', 'cold per shift'), ('PT-V0002', 'cold per shift')} - rules, set())
        self.assertEqual(p.c.get_task(tid)['status'], 'done')     # recorded, not refused
        self.assertEqual(p.c.fatigue_status('PT-V0001')['hours_in_cold_today'], 5.5)
        flagged = [e for e in p.c.audit_log() if e['type'] == 'paper.limit_breach']
        self.assertEqual(len(flagged), len(r['breaches']))
        self.assertEqual(len(p.c.paper_breaches()), len(r['breaches']))

    def test_energy_limit_live_would_have_blocked_is_flagged(self):
        p = self.point()
        tid, _, _ = heavy_pair_round(p)
        p.now = at('09:30')
        p.c.check_in('PT-V0002', 'staff', 2)
        with self.assertRaisesRegex(CoordinatorError, 'energy'):
            p.c.start(tid, 'staff')                  # live entry refuses the check-out
        p.now = at('18:00')
        r = p.c.reenter_confirmation(tid, 'staff', 'done', checked_out_at=f'{DAY}T10:00',
                                     returned_at=f'{DAY}T14:00')
        self.assertEqual([(b['volunteer_id'], b['rule']) for b in r['breaches']], [('PT-V0002', 'energy')])

    def test_hours_cap_and_availability_are_flagged(self):
        p = self.point()
        a = p.volunteer(availability=['08:00-20:00'])
        tid = p.c.create_task('staff', 'INFO-2', starts_at=f'{DAY}T09:00', ends_at=f'{DAY}T17:00')
        p.c.propose(tid, 'staff')
        p.c.accept(tid, a, 'lead')
        p.now = at('23:30')
        r = p.c.reenter_confirmation(tid, 'staff', 'done', checked_out_at=f'{DAY}T09:00',
                                     returned_at=f'{DAY}T21:30')
        self.assertEqual({b['rule'] for b in r['breaches']}, {'hours', 'availability', 'overdue'})

    def test_overdue_return_raises_alerts_at_their_due_times(self):
        p = self.point()
        tid, _, _ = checked_round(p)
        p.now = at('15:00')
        r = p.c.reenter_confirmation(tid, 'staff', 'done', checked_out_at=f'{DAY}T10:00',
                                     returned_at=f'{DAY}T12:15')
        alerts = [tuple(x) for x in p.c.conn.execute(
            'SELECT volunteer_id, level, raised_at FROM alerts ORDER BY id')]
        self.assertEqual(alerts, [('PT-V0001', 'point_lead', f'{DAY}T11:30:00'),
                                  ('PT-V0001', 'emergency_services', f'{DAY}T12:00:00'),
                                  ('PT-V0002', 'point_lead', f'{DAY}T11:30:00'),
                                  ('PT-V0002', 'emergency_services', f'{DAY}T12:00:00')])
        self.assertEqual(p.c.active_alerts(), [])
        self.assertEqual({b['rule'] for b in r['breaches']}, {'overdue'})

    def test_fuel_beyond_reservation_is_settled_and_flagged(self):
        p = self.point()
        tid, _, _ = driver_trip(p)
        p.now = at('10:00')
        p.c.start(tid, 'staff')
        p.now = at('11:00')
        with self.assertRaisesRegex(CoordinatorError, 'exceeds reservation'):
            p.c.complete(tid, 'staff', 16)          # live entry refuses
        p.now = at('15:00')
        r = p.c.reenter_confirmation(tid, 'staff', 'done', returned_at=f'{DAY}T11:00', fuel_used_litres=16)
        self.assertEqual([(b['volunteer_id'], b['rule']) for b in r['breaches']], [('PT-V0001', 'fuel')])
        self.assertIn('16 l', r['breaches'][0]['detail'])
        # 14 l reserved (5 personal + 9 shared) was spent; the 2 l over comes off the driver.
        self.assertEqual(p.c.fuel_balance()['held_litres'], 11)
        self.assertEqual(p.c.fuel_balance('PT-V0001')['held_litres'], -2)
        self.assertEqual(p.c.fuel_balance()['reserved_litres'], 0)


class PrintTest(PointTestCase):
    """Checkbox 1: rosters with pairs, route sheets and pending checks print legibly in black and white."""
    request = test_web.WebFlowTest.request

    def setUp(self):
        super().setUp()
        self.now = at('09:00')
        self.c.clock = lambda: self.now
        self.app = make_app(self.db_path, clock=lambda: self.now)
        self.a = self.volunteer(name='Anna Pair', vetting='id_checked', contact='600-111-222')
        self.b = self.volunteer(name='Bartek Pair', vetting='id_checked')
        self.nid = self.c.register_need('staff', name='Synthetic Person', address='Synthetic 12 / 3',
                                        category='welfare_check', health='dependent', age=82, floor=8,
                                        living_alone=True, last_checked_at='2026-12-05T20:00', check_type='SEN-1')
        self.c.register_need('staff', name='Other Person', address='Synthetic 14', category='welfare_check',
                             health='none', age=70, floor=1, living_alone=True,
                             last_checked_at='2026-12-05T18:00', check_type='SEN-1')
        self.tid = self.c.create_task('staff', 'SEN-1', starts_at=f'{DAY}T10:00', ends_at=f'{DAY}T11:00',
                                      street='Synthetic', building='12', stairwell='A')
        self.c.link_need(self.tid, self.nid, 'staff')
        self.c.propose(self.tid, 'staff')
        self.c.accept(self.tid, self.a, 'lead')

    def assert_black_and_white(self, html):
        self.assertIn('@media print', html)
        body = re.sub(r'<style>.*?</style>', '', html, flags=re.S)
        self.assertNotRegex(body, r'(?i)style=|color|background|<img|<script')
        self.assertNotIn('<form', body.split('</nav>')[-1])   # nothing to fill on screen in a print view

    def test_print_stylesheet_is_black_and_white(self):
        rules = STYLE.split('@media print', 1)[1]
        for rule in ('nav,form,button', 'color:#000!important', 'background:#fff!important',
                     'td,th{border:1px solid #000}', '.err{border:2px solid #000'):
            self.assertIn(rule, rules)

    def test_roster_shows_pairs_contacts_limits_and_write_in_columns(self):
        status, _, html = self.request('GET', '/print/roster')
        self.assertTrue(status.startswith('200'), status)
        self.assert_black_and_white(html)
        self.assertIn('PAIR: PT-V0001 Anna Pair (600-111-222)<br>PT-V0002 Bartek Pair', html)
        for column in ('Out at (paper)', 'Back at', 'Done / not done', 'Reason', 'Staff initials',
                       'Shift pairs', 'Limits to keep on paper', 'Cold today (h)'):
            self.assertIn(column, html)
        self.assertEqual(html.count("<td class='write'></td>"), 5)
        self.assertIn('PT-V0001 + PT-V0002', html)             # the fixed shift pair

    def test_route_sheet_has_crew_and_paper_fields_but_no_private_data(self):
        status, _, html = self.request('GET', f'/tasks/{self.tid}/route')
        self.assertTrue(status.startswith('200'), status)
        self.assert_black_and_white(html)
        self.assertIn('Crew: PT-V0001 Anna Pair + PT-V0002 Bartek Pair', html)
        self.assertIn('Synthetic Person', html)
        self.assertIn('Visit result (checked / no answer / unwell / beyond competence)', html)
        self.assertIn('DONE / NOT DONE', html)
        for secret in ('dependent', '82', 'living_alone', 'priority', '/audit', '/needs', '600-111-222'):
            self.assertNotIn(secret, html)

    def test_pending_checks_oldest_first_with_due_times_and_relay(self):
        status, _, html = self.request('GET', '/print/pending')
        self.assertTrue(status.startswith('200'), status)
        self.assert_black_and_white(html)
        self.assertLess(html.index('Other Person'), html.index('Synthetic Person'))
        self.assertIn('2026-12-06T18:00', html)                # due 24 h after the last check
        self.assertIn(self.tid, html)
        self.assertIn('registry PT-N0002', html)
        self.assertIn('Emergency services relay (open)', html)
        self.assertNotIn('dependent', html)

    def test_every_working_view_carries_the_print_stylesheet(self):
        for path in ('/tasks', f'/tasks/{self.tid}', '/queue', '/volunteers', '/audit', '/needs',
                     '/fuel', '/procedures', '/agent', '/voice', '/sync', '/paper', '/volunteer-needs'):
            with self.subTest(path):
                status, _, html = self.request('GET', path)
                self.assertTrue(status.startswith('200'), status)
                self.assertIn('@media print{nav,form,button', html)

    def test_web_reentry_flags_and_lists_breaches(self):
        self.now = at('15:00')
        status, _, html = self.request('POST', f'/paper/{self.tid}/reenter', dict(
            actor='staff-ewa', checked_out_at=f'{DAY}T10:00', returned_at=f'{DAY}T12:15',
            outcome='done', paper_ref='sheet 1'))
        self.assertTrue(status.startswith('200'), status)
        self.assertIn('limit breach(es) flagged', html)
        self.assertIn('overdue', html)
        self.assertEqual(self.c.get_task(self.tid)['status'], 'done')
        html = self.request('GET', '/paper')[2]
        self.assertIn('sheet 1', html)
        self.assertIn('Nothing awaiting confirmation', html)
        status, _, html = self.request('POST', f'/paper/{self.tid}/reenter', dict(
            actor='staff-ewa', returned_at=f'{DAY}T12:15', outcome='done'))
        self.assertTrue(status.startswith('400'), status)
        self.assertIn('is done', html)


class CliTest(PointsCase):
    def test_cli_reentry_prints_breaches(self):
        now = datetime.now().replace(second=0, microsecond=0)
        p = self.point()
        p.now = now - timedelta(hours=4)          # assigned before the laptop went off
        vid = p.volunteer()
        tid = p.c.create_task('staff', 'INFO-2', starts_at=(now - timedelta(hours=3)).isoformat(),
                              ends_at=(now - timedelta(hours=2)).isoformat())
        p.c.propose(tid, 'staff')
        p.c.accept(tid, vid, 'lead')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.run(['--db', p.path, 'reenter', tid, 'done', '--as', 'staff', '--paper-ref', 'sheet 2',
                            '--checked-out-at', (now - timedelta(hours=3)).isoformat(),
                            '--returned-at', (now - timedelta(minutes=10)).isoformat()])
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn(f'{tid} re-entered from paper as done; now done', out.getvalue())
        self.assertIn(f'LIMIT BREACH {vid}: returned', out.getvalue())

if __name__ == '__main__':
    unittest.main()
