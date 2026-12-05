"""Normalizacja umiejętności wolontariuszy.

Dwa poziomy:
1. Katalog: deterministyczne dopasowanie do słownika synonimów (szybkie, zero halucynacji).
   Ten sam algorytm działa w apce na iPhonie (SkillCatalog.swift).
2. NormalizatorLLM: lokalny model przez Ollamę, tylko dla fraz, których słownik nie rozpoznał,
   i do wyciągania umiejętności z CV. Model może wybrać WYŁĄCZNIE id z katalogu (enum w schemacie JSON),
   a przy CV musi podać cytat, który sprawdzamy w tekście CV.

Użycie z wiersza poleceń:
    python normalizacja.py "kurs pomocy pierwszej, prawko, ukrainski"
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

DOMYSLNY_KATALOG = Path(__file__).resolve().parent.parent / "shared" / "skills_catalog.json"

# Muszą być identyczne jak w SkillCatalog.swift
STOPWORDS = {
    "kurs", "kursu", "kursy", "szkolenie", "szkolenia", "certyfikat", "z", "w", "i", "oraz",
    "na", "do", "po", "nad", "mam", "jestem", "umiem", "znam", "posiadam", "jezyk", "jezyka",
    "the", "of", "a", "and", "in",
}


def tokeny(tekst: str) -> list[str]:
    t = tekst.lower().replace("ł", "l")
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


def pasuje(a: str, b: str) -> bool:
    """Czy dwa tokeny oznaczają to samo słowo (odmiana albo literówka)."""
    if a == b:
        return True
    min_len = min(len(a), len(b))
    if min_len <= 2:
        return False
    p = 0
    for x, y in zip(a, b):
        if x != y:
            break
        p += 1
    # odmiana: pomoc/pomocy, pierwsza/pierwszej. Końcówka dłuższego słowa max 4 znaki,
    # inaczej krótkie słowa łapią długie: przez != przedszkolanka
    if p >= 4 and p >= min_len - 2 and p >= max(len(a), len(b)) - 4:
        return True
    if min_len >= 5 and a[0] == b[0]:  # literówka (pierwsza litera musi się zgadzać: lekarz != dekarz)
        return levenshtein(a, b) <= (2 if min_len >= 9 else 1)
    return False


def zawiera(toks: list[str], wzorzec: list[str], wykluczenia: list[str] = ()) -> bool:
    """Wszystkie tokeny wzorca muszą wystąpić blisko siebie (okno = dł. wzorca + 2).

    Wykluczenia: jeśli tuż przy dopasowaniu (do 2 tokenów obok) stoi słowo wykluczające,
    to nie jest ta umiejętność, np. "lekarz weterynarii" != lekarz.
    """
    okno = len(wzorzec) + 2
    starty = [0] if len(toks) <= okno else range(len(toks) - okno + 1)
    for start in starty:
        frag = toks[start:start + okno]
        pozycje = []
        for w in wzorzec:
            j = next((i for i, t in enumerate(frag) if pasuje(t, w)), None)
            if j is None:
                break
            pozycje.append(start + j)
        else:
            obok = toks[max(0, min(pozycje) - 2):max(pozycje) + 3]
            if not any(pasuje(t, x) for t in obok for x in wykluczenia):
                return True
    return False


class Katalog:
    def __init__(self, umiejetnosci: list[dict]):
        self.umiejetnosci = umiejetnosci
        self.po_id = {u["id"]: u for u in umiejetnosci}
        wzorce = []
        for u in umiejetnosci:
            wyklucz = [t for x in u.get("wykluczenia", []) for t in tokeny(x)]
            for s in u["synonimy"] + [u["nazwa"]]:
                t = tokeny(s)
                if t:
                    wzorce.append((u, t, wyklucz))
        self.wzorce = sorted(wzorce, key=lambda x: -len(x[1]))

    @classmethod
    def z_pliku(cls, sciezka: str | Path = DOMYSLNY_KATALOG) -> "Katalog":
        dane = json.loads(Path(sciezka).read_text(encoding="utf-8"))
        return cls(dane["umiejetnosci"])

    def znajdz(self, toks: list[str]) -> list[dict]:
        wynik, widziane = [], set()
        if not toks:
            return wynik
        for u, wz, wyklucz in self.wzorce:
            if u["id"] not in widziane and zawiera(toks, wz, wyklucz):
                wynik.append(u)
                widziane.add(u["id"])
        return wynik

    def dopasuj_fraze(self, fraza: str) -> list[dict]:
        return self.znajdz(tokeny(fraza))

    def znajdz_w_tekscie(self, tekst: str) -> list[dict]:
        return self.znajdz(tokeny(tekst))

    def rozpoznaj(self, tekst: str) -> tuple[list[dict], list[str]]:
        """Dzieli tekst po przecinkach/średnikach/nowych liniach i rozpoznaje każdą frazę."""
        frazy = [f.strip() for f in re.split(r"[,;\n]", tekst or "") if f.strip()]
        rozpoznane, ids, nierozpoznane = [], set(), []
        for f in frazy:
            traf = self.dopasuj_fraze(f)
            if not traf:
                nierozpoznane.append(f)
            for u in traf:
                if u["id"] not in ids:
                    ids.add(u["id"])
                    rozpoznane.append({"id": u["id"], "nazwa": u["nazwa"], "zrodlo": f, "metoda": "slownik"})
        return rozpoznane, nierozpoznane


def json_z_tekstu(tekst: str, schemat: dict) -> dict:
    """Pierwszy obiekt albo lista JSON w odpowiedzi modelu (tryb bez wymuszonego formatu).
    Samą listę opakowujemy w jedyne pole-tablicę ze schematu (np. {"umiejetnosci": [...]})."""
    pozycje = [i for i in (tekst.find("{"), tekst.find("[")) if i >= 0]
    if not pozycje:
        raise json.JSONDecodeError("brak JSON", tekst, 0)
    obiekt, _ = json.JSONDecoder().raw_decode(tekst[min(pozycje):])
    if isinstance(obiekt, list):
        tablice = [k for k, v in schemat.get("properties", {}).items() if v.get("type") == "array"]
        if len(tablice) != 1:
            raise json.JSONDecodeError("lista zamiast obiektu", tekst, 0)
        obiekt = {tablice[0]: obiekt}
    return obiekt


class NormalizatorLLM:
    """Fallback na lokalnym modelu (Ollama). Gdy Ollama nie działa, zwraca puste wyniki zamiast się wywracać.

    Model: MODEL_NORMALIZACJA, a gdy nie ustawiony MODEL (domyślnie qwen3.5:4b, mieści się w 8 GB RAM).
    Furtka na inne modele: modele, które w Ollamie nie obsługują wymuszonego formatu (np. Bielik 11B v3.1:
    "Failed to initialize samplers"), przełączamy automatycznie na JSON w treści odpowiedzi. Bezpieczeństwo
    zostaje w kodzie: id musi być w katalogu, a cytat z CV musi naprawdę być w CV.
    """

    def __init__(self, katalog: Katalog, model: str | None = None, host: str | None = None, timeout: int = 120):
        self.katalog = katalog
        self.model = model or os.environ.get("MODEL_NORMALIZACJA") or os.environ.get("MODEL", "qwen3.5:4b")
        self.bez_formatu = False
        self.host = (host or os.environ.get("OLLAMA_HOST", "http://localhost:11434")).rstrip("/")
        self.timeout = timeout
        self.ids = [u["id"] for u in katalog.umiejetnosci]

    def _lista_katalogu(self) -> str:
        return "\n".join(f"- {u['id']}: {u['nazwa']} (np. {', '.join(u['synonimy'][:3])})" for u in self.katalog.umiejetnosci)

    def _chat(self, system: str, user: str, schemat: dict) -> dict | None:
        if self.bez_formatu:
            system += ("\nOdpowiedz WYŁĄCZNIE obiektem JSON zgodnym z tym schematem, bez komentarza:\n"
                       + json.dumps(schemat, ensure_ascii=False))
        cialo = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "stream": False,
            "think": False,  # bez "myślenia" = odpowiedź w sekundy, nie minuty
            "options": {"temperature": 0},
        }
        if not self.bez_formatu:
            cialo["format"] = schemat
        req = urllib.request.Request(
            f"{self.host}/api/chat", data=json.dumps(cialo).encode(), headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as odp:
                dane = json.loads(odp.read())
            tresc = dane["message"]["content"]
            return json_z_tekstu(tresc, schemat) if self.bez_formatu else json.loads(tresc)
        except urllib.error.HTTPError as e:
            blad = e.read().decode(errors="replace")
            if not self.bez_formatu and "sampler" in blad:
                print(f"[NormalizatorLLM] {self.model} nie obsługuje format, przechodzę na JSON w tekście", file=sys.stderr)
                self.bez_formatu = True
                return self._chat(system, user, schemat)
            print(f"[NormalizatorLLM] błąd modelu: HTTP {e.code} {blad[:200]}", file=sys.stderr)
            return None
        except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError) as e:
            print(f"[NormalizatorLLM] brak odpowiedzi modelu: {e}", file=sys.stderr)
            return None

    def przypisz_fraze(self, fraza: str) -> dict | None:
        schemat = {
            "type": "object",
            "properties": {"id": {"type": "string", "enum": self.ids + ["inne"]}},
            "required": ["id"],
        }
        system = (
            "Jesteś klasyfikatorem umiejętności wolontariuszy. Przypisz frazę do JEDNEJ pozycji z katalogu. "
            "Jeśli nic nie pasuje albo nie masz pewności, wybierz 'inne'. Nie zgaduj."
        )
        user = f"Katalog:\n{self._lista_katalogu()}\n\nFraza: {fraza}"
        wynik = self._chat(system, user, schemat)
        if not wynik or wynik.get("id") not in self.katalog.po_id:
            return None
        u = self.katalog.po_id[wynik["id"]]
        return {"id": u["id"], "nazwa": u["nazwa"], "zrodlo": fraza, "metoda": "llm"}

    def umiejetnosci_z_cv(self, cv: str, max_znakow: int = 6000) -> list[dict]:
        cv = (cv or "")[:max_znakow]
        if not cv.strip():
            return []
        schemat = {
            "type": "object",
            "properties": {
                "umiejetnosci": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"id": {"type": "string", "enum": self.ids}, "cytat": {"type": "string"}},
                        "required": ["id", "cytat"],
                    },
                }
            },
            "required": ["umiejetnosci"],
        }
        system = (
            "Wyciągasz z CV umiejętności przydatne w kryzysie. Używaj wyłącznie id z katalogu. "
            "Dla każdej umiejętności podaj dosłowny cytat z CV, który ją potwierdza. Bez cytatu = nie wpisuj."
        )
        user = f"Katalog:\n{self._lista_katalogu()}\n\nCV:\n{cv}"
        wynik = self._chat(system, user, schemat) or {}
        cv_norm = " ".join(tokeny(cv))
        potwierdzone, ids = [], set()
        for poz in wynik.get("umiejetnosci", []):
            cytat_norm = " ".join(tokeny(poz.get("cytat", "")))
            # ochrona przed halucynacją: cytat musi naprawdę być w CV
            if poz.get("id") in self.katalog.po_id and cytat_norm and cytat_norm in cv_norm and poz["id"] not in ids:
                ids.add(poz["id"])
                u = self.katalog.po_id[poz["id"]]
                potwierdzone.append({"id": u["id"], "nazwa": u["nazwa"], "zrodlo": poz["cytat"], "metoda": "llm_cv"})
        return potwierdzone


def normalizuj_profil(katalog: Katalog, tekst: str, cv: str | None, llm: NormalizatorLLM | None = None) -> dict:
    """Pełna normalizacja: słownik -> LLM dla reszty -> CV (słownik + LLM z weryfikacją cytatu)."""
    rozpoznane, nierozpoznane = katalog.rozpoznaj(tekst)
    ids = {u["id"] for u in rozpoznane}
    wciaz_nierozpoznane = []
    for f in nierozpoznane:
        u = llm.przypisz_fraze(f) if llm else None
        if u and u["id"] not in ids:
            ids.add(u["id"])
            rozpoznane.append(u)
        elif not u:
            wciaz_nierozpoznane.append(f)
    if cv:
        for u in katalog.znajdz_w_tekscie(cv):
            if u["id"] not in ids:
                ids.add(u["id"])
                rozpoznane.append({"id": u["id"], "nazwa": u["nazwa"], "zrodlo": "CV", "metoda": "slownik_cv"})
        if llm:
            for u in llm.umiejetnosci_z_cv(cv):
                if u["id"] not in ids:
                    ids.add(u["id"])
                    rozpoznane.append(u)
    for u in rozpoznane:
        u["wymaga_weryfikacji"] = katalog.po_id[u["id"]]["wymaga_weryfikacji"]
        u["zweryfikowane"] = False
    return {"umiejetnosci": rozpoznane, "nierozpoznane": wciaz_nierozpoznane}


if __name__ == "__main__":
    kat = Katalog.z_pliku()
    tekst = " ".join(sys.argv[1:]) or "kurs pomocy pierwszej, prawko, ukrainski, pirwsza pomoc, robie na drutach"
    llm = NormalizatorLLM(kat) if os.environ.get("UZYJ_LLM") == "1" else None
    print(json.dumps(normalizuj_profil(kat, tekst, None, llm), ensure_ascii=False, indent=2))
