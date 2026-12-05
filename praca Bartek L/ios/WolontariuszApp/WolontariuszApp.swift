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
    @State private var zakladka = 0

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
    }
}
