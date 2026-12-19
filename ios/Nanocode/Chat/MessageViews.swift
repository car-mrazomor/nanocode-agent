import SwiftUI

// .msg.user, .msg.ai, .thread/.node, .msg.term/.error/.meta, .msg.typing: the page's chat elements, value for value.

// MARK: - Bubbles

private struct Role: View {
    @Environment(ThemeStore.self) private var theme
    let name: String
    let color: Color
    var logo: IconDef? = nil
    var dot: Color
    var time: Date?
    var showName: Bool
    var showTime: Bool
    var trailing: AnyView? = nil
    var body: some View {
        if showName || showTime {
            HStack(spacing: 6) {
                if showName {
                    if let logo { Icon(def: logo, size: 12, color: color).frame(width: 14, height: 14) }
                    else { Circle().fill(dot).frame(width: 8, height: 8) }
                    Text(name).font(theme.font(16 * 0.95 * theme.bubbles.size / 100 * 0.9, .semibold)).foregroundStyle(color).lineLimit(1)
                }
                if showTime, let time {
                    Text(time, format: .dateTime.hour().minute()).font(theme.rem(0.7)).foregroundStyle(theme.palette.colorMutedAlt.color)
                        .padding(.leading, showName ? 6 : 0)
                }
                trailing
            }
            .padding(.bottom, 6)
        }
    }
}

struct UserBubble: View {
    @Environment(ThemeStore.self) private var theme
    @Environment(ChatModel.self) private var chat
    let msg: UserMsg
    let maxWidth: CGFloat
    @State var editing = false
    @State var draft = ""
    @State var copied = false

    var body: some View {
        let p = theme.palette, b = theme.bubbles.user, m = ChatMetrics(theme: theme)
        VStack(alignment: .trailing, spacing: 0) {
            Role(name: "You", color: p.fg.alpha(0.6).color, dot: p.fg.alpha(0.4).color, time: msg.time, showName: b.name, showTime: b.time)
            if editing {
                EditBox(text: $draft, hint: "replies after this are replaced", action: "Send") {
                    editing = false
                    Task { await chat.editMessage(msg, text: draft) }
                } cancel: { editing = false }
            } else {
                if !msg.text.isEmpty {
                    Text(msg.text).font(msg.isCommand ? theme.font(m.body, mono: true) : m.bodyFont)
                        .foregroundStyle(p.fg.color).lineSpacing(m.body * 0.5).textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading).fixedSize(horizontal: false, vertical: true)
                }
                ForEach(msg.files, id: \.self) { f in
                    Text("📎 " + fileLabel(f)).font(theme.font(m.body * 0.9)).foregroundStyle(p.builtin.color).padding(.top, 4)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                if !msg.images.isEmpty {
                    HStack(spacing: 6) { ForEach(msg.images, id: \.self) { MsgImage(ref: $0) } }.padding(.top, 8)
                }
                if msg.waiting {
                    Text("waiting for the connection · tap to cancel").font(theme.rem(0.7)).foregroundStyle(p.colorWarning.color).padding(.top, 4)
                        .onTapGesture { chat.cancelHeld() }
                }
                if theme.bubbles.copy && !msg.waiting { footer(p) }
            }
        }
        .padding(.vertical, b.pad).padding(.horizontal, b.pad * 1.2)
        .background(b.bg ? p.userBubbleBg.color : .clear,
                    in: UnevenRoundedRectangle(topLeadingRadius: b.radius, bottomLeadingRadius: b.radius, bottomTrailingRadius: 0, topTrailingRadius: b.radius))
        .overlay {
            if b.border {
                UnevenRoundedRectangle(topLeadingRadius: b.radius, bottomLeadingRadius: b.radius, bottomTrailingRadius: 0, topTrailingRadius: b.radius)
                    .strokeBorder(p.bubbleBorder.color)
            }
        }
        .overlay(alignment: .trailing) { if b.bar { Rectangle().fill(p.red.color).frame(width: 3) } }
        .opacity(msg.waiting ? 0.55 : 1)
        .frame(maxWidth: editing ? maxWidth : maxWidth, alignment: .trailing)
        .fixedSize(horizontal: !editing && msg.text.count < 40 && msg.images.isEmpty, vertical: false)
        .frame(maxWidth: .infinity, alignment: .trailing)
        .padding(.trailing, 8).padding(.vertical, 8)
        .contextMenu {
            if !msg.isCommand {
                Button { UIPasteboard.general.string = msg.text } label: { Label("Copy", systemImage: "doc.on.doc") }
                Button { if chat.canChange(msg) { draft = msg.text; editing = true } } label: { Label("Edit", systemImage: "pencil") }
                Button { Task { await chat.resend(msg) } } label: { Label("Resend", systemImage: "arrow.clockwise") }
                Button(role: .destructive) { Task { await chat.deleteMessage(msg) } } label: { Label("Delete", systemImage: "trash") }
            }
        }
    }
}

extension UserBubble {
    /// .msg.user .msg-footer: Edit, Delete, Resend (not on a slash command), Copy, at the right.
    func footer(_ p: Palette) -> some View {
        HStack(spacing: 4) {
            if !msg.isCommand {
                userBtn { Icon("pencil", size: 13, color: p.colorMutedAlt.color) } action: {
                    if chat.canChange(msg) { draft = msg.text; editing = true }
                }
                userBtn { Icon("trash", size: 13, color: p.colorMutedAlt.color) } action: { Task { await chat.deleteMessage(msg) } }
                userBtn { Icon(def: IconData.resend, size: 13, color: p.colorMutedAlt.color).offset(y: 1) } action: { Task { await chat.resend(msg) } }
            }
            userBtn {
                Icon(copied ? "check" : "copy", size: 13, color: (copied ? p.colorSuccess : p.colorMutedAlt).color)
            } action: {
                UIPasteboard.general.string = msg.text
                copied = true
                Task { try? await Task.sleep(nanoseconds: 1_500_000_000); copied = false }
            }
        }
        .frame(maxWidth: .infinity, alignment: .trailing)
        .padding(.top, 6)
    }

