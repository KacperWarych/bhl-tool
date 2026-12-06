"""Ticket 16 step 3: the Lilit phone API (in-process WSGI requests)."""
import io
import json
import unittest
from wsgiref.util import setup_testing_defaults

from coordinator.phone_api import RateLimiter, make_phone_app
from coordinator.skill_intake import PhraseCatalog
from tests.helpers import FIXED_NOW, PointTestCase
from tests.test_lilit import UUID, signup


def call(app, method, path, body=None, content_type="application/json", addr="10.0.0.2", length=None):
    environ = {}
    setup_testing_defaults(environ)
    data = body if isinstance(body, bytes) else json.dumps(body).encode() if body is not None else b""
    environ.update(REQUEST_METHOD=method, PATH_INFO=path, REMOTE_ADDR=addr, CONTENT_TYPE=content_type,
                   CONTENT_LENGTH=str(len(data) if length is None else length), **{"wsgi.input": io.BytesIO(data)})
    seen = {}
    out = b"".join(app(environ, lambda status, headers: seen.update(status=status, headers=headers)))
    return int(seen["status"].split()[0]), out.decode("utf-8")


class PhoneApiTests(PointTestCase):
    def setUp(self):
        super().setUp()
        self.app = make_phone_app(self.db_path, clock=lambda: FIXED_NOW)

    def test_signup_lands_incomplete(self):
        status, body = call(self.app, "POST", "/wolontariusze", signup())
        self.assertEqual(status, 200)
        reply = json.loads(body)
        self.assertEqual((reply["id"], reply["status"]), (UUID, "incomplete"))
        self.assertIn("pielegniarka", [s["id"] for s in reply["umiejetnosci"]])
        self.assertEqual([i["lilit_id"] for i in self.c.pending_lilit_intakes()], [UUID])
        self.assertEqual(self.c.list_volunteers(), [])

    def test_catalog(self):
        status, body = call(self.app, "GET", "/katalog")
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(body)), len(PhraseCatalog.from_file().skills))

    def test_no_self_check_in_and_nothing_else(self):
        self.assertEqual(call(self.app, "POST", "/checkin", {"id": UUID})[0], 403)
        for method, path in (("GET", "/wolontariusze"), ("GET", "/obecni"), ("GET", "/"), ("GET", "/volunteers"),
                             ("GET", f"/wolontariusze/{UUID}")):
            with self.subTest(path=path):
                self.assertIn(call(self.app, method, path)[0], (404, 405))

    def test_bad_requests_are_refused_in_polish(self):
        cases = [
            (dict(body=signup(zgoda_rodo=False)), 400),
            (dict(body=b"not json"), 400),
            (dict(body=signup(), content_type="text/plain"), 415),
            (dict(body=b""), 413),
            (dict(body=b"{}", length=10 ** 7), 413),
        ]
        for kwargs, expected in cases:
            with self.subTest(expected=expected, kwargs=str(kwargs)[:60]):
                status, body = call(self.app, "POST", "/wolontariusze", **kwargs)
                self.assertEqual(status, expected)
        self.assertIn("Błąd w zgłoszeniu", call(self.app, "POST", "/wolontariusze", signup(imie=""))[1])
        self.assertEqual(self.c.pending_lilit_intakes(), [])

    def test_rate_limit_per_address_and_overall(self):
        now = [0.0]
        app = make_phone_app(self.db_path, clock=lambda: FIXED_NOW,
                             limiter=RateLimiter(per_client=2, overall=3, window_seconds=60, clock=lambda: now[0]))
        self.assertEqual(call(app, "POST", "/wolontariusze", signup(), addr="a")[0], 200)
        self.assertEqual(call(app, "POST", "/wolontariusze", signup(), addr="a")[0], 200)
        self.assertEqual(call(app, "POST", "/wolontariusze", signup(), addr="a")[0], 429)
        self.assertEqual(call(app, "POST", "/wolontariusze", signup(), addr="b")[0], 200)
        self.assertEqual(call(app, "POST", "/wolontariusze", signup(), addr="c")[0], 429)
        now[0] = 61
        self.assertEqual(call(app, "POST", "/wolontariusze", signup(), addr="a")[0], 200)

    def test_refiner_gets_unrecognised_phrases_and_cv(self):
        jobs = []

        class Refiner:
            def submit(self, *job):
                jobs.append(job)

        app = make_phone_app(self.db_path, clock=lambda: FIXED_NOW, refiner=Refiner())
        call(app, "POST", "/wolontariusze", signup(cv_tekst="Kierowca autobusu przez 10 lat."))
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0][0], UUID)
        self.assertIn("Kierowca", jobs[0][2])


class RefineTests(PointTestCase):
    def test_model_skills_are_stored_as_suggestions(self):
        self.c.receive_lilit_signup(signup(umiejetnosci_wpisane="robię na drutach, pielęgniarka"))

        class Reader:
            model = "fake"

            def assign_phrase(self, phrase):
                return {"id": "lekarz", "nazwa": "Lekarz", "zrodlo": phrase, "metoda": "llm"}

            def skills_from_cv(self, cv):
                return []

        added = self.c.refine_lilit_signup(UUID, "robię na drutach, pielęgniarka", "", Reader())
        self.assertEqual(added, ["lekarz"])
        pre = self.c.lilit_prefill(UUID)
        self.assertEqual(pre["fields"]["skills"], ["medical_nurse"])
        self.assertEqual(pre["suggested_skills"], ["medical_paramedic"])
        self.assertEqual(pre["unrecognised"], [])


if __name__ == "__main__":
    unittest.main()
