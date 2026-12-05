import Foundation

// Ten sam algorytm co agent/normalizacja.py. Zmieniasz jedno, zmień drugie.

struct Umiejetnosc: Codable, Identifiable {
    let id: String
    let nazwa: String
    let kategoria: String
    let wymagaWeryfikacji: Bool
    let synonimy: [String]
}

private struct KatalogPlik: Codable {
    let wersja: Int
    let umiejetnosci: [Umiejetnosc]
}

enum Normalizacja {
    static let stopwords: Set<String> = [
        "kurs", "kursu", "kursy", "szkolenie", "szkolenia", "certyfikat", "z", "w", "i", "oraz",
        "na", "do", "po", "nad", "mam", "jestem", "umiem", "znam", "posiadam", "jezyk", "jezyka",
        "the", "of", "a", "and", "in"
    ]

    /// "Kurs Pierwszej Pomocy!" -> ["pierwszej", "pomocy"]
    static func tokeny(_ tekst: String) -> [String] {
        var t = tekst.lowercased().replacingOccurrences(of: "ł", with: "l")
        t = t.folding(options: [.diacriticInsensitive], locale: Locale(identifier: "pl_PL"))
        let znaki: [Character] = t.unicodeScalars.map { CharacterSet.alphanumerics.contains($0) ? Character($0) : " " }
        return String(znaki)
            .split(separator: " ")
            .map(String.init)
            .filter { !stopwords.contains($0) }
    }

    /// Czy dwa tokeny to to samo słowo (odmiana albo literówka).
    static func pasuje(_ a: String, _ b: String) -> Bool {
        if a == b { return true }
        let minLen = min(a.count, b.count)
        if minLen <= 2 { return false }
        let p = zip(a, b).prefix(while: { $0 == $1 }).count
        if p >= 4 && p >= minLen - 2 { return true }          // pomoc / pomocy
        if minLen >= 5 && a.first == b.first {                // literówka, ale lekarz != dekarz
            return levenshtein(a, b) <= (minLen >= 9 ? 2 : 1)
        }
        return false
    }

    /// Wszystkie tokeny wzorca muszą wystąpić blisko siebie.
    static func zawiera(_ tokeny: [String], _ wzorzec: [String]) -> Bool {
        let okno = wzorzec.count + 2
        if tokeny.count <= okno {
            return wzorzec.allSatisfy { w in tokeny.contains { pasuje($0, w) } }
        }
        for start in 0...(tokeny.count - okno) {
            let fragment = tokeny[start..<(start + okno)]
            if wzorzec.allSatisfy({ w in fragment.contains { pasuje($0, w) } }) { return true }
        }
        return false
    }

    static func levenshtein(_ a: String, _ b: String) -> Int {
        let x = Array(a), y = Array(b)
        if x.isEmpty { return y.count }
        if y.isEmpty { return x.count }
        var poprzedni = Array(0...y.count)
        var biezacy = Array(repeating: 0, count: y.count + 1)
        for i in 1...x.count {
            biezacy[0] = i
            for j in 1...y.count {
                let koszt = x[i - 1] == y[j - 1] ? 0 : 1
                biezacy[j] = min(poprzedni[j] + 1, biezacy[j - 1] + 1, poprzedni[j - 1] + koszt)
            }
            swap(&poprzedni, &biezacy)
        }
        return poprzedni[y.count]
    }
}

final class KatalogUmiejetnosci {
    static let shared = KatalogUmiejetnosci()

    let umiejetnosci: [Umiejetnosc]
    let blad: String?
    private let wzorce: [(Umiejetnosc, [String])]

    private init() {
        var lista: [Umiejetnosc] = []
        var komunikat: String? = nil
        if let url = Bundle.main.url(forResource: "skills_catalog", withExtension: "json"),
           let dane = try? Data(contentsOf: url) {
            let dekoder = JSONDecoder()
            dekoder.keyDecodingStrategy = .convertFromSnakeCase
            do {
                lista = try dekoder.decode(KatalogPlik.self, from: dane).umiejetnosci
            } catch {
                komunikat = "Błąd w skills_catalog.json: \(error.localizedDescription)"
            }
        } else {
            komunikat = "Brak skills_catalog.json w projekcie. Dodaj plik do targetu apki."
        }
        umiejetnosci = lista
        blad = komunikat

        var w: [(Umiejetnosc, [String])] = []
        for u in lista {
            for s in u.synonimy + [u.nazwa] {
                let t = Normalizacja.tokeny(s)
                if !t.isEmpty { w.append((u, t)) }
            }
        }
        wzorce = w.sorted { $0.1.count > $1.1.count }
    }

    func znajdz(w tokeny: [String]) -> [Umiejetnosc] {
        guard !tokeny.isEmpty else { return [] }
        var wynik: [Umiejetnosc] = []
        var widziane = Set<String>()
        for (u, wzorzec) in wzorce where !widziane.contains(u.id) {
            if Normalizacja.zawiera(tokeny, wzorzec) {
                wynik.append(u)
                widziane.insert(u.id)
            }
        }
        return wynik
    }

    /// Dzieli tekst po przecinkach, średnikach i nowych liniach, rozpoznaje każdą frazę.
    func rozpoznaj(tekst: String) -> (rozpoznane: [RozpoznanaUmiejetnosc], nierozpoznane: [String]) {
        let frazy = tekst
            .split(whereSeparator: { ",;\n".contains($0) })
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }

        var rozpoznane: [RozpoznanaUmiejetnosc] = []
        var ids = Set<String>()
        var nierozpoznane: [String] = []
        for fraza in frazy {
            let trafienia = znajdz(w: Normalizacja.tokeny(fraza))
            if trafienia.isEmpty { nierozpoznane.append(fraza) }
            for u in trafienia where !ids.contains(u.id) {
                ids.insert(u.id)
                rozpoznane.append(RozpoznanaUmiejetnosc(id: u.id, nazwa: u.nazwa, zrodlo: fraza))
            }
        }
        return (rozpoznane, nierozpoznane)
    }

    /// Umiejętności znalezione w tekście CV.
    func zCV(_ tekst: String) -> [RozpoznanaUmiejetnosc] {
        znajdz(w: Normalizacja.tokeny(tekst)).map {
            RozpoznanaUmiejetnosc(id: $0.id, nazwa: $0.nazwa, zrodlo: "CV")
        }
    }
}
