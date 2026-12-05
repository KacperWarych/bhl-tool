"""Real offline runtime smoke check; never substitutes a transcript or fake audio.
Run from the repo: python3 -m scripts.check_voice
A generated Polish voice is a synthetic fixture, not a human usability trial.
"""
import io
import hashlib
import json
from pathlib import Path
import tempfile
import time
from urllib.parse import urlencode
from wsgiref.util import setup_testing_defaults

from coordinator.service import Coordinator, init_point
from coordinator.voice import PROMPT, VoiceUnavailable, synthesize, wav_duration
from coordinator.web import make_app


def request(app, method, path, form=None):
    body = urlencode(form or {}, doseq=True).encode()
    env = {}
    setup_testing_defaults(env)
    env.update(REQUEST_METHOD=method, PATH_INFO=path, CONTENT_LENGTH=str(len(body)))
    env['wsgi.input'] = io.BytesIO(body)
    response = {}
    def respond(status, headers):
        response.update(status=status, headers=dict(headers))
    response['body'] = b''.join(app(env, respond)).decode()
    if not response['status'].startswith(('200', '303')):
        raise RuntimeError(response['status'] + ': ' + response['body'])
    return response


def main():
    import base64
    with tempfile.TemporaryDirectory(prefix='bhl-voice-check-') as tmp:
        database = str(Path(tmp, 'point.sqlite'))
        init_point(database, 'VOICE', 'Synthetic voice trial')
        # Fixture speech generation is outside measured intake time.
        audio, backend = synthesize(PROMPT)
        duration = wav_duration(audio)
        app = make_app(database)
        began = time.monotonic()
        response = request(app, 'POST', '/voice/intake',
                           {'actor': 'synthetic-intake', 'audio': base64.b64encode(audio).decode()})
        path = response['headers']['Location']
        c = Coordinator.open(database)
        try:
            draft = c.get_voice_draft(path.rsplit('/', 1)[1])
            expected = {'name': ['Anna Testowa'], 'contact': ['512345678'], 'home_street': ['Testowa'],
                        'no_skills': ['1'], 'skills': [], 'can_carry_20kg': ['no'],
                        'can_climb_10_floors': ['yes'], 'cold_tolerance_hours': ['2'],
                        'availability': ['08:00-16:00']}
            mismatches = [f'{key}: {draft["fields"].get(key)!r}' for key, value in expected.items()
                          if draft['fields'].get(key) != value]
            if mismatches:
                raise RuntimeError('Real recognition mismatch for ' + '; '.join(mismatches)
                                   + '; staff review required')
            assert not c.list_volunteers(), 'Transcription registered a volunteer without approval'
            request(app, 'GET', path)
            request(app, 'POST', '/volunteers', dict(draft['fields'], actor=['synthetic-reviewer'],
                    voice_intake_id=[draft['id']], voice_confirmed=['yes']))
            assert len(c.list_volunteers()) == 1
            confirmation = [e for e in c.audit_log() if e['type'] == 'voice.confirmed'][-1]
            assert confirmation['actor'] == 'synthetic-reviewer'
            assert confirmation['payload']['intake_id'] == draft['id']
            assert confirmation['payload']['backend'] == 'whisper.cpp'
            assert c.conn.execute('SELECT count(*) FROM assignments').fetchone()[0] == 0
            elapsed = duration + time.monotonic() - began
            if elapsed >= 120:
                raise RuntimeError(f'Scripted speech + processing + confirmation exceeded 120 seconds: {elapsed:.2f}')
            text = Path('fixtures/voice/announcement-pl.txt').read_text().strip()
            response = request(app, 'POST', '/voice/announcement', {'actor': 'synthetic-reviewer', 'text': text, 'confirmed': 'yes'})
            assert 'data:audio/wav;base64,' in response['body']
            encoded = response['body'].split('data:audio/wav;base64,')[1].split('"')[0]
            announcement = base64.b64decode(encoded, validate=True)
            announcement_seconds = wav_duration(announcement)
            event = c.audit_log()[-1]
            assert event['type'] == 'voice.announcement_generated'
            assert event['payload']['text'] == text
            assert event['payload']['audio_sha256'] == hashlib.sha256(announcement).hexdigest()
            print(json.dumps({'status': 'passed', 'tts_backend': backend, 'intake_seconds': round(elapsed, 2),
                              'announcement_seconds': round(announcement_seconds, 2),
                              'trial': 'synthetic Polish audio and scripted staff confirmation; human usability and speakers unverified'}))
        finally:
            c.conn.close()


if __name__ == '__main__':
    try:
        main()
    except (ValueError, RuntimeError) as exc:
        raise SystemExit('VOICE CHECK FAILED: ' + str(exc))
