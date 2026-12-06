#!/usr/bin/env python3
"""Pokaz panelu koordynatora jednym poleceniem: python3 start.py

Tworzy bazę pokazową z fikcyjnymi danymi (data/pokaz.sqlite), uruchamia panel
na http://127.0.0.1:8765/ i otwiera przeglądarkę. Tylko biblioteka standardowa
Pythona 3.9+, bez instalowania czegokolwiek i bez internetu.

  python3 start.py              # pokaz (baza tworzona od nowa przy każdym starcie)
  python3 start.py --zostaw     # nie kasuj bazy, kontynuuj poprzedni pokaz
  python3 start.py --telefony   # przyjmuj też zapisy z apki Lilit (port 8000 w sieci lokalnej)
  python3 start.py --bez-przegladarki --port 9000

Model językowy jest opcjonalny. Bez niego działają reguły. Z nim:
  ollama pull qwen3.5:4b && BHL_LLM=on python3 start.py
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
    a = p.parse_args()

    sprawdz_sqlite()
    przygotuj_baze(a.zostaw)
    port = wolny_port(a.port)
    adres = f"http://127.0.0.1:{port}/"
    model = os.environ.get("BHL_LLM", "off").lower() == "on"
    print()
    print(f"  Coordinator panel: {adres}")
    print(f"  Language model: {stan_modelu()['opis'] if model else 'off, rules only (BHL_LLM=on enables Qwen via Ollama)'}")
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
