"""Daily plan and newcomer matching (ticket 18): the local model coordinates.

Morning plan: for every open task the safety rules first list who MAY go
(`propose`: skills, pairs, cold limits, availability, overlaps). The local model
then chooses one volunteer per task across the whole day: best skill match,
spread the load, nobody on two tasks at once. The code validates every choice
against the rule-approved candidates; an invalid choice is replaced by the best
rule-ranked candidate and marked. Nothing is assigned until a person approves
the plan; `apply_plan` then accepts each item, and the rules check it again.

Newcomer: `tasks_for_volunteer` lists open tasks the new volunteer may take,
scarcest first (tasks where few or nobody else is eligible relieve the most load).
"""
from __future__ import annotations

import json
import os
from collections import Counter

from .service import CoordinatorError

MAX_CANDIDATES = 4
PLAN_SCHEMA = {"type": "object", "properties": {"plan": {"type": "array", "items": {
    "type": "object", "properties": {"task_id": {"type": "string"}, "volunteer_id": {"type": "string"},
                                     "reason": {"type": "string"}},
    "required": ["task_id", "volunteer_id", "reason"]}}}, "required": ["plan"]}

PROMPT = """You are the morning planner of a volunteer aid point during a blackout.
Below are today's open tasks. For each task, the safety rules have ALREADY listed the only volunteers
who may do it (ranked; rank 1 is the rules' first choice). Choose ONE volunteer per task.
Goals, in order:
1. Only pick a volunteer from that task's candidate list. Never invent IDs.
2. Do not put one volunteer on two tasks whose times overlap.
3. Spread the load: prefer volunteers with fewer tasks today (see load).
4. Prefer the closest skill match to what the task needs; urgent and medical tasks first.
Skip a task with no candidates. Give a short reason (max 15 words) for each choice.
Answer as JSON: {"plan": [{"task_id": ..., "volunteer_id": ..., "reason": ...}]}.
"""


def _overlap(a, b):
    return a["starts_at"] < (b["ends_at"] or b["starts_at"]) and b["starts_at"] < (a["ends_at"] or a["starts_at"])


def _load(c):
    load = Counter()
    for t in c.list_tasks():
        if t["status"] in ("assigned", "in_progress"):
            for a in c.current_assignments(t["id"]):
                load[a["volunteer_id"]] += 1
    return load


def gather(c, actor):
    """Run the rules for every open task and record the proposals. Assigns nobody."""
    vols = {v.id: v for v in c.list_volunteers()}
    tasks = []
    ranker, c.ranker = getattr(c, "ranker", None), None  # rules rank here; the model plans the whole day once
    try:
        return _gather(c, actor, vols, tasks)
    finally:
        c.ranker = ranker


def _gather(c, actor, vols, tasks):
    for t in sorted(c.list_tasks(), key=lambda t: t["starts_at"] or ""):
        if t["status"] not in ("open", "proposed"):
            continue
        try:
            c.propose(t["id"], actor)
        except CoordinatorError:
            continue  # OTHER tasks are assigned by hand
        r = c.check_eligibility(t["id"])
        ranked = [row["volunteer_id"] for row in (r.ranking.get("candidates") or [])]
        ranked += [v.id for v in r.eligible if v.id not in ranked]
        tasks.append({"task_id": t["id"], "type": t["type_id"], "name": r.ttype.name,
                      "needs_skills": list(r.ttype.skills_any), "pair": r.ttype.pair,
                      "starts_at": t["starts_at"], "ends_at": t["ends_at"], "street": t["street"],
                      "candidates": ranked[:MAX_CANDIDATES],
                      "eligible_count": len(r.eligible)})
    used = {v for t in tasks for v in t["candidates"]}
    load = _load(c)
    people = {vid: {"skills": sorted(k for k, ok in vols[vid].skills.items()),
                    "verified": sorted(k for k, ok in vols[vid].skills.items() if ok),
                    "load_today": load.get(vid, 0)} for vid in sorted(used) if vid in vols}
    return tasks, people


def greedy(tasks, people):
    """Rules-only plan: best-ranked candidate who is free at that time, lowest load first."""
    plan, booked, load = [], {}, Counter({v: p["load_today"] for v, p in people.items()})
    for t in tasks:
        free = [v for v in t["candidates"] if not any(_overlap(t, o) for o in booked.get(v, []))]
        if not free:
            continue
        vid = min(free, key=lambda v: (load[v], t["candidates"].index(v)))
        booked.setdefault(vid, []).append(t)
        load[vid] += 1
        plan.append({"task_id": t["task_id"], "volunteer_id": vid, "reason": "rules: best free candidate",
                     "source": "rules"})
    return plan


