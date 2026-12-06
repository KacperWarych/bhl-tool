"""Ticket 16 step 4: staff check-in from a Lilit QR card in the web UI."""
import html as htmllib
import json

from coordinator.web import make_app
from tests.helpers import FIXED_NOW, PointTestCase
from tests.test_lilit import UUID, card, signup
from tests import test_web


class LilitCheckInTest(PointTestCase):
    request = test_web.WebFlowTest.request

    def setUp(self):
        super().setUp()
        self.app = make_app(self.db_path, clock=lambda: FIXED_NOW)

    def scan(self, qr):
        return self.request("POST", "/lilit/scan", {"actor": "staff-ewa", "qr": qr})

    def completion(self, **overrides):
        form = {"actor": "staff-ewa", "name": "Anna Testowa", "contact": "600-000-111",
                "home_street": "Wrzosowa", "skills": ["medical_nurse"], "can_carry_20kg": "no",
                "can_climb_10_floors": "yes", "cold_tolerance_hours": "2", "availability": "08:00-16:00",
                "energy": "4"}
        form.update(overrides)
        return form

    def test_page_lists_waiting_signups(self):
        self.c.receive_lilit_signup(signup())
        status, _, page = self.request("GET", "/lilit")
        self.assertTrue(status.startswith("200"))
        self.assertIn(f"/lilit/{UUID}", page)
        self.assertIn("Anna Testowa", page)

    def test_scan_opens_prefilled_completion_form(self):
        self.c.receive_lilit_signup(signup())
        status, headers, _ = self.scan(card())
        self.assertTrue(status.startswith("303"), status)
        self.assertEqual(headers["Location"], f"/lilit/{UUID}")
        _, _, page = self.request("GET", f"/lilit/{UUID}")
        self.assertIn("value='medical_nurse' checked", page)
        self.assertIn('value="Mokotów"', page)  # district prefilled for staff to correct
        self.assertIn("cold_tolerance_hours", page)
        self.assertIn("name='energy'", page)

    def test_model_suggestions_are_shown_but_not_ticked(self):
        self.c.receive_lilit_signup(signup())
        profile = self.c.lilit_intake(UUID)["profile"]
        profile["skills"].append({"id": "kpp", "method": "llm", "source": "x"})
        self.c.conn.execute("UPDATE lilit_intakes SET profile=? WHERE lilit_id=?", (json.dumps(profile), UUID))
        self.c.conn.commit()
        _, _, page = self.request("GET", f"/lilit/{UUID}")
        self.assertIn("value='first_aid_course'> first_aid_course <mark>model suggestion</mark>", page)

    def test_completion_registers_and_checks_in(self):
        self.scan(card())
        status, headers, _ = self.request("POST", f"/lilit/{UUID}/complete", self.completion())
        self.assertTrue(status.startswith("303"), status)
        vid = self.c.volunteer_for_lilit_id(UUID)
        self.assertIsNotNone(vid)
        self.assertEqual([ci.energy for ci in self.c.checkins(vid)], [4])
        self.assertEqual(self.c.get_volunteer(vid).skills, {"medical_nurse": False})

    def test_missing_energy_registers_nothing_and_keeps_the_form(self):
        self.scan(card())
        status, _, page = self.request("POST", f"/lilit/{UUID}/complete", self.completion(energy=""))
        self.assertTrue(status.startswith("400"), status)
        self.assertIn("energy is required", page)
        self.assertIn('value="Wrzosowa"', page)
        self.assertEqual(self.c.list_volunteers(), [])

    def test_missing_street_is_refused(self):
        self.scan(card())
        status, _, page = self.request("POST", f"/lilit/{UUID}/complete", self.completion(home_street=""))
        self.assertTrue(status.startswith("400"), status)
        self.assertEqual(self.c.list_volunteers(), [])

    def test_second_visit_is_a_plain_check_in(self):
        self.scan(card())
        self.request("POST", f"/lilit/{UUID}/complete", self.completion())
        _, headers, _ = self.scan(card())
        _, _, page = self.request("GET", headers["Location"])
        self.assertIn("is volunteer", page)
        self.assertNotIn("cold_tolerance_hours", page)
        self.request("POST", f"/lilit/{UUID}/check-in", {"actor": "staff-ewa", "energy": "2"})
        vid = self.c.volunteer_for_lilit_id(UUID)
        self.assertEqual([ci.energy for ci in self.c.checkins(vid)], [4, 2])

    def test_check_in_before_completion_is_refused(self):
        self.scan(card())
        status, _, _ = self.request("POST", f"/lilit/{UUID}/check-in", {"actor": "staff-ewa", "energy": "3"})
        self.assertTrue(status.startswith("400"), status)

    def test_bad_qr_keeps_what_was_scanned(self):
        status, _, page = self.scan("https://example.com/<b>")
        self.assertTrue(status.startswith("400"), status)
        self.assertIn("not a Lilit card", page)
        self.assertIn(htmllib.escape("https://example.com/<b>"), page)
