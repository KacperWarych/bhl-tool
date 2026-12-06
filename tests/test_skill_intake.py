"""Ticket 16: Lilit skill dictionary and mapping to the coordinator's skills."""
import json
import unittest

from coordinator.catalog import SKILLS
from coordinator.skill_intake import (DEFAULT_CATALOG, PL_TO_LANGUAGE, PL_TO_SKILL, OllamaSkillReader,
                                      PhraseCatalog, is_suggestion, normalise_profile, to_coordinator_skills)


class DictionaryTests(unittest.TestCase):
    def setUp(self):
        self.catalog = PhraseCatalog.from_file()

    def test_recognises_inflection_and_typos(self):
        found, rest = self.catalog.recognise("kurs pomocy pierwszej, prawko, ukrainski, pirwsza pomoc, robie na drutach")
        ids = [s["id"] for s in found]
        self.assertIn("pierwsza_pomoc", ids)
        self.assertIn("prawo_jazdy_b", ids)
        self.assertIn("jezyk_ua", ids)
        self.assertEqual(rest, ["robie na drutach"])
        self.assertTrue(all(s["metoda"] == "slownik" for s in found))

    def test_vet_is_not_a_doctor(self):
        found, _ = self.catalog.recognise("lekarz weterynarii")
        self.assertNotIn("lekarz", [s["id"] for s in found])

    def test_profile_without_model_marks_everything_unverified(self):
        result = normalise_profile(self.catalog, "pielęgniarka, gotowanie", None, None)
        self.assertEqual({s["id"] for s in result["umiejetnosci"]}, {"pielegniarka", "gotowanie"})
        self.assertTrue(all(s["zweryfikowane"] is False for s in result["umiejetnosci"]))

    def test_cv_quote_must_be_in_cv(self):
        reader = OllamaSkillReader(self.catalog, host="http://127.0.0.1:9")
        reader._chat = lambda *a: {"umiejetnosci": [
            {"id": "lekarz", "cytat": "lekarz chirurg"},          # not in the CV: dropped
            {"id": "gotowanie", "cytat": "gotowałam obiady"}]}    # in the CV: kept
        found = reader.skills_from_cv("Przez 3 lata gotowałam obiady w stołówce.")
        self.assertEqual([s["id"] for s in found], ["gotowanie"])
        self.assertTrue(is_suggestion(found[0]["metoda"]))

    def test_missing_ollama_returns_nothing(self):
        reader = OllamaSkillReader(self.catalog, host="http://127.0.0.1:9", timeout=1)
        self.assertIsNone(reader.assign_phrase("robię na drutach"))


class MappingTests(unittest.TestCase):
    def test_every_catalog_id_is_handled(self):
        ids = [s["id"] for s in json.loads(DEFAULT_CATALOG.read_text(encoding="utf-8"))["umiejetnosci"]]
        for pl in ids:
            skills, languages, experience = to_coordinator_skills([pl])
            self.assertTrue(skills or languages or experience, pl)
            self.assertTrue(set(skills) <= set(SKILLS), pl)

    def test_mapping_targets_exist(self):
        self.assertTrue(set(PL_TO_SKILL.values()) <= set(SKILLS))
        self.assertEqual(set(PL_TO_LANGUAGE.values()), {"uk", "ru", "en"})

    def test_mixed_profile(self):
        skills, languages, experience = to_coordinator_skills(
            ["pielegniarka", "kpp", "pierwsza_pomoc", "jezyk_ua", "jezyk_en", "elektryk", "nieznane_id"])
        self.assertEqual(skills, ["first_aid_course", "languages", "medical_nurse"])
        self.assertEqual(languages, ["uk", "en"])
        self.assertEqual(experience, ["Elektryk (w tym agregaty)", "nieznane_id"])


if __name__ == "__main__":
    unittest.main()
