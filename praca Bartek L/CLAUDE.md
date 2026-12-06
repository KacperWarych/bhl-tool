# Handoff: Rejestr wolontariuszy na blackout (hackathon BHL, zadanie AI)

## Kontekst

Hackathon „Lokalni agenci: modele odporne na kryzys”. Termin: **niedziela 6.12.2026, 12:00**; prezentacja mailem do 11:45.
Wymagania zadania: lokalny LLM (Ollama / LM Studio / llama.cpp), działanie bez internetu, tool calling / praca na lokalnych danych,
rdzeń agenta zgodny z **ACP (Agent Client Protocol) po stdio** + `~/.jetbrains/acp.json` (JetBrains, wtyczka Air).
Kryteria: 30% innowacyjność, 20% realia kryzysu, 20% praktyczność na słabym sprzęcie, 20% czytelność i cytowanie źródeł, 10% ACP.

**Nasz projekt:** koordynator wolontariuszy na czas blackoutu.
- Skupienie na osobach wrażliwych (rodziny z małymi dziećmi, starsi, niepełnosprawni, osoby zależne od prądu).
- Kierowanie wolontariuszy z kwalifikacjami do szpitali i przychodni.
- Ochrona przed zatruciem czadem (ludzie grzeją kuchenkami gazowymi, agregatami).

**Podział pracy:**
- **Apka na iPhone'a „Lilit” (ten zespół):** zapis wolontariuszy przed kryzysem, karta z kodem QR do check-inu w punkcie
  i mapa offline (punkty pomocy, schrony PSP, szpitale). Rejestr osób potrzebujących pomocy jest TYLKO na laptopie (RODO).
- **Agent (kolega):** koordynator w `coordinator/` (katalog główny repo): przydział zadań, rejestr potrzebujących, ACP. Od ticketu 16
  przyjmuje też zapisy z apki (`serve --phone-api`, port 8000) i robi check-in z kodu QR. Plan: `.scratch/volunteer-coordinator/issues/16-merge-lilit.md`.

## Decyzje już podjęte (nie zmieniać bez powodu)

- **Zapis przed kryzysem, przydział w trakcie.** Nie wiadomo, kto z zapisanych faktycznie przyjdzie, więc zadania dostają tylko osoby po check-inie (skan QR w punkcie).
- **Kod QR zawiera skrót profilu**, więc check-in działa, nawet jeśli laptop koordynatora nie ma tej osoby w bazie (obsługa na stronie „Lilit check-in” zakłada wtedy zgłoszenie z danych QR).
- **Bez płatności w apce.** Odrzucone: BLIK i karty nie działają offline, kolejkowanie płatności = podwójne wydawanie, potrzebna licencja KNF. Co najwyżej jeden slajd „kierunki rozwoju”.
- **LLM tylko wyciąga dane z tekstu, decyzje podejmuje zwykły kod.** Mniej halucynacji, szybciej na słabym sprzęcie.
- **Kwalifikacje medyczne mają status `zweryfikowane: false`** do czasu ręcznej weryfikacji. Do szpitala idą tylko zweryfikowani.
- **LinkedIn:** tylko zapisujemy link. Offline nie da się go pobrać (scraping jest też niezgodny z regulaminem). Zamiast tego użytkownik może wgrać PDF (LinkedIn ma eksport profilu do PDF).

## Struktura repo

