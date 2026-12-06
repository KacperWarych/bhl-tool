"""Offline encrypted runner exchange. Remote operations remain read-only facts.

AES-256-CBC (system OpenSSL) with independent PBKDF2-HMAC-SHA256 keys and
an encrypt-then-MAC envelope. Authentication is checked before decryption.
"""
import hashlib
import hmac
import json
import os
import subprocess
import uuid
import sqlite3
import math
from contextlib import contextmanager
from datetime import datetime

MAGIC = b'BHLUSB1\x00'
MAX_CONTAINER = 32 * 1024 * 1024
ITERATIONS = 200000
SCHEMA = """
CREATE TABLE IF NOT EXISTS sync_changes (
 seq INTEGER PRIMARY KEY AUTOINCREMENT, change_id TEXT NOT NULL UNIQUE,
 origin TEXT NOT NULL, table_name TEXT NOT NULL, row_key TEXT NOT NULL,
 patch TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sync_requests (
 id TEXT PRIMARY KEY, sender TEXT NOT NULL, recipient TEXT NOT NULL,
 text TEXT NOT NULL, actor TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sync_acceptances (
 request_id TEXT PRIMARY KEY, actor TEXT NOT NULL, at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS sync_changes_table ON sync_changes(table_name, seq);
CREATE TRIGGER IF NOT EXISTS sync_changes_no_update BEFORE UPDATE ON sync_changes
 BEGIN SELECT RAISE(ABORT,'sync changes are append-only'); END;
CREATE TRIGGER IF NOT EXISTS sync_changes_no_delete BEFORE DELETE ON sync_changes
 BEGIN SELECT RAISE(ABORT,'sync changes are append-only'); END;
"""


# Tables whose primary key is already globally unique (registry IDs, Lilit UUIDs).
GLOBAL_KEY_TABLES = ('needs', 'volunteers', 'task_instances', 'proposals', 'sync_requests',
                     'sync_acceptances', 'lilit_intakes')


def tables(conn):
    return [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' AND name NOT IN ('meta','task_types','sync_changes')")]


def install(conn):
    """Transactional outbox for all operational writes, including the audit log.

    Keys for integer IDs carry the source point; registry IDs are already global.
    Existing rows are bootstrapped on migration without changing their history.
    """
    conn.executescript(SCHEMA)
    for table in tables(conn):
        cols = list(conn.execute(f'PRAGMA table_info({table})'))
        keys = [r[1] for r in sorted(cols, key=lambda r: r[5]) if r[5]]
        names = [r[1] for r in cols]
        key = "json_array(" + ','.join('NEW.' + k for k in keys) + ')'
        if table not in GLOBAL_KEY_TABLES:
            key = "json_array((SELECT value FROM meta WHERE key='point_id')," + ','.join('NEW.' + k for k in keys) + ')'
        pairs = ','.join(f"'{n}',NEW.{n}" for n in names)
        patch = f'json_object({pairs})'
        # On update only changed fields get new timestamps: unrelated fields
        # retain their original writes, even after concurrent offline edits.
        changed = ' OR '.join(f'NEW.{n} IS NOT OLD.{n}' for n in names)
        changed_keys = ','.join(f"CASE WHEN NEW.{n} IS NOT OLD.{n} THEN '{n}' END" for n in names)
        update = (f"(SELECT json_group_object(key,value) FROM json_each({patch}) "
                  f"WHERE key IN ({changed_keys}))")
        for op, value, condition in [('INSERT', patch, ''), ('UPDATE', update, ' AND (' + changed + ')')]:
            conn.execute(f"CREATE TRIGGER IF NOT EXISTS sync_capture_{table}_{op.lower()} AFTER {op} ON {table} "
                         f"WHEN bhl_capture()=1{condition} BEGIN INSERT INTO sync_changes"
                         "(change_id,origin,table_name,row_key,patch,at) VALUES "
                         f"(lower(hex(randomblob(16))),(SELECT value FROM meta WHERE key='point_id'),'{table}',{key},{value},bhl_now()); END")
        for op in ('UPDATE', 'DELETE') if table in ('sync_requests', 'sync_acceptances') else ():
            conn.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_no_{op.lower()} BEFORE {op} ON {table} "
                         f"BEGIN SELECT RAISE(ABORT,'{table} is append-only'); END")
        # Bootstrap once. sqlite row keys remain stable across reopening.
        for row in conn.execute(f'SELECT * FROM {table}').fetchall():
            record = dict(row)
            rowkey = [record[k] for k in keys]
            if table not in GLOBAL_KEY_TABLES:
                rowkey.insert(0, conn.execute("SELECT value FROM meta WHERE key='point_id'").fetchone()[0])
            encoded = json.dumps(rowkey, separators=(',', ':'))
            if not conn.execute('SELECT 1 FROM sync_changes WHERE table_name=? AND row_key=?', (table, encoded)).fetchone():
                at = next((record[n] for n in ('occurred_at', 'at', 'created_at', 'registered_at', 'accepted_at', 'recorded_at') if record.get(n)), datetime.now().isoformat(timespec='seconds'))
                conn.execute('INSERT INTO sync_changes(change_id,origin,table_name,row_key,patch,at) VALUES (?,?,?,?,?,?)',
                             (uuid.uuid4().hex, conn.execute("SELECT value FROM meta WHERE key='point_id'").fetchone()[0], table, encoded, json.dumps(record), at))