    private func userBtn<L: View>(@ViewBuilder _ label: () -> L, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            label().padding(.horizontal, 6).padding(.vertical, 2).opacity(0.7).contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }
}

struct MsgImage: View {
    @Environment(ChatModel.self) private var chat
    @Environment(ThemeStore.self) private var theme
    let ref: ImageRef
    @State private var image: UIImage?
    var body: some View {
        Group {
            if let image { Image(uiImage: image).resizable().scaledToFit() } else { theme.palette.panel.color.frame(width: 80, height: 60) }
        }
        .frame(maxWidth: 200, maxHeight: 150)
        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(theme.palette.bubbleBorder.color))
        .task {
            switch ref {
            case .data(let d):
                if let c = d.firstIndex(of: ","), let data = Data(base64Encoded: String(d[d.index(after: c)...])) { image = UIImage(data: data) }
            case .server(let name):
                if let (data, _) = try? await chat.client.data("/v1/images/" + name.urlPath) { image = UIImage(data: data) }
            }
        }
    }
}

struct AIBubble: View {
    @Environment(ThemeStore.self) private var theme
    @Environment(ChatModel.self) private var chat
    let msg: AIMsg
    let maxWidth: CGFloat
    @State private var draft = ""
    @State private var glow = 0.0
    @State private var copied = false

    var body: some View {
        let p = theme.palette, b = theme.bubbles.ai
        let model = shortModel(msg.model)
        VStack(alignment: .leading, spacing: 0) {
            Role(name: model.isEmpty ? "nanocode" : model, color: p.modelName.color, logo: Icons.provider(for: msg.model),
                 dot: p.fg.alpha(0.3).color, time: msg.time, showName: b.name, showTime: b.time,
                 trailing: msg.variants.count > 1 ? AnyView(variantNav) : nil)
            if msg.editing {
                EditBox(text: $draft, hint: "the model sees your version from the next message on", action: "Save", tall: true) {
                    Task { await chat.editReply(msg, text: draft) }
                } cancel: { msg.editing = false }
            } else {
                MarkdownView(text: msg.shown)
            }
            if let footer = msg.footer, theme.bubbles.footer { footerRow(footer) }
        }
        .padding(.vertical, b.pad).padding(.horizontal, b.pad * 1.2)
        .background(b.bg ? p.aiBubbleBg.color : .clear,
                    in: UnevenRoundedRectangle(topLeadingRadius: b.radius, bottomLeadingRadius: 0, bottomTrailingRadius: b.radius, topTrailingRadius: b.radius))
        .overlay {
            let shape = UnevenRoundedRectangle(topLeadingRadius: b.radius, bottomLeadingRadius: 0, bottomTrailingRadius: b.radius, topTrailingRadius: b.radius)
            ZStack {
                if b.border { shape.strokeBorder(p.bubbleBorder.color) }
                shape.strokeBorder(p.red.alpha(0.6 * glow).color, lineWidth: 1)
            }
        }
        .shadow(color: p.red.alpha(0.35 * glow).color, radius: 10 * glow)
        .overlay(alignment: .leading) { if b.bar { Rectangle().fill(p.red.color).frame(width: 3) } }
        .frame(maxWidth: maxWidth, alignment: .leading)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.leading, 8).padding(.vertical, 8)
        .onChange(of: msg.pulse) { _, _ in
            glow = 1
            withAnimation(.easeOut(duration: 0.7)) { glow = 0 }
        }
        .contextMenu { menuItems }
    }

    private var variantNav: some View {
        let p = theme.palette
        return HStack(spacing: 4) {
            Text("|").foregroundStyle(p.fg.alpha(0.3).color)
            Button("<") { if msg.variant > 0 { msg.variant -= 1 } }.disabled(msg.variant == 0)
            Text("\(msg.variant + 1) / \(msg.variants.count)").foregroundStyle(p.fg.alpha(0.6).color)
            Button(">") { if msg.variant < msg.variants.count - 1 { msg.variant += 1 } }.disabled(msg.variant >= msg.variants.count - 1)
        }
        .font(theme.rem(0.7)).buttonStyle(.plain).foregroundStyle(p.red.color)
    }

    @ViewBuilder private var menuItems: some View {
        Button { copy() } label: { Label("Copy", systemImage: "doc.on.doc") }
        Button { draft = msg.text; msg.editing = true } label: { Label("Edit", systemImage: "pencil") }
        Button { Task { await chat.regenerate(msg) } } label: { Label("Regenerate", systemImage: "arrow.clockwise") }
        Button { Task { await chat.askAbout(ReplyAction.shortenPrompt) } } label: { Label("Shorten", systemImage: "arrow.down.right.and.arrow.up.left") }
        Button { Task { await chat.askAbout(ReplyAction.explainPrompt) } } label: { Label("Explain", systemImage: "questionmark.circle") }
        Button { Task { await chat.forkFrom(msg) } } label: { Label("Fork conversation", systemImage: "arrow.triangle.branch") }
    }

    private func copy() {
        UIPasteboard.general.string = Markdown.plainText(msg.shown)
        copied = true
        Task { try? await Task.sleep(nanoseconds: 1_500_000_000); copied = false }
    }

    /// .msg-footer: the numbers, then the two most used actions and ··· for the rest (replyActions).
    private func footerRow(_ parts: [String]) -> some View {
        let p = theme.palette
        let order = ReplyAction.order()
        let shown = Array(order.prefix(2)), rest = Array(order.dropFirst(2))
        return HStack(spacing: 6) {
            if !parts.isEmpty {
                Text(parts.joined(separator: " · ")).font(theme.rem(0.75)).foregroundStyle(p.colorMutedAlt.color).lineLimit(1)
                Text("|").font(theme.rem(0.75)).foregroundStyle(p.colorMutedAlt.color)
            }
            if theme.bubbles.copy {
                HStack(spacing: 4) {
                    ForEach(shown, id: \.self) { a in actionButton(a) }
                    // ···: the rest, in a menu above it (measured when tapped: the list scrolls)
                    Text("···").font(theme.rem(0.7)).tracking(0.5).foregroundStyle(p.colorMutedAlt.color).fixedSize()
                        .padding(.horizontal, 6).padding(.vertical, 2)
                        .overlay {
                            GeometryReader { g in
                                Color.clear.contentShape(Rectangle()).onTapGesture {
                                    let r = g.frame(in: .global)
                                    chat.popMenu = MenuRequest(items: rest.map { a in
                                        PopItem(label: a.title, danger: a == .delete, icon: a.icon, glyph: a.glyph, resendIcon: a == .regen) { run(a) }
                                    }, point: CGPoint(x: r.minX, y: r.minY), above: true, overflow: true)
                                }
                            }
                        }
                }
            }
        }
        .padding(.top, 6)
        .transition(.opacity.combined(with: .offset(y: 4)))
    }

    private func run(_ a: ReplyAction) {
        ReplyAction.used(a)
        switch a {
        case .copy: copy()
        case .edit: draft = msg.text; msg.editing = true
        case .regen: Task { await chat.regenerate(msg) }
        case .shorten: Task { await chat.askAbout(ReplyAction.shortenPrompt) }
        case .explain: Task { await chat.askAbout(ReplyAction.explainPrompt) }
        case .fork: Task { await chat.forkFrom(msg) }
        case .delete: if let q = chat.question(of: msg) { Task { await chat.deleteMessage(q) } }
        }
    }

    /// .footer-copy-btn (copy: a 13px icon at .7) and .msg-action-btn (1.1rem glyphs, the resend arrows, a 14px trash)
    @ViewBuilder private func actionButton(_ a: ReplyAction) -> some View {
        let p = theme.palette
        Button { run(a) } label: {
            Group {
                if a == .copy { Icon(copied ? "check" : "copy", size: 13, color: (copied ? p.colorSuccess : p.colorMutedAlt).color).opacity(copied ? 1 : 0.7) }
                else if a == .regen { Icon(def: IconData.resend, size: 13, color: p.colorMutedAlt.color).offset(y: 1) }
                else if a == .delete { Icon("trash", size: 14, color: p.colorMutedAlt.color).offset(y: 1) }
                else if let g = a.glyph {
                    Text(g).font(.system(size: a == .shorten ? 20 : 17.6)).foregroundStyle(p.colorMutedAlt.color)
                        .offset(y: a == .shorten ? -2 : a == .explain ? -1 : 0)
                }
            }
            .padding(.horizontal, 6).padding(.vertical, 2).contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }
}

