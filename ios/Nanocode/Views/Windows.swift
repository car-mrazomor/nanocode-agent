import SwiftUI

/// .modal-wrap + .theme-win: a window over the chat (backdrop rgba(0,0,0,.45)), var(--bg), 1px border, radius 10,
/// a head with the title in red and ×, tabs where there are some.
struct WindowHost: View {
    @Environment(ThemeStore.self) private var theme
    let window: AppWindow
    let close: () -> Void
    @State private var shown = false

    var body: some View {
        let p = theme.palette
        ZStack(alignment: .top) {
            Color.black.opacity(0.45).ignoresSafeArea().onTapGesture(perform: close)
            VStack(alignment: .leading, spacing: 0) {
                HStack {
                    HStack(spacing: 6) {
                        Icon(icon, size: 14, color: p.red.color)
                        Text(title).font(theme.font(14, .semibold)).foregroundStyle(p.red.color)
                    }
                    Spacer()
                    Button(action: close) { Icon("x", size: 14, color: p.fg.alpha(0.58).color).frame(width: 28, height: 28) }
                        .buttonStyle(HoverTint(radius: 6))
                }
                .padding(.horizontal, 2).padding(.bottom, 6)
                content
            }
            .padding(10)
            .frame(maxWidth: 760)
            .background { PanelBackground(fill: p.bg, radius: 10) }
            .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(p.border.color))
            .shadow(color: .black.opacity(0.45), radius: 16, y: 8)
            .padding(.horizontal, 10).padding(.top, 12).padding(.bottom, 10)
            .scaleEffect(shown ? 1 : 0.97).opacity(shown ? 1 : 0)
        }
        .onAppear { withAnimation(.easeOut(duration: 0.22)) { shown = true } }
    }

    private var title: String {
        switch window {
        case .tool(let id): return Sidebar.allPanels.first { $0.id == id }?.label ?? id
        case .theme: return "Theme"
        case .search: return "Search"
        case .context: return "Context"
        case .servers: return "Servers"
        }
    }
    private var icon: String {
        switch window {
        case .tool(let id): return Sidebar.allPanels.first { $0.id == id }?.icon ?? "tools"
        case .theme: return "palette"
        case .search: return "search"
        case .context: return "chart"
        case .servers: return "globe"
        }
    }

    @ViewBuilder private var content: some View {
        switch window {
        case .tool("settings"): SettingsPage()
        case .tool(let id): ToolPage(id: id)
        case .theme: ThemeWindow()
        case .search: SearchPage(close: close)
        case .context: ContextPage()
        case .servers: EmptyView()
        }
    }
}

// MARK: - Tool pages

struct PanelDef {
    var cmd: String?
    var desc: String
    var forms: [(placeholder: String, button: String, run: (String) -> String)] = []
    var buttons: [(label: String, cmd: String)] = []
    var extra: String? = nil