```
shared/skills_catalog.json        # słownik umiejętności (26 pozycji, synonimy PL/EN/UA). WSPÓLNY dla apki i agenta
agent/normalizacja.py             # normalizacja umiejętności (używa jej benchmark); koordynator ma kopię w coordinator/skill_intake.py
# agent/serwer.py usunięty (ticket 16): zapis z apki przyjmuje koordynator, coordinator/phone_api.py
ios/WolontariuszApp/WolontariuszApp.swift   # @main + TabView (Zapis / Moja karta / Mapa)
ios/WolontariuszApp/Models.swift            # ProfilWolontariusza, Transport, MagazynProfilu (UserDefaults)
ios/WolontariuszApp/SkillCatalog.swift      # port algorytmu z normalizacja.py
ios/WolontariuszApp/API.swift               # POST {adres}/wolontariusze
ios/WolontariuszApp/RejestracjaView.swift   # zakładka Zapis (Form, CV z PDF, walidacja, wysyłka)
ios/WolontariuszApp/KartaView.swift         # zakładka Moja karta (kod QR, struct KodQR)
ios/WolontariuszApp/MapaView.swift          # zakładka Mapa: punkty pomocy, schrony, szpitale, odległość, strzałka, Apple Maps
ios/Lilit.xcodeproj, ios/Info.plist, ios/README.md   # projekt Xcode i instrukcja
shared/mapa/*.json                          # punkty na mapę (PSP, OSM, koordynator); budowa: narzedzia/zbuduj_dane_mapy.py
benchmark/benchmark_modeli.py               # porównanie modeli Ollamy na promptach z normalizacja.py
```

**Uwaga:** pliki Swift zostały napisane bez kompilatora (w środowisku Linux). Pierwszy krok: otworzyć `ios/Lilit.xcodeproj`, zbudować i poprawić błędy.

## Co zostało do zrobienia w apce

### 1. Projekt Xcode (gotowy)
- `ios/Lilit.xcodeproj` (Xcode 16+, synchronizowane foldery: `ios/WolontariuszApp` + `shared`), iOS 17+, Swift 5,
  nazwa na ekranie „Lilit”, bundle id `pl.bhl.lilit`. Klucze Info (ATS, sieć lokalna, lokalizacja) w `ios/Info.plist`.
- Instrukcja uruchomienia na iPhonie: `ios/README.md`. Kompiluje się w GitHub Actions na macOS (`.github/workflows/lilit-ios.yml`, wynik `ios/ci/wynik.txt`).

### 2. `RejestracjaView.swift` (napisane, nieskompilowane)
Sygnatura: `struct RejestracjaView: View { let poWyslaniu: () -> Void }`, korzysta z `@EnvironmentObject var magazyn: MagazynProfilu`.
Bez designu, zwykły `Form`. Sekcje:
- **Dane:** imię, nazwisko, telefon, dzielnica.
- **Umiejętności:** `TextField(..., axis: .vertical)` na `magazyn.profil.umiejetnosciWpisane` (frazy po przecinku).
  Na żywo pokazywać wynik `KatalogUmiejetnosci.shared.rozpoznaj(tekst:)`: „Rozpoznano: …” oraz „Nie rozpoznano (sprawdzi agent): …”.
  Jeśli `KatalogUmiejetnosci.shared.blad != nil`, pokazać komunikat.
- **CV / LinkedIn:** przycisk `.fileImporter(allowedContentTypes: [.pdf])`. Pamiętać o `startAccessingSecurityScopedResource()`.
  Tekst przez `PDFKit`: `PDFDocument(url:)?.string`, przyciąć do ~20 000 znaków, zapisać do `cvTekst` i `cvNazwaPliku`.
  Pusty tekst = skan bez warstwy tekstowej, pokazać komunikat. Umiejętności z CV: `KatalogUmiejetnosci.shared.zCV(_:)`.
  Pole tekstowe na link do LinkedIna.
- **Dostępność:** `Picker` transportu (`Transport.allCases`), `Stepper` max godzin dziennie (1–16), toggle „mogę dźwigać”, „mogę chodzić po schodach”.
- **Zgoda RODO:** toggle (wymagany).
- **Wysyłka:** pole adresu serwera `@AppStorage("adresSerwera")`, domyślnie `http://192.168.0.10:8000`. Przycisk „Zapisz się”:
  walidacja (imię, nazwisko, telefon, zgoda, co najmniej jedna umiejętność albo CV) → złączyć rozpoznane z tekstu i z CV (bez duplikatów po `id`)
  → ustawić `umiejetnosci`, `nierozpoznane`, `dataZapisu = Date()` → `try await API.wyslij(...)` → `wyslano = true` → `poWyslaniu()`.
  Przy błędzie: komunikat, profil i tak zostaje zapisany lokalnie, karta QR i tak działa.