/// The actions under a reply, in the page's order; the ones used most recently come first (RECENT_ACTIONS).
enum ReplyAction: String, CaseIterable {
    case copy, edit, regen, shorten, explain, fork, delete

    static let shortenPrompt = "Rewrite your last response to be shorter and more concise. Keep the key information but cut the fluff."
    static let explainPrompt = "Explain your last response in simpler terms. Use plain language and short sentences."
    private static let key = "nanocode.recentActions"

    var title: String {
        switch self {
        case .copy: "Copy message"
        case .edit: "Edit"
        case .regen: "Regenerate from here"
        case .shorten: "Rewrite shorter"
        case .explain: "Explain simpler"
        case .fork: "Fork conversation"
        case .delete: "Delete message"
        }
    }
    var icon: String? { self == .copy ? "copy" : self == .delete ? "trash" : nil }
    var glyph: String? {
        switch self {
        case .edit: "\u{270E}"
        case .shorten: "\u{2702}"
        case .explain: "?"
        case .fork: "\u{2ADD}"
        default: nil
        }
    }

    static func order() -> [ReplyAction] {
        let recent = (UserDefaults.standard.stringArray(forKey: key) ?? []).compactMap(ReplyAction.init(rawValue:))
        let order = recent.isEmpty ? [.copy, .delete, .fork] : recent
        let all = ReplyAction.allCases
        return all.sorted { a, b in
            let ai = order.firstIndex(of: a), bi = order.firstIndex(of: b)
            switch (ai, bi) {
            case let (x?, y?): return x < y
            case (_?, nil): return true
            case (nil, _?): return false
            default: return all.firstIndex(of: a)! < all.firstIndex(of: b)!
            }
        }
    }

    static func used(_ a: ReplyAction) {
        let now = order().filter { $0 != a }
        UserDefaults.standard.set(Array(([a] + now).prefix(7)).map(\.rawValue), forKey: key)
    }
}

