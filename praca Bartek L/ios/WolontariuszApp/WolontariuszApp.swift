import SwiftUI
import UIKit

@main
struct WolontariuszApp: App {
    @StateObject private var magazyn = MagazynProfilu()

    init() {
        // Pasek zakładek w kolorach motywu (ciemny, pomarańczowy akcent).
        let pasek = UITabBarAppearance()
        pasek.configureWithOpaqueBackground()
        pasek.backgroundColor = UIColor(Motyw.panel)
        pasek.shadowColor = UIColor(Motyw.linia)
        let uklad = pasek.stackedLayoutAppearance
        uklad.normal.iconColor = UIColor(Motyw.wyciszony)
        uklad.normal.titleTextAttributes = [.foregroundColor: UIColor(Motyw.wyciszony)]
        uklad.selected.iconColor = UIColor(Motyw.pomaranczJasny)
        uklad.selected.titleTextAttributes = [.foregroundColor: UIColor(Motyw.cieply)]
        UITabBar.appearance().standardAppearance = pasek
        UITabBar.appearance().scrollEdgeAppearance = pasek
    }

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environmentObject(magazyn)
                .preferredColorScheme(.dark)
                .tint(Motyw.pomarancz)
        }
    }
}

struct ContentView: View {
    @EnvironmentObject var magazyn: MagazynProfilu
    // Argument startowy "-startZakladka 2" otwiera od razu daną zakładkę (do zrzutów ekranu w CI).
    @State private var zakladka = UserDefaults.standard.integer(forKey: "startZakladka")

    var body: some View {
        TabView(selection: $zakladka) {
            RejestracjaView(poWyslaniu: { zakladka = 1 })
                .tabItem { Label("Zapis", systemImage: "person.badge.plus") }
                .tag(0)
            KartaView()
                .tabItem { Label("Moja karta", systemImage: "qrcode") }
                .tag(1)
            MapaView()
                .tabItem { Label("Mapa", systemImage: "map") }
                .tag(2)
        }
        .onAppear {
            #if DEBUG
            // "-demoProfil YES": przykładowy profil do zrzutów ekranu (tylko w wersji Debug).
            if UserDefaults.standard.bool(forKey: "demoProfil") {
                magazyn.profil = ProfilWolontariusza.demo
            }
            #endif
        }
    }
}

#if DEBUG
extension ProfilWolontariusza {
    static var demo: ProfilWolontariusza {
        var p = ProfilWolontariusza()
        p.id = "6F1C2A8E-0000-4000-8000-000000000001"
        p.imie = "Anna"
        p.nazwisko = "Kowalska"
        p.telefon = "+48 600 000 000"
        p.dzielnica = "Mokotów"
        p.umiejetnosciWpisane = "kurs pierwszej pomocy, prawko, angielski, robię na drutach"
        p.umiejetnosci = [
            RozpoznanaUmiejetnosc(id: "pierwsza_pomoc", nazwa: "Pierwsza pomoc (kurs)", zrodlo: "kurs pierwszej pomocy"),
            RozpoznanaUmiejetnosc(id: "prawo_jazdy_b", nazwa: "Prawo jazdy kat. B", zrodlo: "prawko"),
            RozpoznanaUmiejetnosc(id: "jezyk_en", nazwa: "Język angielski", zrodlo: "angielski"),
        ]
        p.nierozpoznane = ["robię na drutach"]
        p.zgodaRodo = true
        p.dataZapisu = Date()
        p.wyslano = true
        return p
    }
}
#endif
