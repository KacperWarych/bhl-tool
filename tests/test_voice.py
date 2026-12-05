"""Voice contracts use explicit test doubles; no claim of real STT/TTS inference.
The real runtime smoke check is scripts/check_voice.py (requires provisioned assets).
"""
import base64
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import time
from unittest.mock import patch
from urllib.parse import urlencode
from wsgiref.util import setup_testing_defaults
import wave

from coordinator import db
from coordinator.service import CoordinatorError
from coordinator.voice import (PROMPT, VoiceUnavailable, extract_fields, synthesize,
                               transcribe, wav_duration)
from coordinator.web import make_app, register_volunteer
from tests.helpers import FIXED_NOW, PointTestCase


def wav(seconds=1):
    out = io.BytesIO()
    with wave.open(out, 'wb') as w:
        w.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        w.writeframes(b'\x00\x10\x00\xf0' * int(8000 * seconds))
    return out.getvalue()


class VoiceTest(PointTestCase):
    def request(self, method, path, form=None):
        env = {}
        setup_testing_defaults(env)
        body = urlencode(form or {}, doseq=True).encode()
        env.update(REQUEST_METHOD=method, PATH_INFO=path, CONTENT_LENGTH=str(len(body)))
        env['wsgi.input'] = io.BytesIO(body)
        captured = {}
        def respond(status, headers):
            captured.update(status=status, headers=dict(headers))
        html = b''.join(make_app(self.db_path, lambda: FIXED_NOW)(env, respond)).decode()
        return captured['status'], captured['headers'], html

    def test_manual_polish_draft_review_correction_confirmation_and_replay(self):
        began = time.monotonic()
        status, headers, _ = self.request('POST', '/voice/intake', {'actor': 'intake-staff', 'transcript': PROMPT})
        self.assertEqual(status, '303 See Other')
        path = headers['Location']
        draft_id = path.rsplit('/', 1)[1]
        draft = self.c.get_voice_draft(draft_id)
        self.assertEqual(draft['backend'], 'manual-transcript')
        self.assertEqual(self.c.list_volunteers(), [])
        status, headers, html = self.request('GET', path)
        self.assertIn('Anna Testowa', html)
        self.assertIn('08:00-16:00', html)
        self.assertIn('Confirm and register', html)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        form = dict(draft['fields'], actor=['reviewer'], voice_intake_id=[draft_id])
        self.assertEqual(self.request('POST', '/volunteers', form)[0], '400 Bad Request')
        self.assertEqual(self.c.list_volunteers(), [])
        form.update(voice_confirmed=['yes'], name=['Anna Corrected'])
        self.assertEqual(self.request('POST', '/volunteers', form)[0], '303 See Other')
        self.assertEqual(self.c.list_volunteers()[0].name, 'Anna Corrected')
        self.assertEqual(self.request('POST', '/volunteers', form)[0], '400 Bad Request')
        self.assertEqual(len(self.c.list_volunteers()), 1)
        event = [e for e in self.c.audit_log() if e['type'] == 'voice.confirmed'][0]
        self.assertEqual(event['actor'], 'reviewer')
        self.assertEqual(event['payload']['drafted_by'], 'intake-staff')
        # Only the fallback form flow is timed here, not speech inference or a human interview.
        self.assertLess(time.monotonic() - began, 120)
        self.assertEqual(self.c.conn.execute('SELECT count(*) FROM assignments').fetchone()[0], 0)

    def test_audio_wsgi_draft_and_no_automatic_skill_verification(self):
        transcript = PROMPT.replace('brak', 'pielęgniarka')
        with patch('coordinator.voice.transcribe', return_value=(transcript, 40)):
            status, headers, _ = self.request('POST', '/voice/intake',
                {'actor': 'staff', 'audio': base64.b64encode(wav()).decode()})
        self.assertEqual(status, '303 See Other')
        draft = self.c.get_voice_draft(headers['Location'].rsplit('/', 1)[1])
        self.assertEqual(draft['fields']['skills'], ['medical_nurse'])
        self.assertNotIn('verified_skills', draft['fields'])
        form = dict(draft['fields'], actor=['reviewer'], voice_intake_id=[draft['id']], voice_confirmed=['yes'])
        register_volunteer(self.c, form)
        self.assertEqual(self.c.list_volunteers()[0].skills, {'medical_nurse': False})
        self.assertEqual(self.c.list_volunteers()[0].vetting, 'none')

    def test_missing_and_ambiguous_answers_remain_for_staff(self):
        fields = extract_fields('Imię i nazwisko: Jan. Dźwiganie: chyba tak. Schody: nie. Umiejętności: nie wiem.')
        self.assertEqual(fields['can_carry_20kg'], [''])
        self.assertEqual(fields['skills'], [])
        self.assertNotIn('no_skills', fields)
        self.assertNotIn('availability', fields)
        self.assertEqual(extract_fields('Telefon: 123. Telefon: 456.')['contact'], [''])
        draft = self.c.voice_draft('staff', transcript='Imię i nazwisko: Jan.')
        with self.assertRaises(CoordinatorError):
            register_volunteer(self.c, dict(draft['fields'], actor=['staff'], voice_intake_id=[draft['id']], voice_confirmed=['yes']))
        self.assertEqual(self.c.list_volunteers(), [])

    def test_polish_transcription_punctuation_digits_and_spoken_hours(self):
        fields = extract_fields(
            'Im. i nazwisko. Anna Testowa. Telefon. Pięć, jeden, dwa, trzy, cztery, pięć, '
            'sześć, siedem, osiem. Dźwiganie. Nie. Wchodzenie po schodach. Tak. '
            'Zimno. Dwie godziny. Dyspozycyjność. Od ósmej do szesnastej.'
        )
        self.assertEqual(fields, {
            'name': ['Anna Testowa'], 'contact': ['512345678'], 'can_carry_20kg': ['no'],
            'can_climb_10_floors': ['yes'], 'cold_tolerance_hours': ['2'],
            'availability': ['08:00-16:00'],
        })
        self.assertEqual(extract_fields('Telefon. 600 milionów 999.')['contact'], [''])
        self.assertEqual(extract_fields('Kontakt: anna@example.org.')['contact'], ['anna@example.org'])

    def test_missing_runtime_bad_audio_unknown_draft_and_named_staff(self):
        with patch.dict('os.environ', {'BHL_STT_MODEL': '', 'BHL_STT_BIN': ''}):
            status, _, html = self.request('POST', '/voice/intake', {'actor': 'staff', 'audio': base64.b64encode(wav()).decode()})
        self.assertEqual(status, '400 Bad Request')
        self.assertIn('Manual registration fallback', html)
        self.assertIn('voice.intake_failed', [e['type'] for e in self.c.audit_log()])
        for audio in (b'junk', wav(111)):
            with self.assertRaises(VoiceUnavailable):
                transcribe(audio)
        self.assertEqual(self.request('POST', '/voice/intake', {'actor': 'staff', 'audio': '%%%bad'})[0], '400 Bad Request')
        self.assertEqual(self.request('GET', '/voice/intake/missing')[0], '400 Bad Request')
        self.assertEqual(self.request('POST', '/volunteers', {'actor': 'staff', 'voice_intake_id': 'missing', 'voice_confirmed': 'yes'})[0], '400 Bad Request')
        self.assertEqual(self.request('POST', '/voice/intake', {'transcript': PROMPT})[0], '400 Bad Request')
        self.assertEqual(self.c.list_volunteers(), [])

    def test_announcement_approval_exclusions_escaping_and_audio(self):
        text = 'Uwaga. Punkt pomocy jest otwarty. <test>'
        with patch('coordinator.voice.synthesize', return_value=(wav(), 'test-double')) as runtime:
            self.assertEqual(self.request('POST', '/voice/announcement', {'actor': 'staff', 'text': text})[0], '400 Bad Request')
            self.assertEqual(self.request('POST', '/voice/announcement', {'actor': 'staff', 'text': 'repair a generator', 'confirmed': 'yes'})[0], '422 Unprocessable Entity')
            runtime.assert_not_called()
            status, _, html = self.request('POST', '/voice/announcement', {'actor': 'staff', 'text': text, 'confirmed': 'yes'})
            self.assertEqual(status, '200 OK')
            self.assertIn('&lt;test&gt;', html)
            self.assertNotIn('autoplay', html)
            encoded = html.split('data:audio/wav;base64,')[1].split('"')[0]
            self.assertEqual(base64.b64decode(encoded), wav())
        event = self.c.audit_log()[-1]
        self.assertEqual(event['type'], 'voice.announcement_generated')
        self.assertEqual(event['actor'], 'staff')
        self.assertEqual(event['payload']['text'], text)
        with patch.dict('os.environ', {'BHL_TTS': 'off'}):
            status, _, html = self.request('POST', '/voice/announcement', {'actor': 'staff', 'text': text, 'confirmed': 'yes'})
        self.assertEqual(status, '400 Bad Request')
        self.assertIn('Read the reviewed announcement', html)
        self.assertIn('voice.announcement_failed', [e['type'] for e in self.c.audit_log()])

    def test_local_runtime_command_contracts_and_timeout(self):
        model = Path(self._tmp.name, 'multilingual.bin')
        model.write_bytes(b'test model placeholder, not a real model')
        def stt_command(command, **kwargs):
            self.assertEqual(command[command.index('-l') + 1], 'pl')
            self.assertEqual(wav_duration(Path(command[command.index('-f') + 1]).read_bytes()), 1)
            Path(command[command.index('-of') + 1] + '.txt').write_text(PROMPT)
            self.assertNotIn('shell', kwargs)
            return subprocess.CompletedProcess(command, 0)
        with patch.dict('os.environ', {'BHL_STT_BIN': 'test-whisper-cli', 'BHL_STT_MODEL': str(model)}):
            with patch('coordinator.voice.subprocess.run', side_effect=stt_command):
                self.assertEqual(transcribe(wav()), (PROMPT, 1))
            with patch('coordinator.voice.subprocess.run', side_effect=subprocess.TimeoutExpired('test', 45)):
                with self.assertRaises(VoiceUnavailable):
                    transcribe(wav())
        def tts_command(command, **kwargs):
            self.assertEqual(kwargs['input'].decode(), 'Uwaga')
            Path(command[command.index('-o') + 1]).write_bytes(wav())
            return subprocess.CompletedProcess(command, 0)
        with patch.dict('os.environ', {'BHL_TTS': 'say'}):
            with patch('coordinator.voice.subprocess.run', side_effect=tts_command):
                self.assertEqual(synthesize('Uwaga'), (wav(), 'say'))
            with patch('coordinator.voice.subprocess.run', return_value=subprocess.CompletedProcess([], 1)):
                with self.assertRaises(VoiceUnavailable):
                    synthesize('Uwaga')

    def test_piper_contract_and_silent_audio_rejection(self):
        model = Path(self._tmp.name, 'pl.onnx')
        model.write_bytes(b'explicit test placeholder')
        Path(str(model) + '.json').write_text('{}')
        def piper_command(command, **kwargs):
            self.assertEqual(command[:3], ['test-piper', '--model', str(model)])
            self.assertEqual(kwargs['input'].decode(), 'Uwaga')
            Path(command[command.index('--output_file') + 1]).write_bytes(wav())
            return subprocess.CompletedProcess(command, 0)
        with patch.dict('os.environ', {'BHL_TTS': 'piper', 'BHL_TTS_BIN': 'test-piper', 'BHL_TTS_MODEL': str(model)}):
            with patch('coordinator.voice.subprocess.run', side_effect=piper_command):
                self.assertEqual(synthesize('Uwaga'), (wav(), 'piper'))
        def silent(command, **kwargs):
            path = Path(command[command.index('-o') + 1])
            out = io.BytesIO()
            with wave.open(out, 'wb') as w:
                w.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
                w.writeframes(bytes(32000))
            path.write_bytes(out.getvalue())
            return subprocess.CompletedProcess(command, 0)
        with patch.dict('os.environ', {'BHL_TTS': 'say'}):
            with patch('coordinator.voice.subprocess.run', side_effect=silent):
                with self.assertRaisesRegex(VoiceUnavailable, 'silent'):
                    synthesize('Uwaga')

    def test_immutable_records_migration_and_transaction_failure(self):
        self.volunteer()
        self.c.conn.execute('PRAGMA user_version=9')
        db.upgrade(self.c.conn)
        self.assertEqual(len(self.c.list_volunteers()), 1)
        draft = self.c.voice_draft('staff', transcript=PROMPT)
        form = dict(draft['fields'], actor=['staff'], voice_intake_id=[draft['id']], voice_confirmed=['yes'])
        # Failure after volunteer insertion must roll the entire registration back.
        self.c.conn.execute("CREATE TRIGGER reject_voice BEFORE INSERT ON voice_confirmations BEGIN SELECT RAISE(ABORT, 'test failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            register_volunteer(self.c, form)
        self.assertEqual(len(self.c.list_volunteers()), 1)
        self.c.conn.execute('DROP TRIGGER reject_voice')
        register_volunteer(self.c, form)
        for table in ('voice_intakes', 'voice_confirmations'):
            for sql in (f'DELETE FROM {table}', f'UPDATE {table} SET actor="tamper"'):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.c.conn.execute(sql)
                self.c.conn.rollback()

    def test_invalid_runtime_output_falls_back_and_is_audited(self):
        model = Path(self._tmp.name, 'multilingual.bin')
        model.write_bytes(b'explicit test placeholder')
        def invalid_transcript(command, **kwargs):
            Path(command[command.index('-of') + 1] + '.txt').write_bytes(b'\xff')
            return subprocess.CompletedProcess(command, 0)
        with patch.dict('os.environ', {'BHL_STT_BIN': 'test-whisper', 'BHL_STT_MODEL': str(model)}):
            with patch('coordinator.voice.subprocess.run', side_effect=invalid_transcript):
                status, _, html = self.request('POST', '/voice/intake',
                    {'actor': 'staff', 'audio': base64.b64encode(wav()).decode()})
        self.assertEqual(status, '400 Bad Request')
        self.assertIn('Manual registration fallback', html)
        self.assertEqual(self.c.audit_log()[-1]['type'], 'voice.intake_failed')
        self.assertEqual(self.c.list_volunteers(), [])
        def truncated_audio(command, **kwargs):
            Path(command[command.index('-o') + 1]).write_bytes(wav()[:-10])
            return subprocess.CompletedProcess(command, 0)
        with patch.dict('os.environ', {'BHL_TTS': 'say'}):
            with patch('coordinator.voice.subprocess.run', side_effect=truncated_audio):
                status, _, html = self.request('POST', '/voice/announcement',
                    {'actor': 'staff', 'text': 'Punkt pomocy jest otwarty.', 'confirmed': 'yes'})
        self.assertEqual(status, '400 Bad Request')
        self.assertIn('incomplete audio', html)
        self.assertIn('Punkt pomocy jest otwarty.', html)
        self.assertEqual(self.c.audit_log()[-1]['type'], 'voice.announcement_failed')

    def test_native_piper_rate_is_valid_announcement_audio(self):
        out = io.BytesIO()
        with wave.open(out, 'wb') as w:
            w.setparams((1, 2, 22050, 0, 'NONE', 'not compressed'))
            w.writeframes(b'\x00\x10' * 22050)
        def native_audio(command, **kwargs):
            Path(command[command.index('-o') + 1]).write_bytes(out.getvalue())
            return subprocess.CompletedProcess(command, 0)
        with patch.dict('os.environ', {'BHL_TTS': 'say'}):
            with patch('coordinator.voice.subprocess.run', side_effect=native_audio):
                self.assertEqual(synthesize('Uwaga')[0], out.getvalue())
