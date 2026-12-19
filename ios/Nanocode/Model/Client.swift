import Foundation

typealias JSON = [String: Any]

/// nanocode's HTTP API, as the page's api() and events() use it.
final class Client {
    let base: URL
    let key: String
    private let session: URLSession
    /// Up or down, as the page's offline() banner shows it.
    var onReachability: ((Bool) -> Void)?
    var onUnauthorized: (() -> Void)?

    struct APIError: LocalizedError {
        let message: String
        var unauthorized = false, unreachable = false, gone = false, status = 0
        var errorDescription: String? { message }
    }

    init(server: Server, key: String) {
        base = server.url ?? URL(string: "http://127.0.0.1:8765/")!
        self.key = key
        let config = URLSessionConfiguration.default
        config.timeoutIntervalForRequest = 60
        config.timeoutIntervalForResource = 7 * 24 * 3600
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        session = server.trustSelfSigned ? URLSession(configuration: config, delegate: TrustAll(), delegateQueue: nil)
                                         : URLSession(configuration: config)
    }

    func url(_ path: String) -> URL {
        URL(string: path.hasPrefix("/") ? String(path.dropFirst()) : path, relativeTo: base)!.absoluteURL
    }

    private func request(_ method: String, _ path: String, body: Any? = nil, timeout: TimeInterval = 60) -> URLRequest {
        var r = URLRequest(url: url(path), timeoutInterval: timeout)
        r.httpMethod = method
        r.setValue("Bearer " + key, forHTTPHeaderField: "Authorization")
        if let body {
            r.setValue("application/json", forHTTPHeaderField: "Content-Type")
            r.httpBody = try? JSONSerialization.data(withJSONObject: body)
        }
        return r
    }

    /// api(method, path, body): the JSON answer, or an error with the server's message.
    @discardableResult
    func call(_ method: String, _ path: String, _ body: Any? = nil) async throws -> JSON {
        let data: Data, response: URLResponse
        do { (data, response) = try await session.data(for: request(method, path, body: body)) }
        catch {
            onReachability?(false)
            throw APIError(message: "can't reach nanocode (is it still running?)", unreachable: true)
        }
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        if (502...504).contains(status) { onReachability?(false); throw APIError(message: "can't reach nanocode (\(status))", unreachable: true) }
        onReachability?(true)
        if status == 401 { onUnauthorized?(); throw APIError(message: "unauthorized", unauthorized: true, status: 401) }
        let json = (try? JSONSerialization.jsonObject(with: data)) as? JSON ?? [:]
        if !(200..<300).contains(status) {
            let msg = (json["error"] as? JSON)?["message"] as? String ?? HTTPURLResponse.localizedString(forStatusCode: status)
            throw APIError(message: msg, status: status)
        }
        return json
    }

    func get(_ path: String) async throws -> JSON { try await call("GET", path) }
    func post(_ path: String, _ body: Any = [String: Any]()) async throws -> JSON { try await call("POST", path, body) }

    /// A file or picture the API serves with the key (/v1/images/…, /v1/files/…).
    func data(_ path: String) async throws -> (Data, String) {
        let (data, response) = try await session.data(for: request("GET", path))
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        if status == 404 { throw APIError(message: "this file isn't on the server any more", status: 404) }
        guard status == 200 else { throw APIError(message: "can't get the file (\(status))", status: status) }
        return (data, (response as? HTTPURLResponse)?.value(forHTTPHeaderField: "Content-Type") ?? "")
    }

