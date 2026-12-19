import Foundation

/// The few calls the native screens make themselves; everything else is the web app's, over the same HTTP API.
enum NanocodeAPI {
    struct Health: Decodable { let status: String; let version: String?; let installed: String? }

    enum Failure: LocalizedError {
        case unauthorized, unreachable(String), notNanocode
        var errorDescription: String? {
            switch self {
            case .unauthorized: return "That key isn't right: copy it again from what nanocode serve printed."
            case .unreachable(let why): return "Can't reach nanocode: " + why
            case .notNanocode: return "Something answered there, but it isn't nanocode."
            }
        }
    }

    /// Is it up, and which version (no key needed).
    static func health(_ server: Server) async -> Health? {
        guard let url = server.url?.appending(path: "health") else { return nil }
        var request = URLRequest(url: url, timeoutInterval: 4)
        request.cachePolicy = .reloadIgnoringLocalCacheData
        guard let (data, response) = try? await session(for: server).data(for: request),
              (response as? HTTPURLResponse)?.statusCode == 200 else { return nil }
        return try? JSONDecoder().decode(Health.self, from: data)
    }

    /// The key works on this server: what the page's Connect button checks (`/v1/capabilities`).
    static func check(_ server: Server, key: String) async throws {
        guard let url = server.url?.appending(path: "v1/capabilities") else { throw Failure.unreachable("not an address") }
        var request = URLRequest(url: url, timeoutInterval: 10)
        request.setValue("Bearer " + key, forHTTPHeaderField: "Authorization")
        let data: Data, response: URLResponse
        do { (data, response) = try await session(for: server).data(for: request) } catch {
            throw Failure.unreachable(reason(error))
        }
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        if status == 401 || status == 403 { throw Failure.unauthorized }
        guard status == 200, (try? JSONSerialization.jsonObject(with: data)) is [String: Any] else { throw Failure.notNanocode }
    }

    static func reason(_ error: Error) -> String {
        let e = error as NSError
        switch e.code {
        case NSURLErrorCannotConnectToHost: return "nothing is listening there. Is nanocode serve running, with --host 0.0.0.0?"
        case NSURLErrorTimedOut: return "no answer. Is the phone on the same network (or Tailscale) as the server?"
        case NSURLErrorCannotFindHost, NSURLErrorDNSLookupFailed: return "that host name isn't known on this network."
        case NSURLErrorNotConnectedToInternet: return "this device is offline."
        case NSURLErrorSecureConnectionFailed, NSURLErrorServerCertificateUntrusted, NSURLErrorServerCertificateHasUnknownRoot,
             NSURLErrorServerCertificateHasBadDate:
            return "its HTTPS certificate isn't trusted (turn on \"Trust self-signed certificate\" if it's yours)."
        default: return e.localizedDescription.lowercased()
        }
    }

    // A session per trust setting: one that accepts a self-signed certificate is only used for servers marked so.
    private static let strict = URLSession(configuration: .ephemeral)
    private static let lenient = URLSession(configuration: .ephemeral, delegate: TrustAll(), delegateQueue: nil)
    private static func session(for server: Server) -> URLSession { server.trustSelfSigned ? lenient : strict }

    private final class TrustAll: NSObject, URLSessionDelegate {
        func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge) async
            -> (URLSession.AuthChallengeDisposition, URLCredential?) {
            guard challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust,
                  let trust = challenge.protectionSpace.serverTrust else { return (.performDefaultHandling, nil) }
            return (.useCredential, URLCredential(trust: trust))
        }
    }
}
