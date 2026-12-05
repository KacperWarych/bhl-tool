"""Paper fallback (ticket 14, spec §6, Q-S3).

When the laptop is off, staff work from printed rosters, route sheets and
pending-check lists. On restart they re-enter each confirmation from paper:
done / not done + reason, with the check-out and return times written on the
sheet. Re-entry runs the *live* write path (check-out, overdue alerts, fuel
settlement, ``_close`` with its escalations and visit records) with the clock
set to the paper times, so the state equals live entry. What was physically
done cannot be refused afterwards, so limits that live entry would have
blocked are recorded and flagged as breaches instead.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta

from .catalog import CATALOG
from .eligibility import ineligibility_reasons
from .fatigue import ESCALATE_AFTER, OVERDUE_AFTER, limit_violations

DUE_AFTER = timedelta(hours=24)   # spec §6: SEN-1 unchecked > 24 h escalates (default interval)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="minutes")


class PaperOperations:
    @contextmanager
    def _paper_clock(self, at: datetime):
        """Write with the time from the paper sheet; restore the real clock after."""
        saved = self.clock
        self.clock = lambda: at
        try:
            yield
        finally:
            self.clock = saved

    # -- re-entry ----------------------------------------------------------
    def reenter_confirmation(self, tid: str, actor: str, outcome: str, *, returned_at,
                             reason: str = "", checked_out_at=None, expected_return=None,
                             fuel_used_litres=None, paper_ref: str = "") -> dict:
        from .service import CoordinatorError, _required_text, parse_time
        from .fuel import millilitres
        actor = _required_text(actor, "staff name")
        if outcome not in ("done", "not_done"):
            raise CoordinatorError("paper result must be done or not_done")
        reason = (reason or "").strip() if outcome == "not_done" else ""
        if outcome == "not_done" and not reason:
            raise CoordinatorError("a not-done result needs the reason written on the paper sheet")
        if reason == "pair_broken":
            raise CoordinatorError("use the pair-break action and identify the returned partner")
        task, ttype = self._checked_task(tid)
        self._require_status(task, "assigned", "in_progress", doing="re-enter a paper confirmation")
        real_now = self.clock().replace(microsecond=0)
        returned = parse_time(returned_at, "returned at")
        if returned > real_now:
            raise CoordinatorError("returned at: the paper time is in the future")
        lead = self.current_assignment(tid)
        members = self.current_assignments(tid)

        if task["status"] == "in_progress":
            co = self.conn.execute("SELECT * FROM checkouts WHERE assignment_id=?", (lead["id"],)).fetchone()
            left = datetime.fromisoformat(co["checked_out_at"]).replace(second=0)
            if checked_out_at not in (None, "") and parse_time(checked_out_at, "checked out at") != left:
                raise CoordinatorError(f"check-out was already recorded live at {co['checked_out_at']}")
            expected = None
        else:
            if checked_out_at in (None, ""):
                raise CoordinatorError("checked out at (from the paper roster) is required; if the "
                                       "volunteer never left, record a refusal instead")
            left = parse_time(checked_out_at, "checked out at")
            if left < datetime.fromisoformat(lead["accepted_at"]).replace(second=0):
                raise CoordinatorError("checked out at is before the assignment was accepted")
            expected = (self.default_expected_return(task, left) if expected_return in (None, "")
                        else parse_time(expected_return, "expected return"))
            if expected <= left:
                raise CoordinatorError("the expected return must be later than the check-out")
        if returned <= left:
            raise CoordinatorError("returned at must be after the check-out")

        flags = []
        with self.conn:
            if expected is not None:
                with self._paper_clock(left):
                    self._record_start(tid, actor, lead, members, expected, extra={"source": "paper"})
            checkouts = self.conn.execute(
                "SELECT * FROM checkouts WHERE assignment_id IN (%s) ORDER BY id"
                % ",".join("?" * len(members)), [m["id"] for m in members]).fetchall()
            # Alerts raised on restart, before the paper was entered, that live entry
            # would never have raised. Alerts are append-only; closing clears them.
            superseded_alerts = [dict(r) for r in self.conn.execute(
                "SELECT * FROM alerts WHERE assignment_id IN (%s) AND due_at > ? ORDER BY id"
                % ",".join("?" * len(members)), [m["id"] for m in members] + [_iso(returned)])]
            for co in checkouts:
                # Each alert level is raised at its own due time, as the live watcher would.
                expected_at = datetime.fromisoformat(co["expected_return_at"])
                for due in (expected_at + OVERDUE_AFTER, expected_at + OVERDUE_AFTER + ESCALATE_AFTER):
                    if due <= returned:
                        with self._paper_clock(due):
                            self._raise_overdue(co, due)
            with self._paper_clock(returned):
                for co in checkouts:
                    late = returned - datetime.fromisoformat(co["expected_return_at"])
                    if late >= OVERDUE_AFTER:
                        flags.append((co["volunteer_id"], "overdue",
                                      f"returned {int(late.total_seconds() // 60)} min after the expected "
                                      f"return {co['expected_return_at']}; alerts raised as live entry would"))
                excess = 0
                used = None
                if fuel_used_litres not in (None, ""):
                    used = millilitres(fuel_used_litres, "fuel used litres")
                    reserved = self.conn.execute(
                        "SELECT COALESCE(SUM(r.amount_ml),0) FROM fuel_reservations r JOIN assignments a "
                        "ON a.id=r.assignment_id LEFT JOIN fuel_settlements s ON s.reservation_id=r.id "
                        "WHERE a.task_id=? AND s.reservation_id IS NULL", (tid,)).fetchone()[0]
                    if used > reserved:
                        excess, used = used - reserved, reserved
                        flags.append((lead["volunteer_id"], "fuel",
                                      f"used {(used + excess) / 1000:g} l on paper; only {reserved / 1000:g} l "
                                      "was reserved (route plus reserve)"))
                self._close(tid, actor, outcome, reason, transaction=False,
                            fuel_used_litres=None if used is None else used / 1000)
                if excess:
                    self._fuel_entry(lead["volunteer_id"], -excess, actor,
                                     "trip consumption beyond reservation (paper)", tid)
            superseded_escalations = (self._supersede_watch_escalations(tid, returned, actor)
                                      if outcome == "done" else [])
            for member in members:
                flags += [(member["volunteer_id"], rule, detail)
                          for rule, detail in self._member_breaches(tid, ttype, member)]
            rid = self.conn.execute(
                "INSERT INTO paper_reentries (task_id, assignment_id, outcome, reason, checked_out_at,"
                " returned_at, paper_ref, entered_by, entered_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (tid, lead["id"], outcome, reason, _iso(left), _iso(returned), (paper_ref or "").strip(),
                 actor, self._now())).lastrowid
            breaches = []
            for vid, rule, detail in dict.fromkeys(flags):
                self.conn.execute("INSERT INTO paper_breaches (reentry_id, task_id, volunteer_id, rule, detail)"
                                  " VALUES (?,?,?,?,?)", (rid, tid, vid, rule, detail))
                breaches.append({"volunteer_id": vid, "rule": rule, "detail": detail})
                self._event(actor, "paper.limit_breach", "volunteer", vid,
                            {"task_id": tid, "reentry_id": rid, "rule": rule, "detail": detail})
            self._event(actor, "paper.reentered", "task", tid, {
                "reentry_id": rid, "outcome": outcome, "reason": reason, "checked_out_at": _iso(left),
                "returned_at": _iso(returned), "paper_ref": (paper_ref or "").strip(),
                "members": [m["volunteer_id"] for m in members], "breaches": len(breaches),
                "superseded_alerts": [a["id"] for a in superseded_alerts],
                "superseded_escalations": superseded_escalations})
        return {"reentry_id": rid, "breaches": breaches,
                "superseded_alerts": [a["id"] for a in superseded_alerts],
                "superseded_escalations": superseded_escalations}

    def _member_breaches(self, tid, ttype, member):
        """Limits the paper work breaks for one member, on the actual times."""
        v = self.get_volunteer(member["volunteer_id"])
        work = self.work(v.id)
        mine = next(w for w in work if w.task_id == f"{tid}#{member['id']}")
        reasons = limit_violations(mine, ttype, work, self.rests(v.id), self.checkins(v.id),
                                   v.cold_tolerance_hours)
        reasons += [r for r in ineligibility_reasons(v, ttype, mine.start, mine.end)
                    if r.startswith("availability")]
        clash = [w.task_id.split("#")[0] for w in work
                 if w is not mine and w.start < mine.end and mine.start < w.end]
        if clash:
            reasons.append("conflict: paper times overlap " + ", ".join(clash))
        return [(r.split(":", 1)[0], r) for r in reasons]

    def _supersede_watch_escalations(self, tid, returned, actor):
        """A restart can raise '>24 h unchecked' before the paper is entered. When the
        paper shows the check happened inside the 24 h, live entry would never have
        raised it: resolve it, naming the paper check, so the states match."""
        addresses = {str(a["id"]): a for a in self.addresses(tid)}
        needs = {a["need_id"] for a in addresses.values() if a["need_id"]}
        resolved = []
        for e in self.conn.execute(
                "SELECT e.* FROM needs_escalations e LEFT JOIN escalation_resolutions r ON r.escalation_id=e.id"
                " WHERE r.escalation_id IS NULL AND e.reason LIKE 'unchecked >%h' ORDER BY e.id").fetchall():
            kind, ident, checked = (e["dedupe_key"].split(":", 2) + ["", ""])[:3]
            if not ((kind == "overdue" and ident in needs) or (kind == "address" and ident in addresses)):
                continue
            due = self._due_after(self.get_need(ident)) if kind == "overdue" else DUE_AFTER
            if not checked or returned > datetime.fromisoformat(checked) + due:
                continue
            note = (f"superseded: paper re-entry shows the check at {_iso(returned)}, "
                    f"within {due.total_seconds() / 3600:g} h")
            self.conn.execute("INSERT INTO escalation_resolutions VALUES (?,?,?,?)",
                              (e["id"], self._now(), actor, note))
            self._event(actor, "escalation.resolved", "escalation", str(e["id"]),
                        {"confirmation": note, "source": "paper"})
            resolved.append(e["id"])
        return resolved

    def _due_after(self, need):
        """The person's check interval: 24 h unless staff adopted a check policy (ticket 15)."""
        return timedelta(hours=self.check_interval_hours(need["priority"], need["check_type"]))

    def paper_reentries(self):
        return [dict(r) for r in self.conn.execute("SELECT * FROM paper_reentries ORDER BY id DESC")]

    def paper_breaches(self):
        return [dict(r) for r in self.conn.execute(
            "SELECT b.*, p.returned_at, p.entered_by, p.entered_at FROM paper_breaches b"
            " JOIN paper_reentries p ON p.id=b.reentry_id ORDER BY b.id DESC")]

    # -- printable views ---------------------------------------------------
    def awaiting_confirmation(self):
        return self.conn.execute("SELECT * FROM task_instances WHERE status IN ('assigned','in_progress')"
                                 " ORDER BY starts_at, id").fetchall()

    def paper_roster(self):
        """Assigned and started work for the printed shift roster, pairs included."""
        names = {v.id: v for v in self.list_volunteers()}
        rows = []
        for t in self.awaiting_confirmation():
            members = self.current_assignments(t["id"])
            co = self.conn.execute("SELECT * FROM checkouts WHERE assignment_id=?", (members[0]["id"],)).fetchone()
            reserved = self.conn.execute(
                "SELECT COALESCE(SUM(r.amount_ml),0) FROM fuel_reservations r LEFT JOIN fuel_settlements s"
                " ON s.reservation_id=r.id WHERE r.assignment_id=? AND s.reservation_id IS NULL",
                (members[0]["id"],)).fetchone()[0]
            rows.append({"task": t, "ttype": CATALOG[t["type_id"]],
                         "members": [names[m["volunteer_id"]] for m in members],
                         "checked_out_at": co["checked_out_at"] if co else None,
                         "expected_return_at": co["expected_return_at"] if co else None,
                         "fuel_reserved_litres": reserved / 1000 if reserved else None})
        return rows

    def pending_checks(self):
        """Round addresses and registry people still to be checked, oldest check first."""
        out = []
        for a in self.conn.execute(
                "SELECT a.*, t.type_id, t.status FROM round_addresses a JOIN task_instances t ON t.id=a.task_id"
                " WHERE t.status NOT IN ('done', 'withdrawn') ORDER BY a.id").fetchall():
            outcome = self.conn.execute("SELECT outcome FROM address_outcomes WHERE address_id=?"
                                        " ORDER BY id DESC LIMIT 1", (a["id"],)).fetchone()
            if outcome and outcome[0] == "done":
                continue
            name, category, due = "", "welfare_check", DUE_AFTER
            if a["need_id"]:
                n = self.get_need(a["need_id"])
                name, category, due = n["name"], n["category"], self._due_after(n)
            out.append(dict(source=a["task_id"], type_id=a["type_id"], address=a["address"], name=name,
                            category=category, last_checked_at=a["last_checked_at"], due_after=due))
        linked = {a["need_id"] for a in self.conn.execute("SELECT need_id FROM round_addresses a JOIN"
                  " task_instances t ON t.id=a.task_id WHERE t.status NOT IN ('done', 'withdrawn') AND need_id IS NOT NULL")}
        for n in self.list_needs():
            if n["id"] not in linked:
                out.append(dict(source="registry " + n["id"], type_id=n["check_type"], address=n["address"],
                                name=n["name"], category=n["category"], last_checked_at=n["last_checked_at"],
                                due_after=self._due_after(n)))
        for row in out:
            last = row["last_checked_at"]
            row["due_by"] = _iso(datetime.fromisoformat(last) + row.pop("due_after")) if last else "now (no check recorded)"
        return sorted(out, key=lambda r: (r["last_checked_at"] or "", r["source"]))
