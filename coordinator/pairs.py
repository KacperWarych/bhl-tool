"""Shift pairs and interrupted rounds. Local facts, no external integrations."""
import json
from datetime import datetime, timedelta, time

from .catalog import CATALOG, ROUND


def after_dark(task, ttype):
    # Conservative winter daylight window for Poland, without a network or
    # location service. Treat dawn/dusk as night too; never infer darkness
    # only from the departure time of a task crossing the boundary.
    start = datetime.fromisoformat(task['starts_at'])
    end = datetime.fromisoformat(task['ends_at'])
    return ttype.cold and (start.date() != end.date() or start.time() < time(9)
                          or start.time() >= time(15) or end.time() > time(15))



def needs_pair(task, ttype):
    return ttype.pair or after_dark(task, ttype)


class PairOperations:
    def shift_pair(self, vid, task):
        return self.conn.execute(
            "SELECT p.* FROM shift_pairs p LEFT JOIN pair_ends e ON e.pair_id=p.id "
            "WHERE e.pair_id IS NULL AND (p.first_id=? OR p.second_id=?) "
            "AND p.starts_at < ? AND p.ends_at > ? ORDER BY p.id DESC LIMIT 1",
            (vid, vid, task['ends_at'], task['starts_at'])).fetchone()

    def pending_return(self, vid):
        return self.conn.execute(
            "SELECT co.* FROM checkouts co JOIN task_outcomes o ON o.assignment_id=co.assignment_id "
            "LEFT JOIN volunteer_returns r ON r.assignment_id=co.assignment_id "
            "WHERE co.volunteer_id=? AND o.reason='pair_broken' AND r.assignment_id IS NULL",
            (vid,)).fetchone()

    def shift_commitments(self, vid, task):
        """A new shift pair cannot strand an already accepted solo commitment."""
        end = max(datetime.fromisoformat(task['ends_at']),
                  datetime.fromisoformat(task['starts_at']) + timedelta(hours=4))
        return self.conn.execute(
            "SELECT 1 FROM assignments a JOIN task_instances t ON t.id=a.task_id "
            "LEFT JOIN task_outcomes o ON o.assignment_id=a.id "
            "LEFT JOIN refusals r ON r.assignment_id=a.id "
            "WHERE a.volunteer_id=? AND t.id!=? AND t.status IN ('assigned','in_progress') "
            "AND o.id IS NULL AND r.id IS NULL AND t.starts_at < ? AND t.ends_at > ? LIMIT 1",
            (vid, task['id'], end.isoformat(timespec='minutes'), task['starts_at'])).fetchone()

    def pair_options(self, task, ttype, eligible):
        by_id = {v.id: v for v in eligible}
        partners = {}
        # One lookup per volunteer, not per (volunteer, partner) pair: a city-sized
        # registry (ticket 15) would otherwise run O(n²) queries per proposal.
        fixed_of = {v.id: self.shift_pair(v.id, task) for v in eligible}
        free = None
        for v in eligible:
            fixed = fixed_of[v.id]
            if fixed:
                other = fixed['second_id'] if fixed['first_id'] == v.id else fixed['first_id']
                if (other in by_id and fixed['starts_at'] <= task['starts_at']
                        and fixed['ends_at'] >= task['ends_at']):
                    partners[v.id] = other
            elif needs_pair(task, ttype):
                if free is None:
                    free = {p.id for p in eligible if not fixed_of[p.id] and not self.shift_commitments(p.id, task)}
                    # Free volunteers by experience, lowest ID first.
                    by_exp = {flag: sorted(p.id for p in eligible if p.id in free and bool(p.experience) == flag)
                              for flag in (True, False)}
                if v.id not in free:
                    continue
                # Prefer one experienced and one new member; ties go to the lower ID.
                mine = bool(v.experience)
                choice = next((p for p in by_exp[not mine] + by_exp[mine] if p != v.id), None)
                if choice:
                    partners[v.id] = choice
        return partners

    def current_assignments(self, tid):
        lead = self.current_assignment(tid)
        link = self.conn.execute("SELECT partner_id FROM assignment_pairs WHERE lead_id=?",
                                 (lead['id'],)).fetchone()
        return [lead] + ([self.conn.execute("SELECT * FROM assignments WHERE id=?",
                                           (link[0],)).fetchone()] if link else [])

    def add_address(self, tid, actor, address, priority=0, last_checked_at=None, *, need_id=None):
        from .service import CoordinatorError, _required_text, parse_time
        from .safety import assert_permitted
        actor = _required_text(actor, 'staff name')
        address = _required_text(address, 'address')
        assert_permitted(address)
        task = self.get_task(tid)
        if CATALOG[task['type_id']].unit != ROUND or task['status'] not in ('open', 'proposed'):
            raise CoordinatorError('add addresses to an open round before assignment')
        try:
            priority = int(priority)
        except (ValueError, TypeError):
            raise CoordinatorError('address priority must be an integer')
        checked = parse_time(last_checked_at, 'last checked') if last_checked_at else None
        if checked and checked > self.clock():
            raise CoordinatorError('last checked cannot be in the future')
        with self.conn:
            cur = self.conn.execute(
                'INSERT INTO round_addresses(task_id,address,priority,last_checked_at,need_id) VALUES (?,?,?,?,?)',
                (tid, address, priority, checked.isoformat(timespec='minutes') if checked else None, need_id))
            self._event(actor, 'round.address_added', 'task', tid, {'address_id': cur.lastrowid,
                        'priority': priority, 'last_checked_at': last_checked_at})
        return cur.lastrowid

    def addresses(self, tid):
        return self.conn.execute(
            "SELECT a.*, COALESCE((SELECT outcome FROM address_outcomes o WHERE o.address_id=a.id "
            "ORDER BY o.id DESC LIMIT 1),'pending') AS outcome, COALESCE((SELECT reason FROM address_outcomes o WHERE o.address_id=a.id ORDER BY o.id DESC LIMIT 1),'') AS reason FROM round_addresses a "
            "WHERE task_id=? ORDER BY priority DESC, a.id", (tid,)).fetchall()

    def confirm_address(self, tid, address_id, actor, result="checked"):
        from .service import CoordinatorError, _required_text
        actor = _required_text(actor, 'staff name')
        self._require_status(self.get_task(tid), 'in_progress', doing='confirm an address')
        address = next((a for a in self.addresses(tid) if str(a['id']) == str(address_id)), None)
        if not address or address['outcome'] == 'done':
            raise CoordinatorError('unknown or already completed address')
        from .needs import VISIT_RESULTS
        if result not in VISIT_RESULTS:
            raise CoordinatorError('invalid visit result')
        with self.conn:
            cur = self.conn.execute("INSERT INTO address_outcomes(address_id,outcome,reason,at,actor) "
                              "VALUES (?,?,?,?,?)", (address['id'], 'done' if result == 'checked' else 'not_done',
                                                     '' if result == 'checked' else result, self._now(), actor))
            if address['need_id']:
                self._record_visit(address['need_id'], actor, result)
            if result != 'checked':
                self._raise_escalation(actor, result, task_id=tid, address_id=address['id'],
                                       key=f'address-result:{cur.lastrowid}')
            self._event(actor, 'round.address_done' if result == 'checked' else 'round.address_not_done',
                        'task', tid, {'address_id': address['id'], 'result': result})

    def break_pair(self, tid, returned_id, actor):
        from .service import CoordinatorError, _required_text
        actor = _required_text(actor, 'staff name')
        task = self.get_task(tid)
        self._require_status(task, 'in_progress', doing='break the pair')
        members = self.current_assignments(tid)
        if len(members) != 2 or returned_id not in {a['volunteer_id'] for a in members}:
            raise CoordinatorError('choose the returned member of the assigned pair')
        lead = members[0]
        pair = self.conn.execute('SELECT pair_id FROM assignment_pairs WHERE lead_id=?',
                                 (lead['id'],)).fetchone()[0]
        remaining = next(a for a in members if a['volunteer_id'] != returned_id)
        with self.conn:
            self.conn.execute('INSERT INTO pair_ends VALUES (?,?,?)', (pair, self._now(), actor))
            self._close(tid, actor, 'not_done', 'pair_broken', returned_ids={returned_id}, transaction=False)
            for address in self.addresses(tid):
                if address['outcome'] == 'done':
                    continue
                self.conn.execute("INSERT INTO address_outcomes(address_id,outcome,reason,at,actor) "
                                  "VALUES (?,'not_done','pair_broken',?,?)",
                                  (address['id'], self._now(), actor))
                # Near the check interval = 1 h before it (23 h by default), a conservative local
                # relay threshold. Unknown history escalates too.
                interval = 24
                if address['need_id']:
                    need = self.get_need(address['need_id'])
                    interval = self.check_interval_hours(need['priority'], need['check_type'])
                if task['type_id'] == 'SEN-1' and (not address['last_checked_at'] or
                        self.clock() - datetime.fromisoformat(address['last_checked_at']) >= timedelta(hours=interval - 1)):
                    self.conn.execute('INSERT INTO pair_escalations(task_id,address_id,at,actor) VALUES (?,?,?,?)',
                                      (tid, address['id'], self._now(), actor))
                    self._event(actor, 'address.escalated', 'task', tid,
                                {'address_id': address['id'], 'reason': 'pair_broken; near 24h unchecked',
                                 'recipient': 'emergency services; relay by radio or phone'})
            if task['type_id'] == 'SEN-1' and not self.addresses(tid):
                self.conn.execute('INSERT INTO pair_escalations(task_id,address_id,at,actor) VALUES (?,NULL,?,?)',
                                  (tid, self._now(), actor))
                self._event(actor, 'address.escalated', 'task', tid,
                            {'address_id': None, 'reason': 'pair_broken; unknown route history',
                             'recipient': 'emergency services; relay by radio or phone'})
            # Accepted later work cannot leave an intact-looking assignment to a broken pair.
            future = self.conn.execute("SELECT id FROM task_instances WHERE status='assigned'").fetchall()
            broken_members = {a['volunteer_id'] for a in members}
            for row in future:
                current = self.current_assignments(row['id'])
                if any(a['volunteer_id'] in broken_members for a in current):
                    self.refuse(row['id'], current[0]['volunteer_id'], actor, 'pair_broken', transaction=False)
            self._event(actor, 'pair.broken', 'task', tid, {'pair_id': pair, 'returned_id': returned_id,
                        'remaining_id': remaining['volunteer_id'], 'instruction': 'Stop round and return to point. '
                        'Confirm return before a human approves a new pair.'})

    def confirm_return(self, vid, actor):
        from .service import CoordinatorError, _required_text
        actor = _required_text(actor, 'staff name')
        co = self.pending_return(vid)
        if not co:
            raise CoordinatorError('no pending pair-break return for this volunteer')
        with self.conn:
            self.conn.execute('INSERT INTO volunteer_returns VALUES (?,?,?)',
                              (co['assignment_id'], self._now(), actor))
            self._event(actor, 'volunteer.returned', 'volunteer', vid, {'assignment_id': co['assignment_id']})

    def record_light(self, vid, actor, torch, charged_phone):
        from .service import _required_text, _required_bool
        actor = _required_text(actor, 'staff name')
        v = self.get_volunteer(vid)
        resources = dict(v.own_resources, torch=_required_bool(torch, 'torch'),
                         charged_phone=_required_bool(charged_phone, 'charged phone'))
        with self.conn:
            self.conn.execute('UPDATE volunteers SET own_resources=? WHERE id=?',
                              (json.dumps(resources), vid))
            self._event(actor, 'volunteer.light_recorded', 'volunteer', vid,
                        {k: resources[k] for k in ('torch', 'charged_phone')})
