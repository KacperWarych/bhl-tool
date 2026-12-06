"""Agent Client Protocol (ACP) over stdio (ticket 16, Q9).

Lets an ACP client such as JetBrains AI Chat talk to this point's coordinator:

    python3 -m coordinator --db data/point-a.sqlite acp --as ewa

Transport: JSON-RPC 2.0, one message per line on stdin/stdout. stdout carries
protocol messages only; everything else goes to stderr.

A prompt runs the allowlisted, audited tools of `agent.py` and reports each as
a tool call. The one write the agent offers is accepting a proposed candidate
("accept PA-T0006 PA-V0005" / "przydziel ..."). It never happens without an
explicit `session/request_permission` answered "allow" by the person at the
client, and it is recorded under the staff name given with --as. There is no
"always allow": every acceptance is asked separately.
"""
from __future__ import annotations

import json
import re
import sys
import uuid
from typing import Optional

PROTOCOL_VERSION = 1
ACCEPT = re.compile(r"\b(?:accept|przydziel|zatwierd[zź])\b\s+([\w]+-T\d+)\s+([\w]+-V\d+)", re.I)
PLAN = re.compile(r"plan\w* (dnia|dzie\w*|na dzi\w*)|poranny plan|morning plan|plan (the )?day|"
                  r"rozdziel zadania|przydziel zadania|zaplanuj (dzie\w*|dzi\w*)", re.I)
MAX_LINE = 1_000_000


class Cancelled(Exception):
    pass


