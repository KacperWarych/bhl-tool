"""Ticket 09: synthetic model boundary tests, not claims of real inference."""
import io
import json
import os
import subprocess
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from coordinator.cli import run
from coordinator.local_llm import LocalRanker, ModelUnavailable
from coordinator.service import CoordinatorError
from tests.helpers import PointTestCase
from tests import test_web


class SyntheticRanker:
    identity = {'runtime': 'synthetic test double', 'model': 'synthetic'}

    def __init__(self, respond):
        self.respond = respond
        self.payload = None

    def rank(self, payload):
        self.payload = payload
        return self.respond(payload)


def response(*ids):
    return {'candidates': [{'volunteer_id': vid, 'reason': 'Synthetic reason\nfor staff review'} for vid in ids]}


class LocalRankingTest(PointTestCase):
    def stored(self, tid):
        return json.loads(self.c.latest_proposal(tid)['ranking'])

    def test_only_eligible_evidence_sent_and_invalid_names_dropped(self):
        a, b = self.volunteer(), self.volunteer()
        off = self.volunteer(availability=['18:00-20:00'], name='PRIVATE NAME', contact='PRIVATE CONTACT')
        tid = self.point_task()
        model = SyntheticRanker(lambda _: response(off, 'invented', b, b, a))
        self.c.ranker = model
        self.c.propose(tid, 'staff')
        payload = json.dumps(model.payload)
        self.assertNotIn(off, payload)
        self.assertNotIn('PRIVATE', payload)
        ranking = self.stored(tid)
        self.assertEqual([r['volunteer_id'] for r in ranking['candidates']], [b, a])
        self.assertEqual(ranking['model']['dropped'], [off, 'invented', b])
        self.assertEqual(ranking['candidates'][0]['reason'], 'Synthetic reason for staff review')
        self.assertIsNone(self.c.get_task(tid)['assigned_volunteer_id'])
        with self.assertRaises(CoordinatorError):
            self.c.accept(tid, off, 'lead')
        self.c.accept(tid, a, 'lead')  # human picks another
        events = self.c.audit_log(tid)
        proposed = next(e for e in events if e['type'] == 'task.proposed')
        assigned = events[-1]
        self.assertEqual(proposed['payload']['ranking'], ranking)
        self.assertEqual(assigned['payload']['proposal_id'], proposed['payload']['proposal_id'])
        self.assertEqual(assigned['payload']['proposed_by'], 'coordinator:local-llm-v1')
        self.assertEqual(assigned['payload']['accepted_by'], 'lead')
        self.assertEqual(assigned['payload']['volunteer_id'], a)

    def test_safety_rechecked_after_inference_and_at_acceptance(self):
        a, b = self.volunteer(), self.volunteer()
        tid = self.point_task()

        def changed(_):
            with self.c.conn:
                self.c.conn.execute('UPDATE volunteers SET availability=? WHERE id=?', ('["18:00-20:00"]', b))
            return response(b, a)

        self.c.ranker = SyntheticRanker(changed)
        self.c.propose(tid, 'staff')
        self.assertEqual(json.loads(self.c.latest_proposal(tid)['candidates']), [a])
        self.assertIn(b, self.stored(tid)['model']['dropped'])
        with self.c.conn:
            self.c.conn.execute('UPDATE volunteers SET availability=? WHERE id=?', ('["18:00-20:00"]', a))
        with self.assertRaises(CoordinatorError):
            self.c.accept(tid, a, 'lead')
        self.assertIsNone(self.c.get_task(tid)['assigned_volunteer_id'])

    def test_off_failure_malformed_and_partial_outputs_keep_tasks(self):
        a, b = self.volunteer(), self.volunteer()
        tid = self.point_task()
        for output in (None, {}, {'candidates': [None, {'volunteer_id': a, 'reason': ''}]},
                       response('unknown'), {'candidates': [{'volunteer_id': b, 'reason': 'repair power grid'}]}):
            self.c.ranker = SyntheticRanker(lambda _, output=output: output)
            self.c.propose(tid, 'staff')
            self.assertEqual(json.loads(self.c.latest_proposal(tid)['candidates']), [a, b])
            self.assertEqual(self.stored(tid)['model']['status'], 'fallback')
        self.c.ranker = LocalRanker('missing-runtime', '/missing-model.gguf')
        self.c.propose(tid, 'staff')
        self.assertEqual(self.stored(tid)['model']['status'], 'fallback')
        self.c.ranker = SyntheticRanker(lambda _: response(b))
        self.c.propose(tid, 'staff')
        self.assertEqual(json.loads(self.c.latest_proposal(tid)['candidates']), [b, a])
        self.c.ranker = None  # battery session, same task
        self.c.propose(tid, 'staff')
        self.assertEqual(json.loads(self.c.latest_proposal(tid)['candidates']), [a, b])
        self.c.accept(tid, a, 'lead')

    def test_excluded_work_never_reaches_model_and_is_rescreened_after_model(self):
        from coordinator.safety import ExcludedTaskError
        self.volunteer()
        tid = self.point_task()
        model = SyntheticRanker(lambda _: response('PT-V0001'))
        self.c.ranker = model
        with self.c.conn:
            self.c.conn.execute('UPDATE task_instances SET description=? WHERE id=?',
                                ('repair power grid', tid))
        with self.assertRaises(ExcludedTaskError):
            self.c.propose(tid, 'staff')
        self.assertIsNone(model.payload)
        self.assertIsNone(self.c.latest_proposal(tid))
        with self.c.conn:
            self.c.conn.execute('UPDATE task_instances SET description=? WHERE id=?', ('', tid))

        def changed(_):
            with self.c.conn:
                self.c.conn.execute('UPDATE task_instances SET description=? WHERE id=?',
                                    ('repair power grid', tid))
            return response('PT-V0001')

        model.respond = changed
        with self.assertRaises(ExcludedTaskError):
            self.c.propose(tid, 'staff')
        self.assertIsNone(self.c.latest_proposal(tid))
        self.assertIsNone(self.c.get_task(tid)['assigned_volunteer_id'])

    def test_accept_model_proposal_with_model_off(self):
        a, b = self.volunteer(), self.volunteer()
        tid = self.point_task()
        self.c.ranker = SyntheticRanker(lambda _: response(b, a))
        self.c.propose(tid, 'staff')
        self.c.ranker = None
        self.c.accept(tid, b, 'lead')
        self.assertEqual(self.c.get_task(tid)['assigned_volunteer_id'], b)
        self.assertEqual(self.c.audit_log(tid)[-1]['payload']['proposed_by'], 'coordinator:local-llm-v1')

    def test_pair_membership_is_owned_by_rules(self):
        a, b = self.volunteer(vetting='id_checked'), self.volunteer(vetting='id_checked')
        tid = self.point_task('SEN-1', street='Synthetic', building='1', stairwell='A')
        self.c.ranker = SyntheticRanker(lambda _: response(b, a))
        self.c.propose(tid, 'staff')
        self.assertEqual(self.stored(tid)['partners'][b], a)
        self.c.accept(tid, b, 'lead')
        self.assertEqual({r[0] for r in self.c.conn.execute('SELECT volunteer_id FROM assignments')}, {a, b})

    def test_cli_prints_stored_model_order_without_second_inference(self):
        a, b = self.volunteer(), self.volunteer()
        tid = self.point_task()
        model = SyntheticRanker(lambda _: response(b, a))
        with patch('coordinator.service.LocalRanker.from_env', return_value=model):
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(run(['--db', self.db_path, 'propose', tid, '--as', 'staff']), 0)
        self.assertIn(f'#1 {b}', out.getvalue())
        self.assertIn('Local model: used', out.getvalue())

    def test_process_adapter_uses_local_file_and_handles_runtime_failures(self):
        model = Path(self._tmp.name, 'synthetic.gguf')
        model.write_bytes(b'not real weights')
        ranker = LocalRanker('llama-completion', str(model), timeout=1)
        with patch.dict(os.environ, {'LLAMA_ARG_MODEL_URL': 'https://invalid'}):
            with patch('coordinator.local_llm.subprocess.run') as proc:
                proc.return_value.stdout = json.dumps(response('ID'))
                self.assertEqual(ranker.rank({'candidates': []}), response('ID'))
                args, kwargs = proc.call_args
                self.assertEqual(args[0][:3], ['llama-completion', '-m', str(model)])
                self.assertNotIn('LLAMA_ARG_MODEL_URL', kwargs['env'])
                self.assertEqual(kwargs['stdin'], subprocess.DEVNULL)
                self.assertEqual(kwargs['timeout'], 1)
        for error in (OSError('missing'), subprocess.TimeoutExpired('llama', 1),
                      subprocess.CalledProcessError(1, 'llama')):
            with patch('coordinator.local_llm.subprocess.run', side_effect=error):
                with self.assertRaises(ModelUnavailable):
                    ranker.rank({})
        with patch('coordinator.local_llm.subprocess.run') as proc:
            proc.return_value.stdout = 'invalid JSON'
            with self.assertRaises(ModelUnavailable):
                ranker.rank({})


