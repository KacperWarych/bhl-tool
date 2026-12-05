"""Optional local speech runtimes and conservative Polish intake extraction.

No network, shell, browser speech service, model download or assignment authority.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import unicodedata
import uuid
import wave

MAX_AUDIO = 3_900_000  # up to 110 seconds, mono 16 kHz PCM16


class VoiceUnavailable(ValueError):
    pass


def wav_duration(audio):
    try:
        with wave.open(io.BytesIO(audio), 'rb') as w:
            if (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getcomptype()) != (1, 2, 16000, 'NONE'):
                raise VoiceUnavailable('Use mono 16 kHz PCM16 WAV audio.')
            seconds = w.getnframes() / 16000
            if not 0 < seconds <= 110 or len(w.readframes(w.getnframes())) != w.getnframes() * 2:
                raise VoiceUnavailable('Recording must contain 1–110 seconds of complete audio.')
            return seconds
    except (wave.Error, EOFError):
        raise VoiceUnavailable('Invalid WAV recording. Manual intake is available.')


def run_local(command, **kwargs):
    try:
        result = subprocess.run(command, capture_output=True, timeout=45, **kwargs)
        if result.returncode:
            raise VoiceUnavailable('Local speech runtime failed. Use manual intake or read the announcement yourself.')
        return result
    except (OSError, subprocess.TimeoutExpired):
        raise VoiceUnavailable('Local speech runtime unavailable or timed out. Use the manual fallback.')


def transcribe(audio):
    if len(audio) > MAX_AUDIO:
        raise VoiceUnavailable('Recording is too large.')
    seconds = wav_duration(audio)
    binary, model = os.environ.get('BHL_STT_BIN'), os.environ.get('BHL_STT_MODEL')
    if not binary or not model or not Path(model).is_file():
        raise VoiceUnavailable('STT unavailable: provision BHL_STT_BIN (whisper-cli) and BHL_STT_MODEL (multilingual ggml model). Use manual intake.')
    with tempfile.TemporaryDirectory(prefix='bhl-stt-') as tmp:
        source, output = Path(tmp, 'intake.wav'), Path(tmp, 'transcript')
        source.write_bytes(audio)
        command = [binary, '-m', model, '-f', str(source), '-l', 'pl', '-otxt', '-of', str(output), '-nt',
                   '--prompt', 'Imię i nazwisko. Telefon. Ulica. Budynek. Klatka. Umiejętności. Dźwiganie. Schody. Zimno. Dyspozycyjność.']
        if os.environ.get('BHL_STT_CPU') == '1':
            command.append('-ng')
        run_local(command)
        try:
            transcript = output.with_suffix('.txt').read_text(encoding='utf-8').strip()
        except (OSError, UnicodeError):
            raise VoiceUnavailable('STT produced no transcript. Use manual intake.')
    if not transcript or len(transcript) > 8000:
        raise VoiceUnavailable('STT returned an empty or oversized transcript. Use manual intake.')
    return transcript, seconds


def synthesize(text):
    """Produce a WAV, never play automatically. Staff review and press Play."""
    with tempfile.TemporaryDirectory(prefix='bhl-tts-') as tmp:
        output = Path(tmp, 'announcement.wav')
        backend = os.environ.get('BHL_TTS', 'say' if Path('/usr/bin/say').is_file() else 'off')
        if backend == 'say':
            run_local(['/usr/bin/say', '-v', os.environ.get('BHL_TTS_VOICE', 'Zosia'),
                       '-o', str(output), '--file-format=WAVE', '--data-format=LEI16@16000'],
                      input=text.encode('utf-8'))
        elif backend == 'piper':
            binary, model = os.environ.get('BHL_TTS_BIN', 'piper'), os.environ.get('BHL_TTS_MODEL', '')
            if not Path(model).is_file() or not Path(model + '.json').is_file():
                raise VoiceUnavailable('TTS unavailable: provision a local Polish Piper ONNX voice and its .onnx.json configuration.')
            run_local([binary, '--model', model, '--output_file', str(output)], input=text.encode('utf-8'))
        else:
            raise VoiceUnavailable('TTS disabled or unavailable. Read the reviewed announcement aloud yourself.')
        try:
            audio = output.read_bytes()
            with wave.open(io.BytesIO(audio), 'rb') as w:
                # Piper voices have different native rates; accept PCM16 at
                # those rates without pretending truncated output is speech.
                if (w.getcomptype() != 'NONE' or w.getsampwidth() != 2
                        or w.getnchannels() not in (1, 2) or w.getframerate() <= 0):
                    raise VoiceUnavailable('TTS must produce PCM16 WAV audio. Read the announcement yourself.')
                frames = w.readframes(w.getnframes())
                if len(frames) != w.getnframes() * w.getnchannels() * 2:
                    raise VoiceUnavailable('TTS produced incomplete audio. Read the announcement yourself.')
                if not frames or not any(frames):
                    raise VoiceUnavailable('TTS produced silent audio. Read the announcement yourself.')
        except (OSError, wave.Error, EOFError):
            raise VoiceUnavailable('TTS produced no valid audio. Read the announcement yourself.')
    return audio, backend


def folded(text):
    return ''.join(c for c in unicodedata.normalize('NFKD', text.lower().replace('ł', 'l')) if not unicodedata.combining(c))


# A short, prompted interview is safer than guessing arbitrary conversational text.
LABELS = {'imie i nazwisko': 'name', 'im. i nazwisko': 'name', 'nazwisko i imie': 'name', 'telefon': 'contact', 'kontakt': 'contact',
          'ulica': 'home_street', 'budynek': 'home_building', 'klatka': 'home_stairwell',
          'umiejetnosci': 'skills', 'dzwiganie': 'can_carry_20kg', 'wchodzenie po schodach': 'can_climb_10_floors', 'schody': 'can_climb_10_floors',
          'zimno': 'cold_tolerance_hours', 'dyspozycyjnosc': 'availability'}
PROMPT = ('Nazwisko i imię: Anna Testowa. Telefon: 512-345-678. Ulica: Testowa. '
          'Umiejętności: brak. Dźwiganie: nie. Schody: tak. '
          'Zimno: dwie godziny. Dyspozycyjność: od ósmej do szesnastej.')
SKILL_WORDS = {'kierowca': 'driver', 'kuchnia': 'kitchen', 'gotowanie': 'kitchen',
               'pielegniarka': 'medical_nurse', 'ratownik': 'medical_paramedic', 'opieka': 'care_training',
               'osp': 'osp_member', 'radio': 'radio_licensed', 'nauczyciel': 'teacher'}
NUMBERS = {'zero': '0', 'jeden': '1', 'jedna': '1', 'dwa': '2', 'dwie': '2', 'trzy': '3',
           'cztery': '4', 'piec': '5', 'szesc': '6', 'siedem': '7', 'osiem': '8', 'dziewiec': '9',
           'dziesiec': '10', 'osmej': '8', 'szesnascie': '16', 'szesnastej': '16'}


def extract_fields(transcript):
    """Only explicit labelled answers fill fields. Unknowns stay blank for staff."""
    folded_chars = [folded(char) for char in transcript]
    normalized = ''.join(folded_chars)
    offsets = [index for index, chunk in enumerate(folded_chars) for _ in chunk] + [len(transcript)]
    pattern = r'\b(' + '|'.join(map(re.escape, LABELS)) + r')(?!\w)\s*[:.]?\s*'
    matches = list(re.finditer(pattern, normalized))
    fields = {}
    for i, match in enumerate(matches):
        label = match.group(1)
        key = LABELS[label]
        end = matches[i + 1].start() if i + 1 < len(matches) else len(normalized)
        value = transcript[offsets[match.end()]:offsets[end]].strip(' .;,\n')
        # Repeated labels are ambiguous: don't choose an answer on staff's behalf.
        if key in fields:
            fields[key] = ['']
            if key == 'skills':
                fields.pop('no_skills', None)
                fields[key] = []
            continue
        value_fold = folded(value)
        numeric = re.sub(r'\b(' + '|'.join(NUMBERS) + r')\b', lambda m: NUMBERS[m[0]], value_fold)
        if key in ('can_carry_20kg', 'can_climb_10_floors'):
            value = {'tak': 'yes', 'nie': 'no'}.get(value_fold, '')
        elif key == 'contact':
            if re.fullmatch(r'\+?\d[\d\s.,-]*', numeric):
                value = re.sub(r'[\s.,-]', '', numeric)
            elif label == 'telefon':
                value = ''
        elif key == 'cold_tolerance_hours':
            m = re.fullmatch(r'(\d+(?:[.,]\d+)?)\s*(?:godzin[ay]?)?', numeric)
            value = m[1].replace(',', '.') if m else ''
        elif key == 'availability':
            m = re.fullmatch(r'(?:od\s*)?(\d{1,2})(?::(\d{2}))?\s*(?:do|-)\s*(\d{1,2})(?::(\d{2}))?', numeric)
            value = f'{int(m[1]):02}:{m[2] or "00"}-{int(m[3]):02}:{m[4] or "00"}' if m else ''
        elif key == 'skills':
            words = [w.strip() for w in re.split(r',|\bi\b', value_fold)]
            if value_fold in ('brak', 'zadne', 'nie mam'):
                fields['no_skills'] = ['1']
                value = []
            else:
                # Preserve uncertainty: staff must resolve any unrecognised skill.
                value = [SKILL_WORDS[w] for w in words] if all(w in SKILL_WORDS for w in words) else []
        fields[key] = value if isinstance(value, list) else [value]
    return fields


class VoiceOperations:
    def voice_draft(self, actor, *, audio=None, transcript=None):
        from .service import CoordinatorError, _required_text
        actor = _required_text(actor, 'staff name')
        began = time.monotonic()
        try:
            if audio is not None:
                transcript, seconds = transcribe(audio)
                backend = 'whisper.cpp'
            else:
                transcript = _required_text(transcript, 'manual transcript')
                if len(transcript) > 8000:
                    raise VoiceUnavailable('Transcript is too long.')
                backend, seconds = 'manual-transcript', 0
        except VoiceUnavailable as exc:
            with self.conn:
                self._event(actor, 'voice.intake_failed', 'point', self.point_id, {'reason': str(exc)})
            raise CoordinatorError(str(exc))
        fields = extract_fields(transcript)
        draft_id = uuid.uuid4().hex
        elapsed = round(time.monotonic() - began, 3)
        with self.conn:
            self.conn.execute('INSERT INTO voice_intakes VALUES (?,?,?,?,?,?,?,?)',
                (draft_id, actor, self._now(), transcript, json.dumps(fields, ensure_ascii=False), backend, seconds, elapsed))
            self._event(actor, 'voice.drafted', 'voice_intake', draft_id,
                {'backend': backend, 'audio_seconds': seconds, 'processing_seconds': elapsed,
                 'filled_fields': sorted(k for k, v in fields.items() if v), 'requires_confirmation': True})
        return self.get_voice_draft(draft_id)

    def get_voice_draft(self, draft_id):
        from .service import CoordinatorError
        row = self.conn.execute('SELECT * FROM voice_intakes WHERE id=?', (draft_id,)).fetchone()
        if row is None:
            raise CoordinatorError('Unknown voice intake draft.')
        result = dict(row)
        result['fields'] = json.loads(row['fields'])
        return result

    def announcement(self, actor, text, confirmed=False):
        from .service import CoordinatorError, _required_text
        from .safety import assert_permitted
        actor = _required_text(actor, 'staff name')
        text = _required_text(text, 'announcement text')
        if not confirmed:
            raise CoordinatorError('Staff must confirm the announcement text before synthesis.')
        if len(text) > 2000:
            raise CoordinatorError('Announcement must be at most 2000 characters.')
        assert_permitted(text)
        digest = hashlib.sha256(text.encode()).hexdigest()
        try:
            audio, backend = synthesize(text)
        except VoiceUnavailable as exc:
            with self.conn:
                self._event(actor, 'voice.announcement_failed', 'point', self.point_id,
                            {'text_sha256': digest, 'reason': str(exc)})
            raise CoordinatorError(str(exc))
        with self.conn:
            self._event(actor, 'voice.announcement_generated', 'point', self.point_id,
                        {'text': text, 'text_sha256': digest, 'backend': backend,
                         'audio_sha256': hashlib.sha256(audio).hexdigest(),
                         'playback': 'staff must press play; delivery not verified'})
        return audio
