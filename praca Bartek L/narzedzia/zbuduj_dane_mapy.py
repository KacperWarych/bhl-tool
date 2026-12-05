"""Buduje dane do mapy w apce (offline): punkty schronienia i szpitale w Warszawie.

Źródła (cytujemy je też w apce):
  - Punkty schronienia: Komenda Główna PSP, zbiór "Punkty schronienia w Polsce", dane.gov.pl
    (https://dane.gov.pl/pl/dataset/28058), licencja CC BY 4.0. Plik CSV: gdziesieukryc.pl.
  - Szpitale: OpenStreetMap (amenity=hospital w granicach Warszawy), © współtwórcy OpenStreetMap, licencja ODbL.
    Zapytanie przez Overpass API.

Wynik (wspólny dla apki i laptopa):
  shared/mapa/schrony_warszawa.json
  shared/mapa/szpitale_warszawa.json

Użycie (wymaga internetu, robimy to PRZED kryzysem):
    python narzedzia/zbuduj_dane_mapy.py
    python narzedzia/zbuduj_dane_mapy.py --csv schrony.csv --szpitale-json szpitale.json   # pliki już na dysku
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import time
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

KATALOG = Path(__file__).resolve().parent.parent / "shared" / "mapa"
URL_SCHRONY = "https://api.dane.gov.pl/resources/1393918,punkty-schronienia-dane-csv/file"
URL_OVERPASS = "https://overpass-api.de/api/interpreter"
ZAPYTANIE_SZPITALE = (
    '[out:json][timeout:60];area["name"="Warszawa"]["admin_level"="6"]->.w;'
    '(nwr["amenity"="hospital"](area.w););out center tags;'
)
# Dostępność skracamy do jednej litery, żeby plik w apce był mały.
DOSTEPNOSC = {"Całodobowa": "C", "Określone godziny": "G", "Na żądanie": "Z"}


def pobierz(url: str, dane: bytes | None = None, proby: int = 4) -> bytes:
    for i in range(proby):
        try:
            req = urllib.request.Request(url, data=dane, headers={"User-Agent": "bhl-hackathon-mapa/0.1"})
            with urllib.request.urlopen(req, timeout=120) as odp:
                return odp.read()
        except Exception as e:
            if i == proby - 1:
                raise
            print(f"  ponawiam ({e})")
            time.sleep(5 * (i + 1))
    raise RuntimeError("nieosiągalne")


def schrony(csv_sciezka: str | None) -> dict:
    surowe = Path(csv_sciezka).read_bytes() if csv_sciezka else pobierz(URL_SCHRONY)
    czytnik = csv.DictReader(io.StringIO(surowe.decode("utf-8-sig")))
    punkty = []
    for r in czytnik:
        if r["Powiat"] != "Warszawa":
            continue
        try:
            lat, lon = round(float(r["Szerokosc geograficzna"]), 5), round(float(r["Dlugosc geograficzna"]), 5)
        except ValueError:
            continue
        punkty.append([r["Identyfikator publiczny"], lat, lon, r["Adres"].strip(), DOSTEPNOSC.get(r["Dostepnosc"], "Z")])
    punkty.sort(key=lambda p: p[0])
    return {
        "zrodlo": "Komenda Główna PSP, „Punkty schronienia w Polsce”, dane.gov.pl/pl/dataset/28058",
        "licencja": "CC BY 4.0",
        "pobrano": date.today().isoformat(),
        "uwaga": "Punkt na liście nie gwarantuje, że miejsce jest otwarte ani ile osób pomieści. "
                 "C = całodobowo, G = w określonych godzinach, Z = na żądanie.",
        "pola": ["id", "lat", "lon", "adres", "dostepnosc"],
        "punkty": punkty,
    }


def szpitale(json_sciezka: str | None) -> dict:
    surowe = (Path(json_sciezka).read_bytes() if json_sciezka
              else pobierz(URL_OVERPASS, urllib.parse.urlencode({"data": ZAPYTANIE_SZPITALE}).encode()))
    dane = json.loads(surowe)
    punkty = []
    for e in dane["elements"]:
        t = e.get("tags", {})
        lat = e.get("lat") or e.get("center", {}).get("lat")
        lon = e.get("lon") or e.get("center", {}).get("lon")
        if not (t.get("name") and lat and lon):
            continue
        adres = " ".join(x for x in [t.get("addr:street"), t.get("addr:housenumber")] if x)
        punkty.append([f"osm-{e['type'][0]}{e['id']}", round(lat, 5), round(lon, 5), t["name"], adres,
                       t.get("emergency") == "yes"])
    punkty.sort(key=lambda p: p[3])
    return {
        "zrodlo": "OpenStreetMap (amenity=hospital), © współtwórcy OpenStreetMap",
        "licencja": "ODbL 1.0",
        "pobrano": date.today().isoformat(),
        "uwaga": "Dane społecznościowe, mogą być niepełne. SOR = oznaczony w OSM jako emergency=yes.",
        "pola": ["id", "lat", "lon", "nazwa", "adres", "sor"],
        "punkty": punkty,
    }


def zapisz(nazwa: str, obiekt: dict) -> None:
    KATALOG.mkdir(parents=True, exist_ok=True)
    sciezka = KATALOG / nazwa
    sciezka.write_text(json.dumps(obiekt, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{sciezka.relative_to(KATALOG.parent.parent)}: {len(obiekt['punkty'])} punktów, "
          f"{sciezka.stat().st_size / 1024:.0f} KB")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", help="lokalny plik CSV z punktami schronienia (zamiast pobierania)")
    ap.add_argument("--szpitale-json", help="lokalna odpowiedź Overpass (zamiast pobierania)")
    args = ap.parse_args()
    zapisz("schrony_warszawa.json", schrony(args.csv))
    zapisz("szpitale_warszawa.json", szpitale(args.szpitale_json))


if __name__ == "__main__":
    main()
