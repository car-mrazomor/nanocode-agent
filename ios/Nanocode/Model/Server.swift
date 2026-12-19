import Foundation

/// A nanocode server the app connects to: where `nanocode serve` (or `nanocode web`) runs.
/// The API key isn't here: it's kept in the Keychain (see `Keychain`).
struct Server: Codable, Identifiable, Hashable {
    var id = UUID()
    var name: String
    /// The server's root, normalized: `http://192.168.1.20:8765/`.
    var address: String
    /// Accept a self-signed HTTPS certificate (a server behind your own Caddy or nginx).
    var trustSelfSigned = false

    var url: URL? { URL(string: address) }

    /// What the list shows: `192.168.1.20:8765`, without the scheme or the trailing slash.
    var shortAddress: String {
        guard let u = url, let host = u.host() else { return address }
        let port = u.port.map { ":\($0)" } ?? ""
        let shown = u.scheme == "https" ? "https://" + host + port : host + port
        let path = u.path() == "/" ? "" : u.path()
        return shown + path
    }
}

enum Address {
    static let defaultPort = 8765

    /// What was typed or pasted, as a server root, plus a key when the text carried one.
    /// `192.168.1.20` → `http://192.168.1.20:8765/`; `mac.local:9000` → `http://mac.local:9000/`;
    /// `https://nano.example.com` → `https://nano.example.com/`; the address `nanocode web` opens,
    /// `http://127.0.0.1:8765/#key=…`, gives its key too.
    static func parse(_ raw: String) -> (url: URL, key: String?)? {
        var text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return nil }
        if !text.contains("://") { text = "http://" + text }
        guard var comps = URLComponents(string: text), let scheme = comps.scheme?.lowercased(),
              scheme == "http" || scheme == "https", let host = comps.host, !host.isEmpty else { return nil }
        var key: String?
        if let fragment = comps.fragment {
            key = URLComponents(string: "x:?" + fragment)?.queryItems?.first(where: { $0.name == "key" })?.value
        }
        comps.scheme = scheme
        comps.fragment = nil
        comps.query = nil
        comps.user = nil
        comps.password = nil
        if comps.port == nil && scheme == "http" { comps.port = defaultPort }
        // The web app lives at the root; a path someone pasted (/index.html, /v1) is dropped down to a directory.
        var path = comps.path
        if path.hasSuffix("/index.html") { path.removeLast("index.html".count) }
        if path.hasSuffix("/v1") || path.hasSuffix("/v1/") { path = String(path[..<path.range(of: "/v1", options: .backwards)!.lowerBound]) }
        if !path.hasSuffix("/") { path += "/" }
        comps.path = path
        guard let url = comps.url else { return nil }
        return (url, key)
    }

    /// A name for a new server: its host, without `.local` or the like.
    static func suggestedName(for url: URL) -> String {
        guard let host = url.host() else { return "nanocode" }
        if host == "127.0.0.1" || host == "localhost" { return "This device" }
        if host.hasSuffix(".local") { return String(host.dropLast(6)) }
        return host
    }
}
