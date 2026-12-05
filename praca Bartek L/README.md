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

```bash
cd agent
pip install -r requirements.txt
uvicorn serwer:app --host 0.0.0.0 --port 8000
```

| Zmienna | Domyślnie | Co robi |
|---|---|---|
| `MODEL` | `qwen3.5:4b` | model Ollamy |
| `MODEL_NORMALIZACJA` | (= `MODEL`) | osobny model tylko do umiejętności (furtka na Bielika) |
| `OLLAMA_HOST` | `http://localhost:11434` | adres Ollamy |
| `UZYJ_LLM` | `1` | `0` = tylko słownik, bez modelu |
| `WOLONTARIUSZE_DB` | `wolontariusze.db` | plik SQLite |

Sprawdzone 5.12 na Qwenie: zapis wolontariusza, normalizacja w tle, check-in z samego kodu QR (zakłada rekord, gdy osoby nie ma
w bazie), lista obecnych. Bez działającej Ollamy serwer się nie wywraca: frazy zostają w `nierozpoznane`.

| Endpoint | Co robi |
|---|---|
| `POST /wolontariusze` | zapis z apki; od razu słownik, w tle LLM dla reszty i dla CV |
| `GET /wolontariusze`, `GET /wolontariusze/{id}` | lista / jeden profil |
| `POST /checkin` | `{"qr": "<treść kodu>"}` albo `{"id": "..."}`; ustawia `obecny=1` |
| `GET /obecni` | kto jest w punkcie (tylko oni dostają zadania) |
| `GET /katalog` | słownik umiejętności |

## Jak używać w agencie

```python
from normalizacja import Katalog, NormalizatorLLM, normalizuj_profil

katalog = Katalog.z_pliku()                       # shared/skills_catalog.json
llm = NormalizatorLLM(katalog)                    # qwen3.5:4b, albo MODEL / MODEL_NORMALIZACJA
wynik = normalizuj_profil(katalog, "kurs pierwszej pomocy, prawko", cv_tekst, llm)
# {"umiejetnosci": [{"id", "nazwa", "zrodlo", "metoda", "wymaga_weryfikacji", "zweryfikowane"}], "nierozpoznane": [...]}
```

- `metoda`: `slownik` / `slownik_cv` (pewne), `llm` / `llm_cv` (propozycja modelu), `qr` (z check-inu).
  Traktuj `llm*` jako sugestię dla koordynatora. Przykład z testu: z „opiekowałam się babcią z Alzheimerem” Qwen dodał
  `opieka_dzieci` (słownik dobrze dał `opiekun_seniorow`).
- Kwalifikacje medyczne mają `zweryfikowane: false` do ręcznej weryfikacji. Do szpitala tylko zweryfikowani.
- Przydział zadań: gotowe narzędzie i prompt w `benchmark/benchmark_modeli.py` (`NARZEDZIE_PRZYDZIAL`, `SYSTEM_PRZYDZIAL`,
  6 scenariuszy w `PRZYDZIALY`). Proponowany podział: twarde reguły w kodzie (zweryfikowani do szpitala, zajęci, schody,
  dźwiganie, język, odległość) zawężają kandydatów, Qwen wybiera i uzasadnia, koordynator zatwierdza przez
  `session/request_permission` w ACP.

## Apka na iPhone'a: Lilit

Kod i gotowy projekt Xcode: `ios/Lilit.xcodeproj` (iOS 17+, Swift 5). Zakładki: Zapis, Moja karta (QR), Mapa
(punkty pomocy, schrony, szpitale, odległość, strzałka, prowadzenie w Apple Maps; działa bez internetu poza podkładem mapy).
Instrukcja uruchomienia na telefonie: `ios/README.md`. **Kod Swift nie był jeszcze kompilowany** (pisany w Linuksie).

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

- [ ] Uruchomić apkę w Xcode i poprawić ewentualne błędy kompilacji (`ios/README.md`).
- [ ] Wpisać prawdziwe punkty koordynacji w `shared/mapa/punkty_koordynacji.json`.
- [ ] Rejestr osób potrzebujących pomocy (adresy, piętro, winda, kto mieszka, czym grzeją, czujnik czadu): tylko na laptopie
      koordynatora (RODO), po stronie agenta.
- [ ] Przydział zadań w agencie ACP według podziału wyżej.

Więcej kontekstu i decyzji: `CLAUDE.md`.