    static let all: [String: PanelDef] = [
        "memory": PanelDef(cmd: "/memory", desc: "What nanocode remembers about you and this project.",
                           forms: [("Remember something… (e.g. use pnpm, not npm)", "Remember", { "# " + $0 })]),
        "skills": PanelDef(cmd: "/skills", desc: "Instructions the model loads when a task needs them. Run one with `/<name>` in the chat.",
                           forms: [("Search the skills hub…", "Search hub", { "/skills hub " + $0 }), ("Install: name or owner/repo", "Install", { "/skills install " + $0 })]),
        "agents": PanelDef(cmd: "/agents", desc: "Custom agents: mention one in a message, like `@reviewer check this`.",
                           forms: [("New agent's name", "Create", { "/agents new " + $0 })]),
        "commands": PanelDef(cmd: "/commands", desc: "Your slash commands from `.nanocode/commands/*.md`, plus every built-in one below.", extra: "/help"),
        "tasks": PanelDef(cmd: "/cron list", desc: "Prompts that run on a schedule (they run while the gateway or the app is running).",
                          forms: [("every day at 9:00 | summarize yesterday's commits", "Schedule", { "/cron add " + $0 }),
                                  ("pause|resume|remove|run <id>", "Run", { "/cron " + $0 })]),
        "checkpoints": PanelDef(cmd: "/rollback", desc: "Every turn's file changes, kept apart from your git repo.",
                                forms: [("Turn number to go back to", "Restore", { "/rollback " + $0 })],
                                buttons: [("Undo last turn", "/undo"), ("Redo", "/redo")]),
        "stats": PanelDef(cmd: "/stats", desc: "Usage across your saved chats.",
                          buttons: [("This project", "/stats"), ("All projects", "/stats all"), ("This chat", "/cost")]),
        "mcp": PanelDef(cmd: "/mcp", desc: "MCP servers: tools from other programs and services.",
                        forms: [("add <name> <command or URL> · on|off <tool>", "Run", { "/mcp " + $0 })], buttons: [("Tools", "/mcp tools")]),
        "permissions": PanelDef(cmd: "/permissions", desc: "Allow, ask or deny per command or path pattern.",
                                forms: [("allow|ask|deny <tool> \"pattern\"", "Add rule", { "/permissions " + $0 })]),
        "env": PanelDef(cmd: "/env", desc: "Where commands run: here, in Docker, over SSH, in Apptainer.",
                        forms: [("local · docker <image> · ssh <host> [dir]", "Switch", { "/env " + $0 })]),
        "hooks": PanelDef(cmd: "/hooks", desc: "Shell commands that run before and after tools (\"hooks\" in the config)."),
        "plugins": PanelDef(cmd: "/plugins", desc: "Python plugins that add commands and tools.", buttons: [("Trust this project's plugins", "/plugins trust")]),
        "help": PanelDef(cmd: "/help", desc: "Every command. In the box: `/` for commands; the Build/Plan switch is next to Send."),
    ]
}

/// openPanel(id): the description, the buttons and forms, then the command's output (.term) on --hl-bg.
struct ToolPage: View {
    @Environment(ThemeStore.self) private var theme
    @Environment(ChatModel.self) private var chat
    let id: String
    @State private var out = TermMsg(text: "")
    @State private var more: TermMsg? = nil
    @State private var running = false
    @State private var fields: [String] = ["", "", ""]