### 3. `KartaView.swift` (napisane, nieskompilowane)
- Kod QR z kompaktowego JSON-a (format niżej): `CIFilter.qrCodeGenerator()` (`import CoreImage.CIFilterBuiltins`), poziom korekcji „M”,
  skalowanie ×10, `Image(uiImage:).interpolation(.none).resizable().scaledToFit()`.
- Pod kodem: imię i nazwisko, lista umiejętności, status „wysłano / tylko lokalnie”.
- Tekst: „Pokaż ten kod w punkcie. Działa bez internetu. Zrób zrzut ekranu na wypadek rozładowanego telefonu.”
- Jeśli profil pusty: „Najpierw zapisz się w zakładce Zapis”.

## Kontrakty danych

### Profil: apka → `POST /wolontariusze`
`JSONEncoder` z `.convertToSnakeCase` i `.iso8601`. Serwer ignoruje nadmiarowe pola (`wyslano`, `cv_nazwa_pliku`).
```json
{
  "id": "UUID", "imie": "Marek", "nazwisko": "Nowak", "telefon": "+48600100200", "dzielnica": "Mokotów",
  "transport": "samochod", "max_godzin_dziennie": 8, "moze_dzwigac": true, "moze_chodzic_po_schodach": true,
  "umiejetnosci_wpisane": "kurs pomocy pierwszej, prawko",
  "umiejetnosci": [{"id": "pierwsza_pomoc", "nazwa": "Pierwsza pomoc (kurs)", "zrodlo": "kurs pomocy pierwszej"}],
  "nierozpoznane": ["robię na drutach"],
  "linkedin": "", "cv_tekst": "…", "zgoda_rodo": true, "data_zapisu": "2026-12-05T16:00:00Z"
}
```
Serwer nie ufa w 100% klientowi: przelicza umiejętności jeszcze raz, a frazy nierozpoznane i CV przekazuje do LLM w tle.

### Kod QR (karta wolontariusza)
```json
{"v": 1, "id": "UUID", "n": "Marek Nowak", "t": "+48600100200", "d": "Mokotów", "s": ["pierwsza_pomoc", "prawo_jazdy_b"]}
```
Check-in robi tylko obsługa punktu: skan kodu na stronie `/lilit` w panelu koordynatora, z oceną energii 1–5.
`POST /checkin` z telefonu zwraca 403 (decyzja z ticketu 16: wolontariusz nie melduje się sam).

## Normalizacja umiejętności

Algorytm jest identyczny w `normalizacja.py`, `SkillCatalog.swift` i `coordinator/skill_intake.py`. **Zmieniasz jedno, zmień wszystkie trzy.**
Koordynator tłumaczy polskie id na swoje (`PL_TO_SKILL` w `coordinator/skill_intake.py`); id bez odpowiednika trafiają do `experience`.
1. Tokenizacja: małe litery, `ł→l`, usunięcie polskich znaków, wycięcie stopwords („kurs”, „mam”, „jezyk”, …).
2. Tokeny pasują, gdy są równe, mają wspólny prefiks ≥4 znaki, ≥ (krótszy − 2) i ≥ (dłuższy − 4) (odmiana: pomoc/pomocy;
   ostatni warunek blokuje krótkie słowa łapiące długie: przez ≠ przedszkolanka),
   albo mają tę samą pierwszą literę i odległość Levenshteina ≤1 (≤2 dla słów od 9 znaków; literówki, przy czym lekarz ≠ dekarz).
3. Synonim pasuje, gdy wszystkie jego tokeny są w oknie o długości (liczba tokenów synonimu + 2),
   chyba że do 2 tokenów obok stoi słowo z `wykluczenia` danej umiejętności (lekarz weterynarii ≠ lekarz).
4. Czego słownik nie zna, idzie do LLM. W schemacie JSON (`format` w Ollamie) model ma `enum` z id katalogu + „inne”,
   więc nie może wymyślić umiejętności. Przy CV musi podać cytat, a kod sprawdza, czy cytat naprawdę jest w CV.

Szybki test: `cd agent && python normalizacja.py "kurs pomocy pierwszej, prawko, pirwsza pomoc"`
(z LLM: `UZYJ_LLM=1 MODEL=qwen3.5:4b python normalizacja.py "..."`).

