"""Needs registry and local emergency relay facts. No diagnoses or medical triage."""
from datetime import datetime, timedelta
from contextlib import nullcontext
import unicodedata

from . import db

CATEGORIES = ('welfare_check', 'water', 'food', 'warmth', 'transport', 'care_support')
HEALTH_LEVELS = ('none', 'vulnerable', 'dependent')
VISIT_RESULTS = ('checked', 'no_answer', 'person_unwell', 'beyond_competence')
WATCHER = 'coordinator:needs-watch'


def priority_score(health, age, floor, living_alone):
    """Local logistical ordering only; not a diagnosis or clinical triage score."""
    parts = dict(health=HEALTH_LEVELS.index(health) * 4,
                 age=2 if age >= 80 else 1 if age >= 65 else 0,
                 floor=min(floor, 10), living_alone=3 if living_alone else 0)
    return sum(parts.values()), parts


def emergency_reason(reason):
    text = ''.join(c for c in unicodedata.normalize('NFKD', reason.lower().replace('_', ' '))
                   if not unicodedata.combining(c))
    groups = {
        'no answer': ('no answer', 'not answering', 'brak odpowiedzi', 'nie odpowiada'),
        'person unwell': ('unwell', 'zle sie czuje'),
        'beyond competence': ('beyond competence', 'poza kompetencjami'),
    }
    for result, terms in groups.items():
        if any(term in text for term in terms):
            return result
    return None


