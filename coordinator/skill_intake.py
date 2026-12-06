"""Skill intake from the Lilit phone app (ticket 16).

Ported from Bartek's `praca Bartek L/agent/normalizacja.py`. Two levels:

1. `PhraseCatalog`: deterministic matching against the Polish/English/Ukrainian
   synonym dictionary in `skills_catalog_pl.json`. The same algorithm runs in
   the iOS app (`SkillCatalog.swift`), so STOPWORDS and matching rules must stay
   identical to it.
2. `OllamaSkillReader`: a local model through Ollama, only for phrases the
   dictionary did not recognise and for reading a CV. The model may choose only
   catalog ids, and a CV skill must come with a quote that is checked against
   the CV text.

`to_coordinator_skills` then maps the app's Polish ids to the coordinator's
canonical `SKILLS` enum. Ids without an equivalent are kept as free text in
`experience`; nothing here marks a skill as verified.
"""
from __future__ import annotations

import json
import os
import re
import sys
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

from .catalog import SKILLS

DEFAULT_CATALOG = Path(__file__).resolve().parent / "skills_catalog_pl.json"
DEFAULT_MODEL = "qwen3.5:4b"

# Must match SkillCatalog.swift.
STOPWORDS = {
    "kurs", "kursu", "kursy", "szkolenie", "szkolenia", "certyfikat", "z", "w", "i", "oraz",
    "na", "do", "po", "nad", "mam", "jestem", "umiem", "znam", "posiadam", "jezyk", "jezyka",
    "the", "of", "a", "and", "in",
}

# Lilit (Polish) skill id -> coordinator skill. Conservative on purpose: a
# coordinator skill gates tasks, so only clear equivalents are mapped.
PL_TO_SKILL = {
    "pierwsza_pomoc": "first_aid_course",
    "kpp": "first_aid_course",
    "student_medyczny": "first_aid_course",
    "ratownik_medyczny": "medical_paramedic",
    "lekarz": "medical_paramedic",
    "pielegniarka": "medical_nurse",
    "opiekun_seniorow": "care_training",
    "opieka_niepelnosprawni": "care_training",
    "prawo_jazdy_b": "driver",
    "prawo_jazdy_c": "driver",
    "hydraulik": "plumbing",
    "strazak": "osp_member",
    "lacznosc_radiowa": "radio_licensed",
    "gotowanie": "kitchen",
    "jezyk_migowy": "sign_language",
}
# Language skills become the coordinator's `languages` list (ISO 639-1).
PL_TO_LANGUAGE = {"jezyk_ua": "uk", "jezyk_ru": "ru", "jezyk_en": "en"}

assert set(PL_TO_SKILL.values()) <= set(SKILLS)


def tokens(text: str) -> list[str]:
    t = text.lower().replace("ł", "l")
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[\W_]+", " ", t)
    return [x for x in t.split() if x not in STOPWORDS]


def levenshtein(a: str, b: str) -> int:
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def same_word(a: str, b: str) -> bool:
    """Whether two tokens are the same word (inflection or typo)."""
    if a == b:
        return True
    min_len = min(len(a), len(b))
    if min_len <= 2:
        return False
    prefix = 0
    for x, y in zip(a, b):
        if x != y:
            break
        prefix += 1
    # Inflection: pomoc/pomocy, pierwsza/pierwszej. The longer word's ending is
    # at most 4 characters, or short words catch long ones: przez != przedszkolanka.
    if prefix >= 4 and prefix >= min_len - 2 and prefix >= max(len(a), len(b)) - 4:
        return True
    if min_len >= 5 and a[0] == b[0]:  # typo; first letter must match: lekarz != dekarz
        return levenshtein(a, b) <= (2 if min_len >= 9 else 1)
    return False


def contains(toks: list[str], pattern: list[str], exclusions: list[str] = ()) -> bool:
    """All pattern tokens occur close together (window = pattern length + 2).

    An excluding word right next to the match (up to 2 tokens away) cancels it,
    e.g. "lekarz weterynarii" is not a doctor.
    """
    window = len(pattern) + 2
    starts = [0] if len(toks) <= window else range(len(toks) - window + 1)
    for start in starts:
        frag = toks[start:start + window]
        positions = []
        for w in pattern:
            j = next((i for i, t in enumerate(frag) if same_word(t, w)), None)
            if j is None:
                break
            positions.append(start + j)
        else:
            near = toks[max(0, min(positions) - 2):max(positions) + 3]
            if not any(same_word(t, x) for t in near for x in exclusions):
                return True
    return False


