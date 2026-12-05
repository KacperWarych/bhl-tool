import SwiftUI
import PDFKit
import UniformTypeIdentifiers

/// Zakładka "Zapis": formularz wolontariusza. Bez designu, zwykły Form.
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
            Form {
                sekcjaDane
                sekcjaUmiejetnosci
                sekcjaCV
                sekcjaDostepnosc
                sekcjaZgoda
                sekcjaWysylka
            }
            .navigationTitle("Zapis wolontariusza")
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

    // MARK: - Sekcje

    private var sekcjaDane: some View {
        Section("Dane") {
            TextField("Imię", text: $magazyn.profil.imie)
                .textContentType(.givenName)
            TextField("Nazwisko", text: $magazyn.profil.nazwisko)
                .textContentType(.familyName)
            TextField("Telefon", text: $magazyn.profil.telefon)
                .keyboardType(.phonePad)
                .textContentType(.telephoneNumber)
            TextField("Dzielnica", text: $magazyn.profil.dzielnica)
        }
    }

    private var sekcjaUmiejetnosci: some View {
        Section {
            TextField("np. kurs pierwszej pomocy, prawo jazdy, angielski",
                      text: $magazyn.profil.umiejetnosciWpisane, axis: .vertical)
                .lineLimit(2...6)

            if let blad = KatalogUmiejetnosci.shared.blad {
                Text(blad).foregroundStyle(.red)
            }
            let r = rozpoznanie
            if !r.rozpoznane.isEmpty {
                Text("Rozpoznano: " + r.rozpoznane.map(\.nazwa).joined(separator: ", "))
                    .foregroundStyle(.green)
            }
            if !r.nierozpoznane.isEmpty {
                Text("Nie rozpoznano (sprawdzi agent): " + r.nierozpoznane.joined(separator: ", "))
                    .foregroundStyle(.secondary)
            }
        } header: {
            Text("Umiejętności")
        } footer: {
            Text("Wpisz po przecinku. To, czego apka nie rozpozna, sprawdzi lokalny model w punkcie koordynacji.")
        }
    }

    private var sekcjaCV: some View {
        Section {
            Button(magazyn.profil.cvNazwaPliku == nil ? "Dodaj CV (PDF)" : "Zmień CV (PDF)") {
                pokazImporter = true
            }
            if let nazwa = magazyn.profil.cvNazwaPliku {
                HStack {
                    Text(nazwa).lineLimit(1)
                    Spacer()
                    Button("Usuń", role: .destructive) {
                        magazyn.profil.cvNazwaPliku = nil
                        magazyn.profil.cvTekst = nil
                        umiejetnosciZCV = []
                        komunikatCV = nil
                    }
                    .buttonStyle(.borderless)
                }
            }
            if let komunikatCV {
                Text(komunikatCV).foregroundStyle(.orange)
            }
            if !umiejetnosciZCV.isEmpty {
                Text("Z CV: " + umiejetnosciZCV.map(\.nazwa).joined(separator: ", "))
                    .foregroundStyle(.green)
            }
            TextField("Link do profilu LinkedIn (opcjonalnie)", text: $magazyn.profil.linkedin)
                .keyboardType(.URL)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
        } header: {
            Text("CV / LinkedIn")
        } footer: {
            Text("Profil LinkedIn możesz zapisać jako PDF (Więcej > Zapisz jako PDF) i dodać tutaj. Bez internetu nie pobierzemy go z linku.")
        }
    }

    private var sekcjaDostepnosc: some View {
        Section("Dostępność") {
            Picker("Transport", selection: $magazyn.profil.transport) {
                ForEach(Transport.allCases) { t in
                    Text(t.etykieta).tag(t)
                }
            }
            Stepper("Maks. \(magazyn.profil.maxGodzinDziennie) h dziennie",
                    value: $magazyn.profil.maxGodzinDziennie, in: 1...16)
            Toggle("Mogę dźwigać", isOn: $magazyn.profil.mozeDzwigac)
            Toggle("Mogę chodzić po schodach", isOn: $magazyn.profil.mozeChodzicPoSchodach)
        }
    }

    private var sekcjaZgoda: some View {
        Section {
            Toggle("Zgadzam się na przetwarzanie moich danych w celu koordynacji pomocy w czasie kryzysu",
                   isOn: $magazyn.profil.zgodaRodo)
        } header: {
            Text("Zgoda (wymagana)")
        }
    }

    private var sekcjaWysylka: some View {
        Section {
            TextField("Adres punktu koordynacji", text: $adresSerwera)
                .keyboardType(.URL)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
            Button {
                Task { await zapisz() }
            } label: {
                HStack {
                    Text("Zapisz się")
                    if wysylanie {
                        Spacer()
                        ProgressView()
                    }
                }
            }
            .disabled(wysylanie)
            if let komunikat {
                Text(komunikat).foregroundStyle(.red)
            }
        } header: {
            Text("Wysyłka")
        } footer: {
            Text("Adres laptopa koordynatora w tej samej sieci Wi-Fi, np. http://192.168.0.10:8000")
        }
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
