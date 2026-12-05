import SwiftUI
import MapKit
import CoreLocation

// Zakładka "Mapa": punkty koordynacji (gdzie stoi laptop koordynatora), schrony i szpitale.
// Wszystkie punkty są w apce (pliki JSON z shared/mapa), więc lista, odległości i strzałka kierunku
// działają bez internetu (GPS działa bez sieci). Podkład mapy Apple bez internetu może się nie wczytać:
// dlatego jest lista z odległością i strzałką oraz przycisk prowadzenia w Apple Maps (działa offline,
// jeśli ktoś wcześniej pobrał mapę Warszawy w Apple Maps: profil > Mapy offline).

// MARK: - Dane

enum KategoriaMiejsca: String, CaseIterable, Identifiable {
    case punkt, schron, szpital
    var id: String { rawValue }

    var etykieta: String {
        switch self {
        case .punkt: return "Punkty pomocy"
        case .schron: return "Schrony"
        case .szpital: return "Szpitale"
        }
    }

    var ikona: String {
        switch self {
        case .punkt: return "person.3.fill"
        case .schron: return "shield.lefthalf.filled"
        case .szpital: return "cross.case.fill"
        }
    }

    var kolor: Color {
        switch self {
        case .punkt: return Motyw.pomarancz
        case .schron: return Motyw.zielony
        case .szpital: return Motyw.czerwony
        }
    }
}

struct Miejsce: Identifiable, Hashable {
    let id: String
    let kategoria: KategoriaMiejsca
    let nazwa: String
    let adres: String
    let opis: String          // dostępność schronu, SOR, godziny punktu
    let lat: Double
    let lon: Double
    var przyklad = false

    var wspolrzedne: CLLocationCoordinate2D { .init(latitude: lat, longitude: lon) }
    var lokalizacja: CLLocation { .init(latitude: lat, longitude: lon) }
}

/// Wczytuje punkty z plików JSON dołączonych do apki (Target Membership!).
final class DaneMapy {
    static let shared = DaneMapy()

    let miejsca: [KategoriaMiejsca: [Miejsce]]
    let zrodla: [String]
    let bledy: [String]

    private init() {
        var m: [KategoriaMiejsca: [Miejsce]] = [:]
        var z: [String] = []
        var b: [String] = []

        func wczytaj(_ plik: String) -> [String: Any]? {
            guard let url = Bundle.main.url(forResource: plik, withExtension: "json")
                    ?? Bundle.main.url(forResource: plik, withExtension: "json", subdirectory: "mapa"),
                  let dane = try? Data(contentsOf: url),
                  let obj = try? JSONSerialization.jsonObject(with: dane) as? [String: Any] else {
                b.append("Brak lub błąd pliku \(plik).json (dodaj go do targetu apki).")
                return nil
            }
            if let zr = obj["zrodlo"] as? String {
                z.append(zr + ((obj["licencja"] as? String).map { ", licencja \($0)" } ?? ""))
            }
            return obj
        }

        if let obj = wczytaj("punkty_koordynacji"), let punkty = obj["punkty"] as? [[String: Any]] {
            m[.punkt] = punkty.compactMap { p in
                guard let id = p["id"] as? String, let lat = p["lat"] as? Double, let lon = p["lon"] as? Double else { return nil }
                return Miejsce(id: id, kategoria: .punkt, nazwa: p["nazwa"] as? String ?? "Punkt pomocy",
                               adres: p["adres"] as? String ?? "", opis: p["godziny"] as? String ?? "",
                               lat: lat, lon: lon, przyklad: p["przyklad"] as? Bool ?? false)
            }
        }
        // Schrony: [id, lat, lon, adres, dostepnosc C/G/Z]
        if let obj = wczytaj("schrony_warszawa"), let punkty = obj["punkty"] as? [[Any]] {
            let opisy = ["C": "Dostępny całodobowo", "G": "Dostępny w określonych godzinach", "Z": "Dostępny na żądanie"]
            m[.schron] = punkty.compactMap { p in
                guard p.count >= 5, let id = p[0] as? String, let lat = p[1] as? Double, let lon = p[2] as? Double else { return nil }
                let adres = p[3] as? String ?? ""
                return Miejsce(id: id, kategoria: .schron, nazwa: "Miejsce schronienia", adres: adres,
                               opis: opisy[p[4] as? String ?? "Z"] ?? "", lat: lat, lon: lon)
            }
        }
        // Szpitale: [id, lat, lon, nazwa, adres, sor]
        if let obj = wczytaj("szpitale_warszawa"), let punkty = obj["punkty"] as? [[Any]] {
            m[.szpital] = punkty.compactMap { p in
                guard p.count >= 6, let id = p[0] as? String, let lat = p[1] as? Double, let lon = p[2] as? Double else { return nil }
                let sor = p[5] as? Bool ?? false
                return Miejsce(id: id, kategoria: .szpital, nazwa: p[3] as? String ?? "Szpital",
                               adres: p[4] as? String ?? "", opis: sor ? "SOR (wg OpenStreetMap)" : "",
                               lat: lat, lon: lon)
            }
        }
        miejsca = m
        zrodla = z
        bledy = b
    }

