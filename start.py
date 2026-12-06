#!/usr/bin/env python3
"""Pokaz panelu koordynatora jednym poleceniem: python3 start.py

Tworzy bazę pokazową z fikcyjnymi danymi (data/pokaz.sqlite), uruchamia panel
na http://127.0.0.1:8765/ i otwiera przeglądarkę. Tylko biblioteka standardowa
Pythona 3.9+, bez instalowania czegokolwiek i bez internetu.

  python3 start.py              # pokaz (baza tworzona od nowa przy każdym starcie)
  python3 start.py --zostaw     # nie kasuj bazy, kontynuuj poprzedni pokaz
  python3 start.py --telefony   # przyjmuj też zapisy z apki Lilit (port 8000 w sieci lokalnej)
  python3 start.py --bez-przegladarki --port 9000

Lokalny model (Ollama + qwen3.5:4b) jest domyślnie włączony. Raz: ollama pull qwen3.5:4b.
Bez Ollamy panel rusza awaryjnie na regułach i mówi, co doinstalować. --bez-modelu wyłącza AI.
"""
from __future__ import annotations

import argparse
import os
import socket
import sqlite3
import sys
import traceback
import threading
import webbrowser
from datetime import datetime, timedelta

if sys.version_info < (3, 9):
    sys.exit("Potrzebny Python 3.9 lub nowszy (python3 --version).")

KATALOG = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, KATALOG)

from coordinator.cli import FIXTURE, seed_demo  # noqa: E402
from coordinator.service import Coordinator, CoordinatorError, init_point  # noqa: E402
from coordinator.pulpit import stan_modelu  # noqa: E402
from coordinator.web import serve  # noqa: E402

BAZA = os.path.join(KATALOG, "data", "pokaz.sqlite")
OBSLUGA = "demo-staff"

# Fikcyjne osoby z rejestru potrzeb. Rejestr żyje tylko na laptopie koordynatora.
POTRZEBUJACY = [
    # (imię, adres, kategoria, zdrowie, wiek, piętro, sam/sama, godzin od ostatniej wizyty)
    ("Halina (synthetic)", "Brzozowa 7/C, flat 41", "welfare_check", "dependent", 82, 8, True, 30),
    ("Józef (synthetic)", "Wrzosowa 12/A, flat 3", "warmth", "vulnerable", 77, 4, True, 6),
    ("Kowalski family, infant (synthetic)", "Lipowa 3, flat 12", "food", "vulnerable", 31, 2, False, 3),
    ("Irena (synthetic)", "Brzozowa 9, flat 18", "care_support", "dependent", 69, 6, False, 10),
    ("Stefan (synthetic)", "Wrzosowa 14/B, flat 27", "water", "none", 74, 9, True, 2),
]

# Zgłoszenie, które przyszło z apki Lilit (ten sam JSON, który wysyła telefon).
ZGLOSZENIE_LILIT = {
    "id": "6F1C2A3B-0000-4000-8000-00000000A001",
    "imie": "Ola", "nazwisko": "Wiśniewska (synthetic)", "telefon": "600-000-010",
    "dzielnica": "Mokotów", "transport": "rower", "max_godzin_dziennie": 6,
    "moze_dzwigac": True, "moze_chodzic_po_schodach": True,
    "umiejetnosci_wpisane": "kurs pierwszej pomocy, prawko kat. B, znam ukraiński, robię na drutach",
    "zgoda_rodo": True, "data_zapisu": "2026-12-05T16:00:00Z",
}


# Większy zestaw fikcyjnych danych, żeby pokaz wyglądał jak prawdziwy punkt.
IMIONA = ["Agnieszka", "Bartosz", "Celina", "Dawid", "Ewa", "Filip", "Grażyna", "Hubert", "Iwona", "Jakub",
          "Kinga", "Łukasz", "Magda", "Norbert", "Olga", "Paweł", "Renata", "Szymon", "Teresa", "Wojciech"]