def _error(message):
    from .service import CoordinatorError
    return CoordinatorError(message)


def _password(passphrase):
    if not isinstance(passphrase, str) or not 12 <= len(passphrase) <= 512 or '\n' in passphrase or '\r' in passphrase or '\x00' in passphrase:
        raise _error('Use a point passphrase of at least 12 characters, without line breaks.')
    return passphrase.encode('utf-8')


def _cipher(data, password, decrypt=False):
    # The passphrase travels through a pipe, never argv, an environment variable
    # or the USB filesystem. Plaintext only exists in process memory.
    read_fd, write_fd = os.pipe()
    try:
        os.write(write_fd, password + b'\n')
        os.close(write_fd)
        write_fd = None
        result = subprocess.run(['openssl', 'enc', '-aes-256-cbc', '-pbkdf2', '-iter', str(ITERATIONS),
                                 '-md', 'sha256', '-pass', f'fd:{read_fd}', '-d' if decrypt else '-e'],
                                input=data, capture_output=True, pass_fds=(read_fd,), timeout=30)
        if result.returncode:
            raise _error('Local OpenSSL encryption failed; no data was imported.')
        return result.stdout
    except (OSError, subprocess.SubprocessError):
        raise _error('Sync requires local OpenSSL with AES-256-CBC and PBKDF2 support.')
    finally:
        os.close(read_fd)
        if write_fd is not None:
            os.close(write_fd)


def encrypt(data, passphrase):
    password = _password(passphrase)
    salt = os.urandom(16)
    key = hashlib.pbkdf2_hmac('sha256', password, b'BHL-MAC:' + salt, ITERATIONS)
    body = MAGIC + salt + _cipher(data, password)
    return body + hmac.digest(key, body, 'sha256')


def decrypt(container, passphrase):
    password = _password(passphrase)
    if len(container) > MAX_CONTAINER or len(container) < 80 or not container.startswith(MAGIC):
        raise _error('Invalid or oversized BHL encrypted container.')
    salt = container[len(MAGIC):len(MAGIC) + 16]
    key = hashlib.pbkdf2_hmac('sha256', password, b'BHL-MAC:' + salt, ITERATIONS)
    if not hmac.compare_digest(container[-32:], hmac.digest(key, container[:-32], 'sha256')):
        raise _error('Wrong point passphrase or damaged/tampered container; nothing imported.')
    return _cipher(container[len(MAGIC) + 16:-32], password, True)


