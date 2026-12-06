"""Ticket 16 (Q16): the Ollama client only ever talks to this laptop."""
import unittest

from coordinator import ollama
from coordinator.skill_intake import OllamaSkillReader, PhraseCatalog


class LoopbackTests(unittest.TestCase):
    def test_accepts_loopback(self):
        self.assertEqual(ollama.loopback_base_url("http://localhost:11434"), "http://localhost:11434")
        self.assertEqual(ollama.loopback_base_url("127.0.0.1"), "http://127.0.0.1:11434")
        self.assertEqual(ollama.loopback_base_url("http://[::1]:9999/"), "http://[::1]:9999")

    def test_refuses_anything_else(self):
        for host in ("http://192.168.1.20:11434", "https://localhost:11434", "http://ollama.example.com",
                     "http://127.0.0.1.example.com", "http://user@localhost:11434",
                     "http://localhost:11434/proxy", "http://0.0.0.0:11434"):
            with self.subTest(host=host), self.assertRaises(ValueError):
                ollama.loopback_base_url(host)

    def test_reader_refuses_remote_host(self):
        with self.assertRaises(ValueError):
            OllamaSkillReader(PhraseCatalog.from_file(), host="http://10.0.0.5:11434")

    def test_unreachable_server_is_unavailable(self):
        with self.assertRaises(ollama.OllamaUnavailable):
            ollama.chat({"model": "x"}, host="http://127.0.0.1:9", timeout=1)


if __name__ == "__main__":
    unittest.main()
