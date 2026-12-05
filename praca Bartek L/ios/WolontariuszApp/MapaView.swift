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
        case .punkt: return .blue
        case .schron: return .green
        case .szpital: return .red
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
            VStack(spacing: 0) {
                Picker("Kategoria", selection: $kategoria) {
                    ForEach(KategoriaMiejsca.allCases) { k in Text(k.etykieta).tag(k) }
                }
                .pickerStyle(.segmented)
                .padding(.horizontal)
                .padding(.bottom, 8)

                mapa
                    .frame(height: 280)

                listaMiejsc
            }
            .navigationTitle("Mapa")
            .navigationBarTitleDisplayMode(.inline)
            .onAppear { lokalizacja.start() }
            .onDisappear { lokalizacja.stop() }
            .sheet(item: $wybrane) { m in
                SzczegolyMiejsca(miejsce: m, lokalizacja: lokalizacja)
                    .presentationDetents([.medium])
            }
        }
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
        List {
            if lokalizacja.pozycja == nil {
                Text(lokalizacja.status == .denied || lokalizacja.status == .restricted
                     ? "Brak zgody na lokalizację. Odległości liczone od centrum Warszawy. Włącz ją w Ustawieniach."
                     : "Szukam pozycji GPS… (działa bez internetu, pod gołym niebem szybciej)")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            ForEach(dane.bledy, id: \.self) { b in
                Text(b).foregroundStyle(.red).font(.footnote)
            }

            Section("Najbliższe: \(kategoria.etykieta.lowercased())") {
                ForEach(lista) { m in
                    Button { wybrane = m } label: {
                        WierszMiejsca(miejsce: m, od: punktOdniesienia, kierunekTelefonu: lokalizacja.kierunek)
                    }
                    .foregroundStyle(.primary)
                }
                if lista.isEmpty {
                    Text("Brak punktów w tej kategorii.").foregroundStyle(.secondary)
                }
            }

            Section {
                Text("Bez internetu podkład mapy może się nie wczytać, ale lista, odległość i strzałka działają. "
                     + "Przed kryzysem pobierz mapę Warszawy w Apple Maps (profil > Mapy offline), "
                     + "wtedy przycisk „Prowadź” działa też bez sieci.")
                if kategoria == .schron {
                    Text("Punkt schronienia z listy PSP nie gwarantuje, że miejsce jest otwarte. Słuchaj komunikatów służb.")
                }
                ForEach(dane.zrodla, id: \.self) { Text("Źródło: \($0)") }
            }
            .font(.caption)
            .foregroundStyle(.secondary)
        }
        .listStyle(.insetGrouped)
    }
}

struct WierszMiejsca: View {
    let miejsce: Miejsce
    let od: CLLocation
    let kierunekTelefonu: CLLocationDirection?

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: miejsce.kategoria.ikona)
                .foregroundStyle(miejsce.kategoria.kolor)
                .frame(width: 24)
            VStack(alignment: .leading, spacing: 2) {
                Text(miejsce.nazwa).lineLimit(1)
                if !miejsce.adres.isEmpty {
                    Text(miejsce.adres).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
                if !miejsce.opis.isEmpty {
                    Text(miejsce.opis).font(.caption2).foregroundStyle(.secondary)
                }
                if miejsce.przyklad {
                    Text("PRZYKŁAD, do zmiany przez koordynatora").font(.caption2).foregroundStyle(.orange)
                }
            }
            Spacer()
            VStack(spacing: 2) {
                StrzalkaKierunku(od: od, cel: miejsce.lokalizacja, kierunekTelefonu: kierunekTelefonu)
                Text(Nawigacja.odleglosc(od.distance(from: miejsce.lokalizacja)))
                    .font(.caption.monospacedDigit())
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
            .foregroundStyle(.blue)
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
        VStack(spacing: 16) {
            Label(miejsce.nazwa, systemImage: miejsce.kategoria.ikona)
                .font(.title3.bold())
                .foregroundStyle(miejsce.kategoria.kolor)
                .multilineTextAlignment(.center)
            if !miejsce.adres.isEmpty { Text(miejsce.adres) }
            if !miejsce.opis.isEmpty { Text(miejsce.opis).foregroundStyle(.secondary) }

            StrzalkaKierunku(od: od, cel: miejsce.lokalizacja, kierunekTelefonu: lokalizacja.kierunek)
                .font(.system(size: 64))
            Text("\(Nawigacja.odleglosc(dystans)) na \(Nawigacja.strona(azymut)), pieszo ok. \(Nawigacja.czasPieszo(dystans))")
                .multilineTextAlignment(.center)

            Button {
                let cel = MKMapItem(placemark: MKPlacemark(coordinate: miejsce.wspolrzedne))
                cel.name = miejsce.nazwa
                _ = cel.openInMaps(launchOptions: [MKLaunchOptionsDirectionsModeKey: MKLaunchOptionsDirectionsModeWalking])
            } label: {
                Label("Prowadź w Apple Maps", systemImage: "figure.walk")
                    .frame(maxWidth: .infinity)
            }
            .buttonStyle(.borderedProminent)

            Text("Bez internetu prowadzenie działa, jeśli wcześniej pobrano mapę Warszawy offline w Apple Maps.")
                .font(.caption)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
        }
        .padding()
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