/// .edit-box: a textarea in the bubble with Cancel and Send/Save.
struct EditBox: View {
    @Environment(ThemeStore.self) private var theme
    @Binding var text: String
    let hint: String
    let action: String
    var tall = false
    let done: () -> Void
    let cancel: () -> Void
    @FocusState private var focused: Bool
    var body: some View {
        let p = theme.palette
        VStack(alignment: .leading, spacing: 6) {
            TextField("", text: $text, axis: .vertical)
                .font(theme.font(13)).foregroundStyle(p.fg.color)
                .lineLimit(tall ? 6 : 2, reservesSpace: true)
                .padding(8)
                .box(p.bg.color, border: p.red.alpha(0.5).color, radius: 8)
                .focused($focused)
            HStack(spacing: 8) {
                Text(hint).font(theme.font(11)).foregroundStyle(p.fg.alpha(0.45).color).lineLimit(2)
                Spacer(minLength: 0)
                Button("Cancel", action: cancel).buttonStyle(PageButtonStyle(radius: 6, height: 26, fontSize: 12))
                Button(action, action: done).buttonStyle(PageButtonStyle(radius: 6, height: 26, fontSize: 12, primary: true))
            }
        }
        .frame(minWidth: 240)
        .onAppear { focused = true }
    }
}

// MARK: - Terminal lines

struct TermView: View {
    @Environment(ThemeStore.self) private var theme
    let term: TermMsg
    var body: some View {
        let p = theme.palette, size: CGFloat = 16 * 0.85
        VStack(alignment: .leading, spacing: 2) {
            if !term.text.isEmpty {
                Text(ANSI.attributed(term.text, p, font: theme.font(size, mono: true), boldFont: theme.font(size, .bold, mono: true)))
                    .lineSpacing(size * 0.5).textSelection(.enabled)
            }
            if let e = term.error { Text("⏺ " + e).font(theme.font(size, mono: true)).foregroundStyle(p.error.color) }
        }
        .barLine(p.border)
    }
}

struct LineView: View {
    @Environment(ThemeStore.self) private var theme
    @Environment(ChatModel.self) private var chat
    let text: String
    var error = false
    var retry = false
    var body: some View {
        let p = theme.palette
        HStack(spacing: 8) {
            Text(text).font(theme.font(error ? 16 * 0.85 : 12)).foregroundStyle(error ? p.error.color : p.colorMutedAlt.color)
            if retry {
                Button { Task { await chat.retryLast() } } label: {
                    HStack(spacing: 4) { Icon(def: IconData.resend, size: 12, color: p.fg.color); Text("Retry") }
                }
                .buttonStyle(PageButtonStyle(radius: 6, height: 24, fontSize: 12))
            }
        }
        .barLine(error ? p.error : p.border)
    }
}

extension View {
    /// .msg.term/.error/.meta: no bubble, a 2px bar on the left.
    func barLine(_ color: RGB) -> some View {
        self.padding(.vertical, 6).padding(.horizontal, 12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .overlay(alignment: .leading) { Rectangle().fill(color.color).frame(width: 2) }
            .padding(.vertical, 4).padding(.leading, 8)
    }
}

struct SentView: View {
    @Environment(ThemeStore.self) private var theme
    @Environment(ChatModel.self) private var chat
    let sent: SentMsg
    @State private var image: UIImage?
    @State private var shareURL: URL?
    var body: some View {
        let p = theme.palette
        Group {
            if !sent.done {
                Text("📎 sending " + sent.sending + "…").font(theme.font(12)).foregroundStyle(p.colorMutedAlt.color)
            } else if let e = sent.error {
                Text("⏺ " + e).font(theme.font(12)).foregroundStyle(p.error.color)
            } else if sent.mime.hasPrefix("image/") {
                VStack(alignment: .leading, spacing: 4) {
                    if let image { Image(uiImage: image).resizable().scaledToFit().frame(maxWidth: 320, maxHeight: 320).clipShape(RoundedRectangle(cornerRadius: 8)) }
                    if !sent.caption.isEmpty { Text(sent.caption).font(theme.font(12)).foregroundStyle(p.fg.alpha(0.7).color) }
                }
                .task { if let (d, _) = try? await chat.client.data("/v1/files/" + sent.fileID) { image = UIImage(data: d) } }
            } else {
                HStack(spacing: 10) {
                    Icon("download", size: 18, color: p.red.color)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(sent.name).font(theme.font(13, .semibold)).foregroundStyle(p.fg.color)
                        Text(sent.size + " · " + sent.mime).font(theme.font(11)).foregroundStyle(p.fg.alpha(0.5).color)
                    }
                    Spacer(minLength: 0)
                    Button("Download") { Task { await download() } }.buttonStyle(PageButtonStyle(radius: 6, height: 28, fontSize: 12))
                }
                .padding(10).box(p.panel.color, border: p.border.color, radius: 8).frame(maxWidth: 360)
            }
        }
        .padding(.leading, 16).padding(.vertical, 6)
        .frame(maxWidth: .infinity, alignment: .leading)
        .sheet(item: Binding(get: { shareURL.map(ShareItem.init) }, set: { shareURL = $0?.url })) { ShareSheet(items: [$0.url]) }
    }
    private func download() async {
        guard let (d, _) = try? await chat.client.data("/v1/files/" + sent.fileID) else { chat.toast("Can't get the file", .error); return }
        let url = FileManager.default.temporaryDirectory.appending(path: sent.name)
        try? d.write(to: url)
        shareURL = url
    }
}