    /// Najbliższe miejsca danej kategorii (prosty sort; 7,5 tys. schronów to ułamek sekundy).
    func najblizsze(_ kategoria: KategoriaMiejsca, od punkt: CLLocation, limit: Int) -> [Miejsce] {
        (miejsca[kategoria] ?? [])
            .map { ($0, $0.lokalizacja.distance(from: punkt)) }
            .sorted { $0.1 < $1.1 }
            .prefix(limit)
            .map(\.0)
    }
}

// MARK: - Lokalizacja (GPS i kompas działają bez internetu)

@MainActor
final class Lokalizacja: NSObject, ObservableObject, CLLocationManagerDelegate {
    @Published var pozycja: CLLocation?
    @Published var kierunek: CLLocationDirection?   // dokąd patrzy telefon, stopnie od północy
    @Published var status: CLAuthorizationStatus = .notDetermined

    private let menedzer = CLLocationManager()

    override init() {
        super.init()
        menedzer.delegate = self
        menedzer.desiredAccuracy = kCLLocationAccuracyNearestTenMeters
        menedzer.distanceFilter = 10     // metry: nie przeliczamy listy przy każdym drgnięciu
        menedzer.headingFilter = 5       // stopnie
        status = menedzer.authorizationStatus
    }

    func start() {
        if menedzer.authorizationStatus == .notDetermined {
            menedzer.requestWhenInUseAuthorization()
        }
        menedzer.startUpdatingLocation()
        if CLLocationManager.headingAvailable() { menedzer.startUpdatingHeading() }
    }

    func stop() {
        menedzer.stopUpdatingLocation()
        menedzer.stopUpdatingHeading()
    }

    nonisolated func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        guard let ostatnia = locations.last else { return }
        Task { @MainActor in self.pozycja = ostatnia }
    }

    nonisolated func locationManager(_ manager: CLLocationManager, didUpdateHeading newHeading: CLHeading) {
        let k = newHeading.trueHeading >= 0 ? newHeading.trueHeading : newHeading.magneticHeading
        Task { @MainActor in self.kierunek = k }
    }

    nonisolated func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        let s = manager.authorizationStatus
        Task { @MainActor in
            self.status = s
            if s == .authorizedWhenInUse || s == .authorizedAlways { self.start() }
        }
    }

    nonisolated func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {}
}

// MARK: - Widok

@MainActor
struct MapaView: View {
    @StateObject private var lokalizacja = Lokalizacja()
    @State private var kategoria: KategoriaMiejsca = .punkt
    @State private var wybrane: Miejsce?
    @State private var kamera: MapCameraPosition = .region(MKCoordinateRegion(
        center: MapaView.centrumWarszawy.coordinate,
        span: MKCoordinateSpan(latitudeDelta: 0.12, longitudeDelta: 0.12)))

    static let centrumWarszawy = CLLocation(latitude: 52.2297, longitude: 21.0122)
    private let dane = DaneMapy.shared

    /// Skąd liczymy odległości: z GPS, a bez zgody na lokalizację z centrum Warszawy.
    private var punktOdniesienia: CLLocation { lokalizacja.pozycja ?? Self.centrumWarszawy }

    private var lista: [Miejsce] {
        dane.najblizsze(kategoria, od: punktOdniesienia, limit: kategoria == .schron ? 15 : 10)
    }

