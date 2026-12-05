import SwiftUI
import PDFKit
import UniformTypeIdentifiers

/// Zakładka "Zapis": formularz wolontariusza w kartach (motyw w Motyw.swift).
@MainActor
struct RejestracjaView: View {
    let poWyslaniu: () -> Void

    @EnvironmentObject var magazyn: MagazynProfilu
    @AppStorage("adresSerwera") private var adresSerwera = "http://192.168.0.10:8000"

    @State private var pokazImporter = false
    @State private var umiejetnosciZCV: [RozpoznanaUmiejetnosc] = []
    @State private var komunikatCV: String?
    @State private var komunikat: String?
    @State private var wysylanie = false

    private let maxZnakowCV = 20_000

    /// Wynik słownika na żywo dla tego, co użytkownik wpisał.
    private var rozpoznanie: (rozpoznane: [RozpoznanaUmiejetnosc], nierozpoznane: [String]) {
        KatalogUmiejetnosci.shared.rozpoznaj(tekst: magazyn.profil.umiejetnosciWpisane)
    }

    var body: some View {
        NavigationStack {
            ZStack {
                TloLilit()
                ScrollView {
                    VStack(alignment: .leading, spacing: 18) {
                        NaglowekEkranu(etykieta: "Lilit · wolontariat na blackout",
                                       tytul: "Zapisz się, zanim zgaśnie światło",
                                       podtytul: "Profil zostaje w telefonie. Kartę QR pokażesz w punkcie pomocy, też bez internetu.")
                        sekcjaDane
                        sekcjaUmiejetnosci
                        sekcjaCV
                        sekcjaDostepnosc
                        sekcjaZgoda
                        sekcjaWysylka
                    }
                    .padding(.horizontal, 20)
                    .padding(.bottom, 32)
                }
                .scrollDismissesKeyboard(.interactively)
            }
            .toolbar(.hidden, for: .navigationBar)
            .fileImporter(isPresented: $pokazImporter, allowedContentTypes: [.pdf]) { wynik in
                wczytajCV(wynik)
            }
            .onAppear {
                // Po ponownym otwarciu apki odtwarzamy umiejętności z zapisanego CV.
                if umiejetnosciZCV.isEmpty, let cv = magazyn.profil.cvTekst, !cv.isEmpty {
                    umiejetnosciZCV = KatalogUmiejetnosci.shared.zCV(cv)
                }
            }
        }
    }

    // MARK: - Elementy

    private func pole(_ podpowiedz: String, _ tekst: Binding<String>) -> some View {
        TextField("", text: tekst, prompt: Text(podpowiedz).foregroundColor(Motyw.wyciszony))
            .poleLilit()
    }

    private func przelacznik(_ tytul: String, _ wartosc: Binding<Bool>) -> some View {
        Toggle(isOn: wartosc) {
            Text(tytul)
                .font(.system(size: 15))
                .foregroundStyle(Motyw.cieply)
                .fixedSize(horizontal: false, vertical: true)
        }
        .tint(Motyw.pomarancz)
    }

    private func przypis(_ tekst: String) -> some View {
        Text(tekst)
            .font(.system(size: 12))
            .foregroundStyle(Motyw.wyciszony)
            .fixedSize(horizontal: false, vertical: true)
    }

    // MARK: - Sekcje

    private var sekcjaDane: some View {
        VStack(alignment: .leading, spacing: 10) {
            EtykietaSekcji(tekst: "01 · Dane")
            pole("Imię", $magazyn.profil.imie)
                .textContentType(.givenName)
            pole("Nazwisko", $magazyn.profil.nazwisko)
                .textContentType(.familyName)
            pole("Telefon", $magazyn.profil.telefon)
                .keyboardType(.phonePad)
                .textContentType(.telephoneNumber)
            pole("Dzielnica, np. Mokotów", $magazyn.profil.dzielnica)
        }
        .karta()
    }