ULICE = ["Brzozowa", "Wrzosowa", "Lipowa", "Klonowa", "Akacjowa", "Dębowa"]
PROFILE = [  # (umiejętności, zweryfikowane, dźwiga 20 kg, 10 pięter, godzin na zimnie, weryfikacja, języki)
    (["medical_nurse", "first_aid_course"], ["medical_nurse", "first_aid_course"], False, True, 3, "vouched_by_org", []),
    (["medical_paramedic", "driver"], ["medical_paramedic"], True, True, 4, "background_checked", []),
    (["driver", "osp_member"], [], True, True, 5, "id_checked", []),
    (["first_aid_course", "cyclist"], ["first_aid_course"], False, True, 3, "id_checked", []),
    (["kitchen"], [], False, False, 2, "id_checked", []),
    (["care_training", "patient_handling"], ["care_training", "patient_handling"], True, True, 3, "vouched_by_org", []),
    (["languages", "teacher"], ["teacher"], False, False, 1, "id_checked", ["uk", "en"]),
    (["runner", "radio_licensed"], ["radio_licensed"], True, True, 4, "id_checked", []),
    (["plumbing"], [], True, True, 4, "id_checked", []),
    ([], [], True, True, 4, "id_checked", []),
]
ZMIANY = [["06:00-22:00"], ["00:00-24:00"], ["08:00-20:00"], ["12:00-24:00"], ["06:00-14:00"]]
WIECEJ_POTRZEB = [
    ("Zbigniew (synthetic)", "Klonowa 4, flat 33", "welfare_check", "dependent", 88, 7, True, 20),
    ("Krystyna (synthetic)", "Akacjowa 2, flat 15", "warmth", "vulnerable", 79, 5, True, 26),
    ("Nowak family, twins 4 months (synthetic)", "Dębowa 11, flat 8", "food", "vulnerable", 29, 3, False, 5),
    ("Henryk, home oxygen (synthetic)", "Lipowa 9, flat 21", "care_support", "dependent", 71, 4, True, 2),
    ("Janina (synthetic)", "Wrzosowa 16, flat 40", "water", "vulnerable", 84, 10, True, 12),
    ("Marian (synthetic)", "Brzozowa 3, flat 2", "transport", "dependent", 66, 0, False, 8),
    ("Wiśniewski family, newborn (synthetic)", "Klonowa 8, flat 19", "food", "vulnerable", 33, 6, False, 4),
    ("Danuta (synthetic)", "Akacjowa 6, flat 27", "welfare_check", "vulnerable", 81, 9, True, 18),
    ("Leszek, wheelchair (synthetic)", "Dębowa 5, flat 30", "care_support", "dependent", 58, 8, True, 7),
    ("Barbara (synthetic)", "Lipowa 12, flat 4", "warmth", "none", 76, 1, True, 3),
    ("Tadeusz (synthetic)", "Wrzosowa 2, flat 11", "water", "vulnerable", 90, 4, False, 15),
    ("Zofia, insulin (synthetic)", "Klonowa 1, flat 25", "care_support", "dependent", 68, 5, True, 9),
    ("Mazur family, toddler (synthetic)", "Brzozowa 15, flat 6", "warmth", "vulnerable", 35, 2, False, 6),
    ("Ryszard (synthetic)", "Akacjowa 10, flat 38", "welfare_check", "none", 70, 10, True, 22),
    ("Elżbieta (synthetic)", "Dębowa 7, flat 14", "food", "vulnerable", 83, 3, True, 11),
]
WIECEJ_ZADAN = [  # (typ, za ile godzin start, czas w minutach, pola)
    ("FOOD-4", 1, 90, dict(street="Dębowa", building="11", description="infant formula and water, twins 4 months")),
    ("MED-1", 2, 120, dict(origin="Emergency pharmacy, Klonowa 20", destination="Lipowa 9 and Klonowa 1")),
    ("HEAT-2", 6, 150, dict(street="Akacjowa", building="2", stairwell="A", description="evening round: CO and candle warnings")),
    ("SEN-1", 3, 180, dict(street="Klonowa", building="4", stairwell="B", description="door-to-door, 12 seniors living alone")),
    ("SEN-4", 4, 90, dict(street="Wrzosowa", building="16", stairwell="A", description="blankets and hot-water bottles")),
    ("FOOD-2", 2, 240, dict(street="Lipowa", building="12", stairwell="A", description="hot meals to flats")),
    ("WAT-2", 1, 120, dict(site="Water tanker, Brzozowa square")),
    ("INFO-1", 0, 180, dict(origin="Aid point", destination="Notice boards, Klonowa and Akacjowa")),
    ("HEAT-1", 5, 360, dict(site="School no. 5 gym")),
    ("FOOD-1", 3, 180, dict(site="Point warehouse")),
]
ZAPISY_LILIT = [
    ("Marta", "Zielińska", "Mokotów", "samochod", "ratownik medyczny, prawo jazdy B"),
    ("Igor", "Kowalczuk", "Ochota", "pieszo", "znam ukraiński i rosyjski, opiekun osób starszych"),
    ("Natalia", "Lewandowska", "Wola", "rower", "pielęgniarka, kurs pierwszej pomocy"),
]