    var body: some View {
        let p = theme.palette
        let def = PanelDef.all[id] ?? PanelDef(desc: "")
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                CardText(def.desc).font(theme.font(16 * 0.85)).padding(.bottom, -4)
                if !def.buttons.isEmpty || !def.forms.isEmpty {
                    VStack(alignment: .leading, spacing: 8) {
                        if !def.buttons.isEmpty {
                            FlowRow(spacing: 8) {
                                ForEach(def.buttons, id: \.label) { b in
                                    Button(b.label) { run(b.cmd) }.buttonStyle(PageButtonStyle(radius: 6, height: 30, fontSize: 13))
                                }
                            }
                        }
                        ForEach(Array(def.forms.enumerated()), id: \.offset) { i, f in
                            HStack(spacing: 6) {
                                TextField("", text: $fields[i], prompt: Text(f.placeholder).foregroundStyle(p.faint.color))
                                    .font(theme.font(13)).foregroundStyle(p.fg.color)
                                    .textInputAutocapitalization(.never).autocorrectionDisabled()
                                    .padding(.vertical, 6).padding(.horizontal, 10)
                                    .box(p.bg.color, border: p.border.color, radius: 6)
                                    .onSubmit { submit(i, f.run) }
                                Button(f.button) { submit(i, f.run) }.buttonStyle(PageButtonStyle(radius: 6, height: 30, fontSize: 13))
                            }
                        }
                    }
                    .padding(.bottom, 14)
                }
                termBlock(out)
                if let more { termBlock(more).padding(.top, 12) }
            }
            .padding(.horizontal, 4).padding(.bottom, 6).padding(.top, 2)
        }
        .scrollDismissesKeyboard(.interactively)
        .task {
            if let cmd = def.cmd {
                await show(cmd)
                if let extra = def.extra { let m = TermMsg(text: ""); more = m; await chat.command(extra, panel: m) }
            }
        }
    }

    private func termBlock(_ t: TermMsg) -> some View {
        let p = theme.palette, fs: CGFloat = 16 * 0.85
        return Group {
            if t.text.isEmpty && t.error == nil {
                TimelineView(.periodic(from: .now, by: 0.4)) { ctx in
                    Text(["…", ".", ".."][Int(ctx.date.timeIntervalSinceReferenceDate / 0.4) % 3]).foregroundStyle(p.colorMutedAlt.color)
                }
                .font(theme.font(fs))
            } else {
                VStack(alignment: .leading, spacing: 2) {
                    Text(ANSI.attributed(t.text, p, font: theme.font(fs, mono: true), boldFont: theme.font(fs, .bold, mono: true)))
                        .lineSpacing(fs * 0.5).textSelection(.enabled)
                    if let e = t.error { Text("⏺ " + e).font(theme.font(fs, mono: true)).foregroundStyle(p.error.color) }
                }
            }
        }
        .padding(.vertical, 10).padding(.horizontal, 14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .box(p.hlBg.color, border: p.border.color, radius: 8)
        .transition(.opacity)
    }

    private func submit(_ i: Int, _ f: @escaping (String) -> String) {
        let v = fields[i].trimmingCharacters(in: .whitespaces)
        guard !v.isEmpty else { return }
        Task { await show(f(v)); fields[i] = "" }
    }
    private func run(_ cmd: String) { Task { await show(cmd) } }

    private func show(_ cmd: String) async {
        let t = TermMsg(text: "")
        out = t
        more = nil
        await chat.command(cmd, panel: t) { _ in
            if cmd.range(of: #"^/(skills install|agents new|cron add|mcp add)"#, options: .regularExpression) != nil { Task { await chat.loadWorkspace() } }
        }
    }
}

struct SettingsPage: View {
    @Environment(ThemeStore.self) private var theme
    @Environment(ChatModel.self) private var chat
    @Environment(ServerStore.self) private var store
    @State private var confirmAll = false

    var body: some View {
        let p = theme.palette
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                CardText("Your chats in this folder, and this server.").padding(.bottom, -4)
                section("This server") {
                    kv([("Server", chat.server.name), ("Address", chat.server.shortAddress), ("Version", chat.ws.version),
                        ("Folder", chat.ws.folder), ("Permissions", chat.ws.readOnly ? "read-only" : "auto")])
                }
                section("App icon") { AppIconPicker() }
                section("Providers") { ProvidersList() }
                section("Chats") {
                    HStack(spacing: 8) {
                        Text("\(chat.sessions.count) saved").font(theme.font(16 * 0.85)).foregroundStyle(p.fg.alpha(0.65).color)
                        Spacer()
                        Button("Delete every chat") { confirmAll = true }
                            .buttonStyle(PageButtonStyle(radius: 6, height: 28, fontSize: 12, danger: true))
                    }
                }
                section("This app") {
                    HStack(spacing: 8) {
                        Button("Switch server") { store.leave(notice: nil) }.buttonStyle(PageButtonStyle(radius: 6, height: 30, fontSize: 13))
                        Button("Theme…") { }.buttonStyle(PageButtonStyle(radius: 6, height: 30, fontSize: 13)).hidden()
                    }
                }
            }
            .padding(.horizontal, 4).padding(.bottom, 6)
        }
        .confirmationDialog("Delete all \(chat.sessions.count) chats? This can't be undone.", isPresented: $confirmAll, titleVisibility: .visible) {
            Button("Delete every chat", role: .destructive) { Task { await chat.deleteChats([], all: true) } }
        }
    }

    // .section h3: .75rem, uppercase, fg 65%
    private func section<C: View>(_ title: String, @ViewBuilder _ c: () -> C) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(title.uppercased()).font(theme.rem(0.75)).tracking(0.5).foregroundStyle(theme.palette.fg.alpha(0.65).color)
            c()
        }
        .padding(.top, 14).padding(.bottom, 12)
    }

    private func kv(_ rows: [(String, String)]) -> some View {
        let p = theme.palette
        return Grid(alignment: .leading, horizontalSpacing: 16, verticalSpacing: 4) {
            ForEach(rows, id: \.0) { k, v in
                GridRow {
                    Text(k).foregroundStyle(p.fg.alpha(0.65).color)
                    Text(v).foregroundStyle(p.fg.color).textSelection(.enabled)
                }
                .font(theme.font(16 * 0.85))
            }
        }
    }
}

// MARK: - Context

