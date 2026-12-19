import SwiftUI
import Observation
import UserNotifications

/// One note as the API gives it (nanokit/notes.py public()).
struct Note: Identifiable, Equatable {
    var id: String
    var title = ""
    var content = ""
    var color = ""
    var pinned = false
    var archived = false
    var dueDate: String? = nil
    var repeatRule = "none"
    var images: [String] = []
    var sortOrder: Double = 0
    var updatedAt: Double = 0
    var shareToken: String? = nil
    var shareMode: String? = nil
    var done = 0
    var total = 0

    init(id: String) { self.id = id }
    init(_ j: JSON) {
        id = j.str("id") ?? ""
        title = j.str("title") ?? ""
        content = j.str("content") ?? ""
        color = j.str("color") ?? ""
        pinned = j.bool("pinned")
        archived = j.bool("archived")
        dueDate = j.str("due_date")
        repeatRule = j.str("repeat") ?? "none"
        images = j["images"] as? [String] ?? []
        sortOrder = j.num("sort_order") ?? 0
        updatedAt = j.num("updated_at") ?? 0
        shareToken = j.obj("share")?.str("token")
        shareMode = j.obj("share")?.str("mode")
        done = Int(j.num("done") ?? 0)
        total = Int(j.num("total") ?? 0)
    }

    var due: Date? { dueDate.flatMap(parseISO) }
}

/// NOTE_COLORS: the dots in the note window (the cards' tints come from the theme, as .note-color-*).
let noteColorDots: [(String, String?)] = [("", nil), ("red", "#f0b5ba"), ("orange", "#e8ccb2"), ("yellow", "#f2dfbd"),
                                           ("green", "#cce0bc"), ("blue", "#b0d7f7"), ("purple", "#e2bcee")]
let repeatLabel = ["daily": "every day", "weekdays": "weekdays", "weekly": "every week", "monthly": "every month", "yearly": "every year"]
let repeatChoices: [(String, String)] = [("none", "Once"), ("daily", "Every day"), ("weekdays", "Weekdays"), ("weekly", "Every week"),
                                         ("monthly", "Every month"), ("yearly", "Every year")]

/// The tint a card or the note window gets from its color (.note-color-* / .note-win.color-*).
func noteTint(_ color: String, _ p: Palette) -> RGB? {
    switch color {
    case "red": return p.red
    case "orange": return RGB(hex: "#d19a66")
    case "yellow": return p.string
    case "green": return RGB(hex: "#98c379")
    case "blue": return p.function
    case "purple": return p.keyword
    default: return nil
    }
}

func parseISO(_ s: String) -> Date? {
    let f = ISO8601DateFormatter()
    f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    if let d = f.date(from: s) { return d }
    f.formatOptions = [.withInternetDateTime]
    if let d = f.date(from: s) { return d }
    // no offset ("2026-12-13T18:00:00"): this phone's time, as the page's new Date(s)
    let l = DateFormatter()
    l.locale = Locale(identifier: "en_US_POSIX")
    for fmt in ["yyyy-MM-dd'T'HH:mm:ss.SSSSSS", "yyyy-MM-dd'T'HH:mm:ss", "yyyy-MM-dd'T'HH:mm", "yyyy-MM-dd"] {
        l.dateFormat = fmt
        if let d = l.date(from: s) { return d }
    }
    return nil
}

/// isoFromLocal: a date with this phone's offset ("2026-12-05T09:00:00+01:00").
func isoLocal(_ d: Date) -> String {
    let f = ISO8601DateFormatter()
    f.timeZone = .current
    f.formatOptions = [.withInternetDateTime]
    return f.string(from: d)
}

/// dueLabel: Today 09:00, Tomorrow 09:00, Dec 5 09:00…
func dueLabel(_ d: Date) -> String {
    let cal = Calendar.current
    let time = d.formatted(.dateTime.hour(.twoDigits(amPM: .abbreviated)).minute(.twoDigits))
    let days = cal.dateComponents([.day], from: cal.startOfDay(for: Date()), to: cal.startOfDay(for: d)).day ?? 0
    if days == 0 { return "Today " + time }
    if days == 1 { return "Tomorrow " + time }
    if days == -1 { return "Yesterday " + time }
    let sameYear = cal.component(.year, from: d) == cal.component(.year, from: Date())
    return (sameYear ? d.formatted(.dateTime.month(.abbreviated).day()) : d.formatted(.dateTime.month(.abbreviated).day().year())) + " " + time
}

