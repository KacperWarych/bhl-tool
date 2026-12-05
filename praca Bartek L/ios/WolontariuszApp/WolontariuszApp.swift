import SwiftUI

@main
struct WolontariuszApp: App {
    @StateObject private var magazyn = MagazynProfilu()

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environmentObject(magazyn)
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
