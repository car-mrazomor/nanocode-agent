import Foundation
import Observation

/// The servers you added, and the one you're connected to. Kept between launches: like the web page remembering its
/// key, the app opens straight into the server you used last.
@Observable
final class ServerStore {
    private(set) var servers: [Server] = []
    /// The server on screen; nil shows the server list.
    var current: Server?
    /// Why the app came back to the list (a key that stopped working), shown on the card.
    var notice: String?

    private let defaults = UserDefaults.standard
    private let listKey = "nanocode.servers", lastKey = "nanocode.server.last"

    init() {
        if let data = defaults.data(forKey: listKey), let list = try? JSONDecoder().decode([Server].self, from: data) {
            servers = list
        }
        if let last = defaults.string(forKey: lastKey), let id = UUID(uuidString: last),
           let server = servers.first(where: { $0.id == id }), Keychain.key(for: id) != nil {
            current = server
        }
        #if DEBUG
        // For trying the app in the simulator: NANOCODE_DEV_URL and NANOCODE_DEV_KEY in the environment connect at once.
        let env = ProcessInfo.processInfo.environment
        if let url = env["NANOCODE_DEV_URL"], let key = env["NANOCODE_DEV_KEY"], let parsed = Address.parse(url) {
            let s = servers.first { $0.address == parsed.url.absoluteString }
                ?? Server(name: Address.suggestedName(for: parsed.url), address: parsed.url.absoluteString)
            save(s, key: key)
            open(s)
        }
        #endif
    }

    func key(for server: Server) -> String? { Keychain.key(for: server.id) }

    func save(_ server: Server, key: String) {
        if let i = servers.firstIndex(where: { $0.id == server.id }) { servers[i] = server } else { servers.append(server) }
        Keychain.setKey(key, for: server.id)
        persist()
    }

    /// The page took a new key (its own Connect card): the Keychain follows.
    func updateKey(_ key: String, for id: UUID) {
        guard servers.contains(where: { $0.id == id }) else { return }
        Keychain.setKey(key, for: id)
    }

    func delete(_ server: Server) {
        servers.removeAll { $0.id == server.id }
        Keychain.setKey(nil, for: server.id)
        if current?.id == server.id { current = nil }
        if defaults.string(forKey: lastKey) == server.id.uuidString { defaults.removeObject(forKey: lastKey) }
        persist()
    }

    func move(from source: IndexSet, to destination: Int) {
        servers.move(fromOffsets: source, toOffset: destination)
        persist()
    }

    func open(_ server: Server) {
        notice = nil
        current = server
        defaults.set(server.id.uuidString, forKey: lastKey)
    }

    /// Back to the list. Leaving on purpose forgets "last", so the next launch shows the list too.
    func leave(notice: String? = nil) {
        self.notice = notice
        current = nil
        defaults.removeObject(forKey: lastKey)
    }

    /// A server to add, from a link: nanocode://add?url=http://192.168.1.20:8765&key=…
    var draft: (address: String, key: String)?

    func handle(_ url: URL) {
        guard url.scheme == "nanocode", let comps = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return }
        let q = Dictionary((comps.queryItems ?? []).map { ($0.name, $0.value ?? "") }, uniquingKeysWith: { a, _ in a })
        guard let address = q["url"] ?? q["address"] else { return }
        draft = (address, q["key"] ?? "")
        current = nil
    }

    private func persist() {
        if let data = try? JSONEncoder().encode(servers) { defaults.set(data, forKey: listKey) }
    }
}
