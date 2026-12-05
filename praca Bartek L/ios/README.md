# Lilit: apka wolontariusza (iPhone)

Nazwa od Lilit, w legendach żydowskich pierwszej żony Adama.

Zakładki:
- **Zapis**: formularz wolontariusza (dane, umiejętności rozpoznawane na żywo, CV z PDF, dostępność, zgoda).
- **Moja karta**: kod QR do check-inu w punkcie (działa bez internetu).
- **Mapa**: najbliższe punkty pomocy (tam, gdzie stoi laptop koordynatora), schrony i szpitale; odległość, strzałka kierunku,
  prowadzenie pieszo w Apple Maps.

## Wygląd

Ciemny motyw z pomarańczowym akcentem, zawsze tryb ciemny (oszczędza baterię na OLED-zie, co w blackoucie się liczy).
Kolory, karty, pigułki i przyciski są w jednym pliku: `WolontariuszApp/Motyw.swift`. Podgląd: `ios/podglad_designu.png`
(makieta w HTML, nie zrzut z symulatora).

## Kompilacja w chmurze (bez Maca)

Każdy push na branch `claude/magical-davinci-xbmf21` kompiluje apkę na Macu GitHuba (`.github/workflows/lilit-ios.yml`,
skrypt `ios/ci/zbuduj_i_zrzuty.sh`). Wynik ląduje w `ios/ci/wynik.txt`, zrzuty z symulatora w `ios/ci/zrzuty/`.
Pierwsza kompilacja 5.12 (Xcode 26.3): OK, bez ostrzeżeń, wszystkie zakładki się uruchamiają.

## Uruchomienie na iPhonie

Potrzebne: Mac z Xcode 16 lub nowszym, iPhone z iOS 17+, kabel, konto Apple (darmowe wystarczy).

1. Otwórz `ios/Lilit.xcodeproj` w Xcode.
2. Kliknij projekt **Lilit** w lewym panelu > target **Lilit** > zakładka **Signing & Capabilities**.
   W polu **Team** wybierz swoje konto (Add Account…, jeśli go nie ma).
   Jeśli Xcode zgłosi, że identyfikator `pl.bhl.lilit` jest zajęty, zmień go na coś swojego, np. `pl.twojeimie.lilit`.
3. Podłącz iPhone'a kablem i wybierz go u góry okna jako urządzenie docelowe.
4. Na iPhonie: **Ustawienia > Prywatność i ochrona > Tryb dewelopera** (włącz, telefon się zrestartuje).
5. W Xcode: **Run** (⌘R).
6. Przy pierwszym uruchomieniu iPhone może zablokować apkę: **Ustawienia > Ogólne > VPN i urządzenia** > zaufaj swojemu kontu.

Z darmowym kontem apka działa 7 dni, potem wystarczy ponownie kliknąć Run.

## Przed kryzysem (żeby mapa działała bez internetu)

- W **Apple Maps** pobierz mapę Warszawy offline (profil > Mapy offline). Wtedy przycisk „Prowadź” działa bez sieci.
- Lista miejsc, odległości i strzałka kierunku działają zawsze, bo punkty są wbudowane w apkę, a GPS nie potrzebuje internetu.
- Koordynator wpisuje prawdziwe punkty pomocy w `shared/mapa/punkty_koordynacji.json` (teraz jest tam tylko przykład)
  i wydaje nową wersję apki.

## Dane na mapie i źródła

| Plik | Co | Źródło | Licencja |
|---|---|---|---|
| `shared/mapa/schrony_warszawa.json` | 7501 punktów schronienia w Warszawie | Komenda Główna PSP, „Punkty schronienia w Polsce”, [dane.gov.pl/pl/dataset/28058](https://dane.gov.pl/pl/dataset/28058) | CC BY 4.0 |
| `shared/mapa/szpitale_warszawa.json` | 45 szpitali | OpenStreetMap (`amenity=hospital`), © współtwórcy OpenStreetMap | ODbL 1.0 |
| `shared/mapa/punkty_koordynacji.json` | punkty pomocy | koordynator | – |

Odświeżenie danych (z internetem): `python narzedzia/zbuduj_dane_mapy.py`.
Punkt schronienia na liście PSP nie gwarantuje, że miejsce jest otwarte ani ile osób pomieści.

## Gdy coś nie działa

- **Błędy kompilacji**: w CI kompiluje się na Xcode 26.3; na starszym Xcode 16 mogą wyjść drobne różnice. Wklej błąd, poprawię.
- **Projekt się nie otwiera**: utwórz nowy projekt (iOS App, SwiftUI, nazwa Lilit), usuń wygenerowane `ContentView.swift`
  i plik z `@main`, przeciągnij do niego folder `ios/WolontariuszApp` i folder `shared` (zaznacz „Copy items if needed” wyłączone,
  target Lilit zaznaczony), a w Info dodaj klucze z `ios/Info.plist`.
- **„Brak skills_catalog.json” albo pusta mapa**: plik JSON nie trafił do apki, sprawdź Target Membership.