def wiecej_danych(c, teraz):
    """Dokłada fikcyjnych wolontariuszy, zadania, osoby i zapisy. Błędny wiersz pomija, pokaz idzie dalej."""
    import random
    los = random.Random(7)
    nowi = []
    for i, imie in enumerate(IMIONA):
        um, zw, dz, sch, zimno, wer, jez = PROFILE[i % len(PROFILE)]
        try:
            nowi.append(c.register_volunteer(
                OBSLUGA, name=f"{imie} (synthetic)", contact=f"600-100-{i:03d}", home_street=los.choice(ULICE),
                home_building=str(los.randint(1, 20)), skills=um, verified_skills=zw, can_carry_20kg=dz,
                can_climb_10_floors=sch, cold_tolerance_hours=zimno, availability=ZMIANY[i % len(ZMIANY)],
                vetting=wer, languages=jez, own_resources={"car": True, "fuel_litres": 15} if "driver" in um else None))
        except Exception as e:  # noqa: BLE001
            print(f"(pomijam wolontariusza {imie}: {e})")
    for vid in nowi + [v.id for v in c.list_volunteers() if v.id not in nowi]:
        try:
            c.record_light(vid, OBSLUGA, torch=True, charged_phone=True)
        except Exception:  # noqa: BLE001
            pass
    for vid in nowi[:14]:  # część już w punkcie, z oceną energii 1–5
        try:
            c.check_in(vid, OBSLUGA, energy=los.choice([3, 4, 4, 5, 2]))
        except Exception as e:  # noqa: BLE001
            print(f"(pomijam check-in {vid}: {e})")
    for imie, adres, kategoria, zdrowie, wiek, pietro, sam, godzin in WIECEJ_POTRZEB:
        try:
            c.register_need(OBSLUGA, name=imie, address=adres, category=kategoria, health=zdrowie, age=wiek,
                            floor=pietro, living_alone=sam,
                            last_checked_at=(teraz - timedelta(hours=godzin)).isoformat(timespec="minutes"))
        except Exception as e:  # noqa: BLE001
            print(f"(pomijam osobę {imie}: {e})")
    zadania = []
    for typ, za_ile, minuty, pola in WIECEJ_ZADAN:
        start_z = (teraz + timedelta(hours=za_ile)).replace(minute=0, second=0, microsecond=0)
        try:
            extra = {}
            zadania.append(c.create_task(OBSLUGA, typ, starts_at=start_z.isoformat(timespec="minutes"),
                                         ends_at=(start_z + timedelta(minutes=minuty)).isoformat(timespec="minutes"),
                                         **pola, **extra))
        except Exception as e:  # noqa: BLE001
            print(f"(pomijam zadanie {typ}: {e})")
    for tid in zadania[:6]:  # agent od razu proponuje kandydatów; zatwierdza człowiek
        try:
            c.propose(tid, OBSLUGA)
        except Exception as e:  # noqa: BLE001
            print(f"(pomijam propozycję {tid}: {e})")
    for i, (imie, nazwisko, dzielnica, transport, umiejetnosci) in enumerate(ZAPISY_LILIT):
        try:
            c.receive_lilit_signup({
                "id": f"6F1C2A3B-0000-4000-8000-00000000B{i:03d}", "imie": imie, "nazwisko": f"{nazwisko} (synthetic)",
                "telefon": f"600-200-{i:03d}", "dzielnica": dzielnica, "transport": transport,
                "max_godzin_dziennie": 8, "moze_dzwigac": True, "moze_chodzic_po_schodach": True,
                "umiejetnosci_wpisane": umiejetnosci, "zgoda_rodo": True, "data_zapisu": "2026-12-05T18:00:00Z"},
                reader=None)
        except Exception as e:  # noqa: BLE001
            print(f"(pomijam zapis z Lilit {imie}: {e})")


