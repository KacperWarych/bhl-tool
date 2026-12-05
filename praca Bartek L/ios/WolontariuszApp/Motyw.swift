import SwiftUI

// Motyw Lilit: ciemny, ciepły, z pomarańczową poświatą.
// Ciemne tło oszczędza baterię na ekranach OLED, co w blackoucie ma znaczenie.

extension Color {
    init(hex: UInt32, alpha: Double = 1) {
        self.init(.sRGB,
                  red: Double((hex >> 16) & 0xFF) / 255,
                  green: Double((hex >> 8) & 0xFF) / 255,
                  blue: Double(hex & 0xFF) / 255,
                  opacity: alpha)
    }
}

enum Motyw {
    // Tła
    static let tlo = Color(hex: 0x0A0A0A)
    static let panel = Color(hex: 0x0C0A09)
    static let karta = Color(hex: 0x14100D)
    static let brazCiemny = Color(hex: 0x1F140C)
    static let braz = Color(hex: 0x3C2B20)

    // Akcenty
    static let pomarancz = Color(hex: 0xEB670F)
    static let pomaranczJasny = Color(hex: 0xFF9D6B)
    static let zielony = Color(hex: 0x22C55E)
    static let czerwony = Color(hex: 0xF0614D)

    // Tekst
    static let krem = Color(hex: 0xFFF8F3)
    static let cieply = Color(hex: 0xFFE8D9)
    static let tekst = Color(hex: 0xA3948B)
    static let wyciszony = Color(hex: 0x8A7D74)

    // Linie
    static let linia = Color(hex: 0xFFF0E6, alpha: 0.09)
    static let liniaMocna = Color(hex: 0xFFF0E6, alpha: 0.16)

    static let gradientNaglowka = LinearGradient(colors: [krem, cieply.opacity(0.7)],
                                                 startPoint: .top, endPoint: .bottom)

    /// Delikatna pomarańczowa poświata w rogu karty.
    static let gradientKarty = LinearGradient(
        stops: [.init(color: pomarancz.opacity(0), location: 0.35),
                .init(color: pomarancz.opacity(0.14), location: 0.95)],
        startPoint: .topLeading, endPoint: .bottomTrailing)
}

// MARK: - Tło ekranu

struct TloLilit: View {
    var body: some View {
        ZStack {
            Motyw.tlo
            RadialGradient(colors: [Motyw.pomarancz.opacity(0.32), Motyw.pomarancz.opacity(0.08), .clear],
                           center: .top, startRadius: 0, endRadius: 460)
            RadialGradient(colors: [Color(hex: 0x733B15, alpha: 0.18), .clear],
                           center: .bottomTrailing, startRadius: 0, endRadius: 380)
        }
        .ignoresSafeArea()
    }
}

// MARK: - Karta

struct KartaStyl: ViewModifier {
    var promien: CGFloat = 18
    var wypelnienie: CGFloat = 16

    func body(content: Content) -> some View {
        content
            .padding(wypelnienie)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                ZStack {
                    Motyw.karta
                    Motyw.gradientKarty
                }
            )
            .clipShape(RoundedRectangle(cornerRadius: promien, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: promien, style: .continuous)
                    .stroke(Motyw.linia, lineWidth: 1)
            )
    }
}

extension View {
    func karta(promien: CGFloat = 18, wypelnienie: CGFloat = 16) -> some View {
        modifier(KartaStyl(promien: promien, wypelnienie: wypelnienie))
    }

    /// Ciemne pole tekstowe z cienką obwódką.
    func poleLilit() -> some View {
        self
            .padding(.horizontal, 14)
            .padding(.vertical, 12)
            .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Motyw.panel))
            .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(Motyw.liniaMocna, lineWidth: 1))
            .foregroundStyle(Motyw.krem)
            .tint(Motyw.pomarancz)
    }
}

// MARK: - Teksty

/// Mała etykieta nad sekcją: wersaliki, czcionka o stałej szerokości.
struct EtykietaSekcji: View {
    let tekst: String
    var kolor: Color = Motyw.pomaranczJasny

    var body: some View {
        Text(tekst.uppercased())
            .font(.system(size: 11, weight: .medium, design: .monospaced))
            .tracking(1.4)
            .foregroundStyle(kolor)
    }
}

/// Nagłówek ekranu: etykieta w pigułce, duży lekki tytuł z gradientem, podtytuł.
struct NaglowekEkranu: View {
    let etykieta: String
    let tytul: String
    var podtytul: String? = nil

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Chip(tekst: etykieta)
            Text(tytul)
                .font(.system(size: 34, weight: .light))
                .tracking(-0.8)
                .foregroundStyle(Motyw.gradientNaglowka)
                .fixedSize(horizontal: false, vertical: true)
            if let podtytul {
                Text(podtytul)
                    .font(.system(size: 15))
                    .foregroundStyle(Motyw.tekst)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.top, 8)
    }
}

