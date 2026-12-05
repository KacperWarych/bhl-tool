import json
import sqlite3
import unittest
from datetime import datetime

from coordinator.catalog import CATALOG
from coordinator.eligibility import fits_availability
from coordinator.service import GENERATOR, CoordinatorError
from tests.helpers import FIXED_NOW, PointTestCase


class EligibilityTest(PointTestCase):
    def proposed_ids(self, tid):
        pid = self.c.propose(tid, "staff-ewa")
        return json.loads(self.c.conn.execute(
            "SELECT candidates FROM proposals WHERE id = ?", (pid,)).fetchone()[0])

    def test_missing_required_skill_is_not_proposed(self):
        cook = self.volunteer(name="Cook", skills=["kitchen"])
        other = self.volunteer(name="No kitchen", skills=["driver"])
        tid = self.point_task("FOOD-3")
        self.assertEqual(self.proposed_ids(tid), [cook])
        reasons = self.c.check_eligibility(tid).excluded[other]
        self.assertTrue(any(r.startswith("skill:") for r in reasons))

    def test_unverified_gating_skill_is_not_proposed(self):
        verified = self.volunteer(name="Nurse", skills=["medical_nurse"], verified_skills=["medical_nurse"])
        unverified = self.volunteer(name="Says nurse", skills=["medical_nurse"])
        tid = self.point_task("MED-5")
        self.assertEqual(self.proposed_ids(tid), [verified])
        self.assertIn("not verified", self.c.check_eligibility(tid).excluded[unverified][0])

    def test_vetting_below_required_is_not_proposed(self):
        # Worked example 3: Piotr is reliable but only id_checked; LOG-3 needs background_checked.
        piotr = self.volunteer(name="Piotr", skills=["teacher"], verified_skills=["teacher"],
                               vetting="id_checked")
        vetted = self.volunteer(name="Vetted teacher", skills=["teacher"], verified_skills=["teacher"],
                                vetting="background_checked")
        tid = self.c.create_task("staff-ewa", "LOG-3", starts_at="2026-12-06T10:00",
                                 origin="School 5", destination="Heating point")
        partner = self.volunteer(skills=['teacher'], verified_skills=['teacher'], vetting='background_checked')
        self.assertEqual(self.proposed_ids(tid), [vetted, partner])
        self.assertIn("vetting: id_checked is below required background_checked",
                      self.c.check_eligibility(tid).excluded[piotr])

    def test_vetting_gate_for_med1(self):
        self.volunteer(vetting="id_checked")
        ok = self.volunteer(vetting="vouched_by_org")
        tid = self.c.create_task("staff-ewa", "MED-1", starts_at="2026-12-06T10:00",
                                 origin="Pharmacy", destination="Lipowa 3")
        partner = self.volunteer(vetting='vouched_by_org')
        self.assertEqual(self.proposed_ids(tid), [ok, partner])

    def test_driver_task_needs_skill_and_car(self):
        self.volunteer(skills=["driver"])
        driver = self.volunteer(skills=["driver"], own_resources={"car": True, "fuel_litres": 10})
        tid = self.c.create_task("staff-ewa", "MED-2", starts_at="2026-12-06T09:00",
                                 origin="A", destination="B", route_fuel_litres=3)
        self.assertEqual(self.proposed_ids(tid), [driver])

    def test_heavy_task_needs_declared_capacity(self):
        self.volunteer(can_carry_20kg=False)
        self.volunteer(can_climb_10_floors=False)
        fit = self.volunteer()
        tid = self.c.create_task("staff-ewa", "WAT-1", starts_at="2026-12-06T12:00",
                                 ends_at="2026-12-06T14:00", street="W", building="1", stairwell="A")
        partner = self.volunteer()
        self.assertEqual(self.proposed_ids(tid), [fit, partner])

    def test_availability_window(self):
        self.volunteer(availability=["06:00-09:00"])
        ok = self.volunteer(availability=["08:00-12:00", "18:00-22:00"])
        self.assertEqual(self.proposed_ids(self.point_task()), [ok])
        night = [datetime(2026, 12, 6, 1, 0), datetime(2026, 12, 6, 3, 0)]
        self.assertTrue(fits_availability(["22:00-06:00"], *night))
        self.assertFalse(fits_availability(["22:00-02:00"], *night))

    def test_anyone_task_proposes_everybody_in_stable_order(self):
        ids = [self.volunteer(name=f"V{i}") for i in range(3)]
        self.assertEqual(self.proposed_ids(self.point_task()), ids)

    def test_no_candidates_leaves_task_open(self):
        tid = self.point_task("INFO-5")
        self.volunteer()
        self.assertEqual(self.proposed_ids(tid), [])
        self.assertEqual(self.c.get_task(tid)["status"], "open")


