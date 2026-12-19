import SwiftUI
import Observation

// What the chat shows, one entry per element the page adds to #chat (add(), aiMsg(), userMsg(), toolEl()…).

@Observable final class UserMsg: Identifiable {
    let id = UUID()
    var text: String
    var files: [String]                 // <file path="…"> attached to the message
    var images: [ImageRef]
    var time: Date?
    var isCommand: Bool
    var waiting = false                 // held while nanocode can't be reached
    /// What was attached here, kept to send again (Edit, Resend) without fetching it back.
    var local: [String: String] = [:]

    init(text: String, files: [String] = [], images: [ImageRef] = [], time: Date?, isCommand: Bool = false) {
        self.text = text; self.files = files; self.images = images; self.time = time; self.isCommand = isCommand
    }
}

enum ImageRef: Hashable {
    case data(String)                   // data: URL, just sent
    case server(String)                 // the name the server saved it under (/v1/images/<name>)
}

@Observable final class AIMsg: Identifiable {
    let id = UUID()
    var text: String
    var model: String
    var time: Date?
    var footer: [String]? = nil         // its numbers line; nil: not the last reply of its turn (or still writing)
    var variants: [String] = []         // earlier versions (after Regenerate), then this one
    var variant = 0
    var pulse = 0                       // the bubble lights up as it lands (stream-complete-pulse)
    var editing = false
    init(text: String, model: String, time: Date?) { self.text = text; self.model = model; self.time = time }
    var shown: String { variants.count > 1 && variant < variants.count ? variants[variant] : text }
}

@Observable final class ToolNode: Identifiable {
    enum State { case running, done, error, stopped }
    let id = UUID()
    let callID: String
    let name: String
    let args: Any?
    let started = Date()
    var state: State = .running
    var output: String? = nil
    var open = false
    init(callID: String, name: String, args: Any?) { self.callID = callID; self.name = name; self.args = args }
}

@Observable final class ToolThread: Identifiable {
    let id = UUID()
    var nodes: [ToolNode] = []
    var streaming: Bool { nodes.contains { $0.state == .running } }
}

@Observable final class TermMsg: Identifiable {
    let id = UUID()
    var text: String
    var screen = false
    var error: String? = nil
    init(text: String, screen: Bool = false) { self.text = text; self.screen = screen }
}

/// A file or picture the model sent (send_file).
@Observable final class SentMsg: Identifiable {
    let id = UUID()
    var sending: String
    var name = ""
    var size = ""
    var fileID = ""
    var mime = ""
    var caption = ""
    var error: String? = nil
    var done = false
    init(sending: String) { self.sending = sending }
}

enum ChatItem: Identifiable {
    case user(UserMsg)
    case ai(AIMsg)
    case thread(ToolThread)
    case term(TermMsg)
    case error(UUID, String, retry: Bool)
    case meta(UUID, String)
    case sent(SentMsg)

    var isThread: Bool { if case .thread = self { return true }; return false }

    var id: UUID {
        switch self {
        case .user(let m): return m.id
        case .ai(let m): return m.id
        case .thread(let t): return t.id
        case .term(let t): return t.id
        case .error(let id, _, _): return id
        case .meta(let id, _): return id
        case .sent(let s): return s.id
        }
    }
    var isMessage: Bool { if case .thread = self { return false }; return true }
}

/// A file or picture waiting in the message box (#chips).
struct Attachment: Identifiable, Equatable {
    let id = UUID()
    var name: String
    var image: Bool
    var data: String                    // data: URL
    var size: Int
    var pastedLines: Int? = nil         // a long paste turned into a file
    var thumbnail: UIImage? = nil
    static func == (a: Attachment, b: Attachment) -> Bool { a.id == b.id }
}

struct Workspace {
    var version = "", folder = "", provider = "", providerLabel = "", model = "", think = "medium", mode = "build", permissions = "auto"
    var models: [(id: String, description: String)] = []
    var thinkLevels: [String] = ["off", "low", "medium", "high"]
    var commands: [(name: String, description: String)] = []
    var themes: [String: [String: String]] = [:]

    init() {}
    init(_ j: JSON) {
        version = j.str("version") ?? ""; folder = j.str("folder") ?? ""; provider = j.str("provider") ?? ""
        providerLabel = j.str("provider_label") ?? ""; model = j.str("model") ?? ""; think = j.str("think") ?? "medium"
        mode = j.str("mode") ?? "build"; permissions = j.str("permissions") ?? "auto"
        models = j.arr("models").map { ($0.str("id") ?? "", $0.str("description") ?? "") }
        thinkLevels = (j["think_levels"] as? [String]) ?? thinkLevels
        commands = j.arr("commands").map { ($0.str("name") ?? "", $0.str("description") ?? "") }
        for (name, t) in (j["themes"] as? [String: [String: String]]) ?? [:] { themes[name] = t }
    }
    var readOnly: Bool { permissions != "auto" }
}