class PhraseCatalog:
    def __init__(self, skills: list[dict]):
        self.skills = skills
        self.by_id = {s["id"]: s for s in skills}
        patterns = []
        for s in skills:
            exclude = [t for x in s.get("wykluczenia", []) for t in tokens(x)]
            for phrase in s["synonimy"] + [s["nazwa"]]:
                t = tokens(phrase)
                if t:
                    patterns.append((s, t, exclude))
        self.patterns = sorted(patterns, key=lambda x: -len(x[1]))

    @classmethod
    def from_file(cls, path: str | Path = DEFAULT_CATALOG) -> "PhraseCatalog":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(data["umiejetnosci"])

    def find(self, toks: list[str]) -> list[dict]:
        found, seen = [], set()
        if not toks:
            return found
        for s, pattern, exclude in self.patterns:
            if s["id"] not in seen and contains(toks, pattern, exclude):
                found.append(s)
                seen.add(s["id"])
        return found

    def match_phrase(self, phrase: str) -> list[dict]:
        return self.find(tokens(phrase))

    def find_in_text(self, text: str) -> list[dict]:
        return self.find(tokens(text))

    def recognise(self, text: str) -> tuple[list[dict], list[str]]:
        """Split on commas, semicolons and new lines; recognise each phrase."""
        phrases = [f.strip() for f in re.split(r"[,;\n]", text or "") if f.strip()]
        recognised, ids, unrecognised = [], set(), []
        for p in phrases:
            hits = self.match_phrase(p)
            if not hits:
                unrecognised.append(p)
            for s in hits:
                if s["id"] not in ids:
                    ids.add(s["id"])
                    recognised.append({"id": s["id"], "nazwa": s["nazwa"], "zrodlo": p, "metoda": "slownik"})
        return recognised, unrecognised


def json_from_text(text: str, schema: dict) -> dict:
    """First JSON object or list in a model reply (mode without enforced format).
    A bare list is wrapped in the schema's only array field."""
    starts = [i for i in (text.find("{"), text.find("[")) if i >= 0]
    if not starts:
        raise json.JSONDecodeError("no JSON", text, 0)
    obj, _ = json.JSONDecoder().raw_decode(text[min(starts):])
    if isinstance(obj, list):
        arrays = [k for k, v in schema.get("properties", {}).items() if v.get("type") == "array"]
        if len(arrays) != 1:
            raise json.JSONDecodeError("list instead of object", text, 0)
        obj = {arrays[0]: obj}
    return obj


class OllamaSkillReader:
    """Local-model fallback through Ollama. Returns empty results instead of
    failing when Ollama is not running.

    Model: BHL_SKILL_MODEL, else BHL_OLLAMA_MODEL, else qwen3.5:4b. Models that
    reject Ollama's enforced format (e.g. Bielik 11B: "Failed to initialize
    samplers") switch automatically to JSON in the reply text. Safety stays in
    code: an id must be in the catalog and a CV quote must really be in the CV.
    """

    def __init__(self, catalog: PhraseCatalog, model: str | None = None, host: str | None = None,
                 timeout: int = 120):
        self.catalog = catalog
        self.model = (model or os.environ.get("BHL_SKILL_MODEL")
                      or os.environ.get("BHL_OLLAMA_MODEL") or DEFAULT_MODEL)
        self.text_json = False
        self.host = (host or os.environ.get("OLLAMA_HOST", "http://localhost:11434")).rstrip("/")
        self.timeout = timeout
        self.ids = [s["id"] for s in catalog.skills]

    def _catalog_list(self) -> str:
        return "\n".join(f"- {s['id']}: {s['nazwa']} (np. {', '.join(s['synonimy'][:3])})"
                         for s in self.catalog.skills)

    def _chat(self, system: str, user: str, schema: dict) -> dict | None:
        if self.text_json:
            system += ("\nOdpowiedz WYŁĄCZNIE obiektem JSON zgodnym z tym schematem, bez komentarza:\n"
                       + json.dumps(schema, ensure_ascii=False))
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "stream": False,
            "think": False,  # no "thinking": seconds instead of minutes
            "options": {"temperature": 0},
        }
        if not self.text_json:
            body["format"] = schema
        req = urllib.request.Request(f"{self.host}/api/chat", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read())
            content = data["message"]["content"]
            return json_from_text(content, schema) if self.text_json else json.loads(content)
        except urllib.error.HTTPError as e:
            err = e.read().decode(errors="replace")
            if not self.text_json and "sampler" in err:
                print(f"[skill_intake] {self.model} rejects format; using JSON in text", file=sys.stderr)
                self.text_json = True
                return self._chat(system, user, schema)
            print(f"[skill_intake] model error: HTTP {e.code} {err[:200]}", file=sys.stderr)
            return None
        except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError, OSError) as e:
            print(f"[skill_intake] no model reply: {e}", file=sys.stderr)
            return None

    def assign_phrase(self, phrase: str) -> dict | None:
        schema = {"type": "object",
                  "properties": {"id": {"type": "string", "enum": self.ids + ["inne"]}},
                  "required": ["id"]}
        system = ("Jesteś klasyfikatorem umiejętności wolontariuszy. Przypisz frazę do JEDNEJ pozycji z katalogu. "
                  "Jeśli nic nie pasuje albo nie masz pewności, wybierz 'inne'. Nie zgaduj.")
        user = f"Katalog:\n{self._catalog_list()}\n\nFraza: {phrase}"
        result = self._chat(system, user, schema)
        if not result or result.get("id") not in self.catalog.by_id:
            return None
        s = self.catalog.by_id[result["id"]]
        return {"id": s["id"], "nazwa": s["nazwa"], "zrodlo": phrase, "metoda": "llm"}

    def skills_from_cv(self, cv: str, max_chars: int = 6000) -> list[dict]:
        cv = (cv or "")[:max_chars]
        if not cv.strip():
            return []
        schema = {"type": "object",
                  "properties": {"umiejetnosci": {"type": "array", "items": {
                      "type": "object",
                      "properties": {"id": {"type": "string", "enum": self.ids}, "cytat": {"type": "string"}},
                      "required": ["id", "cytat"]}}},
                  "required": ["umiejetnosci"]}
        system = ("Wyciągasz z CV umiejętności przydatne w kryzysie. Używaj wyłącznie id z katalogu. "
                  "Dla każdej umiejętności podaj dosłowny cytat z CV, który ją potwierdza. Bez cytatu = nie wpisuj.")
        user = f"Katalog:\n{self._catalog_list()}\n\nCV:\n{cv}"
        result = self._chat(system, user, schema) or {}
        cv_norm = " ".join(tokens(cv))
        confirmed, ids = [], set()
        for item in result.get("umiejetnosci", []):
            if not isinstance(item, dict):
                continue
            quote_norm = " ".join(tokens(str(item.get("cytat", ""))))
            # Hallucination guard: the quote must really be in the CV.
            if (item.get("id") in self.catalog.by_id and quote_norm and quote_norm in cv_norm
                    and item["id"] not in ids):
                ids.add(item["id"])
                s = self.catalog.by_id[item["id"]]
                confirmed.append({"id": s["id"], "nazwa": s["nazwa"], "zrodlo": item["cytat"], "metoda": "llm_cv"})
        return confirmed