class NeedsOperations:
    def register_need(self, actor, *, name, address, category, health, age, floor,
                      living_alone, last_checked_at=None, check_type='SEN-1'):
        return self.register_needs(actor, [dict(
            name=name, address=address, category=category, health=health, age=age, floor=floor,
            living_alone=living_alone, last_checked_at=last_checked_at, check_type=check_type)])[0]

    def register_needs(self, actor, rows):
        """Register people in one transaction (e.g. the registry loaded before the crisis).

        Every row is validated exactly as a single registration; the 24 h check runs
        once at the end, so loading a city-sized registry stays linear.
        """
        from .service import _required_text
        actor = _required_text(actor, 'staff name')
        clean = [self._valid_need(row) for row in rows]
        ids = []
        with self.conn:
            for name, address, category, health, age, floor, alone, check_type, checked in clean:
                nid = db.next_id(self.conn, 'needs', 'N')
                score = priority_score(health, age, floor, alone)[0]
                self.conn.execute('INSERT INTO needs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                                  (nid, name, address, category, health, age, floor, int(alone), check_type,
                                   checked.isoformat(timespec='minutes') if checked else None,
                                   self._now(), actor, score))
                self._event(actor, 'need.registered', 'need', nid, {'priority': score})
                ids.append(nid)
            self._check_needs_unchecked()
        return ids

    def _valid_need(self, row):
        from .service import CoordinatorError, _required_text, _required_bool, parse_time
        name, address = _required_text(row.get('name'), 'name'), _required_text(row.get('address'), 'address')
        category, health = row.get('category'), row.get('health')
        check_type, age, floor = row.get('check_type', 'SEN-1'), row.get('age'), row.get('floor')
        if category not in CATEGORIES or health not in HEALTH_LEVELS or check_type not in ('SEN-1', 'SEN-2'):
            raise CoordinatorError('select a needs category, health vulnerability level and SEN-1/2 check type')
        try:
            # Reject fractional and boolean values instead of silently truncating intake.
            if str(age).strip() != str(int(age)) or str(floor).strip() != str(int(floor)):
                raise ValueError()
            age, floor = int(age), int(floor)
            if not 0 <= age <= 130 or not 0 <= floor <= 100:
                raise ValueError()
        except (ValueError, TypeError):
            raise CoordinatorError('age must be 0–130 and floor 0–100, as integers')
        alone = _required_bool(row.get('living_alone'), 'living alone')
        last_checked_at = row.get('last_checked_at')
        checked = parse_time(last_checked_at, 'last checked') if last_checked_at else None
        if checked and (checked.tzinfo is not None or checked > self.clock()):
            raise CoordinatorError('last checked must be a local time, not in the future')
        return name, address, category, health, age, floor, alone, check_type, checked

    def _needs_sync_view(self):
        """Sync projections of needs and visits, re-read only when either table changed.

        Treat the result as read-only. Cached on the sync cursor, so a city-sized
        registry (ticket 15) is not re-parsed on every eligibility check.
        """
        # change_id too: a rolled-back write can free a seq number for reuse.
        cursor = tuple(tuple(self.conn.execute('SELECT seq, change_id FROM sync_changes WHERE table_name=? '
                                               'ORDER BY seq DESC LIMIT 1', (t,)).fetchone() or ())
                       for t in ('needs', 'need_visits'))
        cached = getattr(self, '_needs_sync_cache', None)
        if cached and cached[0] == cursor:
            return cached[1], cached[2]
        shared = {r['fields']['id']: r['fields'] for r in self.sync_records('needs') if 'id' in r['fields']}
        visits_by_need = {}
        for record in self.sync_records('need_visits'):
            visit = record['fields']
            visits_by_need.setdefault(visit.get('need_id'), []).append(visit)
        self._needs_sync_cache = (cursor, shared, visits_by_need)
        return shared, visits_by_need

    def list_needs(self, ids=None):
        """All people, or only ``ids`` (same rows, without reading the whole registry)."""
        rows = []
        shared, visits_by_need = self._needs_sync_view()
        if ids is None:
            source = self.conn.execute('SELECT * FROM needs ORDER BY priority DESC, id').fetchall()
            latest_checked = dict(self.conn.execute(
                "SELECT need_id, MAX(at) FROM need_visits WHERE result='checked' GROUP BY need_id").fetchall())
        else:
            ids = sorted(set(ids))
            marks = ','.join('?' * len(ids))
            source = self.conn.execute(f'SELECT * FROM needs WHERE id IN ({marks})', ids).fetchall()
            latest_checked = dict(self.conn.execute(
                f"SELECT need_id, MAX(at) FROM need_visits WHERE result='checked' AND need_id IN ({marks}) "
                'GROUP BY need_id', ids).fetchall())
        if self.is_hq:
            source = [v for v in shared.values() if ids is None or v['id'] in ids]
        for r in source:
            row = dict(r)
            row.update(shared.get(r['id'], {}))
            visits = visits_by_need.get(r['id'], [])
            row['status'] = self.sync_need_status(r['id'], visits, row['last_checked_at'])
            latest = latest_checked.get(r['id'])
            checked_times = [row['last_checked_at']] if row['last_checked_at'] else []
            if latest:
                checked_times.append(latest)
            checked_times += [v['at'] for v in visits
                              if v.get('need_id') == r['id'] and v.get('result') == 'checked']
            row['last_checked_at'] = max(checked_times, default=None)
            row['priority'], row['priority_parts'] = priority_score(row['health'], row['age'], row['floor'], row['living_alone'])
            rows.append(row)
        return sorted(rows, key=lambda n: (-n['priority'], n['id']))

    def get_need(self, nid):
        from .service import CoordinatorError
        row = next(iter(self.list_needs([nid])), None)
        if not row:
            raise CoordinatorError('unknown need')
        return row

    def volunteer_needs(self):
        # Explicit projection: no raw row, health, age, living-alone flag, score or visit notes.
        return [{k: n[k] for k in ('address', 'name', 'category')} for n in self.list_needs()]

    def _raise_escalation(self, actor, reason, *, need_id=None, task_id=None, address_id=None, key):
        cur = self.conn.execute('INSERT OR IGNORE INTO needs_escalations '
                                '(need_id,task_id,address_id,reason,at,actor,dedupe_key) VALUES (?,?,?,?,?,?,?)',
                                (need_id, task_id, address_id, reason, self._now(), actor, key))
        if cur.rowcount:
            self._event(actor, 'need.escalated', 'need' if need_id else 'task', need_id or task_id,
                        {'escalation_id': cur.lastrowid, 'reason': reason, 'address_id': address_id,
                         'recipient': 'emergency services; staff relay by radio or phone'})

    def record_visit(self, nid, actor, result):
        from .service import CoordinatorError, _required_text
        actor = _required_text(actor, 'staff name')
        self.get_need(nid)
        if result not in VISIT_RESULTS:
            raise CoordinatorError('select checked, no_answer, person_unwell or beyond_competence')
        with self.conn:
            self._record_visit(nid, actor, result)

    def _record_visit(self, nid, actor, result):
        cur = self.conn.execute('INSERT INTO need_visits(need_id,result,at,actor) VALUES (?,?,?,?)',
                                (nid, result, self._now(), actor))
        self._event(actor, 'need.visited', 'need', nid, {'result': result, 'visit_id': cur.lastrowid})
        if result != 'checked':
            self._raise_escalation(actor, result, need_id=nid, key=f'visit:{cur.lastrowid}')

    def _check_needs_unchecked(self, need_ids=None):
        # 24 h for everyone unless a named staff member adopted a check policy (ticket 15).
        policy = self.check_policy()
        for n in self.list_needs(need_ids):
            checked = n['last_checked_at']
            hours = self.check_interval_hours(n['priority'], n['check_type'], policy)
            if n['check_type'] == 'SEN-1' and (not checked or
                    self.clock() - datetime.fromisoformat(checked) > timedelta(hours=hours)):
                self._raise_escalation(WATCHER, f'unchecked >{hours}h' if checked else 'unknown check history',
                                       need_id=n['id'], key=f"overdue:{n['id']}:{checked}")

    def check_needs(self):
        if self.is_hq:
            return
        with nullcontext() if self.conn.in_transaction else self.conn:
            self._check_needs_unchecked()
            self._check_route_addresses()

    def _check_route_addresses(self, task_id=None):
        # Existing ticket-05 route lists also receive the 24h safety rule.
        for a in self.conn.execute("SELECT a.* FROM round_addresses a JOIN task_instances t ON t.id=a.task_id "
                                   "WHERE t.type_id='SEN-1' AND a.need_id IS NULL AND (? IS NULL OR t.id=?)",
                                   (task_id, task_id)).fetchall():
            latest = self.conn.execute("SELECT at FROM address_outcomes WHERE address_id=? AND outcome='done' "
                                       'ORDER BY id DESC LIMIT 1', (a['id'],)).fetchone()
            checked = latest[0] if latest else a['last_checked_at']
            if checked and self.clock() - datetime.fromisoformat(checked) > timedelta(hours=24):
                self._raise_escalation(WATCHER, 'unchecked >24h' if checked else 'unknown check history',
                    task_id=a['task_id'], address_id=a['id'], key=f"address:{a['id']}:{checked}")

    def escalations(self):
        self.check_needs()
        if self.is_hq:
            resolutions = {tuple(r['key']) for r in self.sync_records('escalation_resolutions')}
            needs = {n['id']: n for n in self.list_needs()}
            rows = []
            for record in self.sync_records('needs_escalations'):
                if tuple(record['key']) not in resolutions:
                    row = dict(record['fields'], source='sync')
                    row['id'] = ':'.join(map(str, record['key']))
                    n = needs.get(row.get('need_id'))
                    if n:
                        row.update({k: n[k] for k in ('address', 'name', 'category')})
                    rows.append(row)
            return rows
        rows = [dict(r, source='needs') for r in self.conn.execute(
            'SELECT e.* FROM needs_escalations e LEFT JOIN escalation_resolutions r ON r.escalation_id=e.id '
            'WHERE r.escalation_id IS NULL ORDER BY e.id')]
        for row in rows:
            if row['need_id']:
                n = self.get_need(row['need_id'])
                row.update(address=n['address'], name=n['name'], category=n['category'])
            elif row['address_id']:
                row['address'] = self.conn.execute('SELECT address FROM round_addresses WHERE id=?',
                                                  (row['address_id'],)).fetchone()[0]
            else:
                task = self.get_task(row['task_id'])
                row['address'] = ' '.join(task[k] for k in ('street', 'building', 'stairwell', 'site', 'destination')).strip()
        # Keep the existing pair-break relay instructions visible too.
        rows += [dict(r, source='pair', reason='pair_broken') for r in self.conn.execute('SELECT * FROM pair_escalations ORDER BY id')]
        return rows

    def resolve_escalation(self, eid, actor, confirmation):
        from .service import CoordinatorError, _required_text
        actor = _required_text(actor, 'staff name')
        confirmation = _required_text(confirmation, 'services handling confirmation')
        with self.conn:
            if not self.conn.execute('SELECT 1 FROM needs_escalations e WHERE id=? AND NOT EXISTS '
                                     '(SELECT 1 FROM escalation_resolutions r WHERE r.escalation_id=e.id)', (eid,)).fetchone():
                raise CoordinatorError('unknown or already resolved escalation')
            self.conn.execute('INSERT INTO escalation_resolutions VALUES (?,?,?,?)',
                              (eid, self._now(), actor, confirmation))
            self._event(actor, 'escalation.resolved', 'escalation', str(eid), {'confirmation': confirmation})

    def link_need(self, tid, nid, actor):
        from .service import CoordinatorError
        n = self.get_need(nid)
        task = self.get_task(tid)
        if task['type_id'] != n['check_type']:
            raise CoordinatorError('round type must match registry check type')
        if not self.is_hq:
            with nullcontext() if self.conn.in_transaction else self.conn:
                self._check_needs_unchecked([nid])
        if self.conn.execute('SELECT 1 FROM needs_escalations e LEFT JOIN escalation_resolutions r '
                             'ON r.escalation_id=e.id WHERE e.need_id=? AND r.escalation_id IS NULL', (nid,)).fetchone():
            raise CoordinatorError('emergency services handling required; cannot add this need to a volunteer round')
        # add_address owns the transaction; include the link in that same transaction.
        return self.add_address(tid, actor, n['address'], n['priority'], n['last_checked_at'], need_id=nid)

    def task_emergency(self, tid):
        # Check current times directly as well as persisted escalation facts, so a
        # stale proposal cannot authorize departure after the 24h boundary. Only this
        # task's people and addresses: the watcher and escalations() check everyone.
        if not self.is_hq:
            people = [r[0] for r in self.conn.execute(
                'SELECT DISTINCT n.id FROM needs n JOIN round_addresses a ON a.need_id=n.id OR a.address=n.address '
                'WHERE a.task_id=?', (tid,))]
            with nullcontext() if self.conn.in_transaction else self.conn:
                if people:
                    self._check_needs_unchecked(people)
                self._check_route_addresses(tid)
        return self.conn.execute('SELECT 1 FROM needs_escalations e LEFT JOIN escalation_resolutions r '
            'ON r.escalation_id=e.id WHERE r.escalation_id IS NULL AND (e.task_id=? OR e.need_id IN '
            '(SELECT n.id FROM needs n JOIN round_addresses a ON a.need_id=n.id OR a.address=n.address '
            'WHERE a.task_id=?)) LIMIT 1', (tid, tid)).fetchone() is not None
