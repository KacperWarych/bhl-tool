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
            ZStack {
                TloLilit()
                if magazyn.profil.dataZapisu == nil {
                    pusto
                } else {
                    karta
                }
            }
            .toolbar(.hidden, for: .navigationBar)
        }
    }

    private var pusto: some View {
        VStack(spacing: 18) {
            ZStack {
                Circle()
                    .fill(RadialGradient(colors: [Motyw.pomarancz.opacity(0.35), .clear],
                                         center: .center, startRadius: 0, endRadius: 80))
                    .frame(width: 160, height: 160)
                Image(systemName: "qrcode")
                    .font(.system(size: 56, weight: .ultraLight))
                    .foregroundStyle(Motyw.gradientNaglowka)
            }
            Text("Tu pojawi się Twoja karta")
                .font(.system(size: 24, weight: .light))
                .foregroundStyle(Motyw.gradientNaglowka)
            Text("Najpierw zapisz się w zakładce Zapis.")
                .font(.system(size: 15))
                .foregroundStyle(Motyw.tekst)
        }
        .multilineTextAlignment(.center)
        .padding(32)
    }

    private var karta: some View {
        let profil = magazyn.profil
        return ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                NaglowekEkranu(etykieta: "Karta wolontariusza",
                               tytul: "\(profil.imie) \(profil.nazwisko)",
                               podtytul: profil.dzielnica.isEmpty ? nil : profil.dzielnica)

                // Kod QR na białym tle w ciemnej karcie z poświatą: skaner potrzebuje kontrastu.
                VStack(spacing: 14) {
                    if let obraz = Self.generujQR(KodQR(profil: profil).json) {
                        Image(uiImage: obraz)
                            .interpolation(.none)
                            .resizable()
                            .scaledToFit()
                            .padding(14)
                            .background(Color.white)
                            .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
                            .shadow(color: Motyw.pomarancz.opacity(0.35), radius: 30, x: 0, y: 10)
                            .frame(maxWidth: 300)
                    } else {
                        Komunikat(tekst: "Nie udało się wygenerować kodu QR.", rodzaj: .blad)
                    }
                    HStack(spacing: 8) {
                        Circle()
                            .fill(profil.wyslano ? Motyw.zielony : Motyw.pomaranczJasny)
                            .frame(width: 7, height: 7)
                        Text(profil.wyslano ? "Wysłano do punktu koordynacji" : "Zapisano tylko w telefonie")
                            .font(.system(size: 12, weight: .medium, design: .monospaced))
                            .foregroundStyle(profil.wyslano ? Motyw.zielony : Motyw.pomaranczJasny)
                    }
                }
                .frame(maxWidth: .infinity)
                .karta(promien: 24, wypelnienie: 22)

                if !profil.umiejetnosci.isEmpty {
                    VStack(alignment: .leading, spacing: 12) {
                        EtykietaSekcji(tekst: "Umiejętności")
                        UkladChipow {
                            ForEach(profil.umiejetnosci) { u in
                                Chip(tekst: u.nazwa, ikona: "checkmark")
                            }
                        }
                    }
                    .karta()
                }

                Komunikat(tekst: "Pokaż ten kod w punkcie. Działa bez internetu. Zrób zrzut ekranu na wypadek rozładowanego telefonu.")
                    .padding(.horizontal, 4)
            }
            .padding(.horizontal, 20)
            .padding(.bottom, 32)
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