    /// A POST answered with server-sent events, read to the end (a notebook run: each output as the kernel makes it).
    func stream(_ path: String, _ body: Any, onEvent: @escaping @MainActor (JSON) -> Void) async throws {
        var req = request("POST", path, body: body, timeout: 3600)
        req.setValue("text/event-stream", forHTTPHeaderField: "Accept")
        let bytes: URLSession.AsyncBytes, response: URLResponse
        do { (bytes, response) = try await session.bytes(for: req) }
        catch { throw APIError(message: "can't reach nanocode", unreachable: true) }
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        if status == 401 { onUnauthorized?(); throw APIError(message: "unauthorized", unauthorized: true, status: 401) }
        guard status == 200 else {
            var raw = Data()
            for try await b in bytes { raw.append(b) }
            let json = (try? JSONSerialization.jsonObject(with: raw)) as? JSON
            throw APIError(message: (json?["error"] as? JSON)?["message"] as? String ?? "can't run it (\(status))", status: status)
        }
        for try await line in bytes.lines {
            guard line.hasPrefix("data:") else { continue }
            let payload = line.dropFirst(5).drop { $0 == " " }
            if let ev = (try? JSONSerialization.jsonObject(with: Data(payload.utf8))) as? JSON { await onEvent(ev) }
        }
    }

    /// events(path, onEvent): a run's events. The connection can drop while the turn goes on on the server: then it
    /// connects again and asks only for what it missed (?after=). A stream quiet for 45 s (the server pings every
    /// 15 s) is dead and replaced. A run the server no longer has (it restarted) ends with a `gone` error.
    func events(_ path: String, onReconnecting: @escaping @MainActor () -> Void = {}, onEvent: @escaping @MainActor (JSON) -> Void) async throws {
        var seen = 0, tries = 0, ended = false
        while true {
            try Task.checkCancellation()
            let sep = path.contains("?") ? "&" : "?"
            var req = request("GET", path + (seen > 0 ? "\(sep)after=\(seen)" : ""), timeout: 45)
            req.setValue("text/event-stream", forHTTPHeaderField: "Accept")
            do {
                let (bytes, response) = try await session.bytes(for: req)
                let status = (response as? HTTPURLResponse)?.statusCode ?? 0
                if status == 401 { await MainActor.run { onUnauthorized?() }; throw APIError(message: "unauthorized", unauthorized: true) }
                if status == 404 { throw APIError(message: "the server doesn't have this reply any more (it was restarted)", gone: true) }
                guard status == 200 else { throw APIError(message: "can't follow the reply (\(status))", status: status) }
                if tries > 0 { onReachability?(true) }
                tries = 0
                // Every event is one `data: {json}` line (AsyncBytes.lines leaves out the blank lines between them);
                // ": ping" comments only keep the stream alive.
                for try await line in bytes.lines {
                    guard line.hasPrefix("data:") else { continue }
                    let payload = line.dropFirst(5).drop { $0 == " " }
                    seen += 1
                    guard let ev = (try? JSONSerialization.jsonObject(with: Data(payload.utf8))) as? JSON else { continue }
                    if let name = ev["event"] as? String, ["run.completed", "run.failed", "run.cancelled"].contains(name) { ended = true }
                    await onEvent(ev)
                }
            } catch let e as APIError where e.unauthorized || e.gone {
                throw e
            } catch is CancellationError {
                throw CancellationError()
            } catch {
                if (error as NSError).code == NSURLErrorCancelled, Task.isCancelled { throw CancellationError() }
            }
            if ended { return }
            tries += 1
            if tries > 40 { throw APIError(message: "lost the connection to nanocode") }
            onReachability?(false)
            await onReconnecting()
            try await Task.sleep(nanoseconds: UInt64(min(1000 * pow(2, Double(tries - 1)), 10000) * 1_000_000))
        }
    }
}

final class TrustAll: NSObject, URLSessionDelegate {
    func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge) async
        -> (URLSession.AuthChallengeDisposition, URLCredential?) {
        guard challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust,
              let trust = challenge.protectionSpace.serverTrust else { return (.performDefaultHandling, nil) }
        return (.useCredential, URLCredential(trust: trust))
    }
}

// MARK: - JSON helpers

extension Dictionary where Key == String, Value == Any {
    func str(_ k: String) -> String? { self[k] as? String }
    func num(_ k: String) -> Double? { (self[k] as? NSNumber)?.doubleValue }
    func bool(_ k: String) -> Bool { (self[k] as? Bool) ?? ((self[k] as? NSNumber)?.boolValue ?? false) }
    func obj(_ k: String) -> JSON? { self[k] as? JSON }
    func arr(_ k: String) -> [JSON] { self[k] as? [JSON] ?? [] }
}