## Uruchomienie serwera
Serwer FastAPI został zastąpiony koordynatorem (ticket 16). Z katalogu głównego repo:
```
python3 -m coordinator --db data/point-a.sqlite init --point-id PA --point-name "Punkt A"   # raz
python3 -m coordinator --db data/point-a.sqlite serve --phone-api    # panel: 127.0.0.1:8765, telefony: :8000
```
Telefon i laptop w tej samej sieci (albo hotspot z laptopa). W apce adres `http://<IP laptopa>:8000`; ścieżki i JSON bez zmian.
Bez Ollamy działa sam słownik (`--no-skill-model`, żeby w ogóle nie pytać modelu).

## Model lokalny (DECYZJA: jeden model, `qwen3.5:4b`)
- Ollama, `qwen3.5:4b` (ok. 3,4 GB do pobrania, 3,7 GB w RAM). Działa na laptopie z 8 GB. Tekst, narzędzia (tool calling) i wymuszony JSON.
- W zapytaniach: `"think": false`, `temperature: 0`, `format` ze schematem JSON → bez wymyślania spoza katalogu.
- Wybór na podstawie `benchmark/benchmark_modeli.py` (wyniki: `benchmark/wyniki_20261205_1719.json`,
  maszyna bez GPU: 4 vCPU Xeon 2,1 GHz, 15 GB RAM):

  | | qwen3.5:4b | Bielik 11B v3.1 Q4_K_M |
  |---|---|---|
  | frazy spoza słownika | 76% | 92% |
  | pułapki („inne”) | 5/5 | 5/5 |
  | CV F1 (z weryfikacją cytatu) | 0,78 | 0,82 |
  | przydział zadań, tool calling | 6/6 | 6/6 |
  | czas przydziału (mediana) | 18 s | 167 s |
  | generowanie | 6,5 tok/s | 2,6 tok/s |
  | RAM | 3,7 GB | 7,8 GB |

  Qwen: wystarczająca jakość, 2–3× szybszy, mieści się w 8 GB (kryterium „słaby sprzęt”), obsługuje `format`.
  Bielik lepiej rozumie polski, ale w Ollamie 0.40 wywraca się na `format` („Failed to initialize samplers”)
  i potrzebuje 16 GB. Słabsze strony Qwena łata słownik synonimów: frazy, które pomylił („bus”, „demencja”,
  „znak wywoławczy”, „dla głuchych”, „wózka widłowego”, „telefon zaufania”), są już w `shared/skills_catalog.json`.
- **Furtka na Bielika (bez zmian w kodzie):** `MODEL_NORMALIZACJA=SpeakLeash/bielik-11b-v3.1-instruct:Q4_K_M` zmienia model
  tylko do czytania umiejętności (agent dalej na `MODEL`, domyślnie Qwen). `NormalizatorLLM` sam wykrywa model bez obsługi
  `format` i przechodzi na JSON w treści odpowiedzi (także gołą listę); id z katalogu i cytaty z CV dalej sprawdza kod.

## Dla agenta (kolega), skrótowo
- Zgłoszenie z apki trafia do tabeli `lilit_intakes` w bazie punktu jako *niekompletne*: to jeszcze nie wolontariusz i nie dostaje
  zadań, dopóki obsługa nie uzupełni danych na żywo (ulica, ile godzin na zimnie, dostępność) przy pierwszym check-inie.
- Umiejętności z modelu (`llm`, `llm_cv`) są tylko podpowiedzią dla obsługi; wszystkie są niezweryfikowane do sprawdzenia dokumentu.
- Pomysły do rdzenia agenta: rejestr gospodarstw z oceną ryzyka (kto grzeje spalaniem, czy ma czujnik czadu), wykrywanie czadu
  (objawy jak grypa bez gorączki + kilka osób w jednym budynku = alarm, reguła w kodzie, nie w LLM), cykliczne check-iny z osobami
  wysokiego ryzyka (brak odpowiedzi = pilna wizyta), dobór do szpitali tylko spośród zweryfikowanych, zgoda operatora przez
  `session/request_permission`, dziennik audytu.