class HumanAcceptanceTest(PointTestCase):
    def test_proposal_assigns_nobody(self):
        self.volunteer()
        tid = self.point_task()
        self.c.propose(tid, "staff-ewa")
        t = self.c.get_task(tid)
        self.assertEqual((t["status"], t["assigned_volunteer_id"]), ("proposed", None))
        self.assertEqual(self.c.conn.execute("SELECT COUNT(*) FROM assignments").fetchone()[0], 0)

    def test_acceptance_assigns_and_writes_audit_entry(self):
        vid = self.volunteer()
        tid = self.point_task()
        pid = self.c.propose(tid, "staff-ewa")
        self.c.accept(tid, vid, "lead-jan")
        t = self.c.get_task(tid)
        self.assertEqual((t["status"], t["assigned_volunteer_id"]), ("assigned", vid))
        a = self.c.conn.execute("SELECT * FROM assignments").fetchone()
        self.assertEqual((a["proposed_by"], a["accepted_by"], a["accepted_at"], a["proposal_id"]),
                         (GENERATOR, "lead-jan", FIXED_NOW.isoformat(), pid))
        proposed, assigned = [e for e in self.c.audit_log(tid) if e["type"] != "task.created"]
        self.assertEqual(proposed["type"], "task.proposed")
        self.assertEqual((proposed["actor"], proposed["payload"]["proposed_by"]), ("staff-ewa", GENERATOR))
        self.assertEqual(assigned["type"], "task.assigned")
        self.assertEqual(assigned["actor"], "lead-jan")
        self.assertEqual(assigned["occurred_at"], FIXED_NOW.isoformat())
        self.assertEqual(assigned["payload"], {"volunteer_id": vid, "proposal_id": pid,
                                               "proposed_by": GENERATOR, "accepted_by": "lead-jan"})

    def test_cannot_accept_without_proposal_or_outside_it(self):
        good = self.volunteer(skills=["kitchen"])
        bad = self.volunteer()
        tid = self.point_task("FOOD-3")
        with self.assertRaises(CoordinatorError):
            self.c.accept(tid, good, "lead-jan")  # nothing proposed yet
        self.c.propose(tid, "staff-ewa")
        with self.assertRaises(CoordinatorError):
            self.c.accept(tid, bad, "lead-jan")   # not a candidate
        with self.assertRaises(CoordinatorError):
            self.c.accept(tid, good, "")          # no human named
        self.assertEqual(self.c.get_task(tid)["status"], "proposed")

    def test_acceptance_rechecks_eligibility(self):
        vid = self.volunteer(skills=["kitchen"])
        tid = self.point_task("FOOD-3")
        self.c.propose(tid, "staff-ewa")
        with self.c.conn:
            self.c.conn.execute("DELETE FROM volunteer_skills WHERE volunteer_id = ?", (vid,))
        with self.assertRaises(CoordinatorError):
            self.c.accept(tid, vid, "lead-jan")

    def test_cannot_accept_twice(self):
        a, b = self.volunteer(), self.volunteer()
        tid = self.point_task()
        self.c.propose(tid, "staff-ewa")
        self.c.accept(tid, a, "lead-jan")
        with self.assertRaises(CoordinatorError):
            self.c.accept(tid, b, "lead-jan")

    def test_volunteer_assigned_to_overlapping_task_is_not_proposed(self):
        busy, free = self.volunteer(name="Busy"), self.volunteer(name="Free")
        first = self.point_task(starts_at="2026-12-06T10:00", ends_at="2026-12-06T12:00")
        self.c.propose(first, "staff-ewa")
        self.c.accept(first, busy, "lead-jan")
        overlap = self.point_task(starts_at="2026-12-06T11:00", ends_at="2026-12-06T13:00")
        later = self.point_task(starts_at="2026-12-06T12:00", ends_at="2026-12-06T14:00")
        self.c.propose(overlap, "staff-ewa")
        self.assertEqual(json.loads(self.c.latest_proposal(overlap)["candidates"]), [free])
        self.assertEqual(self.c.check_eligibility(overlap).excluded[busy],
                         [f"conflict: already assigned to overlapping {first}"])
        self.c.propose(later, "staff-ewa")   # back-to-back blocks do not overlap
        self.assertEqual(json.loads(self.c.latest_proposal(later)["candidates"]), [busy, free])

    def test_hand_assignment_refuses_double_booking(self):
        vid = self.volunteer()
        tid = self.point_task()
        self.c.propose(tid, "staff-ewa")
        self.c.accept(tid, vid, "lead-jan")
        other = self.point_task("OTHER", description="Sort donated clothes")
        with self.assertRaisesRegex(CoordinatorError, "overlapping"):
            self.c.assign_by_hand(other, vid, "lead-jan")
        self.assertEqual(self.c.get_task(other)["status"], "open")

    def test_concurrent_acceptance_assigns_once(self):
        from coordinator.service import Coordinator
        a, b = self.volunteer(), self.volunteer()
        tid = self.point_task()
        self.c.propose(tid, "staff-ewa")
        other_laptop_tab = Coordinator.open(self.db_path, clock=lambda: FIXED_NOW)
        self.addCleanup(other_laptop_tab.conn.close)
        # Both sessions pass their pre-checks; only the first write may win.
        real_check = other_laptop_tab.check_eligibility
        def check_then_race(task_id):
            result = real_check(task_id)
            if not self.c.get_task(task_id)["assigned_volunteer_id"]:
                self.c.accept(task_id, a, "lead-jan")
            return result
        other_laptop_tab.check_eligibility = check_then_race
        with self.assertRaisesRegex(CoordinatorError, "changed by someone else"):
            other_laptop_tab.accept(tid, b, "lead-ola")
        self.assertEqual(self.c.get_task(tid)["assigned_volunteer_id"], a)
        self.assertEqual(self.c.conn.execute("SELECT COUNT(*) FROM assignments").fetchone()[0], 1)
        self.assertEqual([e["type"] for e in self.c.audit_log(tid)].count("task.assigned"), 1)

    def test_other_is_only_assigned_by_hand(self):
        vid = self.volunteer()
        tid = self.point_task("OTHER", description="Sort donated clothes")
        with self.assertRaises(CoordinatorError):
            self.c.propose(tid, "staff-ewa")
        self.c.assign_by_hand(tid, vid, "lead-jan")
        e = self.c.audit_log(tid)[-1]
        self.assertEqual((e["type"], e["payload"]["proposed_by"], e["payload"]["accepted_by"]),
                         ("task.assigned", "human:lead-jan", "lead-jan"))
        with self.assertRaises(CoordinatorError):
            self.c.assign_by_hand(self.point_task(), vid, "lead-jan")  # catalog task: propose first

    def test_event_log_and_assignments_are_append_only(self):
        vid = self.volunteer()
        tid = self.point_task()
        self.c.propose(tid, "staff-ewa")
        self.c.accept(tid, vid, "lead-jan")
        for sql in ("UPDATE events SET actor = 'x'", "DELETE FROM events",
                    "UPDATE assignments SET accepted_by = 'x'", "DELETE FROM assignments"):
            with self.subTest(sql), self.assertRaises(sqlite3.IntegrityError):
                self.c.conn.execute(sql)


if __name__ == "__main__":
    unittest.main()
