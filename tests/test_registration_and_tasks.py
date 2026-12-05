import sqlite3
import unittest

from coordinator.catalog import CATALOG, POINT, ROUND, TRIP
from coordinator.service import CoordinatorError
from tests.helpers import PointTestCase, volunteer_fields

REQUIRED = ("name", "contact", "home_street", "skills", "can_carry_20kg",
            "can_climb_10_floors", "cold_tolerance_hours", "availability")


class RegistrationTest(PointTestCase):
    def test_registers_with_only_the_six_required_fields(self):
        vid = self.volunteer()
        v = self.c.get_volunteer(vid)
        self.assertEqual(vid, "PT-V0001")
        self.assertEqual(v.name, "Test Volunteer")
        self.assertEqual(v.vetting, "none")
        self.assertEqual(v.own_resources, {})
        self.assertEqual(v.availability, ["00:00-24:00"])

    def test_each_required_field_is_enforced(self):
        for field in REQUIRED:
            for empty in (None, "", []):
                fields = volunteer_fields(**{field: empty})
                if field == "skills" and empty == []:
                    continue  # explicit empty list = "no listed skills", a valid answer
                with self.subTest(field=field, value=empty), self.assertRaises(CoordinatorError):
                    self.c.register_volunteer("staff-ewa", **fields)
        self.assertEqual(self.c.list_volunteers(), [])

    def test_optional_fields_are_stored(self):
        vid = self.volunteer(skills=["driver", "medical_nurse"], verified_skills=["medical_nurse"],
                             vetting="vouched_by_org", languages=["uk"], experience=["flood 2024"],
                             own_resources={"car": True, "fuel_litres": 12}, constraints="home by 20:00",
                             home_building="12", home_stairwell="B")
        v = self.c.get_volunteer(vid)
        self.assertEqual(v.skills, {"driver": False, "medical_nurse": True})
        self.assertEqual((v.vetting, v.languages, v.home_stairwell), ("vouched_by_org", ["uk"], "B"))
        self.assertEqual(v.own_resources, {"car": True, "fuel_litres": 12})

    def test_rejects_bad_values(self):
        bad = [dict(skills=["wizard"]), dict(availability=["8-16"]), dict(vetting="trusted"),
               dict(cold_tolerance_hours=-1), dict(can_carry_20kg="maybe"),
               dict(skills=["driver"], verified_skills=["medical_nurse"])]
        for b in bad:
            with self.subTest(b), self.assertRaises(CoordinatorError):
                self.volunteer(**b)

    def test_staff_name_is_required(self):
        with self.assertRaises(CoordinatorError):
            self.c.register_volunteer("  ", **volunteer_fields())

    def test_database_rejects_rows_missing_required_fields(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.c.conn.execute(
                "INSERT INTO volunteers (id, name, contact, home_street, can_carry_20kg,"
                " can_climb_10_floors, cold_tolerance_hours, availability, registered_at,"
                " registered_by) VALUES ('x', 'n', '', 's', 1, 1, 1, '[\"08:00-10:00\"]', 't', 'a')")


class TaskInstanceTest(PointTestCase):
    def test_every_catalog_type_has_a_unit(self):
        self.assertEqual(len(CATALOG), 36)  # 35 from spec §3 + OTHER
        for t in CATALOG.values():
            self.assertIn(t.unit, (ROUND, TRIP, POINT))

    def test_round_is_stairwell_plus_time_block(self):
        tid = self.c.create_task("staff-ewa", "SEN-1", starts_at="2026-12-06T14:00",
                                 ends_at="2026-12-06T18:00", street="Wrzosowa",
                                 building="12", stairwell="B")
        t = self.c.get_task(tid)
        self.assertEqual((t["status"], t["stairwell"], t["starts_at"], t["ends_at"]),
                         ("open", "B", "2026-12-06T14:00", "2026-12-06T18:00"))
        for missing in ("street", "building", "stairwell"):
            kw = dict(street="Wrzosowa", building="12", stairwell="B")
            kw[missing] = ""
            with self.subTest(missing=missing), self.assertRaises(CoordinatorError):
                self.c.create_task("staff-ewa", "SEN-1", starts_at="2026-12-06T14:00",
                                   ends_at="2026-12-06T18:00", **kw)
        with self.assertRaises(CoordinatorError):  # no time block
            self.c.create_task("staff-ewa", "SEN-1", starts_at="2026-12-06T14:00",
                               street="Wrzosowa", building="12", stairwell="B")

    def test_transport_is_one_trip(self):
        tid = self.c.create_task("staff-ewa", "MED-2", starts_at="2026-12-06T07:00",
                                 origin="Wrzosowa 14", destination="Dialysis centre")
        t = self.c.get_task(tid)
        self.assertEqual(t["ends_at"], "2026-12-06T08:30")  # default trip duration 90 min
        with self.assertRaises(CoordinatorError):
            self.c.create_task("staff-ewa", "MED-2", starts_at="2026-12-06T07:00", origin="Wrzosowa 14")

    def test_point_task_defaults_to_this_point(self):
        t = self.c.get_task(self.point_task())
        self.assertEqual(t["site"], "Test point")

    def test_unknown_type_and_bad_times_rejected(self):
        with self.assertRaises(CoordinatorError):
            self.point_task("WAT-99")
        with self.assertRaises(CoordinatorError):
            self.point_task(ends_at="2026-12-06T09:00")
        with self.assertRaises(CoordinatorError):
            self.point_task(starts_at="tomorrow")

    def test_other_needs_a_description(self):
        with self.assertRaises(CoordinatorError):
            self.point_task("OTHER")
        self.point_task("OTHER", description="Sort donated clothes")

    def test_creation_is_logged(self):
        tid = self.point_task()
        [e] = self.c.audit_log(tid)
        self.assertEqual((e["type"], e["actor"], e["payload"]["type_id"]),
                         ("task.created", "staff-ewa", "INFO-2"))


if __name__ == "__main__":
    unittest.main()
