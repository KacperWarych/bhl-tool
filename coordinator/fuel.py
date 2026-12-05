"""Local fuel accounting. Integer millilitres; no procurement or message delivery."""
from decimal import Decimal, DecimalException
from datetime import datetime

from .catalog import CATALOG
from .eligibility import ineligibility_reasons
from .priority import priority
from .pairs import after_dark, needs_pair

SHARED = 'shared'


def millilitres(value, field='fuel litres', positive=False):
    from .service import CoordinatorError
    try:
        litres = Decimal(str(value))
        ml = litres * 1000
        if not litres.is_finite() or ml != ml.to_integral_value() or ml < 0 or ml > 1000000000 or (positive and ml == 0):
            raise ValueError()
        return int(ml)
    except (DecimalException, ValueError, TypeError):
        raise CoordinatorError(f'{field}: use a finite nonnegative number, at most 3 decimal places' + (' and greater than zero' if positive else ''))


class FuelOperations:
    def fuel_balance(self, account=SHARED):
        total = self.conn.execute('SELECT COALESCE(SUM(delta_ml),0) FROM fuel_entries WHERE account=?', (account,)).fetchone()[0]
        held = self.conn.execute('SELECT COALESCE(SUM(r.amount_ml),0) FROM fuel_reservations r '
            'LEFT JOIN fuel_settlements s ON s.reservation_id=r.id WHERE r.account=? AND s.reservation_id IS NULL', (account,)).fetchone()[0]
        return dict(account=account, held_litres=total / 1000, reserved_litres=held / 1000, available_litres=(total-held) / 1000)

    def _fuel_available(self, account):
        b = self.fuel_balance(account)
        return round(b['available_litres'] * 1000)

    def _fuel_entry(self, account, delta, actor, reason, tid=None):
        self.conn.execute('INSERT INTO fuel_entries(account,delta_ml,at,actor,reason) VALUES (?,?,?,?,?)',
                          (account, delta, self._now(), actor, reason))
        self._event(actor, 'fuel.recorded', 'task' if tid else 'fuel', tid or account,
                    dict(account=account, delta_ml=delta, reason=reason))

    def record_fuel(self, actor, litres, volunteer_id=None):
        """Record current measured holdings, not a repeatedly credited check-in."""
        from .service import CoordinatorError, _required_text
        actor = _required_text(actor, 'staff name')
        account = volunteer_id or SHARED
        if volunteer_id:
            self.get_volunteer(volunteer_id)
        amount = millilitres(litres)
        self.conn.execute('BEGIN IMMEDIATE')
        try:
            balance = self.fuel_balance(account)
            if amount < round(balance['reserved_litres'] * 1000):
                raise CoordinatorError('fuel measurement cannot be below active reservations; settle the trip first')
            self._fuel_entry(account, amount - round(balance['held_litres'] * 1000), actor, 'measured holdings')
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    def set_route_fuel(self, tid, actor, route_litres, reserve_litres=2):
        from .service import CoordinatorError, _required_text
        actor = _required_text(actor, 'staff name')
        route = millilitres(route_litres, 'route litres', positive=True)
        reserve = millilitres(reserve_litres, 'reserve litres', positive=True)
        with self.conn:
            task, tt = self._checked_task(tid)
            if not tt.needs_car or task['status'] not in ('open', 'proposed'):
                raise CoordinatorError('set route fuel only on a waiting driver task')
            self.conn.execute('UPDATE task_instances SET route_fuel_ml=?, reserve_fuel_ml=? WHERE id=?', (route, reserve, tid))
            self._event(actor, 'fuel.route_estimated', 'task', tid, dict(route_ml=route, reserve_ml=reserve))

    def _fuel_drivers(self, task):
        tt = CATALOG[task['type_id']]
        busy, refused = self._overlapping_assignments(task), self.refused_by(task['id'])
        choices = [v for v in self.list_volunteers() if v.id not in busy and v.id not in refused
            and not self.pending_return(v.id)
            and not ineligibility_reasons(v, tt, datetime.fromisoformat(task['starts_at']), datetime.fromisoformat(task['ends_at']))
            and not self.fatigue_reasons(v, task, tt)
            and (not after_dark(task, tt) or any(v.own_resources.get(k) is True for k in ('torch', 'charged_phone')))]
        partners = self.pair_options(task, tt, choices)
        return [v for v in choices if not (needs_pair(task, tt) or self.shift_pair(v.id, task)) or v.id in partners]

    def fuel_allowance(self, task):
        """Unaccepted higher-priority demand holds fuel virtually, without booking it.

        Use the funded candidate requiring least shared fuel; ties use ID. Personal
        fuel stays with its holder. Reservations, unlike intentions, persist.
        """
        pool = self._fuel_available(SHARED)
        own = {v.id: self._fuel_available(v.id) for v in self.list_volunteers()}
        waiting = self.conn.execute("SELECT * FROM task_instances WHERE status IN ('open','proposed') AND id!=?", (task['id'],)).fetchall()
        for other in sorted(waiting, key=lambda t: priority(t, self.clock())[0]):
            if priority(other, self.clock())[0] >= priority(task, self.clock())[0]:
                break
            tt = CATALOG[other['type_id']]
            if not tt.needs_car or other['route_fuel_ml'] is None or self.task_emergency(other['id']):
                continue
            need = other['route_fuel_ml'] + other['reserve_fuel_ml']
            choices = self._fuel_drivers(other)
            choices.sort(key=lambda v: (max(0, need-own[v.id]), v.id))
            if choices:
                v = choices[0]
                personal = min(need, own[v.id])
                if need-personal <= pool:
                    own[v.id] -= personal
                    pool -= need-personal
        return own, pool

    def fuel_reasons(self, task, tt, vid, allowance):
        if not tt.needs_car:
            return []
        if task['route_fuel_ml'] is None:
            return ['fuel: route estimate required before assignment']
        own, pool = allowance
        need = task['route_fuel_ml'] + task['reserve_fuel_ml']
        if own.get(vid, 0) + pool < need:
            return [f'fuel: route plus reserve needs {need/1000:g} l; { (own.get(vid,0)+pool)/1000:g} l available after higher-priority demand']
        return []

    def _request_fuel(self, task, actor):
        if not CATALOG[task['type_id']].needs_car or task['route_fuel_ml'] is None:
            return
        own, pool = self.fuel_allowance(task)
        drivers = self._fuel_drivers(task)
        available = max((own[v.id]+pool for v in drivers), default=pool)
        need = task['route_fuel_ml'] + task['reserve_fuel_ml']
        shortage = max(0, need-available)
        if not shortage:
            return
        key = f"{task['id']}:{self._times_not_done(task['id'])}:{need}:{available}"
        cur = self.conn.execute('INSERT OR IGNORE INTO fuel_requests(task_id,shortage_ml,at,actor,dedupe_key) VALUES (?,?,?,?,?)',
                               (task['id'], shortage, self._now(), actor, key))
        if cur.rowcount:
            self._event(actor, 'fuel.requested', 'task', task['id'], dict(shortage_ml=shortage, recipient='HQ', delivery='local relay required'))

    def fuel_requests(self):
        return [dict(r) for r in self.conn.execute('SELECT * FROM fuel_requests ORDER BY id')]

    def _reserve_fuel(self, task, vid, assignment_id, actor):
        from .service import CoordinatorError
        if not CATALOG[task['type_id']].needs_car:
            return
        allowance = self.fuel_allowance(task)
        reasons = self.fuel_reasons(task, CATALOG[task['type_id']], vid, allowance)
        if reasons:
            raise CoordinatorError('; '.join(reasons))
        need = task['route_fuel_ml'] + task['reserve_fuel_ml']
        personal = min(need, allowance[0][vid])
        for account, amount in ((vid, personal), (SHARED, need-personal)):
            if amount:
                self.conn.execute('INSERT INTO fuel_reservations(assignment_id,account,amount_ml) VALUES (?,?,?)', (assignment_id, account, amount))
        self._event(actor, 'fuel.reserved', 'task', task['id'], dict(assignment_id=assignment_id, personal_ml=personal, shared_ml=need-personal))

    def _settle_fuel(self, tid, actor, used_ml):
        from .service import CoordinatorError
        rows = self.conn.execute('SELECT r.* FROM fuel_reservations r JOIN assignments a ON a.id=r.assignment_id '
            'LEFT JOIN fuel_settlements s ON s.reservation_id=r.id WHERE a.task_id=? AND s.reservation_id IS NULL '
            "ORDER BY CASE WHEN r.account='shared' THEN 1 ELSE 0 END,r.id", (tid,)).fetchall()
        if not rows:
            return
        if used_ml > sum(r['amount_ml'] for r in rows):
            raise CoordinatorError('actual fuel used exceeds reservation; correct the amount before closing')
        remaining = used_ml
        for row in rows:
            spent = min(remaining, row['amount_ml'])
            remaining -= spent
            self.conn.execute('INSERT INTO fuel_settlements VALUES (?,?,?,?,?)', (row['id'], spent, self._now(), actor, tid))
            if spent:
                self._fuel_entry(row['account'], -spent, actor, 'trip consumption', tid)
        self._event(actor, 'fuel.settled', 'task', tid, dict(used_ml=used_ml, released_ml=sum(r['amount_ml'] for r in rows)-used_ml))