struct TypingView: View {
    @Environment(ThemeStore.self) private var theme
    let label: String
    let since: Date?
    static let wave = ["▁▂▃", "▂▃▄", "▃▄▅", "▄▅▆", "▅▆▅", "▆▅▄", "▅▄▃", "▄▃▂", "▃▂▁"]

    static func waitLabel(_ s: Double) -> String {
        let t = String(format: "%.1fs", s)
        if s >= 120 { return "Still waiting for first token · " + t }
        if s >= 60 { return "Model pre-filling context · " + t }
        if s >= 20 { return "Waiting for first token · " + t }
        return "Processing request · " + t
    }

    var body: some View {
        let p = theme.palette, b = theme.bubbles.ai
        TimelineView(.periodic(from: .now, by: 0.1)) { ctx in
            let t = ctx.date.timeIntervalSinceReferenceDate
            let frame = Int(t / 0.12) % Self.wave.count
            let dots = [".", "..", "..."][Int(t / 0.4) % 3]
            let text = since.map { Self.waitLabel(ctx.date.timeIntervalSince($0)) } ?? label
            HStack(spacing: 8) {
                Text(Self.wave[frame]).font(.system(size: 12, design: .monospaced)).tracking(0.5).foregroundStyle(p.red.color)
                Text(text + dots).font(theme.font(16 * 0.95 * 0.9)).foregroundStyle(p.fg.alpha(0.7).color).lineLimit(1)
                    .frame(minWidth: 0, alignment: .leading)
            }
        }
        .padding(.vertical, b.pad * 0.8).padding(.horizontal, 14)
        .background(p.aiBubbleBg.color, in: RoundedRectangle(cornerRadius: b.radius, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: b.radius, style: .continuous).strokeBorder(p.bubbleBorder.color))
        .padding(.leading, 8).padding(.vertical, 8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .transition(.opacity.combined(with: .offset(y: 6)))
    }
}

// MARK: - Tool timeline

private let toolIcons = ["read": "file", "write": "file", "edit": "pencil", "bash": "term", "glob": "search", "grep": "search", "web_search": "globe",
                         "web_fetch": "link", "send_file": "paperclip", "task": "bot", "lsp": "cpu", "browser": "globe"]
private let argBlocks: Set<String> = ["command", "content", "task", "text", "body", "instructions", "fact", "prompt", "caption", "js"]
private let argLabels = ["command": "Command", "content": "Content", "task": "Task", "text": "Text", "body": "Message", "instructions": "Instructions",
                         "fact": "Remember", "prompt": "Prompt", "caption": "Caption", "query": "Search for", "js": "JavaScript", "path": "File",
                         "pattern": "Pattern", "url": "URL", "urls": "URLs", "include": "Only in", "ignore_case": "Ignore case", "timeout": "Timeout",
                         "offset": "From line", "limit": "Limit", "to": "To", "subject": "Subject", "cc": "Cc", "description": "Description",
                         "scope": "Scope", "all": "Every occurrence", "engine": "Engine", "folder": "Folder", "name": "Name", "ref": "Element",
                         "direction": "Direction", "pages": "Pages", "schedule": "Schedule", "id": "Id", "new": "New"]
private func argLabel(_ k: String) -> String { argLabels[k] ?? k.replacingOccurrences(of: "_", with: " ") }

/// .thread: a line in red 18% down the left, a dot per tool call; a spark runs along it while a tool works.
struct ThreadView: View {
    @Environment(ThemeStore.self) private var theme
    let thread: ToolThread
    let maxWidth: CGFloat
    var hasTop = false
    var hasBottom = false
    var body: some View {
        let p = theme.palette
        VStack(alignment: .leading, spacing: 2) {
            ForEach(thread.nodes) { NodeView(node: $0) }
        }
        // phone: .thread { margin-left: 16px; padding: 4px 0 4px 18px; max-width: min(92%, --b-max - 16px) }
        .padding(.vertical, 4).padding(.leading, 18)
        .frame(maxWidth: max(0, maxWidth - 16), alignment: .leading)
        .background(alignment: .topLeading) {
            GeometryReader { g in
                ThreadLine(height: g.size.height, hasTop: hasTop, hasBottom: hasBottom, streaming: thread.streaming, color: p.red)
            }
        }
        .padding(.leading, 16).padding(.vertical, 2)
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// .thread::before (the 2px line at left 5px, 14px in from each end, or reaching the message above (-6.5px) and
/// below (-5px)) and .thread::after (the synapse: a 4px glowing dot running down it while a tool works).
struct ThreadLine: View {
    let height: CGFloat
    let hasTop: Bool
    let hasBottom: Bool
    let streaming: Bool
    let color: RGB

    var body: some View {
        let top: CGFloat = hasTop ? -6.5 : 14
        let bottom: CGFloat = hasBottom ? height + 5 : height - 14
        ZStack(alignment: .topLeading) {
            RoundedRectangle(cornerRadius: 1).fill(color.alpha(0.18).color)
                .frame(width: 2, height: max(0, bottom - top))
                .offset(x: 5, y: top)
            if streaming {
                TimelineView(.animation) { ctx in
                    let t = ctx.date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: 0.8) / 0.8
                    let (y, o) = synapse(t)
                    Circle().fill(color.color).frame(width: 4, height: 4)
                        .shadow(color: color.alpha(0.5).color, radius: 2)
                        .offset(x: 4, y: y)
                        .opacity(o)
                }
            }
        }
        .frame(width: 10, height: height, alignment: .topLeading)
    }

    /// synapse-travel / -capped / -short: where the dot's top is and how visible it is, t in 0...1; every
    /// keyframe step eases in and out (the CSS animation's ease-in-out).
    private func synapse(_ t: Double) -> (CGFloat, Double) {
        func ease(_ x: Double) -> Double { x < 0.5 ? 2 * x * x : 1 - pow(-2 * x + 2, 2) / 2 }
        func seg(_ t: Double, _ a: Double, _ b: Double, _ va: Double, _ vb: Double) -> Double { va + (vb - va) * ease((t - a) / (b - a)) }
        let start: Double = hasTop ? 0 : 14
        let h = Double(height)
        if hasBottom {                                   // travel: all the way down
            let y = seg(t, 0, 1, start, h)
            let o = t < 0.05 ? seg(t, 0, 0.05, 0, 0.5) : t < 0.85 ? seg(t, 0.05, 0.85, 0.5, 0.35) : seg(t, 0.85, 1, 0.35, 0)
            return (CGFloat(y), o)
        }
        let end = h - 20                                 // capped: stops at the last tool
        let y = t < 0.7 ? seg(t, 0, 0.7, start, end) : end
        let o = t < 0.05 ? seg(t, 0, 0.05, 0, 0.5) : t < 0.7 ? seg(t, 0.05, 0.7, 0.5, 0.35) : seg(t, 0.7, 1, 0.35, 0)
        return (CGFloat(y), o)
    }
}

/// .node-dot: 8px, the theme's red inside a 2px ring of the page's background; while the tool runs a halo breathes
/// around it (thread-pulse, 1.5s); a failed or stopped tool's is the error color.
struct NodeDot: View {
    let state: ToolNode.State
    let p: Palette
    var body: some View {
        let failed = state == .error || state == .stopped
        ZStack {
            if state == .running {
                TimelineView(.animation) { ctx in
                    let t = ctx.date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: 1.5) / 1.5
                    let k = 0.5 - 0.5 * cos(2 * .pi * t)     // 0 → 1 → 0
                    Circle().fill(p.red.alpha(0.2 - 0.1 * k).color).frame(width: 8 + 2 * (2 + 3 * k), height: 8 + 2 * (2 + 3 * k))
                }
            }
            Circle().fill(p.bg.color).frame(width: 8, height: 8)
            Circle().fill((failed ? p.colorError : p.red).color).frame(width: 4, height: 4)
        }
        .frame(width: 8, height: 8)
        .animation(.easeOut(duration: 0.2), value: failed)
    }
}

struct NodeView: View {
    @Environment(ThemeStore.self) private var theme
    @Bindable var node: ToolNode

