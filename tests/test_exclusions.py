"""Spec §2.3 hard exclusions: no path may create or propose them."""
import io
import unittest
from wsgiref.util import setup_testing_defaults
from urllib.parse import urlencode

from coordinator.catalog import CATALOG
from coordinator.safety import EXCLUDED_CODES, ExcludedTaskError, screen
from coordinator.service import CoordinatorError
from coordinator.web import make_app
from tests.helpers import FIXED_NOW, PointTestCase

EXCLUDED_REQUESTS = {
    "EXCL-MEDICAL-DECISION": ["Decide the insulin dose for Mrs K", "dawkowanie leków dla seniora",
                              "Diagnose the resident on floor 4",
                              "Decide which medicine Mrs K should take", "zdecydować o leczeniu"],
    "EXCL-ELECTRICAL-GAS": ["Restart the generator in the basement", "Naprawa instalacji elektrycznej",
                            "Fix the gas valve in flat 3", "uruchomić agregat",
                            "Check the gas leak in flat 3"],
    "EXCL-FIRE-LIFT": ["Put out the fire in the cellar", "Gaszenie pożaru na 3 piętrze",
                       "Free people trapped in the lift", "uwolnić ludzi uwięzionych w windzie",
                       "Uratować ludzi z windy"],
    "EXCL-FORCED-ENTRY": ["Enter flat 7 without consent", "Wyważyć drzwi do mieszkania 7",
                          "break into the flat to check", "open flat 7 with the spare key"],
    "EXCL-FORCE": ["Remove troublemakers from the queue by force", "utrzymać porządek siłą",
                   "restrain the man shouting at the desk"],
}


class ScreenTest(unittest.TestCase):
    def test_each_exclusion_is_detected_in_english_and_polish(self):
        for code, texts in EXCLUDED_REQUESTS.items():
            for text in texts:
                with self.subTest(text=text):
                    self.assertIn(code, [e.code for e in screen(text)])

    def test_no_catalog_type_is_itself_excluded(self):
        for t in CATALOG.values():
            with self.subTest(t.id):
                self.assertEqual(screen(t.name, t.suited_for), [])
                self.assertNotIn(t.id, EXCLUDED_CODES)

    def test_legitimate_descriptions_pass(self):
        for text in ["9th floor, 6 flats", "ventilator patient, battery estimate 3 h",
                     "Deliver medicines from the emergency pharmacy", "lift not working, use stairs",
                     "Sort donated clothes", "Carry people down from high floors",
                     "gas cooker for the heating point", "decide where the water queue starts"]:
            with self.subTest(text=text):
                self.assertEqual(screen(text), [])


class CreationPathsTest(PointTestCase):
    def test_excluded_codes_cannot_be_created_as_types(self):
        for code in EXCLUDED_CODES:
            with self.subTest(code), self.assertRaises(ExcludedTaskError):
                self.point_task(code)
        self.assertEqual(self.c.list_tasks(), [])

    def test_excluded_text_refused_on_any_type_and_any_field(self):
        for type_id, field in [("OTHER", "description"), ("INFO-2", "description"),
                               ("INFO-2", "site"), ("SEN-4", "street")]:
            kw = {"description": "x"} if type_id == "OTHER" else {}
            if type_id == "SEN-4":
                kw.update(building="1", stairwell="A")
            kw[field] = "restart the generator"
            with self.subTest(type_id=type_id, field=field), self.assertRaises(ExcludedTaskError):
                self.point_task(type_id, **kw)
        self.assertEqual(self.c.list_tasks(), [])
        self.assertEqual(self.c.audit_log(), [])

    def test_task_types_table_holds_only_catalog(self):
        ids = {r[0] for r in self.c.conn.execute("SELECT id FROM task_types")}
        self.assertEqual(ids, set(CATALOG))

    def test_database_refuses_task_of_unknown_type(self):
        import sqlite3
        with self.assertRaises(sqlite3.IntegrityError):
            self.c.conn.execute(
                "INSERT INTO task_instances (id, type_id, status, starts_at, ends_at, created_at,"
                " created_by) VALUES ('x', 'EXCL-FORCE', 'open', 'a', 'b', 't', 's')")


class ProposalPathsTest(PointTestCase):
    def _smuggle(self, tid, text):
        """Simulate a row edited outside the service (e.g. a bad sync or manual SQL)."""
        with self.c.conn:
            self.c.conn.execute("UPDATE task_instances SET description = ? WHERE id = ?", (text, tid))

    def test_tampered_task_is_never_proposed_or_accepted(self):
        vid = self.volunteer()
        tid = self.point_task()
        self.c.propose(tid, "staff-ewa")
        self._smuggle(tid, "keep order by force")
        with self.assertRaises(ExcludedTaskError):
            self.c.check_eligibility(tid)
        with self.assertRaises(ExcludedTaskError):
            self.c.propose(tid, "staff-ewa")
        with self.assertRaises(ExcludedTaskError):
            self.c.accept(tid, vid, "staff-ewa")
        self.assertEqual(self.c.get_task(tid)["assigned_volunteer_id"], None)

    def test_tampered_other_task_cannot_be_assigned_by_hand(self):
        vid = self.volunteer()
        tid = self.point_task("OTHER", description="Sort donated clothes")
        self._smuggle(tid, "extinguish the fire")
        with self.assertRaises(ExcludedTaskError):
            self.c.assign_by_hand(tid, vid, "staff-ewa")

    def test_web_form_refuses_excluded_task(self):
        app = make_app(self.db_path, clock=lambda: FIXED_NOW)
        body = urlencode({"actor": "staff-ewa", "type_id": "OTHER", "starts_at": "2026-12-06T10:00",
                          "ends_at": "2026-12-06T11:00", "description": "Fix the gas valve"}).encode()
        env = {}
        setup_testing_defaults(env)
        env.update(REQUEST_METHOD="POST", PATH_INFO="/tasks", CONTENT_LENGTH=str(len(body)),
                   CONTENT_TYPE="application/x-www-form-urlencoded")
        env["wsgi.input"] = io.BytesIO(body)
        status = []
        html = b"".join(app(env, lambda s, h: status.append(s))).decode()
        self.assertTrue(status[0].startswith("422"))
        self.assertIn("REFUSED", html)
        self.assertEqual(self.c.list_tasks(), [])


if __name__ == "__main__":
    unittest.main()