    var body: some View {
        NavigationStack {
            ZStack {
                TloLilit()
                ScrollView {
                    VStack(alignment: .leading, spacing: 16) {
                        NaglowekEkranu(etykieta: "Mapa offline",
                                       tytul: "Najbliższa pomoc",
                                       podtytul: "Punkty pomocy, schrony i szpitale są w telefonie. GPS działa bez internetu.")
                        wyborKategorii
                        mapa
                            .frame(height: 260)
                            .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
                            .overlay(RoundedRectangle(cornerRadius: 20, style: .continuous)
                                .stroke(Motyw.liniaMocna, lineWidth: 1))
                        listaMiejsc
                    }
                    .padding(.horizontal, 20)
                    .padding(.bottom, 32)
                }
            }
            .toolbar(.hidden, for: .navigationBar)
            .onAppear { lokalizacja.start() }
            .onDisappear { lokalizacja.stop() }
            .sheet(item: $wybrane) { m in
                SzczegolyMiejsca(miejsce: m, lokalizacja: lokalizacja)
                    .presentationDetents([.medium, .large])
                    .presentationBackground(Motyw.panel)
                    .presentationDragIndicator(.visible)
            }
        }
    }

    private var wyborKategorii: some View {
        HStack(spacing: 6) {
            ForEach(KategoriaMiejsca.allCases) { k in
                let wybrana = kategoria == k
                Button {
                    withAnimation(.easeOut(duration: 0.2)) { kategoria = k }
                } label: {
                    HStack(spacing: 6) {
                        Image(systemName: k.ikona).font(.system(size: 12))
                        Text(k.etykieta).lineLimit(1).minimumScaleFactor(0.8)
                    }
                    .font(.system(size: 13, weight: wybrana ? .semibold : .regular))
                    .foregroundStyle(wybrana ? Motyw.cieply : Motyw.tekst)
                    .padding(.vertical, 10)
                    .frame(maxWidth: .infinity)
                    .background(Capsule().fill(wybrana ? Motyw.braz : Color.clear))
                    .overlay(Capsule().stroke(wybrana ? k.kolor.opacity(0.6) : Color.clear, lineWidth: 1))
                }
                .buttonStyle(.plain)
            }
        }
        .padding(4)
        .background(Capsule().fill(Motyw.panel))
        .overlay(Capsule().stroke(Motyw.linia, lineWidth: 1))
    }

    private var mapa: some View {
        Map(position: $kamera, selection: $wybrane) {
            UserAnnotation()
            ForEach(lista) { m in
                Marker(m.nazwa, systemImage: m.kategoria.ikona, coordinate: m.wspolrzedne)
                    .tint(m.kategoria.kolor)
                    .tag(m)
            }
        }
        .mapControls {
            MapUserLocationButton()
            MapCompass()
        }
    }