class AcpAgent:
    def __init__(self, coordinator, actor: str, inp=None, out=None):
        from .service import _required_text
        self.c = coordinator
        self.actor = _required_text(actor, "staff name (--as)")
        self.inp = inp or sys.stdin
        self.out = out or sys.stdout
        self.sessions: dict = {}
        self.backlog: list = []
        self.next_id = 0
        self.cancelled: set = set()

    # -- wire -------------------------------------------------------------
    def send(self, message: dict) -> None:
        self.out.write(json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n")
        self.out.flush()

    def reply(self, msg_id, result=None, error=None) -> None:
        body = {"jsonrpc": "2.0", "id": msg_id}
        body.update({"error": error} if error else {"result": result})
        self.send(body)

    def notify(self, method: str, params: dict) -> None:
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    def read(self) -> Optional[dict]:
        """Next message, or None at end of input. Malformed lines get a parse error."""
        while True:
            line = self.inp.readline(MAX_LINE)
            if not line:
                return None
            if not line.strip():
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                self.reply(None, error={"code": -32700, "message": "Parse error"})
                continue
            if isinstance(msg, dict):
                return msg
            self.reply(None, error={"code": -32600, "message": "Invalid Request"})

    def update(self, session_id: str, update: dict) -> None:
        self.notify("session/update", {"sessionId": session_id, "update": update})

    def say(self, session_id: str, text: str) -> None:
        self.update(session_id, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}})

    # -- loop -------------------------------------------------------------
    def run(self) -> None:
        while True:
            msg = self.backlog.pop(0) if self.backlog else self.read()
            if msg is None:
                return
            self.handle(msg)

    def handle(self, msg: dict) -> None:
        method, msg_id, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
        if method is None:
            return  # a stray response
        if method == "session/cancel":
            self.cancelled.add(params.get("sessionId"))
            return
        handlers = {"initialize": self.initialize, "session/new": self.new_session,
                    "session/prompt": self.prompt, "authenticate": lambda p: {}}
        if method not in handlers:
            if msg_id is not None:
                self.reply(msg_id, error={"code": -32601, "message": f"Method not found: {method}"})
            return
        try:
            result = handlers[method](params if isinstance(params, dict) else {})
        except ValueError as e:
            self.reply(msg_id, error={"code": -32602, "message": str(e)})
            return
        except Exception as e:  # keep the agent alive; details to stderr only
            print(f"[acp] {method} failed: {e!r}", file=sys.stderr)
            self.reply(msg_id, error={"code": -32603, "message": "Internal error"})
            return
        if msg_id is not None:
            self.reply(msg_id, result)

    # -- methods ----------------------------------------------------------
    def initialize(self, params: dict) -> dict:
        return {"protocolVersion": PROTOCOL_VERSION,
                "agentCapabilities": {"loadSession": False,
                                      "promptCapabilities": {"image": False, "audio": False, "embeddedContext": False}},
                "agentInfo": {"name": "bhl-coordinator", "title": f"BHL coordinator {self.c.point_name}",
                              "version": "16"},
                "authMethods": []}

    def new_session(self, params: dict) -> dict:
        session_id = "sess_" + uuid.uuid4().hex
        self.sessions[session_id] = {"cwd": params.get("cwd"), "known": {v.id for v in self.c.list_volunteers()}}
        return {"sessionId": session_id}

    def prompt(self, params: dict) -> dict:
        session_id = params.get("sessionId")
        if session_id not in self.sessions:
            raise ValueError("unknown sessionId")
        self.cancelled.discard(session_id)
        blocks = params.get("prompt")
        if not isinstance(blocks, list):
            raise ValueError("prompt must be a list of content blocks")
        text = "\n".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text").strip()
        if not text:
            self.say(session_id, "Ask about tasks, candidates, fuel, overdue volunteers or procedures.")
            return {"stopReason": "end_turn"}
        try:
            self.newcomers(session_id)
            match = ACCEPT.search(text)
            if PLAN.search(text) and not match:
                self.plan(session_id)
            elif match:
                self.accept(session_id, match.group(1).upper(), match.group(2).upper())
            else:
                self.ask(session_id, text)
        except Cancelled:
            return {"stopReason": "cancelled"}
        return {"stopReason": "cancelled" if session_id in self.cancelled else "end_turn"}

    # -- prompt work --------------------------------------------------------
    def ask(self, session_id: str, question: str) -> None:
        from .agent import ask
        from .safety import ExcludedTaskError
        from .service import CoordinatorError
        from . import llm_agent
        from .ollama import OllamaUnavailable
        prefix = uuid.uuid4().hex[:8]
        shown = []

        def show(call):
            if session_id in self.cancelled:
                raise Cancelled()
            call_id = f"{prefix}-{len(shown)}"
            shown.append(call)
            ok = call["status"] == "ok"
            self.update(session_id, {
                "sessionUpdate": "tool_call", "toolCallId": call_id, "title": _title(call),
                "kind": "search" if call["tool"] == "procedures_search" else "read",
                "status": "completed" if ok else "failed", "rawInput": call["arguments"],
                "content": [{"type": "content", "content": {"type": "text", "text": _summary(call)}}]})

        try:
            if llm_agent.enabled():
                self.update(session_id, {"sessionUpdate": "agent_thought_chunk", "content": {
                    "type": "text", "text": f"Local model {llm_agent.model_name()} (Ollama, offline) is choosing tools…\n"}})
                try:
                    result = llm_agent.ask_llm(self.c, self.actor, question, on_tool=show)
                    g = result["grounding"]
                    note = (f"All {len(g['checked'])} IDs in the answer appear in the tool results."
                            if g["ok"] else "NOT in any tool result, do not trust: " + ", ".join(g["unverified"]))
                    self.update(session_id, {
                        "sessionUpdate": "tool_call", "toolCallId": f"{prefix}-grounding", "title": "grounding_check",
                        "kind": "think", "status": "completed" if g["ok"] else "failed", "rawInput": {},
                        "content": [_text(note)]})
                    if not g["ok"]:
                        result["answer"] = ("⚠ Unverified IDs (not returned by any tool): " + ", ".join(g["unverified"])
                                            + "\n\n" + result["answer"])
                    self.say(session_id, result["answer"] + _readable(shown) + llm_agent.sources(shown) +
                             f"\n\n— {result['model']} via Ollama on this laptop; {len(shown)} tool call(s) in the audit log.")
                    return
                except OllamaUnavailable as e:
                    print(f"[acp] local model unavailable: {e}", file=sys.stderr)
                    self.update(session_id, {"sessionUpdate": "agent_thought_chunk", "content": {
                        "type": "text", "text": "Local model unavailable; using the rule-based router.\n"}})
            result = ask(self.c, self.actor, question)
        except (CoordinatorError, ExcludedTaskError) as e:
            self.say(session_id, f"Refused: {e}")
            return
        for call in result.get("tool_calls", []):
            show(call)
        self.say(session_id, result["answer"] + _readable(result.get("tool_calls", [])))

    def tool(self, session_id, call_id, title, kind, status, text, raw=None):
        self.update(session_id, {"sessionUpdate": "tool_call", "toolCallId": call_id, "title": title, "kind": kind,
                                 "status": status, "rawInput": raw or {}, "content": [_text(text)]})

    def newcomers(self, session_id: str) -> None:
        """A volunteer registered since the last prompt: find work for them right away."""
        from .planner import tasks_for_volunteer
        known = self.sessions[session_id].setdefault("known", set())
        current = {v.id for v in self.c.list_volunteers()}
        for vid in sorted(current - known):
            r = tasks_for_volunteer(self.c, vid)
            lines = [f"  {t['task_id']} {t['name']} at {t['starts_at']} ({t['relieves']})" for t in r["can_take"][:5]]
            self.tool(session_id, f"new-{vid}-{uuid.uuid4().hex[:6]}", f"tasks_for_volunteer(volunteer_id={vid})",
                      "search", "completed", _summary({"result": r}), {"volunteer_id": vid})
            self.say(session_id, f"New volunteer {vid} ({r['name']}) registered. They can take:\n"
                     + ("\n".join(lines) if lines else "  no open task right now")
                     + "\nTo assign: accept <task id> " + vid + "\n\n")
        self.sessions[session_id]["known"] = current

    def plan(self, session_id: str) -> None:
        """Morning plan: rules filter, the local model chooses, the person approves the whole plan."""
        from .planner import plan_day, apply_plan
        from . import llm_agent
        self.update(session_id, {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text":
            "Reading volunteers and open tasks; safety rules list who may go; "
            + (f"local model {llm_agent.model_name()} chooses across the day…\n" if llm_agent.enabled()
               else "rules choose (local model off)…\n")}})
        call_id = "plan-" + uuid.uuid4().hex[:8]
        self.tool(session_id, call_id, "plan_day", "think", "in_progress", "Building today's plan…")
        r = plan_day(self.c, self.actor)
        if session_id in self.cancelled:
            raise Cancelled()
        rows = [f"  {p['task_id']} → {p['volunteer_id']}  [{p['source']}] {p['reason']}" for p in r["plan"]]
        body = (f"Plan for {r['tasks']} open task(s), made by {r['model'] or 'the rules'}:\n" + "\n".join(rows)
                + ("".join(f"\n  {u['task_id']} {u['name']}: nobody free/eligible" for u in r["unstaffed"]))
                + ("".join(f"\n  note: {n}" for n in r["notes"])))
        self.update(session_id, {"sessionUpdate": "tool_call_update", "toolCallId": call_id, "status": "completed",
                                 "content": [_text(body)]})
        self.say(session_id, body + "\n\n")
        if not r["plan"]:
            self.say(session_id, "Nothing to assign.")
            return
        apply_id = "apply-" + uuid.uuid4().hex[:8]
        title = f"Assign {len(r['plan'])} volunteer(s) from today's plan, recorded as {self.actor}"
        self.update(session_id, {"sessionUpdate": "tool_call", "toolCallId": apply_id, "title": title,
                                 "kind": "edit", "status": "pending", "rawInput": {"plan": r["plan"]}})
        if not self.ask_permission(session_id, apply_id, title, "Approve the whole plan", "Do not assign anyone"):
            self.update(session_id, {"sessionUpdate": "tool_call_update", "toolCallId": apply_id, "status": "failed",
                                     "content": [_text("Plan not applied: the person at the client did not allow it.")]})
            self.say(session_id, "Plan not applied. Proposals are recorded; you can accept items one by one.")
            return
        out = apply_plan(self.c, self.actor, r["plan"])
        text = (f"Assigned {len(out['accepted'])}: " + ", ".join(f"{a['volunteer_id']}→{a['task_id']}" for a in out["accepted"])
                + "".join(f"\n  refused by the rules: {f['task_id']} {f['volunteer_id']}: {f['error']}" for f in out["refused"]))
        self.update(session_id, {"sessionUpdate": "tool_call_update", "toolCallId": apply_id,
                                 "status": "completed", "content": [_text(text)]})
        self.say(session_id, text + f"\nRecorded in the audit log as {self.actor}.")

    def accept(self, session_id: str, tid: str, vid: str) -> None:
        from .safety import ExcludedTaskError
        from .service import CoordinatorError
        call_id = "accept-" + uuid.uuid4().hex[:12]
        title = f"Accept {vid} for {tid}, recorded as {self.actor}"
        try:
            check = self.c.check_eligibility(tid)
        except (CoordinatorError, ExcludedTaskError) as e:
            self.say(session_id, f"Cannot accept: {e}")
            return
        if vid not in {v.id for v in check.eligible}:
            self.say(session_id, f"Cannot accept: {vid} is not eligible for {tid} now. Run a new proposal.")
            return
        self.update(session_id, {"sessionUpdate": "tool_call", "toolCallId": call_id, "title": title,
                                 "kind": "edit", "status": "pending", "rawInput": {"task_id": tid, "volunteer_id": vid}})
        approved = self.ask_permission(session_id, call_id, title)
        if not approved:
            self.update(session_id, {"sessionUpdate": "tool_call_update", "toolCallId": call_id, "status": "failed",
                                     "content": [_text("Not accepted: the person at the client did not allow it.")]})
            self.say(session_id, "Nothing was assigned.")
            return
        try:
            self.c.accept(tid, vid, self.actor)
            with self.c.conn:
                self.c._event(self.actor, "acp.accepted", "task", tid,
                              {"volunteer_id": vid, "permission": "allow_once", "tool_call_id": call_id})
        except (CoordinatorError, ExcludedTaskError) as e:
            self.update(session_id, {"sessionUpdate": "tool_call_update", "toolCallId": call_id, "status": "failed",
                                     "content": [_text(f"Refused by the rules: {e}")]})
            self.say(session_id, f"Not assigned: {e}")
            return
        self.update(session_id, {"sessionUpdate": "tool_call_update", "toolCallId": call_id, "status": "completed",
                                 "content": [_text(f"{vid} assigned to {tid} by {self.actor}.")]})
        self.say(session_id, f"Accepted: {vid} for {tid}, recorded in the audit log as {self.actor}.")

    def ask_permission(self, session_id: str, call_id: str, title: str, allow: str = "Accept this candidate",
                       reject: str = "Do not assign") -> bool:
        self.next_id += 1
        request_id = f"perm-{self.next_id}"
        self.send({"jsonrpc": "2.0", "id": request_id, "method": "session/request_permission", "params": {
            "sessionId": session_id,
            "toolCall": {"toolCallId": call_id, "title": title, "kind": "edit"},
            "options": [{"optionId": "allow", "name": allow, "kind": "allow_once"},
                        {"optionId": "reject", "name": reject, "kind": "reject_once"}]}})
        while True:
            msg = self.read()
            if msg is None:
                raise Cancelled()
            if msg.get("id") == request_id and "method" not in msg:
                outcome = (msg.get("result") or {}).get("outcome") or {}
                if outcome.get("outcome") == "cancelled":
                    raise Cancelled()
                # Anything but an explicit "allow" is a refusal.
                return outcome.get("outcome") == "selected" and outcome.get("optionId") == "allow"
            if msg.get("method") == "session/cancel":
                self.cancelled.add((msg.get("params") or {}).get("sessionId"))
                continue  # the client answers the pending permission with "cancelled"
            self.backlog.append(msg)  # handle after this turn


