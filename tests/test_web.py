"""Drive the real WSGI app in-process (the same app `serve` mounts)."""
import io
import re
import unittest
from urllib.parse import urlencode
from wsgiref.util import setup_testing_defaults

from coordinator.web import make_app
from tests.helpers import FIXED_NOW, PointTestCase


class WebFlowTest(PointTestCase):
    def setUp(self):
        super().setUp()
        self.app = make_app(self.db_path, clock=lambda: FIXED_NOW)

    def request(self, method, path, form=None):
        body = urlencode(form or {}, doseq=True).encode()
        env = {}
        setup_testing_defaults(env)
        env.update(REQUEST_METHOD=method, PATH_INFO=path, CONTENT_LENGTH=str(len(body)),
                   CONTENT_TYPE="application/x-www-form-urlencoded")
        env["wsgi.input"] = io.BytesIO(body)
        captured = {}

        def start_response(status, headers):
            captured["status"], captured["headers"] = status, dict(headers)
        html = b"".join(self.app(env, start_response)).decode()
        return captured["status"], captured["headers"], html

    VOLUNTEER = {"actor": "staff-ewa", "name": "Anna <script>", "contact": "600-000-001",
                 "home_street": "Wrzosowa", "home_building": "12", "home_stairwell": "B",
                 "skills": ["medical_nurse"], "verified_skills": ["medical_nurse"],
                 "can_carry_20kg": "no", "can_climb_10_floors": "yes",
                 "cold_tolerance_hours": "3", "availability": "06:00-22:00",
                 "vetting": "id_checked"}

    def test_register_open_propose_accept(self):
        status, headers, _ = self.request("POST", "/volunteers", self.VOLUNTEER)
        self.assertTrue(status.startswith("303"), status)
        self.assertIn("staff=staff-ewa", headers["Set-Cookie"])
        status, _, html = self.request("GET", "/volunteers")
        self.assertIn("Anna &lt;script&gt;", html)  # escaped
        self.assertNotIn("<script>", html)

        status, headers, _ = self.request("POST", "/tasks", {
            "actor": "staff-ewa", "type_id": "SEN-2", "starts_at": "2026-12-06T18:00",
            "ends_at": "2026-12-06T19:30", "street": "Brzozowa", "building": "7", "stairwell": "C"})
        self.assertTrue(status.startswith("303"), status)
        task_url = headers["Location"]
        self.assertEqual(task_url, "/tasks/PT-T0001")

        self.request('POST', '/volunteers', dict(self.VOLUNTEER, name='Partner'))
        for vid in ('PT-V0001', 'PT-V0002'):
            self.request('POST', f'/volunteers/{vid}/light', {'actor': 'staff', 'torch': 'yes', 'charged_phone': 'no'})
        self.request("POST", task_url + "/propose", {"actor": "staff-ewa"})
        _, _, html = self.request("GET", task_url)
        self.assertIn("Proposal PT-P0001", html)
        self.assertIn("Nobody is assigned until a staff member accepts", html)
        self.assertEqual(self.c.get_task("PT-T0001")["status"], "proposed")

        status, _, _ = self.request("POST", task_url + "/accept",
                                    {"actor": "lead-jan", "volunteer_id": "PT-V0001"})
        self.assertTrue(status.startswith("303"), status)
        self.assertEqual(self.c.get_task("PT-T0001")["assigned_volunteer_id"], "PT-V0001")
        _, _, html = self.request("GET", "/audit")
        self.assertRegex(html, re.compile(r"lead-jan</td><td>task\.assigned", re.S))

    def test_missing_required_field_is_reported_and_form_kept(self):
        form = dict(self.VOLUNTEER)
        del form["can_carry_20kg"]
        status, _, html = self.request("POST", "/volunteers", form)
        self.assertTrue(status.startswith("400"))
        self.assertIn("can carry 20 kg", html)
        self.assertIn('value="600-000-001"', html)
        form = dict(self.VOLUNTEER)
        del form["skills"], form["verified_skills"]
        status, _, html = self.request("POST", "/volunteers", form)
        self.assertIn("skills are required", html)
        self.assertEqual(self.c.list_volunteers(), [])

    def test_accept_without_proposal_refused(self):
        self.request("POST", "/volunteers", self.VOLUNTEER)
        self.point_task()
        status, _, html = self.request("POST", "/tasks/PT-T0001/accept",
                                       {"actor": "lead-jan", "volunteer_id": "PT-V0001"})
        self.assertTrue(status.startswith("400"))
        self.assertIsNone(self.c.get_task("PT-T0001")["assigned_volunteer_id"])

    def test_lifecycle_confirmations_queue_and_refusal(self):
        self.request("POST", "/volunteers", self.VOLUNTEER)
        self.request("POST", "/volunteers", dict(self.VOLUNTEER, name="Ola", contact="600-000-002"))
        tid = self.point_task()
        url = f"/tasks/{tid}"
        self.request("POST", url + "/propose", {"actor": "staff-ewa"})
        _, _, html = self.request("GET", url)
        self.assertIn("Record refusal", html)

        status, _, _ = self.request("POST", url + "/refuse",
                                    {"actor": "staff-ewa", "volunteer_id": "PT-V0002", "reason": "busy"})
        self.assertTrue(status.startswith("303"), status)
        self.request("POST", url + "/accept", {"actor": "lead-jan", "volunteer_id": "PT-V0001"})
        status, _, html = self.request("POST", url + "/done", {"actor": "staff-ewa"})
        self.assertTrue(status.startswith("400"), status)   # not started yet
        self.assertIn("cannot close the task as done", html)

        _, _, html = self.request("GET", url)
        self.assertIn("Volunteer checked out: start task", html)
        self.request("POST", url + "/start", {"actor": "staff-ewa"})
        status, _, html = self.request("POST", url + "/not_done", {"actor": "staff-ewa", "reason": ""})
        self.assertTrue(status.startswith("400"), status)
        self.assertIn("needs a reason", html)
        status, _, _ = self.request("POST", url + "/not_done",
                                    {"actor": "staff-ewa", "reason": "no answer <b>"})
        self.assertTrue(status.startswith("303"), status)
        self.assertEqual(self.c.get_task(tid)["status"], "open")

        _, _, html = self.request("GET", "/queue")
        self.assertIn(tid, html)
        self.assertIn("not done x1: no answer &lt;b&gt;", html)
        _, _, html = self.request("GET", "/volunteers")
        self.assertIn("0% (0/1); 0 refusal(s), not counted", html)        # PT-V0001
        self.assertIn("no closed tasks; 1 refusal(s), not counted", html)  # PT-V0002
        _, _, html = self.request("GET", url)
        self.assertIn("Confirmations", html)

        # Ticket 07: services handling must be confirmed before retrying.
        escalation = self.c.escalations()[0]
        self.assertIn('Emergency services relay queue', self.request('GET', '/queue')[2])
        status, _, _ = self.request('POST', f"/escalations/{escalation['id']}/resolve",
            {'actor': 'lead-jan', 'confirmation': 'Synthetic services confirmed safe follow-up'})
        self.assertTrue(status.startswith('303'), status)
        self.request("POST", url + "/propose", {"actor": "staff-ewa"})
        self.request("POST", url + "/accept", {"actor": "lead-jan", "volunteer_id": "PT-V0001"})
        self.request("POST", url + "/start", {"actor": "staff-ewa"})
        status, _, _ = self.request("POST", url + "/done", {"actor": "staff-ewa"})
        self.assertTrue(status.startswith("303"), status)
        _, _, html = self.request("GET", "/volunteers")
        self.assertIn("50% (1/2)", html)
        _, _, html = self.request("GET", "/queue")
        self.assertNotIn(tid, html)
        _, _, html = self.request("GET", "/audit")
        for event in ("task.refused", "task.started", "task.not_done", "task.requeued", "task.done"):
            self.assertIn(event, html)

    def test_task_page_shows_ranked_top_three_with_reasons_and_strong_exclusions(self):
        # Ticket 03: what the staff member sees before accepting.
        self.volunteer(name="Resident <i>", home_street="Wrzosowa", home_building="12",
                       home_stairwell="B", availability=["18:00-22:00"])
        for i in range(4):
            self.volunteer(name=f"Other {i}", home_street="Lipowa", experience=["water 2025"] if i == 2 else [])
        tid = self.c.create_task("staff-ewa", "WAT-1", starts_at="2026-12-06T10:00",
                                 ends_at="2026-12-06T12:00", street="Wrzosowa", building="12", stairwell="B")
        url = f"/tasks/{tid}"
        self.request("POST", url + "/propose", {"actor": "staff-ewa"})
        status, _, html = self.request("GET", url)
        self.assertTrue(status.startswith("200"), status)
        self.assertIn("Rule order: skill fit &gt; energy fit &gt; continuity &gt; proximity"
                      " &gt; experience &gt; fairness", html)
        self.assertIn("<h3>Top 3 candidates</h3>", html)
        top = html.split("<h3>Top 3 candidates</h3>")[1].split("<h3>")[0]
        self.assertLess(top.index("PT-V0004"), top.index("PT-V0002"))      # experience decided
        self.assertIn("experience decided over PT-V0002: experience: water 2025", top)
        self.assertIn("Pick another eligible volunteer", html)
        self.assertIn("Strong candidates excluded", html)
        self.assertIn("Resident &lt;i&gt;", html)
        self.assertIn("availability: time block outside 18:00-22:00", html)
        self.assertEqual(self.c.get_task(tid)["status"], "proposed")
        self.assertIsNone(self.c.get_task(tid)["assigned_volunteer_id"])
        # Picking the 4th-ranked candidate is still a human choice.
        status, _, _ = self.request("POST", url + "/accept", {"actor": "lead-jan", "volunteer_id": "PT-V0005"})
        self.assertTrue(status.startswith("303"), status)
        self.assertEqual(self.c.get_task(tid)["assigned_volunteer_id"], "PT-V0005")

    def test_unknown_task_is_404_or_400(self):
        status, _, _ = self.request("GET", "/tasks/NOPE")
        self.assertTrue(status.startswith("400"))
        status, _, _ = self.request("GET", "/nowhere")
        self.assertTrue(status.startswith("404"))


if __name__ == "__main__":
    unittest.main()
