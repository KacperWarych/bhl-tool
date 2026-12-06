# Koordynator wolontariuszy na blackout: część Bartka (apka Lilit + normalizacja + model)

Hackathon BHL „Lokalni agenci: modele odporne na kryzys”, termin: niedziela 6.12.2026, 12:00.
Ten folder zawiera: apkę na iPhone'a **Lilit**, serwer zapisu wolontariuszy, normalizację umiejętności z lokalnym modelem,
benchmark modeli i dane do mapy offline. Rdzeń agenta ACP (przydział zadań, rejestr osób wrażliwych, czad) jest po Twojej stronie.

## Model: `qwen3.5:4b` przez Ollamę (decyzja)

Jeden model, mieści się w laptopie z 8 GB RAM.

```bash
ollama pull qwen3.5:4b
```

Wybrany na podstawie `benchmark/benchmark_modeli.py` (szczegóły: `benchmark/wyniki_20261205_1719.json`;
maszyna bez GPU: 4 vCPU Xeon 2,1 GHz, 15 GB RAM):

| | qwen3.5:4b | Bielik 11B v3.1 Q4_K_M |
|---|---|---|
| frazy spoza słownika | 76% | 92% |
| pułapki (odpowiada „inne” zamiast zgadywać) | 5/5 | 5/5 |
| umiejętności z CV (F1, cytat sprawdzany w CV) | 0,78 | 0,82 |
| przydział zadań przez tool calling (6 scenariuszy) | 6/6 | 6/6 |
| czas jednego przydziału (mediana) | 18 s | 167 s |
| RAM | 3,7 GB | 7,8 GB |

Bielik lepiej rozumie polski, ale jest 2–3× wolniejszy, potrzebuje 16 GB i w Ollamie nie obsługuje wymuszonego formatu JSON
(„Failed to initialize samplers”). Frazy, które Qwen pomylił, są już w słowniku (`shared/skills_catalog.json`).

**Furtka na Bielika bez zmian w kodzie:** `MODEL_NORMALIZACJA=SpeakLeash/bielik-11b-v3.1-instruct:Q4_K_M` zmienia model tylko
do czytania umiejętności; `NormalizatorLLM` sam przechodzi wtedy na JSON w treści odpowiedzi.

## Uruchomienie serwera (laptop koordynatora)

Serwer FastAPI (`agent/serwer.py`) został zastąpiony koordynatorem z katalogu głównego repo (ticket 16). Apka działa bez zmian:
te same ścieżki (`POST /wolontariusze`, `GET /katalog`) i ten sam JSON.

```bash
cd ..   # katalog główny repo
python3 -m coordinator --db data/point-a.sqlite init --point-id PA --point-name "Punkt A"   # raz
BHL_LLM=on python3 -m coordinator --db data/point-a.sqlite serve --phone-api
# panel obsługi: http://127.0.0.1:8765/   telefony: http://<IP laptopa>:8000
```

- Zgłoszenie z apki jest *niekompletne*, dopóki obsługa nie uzupełni danych na żywo; wcześniej nie dostaje zadań.
- Check-in: obsługa skanuje kartę QR na stronie „Lilit check-in” (`/lilit`). Telefon nie melduje się sam (`/checkin` zwraca 403).
- Model: `BHL_OLLAMA_MODEL` (domyślnie `qwen3.5:4b`), `BHL_SKILL_MODEL` = furtka na Bielika tylko do umiejętności,
  `--no-skill-model` = sam słownik. Ollama musi działać na tym samym laptopie.
- Szczegóły: sekcja „Ticket 16” w `README.md` w katalogu głównym.

## Jak używać w agencie

Koordynator ma własną kopię normalizacji: `coordinator/skill_intake.py` (ten sam algorytm i słownik, polskie id mapowane na jego
umiejętności). `agent/normalizacja.py` zostaje dla benchmarku:

```python
from normalizacja import Katalog, NormalizatorLLM, normalizuj_profil
wynik = normalizuj_profil(Katalog.z_pliku(), "kurs pierwszej pomocy, prawko", None, NormalizatorLLM(Katalog.z_pliku()))
```

- `metoda`: `slownik` / `slownik_cv` (pewne), `llm` / `llm_cv` (propozycja modelu), `qr` (z karty QR).
  Traktuj `llm*` jako sugestię dla koordynatora; w panelu są pokazane, ale nie zaznaczone. Przykład z testu: z „opiekowałam się
  babcią z Alzheimerem” Qwen dodał `opieka_dzieci` (słownik dobrze dał `opiekun_seniorow`).
- Kwalifikacje medyczne są niezweryfikowane do ręcznej weryfikacji. Do szpitala tylko zweryfikowani.
- Narzędzie i prompt przydziału z benchmarku: `benchmark/benchmark_modeli.py` (`NARZEDZIE_PRZYDZIAL`, `SYSTEM_PRZYDZIAL`,
  6 scenariuszy w `PRZYDZIALY`).

Przydział zadań robi koordynator: twarde reguły zawężają kandydatów, model (Ollama, qwen3.5:4b) tylko porządkuje ich kolejność,
a człowiek zatwierdza, także przez ACP (`python3 -m coordinator --db ... acp --as <imię>`, potwierdzenie przez `session/request_permission`).

## Apka na iPhone'a: Lilit

Kod i gotowy projekt Xcode: `ios/Lilit.xcodeproj` (iOS 17+, Swift 5). Zakładki: Zapis, Moja karta (QR), Mapa
(punkty pomocy, schrony, szpitale, odległość, strzałka, prowadzenie w Apple Maps; działa bez internetu poza podkładem mapy).
Instrukcja uruchomienia na telefonie: `ios/README.md`. Kompiluje się w GitHub Actions na macOS (wynik: `ios/ci/wynik.txt`,
zrzuty: `ios/ci/zrzuty/`).

Wysyłka profilu na serwer przez Wi-Fi jest opcjonalna: bez serwera profil zostaje w telefonie, a kod QR zawiera skrót profilu,
więc check-in w punkcie działa bez sieci.

## Dane do mapy (wbudowane w apkę)

| Plik | Co | Źródło | Licencja |
|---|---|---|---|
| `shared/mapa/schrony_warszawa.json` | 7501 punktów schronienia | Komenda Główna PSP, „Punkty schronienia w Polsce”, [dane.gov.pl/pl/dataset/28058](https://dane.gov.pl/pl/dataset/28058) (stan 30.11.2026) | CC BY 4.0 |
| `shared/mapa/szpitale_warszawa.json` | 45 szpitali | OpenStreetMap (`amenity=hospital`) | ODbL 1.0 |
| `shared/mapa/punkty_koordynacji.json` | punkty pomocy | koordynator; **teraz tylko przykład, do podmiany przed demo** | – |

Odświeżenie (z internetem): `python narzedzia/zbuduj_dane_mapy.py`.

## Benchmark modeli

```bash
python benchmark/benchmark_modeli.py                       # domyślnie Bielik i Qwen
python benchmark/benchmark_modeli.py --modele qwen3.5:4b   # jeden model
```

Modele, których nie było na dysku, sam pobiera i po teście usuwa (`--zostaw`, żeby zostawić).

## Do zrobienia

- [ ] Wgrać apkę na iPhone'a z Maca (`ios/README.md`).
- [ ] Wpisać prawdziwe punkty koordynacji w `shared/mapa/punkty_koordynacji.json`.
- [ ] Rejestr osób potrzebujących pomocy (adresy, piętro, winda, kto mieszka, czym grzeją, czujnik czadu): tylko na laptopie
      koordynatora (RODO), po stronie agenta.
- [x] Przydział zadań w agencie ACP (koordynator, ticket 16).

Więcej kontekstu i decyzji: `CLAUDE.md`.
