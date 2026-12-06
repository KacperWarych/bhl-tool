"""Ticket 16 step 2: Lilit sign-ups stay incomplete until staff complete them."""
import json

from coordinator.service import CoordinatorError
from tests.helpers import PointTestCase

UUID = "3F2504E0-4F89-11D3-9A0C-0305E82C3301"


def signup(**overrides):
    raw = {
        "id": UUID, "imie": "Anna", "nazwisko": "Testowa", "telefon": "600-000-111",
        "dzielnica": "Mokotów", "transport": "samochod", "max_godzin_dziennie": 5,
        "moze_dzwigac": False, "moze_chodzic_po_schodach": True,
        "umiejetnosci_wpisane": "pielęgniarka, ukraiński, elektryk, robię na drutach",
        "umiejetnosci": [{"id": "lekarz", "nazwa": "Lekarz", "zrodlo": "forged by the phone"}],
        "nierozpoznane": [], "linkedin": "https://linkedin.example/anna", "cv_tekst": None,
        "zgoda_rodo": True,
    }
    raw.update(overrides)
    return raw


def card(**overrides):
    data = {"v": 1, "id": UUID, "n": "Anna Testowa", "t": "600-000-111", "d": "Mokotów",
            "s": ["pielegniarka", "prawo_jazdy_b", "not_a_skill"]}
    data.update(overrides)
    return json.dumps(data)


COMPLETION = dict(home_street="Wrzosowa", cold_tolerance_hours=2, availability=["08:00-16:00"])


class SignupTests(PointTestCase):
    def test_signup_is_incomplete_and_not_a_volunteer(self):
        reply = self.c.receive_lilit_signup(signup())
        self.assertEqual(reply["status"], "incomplete")
        self.assertEqual(self.c.list_volunteers(), [])
        self.assertEqual([i["lilit_id"] for i in self.c.pending_lilit_intakes()], [UUID])
        self.assertIsNone(self.c.volunteer_for_lilit_id(UUID))

    def test_skills_are_recomputed_not_taken_from_the_phone(self):
        self.c.receive_lilit_signup(signup())
        ids = [s["id"] for s in self.c.lilit_intake(UUID)["profile"]["skills"]]
        self.assertIn("pielegniarka", ids)
        self.assertNotIn("lekarz", ids)

    def test_minimal_data_is_stored(self):
        self.c.receive_lilit_signup(signup(cv_tekst="Pracowałam jako ratownik medyczny."))
        stored = self.c.conn.execute("SELECT profile FROM lilit_intakes").fetchone()[0]
        self.assertNotIn("linkedin", stored)
        self.assertNotIn("Pracowałam", stored)
        events = [json.loads(r[0]) for r in self.c.conn.execute(
            "SELECT payload FROM events WHERE type='lilit.signup'")]
        self.assertNotIn("Anna", json.dumps(events))

    def test_consent_and_shape_are_required(self):
        for bad in (signup(zgoda_rodo=False), signup(id="x"), signup(imie=""), signup(transport="rakieta"),
                    signup(max_godzin_dziennie=99), signup(moze_dzwigac="tak"), signup(telefon=5)):
            with self.subTest(bad=bad), self.assertRaises(CoordinatorError):
                self.c.receive_lilit_signup(bad)
        self.assertEqual(self.c.pending_lilit_intakes(), [])

    def test_prefill_maps_fields_and_lists_what_is_missing(self):
        self.c.receive_lilit_signup(signup())
        pre = self.c.lilit_prefill(UUID)
        f = pre["fields"]
        self.assertEqual(f["name"], "Anna Testowa")
        self.assertEqual(f["skills"], ["languages", "medical_nurse"])
        self.assertEqual(f["languages"], ["uk"])
        self.assertEqual(f["experience"], ["Elektryk (w tym agregaty)"])
        self.assertIs(f["can_carry_20kg"], False)
        self.assertEqual(f["own_resources"], {"car": True})
        self.assertIn("max 5 h per day", f["constraints"])
        self.assertIn("cold_tolerance_hours", pre["missing"])
        self.assertEqual(pre["unrecognised"], ["robię na drutach"])

    def test_completion_registers_an_unverified_volunteer(self):
        self.c.receive_lilit_signup(signup())
        f = self.c.lilit_prefill(UUID)["fields"]
        f.update(COMPLETION)
        vid = self.c.complete_lilit_intake(UUID, "staff-ewa", **f)
        v = self.c.get_volunteer(vid)
        self.assertEqual(v.skills, {"languages": False, "medical_nurse": False})
        self.assertEqual(v.vetting, "none")
        self.assertEqual(self.c.volunteer_for_lilit_id(UUID), vid)
        self.assertEqual(self.c.pending_lilit_intakes(), [])
        with self.assertRaises(CoordinatorError):
            self.c.complete_lilit_intake(UUID, "staff-ewa", **f)

    def test_failed_completion_leaves_nothing_behind(self):
        self.c.receive_lilit_signup(signup())
        f = self.c.lilit_prefill(UUID)["fields"]  # still missing cold tolerance and availability
        with self.assertRaises(CoordinatorError):
            self.c.complete_lilit_intake(UUID, "staff-ewa", **f)
        self.assertEqual(self.c.list_volunteers(), [])
        self.assertFalse(self.c.lilit_intake(UUID)["complete"])

    def test_phone_cannot_overwrite_a_completed_volunteer(self):
        self.c.receive_lilit_signup(signup())
        f = self.c.lilit_prefill(UUID)["fields"]
        f.update(COMPLETION)
        self.c.complete_lilit_intake(UUID, "staff-ewa", **f)
        reply = self.c.receive_lilit_signup(signup(imie="Ktoś", umiejetnosci_wpisane="lekarz"))
        self.assertEqual(reply["status"], "registered")
        self.assertEqual(self.c.lilit_intake(UUID)["profile"]["name"], "Anna Testowa")

    def test_resending_updates_an_incomplete_signup(self):
        self.c.receive_lilit_signup(signup())
        self.c.receive_lilit_signup(signup(telefon="600-000-222"))
        self.assertEqual(self.c.lilit_intake(UUID)["profile"]["phone"], "600-000-222")
        self.assertEqual(len(self.c.pending_lilit_intakes()), 1)


class CardTests(PointTestCase):
    def test_unknown_card_creates_an_incomplete_signup(self):
        intake = self.c.scan_lilit_card("staff-ewa", card())
        self.assertEqual(intake["source"], "qr")
        self.assertFalse(intake["complete"])
        self.assertEqual([s["id"] for s in intake["profile"]["skills"]], ["pielegniarka", "prawo_jazdy_b"])
        pre = self.c.lilit_prefill(UUID)
        self.assertEqual(pre["fields"]["skills"], ["driver", "medical_nurse"])
        self.assertIn("can_carry_20kg", pre["missing"])

    def test_card_does_not_replace_an_app_signup(self):
        self.c.receive_lilit_signup(signup())
        intake = self.c.scan_lilit_card("staff-ewa", card(n="Someone Else"))
        self.assertEqual(intake["source"], "app")
        self.assertEqual(intake["profile"]["name"], "Anna Testowa")

    def test_rejects_other_qr_codes(self):
        for text in ("https://example.com", "{}", json.dumps({"v": 2, "id": UUID, "n": "A"}), ""):
            with self.subTest(text=text), self.assertRaises(CoordinatorError):
                self.c.scan_lilit_card("staff-ewa", text)

    def test_needs_a_staff_name(self):
        with self.assertRaises(CoordinatorError):
            self.c.scan_lilit_card("", card())