def sprawdz_ollame() -> bool:
    """Czy Ollama działa na tym komputerze i ma model. Tylko 127.0.0.1, nic z internetu."""
    import json
    import urllib.request
    nazwa = os.environ.get("BHL_OLLAMA_MODEL") or "qwen3.5:4b"
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=3) as r:
            modele = [m.get("name", "") for m in json.load(r).get("models", [])]
    except Exception:  # noqa: BLE001
        print("\n  " + "!" * 66)
        print("  UWAGA: Ollama nie odpowiada na tym komputerze, więc AI jest wyłączone.")
        print("  Panel ruszy awaryjnie na samych regułach. Żeby działał model:")
        print("    1. zainstaluj Ollamę: https://ollama.com/download")
        print(f"    2. w terminalu: ollama pull {nazwa}")
        print("    3. uruchom ponownie: python3 start.py")
        print("  " + "!" * 66)
        return False
    if not any(m == nazwa or m.startswith(nazwa + "-") for m in modele):
        print("\n  " + "!" * 66)
        print(f"  UWAGA: Ollama działa, ale nie ma modelu {nazwa}, więc AI jest wyłączone.")
        print(f"  Pobierz go raz (ok. 3,4 GB): ollama pull {nazwa}, potem uruchom ponownie.")
        print("  " + "!" * 66)
        return False
    print(f"\n  AI włączone: {nazwa} przez Ollamę na tym komputerze (bez internetu).")
    return True


def sprawdz_sqlite() -> None:
    try:
        sqlite3.connect(":memory:").execute("SELECT json_extract('{\"a\":1}', '$.a')").fetchone()
    except sqlite3.OperationalError:
        sys.exit(f"Ten Python ma za stary SQLite ({sqlite3.sqlite_version}, brak funkcji JSON). "
                 "Zainstaluj Pythona 3.9+ z python.org i uruchom ponownie.")