class LocalModelWebTest(PointTestCase):
    request = test_web.WebFlowTest.request

    def setUp(self):
        super().setUp()
        from coordinator.web import make_app
        from tests.helpers import FIXED_NOW
        self.app = make_app(self.db_path, clock=lambda: FIXED_NOW)

    def test_model_proposal_and_human_acceptance_in_process(self):
        a, b = self.volunteer(), self.volunteer()
        tid = self.point_task()
        model = SyntheticRanker(lambda _: {'candidates': [
            {'volunteer_id': b, 'reason': '<script>untrusted</script>'},
            {'volunteer_id': a, 'reason': 'Synthetic second choice'}]})
        with patch('coordinator.service.LocalRanker.from_env', return_value=model):
            status, _, _ = self.request('POST', f'/tasks/{tid}/propose', {'actor': 'staff'})
            self.assertTrue(status.startswith('303'))
            _, _, html = self.request('GET', f'/tasks/{tid}')
            self.assertIn('Local model: used', html)
            self.assertIn('&lt;script&gt;untrusted&lt;/script&gt;', html)
            self.assertNotIn('<script>untrusted</script>', html)
            self.assertIsNone(self.c.get_task(tid)['assigned_volunteer_id'])
            status, _, _ = self.request('POST', f'/tasks/{tid}/accept', {'actor': 'lead', 'volunteer_id': b})
            self.assertTrue(status.startswith('303'))
        self.assertEqual(self.c.get_task(tid)['assigned_volunteer_id'], b)