/// ago(ts): just now, 5m ago, 3h ago, 2d ago.
func agoLabel(_ ts: Double) -> String {
    let s = Date().timeIntervalSince1970 - ts
    if s < 60 { return "just now" }
    if s < 3600 { return "\(Int(s / 60))m ago" }
    if s < 86400 { return "\(Int(s / 3600))h ago" }
    return "\(Int(s / 86400))d ago"
}

let taskLine = try! NSRegularExpression(pattern: #"^(\s*)[-*+] \[( |x|X)\] ?(.*)$"#)

/// The notes (the page's `notes` state) and what changes them; the pane and the note window draw from here.
@MainActor @Observable
final class NotesStore {
    let client: Client
    var toast: (String, Toast.Kind) -> Void = { _, _ in }
    var list: [Note] = []
    var loaded = false
    var archive = false
    var view = UserDefaults.standard.string(forKey: "nanocode.notes.view") ?? "grid" { didSet { UserDefaults.standard.set(view, forKey: "nanocode.notes.view") } }
    var query = ""
    var select: Set<String>? = nil
    var fired = false                    // a reminder went off: the dot on Notes, until you look
    var pictures: [String: UIImage] = [:]
    private var timer: Task<Void, Never>? = nil

    init(client: Client) { self.client = client }

    func load() async {
        guard let j = try? await client.get("/v1/notes") else { return }
        list = j.arr("data").map(Note.init)
        loaded = true
        checkReminders()
    }

    var shown: [Note] {
        let words = query.lowercased().split(whereSeparator: \.isWhitespace).map(String.init)
        return list.filter { n in n.archived == archive && words.allSatisfy { (n.title + "\n" + n.content).lowercased().contains($0) } }
    }

    @discardableResult
    func replace(_ n: Note) -> Note {
        if let i = list.firstIndex(where: { $0.id == n.id }) { list[i] = n } else { list.insert(n, at: 0) }
        list.sort { ($0.pinned ? 1 : 0, $0.sortOrder) > ($1.pinned ? 1 : 0, $1.sortOrder) }
        return n
    }

    func saveFields(_ n: Note, _ fields: JSON) async {
        do { replace(Note(try await client.call("PUT", "/v1/notes/" + n.id, fields))) }
        catch { toast(error.localizedDescription, .error); await load() }
    }

    func toggle(_ n: Note, index: Int, done: Bool) async {
        // ticked at once; the server's copy follows
        if let i = list.firstIndex(where: { $0.id == n.id }) { list[i].content = Self.setTask(list[i].content, index, done) }
        do { replace(Note(try await client.post("/v1/notes/" + n.id + "/toggle", ["index": index, "done": done]))) }
        catch { toast(error.localizedDescription, .error); await load() }
    }

    static func setTask(_ content: String, _ index: Int, _ done: Bool) -> String {
        var lines = content.components(separatedBy: "\n"), k = 0
        for (i, l) in lines.enumerated() {
            let ns = l as NSString
            guard let m = taskLine.firstMatch(in: l, range: NSRange(location: 0, length: ns.length)) else { continue }
            if k == index { lines[i] = ns.replacingCharacters(in: m.range(at: 2), with: done ? "x" : " ") }
            k += 1
        }
        return lines.joined(separator: "\n")
    }

    /// Drag a card onto another: a sort_order between its new neighbours (higher = nearer the top).
    func move(_ n: Note, before target: Note, after: Bool) async {
        let group = shown.filter { $0.pinned == n.pinned && $0.id != n.id }
        guard var at = group.firstIndex(where: { $0.id == target.id }) else { return }
        if after { at += 1 }
        let above = at > 0 ? group[at - 1] : nil, below = at < group.count ? group[at] : nil
        let order = above != nil && below != nil ? (above!.sortOrder + below!.sortOrder) / 2
            : above != nil ? above!.sortOrder - 1 : below != nil ? below!.sortOrder + 1 : n.sortOrder
        var moved = n
        moved.sortOrder = order
        replace(moved)
        await saveFields(moved, ["sort_order": order])
    }

    func delete(_ ids: Set<String>) async {
        for id in ids { do { try await client.call("DELETE", "/v1/notes/" + id) } catch { toast(error.localizedDescription, .error) } }
        list.removeAll { ids.contains($0.id) }
    }

    func picture(_ name: String) async -> UIImage? {
        if let img = pictures[name] { return img }
        guard let (data, _) = try? await client.data("/v1/notes/files/" + (name.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? name)),
              let img = UIImage(data: data) else { return nil }
        pictures[name] = img
        return img
    }

    func upload(_ data: Data, type: String) async -> String? {
        do { return try await client.post("/v1/notes/files", ["data": "data:" + type + ";base64," + data.base64EncodedString()]).str("name") }
        catch { toast(error.localizedDescription, .error); return nil }
    }

    /// A note as a Markdown file with your next message (sendNotesToChat).
    static func attachment(_ n: Note) -> Attachment {
        let text = (n.title.isEmpty ? "" : "# " + n.title + "\n\n") + n.content
        let slug = (n.title.isEmpty ? "untitled" : n.title).replacingOccurrences(of: #"[^\w\- ]+"#, with: "", options: .regularExpression)
            .trimmingCharacters(in: .whitespaces).replacingOccurrences(of: #"\s+"#, with: "-", options: .regularExpression)
        let name = "note-" + (slug.isEmpty ? n.id : String(slug.prefix(40))) + ".md"
        let data = Data(text.utf8)
        return Attachment(name: name, image: false, data: "data:text/markdown;base64," + data.base64EncodedString(), size: data.count)
    }

    // MARK: Reminders: checked every 30 s while the app is open; one that's due shows a toast and a notification once.

    private var firedKeys: [String] {
        get { UserDefaults.standard.stringArray(forKey: "nanocode.notes.fired") ?? [] }
        set { UserDefaults.standard.set(Array(newValue.suffix(300)), forKey: "nanocode.notes.fired") }
    }

    func checkReminders() {
        var keys = firedKeys
        let now = Date()
        for n in list where !n.archived {
            guard let d = n.dueDate, let due = n.due else { continue }
            let key = n.id + "@" + d
            if due > now || keys.contains(key) { continue }
            keys.append(key)
            if now.timeIntervalSince(due) < 6 * 3600 {
                fired = true
                let what = !n.title.isEmpty ? n.title : String((n.content.components(separatedBy: "\n").first ?? "").prefix(60))
                toast("⏰ " + (what.isEmpty ? "Reminder" : what), .warning)
                let c = UNMutableNotificationContent()
                c.body = "Notification"; c.sound = .default
                UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: key, content: c, trigger: nil))
            }
            if n.repeatRule != "none" {
                Task { if let j = try? await client.post("/v1/notes/" + n.id + "/fired") { replace(Note(j)) } }
            }
        }
        firedKeys = keys
    }

    func isFiredNow(_ n: Note) -> Bool {
        guard let d = n.dueDate, let due = n.due, due <= Date() else { return false }
        return fired && firedKeys.contains(n.id + "@" + d)
    }
}

/// One note being edited (notes.editing): saved a moment after you stop typing, and when the window closes.
@MainActor @Observable
final class NoteDraft {
    var id: String?
    var title: String
    var content: String
    var color: String
    var pinned: Bool
    var archived: Bool
    var due: Date?
    var repeatRule: String
    var images: [String]
    var updatedAt: Double = 0
    var shareToken: String? = nil
    var shareMode: String? = nil
    var state = ""                        // "…", "saved"
    var showRemind = false
    var panel: Panel = .body
    enum Panel { case body, history, share }
    private var savedAs = ""
    private var saving = false
    private var again = false
    private var overwrite = false
    private var timer: Task<Void, Never>? = nil
    let store: NotesStore

    init(_ n: Note?, store: NotesStore, title: String = "", checklist: Bool = false) {
        self.store = store
        id = n?.id
        self.title = n?.title ?? title
        content = n?.content ?? (checklist ? "- [ ] " : "")
        color = n?.color ?? ""
        pinned = n?.pinned ?? false
        archived = n?.archived ?? false
        due = n?.due
        repeatRule = n?.dueDate != nil ? (n?.repeatRule ?? "none") : "none"
        images = n?.images ?? []
        updatedAt = n?.updatedAt ?? 0
        shareToken = n?.shareToken
        shareMode = n?.shareMode
        showRemind = n?.dueDate != nil
        if n != nil { savedAs = snapshot }
    }

    var fields: JSON {
        ["title": title, "content": content, "color": color, "pinned": pinned, "due_date": due.map(isoLocal) ?? NSNull(),
         "repeat": due != nil ? repeatRule : "none", "images": images]
    }
    private var snapshot: String {
        [title, content, color, pinned ? "1" : "0", due.map(isoLocal) ?? "", due != nil ? repeatRule : "none", images.joined(separator: ",")].joined(separator: "\u{1}")
    }

    func queue(_ delay: Double = 0.6) {
        timer?.cancel()
        state = "…"
        timer = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000))
            if Task.isCancelled { return }
            await self?.save()
        }
    }

    func save() async {
        timer?.cancel(); timer = nil
        let empty = title.trimmingCharacters(in: .whitespaces).isEmpty
            && content.replacingOccurrences(of: #"- \[ \] ?"#, with: "", options: .regularExpression).trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && images.isEmpty
        if id == nil && empty { state = ""; return }
        let snap = snapshot
        if id != nil && snap == savedAs { if state == "…" { state = "saved" }; return }
        if saving { again = true; return }
        saving = true
        defer {
            saving = false
            if again { again = false; Task { await save() } }
        }
        do {
            var body = fields
            let j: JSON
            if let id {
                body["base_updated_at"] = updatedAt
                if overwrite { body["keep_version"] = true }
                j = try await store.client.call("PUT", "/v1/notes/" + id, body)
            } else {
                j = try await store.client.post("/v1/notes", body)
            }
            let n = Note(j)
            id = n.id; updatedAt = n.updatedAt; savedAs = snap; overwrite = false; state = "saved"
            store.replace(n)
        } catch {
            state = ""
            if error.localizedDescription.contains("changed elsewhere") {
                // what you typed wins (saved on top of theirs); theirs is kept in the note's history
                await store.load()
                if let now = store.list.first(where: { $0.id == id }) {
                    updatedAt = now.updatedAt; again = true; overwrite = true
                    store.toast("This note was also changed elsewhere: your text is kept, and theirs is in History", .warning)
                }
            } else { store.toast("Not saved: " + error.localizedDescription, .error) }
        }
    }

    /// The Checklist button: every line an item, or (all already are) plain lines again.
    func toggleChecklist() {
        let lines = content.components(separatedBy: "\n")
        let isTask = { (l: String) in taskLine.firstMatch(in: l, range: NSRange(location: 0, length: (l as NSString).length)) != nil }
        let all = lines.filter { !$0.trimmingCharacters(in: .whitespaces).isEmpty }.allSatisfy(isTask)
        let out = lines.map { l -> String in
            if l.trimmingCharacters(in: .whitespaces).isEmpty { return l }
            if all { return l.replacingOccurrences(of: #"^(\s*)[-*+] \[[ xX]\] ?"#, with: "$1", options: .regularExpression) }
            return isTask(l) ? l : l.replacingOccurrences(of: #"^(\s*)(?:[-*+] )?"#, with: "$1- [ ] ", options: .regularExpression)
        }.joined(separator: "\n")
        content = out.isEmpty ? "- [ ] " : out
        queue(0)
    }

    /// Enter in a checklist line starts the next item; an empty item ends the list. Called with the text after a change.
    func continueChecklist(old: String, new: String) -> String? {
        guard new.count == old.count + 1, new.hasSuffix("\n") || new.contains("\n") else { return nil }
        // the one inserted character is a line break: find where
        let o = Array(old), n = Array(new)
        var i = 0
        while i < o.count && o[i] == n[i] { i += 1 }
        guard n[i] == "\n" else { return nil }
        let before = String(n[..<i]), after = String(n[(i + 1)...])
        let line = String(before.split(separator: "\n", omittingEmptySubsequences: false).last ?? "")
        let ns = line as NSString
        guard let m = taskLine.firstMatch(in: line, range: NSRange(location: 0, length: ns.length)) else { return nil }
        let indent = ns.substring(with: m.range(at: 1)), text = ns.substring(with: m.range(at: 3))
        if text.trimmingCharacters(in: .whitespaces).isEmpty {
            return String(before.dropLast(line.count)) + after         // an empty item: the list ends
        }
        return before + "\n" + indent + "- [ ] " + after
    }
}