    private var sekcjaUmiejetnosci: some View {
        VStack(alignment: .leading, spacing: 12) {
            EtykietaSekcji(tekst: "02 · Umiejętności")
            TextField("", text: $magazyn.profil.umiejetnosciWpisane,
                      prompt: Text("np. kurs pierwszej pomocy, prawo jazdy, angielski").foregroundColor(Motyw.wyciszony),
                      axis: .vertical)
                .lineLimit(2...6)
                .poleLilit()

            if let blad = KatalogUmiejetnosci.shared.blad {
                Komunikat(tekst: blad, rodzaj: .blad)
            }
            let r = rozpoznanie
            if !r.rozpoznane.isEmpty {
                UkladChipow {
                    ForEach(r.rozpoznane) { u in
                        Chip(tekst: u.nazwa, ikona: "checkmark", kolor: Motyw.zielony,
                             tlo: Motyw.zielony.opacity(0.12))
                    }
                }
            }
            if !r.nierozpoznane.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    Text("Sprawdzi model w punkcie:")
                        .font(.system(size: 12))
                        .foregroundStyle(Motyw.wyciszony)
                    UkladChipow {
                        ForEach(r.nierozpoznane, id: \.self) { f in
                            Chip(tekst: f, ikona: "sparkle", kolor: Motyw.tekst, tlo: Motyw.panel)
                        }
                    }
                }
            }
            przypis("Wpisz po przecinku. To, czego apka nie rozpozna, sprawdzi lokalny model w punkcie koordynacji.")
        }
        .karta()
    }

    private var sekcjaCV: some View {
        VStack(alignment: .leading, spacing: 12) {
            EtykietaSekcji(tekst: "03 · CV / LinkedIn")
            if let nazwa = magazyn.profil.cvNazwaPliku {
                HStack(spacing: 10) {
                    Image(systemName: "doc.text")
                        .foregroundStyle(Motyw.pomaranczJasny)
                    Text(nazwa)
                        .font(.system(size: 14))
                        .foregroundStyle(Motyw.cieply)
                        .lineLimit(1)
                    Spacer()
                    Button {
                        magazyn.profil.cvNazwaPliku = nil
                        magazyn.profil.cvTekst = nil
                        umiejetnosciZCV = []
                        komunikatCV = nil
                    } label: {
                        Image(systemName: "xmark.circle.fill")
                            .foregroundStyle(Motyw.wyciszony)
                    }
                    .accessibilityLabel("Usuń CV")
                }
                .poleLilit()
            }
            Button {
                pokazImporter = true
            } label: {
                Label(magazyn.profil.cvNazwaPliku == nil ? "Dodaj CV (PDF)" : "Zmień CV (PDF)",
                      systemImage: "arrow.up.doc")
            }
            .buttonStyle(PrzyciskDrugiStyl())

            if let komunikatCV {
                Komunikat(tekst: komunikatCV, rodzaj: .ostrzezenie)
            }
            if !umiejetnosciZCV.isEmpty {
                UkladChipow {
                    ForEach(umiejetnosciZCV) { u in
                        Chip(tekst: u.nazwa, ikona: "doc.text.magnifyingglass", kolor: Motyw.zielony,
                             tlo: Motyw.zielony.opacity(0.12))
                    }
                }
            }
            pole("Link do profilu LinkedIn (opcjonalnie)", $magazyn.profil.linkedin)
                .keyboardType(.URL)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
            przypis("Profil LinkedIn możesz zapisać jako PDF (Więcej > Zapisz jako PDF) i dodać tutaj. Bez internetu nie pobierzemy go z linku.")
        }
        .karta()
    }

    private var sekcjaDostepnosc: some View {
        VStack(alignment: .leading, spacing: 14) {
            EtykietaSekcji(tekst: "04 · Dostępność")
            VStack(alignment: .leading, spacing: 8) {
                Text("Transport")
                    .font(.system(size: 13))
                    .foregroundStyle(Motyw.tekst)
                UkladChipow(odstep: 8) {
                    ForEach(Transport.allCases) { t in
                        let wybrany = magazyn.profil.transport == t
                        Button {
                            magazyn.profil.transport = t
                        } label: {
                            Chip(tekst: t.etykieta,
                                 kolor: wybrany ? Motyw.cieply : Motyw.tekst,
                                 tlo: wybrany ? Motyw.braz : Motyw.panel)
                                .overlay(Capsule().stroke(wybrany ? Motyw.pomaranczJasny.opacity(0.7) : Color.clear,
                                                          lineWidth: 1))
                        }
                        .buttonStyle(.plain)
                    }
                }
            }
            Rectangle().fill(Motyw.linia).frame(height: 1)
            Stepper(value: $magazyn.profil.maxGodzinDziennie, in: 1...16) {
                HStack(alignment: .firstTextBaseline, spacing: 4) {
                    Text("\(magazyn.profil.maxGodzinDziennie)")
                        .font(.system(size: 26, weight: .light).monospacedDigit())
                        .foregroundStyle(Motyw.krem)
                    Text("h dziennie maks.")
                        .font(.system(size: 14))
                        .foregroundStyle(Motyw.tekst)
                }
            }
            Rectangle().fill(Motyw.linia).frame(height: 1)
            przelacznik("Mogę dźwigać", $magazyn.profil.mozeDzwigac)
            przelacznik("Mogę chodzić po schodach", $magazyn.profil.mozeChodzicPoSchodach)
        }
        .karta()
    }

    private var sekcjaZgoda: some View {
        VStack(alignment: .leading, spacing: 10) {
            EtykietaSekcji(tekst: "05 · Zgoda (wymagana)")
            przelacznik("Zgadzam się na przetwarzanie moich danych w celu koordynacji pomocy w czasie kryzysu",
                        $magazyn.profil.zgodaRodo)
        }
        .karta()
    }

    private var sekcjaWysylka: some View {
        VStack(alignment: .leading, spacing: 12) {
            EtykietaSekcji(tekst: "06 · Wysyłka")
            pole("Adres punktu koordynacji", $adresSerwera)
                .keyboardType(.URL)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
            przypis("Adres laptopa koordynatora w tej samej sieci Wi-Fi, np. http://192.168.0.10:8000. Bez sieci profil i tak zapisze się w telefonie.")
            Button {
                Task { await zapisz() }
            } label: {
                HStack(spacing: 10) {
                    if wysylanie {
                        ProgressView().tint(Motyw.krem)
                    }
                    Text(wysylanie ? "Wysyłam…" : "Zapisz się")
                    if !wysylanie {
                        Image(systemName: "arrow.right")
                    }
                }
            }
            .buttonStyle(PrzyciskGlownyStyl())
            .disabled(wysylanie)
            .padding(.top, 4)
            if let komunikat {
                Komunikat(tekst: komunikat, rodzaj: .blad)
            }
        }
        .karta()
    }

    // MARK: - CV

    private func wczytajCV(_ wynik: Result<URL, Error>) {
        komunikatCV = nil
        switch wynik {
        case .failure(let blad):
            komunikatCV = "Nie udało się otworzyć pliku: \(blad.localizedDescription)"
        case .success(let url):
            let dostep = url.startAccessingSecurityScopedResource()
            defer { if dostep { url.stopAccessingSecurityScopedResource() } }

            guard let dokument = PDFDocument(url: url) else {
                komunikatCV = "To nie wygląda na poprawny plik PDF."
                return
            }
            let tekst = (dokument.string ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            magazyn.profil.cvNazwaPliku = url.lastPathComponent
            if tekst.isEmpty {
                // Skan bez warstwy tekstowej: plik zapamiętujemy, ale nic z niego nie wyciągniemy.
                magazyn.profil.cvTekst = nil
                umiejetnosciZCV = []
                komunikatCV = "Ten PDF to skan bez tekstu, nie da się z niego odczytać umiejętności. Wpisz je ręcznie powyżej."
                return
            }
            let przyciety = String(tekst.prefix(maxZnakowCV))
            magazyn.profil.cvTekst = przyciety
            umiejetnosciZCV = KatalogUmiejetnosci.shared.zCV(przyciety)
            if umiejetnosciZCV.isEmpty {
                komunikatCV = "Apka nie znalazła w CV umiejętności ze słownika. CV i tak trafi do punktu, tam sprawdzi je lokalny model."
            }
        }
    }

    // MARK: - Wysyłka

    private func zapisz() async {
        komunikat = nil
        var p = magazyn.profil

        func pusty(_ s: String) -> Bool { s.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
        var braki: [String] = []
        if pusty(p.imie) { braki.append("imię") }
        if pusty(p.nazwisko) { braki.append("nazwisko") }
        if pusty(p.telefon) { braki.append("telefon") }
        if !p.zgodaRodo { braki.append("zgoda") }

        let r = rozpoznanie
        let maCV = !(p.cvTekst ?? "").isEmpty
        if r.rozpoznane.isEmpty && r.nierozpoznane.isEmpty && !maCV {
            braki.append("co najmniej jedna umiejętność albo CV")
        }
        guard braki.isEmpty else {
            komunikat = "Uzupełnij: " + braki.joined(separator: ", ")
            return
        }

        // Złączenie umiejętności z tekstu i z CV, bez duplikatów po id.
        var wszystkie = r.rozpoznane
        var ids = Set(wszystkie.map(\.id))
        for u in umiejetnosciZCV where !ids.contains(u.id) {
            ids.insert(u.id)
            wszystkie.append(u)
        }
        p.umiejetnosci = wszystkie
        p.nierozpoznane = r.nierozpoznane
        p.dataZapisu = Date()
        p.wyslano = false
        magazyn.profil = p  // zapis lokalny przed wysyłką: karta QR działa nawet bez sieci

        wysylanie = true
        defer { wysylanie = false }
        do {
            try await API.wyslij(p, adres: adresSerwera)
            magazyn.profil.wyslano = true
            poWyslaniu()
        } catch {
            komunikat = "Nie udało się wysłać (\(error.localizedDescription)). "
                + "Profil jest zapisany w telefonie, a karta QR działa. Spróbuj ponownie w punkcie."
        }
    }
}