    var body: some View {
        let p = theme.palette
        let isErr = node.state == .error || node.state == .stopped
        let accent = isErr ? p.colorError : p.red
        VStack(alignment: .leading, spacing: 0) {
            Button { withAnimation(.easeOut(duration: 0.2)) { node.open.toggle() } } label: { head(p, accent) }
                .buttonStyle(.plain)
                // .node-dot { left: -16px; top: 10px } (the node's 5px padding is outside this row)
                .overlay(alignment: .topLeading) { NodeDot(state: node.state, p: p).offset(x: -16, y: 5) }
            if node.open {
                content(p).padding(.top, 4).padding(.bottom, 2).transition(.opacity.combined(with: .offset(y: -4)))
            }
        }
        .padding(.vertical, 5)
    }

    private var preview: String {
        guard let a = node.args as? JSON else { return "" }
        let v = a["path"] ?? a["command"] ?? a["pattern"] ?? a["query"] ?? a["url"] ?? a["name"] ?? ""
        return String(String(describing: v).split(separator: "\n", omittingEmptySubsequences: false).first ?? "").prefix(140).description
    }

    private func head(_ p: Palette, _ accent: RGB) -> some View {
        let fs: CGFloat = 16 * 0.85
        return HStack(spacing: 8) {
            ZStack {
                if node.state == .running { Ring(color: p.red.color).frame(width: 10, height: 10) }
                else { Icon("check", size: 10, color: accent.color, strokeWidth: 2.5) }
            }
            .frame(width: 12)
            Icon(toolIcons[node.name] ?? "tools", size: 12, color: p.fg.alpha(0.64).color).opacity(0.85).frame(width: 14)
            Text(node.name.uppercased()).font(theme.font(fs * 0.9, .semibold)).tracking(0.3).foregroundStyle(accent.color).lineLimit(1).fixedSize()
            Text(preview).font(theme.font(fs)).foregroundStyle(p.fg.alpha(0.5).color).lineLimit(1).truncationMode(.tail)
                .layoutPriority(-1)
            Text(node.state == .running ? "running" : node.state == .done ? "done" : node.state == .error ? "failed" : "stopped")
                .font(theme.font(fs * 0.85)).foregroundStyle(p.fg.alpha(0.7 * 0.5).color).fixedSize()
            if node.state == .running {
                TimelineView(.periodic(from: .now, by: 1)) { ctx in
                    let s = max(0, Int(ctx.date.timeIntervalSince(node.started)))
                    Text(s < 60 ? String(format: "0:%02d", s) : "\(s / 60):" + String(format: "%02d", s % 60))
                        .font(.system(size: 11, weight: .semibold).monospacedDigit()).foregroundStyle(p.red.color)
                        .padding(.leading, 4).padding(.trailing, 6)
                }
            }
            Triangle().fill(p.fg.alpha(0.7).color).frame(width: 6, height: 8).rotationEffect(.degrees(node.open ? 90 : 0)).opacity(0.4)
                .frame(width: 12, height: 12)
            Spacer(minLength: 0)
        }
        .padding(.vertical, 2)
        .contentShape(Rectangle())
    }