class SyncOperations:
    @contextmanager
    def _sync_importing(self):
        self._sync_state['capture'] = False
        self._sync_state['importing'] = True
        if self.is_hq:
            self.conn.set_authorizer(self._hq_authorizer)
        try:
            yield
        finally:
            self._sync_state['capture'] = True
            self._sync_state['importing'] = False
            if self.is_hq:
                self.conn.set_authorizer(self._hq_authorizer)

    def sync_records(self, table=None):
        """Read-only per-field LWW projection; source row IDs never become local assignments."""
        records = {}
        sql = 'SELECT * FROM sync_changes' + (' WHERE table_name=?' if table else '') + ' ORDER BY at,change_id'
        for change in self.conn.execute(sql, (table,) if table else ()):
            key = (change['table_name'], change['row_key'])
            records.setdefault(key, {}).update(json.loads(change['patch']))
        return [dict(table=t, key=json.loads(k), fields=v) for (t, k), v in sorted(records.items())]

    def export_sync(self, actor, passphrase, since=0, limit=5000):
        from .service import _required_text
        actor = _required_text(actor, 'staff name')
        try:
            since = int(since)
            limit = int(limit)
            if not 1 <= limit <= 50000:
                raise ValueError()
        except (ValueError, TypeError):
            raise _error('since must be nonnegative and limit must be 1–50000 changes')
        with self.conn, self._sync_importing():
            end = self.conn.execute('SELECT COALESCE(MAX(seq),0) FROM sync_changes').fetchone()[0]
            if since < 0 or since > end:
                raise _error('since must be between zero and this store’s latest cursor')
            changes = [dict(r) for r in self.conn.execute('SELECT * FROM sync_changes WHERE seq>? AND seq<=? ORDER BY seq LIMIT ?', (since, end, limit))]
            end = changes[-1]['seq'] if changes else since
            payload = dict(version=1, sender=self.point_id, cursor=end, changes=changes)
            raw = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode()
            if len(raw) > MAX_CONTAINER - 1024:
                raise _error('Diff exceeds the 32 MiB container limit; lower --limit and retry from the same cursor.')
            container = encrypt(raw, passphrase)
            self._event(actor, 'sync.exported', 'sync', self.point_id, {'since': since, 'cursor': end, 'changes': len(changes), 'sha256': hashlib.sha256(container).hexdigest()})
        return container, end

    def import_sync(self, actor, container, passphrase):
        from .service import _required_text
        actor = _required_text(actor, 'staff name')
        plaintext = decrypt(container, passphrase)
        try:
            payload = json.loads(plaintext)
            if payload['version'] != 1 or not isinstance(payload['sender'], str) or not isinstance(payload['changes'], list):
                raise ValueError()
            known = {t: {r[1] for r in self.conn.execute(f'PRAGMA table_info({t})')} for t in tables(self.conn)}
            for change in payload['changes']:
                if set(change) != {'seq','change_id','origin','table_name','row_key','patch','at'}:
                    raise ValueError()
                if any(not isinstance(change[k], str) or not change[k] for k in ('change_id','origin','table_name','row_key','patch','at')):
                    raise ValueError()
                stamp = datetime.fromisoformat(change['at'])
                if stamp.tzinfo is not None:
                    raise ValueError()
                patch = json.loads(change['patch'])
                if change['table_name'] not in known or not isinstance(patch, dict) or not patch or not set(patch) <= known[change['table_name']]:
                    raise ValueError()
                rowkey = json.loads(change['row_key'])
                if not isinstance(rowkey, list) or not rowkey or any(not isinstance(k, (str, int)) for k in rowkey):
                    raise ValueError()
                if json.dumps(rowkey, separators=(',', ':')) != change['row_key']:
                    raise ValueError()
                if any(v is not None and type(v) not in (str, int, float) for v in patch.values()):
                    raise ValueError()
                if any(isinstance(v, float) and not math.isfinite(v) for v in patch.values()):
                    raise ValueError()
                existing = self.conn.execute('SELECT * FROM sync_changes WHERE change_id=?', (change['change_id'],)).fetchone()
                if existing and any(existing[k] != change[k] for k in ('origin','table_name','row_key','patch','at')):
                    raise _error('Conflicting change identity; nothing imported.')
        except (KeyError, ValueError, TypeError, UnicodeError, RecursionError, AttributeError):
            raise _error('Invalid sync diff; nothing imported.')
        try:
            return self._apply_sync(actor, payload, container)
        except (sqlite3.DatabaseError, KeyError, TypeError, ValueError):
            raise _error('Invalid merged registry data; nothing imported.')

    def _apply_sync(self, actor, payload, container):
        inserted = 0
        with self.conn, self._sync_importing():
            self.conn.execute('BEGIN IMMEDIATE')
            for change in payload['changes']:
                existing = self.conn.execute('SELECT * FROM sync_changes WHERE change_id=?', (change['change_id'],)).fetchone()
                if existing and any(existing[k] != change[k] for k in ('origin','table_name','row_key','patch','at')):
                    raise _error('Conflicting change identity; nothing imported.')
                cur = self.conn.execute('INSERT OR IGNORE INTO sync_changes(change_id,origin,table_name,row_key,patch,at) VALUES (?,?,?,?,?,?)',
                                        tuple(change[k] for k in ('change_id','origin','table_name','row_key','patch','at')))
                inserted += cur.rowcount
            if inserted:
                self._merge_sync_needs()
                self._event(actor, 'sync.imported', 'sync', payload['sender'], {'changes': inserted, 'sha256': hashlib.sha256(container).hexdigest()})
        return {'imported': inserted, 'sender': payload['sender']}

    def _merge_sync_needs(self):
        # Needs are the shared registry. Other points' assignments, vetting and
        # fuel reservations are view-only; import cannot authorize local work.
        for record in self.sync_records('needs'):
            n = record['fields']
            from .needs import CATEGORIES, HEALTH_LEVELS
            if (n.get('category') not in CATEGORIES or n.get('health') not in HEALTH_LEVELS
                    or n.get('check_type') not in ('SEN-1', 'SEN-2')
                    or type(n.get('age')) is not int or not 0 <= n['age'] <= 130
                    or type(n.get('floor')) is not int or not 0 <= n['floor'] <= 100
                    or n.get('living_alone') not in (0, 1)
                    or not all(isinstance(n.get(k), str) and n[k].strip() for k in ('id', 'name', 'address', 'actor', 'created_at'))
                    or record['key'] != [n['id']]):
                raise _error('Invalid merged needs registry fields.')
            for field in ('last_checked_at', 'created_at'):
                if n.get(field) and datetime.fromisoformat(n[field]).tzinfo is not None:
                    raise _error('Needs timestamps must use local time.')
            cols = [r[1] for r in self.conn.execute('PRAGMA table_info(needs)')]
            if not self.is_hq and set(cols) <= n.keys() and not self.conn.execute('SELECT 1 FROM needs WHERE id=?', (n['id'],)).fetchone():
                self.conn.execute(f"INSERT INTO needs({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})", tuple(n[k] for k in cols))
        for record in self.sync_records('need_visits'):
            visit = record['fields']
            if (visit.get('result') not in ('checked', 'no_answer', 'person_unwell', 'beyond_competence')
                    or not isinstance(visit.get('actor'), str) or not visit['actor'].strip()
                    or datetime.fromisoformat(visit['at']).tzinfo is not None):
                raise _error('Invalid merged visit fields.')
            if self.is_hq or record['key'][0] == self.point_id:
                continue  # The local visit already raised its own relay case.
            if visit.get('result') in ('no_answer', 'person_unwell', 'beyond_competence') and self.conn.execute('SELECT 1 FROM needs WHERE id=?', (visit.get('need_id'),)).fetchone():
                self._raise_escalation(visit['actor'], visit['result'], need_id=visit['need_id'],
                                       key='sync-visit:' + json.dumps(record['key']))

    def revise_need(self, nid, actor, **fields):
        """Audited field corrections without mutating the immutable intake row."""
        from .service import _required_text, _required_bool
        from .needs import CATEGORIES, HEALTH_LEVELS
        if self.is_hq:
            raise _error('HQ is read-only.')
        actor = _required_text(actor, 'staff name')
        current = self.get_need(nid)
        allowed = {'name', 'address', 'category', 'health', 'age', 'floor', 'living_alone', 'check_type'}
        if not fields or not set(fields) <= allowed:
            raise _error('Select registry fields to correct; IDs and check history cannot be edited.')
        for field in ('name', 'address'):
            if field in fields:
                fields[field] = _required_text(fields[field], field)
        for field, options in (('category', CATEGORIES), ('health', HEALTH_LEVELS), ('check_type', ('SEN-1', 'SEN-2'))):
            if field in fields and fields[field] not in options:
                raise _error('Invalid ' + field)
        for field, limit in (('age', 130), ('floor', 100)):
            if field in fields:
                value = fields[field]
                try:
                    if str(value) != str(int(value)) or not 0 <= int(value) <= limit:
                        raise ValueError()
                    fields[field] = int(value)
                except (ValueError, TypeError):
                    raise _error(f'{field} must be an integer from 0 to {limit}')
        if 'living_alone' in fields:
            fields['living_alone'] = int(_required_bool(fields['living_alone'], 'living alone'))
        fields = {k: v for k, v in fields.items() if current[k] != v}
        if not fields:
            return
        with self.conn:
            self.conn.execute('INSERT INTO sync_changes(change_id,origin,table_name,row_key,patch,at) VALUES (?,?,?,?,?,?)',
                              (uuid.uuid4().hex, self.point_id, 'needs', json.dumps([nid], separators=(',', ':')), json.dumps(fields), self._sync_now()))
            self._event(actor, 'need.revised', 'need', nid, {'fields': fields})

    def sync_need_status(self, nid, visits=None, checked_at=None):
        if visits is None:
            visits = [r['fields'] for r in self.sync_records('need_visits') if r['fields'].get('need_id') == nid]
        if checked_at:
            visits = visits + [{'at': checked_at, 'result': 'checked'}]
        # At an equal observation time, unsafe beats checked.
        newest = max(visits, key=lambda r: (datetime.fromisoformat(r['at']), r['result'] != 'checked', r['result']), default=None)
        return newest['result'] if newest else 'unknown'

    def request_point(self, actor, recipient, text):
        from .service import _required_text
        from .safety import assert_permitted
        if self.is_hq:
            raise _error('HQ is read-only; a point must originate requests.')
        actor, recipient, text = (_required_text(v, k) for v, k in ((actor, 'staff name'), (recipient, 'receiving point'), (text, 'request')))
        if recipient == self.point_id:
            raise _error('Choose another receiving point.')
        assert_permitted(text)
        rid = uuid.uuid4().hex
        with self.conn:
            self.conn.execute('INSERT INTO sync_requests VALUES (?,?,?,?,?,?)', (rid, self.point_id, recipient, text, actor, self._now()))
            self._event(actor, 'point.requested', 'point_request', rid, {'recipient': recipient, 'text': text})
        return rid

    def accept_point_request(self, rid, actor):
        from .service import _required_text
        from .safety import assert_permitted
        actor = _required_text(actor, 'staff name')
        requests = [r['fields'] for r in self.sync_records('sync_requests') if r['fields'].get('id') == rid]
        if self.is_hq or not requests or requests[0]['recipient'] != self.point_id:
            raise _error('Only the receiving point can accept this request.')
        assert_permitted(requests[0]['text'])
        with self.conn:
            if self.conn.execute('SELECT 1 FROM sync_acceptances WHERE request_id=?', (rid,)).fetchone():
                raise _error('Request already accepted.')
            self.conn.execute('INSERT INTO sync_acceptances VALUES (?,?,?)', (rid, actor, self._now()))
            self._event(actor, 'point.request_accepted', 'point_request', rid, {'sender': requests[0]['sender'], 'text': requests[0]['text']})
        # This is consent to a request only; volunteers still need ordinary
        # proposals, named acceptance and all local safety checks.
