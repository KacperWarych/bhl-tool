"""The app must run with no network access (spec §2.1, ticket 01).

Runs the real CLI end to end in a subprocess whose socket module refuses every
connection, DNS lookup and bind. Any attempt to reach the network fails it.
"""
import ast
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent

NO_NETWORK = '''
import socket
def _blocked(*a, **k):
    raise OSError("network access attempted during offline test")
class _NoSocket(socket.socket):
    def __init__(self, *a, **k):
        raise OSError("network access attempted during offline test")
socket.socket = _NoSocket
socket.create_connection = _blocked
socket.getaddrinfo = _blocked
socket.gethostbyname = _blocked
'''


class OfflineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        guard = pathlib.Path(self.tmp.name, "guard")
        guard.mkdir()
        (guard / "sitecustomize.py").write_text(NO_NETWORK)
        self.env = dict(os.environ, PYTHONPATH=f"{guard}{os.pathsep}{ROOT}",
                        http_proxy="", https_proxy="", HTTP_PROXY="", HTTPS_PROXY="")
        self.db = os.path.join(self.tmp.name, "point.sqlite")

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *args, expect=0):
        p = subprocess.run([sys.executable, "-m", "coordinator", "--db", self.db, *args],
                           cwd=ROOT, env=self.env, capture_output=True, text=True, timeout=60)
        self.assertNotIn("network access attempted", p.stderr)
        self.assertEqual(p.returncode, expect, p.stdout + p.stderr)
        return p.stdout

    def test_guard_really_blocks_network(self):
        p = subprocess.run([sys.executable, "-c", "import socket; socket.socket()"],
                           env=self.env, capture_output=True, text=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("network access attempted", p.stderr)

    def test_full_assignment_flow_offline(self):
        self.cli("init", "--point-id", "PA", "--point-name", "Offline point")
        vid = self.cli("register-volunteer", "--as", "staff-ewa", "--name", "Marek (synthetic)",
                       "--contact", "600-000-002", "--home-street", "Wrzosowa",
                       "--skills", "driver,osp_member", "--can-carry-20kg", "yes",
                       "--can-climb-10-floors", "yes", "--cold-tolerance-hours", "4",
                       "--availability", "00:00-24:00", "--car", "--fuel-litres", "10").strip()
        self.assertEqual(vid, "PA-V0001")
        tid = self.cli("create-task", "LOG-1", "--as", "staff-ewa", "--start", "2026-12-06T09:00",
                       "--origin", "Aid point", "--destination", "Donation depot", "--route-fuel-litres", "3",
                       "--deadline", "2026-12-06T12:00").strip()  # explicit deadline releases driver reserve
        out = self.cli("propose", tid, "--as", "staff-ewa")
        self.assertIn("PA-V0001", out)
        self.assertIn("nobody is assigned until a human accepts", out)
        self.cli("accept", tid, vid, "--as", "lead-jan")
        audit = self.cli("audit", "--entity", tid)
        self.assertIn("task.assigned", audit)
        self.assertIn('"accepted_by": "lead-jan"', audit)
        self.assertIn('"proposed_by": "coordinator:rules-v1"', audit)
        err = self.cli("create-task", "OTHER", "--as", "staff-ewa", "--start", "2026-12-06T10:00",
                       "--end", "2026-12-06T11:00", "--description", "keep order by force", expect=3)
        self.assertEqual(err, "")

    def test_lifecycle_flow_offline(self):
        self.cli("init", "--point-id", "PA", "--point-name", "Offline point")
        common = ["--skills", "none", "--can-carry-20kg", "no", "--can-climb-10-floors", "no",
                  "--cold-tolerance-hours", "1", "--availability", "00:00-24:00",
                  "--home-street", "Lipowa", "--as", "staff-ewa"]
        a = self.cli("register-volunteer", "--name", "Ala (synthetic)", "--contact", "1", *common).strip()
        b = self.cli("register-volunteer", "--name", "Bob (synthetic)", "--contact", "2", *common).strip()
        tid = self.cli("create-task", "INFO-2", "--as", "staff-ewa", "--start", "2026-12-06T10:00",
                       "--end", "2026-12-06T12:00").strip()
        self.cli("propose", tid, "--as", "staff-ewa")
        self.assertIn("reliability unchanged", self.cli("refuse", tid, b, "--as", "staff-ewa"))
        self.cli("accept", tid, a, "--as", "lead-jan")
        self.cli("done", tid, "--as", "staff-ewa", expect=2)       # not started: invalid
        self.cli("start", tid, "--as", "staff-ewa")
        self.cli("not-done", tid, "--as", "staff-ewa", "--reason", "", expect=2)
        out = self.cli("not-done", tid, "--as", "staff-ewa", "--reason", "no answer")
        self.assertIn("back in the queue", out)
        self.assertIn("0% (0/1 closed", out)
        self.assertIn("NOT DONE x1: no answer", self.cli("queue"))
        vols = self.cli("volunteers")
        self.assertIn("reliability=- (no closed tasks, 1 refusals)", vols)
        audit = self.cli("audit", "--entity", tid)
        for event in ("task.refused", "task.started", "task.not_done", "task.requeued"):
            self.assertIn(event, audit)

    def test_demo_seed_runs_offline(self):
        self.cli("init", "--point-id", "PA", "--point-name", "Offline point")
        out = self.cli("seed-demo")
        self.assertIn("PA-T0005", out)

    def test_fatigue_commands_offline(self):
        from datetime import datetime, timedelta
        self.cli("init", "--point-id", "PA", "--point-name", "Offline point")
        self.cli("seed-demo")
        self.cli("check-in", "PA-V0002", "--energy", "2", "--as", "staff")
        self.assertIn('"energy": 2', self.cli("fatigue", "PA-V0002"))
        now = datetime.now().replace(second=0, microsecond=0)
        self.cli("rest", "PA-V0002", "--start", (now - timedelta(hours=2)).isoformat(),
                 "--end", (now - timedelta(hours=1)).isoformat(), "--site", "Heating point",
                 "--hot-meal", "yes", "--as", "staff")
        self.assertEqual(self.cli("alerts").strip(), "[]")
        audit = self.cli("audit", "--entity", "PA-V0002")
        self.assertIn("volunteer.checked_in", audit)
        self.assertIn("volunteer.rested", audit)

    def test_pair_break_commands_offline(self):
        self.cli('init', '--point-id', 'PA', '--point-name', 'Offline point')
        common = ['--as', 'staff', '--home-street', 'Synthetic', '--skills', 'none',
                  '--can-carry-20kg', 'yes', '--can-climb-10-floors', 'yes',
                  '--cold-tolerance-hours', '4', '--availability', '00:00-24:00',
                  '--vetting', 'id_checked', '--torch']
        a = self.cli('register-volunteer', '--name', 'A synthetic', '--contact', '1', *common).strip()
        b = self.cli('register-volunteer', '--name', 'B synthetic', '--contact', '2', *common).strip()
        tid = self.cli('create-task', 'SEN-1', '--as', 'staff', '--start', '2026-12-06T10:00',
                       '--end', '2026-12-06T11:00', '--street', 'Synthetic', '--building', '1', '--stairwell', 'A').strip()
        address = self.cli('add-address', tid, '--as', 'staff', '--address', 'Flat 1', '--priority', '9').strip()
        self.assertTrue(address.isdigit())
        self.assertIn('pair with', self.cli('propose', tid, '--as', 'staff'))
        self.assertIn(b, self.cli('accept', tid, a, '--as', 'lead'))
        self.cli('start', tid, '--as', 'staff')
        self.assertIn('must stop and return', self.cli('break-pair', tid, '--returned', a, '--as', 'staff'))
        self.assertIn('pair_broken', self.cli('queue'))
        self.assertIn(tid, self.cli('escalations'))
        self.cli('confirm-return', b, '--as', 'staff')
        self.assertIn('volunteer.returned', self.cli('audit', '--entity', b))
        self.cli('light', b, '--torch', 'no', '--charged-phone', 'yes', '--as', 'staff')

    def test_priority_and_hourly_batches_offline(self):
        self.cli('init', '--point-id', 'PA', '--point-name', 'Offline point')
        vid = self.cli('register-volunteer', '--as', 'staff', '--name', 'Synthetic',
            '--contact', 'radio 1', '--home-street', 'Synthetic', '--skills', 'none',
            '--can-carry-20kg', 'yes', '--can-climb-10-floors', 'yes',
            '--cold-tolerance-hours', '4', '--availability', '00:00-24:00').strip()
        tid = self.cli('create-task', 'FOOD-4', '--as', 'staff',
            '--start', '2026-12-06T10:00', '--end', '2026-12-06T11:00',
            '--deadline', '2026-12-06T10:30').strip()
        self.assertIn('Human acceptance required', self.cli('batch'))
        self.assertIn('severity W', self.cli('queue'))
        self.assertIn('proposal', self.cli('propose', tid, '--as', 'staff'))
        self.cli('accept', tid, vid, '--as', 'lead')
        self.assertIn('"deadline": "2026-12-06T10:30"', self.cli('audit', '--entity', tid))
        self.assertIn('batch.planned', self.cli('audit'))

    def test_needs_registry_and_relay_offline(self):
        from datetime import datetime
        self.cli('init', '--point-id', 'PA', '--point-name', 'Offline point')
        checked = datetime.now().replace(second=0, microsecond=0).isoformat()
        nid = self.cli('register-need', '--as', 'staff', '--name', 'Synthetic Person',
            '--address', 'Synthetic 12', '--category', 'welfare_check', '--health', 'dependent',
            '--age', '82', '--floor', '8', '--living-alone', 'yes', '--last-checked', checked).strip()
        self.assertIn('"priority": 21', self.cli('needs'))
        volunteer = self.cli('volunteer-needs')
        self.assertIn('Synthetic Person', volunteer)
        self.assertNotIn('dependent', volunteer)
        self.assertNotIn('age', volunteer)
        self.cli('visit', nid, '--as', 'staff', '--result', 'no_answer')
        self.assertIn('no_answer', self.cli('escalations'))
        self.assertIn('Synthetic 12', self.cli('escalations'))
        self.cli('resolve-escalation', '1', '--as', 'lead', '--confirmation', 'Services confirmed safe follow-up')
        self.assertIn('need.escalated', self.cli('audit', '--entity', nid))
        self.assertIn('escalation.resolved', self.cli('audit'))
        self.cli('visit', nid, '--as', 'staff', '--result', 'person_unwell')
        self.assertIn('person_unwell', self.cli('escalations'))

    def test_fuel_commands_and_shortage_relay_offline(self):
        import json
        from datetime import datetime, timedelta
        self.cli('init', '--point-id', 'PA', '--point-name', 'Offline point')
        for name in ('Driver A synthetic', 'Driver B synthetic'):
            self.cli('register-volunteer', '--as', 'staff', '--name', name, '--contact', 'radio',
                '--home-street', 'Synthetic', '--skills', 'driver', '--can-carry-20kg', 'yes',
                '--can-climb-10-floors', 'yes', '--cold-tolerance-hours', '4',
                '--availability', '00:00-24:00', '--car', '--torch')
        self.cli('record-fuel', '--as', 'staff', '--litres', '20')
        self.cli('check-in', 'PA-V0001', '--energy', '4', '--fuel-litres', '0', '--as', 'staff')
        # Use the actual clock and two lit drivers: checkout also enforces night pairs.
        now = datetime.now().replace(second=0, microsecond=0)
        tid = self.cli('create-task', 'MED-2', '--as', 'staff', '--start', now.isoformat(),
            '--origin', 'Synthetic point', '--destination', 'Synthetic hospital').strip()
        self.cli('route-fuel', tid, '--as', 'staff', '--route-litres', '12')
        self.cli('propose', tid, '--as', 'staff')
        self.cli('accept', tid, 'PA-V0001', '--as', 'lead')
        ledger = json.loads(self.cli('fuel'))
        self.assertEqual(ledger['balances'][0]['reserved_litres'], 14)
        self.cli('start', tid, '--as', 'staff')
        self.cli('done', tid, '--as', 'staff', '--fuel-used-litres', '11')
        ledger = json.loads(self.cli('fuel'))
        self.assertEqual(ledger['balances'][0]['available_litres'], 9)
        low = self.cli('create-task', 'LOG-1', '--as', 'staff', '--start', (now+timedelta(hours=4)).isoformat(),
            '--origin', 'Synthetic point', '--destination', 'Synthetic donations', '--route-fuel-litres', '10').strip()
        self.cli('propose', low, '--as', 'staff')
        self.assertIn('Local HQ relay history', self.cli('fuel'))
        self.assertEqual(json.loads(self.cli('fuel'))['requests'][-1]['shortage_ml'], 3000)
        self.assertIn('fuel.requested', self.cli('audit', '--entity', low))

    def test_enabled_missing_model_falls_back_offline_and_can_be_switched_off(self):
        self.env.update(BHL_LLM='on', BHL_LLM_MODEL='/missing/offline.gguf')
        self.cli('init', '--point-id', 'PA', '--point-name', 'Offline point')
        self.cli('seed-demo')
        out = self.cli('propose', 'PA-T0003', '--as', 'staff')
        self.assertIn('Local model: fallback', out)
        self.assertIn('local GGUF file missing', out)
        audit = self.cli('audit', '--entity', 'PA-T0003')
        self.assertIn('"status": "fallback"', audit)
        self.env['BHL_LLM'] = 'off'
        self.assertNotIn('Local model:', self.cli('propose', 'PA-T0003', '--as', 'staff'))
        self.assertIn('PA-T0003', self.cli('queue'))

    def test_procedure_ingestion_and_search_offline(self):
        import json
        self.cli('init', '--point-id', 'PA', '--point-name', 'Offline point')
        for name in ('blackout', 'volunteer-guidance'):
            self.cli('ingest-procedures', name, str(ROOT / 'fixtures' / 'procedures' / (name + '.md')), '--as', 'staff')
        docs = json.loads(self.cli('procedures'))
        self.assertEqual(len(docs), 2)
        result = json.loads(self.cli('ask-procedures', 'How long must volunteers rest after cold work?', '--as', 'staff'))
        self.assertEqual(result['status'], 'found')
        citation = result['citations'][0]
        self.assertEqual(citation['document_id'], 'blackout')
        self.assertEqual(citation['section'], 'B2. Cold and rest')
        self.assertIn(citation['quote'], (ROOT / 'fixtures/procedures/blackout.md').read_text())
        unknown = json.loads(self.cli('ask-procedures', 'What is the satellite launch code?', '--as', 'staff'))
        self.assertEqual(unknown['answer'], 'not in the procedures')
        self.cli('ask-procedures', 'repair a generator', '--as', 'staff', expect=3)
        self.assertIn('procedures.searched', self.cli('audit'))
        self.assertEqual(self.cli('tasks').strip(), '')

    def test_coordinator_chat_tools_and_disabled_fallback_offline(self):
        import json
        self.cli('init', '--point-id', 'PA', '--point-name', 'Offline point')
        self.cli('seed-demo')
        self.cli('ingest-procedures', 'coordinator-guidance',
                 str(ROOT / 'fixtures/procedures/coordinator-guidance.md'), '--as', 'staff')
        result = json.loads(self.cli('ask', 'Propose INFO-2 candidates', '--as', 'staff'))
        self.assertIn('propose_candidates', [c['tool'] for c in result['tool_calls']])
        self.assertTrue(all(c['status'] == 'ok' for c in result['tool_calls']))
        self.assertIn('agent.tool_called', self.cli('audit'))
        self.assertIn('agent.answered', self.cli('audit'))
        denied = json.loads(self.cli('ask', 'accept PA-T0003 PA-V0001', '--as', 'staff'))
        self.assertEqual(denied['tool_calls'][0]['status'], 'error')
        self.assertNotIn('task.assigned', self.cli('audit'))
        sync = json.loads(self.cli('ask', 'sync conflict', '--as', 'staff'))
        self.assertEqual(sync['tool_calls'][0]['result']['status'], 'found')
        self.env['BHL_AGENT'] = 'off'
        self.assertEqual(json.loads(self.cli('ask', 'fuel', '--as', 'staff'))['status'], 'unavailable')
        self.assertIn('PA-T0003', self.cli('tasks'))
        self.cli('ask', 'repair a generator', '--as', 'staff', expect=3)

    def test_voice_manual_fallback_and_disabled_runtimes_offline(self):
        import json
        self.cli('init', '--point-id', 'PA', '--point-name', 'Offline point')
        result = json.loads(self.cli('voice-intake', '--as', 'staff', '--transcript-file',
                          str(ROOT / 'fixtures/voice/intake-pl.txt')))
        self.assertEqual(result['backend'], 'manual-transcript')
        self.assertEqual(result['fields']['contact'], ['600000999'])
        self.assertEqual(result['fields']['availability'], ['08:00-16:00'])
        self.assertEqual(self.cli('volunteers').strip(), '')
        self.assertIn('voice.drafted', self.cli('audit'))
        self.env['BHL_TTS'] = 'off'
        self.cli('announce', '--as', 'staff', '--text', 'Punkt pomocy jest otwarty.',
                 '--confirm', '--output', str(pathlib.Path(self.tmp.name, 'announcement.wav')), expect=2)
        self.assertIn('voice.announcement_failed', self.cli('audit'))
        self.assertEqual(self.cli('tasks').strip(), '')

    def test_encrypted_sync_cli_without_sockets_or_dns(self):
        import json
        from datetime import datetime
        password = pathlib.Path(self.tmp.name, 'local-point-passphrase.txt')
        password.write_text('synthetic offline point passphrase\n')
        os.chmod(password, 0o600)
        transfer = pathlib.Path(self.tmp.name, 'runner.bhl')
        first = self.db
        second = os.path.join(self.tmp.name, 'second.sqlite')
        self.cli('init', '--point-id', 'PA', '--point-name', 'Synthetic A')
        nid = self.cli('register-need', '--as', 'ewa', '--name', 'Mrs K synthetic',
            '--address', 'Synthetic 12', '--category', 'welfare_check', '--health', 'vulnerable',
            '--age', '82', '--floor', '4', '--living-alone', 'yes',
            '--last-checked', datetime.now().replace(second=0, microsecond=0).isoformat()).strip()
        exported = json.loads(self.cli('sync-export', str(transfer), '--as', 'ewa', '--passphrase-file', str(password)))
        self.assertGreater(exported['cursor'], 0)
        self.assertNotIn(b'Mrs K', transfer.read_bytes())
        self.db = second
        self.cli('init', '--point-id', 'PB', '--point-name', 'Synthetic B')
        imported = json.loads(self.cli('sync-import', str(transfer), '--as', 'jan', '--passphrase-file', str(password)))
        self.assertGreater(imported['imported'], 0)
        self.assertEqual(json.loads(self.cli('sync-import', str(transfer), '--as', 'jan', '--passphrase-file', str(password)))['imported'], 0)
        self.cli('visit', nid, '--as', 'jan', '--result', 'no_answer')
        returned = pathlib.Path(self.tmp.name, 'return.bhl')
        self.cli('sync-export', str(returned), '--as', 'jan', '--passphrase-file', str(password))
        self.db = first
        self.cli('sync-import', str(returned), '--as', 'ewa', '--passphrase-file', str(password))
        self.assertIn('no_answer', self.cli('escalations'))
        self.assertIn('Mrs K synthetic', self.cli('sync-view', '--table', 'needs'))
        self.cli('revise-need', nid, '--as', 'ewa', '--floor', '5')
        self.assertEqual(json.loads(self.cli('needs'))[0]['floor'], 5)
        request = self.cli('point-request', 'PB', 'Request blankets', '--as', 'ewa').strip()
        latest = pathlib.Path(self.tmp.name, 'latest.bhl')
        self.cli('sync-export', str(latest), '--as', 'ewa', '--since', str(exported['cursor']), '--passphrase-file', str(password))
        self.db = second
        self.cli('sync-import', str(latest), '--as', 'jan', '--passphrase-file', str(password))
        self.cli('accept-point-request', request, '--as', 'receiving-lead')
        self.assertIn('receiving-lead', self.cli('audit'))
        self.assertEqual(self.cli('tasks').strip(), '')

    def test_package_imports_no_network_clients(self):
        banned = {"urllib.request", "http.client", "requests", "httpx", "aiohttp", "socket",
                  "smtplib", "ftplib", "urllib3"}
        # Ticket 16 (Q16): ollama.py may use urllib.request, and only towards loopback
        # (enforced by tests/test_ollama_loopback.py).
        loopback_only = {"ollama.py": {"urllib.request"}}
        for path in (ROOT / "coordinator").glob("*.py"):
            allowed = loopback_only.get(path.name, set())
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module]
                for n in names:
                    with self.subTest(file=path.name, module=n):
                        self.assertNotIn(n, banned - allowed)


if __name__ == "__main__":
    unittest.main()