def normalise_profile(catalog: PhraseCatalog, text: str, cv: str | None,
                      reader: OllamaSkillReader | None = None) -> dict:
    """Dictionary -> model for the rest -> CV (dictionary + model with quote check)."""
    recognised, unrecognised = catalog.recognise(text)
    ids = {s["id"] for s in recognised}
    still_unrecognised = []
    for p in unrecognised:
        s = reader.assign_phrase(p) if reader else None
        if s and s["id"] not in ids:
            ids.add(s["id"])
            recognised.append(s)
        elif not s:
            still_unrecognised.append(p)
    if cv:
        for s in catalog.find_in_text(cv):
            if s["id"] not in ids:
                ids.add(s["id"])
                recognised.append({"id": s["id"], "nazwa": s["nazwa"], "zrodlo": "CV", "metoda": "slownik_cv"})
        if reader:
            for s in reader.skills_from_cv(cv):
                if s["id"] not in ids:
                    ids.add(s["id"])
                    recognised.append(s)
    for s in recognised:
        s["wymaga_weryfikacji"] = catalog.by_id[s["id"]]["wymaga_weryfikacji"]
        s["zweryfikowane"] = False
    return {"umiejetnosci": recognised, "nierozpoznane": still_unrecognised}


def is_suggestion(method: str) -> bool:
    """Model-proposed skills stay suggestions until staff accept them (ticket 16, Q6)."""
    return method in ("llm", "llm_cv")


def to_coordinator_skills(pl_ids, catalog: PhraseCatalog | None = None):
    """Map Lilit skill ids to (skills, languages, experience) for the coordinator.

    Unknown or unmapped ids become experience text (the catalog's Polish name
    when known). Order is stable and duplicates are removed.
    """
    catalog = catalog or PhraseCatalog.from_file()
    skills, languages, experience = [], [], []
    for pl in pl_ids:
        pl = str(pl).strip()
        if not pl:
            continue
        if pl in PL_TO_LANGUAGE:
            if PL_TO_LANGUAGE[pl] not in languages:
                languages.append(PL_TO_LANGUAGE[pl])
            continue
        mapped = PL_TO_SKILL.get(pl)
        if mapped:
            if mapped not in skills:
                skills.append(mapped)
            continue
        label = catalog.by_id[pl]["nazwa"] if pl in catalog.by_id else pl
        if label not in experience:
            experience.append(label)
    if languages and "languages" not in skills:
        skills.append("languages")
    return sorted(skills), languages, experience