def validate(tasks, model_plan):
    """Keep model choices that the rules allow; fill the rest from the rules."""
    by_id = {t["task_id"]: t for t in tasks}
    plan, booked, notes = [], {}, []
    for item in model_plan:
        t = by_id.get(item.get("task_id"))
        vid = item.get("volunteer_id")
        if not t or any(p["task_id"] == t["task_id"] for p in plan):
            continue
        if vid not in t["candidates"]:
            notes.append(f"model chose {vid} for {item.get('task_id')}, not allowed by the rules: replaced")
            continue
        if any(_overlap(t, o) for o in booked.get(vid, [])):
            notes.append(f"model put {vid} on overlapping tasks; {t['task_id']} replaced")
            continue
        booked.setdefault(vid, []).append(t)
        plan.append({"task_id": t["task_id"], "volunteer_id": vid, "reason": str(item.get("reason", ""))[:200],
                     "source": "model"})
    for t in tasks:
        if any(p["task_id"] == t["task_id"] for p in plan):
            continue
        free = [v for v in t["candidates"] if not any(_overlap(t, o) for o in booked.get(v, []))]
        if free:
            booked.setdefault(free[0], []).append(t)
            plan.append({"task_id": t["task_id"], "volunteer_id": free[0], "reason": "rules: best free candidate",
                         "source": "rules"})
    order = [t["task_id"] for t in tasks]
    plan.sort(key=lambda p: order.index(p["task_id"]))
    return plan, notes


def plan_day(c, actor, chat=None):
    """Build today's plan. Returns {'plan', 'unstaffed', 'notes', 'source', 'model'}; assigns nobody."""
    from . import llm_agent
    from .ollama import OllamaUnavailable, chat as ollama_chat
    tasks, people = gather(c, actor)
    source, notes, model = "rules", [], None
    plan = None
    if chat or llm_agent.enabled():
        model = llm_agent.model_name()
        body = {"model": model, "stream": False, "think": False, "format": PLAN_SCHEMA,
                "options": {"temperature": 0},
                "messages": [{"role": "system", "content": PROMPT},
                             {"role": "user", "content": json.dumps({"tasks": tasks, "volunteers": people},
                                                                    ensure_ascii=False)}]}
        try:
            reply = (chat or ollama_chat)(body, timeout=float(os.environ.get("BHL_LLM_TIMEOUT", "120")))
            raw = json.loads((reply.get("message") or {}).get("content") or "{}")
            plan, notes = validate(tasks, raw.get("plan") or [])
            source = "model"
        except (OllamaUnavailable, ValueError, AttributeError) as e:
            notes.append(f"local model unavailable ({type(e).__name__}); plan made by the rules")
    if plan is None:
        plan = greedy(tasks, people)
    planned = {p["task_id"] for p in plan}
    unstaffed = [{"task_id": t["task_id"], "name": t["name"], "eligible_count": t["eligible_count"]}
                 for t in tasks if t["task_id"] not in planned]
    result = {"plan": plan, "unstaffed": unstaffed, "notes": notes, "source": source, "model": model,
              "tasks": len(tasks)}
    with c.conn:
        c._event(actor, "planner.plan_built", "planner", "day", result)
    return result


def apply_plan(c, actor, plan):
    """Accept each planned item; the rules re-check each one at acceptance."""
    done, failed = [], []
    for item in plan:
        try:
            try:
                c.accept(item["task_id"], item["volunteer_id"], actor)
            except CoordinatorError as e:
                if "propose again" not in str(e):
                    raise
                # An earlier item took this volunteer's partner: re-run the rules for a new pair.
                c.propose(item["task_id"], actor)
                c.accept(item["task_id"], item["volunteer_id"], actor)
            done.append(item)
        except Exception as e:  # keep going; report what the rules refused
            failed.append({**item, "error": str(e)})
    with c.conn:
        c._event(actor, "planner.plan_applied", "planner", "day", {"accepted": done, "refused": failed})
    return {"accepted": done, "refused": failed}


def tasks_for_volunteer(c, volunteer_id):
    """Open tasks a (new) volunteer may take, scarcest first. Read-only."""
    vid = volunteer_id.strip().upper()
    v = c.get_volunteer(vid)
    rows = []
    for t in c.list_tasks():
        if t["status"] not in ("open", "proposed"):
            continue
        r = c.check_eligibility(t["id"])
        ids = {x.id for x in r.eligible}
        if vid in ids:
            rows.append({"task_id": t["id"], "name": r.ttype.name, "starts_at": t["starts_at"],
                         "street": t["street"], "other_eligible": len(ids) - 1,
                         "relieves": "nobody else can do it" if len(ids) == 1 else
                         f"{len(ids) - 1} others could"})
    rows.sort(key=lambda x: (x["other_eligible"], x["starts_at"] or ""))
    load = _load(c)
    busiest = [{"volunteer_id": k, "tasks_today": n} for k, n in load.most_common(5) if n > 1]
    return {"volunteer_id": vid, "name": v.name, "skills": v.skills, "can_take": rows[:10],
            "busiest_volunteers": busiest,
            "note": "Only tasks the safety rules allow for this volunteer; assigning needs approval."}
