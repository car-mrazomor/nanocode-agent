import SwiftUI
import Observation
import UserNotifications

/// One connected server: the page's `state` and the functions that change it (connect, loadSessions, openSession,
/// newChat, submit, followRun, command, stop, and the message actions), in the same order of events.
@MainActor @Observable
final class ChatModel {
    let server: Server
    let client: Client
    weak var theme: ThemeStore?
    var onLeave: ((String?) -> Void)?

    // what the server is
    var ws = Workspace()
    var connected = false
    var sessions: [SessionInfo] = []
    var providers: [Provider]? = nil
    private var providersAt = Date.distantPast

    // the chat on screen
    var sessionID: String? = nil
    var title = ""
    var items: [ChatItem] = []
    var hiddenEarlier = 0                // a long chat: entries not drawn yet (Show earlier messages)
    private var hiddenUsers = 0
    private var chatShow = 150
    var ctx: ContextInfo? = nil
    var typing: (label: String, since: Date?)? = nil
    var opening = false

    // the turn
    var busy = false
    var runID: String? = nil
    var running: [String: String] = [:] // chat → run answering in it
    var mode = "build"
    var temp = false
    private var view = 0                 // which chat is shown: a turn in another one goes on in the background
    private var pendingVariantKey: String? = nil
    private var variants: [String: [String]] = [:]

    // the message box
    var input = "" { didSet { saveDraftSoon() } }
    var attachments: [Attachment] = []
    var held: (body: JSON, text: String, bubble: UserMsg, attached: [Attachment])? = nil

    // around it
    var toasts: [Toast] = []
    var offline = false
    var reconnecting = false
    var scrollTick = 0                   // bump: scroll to the end
    var updateNote: String? = nil
    var popMenu: MenuRequest? = nil      // a menu a message asked for (a reply's ···), shown over everything

    // Notes and Notebooks: the pane over the chat (one or the other), the note being edited, the open notebook
    enum Pane { case notes, books }
    var pane: Pane? = nil
    var noteDraft: NoteDraft? = nil
    let notes: NotesStore
    let books: NotebooksStore

    init(server: Server, key: String) {
        self.server = server
        client = Client(server: server, key: key)
        notes = NotesStore(client: client)
        books = NotebooksStore(client: client)
        client.onReachability = { [weak self] up in Task { @MainActor in self?.setOffline(!up) } }
        client.onUnauthorized = { [weak self] in Task { @MainActor in self?.onLeave?("That key didn't work: paste it again.") } }
    }

    // MARK: - Connect

    func connect() async {
        do {
            try await client.get("/v1/capabilities")
        } catch let e as Client.APIError {
            if !e.unauthorized { onLeave?("Can't reach nanocode: " + e.message) }
            return
        } catch { onLeave?(error.localizedDescription); return }
        connected = true
        notes.toast = { [weak self] t, k in self?.toast(t, k) }
        books.toast = { [weak self] t, k in self?.toast(t, k) }
        Task { await notes.load(); await reminderLoop() }
        #if DEBUG
        switch ProcessInfo.processInfo.environment["NANOCODE_DEV_OPEN"] ?? "" {
        case "notes": openPane(.notes)
        case "notebooks": openPane(.books)
        case let n where n.hasPrefix("book."):
            await books.openBook(String(n.dropFirst(5)))
            if ProcessInfo.processInfo.environment["NANOCODE_DEV_RUNALL"] != nil { books.runAll() }
        case let n where n.hasPrefix("note."):
            await notes.load(); openPane(.notes)
            if let note = notes.list.first(where: { $0.title == String(n.dropFirst(5)) }) { openNote(note) }
        default: break
        }
        #endif
        await loadWorkspace()
        await loadSessions()
        var last = UserDefaults.standard.string(forKey: lastSessionKey)
        #if DEBUG
        if let s = ProcessInfo.processInfo.environment["NANOCODE_DEV_SESSION"] { last = s }
        #endif
        if let last { await openSession(last, quiet: true) }
        if sessionID == nil { restoreDraft() }
        Task { await healthLoop() }
        #if DEBUG
        if let text = ProcessInfo.processInfo.environment["NANOCODE_DEV_SEND"] {
            newChat()
            if ProcessInfo.processInfo.environment["NANOCODE_DEV_TEMP"] != nil { setTemporary(true) }
            input = text; await submit()
        }
        #endif
    }

    private var lastSessionKey: String { "nanocode.session." + server.id.uuidString }

    func loadWorkspace() async {
        guard let j = try? await client.get("/v1/workspace") else { return }
        ws = Workspace(j)
        theme?.registerServerThemes(ws.themes)
        if sessionID == nil && !busy { mode = ws.mode == "plan" ? "plan" : "build" }
    }

    func loadSessions() async {
        guard let j = try? await client.get("/v1/sessions") else { return }
        sessions = j.arr("data").map(SessionInfo.init)
    }

    /// checkHealth: every 30 s while down or idle, the server's version (a newer one installed → restart note).
    private func healthLoop() async {
        while !Task.isCancelled {
            try? await Task.sleep(nanoseconds: 30_000_000_000)
            if let h = await NanocodeAPI.health(server) {
                setOffline(false)
                if let v = h.version, let i = h.installed, v != i { updateNote = "nanocode was updated: restart nanocode serve to use it" }
                else if let v = h.version, !ws.version.isEmpty, v != ws.version { await loadWorkspace(); updateNote = nil }
            } else { setOffline(true) }
        }
    }