def _text(text: str) -> dict:
    return {"type": "content", "content": {"type": "text", "text": text}}


def _title(call: dict) -> str:
    args = ", ".join(f"{k}={v}" for k, v in call["arguments"].items())
    return f"{call['tool']}({args})" if args else call["tool"]


def _summary(call: dict, limit: int = 4000) -> str:
    text = json.dumps(call["result"], ensure_ascii=False, indent=1)
    return text if len(text) <= limit else text[:limit] + "\n… (truncated; full result in the audit log)"


def _readable(calls: list) -> str:
    """Candidate lists as plain lines, so a proposal reads well in chat."""
    lines = []
    for call in calls:
        r = call.get("result") or {}
        ranking = r.get("ranking") if isinstance(r, dict) else None
        if isinstance(ranking, dict) and ranking.get("candidates") is not None:
            lines.append(f"\n\n{r.get('task_id')}:")
            for row in ranking["candidates"][:10]:
                lines.append(f"\n  {row.get('rank', '·')}. {row.get('volunteer_id')} — {row.get('reason', '')}")
            if not ranking["candidates"]:
                lines.append("\n  nobody eligible")
            if call["tool"] == "propose_candidates":
                lines.append(f"\n  To assign: accept {r.get('task_id')} <volunteer id> (you will be asked to confirm).")
    if any(c["status"] == "error" for c in calls):
        lines.append("\n\nSome tools failed; see the tool calls above.")
    return "".join(lines)


def serve_stdio(db_path: str, actor: str) -> None:
    from . import db
    from .service import Coordinator
    protocol_out = sys.stdout
    sys.stdout = sys.stderr  # nothing but ACP messages may reach the client's stdout
    c = Coordinator(db.connect(db_path))
    try:
        AcpAgent(c, actor, sys.stdin, protocol_out).run()
    finally:
        c.conn.close()
        sys.stdout = protocol_out
