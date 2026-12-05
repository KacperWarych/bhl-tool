"""Real OpenSSL, separate SQLite stores and the ordinary WSGI entry point."""
import base64
import io
import json
import os
import sqlite3
import unittest
from datetime import datetime
from urllib.parse import urlencode
from wsgiref.util import setup_testing_defaults

from coordinator import db
from coordinator.service import Coordinator, CoordinatorError, init_point
from coordinator.sync import encrypt, decrypt
from coordinator.web import make_app
from tests.helpers import PointTestCase

PASSWORD = 'synthetic point exercise passphrase'


class SyncTest(PointTestCase):
    def setUp(self):
        super().setUp()
        self.now = datetime(2026, 12, 6, 10)
        self.c.clock = lambda: self.now
        self.other_path = os.path.join(self._tmp.name, 'other.sqlite')
        init_point(self.other_path, 'PB', 'Point B synthetic')
        self.b = Coordinator.open(self.other_path, clock=lambda: self.now)
        self.addCleanup(self.b.conn.close)

    def need(self):
        return self.c.register_need('ewa', name='Mrs K synthetic', address='Synthetic 12/4',
            category='welfare_check', health='vulnerable', age=82, floor=4,
            living_alone=True, last_checked_at=self.now.isoformat())

    def transfer(self, sender=None, receiver=None, since=0):
        data, cursor = (sender or self.c).export_sync('runner', PASSWORD, since)
        return (receiver or self.b).import_sync('receiver', data, PASSWORD), data, cursor

    def counts(self, c):
        return {r[0]: c.conn.execute('SELECT COUNT(*) FROM ' + r[0]).fetchone()[0]
                for r in c.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def test_separate_stores_delta_replay_restart_and_encryption(self):
        nid = self.need()
        vid = self.volunteer()
        tid = self.point_task()
        self.c.propose(tid, 'ewa')
        self.c.accept(tid, vid, 'human lead')
        result, data, cursor = self.transfer()
        self.assertGreater(result['imported'], 0)
        for secret in (b'Mrs K', b'Synthetic 12', b'600-000-999', b'human lead', nid.encode()):
            self.assertNotIn(secret, data)
        self.assertEqual(self.b.get_need(nid)['name'], 'Mrs K synthetic')
        self.assertEqual(self.b.list_tasks(), [])
        self.assertEqual(self.b.list_volunteers(), [])
        assignments = self.b.sync_records('assignments')
        self.assertEqual(assignments[0]['fields']['accepted_by'], 'human lead')
        self.assertEqual(self.b.sync_records('events'), self.c.sync_records('events'))
        before = self.counts(self.b)
        self.assertEqual(self.b.import_sync('receiver', data, PASSWORD)['imported'], 0)
        self.assertEqual(self.counts(self.b), before)
        self.b.conn.close()
        self.b = Coordinator.open(self.other_path, clock=lambda: self.now)
        self.addCleanup(self.b.conn.close)
        self.assertEqual(self.b.import_sync('receiver', data, PASSWORD)['imported'], 0)
        self.now = datetime(2026, 12, 6, 11, 30)
        self.c.record_visit(nid, 'ewa', 'no_answer')
        result, delta, _ = self.transfer(since=cursor)
        self.assertLess(len(delta), len(data))
        self.assertEqual(self.b.get_need(nid)['status'], 'no_answer')
        self.assertTrue(any(e['need_id'] == nid for e in self.b.escalations()))
        self.assertGreater(result['imported'], 0)

    def test_worked_example_5_and_newer_check_with_human_resolution(self):
        nid = self.need()
        self.c.record_visit(nid, 'ewa', 'checked')
        self.transfer()
        self.now = datetime(2026, 12, 6, 11, 30)
        self.b.record_visit(nid, 'jan', 'no_answer')
        self.transfer(self.b, self.c)
        self.assertEqual(self.c.get_need(nid)['status'], 'no_answer')
        alerts = self.c.escalations()
        self.assertTrue(any(e['need_id'] == nid and e['reason'] == 'no_answer' for e in alerts))
        self.now = datetime(2026, 12, 6, 12)
        self.c.record_visit(nid, 'ewa', 'checked')
        self.transfer()
        self.assertEqual(self.b.get_need(nid)['status'], 'checked')
        # Checking is not a substitute for an explicit services handling decision.
        self.assertTrue(self.c.escalations())
        for e in self.c.escalations():
            self.c.resolve_escalation(e['id'], 'point lead', 'Services confirmed safe follow-up')
        self.assertEqual(self.c.escalations(), [])

    def test_equal_time_safety_wins_and_out_of_order_containers_converge(self):
        nid = self.need()
        _, initial, cursor = self.transfer()
        self.c.record_visit(nid, 'ewa', 'checked')
        self.b.record_visit(nid, 'jan', 'person_unwell')
        self.transfer(self.b, self.c)
        self.transfer()
        self.assertEqual(self.c.get_need(nid)['status'], 'person_unwell')
        self.assertEqual(self.b.get_need(nid)['status'], 'person_unwell')
        self.b.import_sync('receiver', initial, PASSWORD)
        self.assertEqual(self.b.get_need(nid)['status'], 'person_unwell')
        self.assertEqual(self.c.sync_records('need_visits'), self.b.sync_records('need_visits'))

    def test_wrong_password_tamper_and_invalid_payload_are_atomic(self):
        self.need()
        data, _ = self.c.export_sync('ewa', PASSWORD)
        before = self.counts(self.b)
        damaged = bytearray(data)
        damaged[-40] ^= 1
        for container, password in ((data, 'wrong password longer than twelve'),
                                    (bytes(damaged), PASSWORD), (data[:50], PASSWORD),
                                    (encrypt(b'{"version":1,"sender":"PT","changes":[{}]}', PASSWORD), PASSWORD)):
            with self.subTest(length=len(container)):
                with self.assertRaises(CoordinatorError):
                    self.b.import_sync('jan', container, password)
                self.assertEqual(before, self.counts(self.b))
        with self.assertRaises(CoordinatorError):
            self.c.export_sync('ewa', 'short')

    def test_per_field_merge_preserves_independent_writes_and_newest_same_field(self):
        nid = self.need()
        _, initial, _ = self.transfer()
        self.now = datetime(2026, 12, 6, 10, 30)
        self.c.revise_need(nid, 'ewa', address='Synthetic 99')
        self.now = datetime(2026, 12, 6, 11)
        self.b.revise_need(nid, 'jan', name='Mrs K corrected synthetic')
        self.b.revise_need(nid, 'jan', floor=5)
        self.b.revise_need(nid, 'jan', floor=6)  # same tick still has causal order
        self.transfer(self.b, self.c)
        self.transfer()
        for c in (self.c, self.b):
            n = c.get_need(nid)
            self.assertEqual(n['address'], 'Synthetic 99')
            self.assertEqual(n['name'], 'Mrs K corrected synthetic')
            self.assertEqual(n['floor'], 6)
            self.assertEqual(n['priority_parts']['floor'], 6)
        self.now = datetime(2026, 12, 6, 12)
        self.c.revise_need(nid, 'ewa', address='Synthetic 100')
        self.transfer()
        self.b.import_sync('jan', initial, PASSWORD)
        self.assertEqual(self.b.get_need(nid)['address'], 'Synthetic 100')
        self.assertTrue(any(e['type'] == 'need.revised' for e in self.c.audit_log(nid)))

    def test_database_updates_capture_only_changed_fields_and_bounded_diffs(self):
        tid = self.point_task()
        _, _, cursor = self.transfer()
        self.now = datetime(2026, 12, 6, 11)
        with self.c.conn:
            self.c.conn.execute('UPDATE task_instances SET description=? WHERE id=?', ('Synthetic corrected description', tid))
        changes = self.c.conn.execute('SELECT patch FROM sync_changes WHERE seq>? AND table_name=?', (cursor, 'task_instances')).fetchall()
        self.assertEqual([json.loads(r[0]) for r in changes], [{'description': 'Synthetic corrected description'}])
        self.transfer(since=cursor)
        task = self.b.sync_records('task_instances')[0]['fields']
        self.assertEqual(task['description'], 'Synthetic corrected description')
        self.assertEqual(task['starts_at'], '2026-12-06T10:00')
        small, step = self.c.export_sync('ewa', PASSWORD, limit=1)
        self.assertEqual(step, 1)
        self.assertEqual(self.b.import_sync('jan', small, PASSWORD)['imported'], 0)
        with self.assertRaises(CoordinatorError):
            self.c.export_sync('ewa', PASSWORD, limit=0)

    def test_imported_emergency_blocks_a_previously_proposed_local_round(self):
        nid = self.need()
        for name in ('Pair A synthetic', 'Pair B synthetic'):
            self.volunteer(name=name, vetting='id_checked')
        tid = self.point_task('SEN-1', street='Synthetic', building='12', stairwell='A')
        self.c.link_need(tid, nid, 'ewa')
        self.c.propose(tid, 'ewa')
        self.transfer()
        self.now = datetime(2026, 12, 6, 11, 30)
        self.b.record_visit(nid, 'jan', 'no_answer')
        self.transfer(self.b, self.c)
        with self.assertRaises(CoordinatorError):
            self.c.accept(tid, 'PT-V0001', 'human lead')
        self.assertIsNone(self.c.get_task(tid)['assigned_volunteer_id'])
        self.assertEqual(self.c.conn.execute('SELECT COUNT(*) FROM assignments').fetchone()[0], 0)

    def test_authenticated_invalid_merge_rolls_back_every_change_and_receipt(self):
        import uuid
        nid = self.need()
        data, _ = self.c.export_sync('ewa', PASSWORD)
        payload = json.loads(decrypt(data, PASSWORD))
        payload['changes'].append(dict(seq=99999, change_id=uuid.uuid4().hex, origin='PT',
            table_name='needs', row_key=json.dumps([nid], separators=(',', ':')),
            patch=json.dumps({'health': 'invalid'}), at='2026-12-06T12:00:00'))
        invalid = encrypt(json.dumps(payload).encode(), PASSWORD)
        before = self.counts(self.b)
        with self.assertRaises(CoordinatorError):
            self.b.import_sync('jan', invalid, PASSWORD)
        self.assertEqual(self.counts(self.b), before)
        self.assertEqual(self.b.list_needs(), [])

    def test_requests_require_receiving_point_human_acceptance(self):
        rid = self.c.request_point('ewa', 'PB', 'Request blankets at Synthetic 12')
        with self.assertRaises(CoordinatorError):
            self.c.accept_point_request(rid, 'ewa')
        self.transfer()
        self.assertEqual(self.b.sync_records('sync_acceptances'), [])
        with self.assertRaises(CoordinatorError):
            self.b.accept_point_request(rid, '')
        self.b.accept_point_request(rid, 'receiving lead')
        with self.assertRaises(CoordinatorError):
            self.b.accept_point_request(rid, 'another lead')
        self.transfer(self.b, self.c)
        self.assertEqual(self.c.sync_records('sync_acceptances')[0]['fields']['actor'], 'receiving lead')
        self.assertEqual(self.b.list_tasks(), [])
        from coordinator.safety import ExcludedTaskError
        with self.assertRaises(ExcludedTaskError):
            self.c.request_point('ewa', 'PB', 'keep order by force')

    def test_hq_is_persistently_read_only_but_can_import_and_forward(self):
        path = os.path.join(self._tmp.name, 'hq.sqlite')
        init_point(path, 'HQ', 'Synthetic HQ', hq=True)
        hq = Coordinator.open(path, clock=lambda: self.now)
        self.addCleanup(hq.conn.close)
        nid = self.need()
        self.c.record_visit(nid, 'ewa', 'no_answer')
        self.volunteer()
        self.transfer(self.c, hq)
        self.assertEqual(hq.get_need(nid)['status'], 'no_answer')
        self.assertTrue(hq.escalations())
        self.assertTrue(hq.sync_records('volunteers'))
        with self.assertRaises(sqlite3.DatabaseError):
            hq.conn.execute("INSERT INTO fuel_entries(account,delta_ml,at,actor,reason) VALUES ('point',1,'now','lead','test')")
        with self.assertRaises(sqlite3.DatabaseError):
            hq.register_need('lead', name='Synthetic', address='1', category='water', health='none', age=50, floor=0, living_alone=False)
        self.transfer(hq, self.b)
        with self.assertRaises(sqlite3.DatabaseError):
            hq._event('lead', 'point.requested', 'point_request', 'forged', {})
        self.assertEqual(self.b.get_need('PT-N0001')['name'], 'Mrs K synthetic')
        self.assertEqual(hq.check_overdue(), [])
        hq.check_needs()
        hq.run_batches()
        with self.assertRaises(CoordinatorError):
            hq.request_point('lead', 'PB', 'blankets')
        with self.assertRaises(CoordinatorError):
            init_point(self.db_path, 'PT', 'Point', hq=True)

    def request(self, method, path, form=None, db_path=None):
        body = urlencode(form or {}).encode()
        env = {}
        setup_testing_defaults(env)
        env.update(REQUEST_METHOD=method, PATH_INFO=path, CONTENT_LENGTH=str(len(body)),
                   CONTENT_TYPE='application/x-www-form-urlencoded')
        env['wsgi.input'] = io.BytesIO(body)
        result = {}
        def start(status, headers):
            result.update(status=status, headers=dict(headers))
        result['body'] = b''.join(make_app(db_path or self.other_path, clock=lambda: self.now)(env, start)).decode()
        return result

    def test_real_wsgi_import_export_view_request_and_escaping(self):
        nid = self.need()
        self.c.request_point('ewa', 'PB', 'Blankets <script>test</script>')
        _, data, _ = self.transfer()
        before = self.counts(self.b)
        result = self.request('POST', '/sync/import', dict(actor='jan', passphrase=PASSWORD, container=base64.b64encode(data).decode()))
        self.assertEqual(result['status'], '200 OK')
        self.assertIn('Imported 0 changes', result['body'])
        self.assertEqual(before, self.counts(self.b))
        self.assertIn('&lt;script&gt;', result['body'])
        self.assertNotIn('<script>', result['body'])
        self.assertEqual(result['headers']['Cache-Control'], 'no-store')
        page = self.request('GET', '/sync')
        self.assertIn(nid, page['body'])
        exported = self.request('POST', '/sync/export', dict(actor='jan', passphrase=PASSWORD, since=0))
        self.assertIn('Cursor:', exported['body'])
        self.assertNotIn('Mrs K', exported['body'])
        rid = self.b.sync_records('sync_requests')[0]['fields']['id']
        self.assertEqual(self.request('POST', '/sync/accept', dict(actor='lead', request_id=rid))['status'], '303 See Other')
        hq_path = os.path.join(self._tmp.name, 'hq.sqlite')
        init_point(hq_path, 'HQ', 'HQ', hq=True)
        self.assertEqual(self.request('GET', '/sync', db_path=hq_path)['status'], '200 OK')
        denied = self.request('POST', '/needs', dict(actor='lead'), db_path=hq_path)
        self.assertEqual(denied['status'], '400 Bad Request')
        self.assertIn('HQ is read-only', denied['body'])

    def test_capture_is_atomic_and_immutable_and_old_database_upgrades(self):
        before = self.counts(self.c)
        with self.assertRaises(RuntimeError):
            with self.c.conn:
                self.c.conn.execute("INSERT INTO fuel_entries(account,delta_ml,at,actor,reason) VALUES ('point',1,'now','lead','test')")
                raise RuntimeError('rollback')
        self.assertEqual(before, self.counts(self.c))
        self.need()
        with self.assertRaises(sqlite3.IntegrityError):
            self.c.conn.execute("UPDATE sync_changes SET at='2099-01-01'")
        self.c.conn.rollback()
        old = self.c.sync_records('needs')
        audit = self.c.audit_log()
        # Reconstruct a real v10 database without the ticket-13 outbox.
        for row in self.c.conn.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'sync_capture_%'").fetchall():
            self.c.conn.execute('DROP TRIGGER ' + row[0])
        for table in ('sync_changes', 'sync_requests', 'sync_acceptances'):
            self.c.conn.execute('DROP TABLE ' + table)
        self.c.conn.execute('PRAGMA user_version=10')
        self.c.conn.commit()
        upgraded = Coordinator.open(self.db_path, clock=lambda: self.now)
        self.addCleanup(upgraded.conn.close)
        self.assertEqual(upgraded.sync_records('needs'), old)
        self.assertEqual(upgraded.audit_log(), audit)
        self.assertEqual(upgraded.conn.execute('PRAGMA user_version').fetchone()[0], db.SCHEMA_VERSION)