def wolny_port(od: int) -> int:
    """Pierwszy wolny port od `od` (np. gdy poprzedni pokaz dalej działa w innym oknie)."""
    for port in range(od, od + 30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    sys.exit(f"Porty {od}–{od + 29} są zajęte. Zamknij inne okna z pokazem i spróbuj ponownie.")


def przygotuj_baze(zostaw: bool) -> None:
    global BAZA
    os.makedirs(os.path.dirname(BAZA), exist_ok=True)
    if os.path.exists(BAZA) and zostaw:
        print(f"Keeping the existing database: {BAZA}")
        return
    try:
        for koncowka in ("", "-wal", "-shm", "-journal"):
            if os.path.exists(BAZA + koncowka):
                os.remove(BAZA + koncowka)
    except OSError:
        # Windows nie usunie pliku, którego używa poprzedni, wciąż otwarty pokaz.
        BAZA = BAZA.replace(".sqlite", f"-{datetime.now():%H%M%S}.sqlite")
    init_point(BAZA, "PA", "Brzozowa aid point (demo)")
    c = Coordinator.open(BAZA)
    try:
        seed_demo(c, FIXTURE)
        teraz = datetime.now()
        for v in c.list_volunteers():  # latarki: zadania po zmroku mają wtedy kandydatów
            c.record_light(v.id, OBSLUGA, torch=True, charged_phone=True)
        for imie, adres, kategoria, zdrowie, wiek, pietro, sam, godzin in POTRZEBUJACY:
            c.register_need(OBSLUGA, name=imie, address=adres, category=kategoria, health=zdrowie,
                            age=wiek, floor=pietro, living_alone=sam,
                            last_checked_at=(teraz - timedelta(hours=godzin)).isoformat(timespec="minutes"))
        wiecej_danych(c, teraz)
        c.check_needs()  # osoba bez wizyty od ponad 24 h trafia do pilnych
        procedury = os.path.join(KATALOG, "fixtures", "procedures")
        for plik in sorted(os.listdir(procedury)):  # procedury do wyszukiwania z cytatem
            if plik.endswith(".md"):
                c.ingest_procedures(OBSLUGA, plik[:-3], os.path.join(procedury, plik))
        try:
            # Bez modelu w tle: pokaz ma działać na każdym komputerze.
            c.receive_lilit_signup(ZGLOSZENIE_LILIT, reader=None)
        except CoordinatorError as e:
            print(f"(skipping the sample Lilit sign-up: {e})")
    finally:
        c.conn.close()
    print(f"Demo database ready: {BAZA} (all data is synthetic)")


def main() -> int:
    p = argparse.ArgumentParser(description="Pokaz panelu koordynatora Lilit (offline).")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--zostaw", action="store_true", help="nie twórz bazy od nowa")
    p.add_argument("--telefony", action="store_true", help="przyjmuj zapisy z apki Lilit na porcie 8000")
    p.add_argument("--bez-przegladarki", action="store_true")
    p.add_argument("--bez-modelu", action="store_true",
                   help="wyłącz lokalny model (domyślnie włączony: Ollama + qwen3.5:4b na tym komputerze)")
    p.add_argument("--model", action="store_true", help=argparse.SUPPRESS)  # zgodność: model jest domyślny
    a = p.parse_args()

    sprawdz_sqlite()
    przygotuj_baze(a.zostaw)
    port = wolny_port(a.port)
    adres = f"http://127.0.0.1:{port}/"
    os.environ.setdefault("BHL_LLM", "on")  # AI domyślnie: ranking, umiejętności z Lilit, agent wybiera narzędzia
    if a.bez_modelu:
        os.environ["BHL_LLM"] = "off"
    model = os.environ.get("BHL_LLM", "off").lower() == "on"
    if model and not sprawdz_ollame():
        os.environ["BHL_LLM"] = "off"  # bez czekania na model przy każdej propozycji
        model = False
    print()
    print(f"  Coordinator panel: {adres}")
    print(f"  Language model: {stan_modelu()['opis'] if model else 'OFF (fallback: rules only). Install Ollama + qwen3.5:4b and restart'}")
    print("  Keep this window open while you use the panel. Stop: Ctrl+C")
    print()
    if not a.bez_przegladarki:
        threading.Timer(1.5, lambda: webbrowser.open(adres)).start()
    try:
        serve(BAZA, "127.0.0.1", port, phone_api=a.telefony, skill_model=model)
    except CoordinatorError as e:
        print(f"Error: {e}")
        return 1
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        print("\nSomething went wrong (details above). Take a screenshot of this window and send it to the team.")
        sys.exit(1)
