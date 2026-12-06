"""Local model chooses the tools (ticket 17): Ollama tool calling over the same
closed, audited tool list as the deterministic router in `agent.py`.

The model only reads. It picks tools from TOOLS, the coordinator runs them through
`CoordinatorAgent.call` (closed dispatch, every call in the audit log), and the model
writes the answer from those results with citations. It cannot assign anyone: an
assignment is a separate `accept` that a person approves. If Ollama is not running
or the model fails, the deterministic router answers instead.
"""
from __future__ import annotations

import json
import os
import re
import uuid

from .safety import assert_permitted

MAX_ROUNDS = 5
MAX_TOOL_CALLS = 8
MAX_RESULT_CHARS = 6000

TOOLS = [
    ("task_status", "List all tasks with status, address, time and assigned volunteers, plus the waiting queue.", {}),
    ("eligibility", "Check which volunteers may safely do one task and why others are excluded.",
     {"task_id": "Task ID, e.g. PA-T0001"}),
    ("propose_candidates", "Rank candidates for one task and record a proposal. Does NOT assign anyone.",
     {"task_id": "Task ID, e.g. PA-T0001"}),
    ("volunteers", "List registered volunteers with skills (true = verified), availability and limits.", {}),
    ("tasks_for_volunteer", "For one (e.g. newly arrived) volunteer: open tasks the safety rules let them take, "
     "scarcest first, and the busiest volunteers they could relieve.", {"volunteer_id": "Volunteer ID, e.g. PA-V0024"}),
    ("needs_register", "List people who need help (elderly, sick, alone), most urgent first.", {}),
    ("escalation_queue", "Overdue volunteers who did not report back, and open emergencies.", {}),
    ("fuel_ledger", "Fuel balances of the point and of volunteers, and fuel requests to HQ.", {}),
    ("capacity", "Counts of volunteers, needs and waiting tasks.", {}),
    ("procedures_search", "Search the point's written procedures; returns exact quotes with document and section. "
     "Use ONE English keyword per call, e.g. 'cold', 'pair', 'rest', 'overdue', 'fuel', 'sync'; "
     "call it again with another keyword for another topic.",
     {"question": "keywords to search for"}),
]

SYSTEM = """You are the offline coordinator assistant of a volunteer aid point during a long blackout.
No internet. You only know what the tools return; call tools before answering.
Rules:
- Use tools to get facts. Never invent task IDs, volunteer IDs, names, numbers or procedures.
- Cite every fact: write the tool name in square brackets, e.g. [task_status], and for procedures
  the document and section, e.g. [procedures: blackout.md § Cold].
- Copy names, addresses, streets and numbers exactly as the tools return them. Do not infer
  distances or that two places are on the same street unless the tool results say so.
- If the tools do not contain the answer, say so plainly. Missing records are not evidence of safety.
- Who may go to a task is decided ONLY by eligibility or propose_candidates (they apply safety
  rules: pairs, cold limits, verified skills). Never recommend a volunteer from the roster alone;
  if there is no task for the need, say a task must be created first.
- For a whole-day plan, tell the operator to type: plan dnia (the planner then asks for approval).
- You cannot assign anyone. To assign, the operator types: accept <task id> <volunteer id>,
  and approves it in the IDE.
- Answer short and clear for an operator under time pressure, in the language of the question.
"""


def _schema():
    out = []
    for name, description, params in TOOLS:
        out.append({"type": "function", "function": {
            "name": name, "description": description,
            "parameters": {"type": "object",
                           "properties": {k: {"type": "string", "description": v} for k, v in params.items()},
                           "required": list(params)}}})
    return out


def _clip(result) -> str:
    text = json.dumps(result, ensure_ascii=False, default=str)
    return text if len(text) <= MAX_RESULT_CHARS else text[:MAX_RESULT_CHARS] + " …(truncated)"


def model_name() -> str:
    return os.environ.get("BHL_AGENT_MODEL") or os.environ.get("BHL_OLLAMA_MODEL") or "qwen3.5:4b"


