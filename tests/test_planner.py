"""Ticket 18: morning plan and newcomer matching."""
import io
import json

from coordinator import planner
from coordinator.acp import AcpAgent
from tests.helpers import PointTestCase


def model(plan):
    def chat(body, timeout=None):
        chat.body = body
        return {"message": {"content": json.dumps({"plan": plan})}}
    return chat


class PlannerTest(PointTestCase):
    def setUp(self):
        super().setUp()
        self.a = self.volunteer()
        self.b = self.volunteer(name="Bob")
        self.t1 = self.point_task()
        self.t2 = self.point_task()  # same time as t1

    def test_model_choice_is_kept_when_rules_allow_it(self):
        r = planner.plan_day(self.c, "staff-ewa", chat=model([
            {"task_id": self.t1, "volunteer_id": self.b, "reason": "spread load"},
            {"task_id": self.t2, "volunteer_id": self.a, "reason": "spread load"}]))
        self.assertEqual(r["source"], "model")
        self.assertEqual({(p["task_id"], p["volunteer_id"], p["source"]) for p in r["plan"]},
                         {(self.t1, self.b, "model"), (self.t2, self.a, "model")})
        self.assertEqual(self.c.conn.execute("SELECT COUNT(*) FROM assignments").fetchone()[0], 0)

    def test_invented_or_double_booked_choices_are_replaced_by_the_rules(self):
        r = planner.plan_day(self.c, "staff-ewa", chat=model([
            {"task_id": self.t1, "volunteer_id": self.a, "reason": "x"},
            {"task_id": self.t2, "volunteer_id": self.a, "reason": "same time"},
            {"task_id": "PA-T9999", "volunteer_id": "PA-V9999", "reason": "invented"}]))
        chosen = {p["task_id"]: p for p in r["plan"]}
        self.assertEqual(chosen[self.t1]["volunteer_id"], self.a)
        self.assertEqual(chosen[self.t2]["volunteer_id"], self.b)
        self.assertEqual(chosen[self.t2]["source"], "rules")
        self.assertNotIn("PA-T9999", chosen)
        self.assertTrue(r["notes"])

    def test_without_model_rules_plan_and_apply_assigns(self):
        r = planner.plan_day(self.c, "staff-ewa")
        self.assertEqual(r["source"], "rules")
        out = planner.apply_plan(self.c, "staff-ewa", r["plan"])
        self.assertEqual(len(out["accepted"]), 2)
        self.assertEqual({t["status"] for t in self.c.list_tasks()}, {"assigned"})

    def test_tasks_for_newcomer(self):
        new = self.volunteer(name="Newcomer")
        r = planner.tasks_for_volunteer(self.c, new)
        self.assertEqual({t["task_id"] for t in r["can_take"]}, {self.t1, self.t2})


class AcpPlanTest(PointTestCase):
    def run_acp(self, *msgs, between=None):
        inp = io.StringIO("".join(json.dumps(m) + "\n" for m in msgs))
        out = io.StringIO()
        AcpAgent(self.c, "staff-ewa", inp, out).run()
        return [json.loads(l) for l in out.getvalue().splitlines()]

    def plan_with(self, outcome):
        self.volunteer(); self.volunteer(name="Bob")
        self.point_task(); self.point_task()
        reply = {"jsonrpc": "2.0", "id": "perm-1", "result": {"outcome": outcome}}
        agent = AcpAgent(self.c, "staff-ewa", io.StringIO(json.dumps(reply) + "\n"), io.StringIO())
        sid = agent.new_session({"cwd": "/"})["sessionId"]
        agent.plan(sid)
        return [json.loads(l) for l in agent.out.getvalue().splitlines()]

    def test_plan_dnia_asks_once_and_assigns_on_allow(self):
        msgs = self.plan_with({"outcome": "selected", "optionId": "allow"})
        perms = [m for m in msgs if m.get("method") == "session/request_permission"]
        self.assertEqual(len(perms), 1)
        self.assertEqual({t["status"] for t in self.c.list_tasks()}, {"assigned"})

    def test_plan_rejected_assigns_nobody(self):
        self.plan_with({"outcome": "selected", "optionId": "reject"})
        self.assertEqual(self.c.conn.execute("SELECT COUNT(*) FROM assignments").fetchone()[0], 0)

    def test_new_volunteer_is_matched_on_next_prompt(self):
        self.point_task()
        agent = AcpAgent(self.c, "staff-ewa", io.StringIO(), io.StringIO())
        sid = agent.new_session({"cwd": "/"})["sessionId"]
        new = self.volunteer(name="Newcomer")
        agent.newcomers(sid)
        out = [json.loads(l) for l in agent.out.getvalue().splitlines()]
        titles = [m["params"]["update"].get("title") for m in out]
        self.assertIn(f"tasks_for_volunteer(volunteer_id={new})", titles)
        agent.out = io.StringIO()
        agent.newcomers(sid)  # only once
        self.assertEqual(agent.out.getvalue(), "")
