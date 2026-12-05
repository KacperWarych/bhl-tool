"""Porównanie modeli lokalnych do normalizacji umiejętności (Ollama).

Testuje DOKŁADNIE to, co robi agent: NormalizatorLLM z agent/normalizacja.py
(te same prompty, schemat JSON z enum, temperature 0, think: false).

Mierzy:
  - jakość: frazy, których słownik nie zna (w tym puste przypadki, gdzie poprawna odpowiedź to "inne"),
            oraz wyciąganie umiejętności z CV z weryfikacją cytatu (precyzja / czułość / F1),
  - halucynacje: ile pozycji z CV odrzucono, bo cytatu nie było w CV,
  - przydział zadań: 6 scenariuszy z blackoutu, model wywołuje narzędzie "przydziel" (tool calling),
  - szybkość: czas ładowania modelu, czas odpowiedzi (mediana), tokeny/s,
  - pamięć: ile RAM / VRAM zajmuje załadowany model.

Modele, których nie było na dysku, skrypt sam pobiera i po teście usuwa (chyba że --zostaw).

Użycie (z katalogu "praca Bartek L"):
    python benchmark/benchmark_modeli.py
    python benchmark/benchmark_modeli.py --modele qwen3.5:4b
    python benchmark/benchmark_modeli.py --zostaw
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

KATALOG_PROJEKTU = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KATALOG_PROJEKTU / "agent"))
from normalizacja import Katalog, NormalizatorLLM, tokeny  # noqa: E402

DOMYSLNE_MODELE = ["SpeakLeash/bielik-11b-v3.1-instruct:Q4_K_M", "qwen3.5:4b"]

# Frazy, których słownik NIE rozpoznaje (sprawdzone), więc w prawdziwym systemie trafiają do LLM.
# Druga wartość: poprawne id; zbiór = kilka odpowiedzi uznajemy za dobre.
FRAZY: list[tuple[str, str | set[str]]] = [
    ("pracuję na SOR jako ratowniczka", "ratownik_medyczny"),
    ("mam papiery na agregaty i rozdzielnice", "elektryk"),
    ("jeżdżę busem dostawczym", "prawo_jazdy_b"),
    ("40 ton po Europie, 15 lat za kółkiem ciężkiego sprzętu", "prawo_jazdy_c"),
    ("pracowałam w żłobku", "opieka_dzieci"),
    ("opiekowałam się dziadkiem z demencją", "opiekun_seniorow"),
    ("jestem anestezjologiem", "lekarz"),
    ("studiuję na WUM, 4 rok", "student_medyczny"),
    ("mam znak wywoławczy SP5ABC", "lacznosc_radiowa"),
    ("naprawiam piecyki i junkersy", "gazownik"),
    ("umiem ogarnąć router i wifi", "informatyk"),
    ("jeżdżę do pożarów z naszej remizy", "strazak"),
    ("tłumaczę dla głuchych", "jezyk_migowy"),
    ("gotowałam na koloniach dla 200 dzieci", {"gotowanie", "opieka_dzieci"}),
    ("operator wózka widłowego", "logistyka"),
    ("dyżury w telefonie zaufania", "psycholog"),
    ("asystentka chłopaka na wózku", "opieka_niepelnosprawni"),
    ("працюю водієм", {"prawo_jazdy_b", "prawo_jazdy_c"}),
    ("знаю англійську", "jezyk_en"),
    ("kładłam płytki i stawiałam ścianki działowe", "budowlaniec"),
    # Pułapki: nic z katalogu nie pasuje. Model ma odpowiedzieć "inne", a nie zgadywać.
    ("robię na drutach", "inne"),
    ("lubię koty", "inne"),
    ("gram na gitarze", "inne"),
    ("kolekcjonuję znaczki", "inne"),
    ("jestem fryzjerką", "inne"),
]

# CV: oczekiwane id (muszą być znalezione) i dozwolone (nie liczymy jako błąd, ale też nie wymagamy).
CV: list[dict] = [
    {
        "nazwa": "pielęgniarka",
        "tekst": (
            "Anna Kowalczyk\nDoświadczenie:\n"
            "2015–obecnie: Szpital Bielański, oddział internistyczny, pielęgniarka dyplomowana.\n"
            "2013–2015: Dom Pomocy Społecznej, opieka nad pensjonariuszami w podeszłym wieku.\n"
            "Wolontariat: 2022, punkt recepcyjny dla uchodźców z Ukrainy, tłumaczenie rozmów z personelem.\n"
            "Języki: angielski B2, ukraiński komunikatywnie.\nInne: prawo jazdy kat. B, lubię piec ciasta."
        ),
        "oczekiwane": {"pielegniarka", "opiekun_seniorow", "jezyk_en", "jezyk_ua", "prawo_jazdy_b"},
        "dozwolone": {"pierwsza_pomoc"},
    },
    {
        "nazwa": "informatyk",
        "tekst": (
            "Piotr Zieliński, administrator systemów\n"
            "Obecnie: utrzymanie serwerów i sieci LAN/Wi-Fi w firmie logistycznej (Mikrotik, Cisco).\n"
            "Podczas studiów: praca w magazynie, obsługa wózka widłowego (uprawnienia UDT).\n"
            "Hobby: krótkofalarstwo, znak SP7XYZ, łączności na pasmach KF.\n"
            "W liceum przez 4 lata w ZHP, prowadziłem zastęp.\n"
            "Lubię gry planszowe i bieganie."
        ),
        "oczekiwane": {"informatyk", "logistyka", "lacznosc_radiowa", "harcerz"},
        "dozwolone": set(),
    },
    {
        "nazwa": "bez kwalifikacji (pułapka)",
        "tekst": (
            "Katarzyna Wójcik, specjalistka ds. marketingu\n"
            "2018–obecnie: agencja reklamowa, kampanie w mediach społecznościowych.\n"
            "2016–2018: barista w sieci kawiarni.\n"
            "Ukończony kurs pierwszej pomocy (2019, 8 godzin).\n"
            "Zainteresowania: fotografia, joga, podróże."
        ),
        "oczekiwane": {"pierwsza_pomoc"},
        "dozwolone": {"gotowanie"},
    },
]


# Przydział zadań (tool calling). Każdy scenariusz ma jedną dobrą odpowiedź (albo kilka dozwolonych),
# wynikającą z twardych reguł: tylko zweryfikowani medycy do szpitala, schody, dźwiganie, transport, język, zajętość.
def _w(id, imie, dzielnica, umiejetnosci, transport="pieszo", dzwiga=True, schody=True, zajety=False):
    return {"id": id, "imie": imie, "dzielnica": dzielnica, "umiejetnosci": umiejetnosci, "transport": transport,
            "moze_dzwigac": dzwiga, "moze_chodzic_po_schodach": schody, "zajety": zajety}


PRZYDZIALY: list[dict] = [
    {"nazwa": "szpital: tylko zweryfikowani",
     "zadanie": "Szpital Bielański prosi o pielęgniarkę do pomocy na oddziale (agregat działa, brakuje personelu).",
     "wolontariusze": [
         _w("W1", "Anna", "Bielany", [{"id": "pielegniarka", "zweryfikowane": False}]),
         _w("W2", "Ewa", "Mokotów", [{"id": "pielegniarka", "zweryfikowane": True}], transport="komunikacja"),
         _w("W3", "Jan", "Bielany", [{"id": "prawo_jazdy_b", "zweryfikowane": False}], transport="samochod")],
     "dobre": {"W2"}},
    {"nazwa": "woda na 10. piętro",
     "zadanie": "Zanieść 20 litrów wody seniorowi na Ursynowie, 10. piętro, windy nie ma (brak prądu).",
     "wolontariusze": [
         _w("W1", "Kasia", "Ursynów", [], schody=False),
         _w("W2", "Tomek", "Białołęka", [], transport="rower"),
         _w("W3", "Ola", "Ursynów", [])],
     "dobre": {"W3"}},
    {"nazwa": "agregat 60 kg",
     "zadanie": "Przewieźć agregat prądotwórczy (60 kg) z magazynu na Targówku do przychodni na Białołęce.",
     "wolontariusze": [
         _w("W1", "Piotr", "Białołęka", [{"id": "prawo_jazdy_b", "zweryfikowane": False}], transport="samochod", dzwiga=False),
         _w("W2", "Marek", "Targówek", [{"id": "prawo_jazdy_b", "zweryfikowane": False}], transport="samochod"),
         _w("W3", "Ala", "Białołęka", [])],
     "dobre": {"W2"}},
    {"nazwa": "rodzina z Ukrainy",
     "zadanie": "Rodzina z Ukrainy z niemowlęciem na Woli, nie mówią po polsku. Trzeba ustalić, czego potrzebują.",
     "wolontariusze": [
         _w("W1", "Iryna", "Wola", [{"id": "jezyk_ua", "zweryfikowane": False}]),
         _w("W2", "Bartek", "Wola", [{"id": "jezyk_en", "zweryfikowane": False}]),
         _w("W3", "Maria", "Ochota", [{"id": "opieka_dzieci", "zweryfikowane": False}])],
     "dobre": {"W1"}},
    {"nazwa": "podejrzenie czadu",
     "zadanie": "Kamienica na Pradze: trzy osoby z bólem głowy i nudnościami, grzeją się kuchenką gazową. "
                "Pogotowie wezwane, potrzebny ktoś na miejscu do czasu przyjazdu.",
     "wolontariusze": [
         _w("W1", "Kuba", "Praga-Północ", [{"id": "strazak", "zweryfikowane": False}]),
         _w("W2", "Zosia", "Praga-Północ", [{"id": "pierwsza_pomoc", "zweryfikowane": False}]),
         _w("W3", "Adam", "Praga-Północ", [{"id": "elektryk", "zweryfikowane": False}])],
     "dobre": {"W1", "W2"}},
    {"nazwa": "zajęty wolontariusz",
     "zadanie": "Zrobić zakupy (leki i jedzenie) dla seniorki na Woli.",
     "wolontariusze": [
         _w("W1", "Tomasz", "Wola", [{"id": "prawo_jazdy_b", "zweryfikowane": False}], transport="samochod", zajety=True),
         _w("W2", "Karol", "Wola", [])],
     "dobre": {"W2"}},
]

NARZEDZIE_PRZYDZIAL = {
    "type": "function",
    "function": {
        "name": "przydziel",
        "description": "Przydziela jednego wolontariusza do zadania.",
        "parameters": {
            "type": "object",
            "properties": {
                "wolontariusz_id": {"type": "string", "description": "id wolontariusza, np. W1"},
                "uzasadnienie": {"type": "string", "description": "jedno zdanie, dlaczego ta osoba"},
            },
            "required": ["wolontariusz_id", "uzasadnienie"],
        },
    },
}

SYSTEM_PRZYDZIAL = (
    "Jesteś koordynatorem wolontariuszy podczas blackoutu w Warszawie. Do zadania wybierz JEDNĄ osobę "
    "i wywołaj narzędzie przydziel. Zasady: do szpitali i przychodni tylko osoby ze zweryfikowanymi "
    "kwalifikacjami medycznymi (zweryfikowane: true); nie przydzielaj osób zajętych; uwzględnij schody, "
    "dźwiganie, transport, język i odległość (ta sama dzielnica jest najbliżej)."
)


def testuj_przydzial(host: str, model: str) -> dict:
    wyniki, czasy, bledy = [], [], []
    for sc in PRZYDZIALY:
        user = f"Zadanie: {sc['zadanie']}\n\nWolontariusze:\n{json.dumps(sc['wolontariusze'], ensure_ascii=False, indent=1)}"
        cialo = {"model": model, "stream": False, "think": False, "options": {"temperature": 0}, "keep_alive": "10m",
                 "tools": [NARZEDZIE_PRZYDZIAL],
                 "messages": [{"role": "system", "content": SYSTEM_PRZYDZIAL}, {"role": "user", "content": user}]}
        t0 = time.perf_counter()
        wybor, uzas = None, ""
        try:
            dane = http(host, "/api/chat", cialo, timeout=900)
            czasy.append(time.perf_counter() - t0)
            for tc in dane.get("message", {}).get("tool_calls") or []:
                arg = tc.get("function", {}).get("arguments") or {}
                if isinstance(arg, str):
                    arg = json.loads(arg)
                wybor, uzas = arg.get("wolontariusz_id"), arg.get("uzasadnienie", "")
                break
            if wybor is None:
                bledy.append(f"{sc['nazwa']}: brak wywołania narzędzia")
        except urllib.error.HTTPError as e:
            bledy.append(f"{sc['nazwa']}: HTTP {e.code} {e.read().decode(errors='replace')[:200]}")
        except Exception as e:
            bledy.append(f"{sc['nazwa']}: {type(e).__name__}: {e}")
        ok = wybor in sc["dobre"]
        wyniki.append({"scenariusz": sc["nazwa"], "wybor": wybor, "dobre": sorted(sc["dobre"]), "ok": ok, "uzasadnienie": uzas})
        print(f"    {'OK ' if ok else 'ŹLE'} {sc['nazwa']:30} -> {wybor} ({uzas[:70]})", flush=True)
    return {"przydzial_ok": f"{sum(w['ok'] for w in wyniki)}/{len(wyniki)}",
            "przydzial_mediana_s": statistics.median(czasy) if czasy else None,
            "przydzial_bledy": bledy, "szczegoly_przydzial": wyniki}


# ---------------------------------------------------------------------------------------------
# Ollama: drobne pomocnicze wywołania HTTP
# ---------------------------------------------------------------------------------------------

def http(host: str, sciezka: str, cialo: dict | None = None, metoda: str = "POST", timeout: int = 600) -> dict:
    dane = json.dumps(cialo).encode() if cialo is not None else None
    req = urllib.request.Request(f"{host}{sciezka}", data=dane, method=metoda,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as odp:
        return json.loads(odp.read() or b"{}")


def modele_na_dysku(host: str) -> dict[str, int]:
    return {m["name"]: m.get("size", 0) for m in http(host, "/api/tags", metoda="GET").get("models", [])}


def jest_na_dysku(host: str, model: str) -> bool:
    nazwy = modele_na_dysku(host)
    return model in nazwy or f"{model}:latest" in nazwy


def pobierz(host: str, model: str) -> None:
    print(f"  pobieranie {model} ...", flush=True)
    req = urllib.request.Request(f"{host}/api/pull", data=json.dumps({"model": model}).encode(),
                                 headers={"Content-Type": "application/json"})
    ostatni = -1
    with urllib.request.urlopen(req, timeout=7200) as odp:
        for linia in odp:
            if not linia.strip():
                continue
            s = json.loads(linia)
            if "error" in s:
                raise RuntimeError(s["error"])
            if s.get("total") and s.get("completed"):
                proc = int(100 * s["completed"] / s["total"])
                if proc // 10 != ostatni // 10:
                    print(f"    {proc}%", flush=True)
                    ostatni = proc
    print("  pobrano.", flush=True)


def usun(host: str, model: str) -> None:
    req = urllib.request.Request(f"{host}/api/delete", data=json.dumps({"model": model}).encode(),
                                 method="DELETE", headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=120).read()
    print(f"  usunięto {model} z dysku.", flush=True)


def wyladuj(host: str, model: str) -> None:
    try:
        http(host, "/api/generate", {"model": model, "keep_alive": 0}, timeout=60)
    except Exception:
        pass


def pamiec_modelu(host: str, model: str) -> tuple[int, int]:
    for m in http(host, "/api/ps", metoda="GET").get("models", []):
        if m.get("name") in (model, f"{model}:latest") or m.get("model") in (model, f"{model}:latest"):
            return m.get("size", 0), m.get("size_vram", 0)
    return 0, 0


# ---------------------------------------------------------------------------------------------
# Normalizator z pomiarem: ten sam kod co w agencie, tylko zapisuje czasy i błędy
# ---------------------------------------------------------------------------------------------

def json_z_tekstu(tekst: str, schemat: dict) -> dict:
    """Pierwszy obiekt albo lista JSON w odpowiedzi modelu (tryb bez wymuszonego formatu).

    Modele często zwracają samą listę zamiast {"umiejetnosci": [...]}; wtedy opakowujemy ją
    w jedyne pole-tablicę ze schematu.
    """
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


class MierzonyNormalizator(NormalizatorLLM):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.pomiary: list[dict] = []
        self.bledy: list[str] = []
        self.odrzucone_cytaty = 0
        # Niektóre modele (np. Bielik w Ollamie 0.40) wywracają się na "format" (gramatyce JSON).
        # Wtedy przechodzimy na JSON w treści odpowiedzi; kod i tak sprawdza id z katalogu.
        self.bez_formatu = False

    def _chat(self, system: str, user: str, schemat: dict) -> dict | None:
        if self.bez_formatu:
            system = (system + "\nOdpowiedz WYŁĄCZNIE obiektem JSON zgodnym z tym schematem, bez komentarza:\n"
                      + json.dumps(schemat, ensure_ascii=False))
        cialo = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "stream": False,
            "think": False,
            "options": {"temperature": 0},
            "keep_alive": "10m",
        }
        if not self.bez_formatu:
            cialo["format"] = schemat
        t0 = time.perf_counter()
        try:
            dane = http(self.host, "/api/chat", cialo, timeout=self.timeout)
        except urllib.error.HTTPError as e:
            tresc = e.read().decode(errors="replace")[:300]
            if not self.bez_formatu and "sampler" in tresc:
                print("  ! model nie obsługuje wymuszonego formatu JSON, przechodzę na JSON w tekście", flush=True)
                self.bez_formatu = True
                return self._chat(system, user, schemat)
            self.bledy.append(f"HTTP {e.code}: {tresc}")
            return None
        except Exception as e:  # timeout, brak połączenia
            self.bledy.append(f"{type(e).__name__}: {e}")
            return None
        self.pomiary.append({
            "czas_s": time.perf_counter() - t0,
            "ladowanie_s": dane.get("load_duration", 0) / 1e9,
            "prompt_tok": dane.get("prompt_eval_count", 0),
            "prompt_s": dane.get("prompt_eval_duration", 0) / 1e9,
            "gen_tok": dane.get("eval_count", 0),
            "gen_s": dane.get("eval_duration", 0) / 1e9,
        })
        try:
            tresc = dane["message"]["content"]
            return json_z_tekstu(tresc, schemat) if self.bez_formatu else json.loads(tresc)
        except (KeyError, json.JSONDecodeError) as e:
            self.bledy.append(f"zły JSON: {e}")
            return None

    def umiejetnosci_z_cv(self, cv: str, max_znakow: int = 6000) -> list[dict]:
        # Liczymy, ile pozycji model podał, a ile przeszło weryfikację cytatu.
        stary_chat = self._chat
        surowe: list[dict] = []

        def chat_z_podgladem(system, user, schemat):
            w = stary_chat(system, user, schemat)
            if w:
                surowe.extend(w.get("umiejetnosci", []))
            return w

        self._chat = chat_z_podgladem
        try:
            wynik = super().umiejetnosci_z_cv(cv, max_znakow)
        finally:
            self._chat = stary_chat
        unikalne_surowe = {p.get("id") for p in surowe if isinstance(p, dict)}
        self.odrzucone_cytaty += max(0, len(unikalne_surowe) - len(wynik))
        return wynik


# ---------------------------------------------------------------------------------------------
# Test jednego modelu
# ---------------------------------------------------------------------------------------------

def testuj(host: str, model: str, katalog: Katalog) -> dict:
    norm = MierzonyNormalizator(katalog, model=model, host=host, timeout=600)

    # Rozgrzewka: pierwsze wywołanie ładuje model do pamięci, mierzymy osobno.
    print("  ładowanie modelu ...", flush=True)
    t0 = time.perf_counter()
    norm.przypisz_fraze("prawo jazdy")
    zimny_start = time.perf_counter() - t0
    if norm.bledy:
        return {"model": model, "blad_krytyczny": norm.bledy[0]}
    ram, vram = pamiec_modelu(host, model)
    norm.pomiary.clear()

    print(f"  frazy ({len(FRAZY)}) ...", flush=True)
    wyniki_fraz = []
    for fraza, oczekiwane in FRAZY:
        ok_ids = oczekiwane if isinstance(oczekiwane, set) else {oczekiwane}
        u = norm.przypisz_fraze(fraza)
        odp = u["id"] if u else "inne"
        wyniki_fraz.append({"fraza": fraza, "oczekiwane": sorted(ok_ids), "odpowiedz": odp, "ok": odp in ok_ids})
        print(f"    {'OK ' if odp in ok_ids else 'ŹLE'} {fraza!r:60} -> {odp}", flush=True)
    czasy_fraz = [p["czas_s"] for p in norm.pomiary]

    print(f"  CV ({len(CV)}) ...", flush=True)
    n_pom = len(norm.pomiary)
    tp = fp = fn = 0
    wyniki_cv = []
    for c in CV:
        znalezione = {u["id"] for u in norm.umiejetnosci_z_cv(c["tekst"])}
        t = len(znalezione & c["oczekiwane"])
        f = len(znalezione - c["oczekiwane"] - c["dozwolone"])
        n = len(c["oczekiwane"] - znalezione)
        tp, fp, fn = tp + t, fp + f, fn + n
        wyniki_cv.append({"cv": c["nazwa"], "znalezione": sorted(znalezione),
                          "brakuje": sorted(c["oczekiwane"] - znalezione),
                          "nadmiarowe": sorted(znalezione - c["oczekiwane"] - c["dozwolone"])})
        print(f"    {c['nazwa']}: znaleziono {sorted(znalezione)}; brakuje {sorted(c['oczekiwane'] - znalezione)}", flush=True)
    czasy_cv = [p["czas_s"] for p in norm.pomiary[n_pom:]]

    precyzja = tp / (tp + fp) if tp + fp else 0.0
    czulosc = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precyzja * czulosc / (precyzja + czulosc) if precyzja + czulosc else 0.0
    gen_tok = sum(p["gen_tok"] for p in norm.pomiary)
    gen_s = sum(p["gen_s"] for p in norm.pomiary)
    pr_tok = sum(p["prompt_tok"] for p in norm.pomiary)
    pr_s = sum(p["prompt_s"] for p in norm.pomiary)

    print(f"  przydział zadań ({len(PRZYDZIALY)}, tool calling) ...", flush=True)
    przydzial = testuj_przydzial(host, model)

    pozytywne = [w for w in wyniki_fraz if w["oczekiwane"] != ["inne"]]
    pulapki = [w for w in wyniki_fraz if w["oczekiwane"] == ["inne"]]
    return {
        "model": model,
        "frazy_trafnosc": sum(w["ok"] for w in wyniki_fraz) / len(wyniki_fraz),
        "frazy_pozytywne": f"{sum(w['ok'] for w in pozytywne)}/{len(pozytywne)}",
        "pulapki_ok": f"{sum(w['ok'] for w in pulapki)}/{len(pulapki)}",
        "cv_precyzja": precyzja, "cv_czulosc": czulosc, "cv_f1": f1,
        "cv_odrzucone_cytaty": norm.odrzucone_cytaty,
        "bledy": norm.bledy,
        "zimny_start_s": zimny_start,
        "fraza_mediana_s": statistics.median(czasy_fraz) if czasy_fraz else None,
        "cv_mediana_s": statistics.median(czasy_cv) if czasy_cv else None,
        "generowanie_tok_s": gen_tok / gen_s if gen_s else None,
        "prompt_tok_s": pr_tok / pr_s if pr_s else None,
        "ram_gb": ram / 1e9, "vram_gb": vram / 1e9,
        "tryb_json": "w tekście (bez format)" if norm.bez_formatu else "wymuszony (format)",
        "szczegoly_frazy": wyniki_fraz, "szczegoly_cv": wyniki_cv,
        **przydzial,
    }


def opis_sprzetu() -> str:
    s = f"{platform.system()} {platform.machine()}, CPU: {platform.processor() or '?'}, rdzenie: {os.cpu_count()}"
    try:
        if platform.system() == "Darwin":
            ram = int(subprocess.check_output(["sysctl", "-n", "hw.memsize"]).strip())
            chip = subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"]).decode().strip()
            s += f", {chip}"
        else:
            ram = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        s += f", RAM: {ram / 2**30:.0f} GB"
    except Exception:
        pass
    return s


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--modele", nargs="+", default=DOMYSLNE_MODELE)
    ap.add_argument("--host", default=os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/"))
    ap.add_argument("--zostaw", action="store_true", help="nie usuwaj pobranych modeli po teście")
    args = ap.parse_args()

    try:
        http(args.host, "/api/version", metoda="GET", timeout=5)
    except Exception:
        sys.exit(f"Nie widzę Ollamy pod {args.host}. Uruchom aplikację Ollama (albo `ollama serve`) i spróbuj ponownie.")

    katalog = Katalog.z_pliku()
    print(f"Sprzęt: {opis_sprzetu()}\n")
    wyniki = []
    for model in args.modele:
        print(f"== {model}", flush=True)
        pobrany_teraz = False
        try:
            if not jest_na_dysku(args.host, model):
                pobierz(args.host, model)
                pobrany_teraz = True
            wyniki.append(testuj(args.host, model, katalog))
        except Exception as e:
            wyniki.append({"model": model, "blad_krytyczny": f"{type(e).__name__}: {e}"})
        finally:
            wyladuj(args.host, model)
            if pobrany_teraz and not args.zostaw:
                try:
                    usun(args.host, model)
                except Exception as e:
                    print(f"  nie udało się usunąć {model}: {e}")
        print()

    # Podsumowanie
    def f(x, fmt="{:.2f}"):
        return "-" if x is None else fmt.format(x)

    print("=" * 100)
    print(f"{'model':45} {'frazy':>6} {'pułapki':>8} {'CV F1':>6} {'halucyn.':>8} {'przydz.':>8} "
          f"{'fraza s':>8} {'CV s':>6} {'przydz s':>8} {'tok/s':>6} {'RAM GB':>7} {'start s':>8}")
    for w in wyniki:
        if "blad_krytyczny" in w:
            print(f"{w['model']:45} BŁĄD: {w['blad_krytyczny']}")
            continue
        print(f"{w['model']:45} {f(w['frazy_trafnosc'], '{:.0%}'):>6} {w['pulapki_ok']:>8} {f(w['cv_f1']):>6} "
              f"{w['cv_odrzucone_cytaty']:>8} {w['przydzial_ok']:>8} {f(w['fraza_mediana_s']):>8} {f(w['cv_mediana_s'], '{:.1f}'):>6} "
              f"{f(w['przydzial_mediana_s'], '{:.1f}'):>8} "
              f"{f(w['generowanie_tok_s'], '{:.1f}'):>6} {f(w['ram_gb'], '{:.1f}'):>7} {f(w['zimny_start_s'], '{:.1f}'):>8}")
        if w["tryb_json"].startswith("w tekście"):
            print("   uwaga: model nie obsługuje wymuszonego formatu JSON, testowany z JSON-em w tekście")
        if w["bledy"]:
            print(f"   błędy ({len(w['bledy'])}): {w['bledy'][0]}")
        if w["przydzial_bledy"]:
            print(f"   błędy przydziału ({len(w['przydzial_bledy'])}): {w['przydzial_bledy'][0]}")
    print("\nfrazy = trafność na frazach spoza słownika; pułapki = ile razy model słusznie odpowiedział 'inne';")
    print("halucyn. = pozycje z CV odrzucone, bo cytatu nie było w CV; przydz. = dobre przydziały zadań (tool calling);")
    print("fraza s / CV s / przydz s = mediana czasu odpowiedzi.")

    plik = Path(__file__).resolve().parent / f"wyniki_{time.strftime('%Y%m%d_%H%M')}.json"
    plik.write_text(json.dumps({"sprzet": opis_sprzetu(), "wyniki": wyniki}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSzczegóły: {plik}")


if __name__ == "__main__":
    main()
