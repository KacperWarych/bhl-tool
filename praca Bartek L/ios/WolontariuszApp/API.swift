import Foundation

enum API {
    /// Wysyła profil na serwer: POST {adres}/wolontariusze
    static func wyslij(_ profil: ProfilWolontariusza, adres: String) async throws {
        var baza = adres.trimmingCharacters(in: .whitespacesAndNewlines)
        while baza.hasSuffix("/") { baza.removeLast() }
        guard let url = URL(string: baza + "/wolontariusze") else { throw URLError(.badURL) }

        var zadanie = URLRequest(url: url)
        zadanie.httpMethod = "POST"
        zadanie.setValue("application/json", forHTTPHeaderField: "Content-Type")
        zadanie.timeoutInterval = 30

        let koder = JSONEncoder()
        koder.keyEncodingStrategy = .convertToSnakeCase
        koder.dateEncodingStrategy = .iso8601
        zadanie.httpBody = try koder.encode(profil)

        let (dane, odpowiedz) = try await URLSession.shared.data(for: zadanie)
        let kod = (odpowiedz as? HTTPURLResponse)?.statusCode ?? -1
        guard (200..<300).contains(kod) else {
            let tresc = String(data: dane, encoding: .utf8) ?? ""
            throw NSError(domain: "API", code: kod, userInfo: [
                NSLocalizedDescriptionKey: "Serwer odrzucił zgłoszenie (\(kod)): \(tresc.prefix(200))"
            ])
        }
    }
}
