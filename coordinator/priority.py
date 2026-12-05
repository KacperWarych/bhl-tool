"""Ticket 06: deterministic queue policy and human-approved batch proposals."""
from datetime import datetime, timedelta
import json

from .catalog import CATALOG, VERIFICATION_REQUIRED
from .eligibility import ineligibility_reasons

SEVERITIES = ('K', 'W', 'S', 'N')
BATCH_ACTOR = 'coordinator:hourly-batch'


def severity(ttype):
    return min((p[0] for p in ttype.problems),
               key=SEVERITIES.index, default='N')


def priority(task, now):
    level = severity(CATALOG[task['type_id']])
    deadline = datetime.fromisoformat(task['deadline']) if task['deadline'] else None
    urgent = deadline is not None and deadline <= now + timedelta(hours=1)
    # Only the explicit one-hour deadline window can cross severity classes.
    key = (0 if urgent else 1, deadline if urgent else datetime.max,
           SEVERITIES.index(level), deadline or datetime.max, task['created_at'], task['id'])
    reason = (f"deadline within 1 h (or overdue): {task['deadline']}; " if urgent else '')
    reason += f"severity {level} (highest catalog problem); deadline {task['deadline'] or 'none'}; queued {task['created_at']}; ID breaks ties"
    return key, {'severity': level, 'urgent': urgent, 'reason': reason}


def usable_skills(volunteer):
    return {s for s, verified in volunteer.skills.items()
            if verified or s not in VERIFICATION_REQUIRED}


class PriorityOperations:
    def allocation_exclusions(self, task, ttype, volunteers):
        """Protect available reserves and specialist work across every write path.

        Holds are proposal intentions only; expiry/replanning never assigns anyone.
        Eligibility, pairs and safety are still checked by the service afterwards.
        """
        out = {}
        if self.is_hq:
            return []
        hour = self.clock().isoformat(timespec='hours')
        for row in self.conn.execute(
                "SELECT p.ranking, t.* FROM proposals p JOIN task_instances t ON t.id=p.task_id "
                "WHERE t.status='proposed' AND t.id != ? AND p.rowid=(SELECT MAX(p2.rowid) "
                "FROM proposals p2 WHERE p2.task_id=t.id)", (task['id'],)):
            plan = json.loads(row['ranking']).get('batch', {})
            if plan.get('hour') != hour:
                continue
            if priority(task, self.clock())[1]['urgent'] and priority(task, self.clock())[0] < priority(row, self.clock())[0]:
                continue  # An urgent deadline can preempt an unaccepted lower-priority hold.
            # Pair intentions occupy their four-hour shift, so later proposals
            # cannot split a pair before it is accepted.
            end = datetime.fromisoformat(row['ends_at'])
            if len(plan.get('members', [])) == 2:
                end = max(end, datetime.fromisoformat(row['starts_at']) + timedelta(hours=4))
            if row['starts_at'] < task['ends_at'] and datetime.fromisoformat(task['starts_at']) < end:
                for vid in plan.get('members', []):
                    out.setdefault(vid, []).append(f'batch: held for human approval on {row["id"]}')
        busy = self._overlapping_assignments(task)
        available = [v for v in volunteers if v.id not in busy and v.id not in out and not self.pending_return(v.id)
                     and not ineligibility_reasons(v, CATALOG['HEAT-1'],
                         datetime.fromisoformat(task['starts_at']), datetime.fromisoformat(task['ends_at']))
                     and not self.fatigue_reasons(v, task, CATALOG['HEAT-1'])]
        if severity(ttype) != 'K' and not task['deadline']:
            groups = (
                ('medic', [v for v in available if usable_skills(v) & {'medical_nurse', 'medical_paramedic'}]),
                ('driver with fuel', [v for v in available if 'driver' in usable_skills(v)
                    and v.own_resources.get('car') is True
                    and self._fuel_available(v.id) + self._fuel_available('shared') > 0]),
            )
            for label, group in groups:
                if group:
                    out.setdefault(group[0].id, []).append(
                        f'reserve: point keeps 1 {label}; release only for K-level or deadline tasks')
        waiting = self.conn.execute(
            "SELECT * FROM task_instances WHERE status IN ('open','proposed') AND id != ? "
            "AND starts_at < ? AND ends_at > ? ORDER BY id",
            (task['id'], task['ends_at'], task['starts_at'])).fetchall()
        for other in waiting:
            required = set(CATALOG[other['type_id']].skills_any)
            if required and not ttype.skills_any:
                for v in volunteers:
                    if usable_skills(v) & required and not ineligibility_reasons(
                            v, CATALOG[other['type_id']], datetime.fromisoformat(other['starts_at']),
                            datetime.fromisoformat(other['ends_at'])):
                        out.setdefault(v.id, []).append(f'scarce skill: keep available for {other["id"]} {other["type_id"]}')
        return out

    def run_batches(self):
        """Catch up one hourly batch on restart; immediate tasks run individually.

        The transaction serializes scheduler ticks from the web watcher and CLI.
        The append-only proposal/event records explain every planning decision.
        """
        if self.is_hq:
            return []
        hour = self.clock().isoformat(timespec='hours')
        proposals = []
        self.conn.execute('BEGIN IMMEDIATE')
        try:
            last = self.conn.execute("SELECT value FROM meta WHERE key='batch_hour'").fetchone()
            hourly = not last or last[0] != hour
            queue = self.queue()
            urgent = []
            for entry in queue:
                if not entry['priority']['urgent']:
                    continue
                tid = entry['task']['id']
                proposal = self.latest_proposal(tid)
                immediate = proposal and json.loads(proposal['ranking']).get('batch', {}).get('mode') == 'immediate'
                # Retry urgent unmet work when facts change, without logging
                # the same empty proposal on every one-second watcher tick.
                changed = self.conn.execute(
                    "SELECT 1 FROM events WHERE seq > COALESCE((SELECT MAX(seq) FROM events "
                    "WHERE entity_id=? AND type='task.proposed'),0) "
                    "AND type NOT IN ('task.proposed','batch.planned') LIMIT 1", (tid,)).fetchone()
                if hourly or not immediate or (entry['task']['status'] == 'open' and changed):
                    urgent.append(entry)
            regular = [q for q in queue if not q['priority']['urgent']] if hourly else []
            # A staff-adopted check policy can pause ORD-3/HEAT-4 planning (ticket 15).
            # Staff can still request an individual proposal for them.
            dropped = set(self.dropped_types())
            for mode, entries in (('immediate', urgent), ('hourly', regular)):
                for entry in entries:
                    task = entry['task']
                    if CATALOG[task['type_id']].manual_only or task['type_id'] in dropped:
                        continue
                    proposals.append(self.propose(task['id'], BATCH_ACTOR, transaction=False,
                                                  batch={'hour': hour, 'mode': mode,
                                                         'priority': entry['priority']}))
            if hourly:
                self.conn.execute("INSERT OR REPLACE INTO meta VALUES ('batch_hour', ?)", (hour,))
                self._event(BATCH_ACTOR, 'batch.planned', 'point', self.point_id,
                            {'hour': hour, 'proposals': proposals})
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        return proposals
