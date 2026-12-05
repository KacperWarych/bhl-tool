import Foundation

enum Transport: String, Codable, CaseIterable, Identifiable {
    case pieszo, rower, samochod, komunikacja

    var id: String { rawValue }

    var etykieta: String {
        switch self {
        case .pieszo: return "Pieszo"
        case .rower: return "Rower"
        case .samochod: return "Samochód"
        case .komunikacja: return "Komunikacja miejska"
        }
    }
}

struct RozpoznanaUmiejetnosc: Codable, Hashable, Identifiable {
    let id: String      // id z skills_catalog.json, np. "pierwsza_pomoc"
    let nazwa: String
    let zrodlo: String  // co wpisał użytkownik albo "CV"
}

/// Profil wolontariusza. Wysyłany na serwer jako JSON w snake_case
/// (np. maxGodzinDziennie -> max_godzin_dziennie), patrz README.
struct ProfilWolontariusza: Codable {
    var id: String = UUID().uuidString
    var imie: String = ""
    var nazwisko: String = ""
    var telefon: String = ""
    var dzielnica: String = ""
    var transport: Transport = .pieszo
    var maxGodzinDziennie: Int = 6
    var mozeDzwigac: Bool = true
    var mozeChodzicPoSchodach: Bool = true
    var umiejetnosciWpisane: String = ""
    var umiejetnosci: [RozpoznanaUmiejetnosc] = []
    var nierozpoznane: [String] = []
    var linkedin: String = ""
    var cvNazwaPliku: String? = nil
    var cvTekst: String? = nil
    var zgodaRodo: Bool = false
    var dataZapisu: Date? = nil
    var wyslano: Bool = false
}

/// Trzyma profil w pamięci telefonu (UserDefaults), więc nic nie ginie po zamknięciu apki.
@MainActor
final class MagazynProfilu: ObservableObject {
    private let klucz = "profil_wolontariusza"

    @Published var profil: ProfilWolontariusza {
        didSet { zapisz() }
    }

    init() {
        if let dane = UserDefaults.standard.data(forKey: klucz),
           let p = try? JSONDecoder().decode(ProfilWolontariusza.self, from: dane) {
            profil = p
        } else {
            profil = ProfilWolontariusza()
        }
    }

    private func zapisz() {
        if let dane = try? JSONEncoder().encode(profil) {
            UserDefaults.standard.set(dane, forKey: klucz)
        }
    }
}
