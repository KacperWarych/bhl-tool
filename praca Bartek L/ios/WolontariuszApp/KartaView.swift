import SwiftUI
import UIKit
import CoreImage
import CoreImage.CIFilterBuiltins

/// Zawartość kodu QR. Krótkie klucze, żeby kod był mały i łatwy do zeskanowania.
/// Format: {"v":1,"id":"UUID","n":"Imię Nazwisko","t":"+48...","d":"Dzielnica","s":["pierwsza_pomoc",...]}
struct KodQR: Codable {
    let v: Int
    let id: String
    let n: String
    let t: String
    let d: String
    let s: [String]

    init(profil: ProfilWolontariusza) {
        v = 1
        id = profil.id
        n = "\(profil.imie) \(profil.nazwisko)".trimmingCharacters(in: .whitespaces)
        t = profil.telefon
        d = profil.dzielnica
        s = profil.umiejetnosci.map(\.id)
    }

    var json: String {
        let koder = JSONEncoder()
        koder.outputFormatting = [.withoutEscapingSlashes]
        guard let dane = try? koder.encode(self) else { return "{}" }
        return String(decoding: dane, as: UTF8.self)
    }
}

/// Zakładka "Moja karta": kod QR do check-inu w punkcie.
@MainActor
struct KartaView: View {
    @EnvironmentObject var magazyn: MagazynProfilu

    var body: some View {
        NavigationStack {
            Group {
                if magazyn.profil.dataZapisu == nil {
                    VStack(spacing: 12) {
                        Image(systemName: "qrcode")
                            .font(.system(size: 60))
                            .foregroundStyle(.secondary)
                        Text("Najpierw zapisz się w zakładce Zapis")
                            .font(.headline)
                            .multilineTextAlignment(.center)
                    }
                    .padding()
                } else {
                    karta
                }
            }
            .navigationTitle("Moja karta")
        }
    }

    private var karta: some View {
        let profil = magazyn.profil
        return ScrollView {
            VStack(spacing: 16) {
                if let obraz = Self.generujQR(KodQR(profil: profil).json) {
                    Image(uiImage: obraz)
                        .interpolation(.none)
                        .resizable()
                        .scaledToFit()
                        .frame(maxWidth: 320)
                        .padding(12)
                        .background(Color.white)
                        .clipShape(RoundedRectangle(cornerRadius: 12))
                } else {
                    Text("Nie udało się wygenerować kodu QR.").foregroundStyle(.red)
                }

                Text("\(profil.imie) \(profil.nazwisko)")
                    .font(.title2.bold())

                if !profil.umiejetnosci.isEmpty {
                    VStack(alignment: .leading, spacing: 4) {
                        ForEach(profil.umiejetnosci) { u in
                            Label(u.nazwa, systemImage: "checkmark.circle")
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }

                Label(profil.wyslano ? "Wysłano do punktu koordynacji" : "Zapisano tylko w telefonie",
                      systemImage: profil.wyslano ? "checkmark.icloud" : "iphone")
                    .foregroundStyle(profil.wyslano ? Color.green : Color.orange)

                Text("Pokaż ten kod w punkcie. Działa bez internetu. Zrób zrzut ekranu na wypadek rozładowanego telefonu.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
            }
            .padding()
        }
    }

    /// Kod QR z tekstu: korekcja błędów "M", skalowanie x10 (ostre piksele po interpolation(.none)).
    static func generujQR(_ tekst: String) -> UIImage? {
        let filtr = CIFilter.qrCodeGenerator()
        filtr.message = Data(tekst.utf8)
        filtr.correctionLevel = "M"
        guard let wynik = filtr.outputImage?.transformed(by: CGAffineTransform(scaleX: 10, y: 10)),
              let cg = CIContext().createCGImage(wynik, from: wynik.extent) else { return nil }
        return UIImage(cgImage: cg)
    }
}