    private func setOffline(_ down: Bool) {
        guard down != offline else { return }
        offline = down
        if !down { reconnecting = false; Task { await flushHeld(); await loadSessions() } }
    }

    // MARK: - Toasts

    func toast(_ text: String, _ kind: Toast.Kind = .info) {
        let t = Toast(text: text, kind: kind)
        withAnimation(.timingCurve(0.22, 1, 0.36, 1, duration: 0.45)) { toasts.append(t) }
        Task {
            try? await Task.sleep(nanoseconds: kind == .error ? 6_000_000_000 : 3_500_000_000)
            withAnimation(.timingCurve(0.22, 1, 0.36, 1, duration: 0.35)) { toasts.removeAll { $0.id == t.id } }
        }
    }

    // MARK: - Chats

    func openSession(_ id: String, quiet: Bool = false, keepShow: Bool = false) async {
        if id != sessionID && !keepShow { chatShow = 150 }
        opening = true
        defer { opening = false }
        let data: JSON
        do { data = try await client.get("/v1/sessions/" + id.urlPath) }
        catch {
            if !quiet { toast(error.localizedDescription, .error) } else { UserDefaults.standard.removeObject(forKey: lastSessionKey) }
            return
        }
        view += 1
        if temp && id != sessionID { endTemporary(silent: true) }
        sessionID = id
        UserDefaults.standard.set(id, forKey: lastSessionKey)
        restoreDraft()
        typing = nil
        var out: [ChatItem] = []
        var tools: [String: (ToolNode, ToolThread)] = [:]
        var sent: [String: SentMsg] = [:]
        let turns = data.arr("turns")
        let from = turns.count > chatShow ? turns.count - chatShow : 0
        hiddenEarlier = from
        hiddenUsers = turns.prefix(from).filter { $0.str("role") == "user" }.count
        let shown = Array(turns[from...])
        // a turn's last reply (before your next message, or the end): the one with the numbers and actions
        var lastOfTurn = Set<Int>(), lastAi = -1
        for (i, t) in shown.enumerated() {
            if t.str("role") == "assistant" { lastAi = i } else if t.str("role") == "user", lastAi >= 0 { lastOfTurn.insert(lastAi); lastAi = -1 }
        }
        let run = data.obj("run")
        if lastAi >= 0 && run == nil { lastOfTurn.insert(lastAi) }
        let chatModel = data.str("model") ?? ""
        for (i, t) in shown.enumerated() {
            let time = t.num("time").map { Date(timeIntervalSince1970: $0) }
            switch t.str("role") {
            case "user":
                let (text, files) = splitFiles(t.str("text") ?? "")
                let imgs = (t["images"] as? [String] ?? []).map { ImageRef.server($0) }
                let shownText = imgs.isEmpty ? text : text.replacingOccurrences(of: #"\n?\[\d+ images?\]$"#, with: "", options: .regularExpression).trimmingCharacters(in: .whitespacesAndNewlines)
                out.append(.user(UserMsg(text: shownText, files: files, images: imgs, time: time)))
            case "assistant":
                let st = t.obj("stats")
                let m = AIMsg(text: t.str("text") ?? "", model: st?.str("model") ?? chatModel, time: time)
                let vs = t.arr("variants").map { $0.str("text") ?? "" }
                if !vs.isEmpty { m.variants = vs + [m.text]; m.variant = m.variants.count - 1 }
                if lastOfTurn.contains(i) { m.footer = statsParts(st) }
                out.append(.ai(m))
            case "tool":
                let callID = t.str("id") ?? UUID().uuidString, name = t.str("name") ?? "tool"
                if name == "send_file" {
                    let s = SentMsg(sending: fileLabel(((t["arguments"] as? JSON)?.str("path")) ?? ""))
                    sent[callID] = s; out.append(.sent(s)); continue
                }
                let node = ToolNode(callID: callID, name: name, args: t["arguments"])
                let thread: ToolThread
                if case .thread(let last)? = out.last { thread = last } else { thread = ToolThread(); out.append(.thread(thread)) }
                thread.nodes.append(node)
                tools[callID] = (node, thread)
            case "tool_result":
                let id = t.str("id") ?? ""
                if let s = sent[id] { fillSent(s, t.str("text") ?? "", error: t.bool("is_error")) }
                else if let (node, _) = tools[id] { node.output = t.str("text") ?? ""; node.state = t.bool("is_error") ? .error : .done }
            case "screen":
                out.append(.term(TermMsg(text: t.str("text") ?? "", screen: true)))
            default: break
            }
        }
        // tools that never reported back
        for case .thread(let th) in out { for n in th.nodes where n.state == .running && run == nil { n.state = .stopped } }
        items = out
        // variants made while the app was open
        applyPendingVariant()
        title = data.str("title") ?? (run.map { String(splitFiles($0.str("prompt") ?? "").text.prefix(60)) } ?? "")
        scrollTick += 1
        Task { await loadSessions() }
        Task { await loadContext() }
        if let run, let runID = run.str("id") {
            items.append(.user(UserMsg(text: splitFiles(run.str("prompt") ?? "").text, time: nil)))
            scrollTick += 1
            await followRun(runID, text: run.str("prompt") ?? "")
        }
    }

    func showEarlier() async {
        guard let id = sessionID else { return }
        chatShow = .max
        await openSession(id, quiet: true, keepShow: true)
    }

    func newChat() {
        view += 1
        if temp { endTemporary(silent: true) }
        sessionID = nil
        hiddenUsers = 0; hiddenEarlier = 0
        items = []
        typing = nil
        title = ""
        ctx = nil
        UserDefaults.standard.removeObject(forKey: lastSessionKey)
        restoreDraft()
        if !busy { mode = ws.mode == "plan" ? "plan" : "build" }
        Task { await loadSessions() }
    }

    // MARK: - Notes and Notebooks

    /// toggleNotes: the pane shows your notes or the notebooks; the same one again closes it.
    func openPane(_ what: Pane) {
        withAnimation(.easeOut(duration: 0.2)) { pane = what }
        if what == .notes { notes.fired = false }
    }

    func closePane() {
        Task { await closeNote() }
        withAnimation(.easeOut(duration: 0.2)) { pane = nil }
    }

    func openNote(_ n: Note?, checklist: Bool = false) {
        withAnimation(.easeOut(duration: 0.15)) { noteDraft = NoteDraft(n, store: notes, checklist: checklist) }
    }

    func closeNote() async {
        guard let d = noteDraft else { return }
        await d.save()
        if noteDraft === d { withAnimation(.easeOut(duration: 0.15)) { noteDraft = nil } }
    }

    func deleteNote(_ d: NoteDraft) async {
        guard let id = d.id else { return }
        do { try await client.call("DELETE", "/v1/notes/" + id) } catch { toast(error.localizedDescription, .error); return }
        notes.list.removeAll { $0.id == id }
        noteDraft = nil
        toast("Note deleted", .success)
    }

    func archiveNote(_ d: NoteDraft) async {
        await d.save()
        guard let n = notes.list.first(where: { $0.id == d.id }) else { return }
        await notes.saveFields(n, ["archived": !n.archived])
        toast(n.archived ? "Unarchived" : "Archived", .success)
        noteDraft = nil
    }

    /// To chat: the note goes with your next message as a Markdown file.
    func noteToChat(_ d: NoteDraft) async {
        await d.save()
        guard let n = notes.list.first(where: { $0.id == d.id }) else { return }
        noteDraft = nil
        attachments.append(NotesStore.attachment(n))
        toast("The note goes with your next message", .success)
        closePane()
    }

    /// Reminders are checked every 30 s, the notes fetched again every 2 minutes (the model may have changed them).
    private func reminderLoop() async {
        var tick = 0
        while connected {
            try? await Task.sleep(nanoseconds: 30_000_000_000)
            tick += 1
            if tick % 4 == 0 { await notes.load() } else { notes.checkReminders() }
            if tick % 4 == 0, books.open != nil { await books.touched() }
        }
    }

    // MARK: - Temporary chat

    func setTemporary(_ on: Bool) {
        if on {
            if sessionID != nil || !items.isEmpty { newChat() }
            temp = true
            title = "Temporary chat"
        } else { endTemporary(silent: false) }
    }

    func endTemporary(silent: Bool) {
        let id = sessionID
        let was = temp
        temp = false
        if was, let id { Task { _ = try? await client.call("DELETE", "/v1/sessions/" + id.urlPath) } }
        if !silent && was { newChat() }
    }

    // MARK: - Mode, model, thinking

    func setMode(_ m: String, quiet: Bool = false) {
        mode = m == "plan" ? "plan" : "build"
        if !quiet {
            toast(mode == "plan" ? "Plan mode: the model explores and plans, no edits" : "Build mode: the model edits files and runs commands",
                  mode == "plan" ? .warning : .success)
        }
    }

    func setModel(_ id: String) {
        Task { await command("/model " + id, quiet: true) { _ in self.toast("Model: " + id, .success) } }
    }

    func setThink(_ level: String) {
        Task { await command("/think " + level, quiet: true) { _ in self.toast("Thinking: " + level, .success) } }
    }

    func loadProviders(force: Bool = false) async {
        if !force, providers != nil, Date().timeIntervalSince(providersAt) < 30 { return }
        providers = (try? await client.get("/v1/providers"))?.arr("data").map(Provider.init)
        providersAt = Date()
    }

    func switchProvider(_ p: Provider) async {
        if busy { toast("Wait for the reply to finish (or stop it)", .warning); return }
        typing = ("Switching to " + p.label, nil)
        do { try await client.post("/v1/provider", ["provider": p.id]) }
        catch { typing = nil; toast(error.localizedDescription, .error); return }
        typing = nil
        toast("Switched to " + p.label, .success)
        await loadWorkspace()
        providers = nil
    }

    // MARK: - Context

    func loadContext() async {
        guard let id = sessionID, !temp || true else { ctx = nil; return }
        guard let j = try? await client.get("/v1/sessions/" + id.urlPath + "/context") else {
            if sessionID == id { ctx = nil }
            return
        }
        if sessionID == id { ctx = ContextInfo(j) }
    }

    func setAutoCompact(_ on: Bool) async {
        do { try await client.post("/v1/context", ["auto_compact": on]); await loadContext() }
        catch { toast(error.localizedDescription, .error) }
    }

    // MARK: - Sending

    /// submit(): a slash command, or a message (with its attachments) as a run that's then followed.
    func submit() async {
        let text = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard (!text.isEmpty || !attachments.isEmpty), !busy else { return }
        if held != nil { toast("A message is already waiting for the connection", .warning); return }
        if (text.hasPrefix("/") || text.hasPrefix("#")) && attachments.isEmpty {
            let parts = text.split(separator: " ", maxSplits: 1).map(String.init)
            let word = parts[0], arg = parts.count > 1 ? parts[1] : ""
            switch word {
            case "/new", "/c", "/clear": input = ""; newChat(); return
            case "/fork": input = ""; await forkChat(sessionID); return
            case "/theme" where !arg.isEmpty && (theme?.exists(arg) ?? false): input = ""; theme?.pick(arg); toast("Theme: " + arg, .success); return
            case "/plan" where arg.isEmpty: input = ""; setMode("plan"); return
            case "/build" where arg.isEmpty: input = ""; setMode("build"); return
            default: break
            }
            input = ""; saveDraft()
            if word == "/plan" || word == "/build" { setMode(String(word.dropFirst()), quiet: true) }
            items.append(.user(UserMsg(text: text, time: Date(), isCommand: true))); scrollTick += 1
            await command(text)
            return
        }
        input = ""; saveDraft()
        Task { await requestNotifications() }        // asked once, beside the send: never holds the message up
        let attached = attachments; attachments = []
        let imgs = attached.filter(\.image), files = attached.filter { !$0.image }
        let bubble = UserMsg(text: text, files: files.map(\.name), images: imgs.map { .data($0.data) }, time: Date())
        for f in files { bubble.local[f.name] = f.data }
        items.append(.user(bubble)); scrollTick += 1
        var body: JSON
        if attached.isEmpty { body = ["input": text] }
        else {
            var content: [JSON] = [["type": "input_text", "text": text]]
            content += imgs.map { ["type": "input_image", "image_url": $0.data] }
            content += files.map { ["type": "input_file", "filename": $0.name, "file_data": $0.data] }
            body = ["input": [["role": "user", "content": content]]]
        }
        if let s = sessionID { body["session_id"] = s }
        body["mode"] = mode
        if temp { body["temporary"] = true }
        await send(body: body, text: text, bubble: bubble, attached: attached)
    }

    private func send(body: JSON, text: String, bubble: UserMsg, attached: [Attachment]) async {
        setBusy(true)
        typing = ("Sending", Date())
        let run: String
        do { run = try await client.post("/v1/runs", body).str("run_id") ?? "" }
        catch let e as Client.APIError {
            setBusy(false); typing = nil
            if e.unreachable {                   // goes when it's back
                bubble.waiting = true
                held = (body, text, bubble, attached)
                return
            }
            items.removeAll { $0.id == bubble.id }     // not sent: back to the box
            if input.trimmingCharacters(in: .whitespaces).isEmpty { input = text }
            attachments.insert(contentsOf: attached, at: 0)
            if !e.unauthorized { toast("Not sent: " + e.message, .error) }
            return
        } catch { setBusy(false); typing = nil; return }
        await followRun(run, text: text)
    }

    private func flushHeld() async {
        guard let h = held, !busy else { return }
        held = nil
        h.bubble.waiting = false
        await send(body: h.body, text: h.text, bubble: h.bubble, attached: h.attached)
    }

    func cancelHeld() {
        guard let h = held else { return }
        held = nil
        items.removeAll { $0.id == h.bubble.id }
        input = h.text
        attachments = h.attached
    }

    /// followRun: the reply, tool calls, then tokens and cost. Picks up a turn already running too.
    func followRun(_ run: String, text: String) async {
        setBusy(true)
        if typing == nil || typing?.label == "Sending" { typing = ("Waiting", typing?.since ?? Date()) }
        var reply: AIMsg? = nil
        var sid = sessionID
        let myView = view
        var ended: JSON? = nil, gone = false
        var tools: [String: ToolNode] = [:], sentFiles: [String: SentMsg] = [:]
        let shown = { [unowned self] in self.view == myView }
        if let sid { running[sid] = run }
        runID = run
        do {
            try await client.events("/v1/runs/" + run + "/events", onReconnecting: { [weak self] in
                guard let self, shown() else { return }
                self.reconnecting = true
                self.typing = ("Reconnecting", nil)
            }) { [weak self] ev in
                guard let self else { return }
                let name = ev.str("event") ?? ""
                if name == "run.started", let s = ev.str("session_id"), sid != s {
                    if let old = sid { self.running[old] = nil }
                    sid = s; self.running[s] = run
                    Task { await self.loadSessions() }
                }
                if ["run.completed", "run.failed", "run.cancelled"].contains(name) { ended = ev }
                guard shown() else { return }
                self.reconnecting = false
                switch name {
                case "run.started":
                    self.sessionID = ev.str("session_id")
                    if self.temp { self.title = "Temporary chat" }
                    else if let s = self.sessionID { UserDefaults.standard.set(s, forKey: self.lastSessionKey) }
                    if self.title.isEmpty { self.title = String(splitFiles(text).text.prefix(60)) }
                case "delta":
                    if reply == nil {
                        let m = AIMsg(text: "", model: self.ws.model, time: Date())
                        reply = m; self.items.append(.ai(m)); self.typing = nil
                    }
                    reply?.text += ev.str("text") ?? ""
                    self.scrollTick += 1
                case "text_end":
                    reply = nil
                case "tool.started":
                    reply = nil
                    self.typing = nil
                    let callID = ev.str("id") ?? UUID().uuidString, toolName = ev.str("name") ?? "tool"
                    if toolName == "send_file" {
                        let s = SentMsg(sending: fileLabel((ev["arguments"] as? JSON)?.str("path") ?? ""))
                        sentFiles[callID] = s; self.items.append(.sent(s))
                    } else {
                        let node = ToolNode(callID: callID, name: toolName, args: ev["arguments"])
                        if case .thread(let t)? = self.items.last { t.nodes.append(node) }
                        else { let t = ToolThread(); t.nodes.append(node); self.items.append(.thread(t)) }
                        tools[callID] = node
                    }
                    self.scrollTick += 1
                case "tool.completed":
                    if ev.str("name") == "notebook" { Task { await self.books.touched() } }
                    if ev.str("name") == "notes" { Task { await self.notes.load() } }
                    let callID = ev.str("id") ?? ""
                    if let s = sentFiles[callID] { self.fillSent(s, ev.str("output") ?? "", error: ev.bool("is_error")) }
                    else if let n = tools[callID] { n.output = ev.str("output") ?? ""; n.state = ev.bool("is_error") ? .error : .done }
                    self.typing = ("Thinking", nil)
                    self.scrollTick += 1
                case "output":
                    if case .term(let t)? = self.items.last { t.text += ev.str("text") ?? "" }
                    else { self.items.append(.term(TermMsg(text: ev.str("text") ?? ""))) }
                case "run.completed", "run.failed", "run.cancelled":
                    let u = ev.obj("usage") ?? [:]
                    var parts: [String] = []
                    if name == "run.cancelled" { parts.append("stopped") }
                    if self.mode == "plan" { parts.append("plan") }
                    if let i = u.num("input_tokens"), i > 0 { parts.append(fmtTokens(i) + " in · " + fmtTokens(u.num("output_tokens") ?? 0) + " out") }
                    if let c = u.num("cost"), c > 0 { parts.append(String(format: "$%.4f", c)) }
                    self.typing = nil
                    self.replyFooter(parts)
                    if let err = ev.str("error") { self.items.append(.error(UUID(), "⏺ " + err, retry: true)) }
                    self.scrollTick += 1
                default: break
                }
            }
        } catch let e as Client.APIError {
            if e.gone && shown() {
                toast("That reply was interrupted: the server restarted. The chat is shown as it was saved.", .warning)
                gone = true
            } else if !e.unauthorized && shown() {
                items.append(.error(UUID(), "⏺ " + e.message, retry: false))
            }
        } catch {}
        if let sid, running[sid] == run { running[sid] = nil }
        if shown() {
            runID = nil
            setBusy(false)
            typing = nil
            reconnecting = false
            settleTools()
            scrollTick += 1
            Task { await loadContext() }
            if UIApplication.shared.applicationState != .active { notify() }
        } else if let ended {
            let name = sessions.first { $0.id == sid }?.title ?? String(splitFiles(text).text.prefix(40))
            let ev = ended.str("event")
            toast((ev == "run.failed" ? "Failed in “" : ev == "run.cancelled" ? "Stopped in “" : "Reply ready in “") + name + "”",
                  ev == "run.failed" ? .error : .success)
            notify()
        }
        await loadSessions()
        if gone, let sid, shown() { await openSession(sid, quiet: true) }
    }

    /// replyFooter: the numbers under the last reply (or a ▣ line when there's no reply to put them under).
    private func replyFooter(_ parts: [String]) {
        let lastAI = items.last { if case .ai = $0 { return true }; return false }
        if case .ai(let m)? = lastAI, m.footer == nil {
            m.footer = parts
            m.pulse += 1
            applyPendingVariant()
        } else {
            items.append(.meta(UUID(), parts.joined(separator: " · ")))
        }
    }

    private func settleTools() {
        for case .thread(let t) in items { for n in t.nodes where n.state == .running { n.state = .stopped } }
    }

    private func setBusy(_ b: Bool) { busy = b }

    func stop() async {
        guard let run = runID else { return }
        typing = ("Stopping", nil)
        _ = try? await client.post("/v1/runs/" + run + "/stop")
    }

    /// command(text): a slash command on the server, its terminal output into the chat (or `into` a tool page, or
    /// nowhere when quiet). Commands that start a turn (/compact, a skill) stream it like a message.
    @discardableResult
    func command(_ text: String, quiet: Bool = false, panel: TermMsg? = nil, confirmed: Bool = false,
                 done: ((String) -> Void)? = nil) async -> String {
        if busy && panel == nil { toast("Wait for the reply to finish (or stop it)", .warning); return "" }
        let target: TermMsg? = panel ?? (quiet ? nil : TermMsg(text: ""))
        let own = panel == nil && !quiet
        if let target, panel == nil { items.append(.term(target)) }
        if own { setBusy(true); typing = (String(text.split(separator: " ").first ?? ""), nil) }
        var output = "", failed: String? = nil
        var reply: AIMsg? = nil
        var tools: [String: ToolNode] = [:]
        let myView = view
        do {
            var body: JSON = ["input": text, "command": true, "confirmed": confirmed]
            if panel == nil && !quiet { if let s = sessionID { body["session_id"] = s }; body["mode"] = mode }
            let started = try await client.post("/v1/runs", body)
            let run = started.str("run_id") ?? ""
            if own { runID = run }
            try await client.events("/v1/runs/" + run + "/events") { [weak self] ev in
                guard let self else { return }
                let name = ev.str("event") ?? ""
                if name == "run.failed" { failed = ev.str("error") ?? "failed" }
                guard panel != nil || self.view == myView else { return }
                switch name {
                case "run.started" where own && self.sessionID == nil:
                    self.sessionID = ev.str("session_id")
                case "output":
                    output += ev.str("text") ?? ""
                    target?.text = output.replacingOccurrences(of: #"\n+$"#, with: "", options: .regularExpression)
                case "delta" where panel == nil:
                    if reply == nil { let m = AIMsg(text: "", model: self.ws.model, time: Date()); reply = m; self.items.append(.ai(m)) }
                    reply?.text += ev.str("text") ?? ""; self.typing = nil; self.scrollTick += 1
                case "text_end": reply = nil
                case "tool.started" where panel == nil:
                    reply = nil
                    let node = ToolNode(callID: ev.str("id") ?? "", name: ev.str("name") ?? "tool", args: ev["arguments"])
                    if case .thread(let t)? = self.items.last { t.nodes.append(node) } else { let t = ToolThread(); t.nodes.append(node); self.items.append(.thread(t)) }
                    tools[node.callID] = node
                case "tool.completed":
                    if let n = tools[ev.str("id") ?? ""] { n.output = ev.str("output") ?? ""; n.state = ev.bool("is_error") ? .error : .done }
                    self.typing = ("Thinking", nil)
                default: break
                }
                if panel == nil && !quiet { self.scrollTick += 1 }
            }
        } catch { failed = error.localizedDescription }
        if own && view == myView { runID = nil; setBusy(false); typing = nil; settleTools(); Task { await loadContext() } }
        if let failed, failed != "unauthorized" {
            if let target { target.error = failed } else { toast(failed, .error) }
        } else if let target, panel == nil, output.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            items.removeAll { $0.id == target.id }
        }
        if failed == nil { done?(output) }
        if panel == nil { if !quiet { scrollTick += 1 }; await loadSessions() }
        if text.range(of: #"^/(model|think|plan|build)\b"#, options: .regularExpression) != nil { await loadWorkspace() }
        return output
    }

    // MARK: - Files from the model

    private func fillSent(_ s: SentMsg, _ output: String, error: Bool) {
        let re = try! NSRegularExpression(pattern: #"^sent to the user: (.*) \(([^)]*)\) \[file:([0-9a-f]{16}):([^\]]+)\]\n?([\s\S]*)$"#)
        let ns = output as NSString
        guard !error, let m = re.firstMatch(in: output, range: NSRange(location: 0, length: ns.length)) else {
            s.error = "couldn't send a file: " + output; s.done = true; return
        }
        s.name = ns.substring(with: m.range(at: 1)); s.size = ns.substring(with: m.range(at: 2))
        s.fileID = ns.substring(with: m.range(at: 3)); s.mime = ns.substring(with: m.range(at: 4)); s.caption = ns.substring(with: m.range(at: 5))
        s.done = true
    }

    // MARK: - Chat actions (the ⋯ menus)

    func forkChat(_ id: String?) async {
        guard let id else { toast("Nothing to fork yet: send a message first", .warning); return }
        if running[id] != nil { toast("Wait for that chat's reply to finish (or stop it)", .warning); return }
        do {
            let f = try await client.post("/v1/sessions/" + id.urlPath + "/fork")
            toast("Forked: " + (f.str("title") ?? ""), .success)
            if let fid = f.str("id") { await openSession(fid) }
        } catch { toast(error.localizedDescription, .error) }
    }

    /// exportChat: the file, for the share sheet.
    func exportChat(_ id: String?, format: String) async -> URL? {
        guard let id else { toast("Nothing to export yet: send a message first", .warning); return nil }
        do {
            let d = try await client.get("/v1/sessions/" + id.urlPath + "/export?format=" + format)
            let name = d.str("filename") ?? "chat.\(format)"
            let url = FileManager.default.temporaryDirectory.appending(path: name)
            try (d.str("content") ?? "").write(to: url, atomically: true, encoding: .utf8)
            toast("Exported " + name + (format == "json" ? " (the whole chat, tool output included)" : ""), .success)
            return url
        } catch { toast(error.localizedDescription, .error); return nil }
    }

    func copyChat() async {
        guard let id = sessionID else { toast("Send a message first", .warning); return }
        do {
            let d = try await client.get("/v1/sessions/" + id.urlPath + "/export?format=md")
            UIPasteboard.general.string = d.str("content") ?? ""
            toast("Copied the chat (Markdown)", .success)
        } catch { toast(error.localizedDescription, .error) }
    }

    func deleteChats(_ ids: [String], all: Bool = false) async {
        do {
            if all { try await client.post("/v1/sessions/delete", ["all": true]) }
            else if ids.count == 1 { try await client.call("DELETE", "/v1/sessions/" + ids[0].urlPath) }
            else { try await client.post("/v1/sessions/delete", ["ids": ids]) }
        } catch { toast(error.localizedDescription, .error); return }
        toast(all ? "Deleted every chat" : ids.count == 1 ? "Chat deleted" : "Deleted \(ids.count) chats", .success)
        if all || (sessionID.map { ids.contains($0) } ?? false) { newChat() }
        await loadSessions()
    }

    func rename(_ newTitle: String) async {
        guard let id = sessionID else { return }
        let t = newTitle.replacingOccurrences(of: #"\s+"#, with: " ", options: .regularExpression).trimmingCharacters(in: .whitespaces)
        guard !t.isEmpty, t != title else { return }
        do {
            let r = try await client.post("/v1/sessions/" + id.urlPath + "/rename", ["title": t])
            title = r.str("title") ?? t; toast("Renamed", .success); await loadSessions()
        } catch { toast(error.localizedDescription, .error) }
    }

    // MARK: - Message actions

    /// Your message number n (from 0), as the server counts them: slash commands aren't in the chat.
    func userIndex(_ m: UserMsg) -> Int {
        var n = hiddenUsers
        for item in items {
            if case .user(let u) = item, !u.isCommand {
                if u.id == m.id { return n }
                n += 1
            }
        }
        return -1
    }

    func canChange(_ m: UserMsg) -> Bool {
        if busy { toast("Wait for the reply to finish (or stop it)", .warning); return false }
        if sessionID == nil || userIndex(m) < 0 { toast("This message isn't saved yet", .warning); return false }
        return true
    }

    /// The message a reply answers: the last of yours before it.
    func question(of reply: AIMsg) -> UserMsg? {
        var last: UserMsg? = nil
        for item in items {
            if case .user(let u) = item, !u.isCommand { last = u }
            if case .ai(let a) = item, a.id == reply.id { return last }
        }
        return nil
    }

    /// How many messages come after this item (deleted by regenerate, resend…).
    func laterThan(_ id: UUID) -> Int {
        guard let i = items.firstIndex(where: { $0.id == id }) else { return 0 }
        return items[(i + 1)...].filter(\.isMessage).count
    }

    func deleteMessage(_ m: UserMsg) async {
        guard canChange(m), let id = sessionID else { return }
        do { try await client.post("/v1/sessions/" + id.urlPath + "/remove", ["message": userIndex(m)]) }
        catch { toast(error.localizedDescription, .error); return }
        toast("Message deleted", .success)
        await openSession(id, quiet: true)
    }

    /// Edit: this message and everything after it removed, then the new text sent with the same attachments.
    func editMessage(_ m: UserMsg, text: String) async {
        guard canChange(m), let id = sessionID else { return }
        guard let attached = await reattach(m) else { return }
        if text.trimmingCharacters(in: .whitespaces).isEmpty && attached.isEmpty { toast("Write something, or delete the message", .warning); return }
        do { try await client.post("/v1/sessions/" + id.urlPath + "/remove", ["message": userIndex(m), "following": true]) }
        catch { toast(error.localizedDescription, .error); return }
        await openSession(id, quiet: true)
        attachments.append(contentsOf: attached)
        input = text
        await submit()
    }

    func resend(_ m: UserMsg, keepVariants: String? = nil) async {
        guard canChange(m), let id = sessionID else { return }
        guard let attached = await reattach(m) else { return }
        do {
            try await client.post("/v1/sessions/" + id.urlPath + "/remove",
                                  ["message": userIndex(m), "following": true, "keep_reply": keepVariants != nil])
        } catch { toast(error.localizedDescription, .error); return }
        pendingVariantKey = keepVariants
        let text = m.text
        await openSession(id, quiet: true)
        await sendText(text, attached: attached)
    }

    func regenerate(_ reply: AIMsg) async {
        guard let q = question(of: reply), let id = sessionID else { toast("There's no message of yours before this reply", .warning); return }
        let key = id + ":\(userIndex(q))"
        var list = variants[key] ?? (reply.variants.isEmpty ? [] : reply.variants)
        if !list.contains(reply.text) { list.append(reply.text) }
        variants[key] = list
        await resend(q, keepVariants: key)
    }

    private func applyPendingVariant() {
        guard let id = sessionID else { return }
        for case .ai(let reply) in items {
            guard let q = question(of: reply) else { continue }
            let key = id + ":\(userIndex(q))"
            guard var list = variants[key] ?? (reply.variants.isEmpty ? nil : reply.variants) else { continue }
            if pendingVariantKey == key, reply.footer != nil, !list.contains(reply.text) { list.append(reply.text); pendingVariantKey = nil }
            variants[key] = list
            if list.count >= 2, reply.footer != nil {
                reply.variants = list.contains(reply.text) ? list : list + [reply.text]
                reply.variant = reply.variants.firstIndex(of: reply.text) ?? reply.variants.count - 1
            }
        }
    }

    func forkAndSend(_ q: UserMsg) async {
        guard canChange(q), let id = sessionID else { return }
        guard let attached = await reattach(q) else { return }
        do {
            let f = try await client.post("/v1/sessions/" + id.urlPath + "/fork", ["before": userIndex(q)])
            toast("Forked: " + (f.str("title") ?? ""), .success)
            if let fid = f.str("id") { await openSession(fid) }
            await sendText(q.text, attached: attached)
        } catch { toast(error.localizedDescription, .error) }
    }

    func forkFrom(_ reply: AIMsg) async {
        guard let id = sessionID else { toast("Nothing to fork yet", .warning); return }
        if running[id] != nil { toast("Wait for the reply to finish (or stop it)", .warning); return }
        let q = question(of: reply)
        do {
            let f = try await client.post("/v1/sessions/" + id.urlPath + "/fork", q.map { ["through": userIndex($0)] } ?? [:])
            toast("Forked: " + (f.str("title") ?? ""), .success)
            if let fid = f.str("id") { await openSession(fid) }
        } catch { toast(error.localizedDescription, .error) }
    }

    func editReply(_ reply: AIMsg, text: String) async {
        guard let q = question(of: reply), canChange(q), let id = sessionID else { return }
        if text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { toast("A reply can't be empty: delete it instead", .warning); return }
        let replies = items.compactMap { item -> AIMsg? in
            if case .ai(let a) = item, question(of: a)?.id == q.id, !a.text.trimmingCharacters(in: .whitespaces).isEmpty { return a }
            return nil
        }
        guard let part = replies.firstIndex(where: { $0.id == reply.id }) else { toast("This reply can't be edited", .warning); return }
        do { try await client.post("/v1/sessions/" + id.urlPath + "/edit-reply", ["message": userIndex(q), "part": part, "text": text]) }
        catch { toast(error.localizedDescription, .error); return }
        reply.text = text
        reply.editing = false
        toast("Reply edited", .success)
    }

    func askAbout(_ prompt: String) async {
        if busy { toast("Wait for the reply to finish (or stop it)", .warning); return }
        await sendText(prompt)
    }

    /// sendText: a text sent as if typed, keeping what's in the box for later.
    func sendText(_ text: String, attached: [Attachment] = []) async {
        let draft = input, kept = attachments
        attachments = attached
        input = text
        await submit()
        input = draft
        attachments = kept
    }

    func retryLast() async {
        guard let mine = items.last(where: { if case .user(let u) = $0 { return !u.isCommand }; return false }),
              case .user(let u) = mine else { toast("Nothing to retry", .warning); return }
        await resend(u)
    }

    /// reattach: a message's files and pictures as attachments again (kept here, or fetched from the server).
    private func reattach(_ m: UserMsg) async -> [Attachment]? {
        var out: [Attachment] = []
        do {
            for f in m.files {
                let name = f.split(separator: "/").last.map(String.init) ?? f
                if let local = m.local[f] ?? m.local[name] { out.append(Attachment(name: fileLabel(f), image: false, data: local, size: local.count)); continue }
                let (data, type) = try await client.data("/v1/uploads/" + name.urlPath)
                out.append(Attachment(name: fileLabel(f), image: false, data: "data:\(type);base64," + data.base64EncodedString(), size: data.count))
            }
            for img in m.images {
                switch img {
                case .data(let d): out.append(Attachment(name: "image", image: true, data: d, size: d.count))
                case .server(let name):
                    let (data, type) = try await client.data("/v1/images/" + name.urlPath)
                    out.append(Attachment(name: "image", image: true, data: "data:\(type.isEmpty ? "image/png" : type);base64," + data.base64EncodedString(),
                                          size: data.count, thumbnail: UIImage(data: data)))
                }
            }
        } catch { toast("Can't keep an attachment: " + error.localizedDescription, .error); return nil }
        return out
    }

    // MARK: - Drafts (what you're writing, kept for each chat)

    private var draftTask: Task<Void, Never>? = nil
    private var draftKey: String { "nanocode.draft." + server.id.uuidString + "." + (sessionID ?? "new") }
    private func saveDraftSoon() {
        draftTask?.cancel()
        draftTask = Task { try? await Task.sleep(nanoseconds: 400_000_000); if !Task.isCancelled { saveDraft() } }
    }
    func saveDraft() {
        if input.isEmpty { UserDefaults.standard.removeObject(forKey: draftKey) } else { UserDefaults.standard.set(input, forKey: draftKey) }
    }
    private func restoreDraft() {
        let v = UserDefaults.standard.string(forKey: draftKey) ?? ""
        if input != v { input = v }
    }

    // MARK: - Notifications

    private func requestNotifications() async {
        #if DEBUG
        if ProcessInfo.processInfo.environment["NANOCODE_DEV_URL"] != nil { return }
        #endif
        let c = UNUserNotificationCenter.current()
        if await c.notificationSettings().authorizationStatus == .notDetermined {
            _ = try? await c.requestAuthorization(options: [.alert, .sound])
        }
    }

    /// A reply finished while you weren't looking: just "Notification" (the banner already says it's nanocode).
    private func notify() {
        let content = UNMutableNotificationContent()
        content.body = "Notification"; content.sound = .default
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil))
    }

    // MARK: - Attachments

    static let pasteChars = 1500, pasteLines = 25

    func addImage(_ data: Data, name: String = "image") {
        guard let img = UIImage(data: data) else { return }
        let jpeg = img.jpegData(compressionQuality: 0.85) ?? data
        let isPNG = data.starts(with: [0x89, 0x50, 0x4E, 0x47])
        let body = isPNG && data.count < 4_000_000 ? data : jpeg
        attachments.append(Attachment(name: name, image: true, data: "data:" + (isPNG && body == data ? "image/png" : "image/jpeg") + ";base64," + body.base64EncodedString(),
                                      size: body.count, thumbnail: img))
    }

    func addFile(_ data: Data, name: String, type: String) {
        if data.count > 25 * 1_048_576 { toast(name + " is over 25 MB", .warning); return }
        if type.hasPrefix("image/") { addImage(data, name: name); return }
        attachments.append(Attachment(name: name, image: false, data: "data:" + (type.isEmpty ? "application/octet-stream" : type) + ";base64," + data.base64EncodedString(), size: data.count))
    }

    /// A long paste becomes a text file ("Pasted text", its line count) so the box and the chat stay short.
    func pasteAsFile(_ text: String) {
        let lines = text.components(separatedBy: "\n").count
        let data = Data(text.utf8)
        attachments.append(Attachment(name: "pasted-text.txt", image: false, data: "data:text/plain;base64," + data.base64EncodedString(),
                                      size: data.count, pastedLines: lines))
    }

    func unpaste(_ a: Attachment) {
        guard a.pastedLines != nil, let comma = a.data.firstIndex(of: ","), let d = Data(base64Encoded: String(a.data[a.data.index(after: comma)...])),
              let text = String(data: d, encoding: .utf8) else { return }
        attachments.removeAll { $0.id == a.id }
        input += text
    }
}

extension String {
    var urlPath: String { addingPercentEncoding(withAllowedCharacters: .urlPathAllowed.subtracting(CharacterSet(charactersIn: "/?#"))) ?? self }
}
