"""Ticket 16 step 6: ACP over stdio, driven as a client would."""
import io
import json
import os
import subprocess
import sys
from pathlib import Path

from coordinator.acp import AcpAgent
from tests.helpers import PointTestCase

ROOT = Path(__file__).resolve().parents[1]


def rpc(msg_id, method, params):
    return {"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params}


def lines(*messages):
    return io.StringIO("".join(json.dumps(m) + "\n" for m in messages))


START = [rpc(0, "initialize", {"protocolVersion": 1, "clientCapabilities": {}}),
         rpc(1, "session/new", {"cwd": "/tmp", "mcpServers": []})]


class AcpTest(PointTestCase):
    def talk(self, *messages, actor="staff-ewa"):
        out = io.StringIO()
        AcpAgent(self.c, actor, lines(*messages), out).run()
        return [json.loads(l) for l in out.getvalue().splitlines()]

    def prompt(self, msg_id, session_id, text):
        return rpc(msg_id, "session/prompt", {"sessionId": session_id, "prompt": [{"type": "text", "text": text}]})

    def proposed_task(self):
        a = self.volunteer()
        tid = self.point_task()
        self.c.propose(tid, "staff-ewa")
        return tid, a

    def test_initialize_and_session(self):
        out = self.talk(*START)
        self.assertEqual(out[0]["result"]["protocolVersion"], 1)
        self.assertEqual(out[0]["result"]["authMethods"], [])
        self.assertTrue(out[1]["result"]["sessionId"].startswith("sess_"))

    def test_question_reports_tool_calls_then_answer(self):
        tid, a = self.proposed_task()
        agent_out = io.StringIO()
        agent = AcpAgent(self.c, "staff-ewa", lines(*START), agent_out)
        agent.run()
        sid = json.loads(agent_out.getvalue().splitlines()[1])["result"]["sessionId"]
        agent.inp = lines(self.prompt(2, sid, f"who can go to {tid}?"))
        agent.run()
        out = [json.loads(l) for l in agent_out.getvalue().splitlines()[2:]]
        updates = [m["params"]["update"] for m in out if m.get("method") == "session/update"]
        kinds = [u["sessionUpdate"] for u in updates]
        self.assertIn("tool_call", kinds)
        self.assertEqual(kinds[-1], "agent_message_chunk")
        self.assertIn(a, updates[-1]["content"]["text"])
        self.assertEqual(out[-1], {"jsonrpc": "2.0", "id": 2, "result": {"stopReason": "end_turn"}})

    def run_accept(self, permission_reply):
        tid, a = self.proposed_task()
        out = io.StringIO()
        agent = AcpAgent(self.c, "staff-ewa", lines(*START), out)
        agent.run()
        sid = json.loads(out.getvalue().splitlines()[1])["result"]["sessionId"]
        reply = permission_reply("perm-1")
        agent.inp = lines(self.prompt(2, sid, f"accept {tid} {a}"), *([reply] if reply else []))
        agent.run()
        msgs = [json.loads(l) for l in out.getvalue().splitlines()[2:]]
        return tid, a, msgs

    def test_accept_needs_permission_and_is_recorded(self):
        tid, a, msgs = self.run_accept(lambda pid: {"jsonrpc": "2.0", "id": pid, "result": {
            "outcome": {"outcome": "selected", "optionId": "allow"}}})
        perm = next(m for m in msgs if m.get("method") == "session/request_permission")
        self.assertEqual([o["kind"] for o in perm["params"]["options"]], ["allow_once", "reject_once"])
        self.assertEqual(self.c.get_task(tid)["status"], "assigned")
        actors = [r[0] for r in self.c.conn.execute("SELECT actor FROM events WHERE type='acp.accepted'")]
        self.assertEqual(actors, ["staff-ewa"])
        self.assertEqual(msgs[-1]["result"], {"stopReason": "end_turn"})

    def test_reject_or_unknown_answer_assigns_nobody(self):
        for outcome in ({"outcome": "selected", "optionId": "reject"},
                        {"outcome": "selected", "optionId": "something-else"}, {"weird": True}):
            with self.subTest(outcome=outcome):
                self.tearDown(); self.setUp()
                tid, a, msgs = self.run_accept(lambda pid: {"jsonrpc": "2.0", "id": pid, "result": {"outcome": outcome}})
                self.assertEqual(self.c.get_task(tid)["status"], "proposed")

    def test_cancelled_permission_stops_the_turn(self):
        tid, a, msgs = self.run_accept(lambda pid: {"jsonrpc": "2.0", "id": pid, "result": {
            "outcome": {"outcome": "cancelled"}}})
        self.assertEqual(self.c.get_task(tid)["status"], "proposed")
        self.assertEqual(msgs[-1]["result"], {"stopReason": "cancelled"})

    def test_ineligible_volunteer_is_not_even_asked(self):
        tid, a = self.proposed_task()
        out = io.StringIO()
        agent = AcpAgent(self.c, "staff-ewa", lines(*START), out)
        agent.run()
        sid = json.loads(out.getvalue().splitlines()[1])["result"]["sessionId"]
        agent.inp = lines(self.prompt(2, sid, f"accept {tid} PT-V0099"))
        agent.run()
        self.assertNotIn("request_permission", out.getvalue())
        self.assertEqual(self.c.get_task(tid)["status"], "proposed")

    def test_protocol_errors(self):
        out = io.StringIO()
        AcpAgent(self.c, "staff-ewa", io.StringIO("not json\n" + json.dumps(rpc(7, "fs/unknown", {})) + "\n"
                                                + json.dumps(rpc(8, "session/prompt", {"sessionId": "nope", "prompt": []})) + "\n"),
                 out).run()
        codes = [json.loads(l)["error"]["code"] for l in out.getvalue().splitlines()]
        self.assertEqual(codes, [-32700, -32601, -32602])

    def test_cli_stdout_carries_only_protocol_messages(self):
        tid, a = self.proposed_task()
        self.c.conn.commit()
        proc = subprocess.Popen([sys.executable, "-m", "coordinator", "--db", self.db_path, "acp", "--as", "staff-ewa"],
                                cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, env=dict(os.environ, BHL_LLM="off"))
        proc.stdin.write(json.dumps(START[0]) + "\n" + json.dumps(START[1]) + "\n")
        proc.stdin.flush()
        proc.stdout.readline()
        sid = json.loads(proc.stdout.readline())["result"]["sessionId"]
        out, _ = proc.communicate(json.dumps(self.prompt(2, sid, "status")) + "\n", timeout=60)
        for line in out.splitlines():
            self.assertEqual(json.loads(line)["jsonrpc"], "2.0")
        self.assertEqual(json.loads(out.splitlines()[-1])["result"], {"stopReason": "end_turn"})
