import SwiftUI
import UserNotifications

@main
struct NanocodeApp: App {
    @State private var store = ServerStore()
    @State private var theme = ThemeStore()

    init() {
        UNUserNotificationCenter.current().delegate = NotificationPresenter.shared
    }

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(store)
                .environment(theme)
                .preferredColorScheme(theme.scheme)
                .tint(theme.accent)
                .onOpenURL { url in store.handle(url) }
        }
    }
}

/// The server list, or the server you're connected to.
struct RootView: View {
    @Environment(ServerStore.self) private var store
    @Environment(ThemeStore.self) private var theme

    var body: some View {
        ZStack {
            theme.bg.ignoresSafeArea()
            if let server = store.current, let key = store.key(for: server) {
                MainView(server: server, key: key).id(server.id)
                    .transition(.opacity)
            } else {
                LauncherView().transition(.opacity)
            }
        }
        .animation(.easeOut(duration: 0.2), value: store.current?.id)
    }
}

/// Shows notifications even with the app open (a reply that finished in another chat).
final class NotificationPresenter: NSObject, UNUserNotificationCenterDelegate {
    static let shared = NotificationPresenter()
    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification) async
        -> UNNotificationPresentationOptions { [.banner, .sound] }
}
