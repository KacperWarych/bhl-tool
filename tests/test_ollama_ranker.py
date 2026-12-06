"""Ticket 16 step 5: Ollama as the default local ranking runtime."""
import json
import os
from unittest.mock import patch

from coordinator import ollama
from coordinator.local_llm import LocalRanker, ModelUnavailable, OllamaRanker
from tests.helpers import PointTestCase


def reply(*rows):
    return {"message": {"content": json.dumps({"candidates": [
        {"volunteer_id": vid, "reason": "synthetic reason"} for vid in rows]})}}


class RuntimeChoiceTests(PointTestCase):
    def env(self, **values):
        clean = {k: v for k, v in os.environ.items()
                 if not k.startswith(("BHL_LLM", "BHL_OLLAMA")) and k != "OLLAMA_HOST"}
        clean.update(values)
        return patch.dict(os.environ, clean, clear=True)

    def test_off_by_default(self):
        with self.env():
            self.assertIsNone(LocalRanker.from_env())

    def test_ollama_with_qwen_by_default(self):
        with self.env(BHL_LLM="on"):
            ranker = LocalRanker.from_env()
        self.assertIsInstance(ranker, OllamaRanker)
        self.assertEqual(ranker.identity, {"runtime": "ollama", "model": "qwen3.5:4b"})

    def test_model_path_keeps_llama_cpp(self):
        with self.env(BHL_LLM="on", BHL_LLM_MODEL="/models/x.gguf"):
            self.assertIsInstance(LocalRanker.from_env(), LocalRanker)
        with self.env(BHL_LLM="on", BHL_LLM_MODEL="/models/x.gguf", BHL_LLM_RUNTIME="ollama",
                      BHL_OLLAMA_MODEL="bielik"):
            self.assertEqual(LocalRanker.from_env().identity["model"], "bielik")

    def test_unknown_runtime_is_an_error(self):
        with self.env(BHL_LLM="on", BHL_LLM_RUNTIME="cloud"), self.assertRaises(ValueError):
            LocalRanker.from_env()


class OllamaRankerTests(PointTestCase):
    def test_reply_is_constrained_to_supplied_ids(self):
        ranker = OllamaRanker(timeout=5)
        with patch("coordinator.local_llm.ollama.chat", return_value=reply("PT-V0002", "PT-V0001")) as chat:
            out = ranker.rank({"candidates": [{"volunteer_id": "PT-V0001"}, {"volunteer_id": "PT-V0002"}]})
        self.assertEqual([r["volunteer_id"] for r in out["candidates"]], ["PT-V0002", "PT-V0001"])
        body, host, timeout = chat.call_args[0]
        enum = body["format"]["properties"]["candidates"]["items"]["properties"]["volunteer_id"]["enum"]
        self.assertEqual(enum, ["PT-V0001", "PT-V0002"])
        self.assertIs(body["think"], False)
        self.assertEqual(timeout, 5)

    def test_failures_become_model_unavailable(self):
        ranker = OllamaRanker()
        for effect in (ollama.OllamaUnavailable("refused"), ValueError("not local")):
            with self.subTest(effect=effect), patch("coordinator.local_llm.ollama.chat", side_effect=effect):
                with self.assertRaises(ModelUnavailable):
                    ranker.rank({"candidates": []})
        for bad in ({"message": {"content": "not json"}}, {"message": {}}, {"oops": 1}, []):
            with self.subTest(bad=bad), patch("coordinator.local_llm.ollama.chat", return_value=bad):
                with self.assertRaises(ModelUnavailable):
                    ranker.rank({"candidates": []})

    def test_remote_host_is_refused_without_a_connection(self):
        with self.assertRaises(ModelUnavailable):
            OllamaRanker(host="http://192.168.1.50:11434").rank({"candidates": []})

    def test_proposal_uses_model_order_and_drops_invented_ids(self):
        a, b = self.volunteer(), self.volunteer()
        tid = self.point_task()
        self.c.ranker = OllamaRanker()
        with patch("coordinator.local_llm.ollama.chat", return_value=reply("PT-V9999", b, a)):
            result = self.c.ranked_candidates(tid)
        self.assertEqual([v.id for v in result.eligible], [b, a])
        self.assertEqual(result.ranking["model"]["runtime"], "ollama")

    def test_proposal_falls_back_to_rules_when_ollama_is_down(self):
        a, b = self.volunteer(), self.volunteer()
        tid = self.point_task()
        rules_order = [v.id for v in self.c.check_eligibility(tid).eligible]
        self.c.ranker = OllamaRanker(host="http://127.0.0.1:9", timeout=1)
        result = self.c.ranked_candidates(tid)
        self.assertEqual([v.id for v in result.eligible], rules_order)