    @ViewBuilder private func content(_ p: Palette) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            if let diff = diffBox(p) { diff } else { argsView(p) }
            if let out = node.output { OutputBox(output: out, error: node.state == .error) }
        }
    }

    // diffBox: an edit as its change, a write as its lines.
    private func diffBox(_ p: Palette) -> AnyView? {
        guard let a = node.args as? JSON, let path = a.str("path") else { return nil }
        var lines: [(Diff.Kind, String)]
        if node.name == "edit", let old = a.str("old") { lines = Diff.lines(old, a.str("new") ?? "") }
        else if node.name == "write", let c = a.str("content") {
            lines = c.replacingOccurrences(of: #"\n$"#, with: "", options: .regularExpression).components(separatedBy: "\n").map { (.add, $0) }
        } else { return nil }
        let added = lines.filter { $0.0 == .add }.count, removed = lines.filter { $0.0 == .del }.count
        return AnyView(DiffBox(path: path, write: node.name == "write", every: a.bool("all"), added: added, removed: removed, lines: lines))
    }

    private func argsView(_ p: Palette) -> some View {
        let fs: CGFloat = 16 * 0.78
        var rows: [(String, String)] = [], blocks: [(String, String, String?)] = []
        if let a = node.args as? JSON {
            for k in a.keys.sorted(by: { orderKey($0) < orderKey($1) }) {
                let v = a[k]!
                if k == "old" { blocks.append(("Change", "", "diff")); continue }
                if k == "new" { continue }
                if let s = v as? String {
                    let lang = k == "command" ? "sh" : k == "content" ? Highlight.langOf(path: a.str("path")) : k == "js" ? "js" : nil
                    if argBlocks.contains(k) || s.contains("\n") || s.count > 100 { blocks.append((argLabel(k), s, lang)) } else { rows.append((k, s)) }
                } else if let arr = v as? [Any], arr.allSatisfy({ !($0 is [String: Any]) && !($0 is [Any]) }) {
                    blocks.append((argLabel(k), arr.map { "\($0)" }.joined(separator: "\n"), nil))
                } else if v is [String: Any] || v is [Any] {
                    let d = (try? JSONSerialization.data(withJSONObject: v, options: [.prettyPrinted, .sortedKeys])).flatMap { String(data: $0, encoding: .utf8) } ?? ""
                    blocks.append((argLabel(k), d, "json"))
                } else if let b = v as? Bool, CFGetTypeID(v as CFTypeRef) == CFBooleanGetTypeID() { rows.append((k, b ? "yes" : "no")) }
                else if v is NSNull { rows.append((k, "null")) }
                else { rows.append((k, "\(v)")) }
            }
            if a["new"] != nil && a["old"] == nil { blocks.append(("New", a.str("new") ?? "", Highlight.langOf(path: a.str("path")))) }
        } else if let s = node.args { blocks.append(("Input", "\(s)", nil)) }
        let a = node.args as? JSON
        return VStack(alignment: .leading, spacing: 6) {
            if !rows.isEmpty {
                VStack(alignment: .leading, spacing: 0) {
                    ForEach(rows, id: \.0) { k, v in
                        HStack(alignment: .firstTextBaseline, spacing: 12) {
                            Text(argLabel(k)).foregroundStyle(p.fg.alpha(0.55).color).frame(minWidth: fs * 4.2, alignment: .leading).fixedSize()
                            Text(v).foregroundStyle(p.fg.color).textSelection(.enabled)
                        }
                        .font(theme.font(fs)).padding(.vertical, 3)
                    }
                }
                .padding(.vertical, 4).padding(.horizontal, 12).frame(maxWidth: .infinity, alignment: .leading)
                .box(p.fg.alpha(0.05).color, border: p.border.color, radius: 6)
            }
            ForEach(Array(blocks.enumerated()), id: \.offset) { _, b in
                VStack(alignment: .leading, spacing: 4) {
                    Text(b.0.uppercased()).font(theme.font(fs, .semibold)).tracking(0.3).foregroundStyle(p.red.color)
                    if b.2 == "diff" {
                        VStack(alignment: .leading, spacing: 0) {
                            ForEach(Array(Diff.lines(a?.str("old"), a?.str("new")).enumerated()), id: \.offset) { _, l in DiffRow(kind: l.0, text: l.1, fs: fs, signs: true) }
                        }
                        .padding(.vertical, 4).background(p.hlBg.color, in: RoundedRectangle(cornerRadius: 4))
                    } else {
                        Text(Highlight.attributed(b.1, lang: b.2, p, font: theme.font(fs, mono: true)))
                            .lineSpacing(fs * 0.5).textSelection(.enabled)
                    }
                }
                .padding(.vertical, 8).padding(.horizontal, 12).frame(maxWidth: .infinity, alignment: .leading)
                .box(p.fg.alpha(0.05).color, border: p.border.color, radius: 6)
            }
        }
    }

    private func orderKey(_ k: String) -> Int {
        // the server's order is lost in a dictionary: the usual ones first
        ["path": 0, "command": 1, "pattern": 2, "query": 3, "url": 4, "old": 5, "new": 6, "content": 7][k] ?? 10
    }
}

