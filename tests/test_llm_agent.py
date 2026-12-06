"""Ticket 17: the local model chooses tools from the closed list (no Ollama needed)."""
from coordinator import llm_agent
from tests.helpers import PointTestCase


def scripted(*turns):
    """A fake Ollama /api/chat that replays the given assistant messages."""
    seen = []

    def chat(body, timeout=None):
        seen.append(body)
        return {"message": turns[len(seen) - 1]}
    chat.seen = seen
    return chat


def call(name, **args):
    return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]}


class LlmAgentTest(PointTestCase):
    def test_model_picks_tools_and_every_call_is_audited(self):
        self.volunteer()
        chat = scripted(call("volunteers"), call("needs_register"),
                        {"role": "assistant", "content": "Done [volunteers]"})
        r = llm_agent.ask_llm(self.c, "staff-ewa", "who is registered?", chat=chat)
        self.assertEqual([c["tool"] for c in r["tool_calls"]], ["volunteers", "needs_register"])
        self.assertEqual(r["answer"], "Done [volunteers]")
        self.assertEqual(len(chat.seen), 3)
        self.assertEqual(chat.seen[0]["model"], llm_agent.model_name())
        audited = self.c.conn.execute("SELECT COUNT(*) FROM events WHERE type='agent.tool_called'").fetchone()[0]
        self.assertEqual(audited, 2)
        roster = r["tool_calls"][0]["result"]["volunteers"]
        self.assertNotIn("contact", roster[0])

    def test_tools_outside_the_list_are_refused(self):
        chat = scripted(call("accept", task_id="PA-T0001", volunteer_id="PA-V0001"),
                        {"role": "assistant", "content": "I cannot assign."})
        r = llm_agent.ask_llm(self.c, "staff-ewa", "assign someone", chat=chat)
        self.assertEqual(r["tool_calls"][0]["status"], "error")
        self.assertEqual(self.c.conn.execute("SELECT COUNT(*) FROM assignments").fetchone()[0], 0)

    def test_unknown_arguments_are_dropped(self):
        tid = self.point_task()
        chat = scripted(call("eligibility", task_id=tid, sql="DROP TABLE tasks"),
                        {"role": "assistant", "content": "ok"})
        r = llm_agent.ask_llm(self.c, "staff-ewa", f"who can do {tid}?", chat=chat)
        self.assertEqual(r["tool_calls"][0]["arguments"], {"task_id": tid})
        self.assertEqual(r["tool_calls"][0]["status"], "ok")

    def test_grounding_flags_ids_no_tool_returned(self):
        chat = scripted(call("capacity"), {"role": "assistant", "content": "Send PA-V0999 to PA-T0042."})
        r = llm_agent.ask_llm(self.c, "staff-ewa", "who goes?", chat=chat)
        self.assertFalse(r["grounding"]["ok"])
        self.assertEqual(r["grounding"]["unverified"], ["PA-T0042", "PA-V0999"])

    def test_sources_cite_procedure_files_and_sections(self):
        calls = [{"tool": "procedures_search", "status": "ok", "arguments": {"question": "cold"},
                  "result": {"citations": [{"document_id": "blackout", "section": "B2. Cold and rest", "revision": 1}]}},
                 {"tool": "eligibility", "status": "ok", "arguments": {"task_id": "PA-T0001"}, "result": {}}]
        text = llm_agent.sources(calls)
        self.assertIn("fixtures/procedures/blackout.md § B2. Cold and rest", text)
        self.assertIn("eligibility(task_id=PA-T0001)", text)
