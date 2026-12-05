"""Ticket 15: the six worked examples of spec §7 as acceptance tests.

Each example is played through the real service (batch planning where the
example asks "who goes where") and must give one unambiguous result.
All people, places and figures are synthetic.
"""
import json
import os
import random
from datetime import datetime

from coordinator.needs import priority_score
from coordinator.scale import scale_report
from coordinator.service import Coordinator, CoordinatorError, init_point
from tests.helpers import PointTestCase

PASSWORD = 'synthetic worked example passphrase'


class WorkedExamplesTest(PointTestCase):
    def setUp(self):
        super().setUp()
        self.now = datetime(2026, 12, 6, 9, 30)
        self.c.clock = lambda: self.now

    def at(self, *args):
        self.now = datetime(*args)

    def recommendation(self, tid):
        """(recommended volunteer, partner) from the latest batch proposal, or None."""
        ranking = json.loads(self.c.latest_proposal(tid)['ranking'])
        members = ranking['batch']['members']
        return tuple(members) if members else None

    def test_example_1_day_2_evening_frost(self):
        """Day 2, 18:00: SEN-2 ventilator (battery ~3 h), WAT-1 9th floor, INFO-2 desk.

        Result: nobody can go to SEN-2 (a trained pair is needed after dark and Anna is the only
        trained volunteer; staff relay it), nobody to WAT-1 (Anna's energy 2 blocks heavy work,
        Zofia cannot carry or climb, so Marek has no partner), Zofia takes the INFO-2 desk.
        Anna is held for SEN-2 rather than spent on the desk."""
        anna = self.volunteer(name='Anna synthetic', skills=['medical_nurse'], verified_skills=['medical_nurse'],
                              vetting='id_checked', own_resources={'torch': True})
        marek = self.volunteer(name='Marek synthetic', skills=['osp_member', 'driver'], vetting='id_checked',
                               own_resources={'torch': True, 'car': True, 'fuel_litres': 10})
        zofia = self.volunteer(name='Zofia synthetic', skills=['teacher'], vetting='id_checked',
                               can_carry_20kg=False, can_climb_10_floors=False)
        # Anna's 3 h in the cold today are recorded work, not a typed counter.
        self.at(2026, 12, 7, 10)
        earlier = self.point_task('WAT-2', starts_at='2026-12-07T10:00', ends_at='2026-12-07T13:00')
        self.c.propose(earlier, 'staff')
        self.c.accept(earlier, anna, 'lead')
        self.c.start(earlier, 'staff')
        self.at(2026, 12, 7, 13)
        self.c.complete(earlier, 'staff')
        self.at(2026, 12, 7, 18)
        self.assertEqual(self.c.fatigue_status(anna)['hours_in_cold_today'], 3)
        for vid, energy in ((anna, 2), (marek, 5), (zofia, 3)):
            self.c.check_in(vid, 'staff', energy)
        place = dict(street='Synthetic Street', building='B', stairwell='1')
        sen2 = self.c.create_task('staff', 'SEN-2', starts_at='2026-12-07T18:00', ends_at='2026-12-07T19:00',
                                  deadline='2026-12-07T21:00', **place)
        wat1 = self.c.create_task('staff', 'WAT-1', starts_at='2026-12-07T18:00', ends_at='2026-12-07T20:00', **place)
        desk = self.point_task('INFO-2', starts_at='2026-12-07T18:00', ends_at='2026-12-07T20:00')
        self.c.run_batches()

        self.assertIsNone(self.recommendation(sen2))
        self.assertEqual(self.c.check_eligibility(sen2).excluded[anna], ['pair: no eligible shift partner'])
        self.assertIsNone(self.recommendation(wat1))
        wat1_excluded = self.c.check_eligibility(wat1).excluded
        self.assertIn('pair: no eligible shift partner', wat1_excluded[marek])
        self.assertTrue(any(r.startswith('energy') for r in wat1_excluded[anna]))
        self.assertTrue(any(r.startswith('capacity') for r in wat1_excluded[zofia]))
        self.assertEqual(self.recommendation(desk), (zofia,))
        self.assertTrue(any(r.startswith('scarce skill') for r in self.c.check_eligibility(desk).excluded[anna]))
        # Proposals assign nobody.
        self.assertTrue(all(self.c.get_task(t)['assigned_volunteer_id'] is None for t in (sen2, wat1, desk)))

    def test_example_2_two_drivers_one_fuel_pool(self):
        """20 l shared, MED-2 dialysis (12 + 2 l) and LOG-1 donations (8 + 2 l).

        Result: MED-2 (K) gets the driver and reserves 14 l on acceptance; LOG-1 (W) stays
        open with a 4 l HQ fuel request, whatever order they are proposed in."""
        a = self.volunteer(skills=['driver'], own_resources={'car': True})
        b = self.volunteer(skills=['driver'], own_resources={'car': True})
        self.c.record_fuel('staff', 20)
        trip = dict(starts_at='2026-12-06T10:00', origin='Synthetic point', destination='Synthetic place')
        low = self.c.create_task('staff', 'LOG-1', route_fuel_litres=8, **trip)
        high = self.c.create_task('staff', 'MED-2', route_fuel_litres=12, **trip)
        self.c.run_batches()
        self.assertEqual(self.recommendation(high), (a,))
        self.assertIsNone(self.recommendation(low))
        self.assertEqual([(r['task_id'], r['shortage_ml']) for r in self.c.fuel_requests()], [(low, 4000)])
        self.c.accept(high, a, 'lead')
        self.assertEqual(self.c.fuel_balance()['reserved_litres'], 14)
        self.assertEqual(self.c.fuel_balance()['available_litres'], 6)
        self.assertEqual(self.c.check_eligibility(low).eligible, [])
        self.assertIn(b, self.c.check_eligibility(low).excluded)

    def test_example_3_trusted_but_unvetted_for_children(self):
        """Piotr: 3 days of reliable SEN-1 rounds, vetting id_checked. Result: not proposed for
        LOG-3 (needs background_checked); the task stays open and nobody else is invented."""
        piotr = self.volunteer(name='Piotr synthetic', skills=['teacher'], verified_skills=['teacher'],
                               vetting='id_checked')
        self.volunteer(name='Partner synthetic', vetting='id_checked')
        for day in (3, 4, 5):
            self.at(2026, 12, day, 10)
            past = self.c.create_task('staff', 'SEN-1', starts_at=f'2026-12-{day:02d}T10:00',
                                      ends_at=f'2026-12-{day:02d}T11:00', street='Synthetic', building='1',
                                      stairwell='A')
            self.c.propose(past, 'staff')
            self.c.accept(past, piotr, 'lead')
            self.c.start(past, 'staff')
            self.at(2026, 12, day, 11)
            self.c.complete(past, 'staff')
        self.at(2026, 12, 6, 9, 30)
        self.assertEqual(self.c.reliability(piotr)['reliability'], 1)
        tid = self.c.create_task('staff', 'LOG-3', starts_at='2026-12-06T10:00', origin='Synthetic point',
                                 destination='Synthetic school', deadline='2026-12-06T10:30')
        result = self.c.check_eligibility(tid)
        self.assertEqual(result.eligible, [])
        self.assertIn('vetting: id_checked is below required background_checked', result.excluded[piotr])
        self.assertEqual(json.loads(self.c.latest_proposal(tid)['candidates']), [])   # immediate proposal
        self.assertEqual(self.c.get_task(tid)['status'], 'open')
        with self.assertRaises(CoordinatorError):
            self.c.accept(tid, piotr, 'lead')

    def test_example_4_the_pair_breaks(self):
        """Halfway through a SEN-1 round one partner returns sick. Result: the round stops,
        done addresses stay done, the rest are not done (pair_broken) and the same task is back
        in the queue; addresses near 24 h unchecked go to the emergency relay; the remaining
        volunteer must return before any new work."""
        a, b = self.volunteer(vetting='id_checked'), self.volunteer(vetting='id_checked')
        tid = self.c.create_task('staff', 'SEN-1', starts_at='2026-12-06T10:00', ends_at='2026-12-06T12:00',
                                 street='Synthetic', building='12', stairwell='B')
        done = self.c.add_address(tid, 'staff', 'Synthetic flat 1', 9, '2026-12-05T12:00')
        overdue = self.c.add_address(tid, 'staff', 'Synthetic flat 2', 8, '2026-12-05T10:30')
        recent = self.c.add_address(tid, 'staff', 'Synthetic flat 3', 2, '2026-12-06T08:00')
        self.c.propose(tid, 'staff')
        self.c.accept(tid, a, 'lead')
        self.at(2026, 12, 6, 10)
        self.c.start(tid, 'staff')
        self.c.confirm_address(tid, done, 'staff')
        self.at(2026, 12, 6, 11)
        self.c.break_pair(tid, a, 'staff')
        self.assertEqual(self.c.get_task(tid)['status'], 'open')
        self.assertEqual({r['id']: r['outcome'] for r in self.c.addresses(tid)},
                         {done: 'done', overdue: 'not_done', recent: 'not_done'})
        self.assertEqual([r[0] for r in self.c.conn.execute('SELECT address_id FROM pair_escalations')], [overdue])
        self.assertIsNotNone(self.c.pending_return(b))
        self.assertIn(b, self.c.check_eligibility(tid).excluded)
        self.c.confirm_return(b, 'staff')
        self.assertIsNone(self.c.pending_return(b))

    def test_example_5_sync_conflict_between_points(self):
        """Point A: Mrs K checked 10:00. Point B's runner: not answering 11:30. Result: "not
        answering" wins and is an emergency relay at A; only services' confirmation clears it."""
        other = os.path.join(self._tmp.name, 'point-b.sqlite')
        init_point(other, 'PB', 'Point B synthetic')
        b = Coordinator.open(other, clock=lambda: self.now)
        self.addCleanup(b.conn.close)
        self.at(2026, 12, 6, 10)
        nid = self.c.register_need('ewa', name='Mrs K synthetic', address='Synthetic 12/4', category='welfare_check',
                                   health='vulnerable', age=82, floor=4, living_alone=True,
                                   last_checked_at='2026-12-06T10:00')
        self.c.record_visit(nid, 'ewa', 'checked')
        data, _ = self.c.export_sync('runner', PASSWORD)
        b.import_sync('receiver', data, PASSWORD)
        self.at(2026, 12, 6, 11, 30)
        b.record_visit(nid, 'jan', 'no_answer')
        data, _ = b.export_sync('runner', PASSWORD)
        self.c.import_sync('receiver', data, PASSWORD)
        self.assertEqual(self.c.get_need(nid)['status'], 'no_answer')
        cases = [e for e in self.c.escalations() if e.get('need_id') == nid]
        self.assertEqual([e['reason'] for e in cases], ['no_answer'])
        self.c.resolve_escalation(cases[0]['id'], 'lead', 'Synthetic: services confirmed follow-up')
        self.assertEqual([e for e in self.c.escalations() if e.get('need_id') == nid], [])

    def test_example_6_scale_10000_people_400_volunteers(self):
        """Result: keep the top tier daily, stretch both lower tiers to 72 h, drop ORD-3 and
        HEAT-4 first, and still 523 rounds a day go unwalked: relay and ask HQ for volunteers."""
        rng = random.Random(6)
        people = []
        for _ in range(10000):
            health = rng.choices(('none', 'vulnerable', 'dependent'), (50, 35, 15))[0]
            people.append((priority_score(health, rng.randint(65, 95), rng.randint(0, 10), rng.random() < 0.7)[0], None))
        windows = ('08:00-16:00', '09:00-17:00', '10:00-18:00', '12:00-20:00', '08:00-20:00', '14:00-22:00')
        volunteers = [{'availability': [windows[i % 6]], 'cold_tolerance_hours': (2, 3, 4, 4, 4)[i % 5]}
                      for i in range(400)]
        report = scale_report(people, volunteers)
        rec = report['recommendation']
        fitting = [s['step'] for s in report['steps'] if s['fits']]
        self.assertEqual(fitting, [])
        self.assertEqual(rec['step'], 'middle tier every 72 h')
        self.assertEqual(rec['policy'], {
            'tiers': [{'name': 'top', 'min_priority': 16, 'hours': 24},
                      {'name': 'middle', 'min_priority': 10, 'hours': 72},
                      {'name': 'low', 'min_priority': 0, 'hours': 72}],
            'dropped_types': ['ORD-3', 'HEAT-4']})
        self.assertFalse(rec['fits'])
        self.assertEqual(rec["unserved_rounds_per_day"], 523)
        self.assertIn('request volunteers from HQ', rec['action'])
        # The order of the ladder is fixed: drop first, then stretch from the bottom tier up.
        self.assertEqual([s['step'] for s in report['steps']][:3],
                         ['all tiers daily', 'drop ORD-3 and HEAT-4', 'low tier every 48 h'])

    def test_example_6_adopting_the_policy_is_a_named_decision(self):
        """Until staff adopt it, everyone escalates after 24 h; afterwards a low-tier person
        escalates only after their 72 h, and top priority still after 24 h."""
        rows = [dict(name=f'Synthetic {k}', address=f'Synthetic Street 1, stairwell A, flat {k}',
                     category='welfare_check', health=h, age=70, floor=f, living_alone=alone,
                     last_checked_at='2026-12-05T08:00')
                for k, (h, f, alone) in enumerate((('dependent', 8, True), ('none', 1, False)))]
        self.at(2026, 12, 5, 9)
        top, low = self.c.register_needs('ewa', rows)
        self.assertEqual(self.c.check_interval_hours(self.c.get_need(low)['priority']), 24)
        self.c.adopt_check_policy('lead Ewa', [{'name': 'top', 'min_priority': 16, 'hours': 24},
                                              {'name': 'middle', 'min_priority': 10, 'hours': 72},
                                              {'name': 'low', 'min_priority': 0, 'hours': 72}],
                                  ['ORD-3', 'HEAT-4'], note='from the scale report')
        self.at(2026, 12, 6, 9)       # 25 h after the last check
        reasons = {e['need_id']: e['reason'] for e in self.c.escalations() if e.get('need_id')}
        self.assertEqual(reasons, {top: 'unchecked >24h'})
        self.at(2026, 12, 8, 9)       # 73 h
        reasons = {e['need_id']: e['reason'] for e in self.c.escalations() if e.get('need_id')}
        self.assertEqual(reasons, {top: 'unchecked >24h', low: 'unchecked >72h'})
        adopted = [e for e in self.c.audit_log() if e['type'] == 'check_policy.adopted']
        self.assertEqual(adopted[0]['actor'], 'lead Ewa')