struct DiffRow: View {
    @Environment(ThemeStore.self) private var theme
    let kind: Diff.Kind
    let text: String
    let fs: CGFloat
    var signs = false
    var body: some View {
        let p = theme.palette
        let sign = !signs ? "" : kind == .del ? "− " : kind == .add ? "+ " : kind == .same ? "  " : ""
        Text(kind == .dots ? "…" : sign + (text.isEmpty ? " " : text))
            .font(theme.font(fs, mono: true))
            .foregroundStyle(kind == .del && signs ? p.colorError.mix(p.fg, 0.65).color : kind == .add && signs ? p.colorSuccess.mix(p.fg, 0.65).color
                             : kind == .dots ? (signs ? p.faint.color : p.red.alpha(0.85).color) : p.fg.alpha(kind == .same && !signs ? 0.8 : 1).color)
            .frame(maxWidth: signs ? .infinity : nil, alignment: kind == .dots && signs ? .center : .leading)
            .padding(.horizontal, signs ? 10 : 0)
            .background(kind == .del ? (signs ? p.colorError.alpha(0.14) : RGB(hex: "#e74c3c").alpha(0.22)).color
                        : kind == .add ? (signs ? p.colorSuccess.alpha(0.13) : RGB(hex: "#2ecc71").alpha(0.22)).color : .clear)
    }
}

/// .node-output.node-diff: the file, +n −m, and the lines (open by default).
struct DiffBox: View {
    @Environment(ThemeStore.self) private var theme
    let path: String
    let write: Bool
    let every: Bool
    let added: Int
    let removed: Int
    let lines: [(Diff.Kind, String)]
    @State private var open = true
    var body: some View {
        let p = theme.palette, fs: CGFloat = 16 * 0.78
        VStack(alignment: .leading, spacing: 0) {
            Button { withAnimation(.easeOut(duration: 0.2)) { open.toggle() } } label: {
                HStack(spacing: 8) {
                    Text(path).font(theme.font(fs, .semibold, mono: true)).foregroundStyle(p.fg.color).lineLimit(1).truncationMode(.head)
                    Spacer(minLength: 0)
                    HStack(spacing: 6) {
                        if write { Text("write").foregroundStyle(p.red.alpha(0.85).color) }
                        if added > 0 { Text("+\(added)").foregroundStyle(p.colorSuccess.color) }
                        if removed > 0 { Text("−\(removed)").foregroundStyle(p.colorError.color) }
                        if every { Text("every occurrence").foregroundStyle(p.red.alpha(0.85).color) }
                    }
                    .font(theme.font(fs, .semibold, mono: true)).fixedSize()
                }
                .padding(.vertical, 6).padding(.horizontal, 10)
                .background(p.fg.alpha(0.07).color)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            if open {
                Rectangle().fill(p.fg.alpha(0.12).color).frame(height: 1)
                ScrollView([.horizontal, .vertical], showsIndicators: false) {
                    VStack(alignment: .leading, spacing: 0) {
                        ForEach(Array(lines.enumerated()), id: \.offset) { _, l in DiffRow(kind: l.0, text: l.1, fs: 16 * 0.82) }
                    }
                    .padding(.vertical, 8).padding(.horizontal, 10)
                }
                .frame(maxHeight: 420).fixedSize(horizontal: false, vertical: true)
            }
        }
        .background(p.fg.alpha(0.04).color)
        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(p.fg.alpha(0.18).color))
        .padding(.top, 8).padding(.bottom, 12)
    }
}

/// .node-output: "Output" summary in red on red 10%, then the text on --hl-bg (closed until tapped).
struct OutputBox: View {
    @Environment(ThemeStore.self) private var theme
    let output: String
    let error: Bool
    @State private var open = false
    var body: some View {
        let p = theme.palette, c = error ? p.colorError : p.red, fs: CGFloat = 16 * 0.78
        VStack(alignment: .leading, spacing: 0) {
            Button { withAnimation(.easeOut(duration: 0.2)) { open.toggle() } } label: {
                HStack {
                    Text("Output").font(theme.font(fs, .medium)).foregroundStyle(c.color)
                    Spacer()
                    Triangle().fill(c.color).frame(width: 5, height: 7).rotationEffect(.degrees(open ? 90 : 0)).opacity(0.6)
                }
                .padding(.vertical, 6).padding(.horizontal, 10).background(c.alpha(0.1).color).contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            if open {
                ScrollView {
                    Text(output.isEmpty ? " " : output).font(theme.font(fs, mono: true)).foregroundStyle(p.hlFg.color).lineSpacing(fs * 0.5)
                        .frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 10).padding(.horizontal, 14).textSelection(.enabled)
                }
                .frame(maxHeight: 320).fixedSize(horizontal: false, vertical: true)
                .background(p.hlBg.color).opacity(0.85)
            }
        }
        .background(c.alpha(0.05).color)
        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(c.alpha(error ? 0.35 : 0.2).color))
        .padding(.top, 8).padding(.bottom, 12)
    }
}

struct Triangle: Shape {
    func path(in r: CGRect) -> Path { Path { p in p.move(to: CGPoint(x: r.minX, y: r.minY)); p.addLine(to: CGPoint(x: r.maxX, y: r.midY)); p.addLine(to: CGPoint(x: r.minX, y: r.maxY)); p.closeSubpath() } }
}

/// .ring: a spinning arc, the running tool's mark.
/// .ring: 10px, a 2px border at 30% with its top quarter in full color, spinning once a second.
struct Ring: View {
    let color: Color
    var body: some View {
        TimelineView(.animation) { ctx in
            let turn = ctx.date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: 1)
            ZStack {
                Circle().inset(by: 1).stroke(color.opacity(0.3), lineWidth: 2)
                Circle().inset(by: 1).trim(from: 0.625, to: 0.875).stroke(color, lineWidth: 2)
            }
            .rotationEffect(.degrees(turn * 360))
        }
    }
}