    private var listaMiejsc: some View {
        VStack(alignment: .leading, spacing: 12) {
            if lokalizacja.pozycja == nil {
                Komunikat(tekst: lokalizacja.status == .denied || lokalizacja.status == .restricted
                          ? "Brak zgody na lokalizację. Odległości liczone od centrum Warszawy. Włącz ją w Ustawieniach."
                          : "Szukam pozycji GPS… (działa bez internetu, pod gołym niebem szybciej)",
                          rodzaj: .ostrzezenie)
            }
            ForEach(dane.bledy, id: \.self) { b in
                Komunikat(tekst: b, rodzaj: .blad)
            }

            EtykietaSekcji(tekst: "Najbliższe · \(kategoria.etykieta)")
                .padding(.top, 4)

            VStack(spacing: 0) {
                ForEach(Array(lista.enumerated()), id: \.element.id) { i, m in
                    if i > 0 {
                        Rectangle().fill(Motyw.linia).frame(height: 1).padding(.leading, 56)
                    }
                    Button { wybrane = m } label: {
                        WierszMiejsca(miejsce: m, od: punktOdniesienia, kierunekTelefonu: lokalizacja.kierunek)
                            .padding(.vertical, 12)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
                if lista.isEmpty {
                    Text("Brak punktów w tej kategorii.")
                        .foregroundStyle(Motyw.tekst)
                        .padding(.vertical, 12)
                }
            }
            .karta(wypelnienie: 14)

            VStack(alignment: .leading, spacing: 8) {
                Text("Bez internetu podkład mapy może się nie wczytać, ale lista, odległość i strzałka działają. "
                     + "Przed kryzysem pobierz mapę Warszawy w Apple Maps (profil > Mapy offline), "
                     + "wtedy przycisk „Prowadź” działa też bez sieci.")
                if kategoria == .schron {
                    Text("Punkt schronienia z listy PSP nie gwarantuje, że miejsce jest otwarte. Słuchaj komunikatów służb.")
                        .foregroundStyle(Motyw.pomaranczJasny)
                }
                ForEach(dane.zrodla, id: \.self) { Text("Źródło: \($0)") }
            }
            .font(.system(size: 12))
            .foregroundStyle(Motyw.wyciszony)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, 4)
        }
    }
}

struct WierszMiejsca: View {
    let miejsce: Miejsce
    let od: CLLocation
    let kierunekTelefonu: CLLocationDirection?

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: miejsce.kategoria.ikona)
                .font(.system(size: 15))
                .foregroundStyle(miejsce.kategoria.kolor)
                .frame(width: 40, height: 40)
                .background(Circle().fill(miejsce.kategoria.kolor.opacity(0.12)))
                .overlay(Circle().stroke(miejsce.kategoria.kolor.opacity(0.3), lineWidth: 1))
            VStack(alignment: .leading, spacing: 3) {
                Text(miejsce.nazwa)
                    .font(.system(size: 15, weight: .medium))
                    .foregroundStyle(Motyw.krem)
                    .lineLimit(1)
                if !miejsce.adres.isEmpty {
                    Text(miejsce.adres).font(.system(size: 12)).foregroundStyle(Motyw.tekst).lineLimit(1)
                }
                if !miejsce.opis.isEmpty {
                    Text(miejsce.opis).font(.system(size: 11)).foregroundStyle(Motyw.wyciszony)
                }
                if miejsce.przyklad {
                    Text("PRZYKŁAD · do zmiany przez koordynatora")
                        .font(.system(size: 10, weight: .medium, design: .monospaced))
                        .foregroundStyle(Motyw.pomaranczJasny)
                }
            }
            Spacer(minLength: 8)
            VStack(spacing: 4) {
                StrzalkaKierunku(od: od, cel: miejsce.lokalizacja, kierunekTelefonu: kierunekTelefonu)
                    .font(.system(size: 16))
                Text(Nawigacja.odleglosc(od.distance(from: miejsce.lokalizacja)))
                    .font(.system(size: 12, weight: .medium, design: .monospaced))
                    .foregroundStyle(Motyw.cieply)
            }
        }
    }
}

/// Strzałka pokazuje, w którą stronę iść. Z kompasem obraca się razem z telefonem,
/// bez kompasu pokazuje kierunek względem północy (góra = północ).
struct StrzalkaKierunku: View {
    let od: CLLocation
    let cel: CLLocation
    let kierunekTelefonu: CLLocationDirection?

    var body: some View {
        let azymut = Nawigacja.azymut(od: od.coordinate, cel: cel.coordinate)
        Image(systemName: "location.north.fill")
            .rotationEffect(.degrees(azymut - (kierunekTelefonu ?? 0)))
            .foregroundStyle(Motyw.pomaranczJasny)
            .accessibilityLabel("Kierunek: \(Nawigacja.strona(azymut))")
    }
}

@MainActor
struct SzczegolyMiejsca: View {
    let miejsce: Miejsce
    @ObservedObject var lokalizacja: Lokalizacja