struct SessionInfo: Identifiable, Equatable {
    let id: String
    var title: String, model: String, updated: Double, running: Bool
    init(_ j: JSON) {
        id = j.str("id") ?? ""; title = j.str("title") ?? ""; model = j.str("model") ?? ""
        updated = j.num("updated") ?? 0; running = j.bool("running")
    }
}

struct ContextInfo {
    var used = 0, length = 0, messages = 0
    var percent = 0.0, cost = 0.0
    var model = ""
    var autoCompact = false, applies = true, at = 0.0, canCompact = false, canChange = true
    init(_ j: JSON) {
        used = Int(j.num("used_tokens") ?? 0); length = Int(j.num("context_length") ?? 0); messages = Int(j.num("messages") ?? 0)
        percent = j.num("percent") ?? 0; cost = j.num("cost") ?? 0; model = j.str("model") ?? ""
        autoCompact = j.bool("auto_compact"); applies = (j["auto_compact_applies"] as? Bool) ?? true; at = j.num("auto_compact_at") ?? 0
        canCompact = j.bool("can_compact"); canChange = (j["can_change"] as? Bool) ?? true
    }
}

struct Provider: Identifiable {
    let id: String
    var label = "", description = "", model = "", problem: String? = nil, key: String? = nil, keySource: String? = nil
    var baseURL: String? = nil, keysURL: String? = nil
    var takesKey = false, takesBaseURL = false, userAdded = false, ready = false
    init(_ j: JSON) {
        id = j.str("id") ?? ""; label = j.str("label") ?? id; description = j.str("description") ?? ""; model = j.str("model") ?? ""
        problem = j.str("problem"); key = j.str("key"); keySource = j.str("key_source"); baseURL = j.str("base_url"); keysURL = j.str("keys_url")
        takesKey = j.bool("takes_key"); takesBaseURL = j.bool("takes_base_url"); userAdded = j.bool("user_added"); ready = j.bool("ready")
    }
}

/// The model's name as the page shortens it (short()): the part after the last "/".
func shortModel(_ m: String) -> String { m.split(separator: "/").last.map(String.init) ?? m }

/// fmtTokens: 1.2k, 13k.
func fmtTokens(_ n: Double) -> String {
    n >= 1000 ? String(format: n >= 10000 ? "%.0fk" : "%.1fk", n / 1000) : String(Int(n))
}

func fmtSize(_ n: Int) -> String {
    n < 1024 ? "\(n) B" : n < 1_048_576 ? String(format: n < 10240 ? "%.1f KB" : "%.0f KB", Double(n) / 1024) : String(format: "%.1f MB", Double(n) / 1_048_576)
}

/// statsParts: "13.4k in · 25 out", "$0.0012".
func statsParts(_ st: JSON?) -> [String] {
    guard let st else { return [] }
    var parts: [String] = []
    let i = st.num("in") ?? 0, o = st.num("out") ?? 0
    if i > 0 || o > 0 { parts.append(fmtTokens(i) + " in · " + fmtTokens(o) + " out") }
    if let c = st.num("cost"), c > 0 { parts.append(String(format: "$%.4f", c)) }
    return parts
}

/// A message as sent can hold attached files (<file path="…">content</file>): shown as one line each.
func splitFiles(_ text: String) -> (text: String, files: [String]) {
    var files: [String] = []
    let re = try! NSRegularExpression(pattern: #"\n*<file path="([^"]*)"[^>]*>[\s\S]*?</file>"#)
    let ns = text as NSString
    for m in re.matches(in: text, range: NSRange(location: 0, length: ns.length)) { files.append(ns.substring(with: m.range(at: 1))) }
    let stripped = re.stringByReplacingMatches(in: text, range: NSRange(location: 0, length: ns.length), withTemplate: "")
    return (stripped.trimmingCharacters(in: .whitespacesAndNewlines), files)
}

/// fileLabel: the file's name without the upload's time stamp.
func fileLabel(_ path: String) -> String {
    let name = path.split(separator: "/").last.map(String.init) ?? path
    return name.replacingOccurrences(of: #"^\d{8}-\d{6}-(\d+-)?"#, with: "", options: .regularExpression)
}