// MARK: - Chip (pigułka)

struct Chip: View {
    let tekst: String
    var ikona: String? = nil
    var kolor: Color = Motyw.pomaranczJasny
    var tlo: Color = Motyw.braz

    var body: some View {
        HStack(spacing: 5) {
            if let ikona {
                Image(systemName: ikona).font(.system(size: 11, weight: .semibold))
            }
            Text(tekst)
        }
        .font(.system(size: 12, weight: .medium))
        .foregroundStyle(kolor)
        .padding(.horizontal, 11)
        .padding(.vertical, 6)
        .background(Capsule().fill(tlo.opacity(0.85)))
        .overlay(Capsule().stroke(kolor.opacity(0.22), lineWidth: 1))
    }
}

// MARK: - Przyciski

/// Główny przycisk: pigułka z brązowym wypełnieniem, świecącą obwódką i poświatą.
struct PrzyciskGlownyStyl: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 17, weight: .semibold))
            .foregroundStyle(Motyw.krem)
            .padding(.vertical, 16)
            .frame(maxWidth: .infinity)
            .background(
                Capsule().fill(LinearGradient(colors: [Color(hex: 0x6B3214), Color(hex: 0x3C2016)],
                                              startPoint: .top, endPoint: .bottom))
            )
            .overlay(
                Capsule().stroke(LinearGradient(colors: [Motyw.pomaranczJasny.opacity(0.9), Motyw.pomarancz.opacity(0.15)],
                                                startPoint: .top, endPoint: .bottom), lineWidth: 1)
            )
            .shadow(color: Motyw.pomarancz.opacity(configuration.isPressed ? 0.15 : 0.4), radius: 18, x: 0, y: 6)
            .scaleEffect(configuration.isPressed ? 0.98 : 1)
            .animation(.easeOut(duration: 0.15), value: configuration.isPressed)
    }
}

/// Drugorzędny przycisk: pigułka z obwódką.
struct PrzyciskDrugiStyl: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 15, weight: .medium))
            .foregroundStyle(Motyw.cieply)
            .padding(.vertical, 12)
            .padding(.horizontal, 18)
            .background(Capsule().fill(Motyw.panel))
            .overlay(Capsule().stroke(Motyw.liniaMocna, lineWidth: 1))
            .opacity(configuration.isPressed ? 0.7 : 1)
    }
}

// MARK: - Układ chipów (zawijanie do nowej linii)

struct UkladChipow: Layout {
    var odstep: CGFloat = 6

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let szerokosc = proposal.width ?? .greatestFiniteMagnitude
        var x: CGFloat = 0, y: CGFloat = 0, wysokoscWiersza: CGFloat = 0, maxX: CGFloat = 0
        for s in subviews {
            let r = s.sizeThatFits(.unspecified)
            if x > 0 && x + r.width > szerokosc {
                x = 0
                y += wysokoscWiersza + odstep
                wysokoscWiersza = 0
            }
            x += r.width + odstep
            maxX = max(maxX, x - odstep)
            wysokoscWiersza = max(wysokoscWiersza, r.height)
        }
        return CGSize(width: proposal.width ?? maxX, height: y + wysokoscWiersza)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var x = bounds.minX, y = bounds.minY, wysokoscWiersza: CGFloat = 0
        for s in subviews {
            let r = s.sizeThatFits(.unspecified)
            if x > bounds.minX && x + r.width > bounds.maxX {
                x = bounds.minX
                y += wysokoscWiersza + odstep
                wysokoscWiersza = 0
            }
            s.place(at: CGPoint(x: x, y: y), proposal: ProposedViewSize(r))
            x += r.width + odstep
            wysokoscWiersza = max(wysokoscWiersza, r.height)
        }
    }
}

// MARK: - Komunikat (informacja / ostrzeżenie / błąd)

struct Komunikat: View {
    enum Rodzaj { case info, ostrzezenie, blad, sukces }
    let tekst: String
    var rodzaj: Rodzaj = .info

    private var kolor: Color {
        switch rodzaj {
        case .info: return Motyw.tekst
        case .ostrzezenie: return Motyw.pomaranczJasny
        case .blad: return Motyw.czerwony
        case .sukces: return Motyw.zielony
        }
    }

    private var ikona: String {
        switch rodzaj {
        case .info: return "info.circle"
        case .ostrzezenie: return "exclamationmark.triangle"
        case .blad: return "xmark.octagon"
        case .sukces: return "checkmark.circle"
        }
    }

    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: ikona)
            Text(tekst).fixedSize(horizontal: false, vertical: true)
        }
        .font(.system(size: 13))
        .foregroundStyle(kolor)
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}