    var body: some View {
        let od = lokalizacja.pozycja ?? MapaView.centrumWarszawy
        let dystans = od.distance(from: miejsce.lokalizacja)
        let azymut = Nawigacja.azymut(od: od.coordinate, cel: miejsce.wspolrzedne)
        ScrollView {
            VStack(spacing: 18) {
                Chip(tekst: miejsce.kategoria.etykieta, ikona: miejsce.kategoria.ikona,
                     kolor: miejsce.kategoria.kolor, tlo: miejsce.kategoria.kolor.opacity(0.12))
                    .padding(.top, 24)
                Text(miejsce.nazwa)
                    .font(.system(size: 26, weight: .light))
                    .foregroundStyle(Motyw.gradientNaglowka)
                    .multilineTextAlignment(.center)
                if !miejsce.adres.isEmpty {
                    Text(miejsce.adres).font(.system(size: 15)).foregroundStyle(Motyw.cieply)
                }
                if !miejsce.opis.isEmpty {
                    Text(miejsce.opis).font(.system(size: 13)).foregroundStyle(Motyw.tekst)
                }

                ZStack {
                    Circle()
                        .fill(RadialGradient(colors: [Motyw.pomarancz.opacity(0.3), .clear],
                                             center: .center, startRadius: 0, endRadius: 70))
                    Circle().stroke(Motyw.liniaMocna, lineWidth: 1).padding(18)
                    StrzalkaKierunku(od: od, cel: miejsce.lokalizacja, kierunekTelefonu: lokalizacja.kierunek)
                        .font(.system(size: 48))
                }
                .frame(width: 140, height: 140)

                HStack(spacing: 0) {
                    daneLiczba(Nawigacja.odleglosc(dystans), "odległość")
                    Rectangle().fill(Motyw.linia).frame(width: 1, height: 36)
                    daneLiczba(Nawigacja.czasPieszo(dystans), "pieszo")
                }
                Text("Kierunek: \(Nawigacja.strona(azymut))")
                    .font(.system(size: 13))
                    .foregroundStyle(Motyw.tekst)

                Button {
                    let cel = MKMapItem(placemark: MKPlacemark(coordinate: miejsce.wspolrzedne))
                    cel.name = miejsce.nazwa
                    _ = cel.openInMaps(launchOptions: [MKLaunchOptionsDirectionsModeKey: MKLaunchOptionsDirectionsModeWalking])
                } label: {
                    Label("Prowadź w Apple Maps", systemImage: "figure.walk")
                }
                .buttonStyle(PrzyciskGlownyStyl())

                Text("Bez internetu prowadzenie działa, jeśli wcześniej pobrano mapę Warszawy offline w Apple Maps.")
                    .font(.system(size: 12))
                    .foregroundStyle(Motyw.wyciszony)
                    .multilineTextAlignment(.center)
            }
            .padding(.horizontal, 24)
            .padding(.bottom, 24)
        }
        .background(TloLilit())
    }

    private func daneLiczba(_ wartosc: String, _ podpis: String) -> some View {
        VStack(spacing: 2) {
            Text(wartosc)
                .font(.system(size: 22, weight: .light).monospacedDigit())
                .foregroundStyle(Motyw.krem)
            Text(podpis.uppercased())
                .font(.system(size: 10, weight: .medium, design: .monospaced))
                .tracking(1.2)
                .foregroundStyle(Motyw.wyciszony)
        }
        .frame(maxWidth: .infinity)
    }
}

enum Nawigacja {
    /// Azymut w stopniach (0 = północ, 90 = wschód).
    static func azymut(od a: CLLocationCoordinate2D, cel b: CLLocationCoordinate2D) -> Double {
        let f1 = a.latitude * .pi / 180, f2 = b.latitude * .pi / 180
        let dl = (b.longitude - a.longitude) * .pi / 180
        let y = sin(dl) * cos(f2)
        let x = cos(f1) * sin(f2) - sin(f1) * cos(f2) * cos(dl)
        return (atan2(y, x) * 180 / .pi + 360).truncatingRemainder(dividingBy: 360)
    }

    static func strona(_ azymut: Double) -> String {
        let nazwy = ["północ", "północny wschód", "wschód", "południowy wschód",
                     "południe", "południowy zachód", "zachód", "północny zachód"]
        return nazwy[Int((azymut + 22.5) / 45) % 8]
    }

    static func odleglosc(_ metry: CLLocationDistance) -> String {
        metry < 1000 ? "\(Int((metry / 10).rounded()) * 10) m" : String(format: "%.1f km", metry / 1000)
    }

    /// Ok. 4,5 km/h, w linii prostej, więc realnie trochę dłużej.
    static func czasPieszo(_ metry: CLLocationDistance) -> String {
        let minuty = max(1, Int((metry / 75).rounded()))
        return minuty < 60 ? "\(minuty) min" : "\(minuty / 60) h \(minuty % 60) min"
    }
}
