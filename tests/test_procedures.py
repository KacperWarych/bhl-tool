"""Ticket 10: actual SQLite index, exact citations and in-process WSGI requests."""
import io
from pathlib import Path
import sqlite3
from urllib.parse import urlencode
from wsgiref.util import setup_testing_defaults

from coordinator import db
from coordinator.service import Coordinator, CoordinatorError
from coordinator.safety import ExcludedTaskError
from coordinator.web import make_app
from tests.helpers import FIXED_NOW, PointTestCase

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures' / 'procedures'


class ProceduresTest(PointTestCase):
    def load(self):
        for path in sorted(FIXTURES.glob('*.md')):
            self.c.ingest_procedures('staff', path.stem, path)

    def source(self, text):
        path = Path(self._tmp.name) / 'procedure.md'
        path.write_text(text, encoding='utf-8')
        return path

    def test_exact_citations_natural_questions_and_no_assignment(self):
        self.load()
        for question, heading in [('How long must volunteers rest after cold work?', 'B2. Cold and rest'),
                                  ('Czy wolontariusze w parach?', 'V1. Pairs'),
                                  ('What happens when a volunteer return is overdue?', 'B3. Overdue return'),
                                  ('Who can accept an assignment?', 'V2. Human approval')]:
            with self.subTest(question=question):
                result = self.c.search_procedures('ewa', question)
                self.assertEqual(result['status'], 'found')
                self.assertIn(heading, [c['section'] for c in result['citations']])
                for citation in result['citations']:
                    source = (FIXTURES / (citation['document_id'] + '.md')).read_text()
                    self.assertIn(citation['quote'], source)
                    self.assertIn(citation['section'], source)
                    self.assertEqual(len(citation['sha256']), 64)
                    self.assertTrue(citation['title'])
        self.assertEqual(self.c.conn.execute('SELECT COUNT(*) FROM assignments').fetchone()[0], 0)
        events = self.c.audit_log()
        searches = [e for e in events if e['type'] == 'procedures.searched']
        self.assertEqual(len(searches), 4)
        self.assertEqual(searches[0]['actor'], 'ewa')
        self.assertEqual(searches[0]['payload']['citations'][0]['section'], 'B2. Cold and rest')

    def test_abstains_empty_unrelated_and_partially_related_questions(self):
        self.assertEqual(self.c.search_procedures('ewa', 'Where is water?')['answer'], 'not in the procedures')
        self.load()
        for q in ['What is the satellite launch code?', 'What are volunteers paid?', 'What?',
                  'What rest procedure cures frostbite?', 'Does the senior own a helicopter?']:
            result = self.c.search_procedures('ewa', q)
            self.assertEqual(result['answer'], 'not in the procedures', q)
            self.assertEqual(result['citations'], [])

    def test_revisions_restart_dedup_and_immutable_audit(self):
        path = self.source('# Exercise\n\n## R1. Rest\nRest lasts one hour.\n')
        revision = self.c.ingest_procedures('ewa', 'exercise', path)
        self.assertEqual(self.c.ingest_procedures('ewa', 'exercise', path), revision)
        old = self.c.search_procedures('ewa', 'one hour')
        path.write_text('# Exercise\n\n## R1. Rest\nRest lasts two hours.\n')
        self.c.ingest_procedures('ewa', 'exercise', path)
        self.c.conn.close()
        self.c = Coordinator.open(self.db_path)
        self.assertEqual(self.c.search_procedures('ewa', 'one hour')['status'], 'not_found')
        self.assertEqual(self.c.search_procedures('ewa', 'rest')['citations'][0]['quote'], 'Rest lasts two hours.')
        self.assertEqual(len(self.c.procedure_documents()), 1)
        saved = [e for e in self.c.audit_log() if e['type'] == 'procedures.searched'][0]['payload']
        self.assertEqual(saved['citations'], old['citations'])
        for table in ('procedure_documents', 'procedure_sections', 'procedure_terms'):
            for operation in (f'DELETE FROM {table}', f'UPDATE {table} SET ' +
                              ('title=title' if table == 'procedure_documents' else 'section=section' if table == 'procedure_sections' else 'term=term')):
                with self.assertRaises(sqlite3.IntegrityError):
                    with self.c.conn:
                        self.c.conn.execute(operation)

    def test_validation_atomicity_and_safety(self):
        self.load()
        count = self.c.conn.execute('SELECT COUNT(*) FROM procedure_documents').fetchone()[0]
        for text in ['no headings', '# Empty\n', '# X\n## Same\nx\n## Same\ny',
                     '# X\n## Large\n' + 'a' * 8001,
                     '# X\n## Safe\nRest now.\n## Unsafe\nChoose medicine dosage for the patient.']:
            with self.assertRaises((CoordinatorError, ExcludedTaskError)):
                self.c.ingest_procedures('ewa', 'bad', self.source(text))
        self.assertEqual(self.c.conn.execute('SELECT COUNT(*) FROM procedure_documents').fetchone()[0], count)
        for question in ['How to repair a generator?', 'Which medicine should I prescribe?', 'Enter without consent']:
            with self.assertRaises(ExcludedTaskError):
                self.c.search_procedures('ewa', question)
        for actor, question in [('', 'rest'), ('ewa', ''), ('ewa', 'x' * 1001)]:
            with self.assertRaises(CoordinatorError):
                self.c.search_procedures(actor, question)
        with self.assertRaises(CoordinatorError):
            self.c.ingest_procedures('ewa', 'bad', '/missing/file.md')

    def test_subsections_large_index_and_document_limits(self):
        text = '# Synthetic bulk exercise\n' + ''.join(
            f'## Route {i}\n### Return\nSynthetic marker{i} return record.\n' for i in range(1000))
        path = self.source(text)
        self.c.ingest_procedures('ewa', 'bulk', path)
        result = self.c.search_procedures('ewa', 'marker999')
        self.assertEqual(len(result['citations']), 1)
        self.assertEqual(result['citations'][0]['section'], 'Route 999 / Return')
        self.assertEqual(result['citations'][0]['quote'], 'Synthetic marker999 return record.')
        path.write_bytes(b'x' * (4 * 1024 * 1024 + 1))
        with self.assertRaisesRegex(CoordinatorError, '4 MiB'):
            self.c.ingest_procedures('ewa', 'too_large', path)
        path.write_bytes(b'# Invalid UTF8\n## Data\n\xff')
        with self.assertRaises(CoordinatorError):
            self.c.ingest_procedures('ewa', 'invalid', path)
        self.assertEqual(len(self.c.procedure_documents()), 1)

    def test_v8_upgrade_preserves_existing_facts(self):
        vid = self.volunteer()
        self.c.conn.close()
        conn = db.connect(self.db_path)
        for table in ('procedure_terms', 'procedure_sections', 'procedure_documents'):
            conn.execute('DROP TABLE ' + table)
        conn.execute('PRAGMA user_version=8')
        conn.close()
        self.c = Coordinator.open(self.db_path)
        self.load()
        self.assertEqual(self.c.get_volunteer(vid).name, 'Test Volunteer')
        self.assertEqual(self.c.conn.execute('PRAGMA user_version').fetchone()[0], db.SCHEMA_VERSION)
        self.assertEqual(self.c.search_procedures('ewa', 'rest')['status'], 'found')

    def request(self, method, form=None):
        env = {}
        setup_testing_defaults(env)
        body = urlencode(form or {}).encode()
        env.update(REQUEST_METHOD=method, PATH_INFO='/procedures', CONTENT_LENGTH=str(len(body)))
        env['wsgi.input'] = io.BytesIO(body)
        captured = {}
        def start(status, headers):
            captured['status'] = status
        html = b''.join(make_app(self.db_path, clock=lambda: FIXED_NOW)(env, start)).decode()
        return captured['status'], html

    def test_real_wsgi_search_escape_abstain_and_refuse(self):
        path = self.source('# Synthetic <script>\n## Rest <b>\nRest & wait for approval.\n')
        self.c.ingest_procedures('ewa', 'test', path)
        status, html = self.request('GET')
        self.assertEqual(status, '200 OK')
        self.assertIn('Synthetic &lt;script&gt;', html)
        self.assertIn("action='/procedures'", html)
        status, html = self.request('POST', {'actor': 'ewa', 'question': 'rest'})
        self.assertEqual(status, '200 OK')
        self.assertIn('Rest &amp; wait for approval.', html)
        self.assertIn('Rest &lt;b&gt;', html)
        self.assertIn('SHA-256', html)
        self.assertNotIn('<script>', html)
        self.assertIn('not in the procedures', self.request('POST', {'actor': 'ewa', 'question': 'helicopter'})[1])
        self.assertTrue(self.request('POST', {'question': 'rest'})[0].startswith('400'))
        self.assertTrue(self.request('POST', {'actor': 'ewa', 'question': 'repair generator'})[0].startswith('422'))
