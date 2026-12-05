"""Mały serwer rejestru wolontariuszy. Apka na iPhone'a wysyła tu profile.

Uruchomienie (w tej samej sieci Wi-Fi / hotspocie co telefon):
    pip install -r requirements.txt
    uvicorn serwer:app --host 0.0.0.0 --port 8000

Endpointy:
    POST /wolontariusze        zapis profilu z apki
    GET  /wolontariusze        lista (dla agenta / panelu)
    GET  /wolontariusze/{id}
    POST /checkin              {"qr": "<treść kodu QR>"} albo {"id": "..."}; oznacza osobę jako obecną
    GET  /obecni               kto faktycznie przyszedł do punktu
    GET  /katalog              słownik umiejętności

Normalizacja przez LLM działa w tle, więc telefon dostaje odpowiedź od razu.
Wyłączenie LLM (np. gdy brak Ollamy): UZYJ_LLM=0
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone

from fastapi import BackgroundTasks, FastAPI, HTTPException
from pydantic import BaseModel

from normalizacja import Katalog, NormalizatorLLM, normalizuj_profil

DB = os.environ.get("WOLONTARIUSZE_DB", "wolontariusze.db")
katalog = Katalog.z_pliku()
llm = NormalizatorLLM(katalog) if os.environ.get("UZYJ_LLM", "1") == "1" else None
app = FastAPI(title="Rejestr wolontariuszy")


def db() -> sqlite3.Connection:
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    con.execute(
        """CREATE TABLE IF NOT EXISTS wolontariusze (
            id TEXT PRIMARY KEY,
            imie TEXT, nazwisko TEXT, telefon TEXT, dzielnica TEXT, transport TEXT,
            max_godzin INTEGER, moze_dzwigac INTEGER, moze_po_schodach INTEGER,
            umiejetnosci TEXT,            -- JSON: [{id, nazwa, zrodlo, metoda, wymaga_weryfikacji, zweryfikowane}]
            nierozpoznane TEXT,           -- JSON: frazy, których nie udało się przypisać
            umiejetnosci_wpisane TEXT, linkedin TEXT, cv_tekst TEXT,
            status_normalizacji TEXT,     -- 'oczekuje' | 'gotowe'
            data_zapisu TEXT,
            obecny INTEGER DEFAULT 0, checkin_at TEXT
        )"""
    )
    return con


def teraz() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class UmiejetnoscZApki(BaseModel):
    id: str
    nazwa: str = ""
    zrodlo: str = ""


class Profil(BaseModel):
    id: str
    imie: str
    nazwisko: str
    telefon: str
    dzielnica: str = ""
    transport: str = "pieszo"
    max_godzin_dziennie: int = 6
    moze_dzwigac: bool = True
    moze_chodzic_po_schodach: bool = True
    umiejetnosci_wpisane: str = ""
    umiejetnosci: list[UmiejetnoscZApki] = []
    nierozpoznane: list[str] = []
    linkedin: str = ""
    cv_tekst: str | None = None
    zgoda_rodo: bool
    data_zapisu: str | None = None


class Checkin(BaseModel):
    qr: str | None = None
    id: str | None = None


def wiersz(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["umiejetnosci"] = json.loads(d["umiejetnosci"] or "[]")
    d["nierozpoznane"] = json.loads(d["nierozpoznane"] or "[]")
    d.pop("cv_tekst", None)
    return d


def normalizuj_w_tle(wid: str, tekst: str, cv: str | None) -> None:
    wynik = normalizuj_profil(katalog, tekst, cv, llm)
    with db() as con:
        con.execute(
            "UPDATE wolontariusze SET umiejetnosci=?, nierozpoznane=?, status_normalizacji='gotowe' WHERE id=?",
            (json.dumps(wynik["umiejetnosci"], ensure_ascii=False), json.dumps(wynik["nierozpoznane"], ensure_ascii=False), wid),
        )


@app.post("/wolontariusze")
def zapisz(p: Profil, tlo: BackgroundTasks):
    if not p.zgoda_rodo:
        raise HTTPException(400, "Brak zgody na przetwarzanie danych")
    # Szybki wynik słownikowy od razu (nie ufamy w 100% klientowi, liczymy jeszcze raz)
    szybki = normalizuj_profil(katalog, p.umiejetnosci_wpisane, p.cv_tekst, None)
    with db() as con:
        con.execute(
            """INSERT INTO wolontariusze (id, imie, nazwisko, telefon, dzielnica, transport, max_godzin,
                   moze_dzwigac, moze_po_schodach, umiejetnosci, nierozpoznane, umiejetnosci_wpisane,
                   linkedin, cv_tekst, status_normalizacji, data_zapisu)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET imie=excluded.imie, nazwisko=excluded.nazwisko, telefon=excluded.telefon,
                   dzielnica=excluded.dzielnica, transport=excluded.transport, max_godzin=excluded.max_godzin,
                   moze_dzwigac=excluded.moze_dzwigac, moze_po_schodach=excluded.moze_po_schodach,
                   umiejetnosci=excluded.umiejetnosci, nierozpoznane=excluded.nierozpoznane,
                   umiejetnosci_wpisane=excluded.umiejetnosci_wpisane, linkedin=excluded.linkedin,
                   cv_tekst=excluded.cv_tekst, status_normalizacji=excluded.status_normalizacji,
                   data_zapisu=excluded.data_zapisu""",
            (
                p.id, p.imie, p.nazwisko, p.telefon, p.dzielnica, p.transport, p.max_godzin_dziennie,
                int(p.moze_dzwigac), int(p.moze_chodzic_po_schodach),
                json.dumps(szybki["umiejetnosci"], ensure_ascii=False),
                json.dumps(szybki["nierozpoznane"], ensure_ascii=False),
                p.umiejetnosci_wpisane, p.linkedin, p.cv_tekst,
                "oczekuje" if llm else "gotowe", p.data_zapisu or teraz(),
            ),
        )
    if llm and (szybki["nierozpoznane"] or p.cv_tekst):
        tlo.add_task(normalizuj_w_tle, p.id, p.umiejetnosci_wpisane, p.cv_tekst)
    return {"ok": True, "id": p.id, "umiejetnosci": szybki["umiejetnosci"], "nierozpoznane": szybki["nierozpoznane"]}


@app.get("/wolontariusze")
def lista():
    with db() as con:
        return [wiersz(r) for r in con.execute("SELECT * FROM wolontariusze ORDER BY data_zapisu DESC")]


@app.get("/wolontariusze/{wid}")
def jeden(wid: str):
    with db() as con:
        r = con.execute("SELECT * FROM wolontariusze WHERE id=?", (wid,)).fetchone()
    if not r:
        raise HTTPException(404, "Nie ma takiego wolontariusza")
    return wiersz(r)


@app.post("/checkin")
def checkin(c: Checkin):
    """Skan kodu QR w punkcie. Jeśli osoby nie ma w bazie (np. laptop nie zdążył się zsynchronizować),
    zakładamy rekord z danych zaszytych w kodzie QR."""
    dane_qr = {}
    if c.qr:
        try:
            dane_qr = json.loads(c.qr)
        except json.JSONDecodeError:
            raise HTTPException(400, "Nieczytelny kod QR")
    wid = c.id or dane_qr.get("id")
    if not wid:
        raise HTTPException(400, "Brak id")
    with db() as con:
        r = con.execute("SELECT id FROM wolontariusze WHERE id=?", (wid,)).fetchone()
        if not r:
            if not dane_qr:
                raise HTTPException(404, "Nie ma takiego wolontariusza, a kod QR nie zawiera danych")
            umiej = [
                {"id": s, "nazwa": katalog.po_id[s]["nazwa"], "zrodlo": "QR", "metoda": "qr",
                 "wymaga_weryfikacji": katalog.po_id[s]["wymaga_weryfikacji"], "zweryfikowane": False}
                for s in dane_qr.get("s", []) if s in katalog.po_id
            ]
            imie, _, nazwisko = dane_qr.get("n", "").partition(" ")
            con.execute(
                """INSERT INTO wolontariusze (id, imie, nazwisko, telefon, dzielnica, umiejetnosci, nierozpoznane,
                       status_normalizacji, data_zapisu) VALUES (?,?,?,?,?,?,?,?,?)""",
                (wid, imie, nazwisko, dane_qr.get("t", ""), dane_qr.get("d", ""),
                 json.dumps(umiej, ensure_ascii=False), "[]", "z_qr", teraz()),
            )
        con.execute("UPDATE wolontariusze SET obecny=1, checkin_at=? WHERE id=?", (teraz(), wid))
        r = con.execute("SELECT * FROM wolontariusze WHERE id=?", (wid,)).fetchone()
    return {"ok": True, "wolontariusz": wiersz(r)}


@app.get("/obecni")
def obecni():
    with db() as con:
        return [wiersz(r) for r in con.execute("SELECT * FROM wolontariusze WHERE obecny=1 ORDER BY checkin_at")]


@app.get("/katalog")
def pokaz_katalog():
    return katalog.umiejetnosci