struct ContextPage: View {
    @Environment(ThemeStore.self) private var theme
    @Environment(ChatModel.self) private var chat
    var body: some View {
        let p = theme.palette
        VStack(alignment: .leading, spacing: 12) {
            if let c = chat.ctx {
                HStack(spacing: 12) {
                    ZStack {
                        Circle().stroke(p.faint.color, lineWidth: 5)
                        Circle().trim(from: 0, to: min(1, c.percent / 100))
                            .stroke((c.percent >= 90 ? p.colorError : c.percent >= 70 ? p.colorWarning : p.red).color, style: StrokeStyle(lineWidth: 5, lineCap: .round))
                            .rotationEffect(.degrees(-90))
                        Text("\(Int(c.percent.rounded()))%").font(theme.font(13, .semibold)).foregroundStyle(p.fg.color)
                    }
                    .frame(width: 56, height: 56)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(fmtTokens(Double(c.used)) + " / " + fmtTokens(Double(c.length)) + " tokens").font(theme.font(13)).foregroundStyle(p.fg.color)
                        Text(shortModel(c.model)).font(theme.font(11)).foregroundStyle(p.fg.alpha(0.5).color)
                    }
                }
                Grid(alignment: .leading, horizontalSpacing: 16, verticalSpacing: 4) {
                    GridRow { Text("Messages").foregroundStyle(p.fg.alpha(0.65).color); Text("\(c.messages)") }
                    GridRow { Text("Cost").foregroundStyle(p.fg.alpha(0.65).color); Text(String(format: "$%.4f", c.cost)) }
                }
                .font(theme.font(16 * 0.85)).foregroundStyle(p.fg.color)
                if c.canChange {
                    Button { Task { await chat.setAutoCompact(!c.autoCompact) } } label: {
                        HStack(spacing: 8) {
                            MiniSwitch(on: c.autoCompact)
                            Text("Auto-compact" + (c.at > 0 ? " at \(Int(c.at))%" : "")).font(theme.font(13)).foregroundStyle(p.fg.color)
                        }
                    }
                    .buttonStyle(.plain)
                }
                if c.canCompact {
                    Button("Compact now") { Task { await chat.command("/compact") } }.buttonStyle(PageButtonStyle(radius: 6, height: 30, fontSize: 13))
                }
            } else {
                Text("Send a message first").font(theme.font(13)).foregroundStyle(p.fg.alpha(0.5).color)
            }
        }
        .padding(8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .task { await chat.loadContext() }
    }
}

// MARK: - Search

struct SearchPage: View {
    @Environment(ThemeStore.self) private var theme
    @Environment(ChatModel.self) private var chat
    let close: () -> Void
    @State private var q = ""
    @State private var hits: [JSON] = []
    @FocusState private var focused: Bool

    var body: some View {
        let p = theme.palette
        VStack(alignment: .leading, spacing: 10) {
            TextField("", text: $q, prompt: Text("Search your chats…").foregroundStyle(p.faint.color))
                .font(theme.font(14)).foregroundStyle(p.fg.color).focused($focused)
                .textInputAutocapitalization(.never).autocorrectionDisabled()
                .padding(.vertical, 8).padding(.horizontal, 10)
                .box(p.bg.color, border: focused ? p.red.color : p.border.color, radius: 8)
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 8) {
                    let list = q.isEmpty ? chat.sessions.map { ["id": $0.id, "title": $0.title] as JSON } : hits
                    ForEach(Array(list.enumerated()), id: \.offset) { _, h in
                        Button {
                            if let id = h.str("id") ?? h.str("session_id") { Task { await chat.openSession(id) } }
                            close()
                        } label: {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(h.str("title") ?? "Untitled").font(theme.font(13)).foregroundStyle(p.fg.color).lineLimit(1)
                                if let s = h.str("snippet") ?? h.str("text") {
                                    Text(s).font(theme.font(13 * 0.85)).foregroundStyle(p.fg.alpha(0.65).color).lineLimit(2)
                                }
                            }
                            .padding(.vertical, 8).padding(.horizontal, 12).frame(maxWidth: .infinity, alignment: .leading)
                            .box(p.panel.color, border: p.border.color, radius: 8)
                        }
                        .buttonStyle(PressScale())
                    }
                }
            }
        }
        .onAppear { focused = true }
        .task(id: q) {
            guard !q.trimmingCharacters(in: .whitespaces).isEmpty else { hits = []; return }
            try? await Task.sleep(nanoseconds: 250_000_000)
            let r = try? await chat.client.get("/v1/search?q=" + (q.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? q))
            hits = r?.arr("data") ?? []
        }
    }
}