def enabled() -> bool:
    return os.environ.get("BHL_LLM", "off").lower() == "on" and os.environ.get("BHL_AGENT_LLM", "on").lower() != "off"


def ask_llm(coordinator, actor, question, on_tool=None, chat=None):
    """Answer with the local model choosing tools. `on_tool(record)` is called after each
    tool runs (for live display). Raises OllamaUnavailable if the model cannot be used."""
    from .agent import CoordinatorAgent
    from .ollama import chat as ollama_chat
    from .service import CoordinatorError, _required_text
    chat = chat or ollama_chat
    actor = _required_text(actor, "staff name")
    question = _required_text(question, "question")
    if len(question) > 1000:
        raise CoordinatorError("question exceeds 1000 characters")
    assert_permitted(question)
    request_id = str(uuid.uuid4())
    agent = CoordinatorAgent(coordinator, actor, request_id)
    allowed = {name: set(params) for name, _, params in TOOLS}
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": question}]
    calls, answer = [], ""
    timeout = float(os.environ.get("BHL_LLM_TIMEOUT", "120"))
    for _ in range(MAX_ROUNDS):
        reply = chat({"model": model_name(), "messages": messages, "tools": _schema(), "stream": False,
                      "think": False, "options": {"temperature": 0}}, timeout=timeout)
        msg = reply.get("message") or {}
        tool_calls = msg.get("tool_calls") or []
        messages.append({"role": "assistant", "content": msg.get("content", ""), "tool_calls": tool_calls})
        if not tool_calls:
            answer = (msg.get("content") or "").strip()
            break
        for tc in tool_calls:
            fn = tc.get("function") or {}
            name, args = fn.get("name", ""), fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {}
            if len(calls) >= MAX_TOOL_CALLS:
                record = {"tool": name, "arguments": {}, "status": "error",
                          "result": {"error": "tool call limit reached; answer from the results you have"}}
            elif name not in allowed:
                record = agent.call(name)  # audited refusal from the closed dispatch
            else:
                args = {k: str(v) for k, v in args.items() if k in allowed[name]}
                record = agent.call(name, **args)
            calls.append(record)
            if on_tool:
                on_tool(record)
            messages.append({"role": "tool", "tool_name": name, "content": _clip(record["result"])})
    if not answer:
        answer = "The model did not finish an answer; the tool results above are the facts."
    check = grounding_check(answer, calls)
    result = {"status": "answered", "mode": "llm", "model": model_name(), "request_id": request_id,
              "answer": answer, "tool_calls": calls, "grounding": check}
    with coordinator.conn:
        coordinator._event(actor, "agent.answered", "agent", request_id, {"question": question, **result})
    return result


ID = re.compile(r"\b[A-Z]{1,3}-[TVNPF]\d{3,}\b")


def grounding_check(answer: str, calls: list) -> dict:
    """Anti-hallucination check: every task, volunteer, need or proposal ID in the
    answer must appear verbatim in what the tools returned in this turn."""
    evidence = json.dumps([c.get("result") for c in calls], ensure_ascii=False, default=str)
    ids = sorted(set(ID.findall(answer)))
    unverified = [x for x in ids if x not in evidence]
    return {"checked": ids, "unverified": unverified, "ok": not unverified}


def sources(calls: list) -> str:
    """Citation footer built from the tool results, not from the model's text."""
    lines = []
    for c in calls:
        if c.get("status") != "ok":
            continue
        r = c.get("result") or {}
        if c.get("tool") == "procedures_search":
            for cit in r.get("citations") or []:
                line = f"procedures: fixtures/procedures/{cit['document_id']}.md § {cit['section']} (rev {cit['revision']})"
                if line not in lines:
                    lines.append(line)
        else:
            args = ", ".join(f"{k}={v}" for k, v in (c.get("arguments") or {}).items())
            line = f"database: {c['tool']}({args})"
            if line not in lines:
                lines.append(line)
    return ("\n\nSources:\n" + "\n".join(f"  [{i}] {l}" for i, l in enumerate(lines, 1))) if lines else ""
