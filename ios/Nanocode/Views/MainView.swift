import SwiftUI

/// Connected: the page's body on a phone: the chat column, the sidebar sliding over it, windows over both.
struct MainView: View {
    @Environment(ServerStore.self) private var store
    @Environment(ThemeStore.self) private var theme
    @State private var chat: ChatModel
    @State private var sideOpen = false
    @State private var menu: MenuRequest?
    @State private var window: AppWindow?

    init(server: Server, key: String) {
        _chat = State(initialValue: ChatModel(server: server, key: key))
    }

    var body: some View {
        GeometryReader { geo in
            let sideW = min(geo.size.width * 0.82, 320)
            ZStack(alignment: .topLeading) {
                BackgroundEffect().ignoresSafeArea()
                ChatColumn(sideOpen: $sideOpen, menu: $menu, window: $window)
                // the sidebar: fixed over the chat, min(82vw, 320px), sliding in with a backdrop
                if sideOpen {
                    Color.black.opacity(0.45).ignoresSafeArea()
                        .onTapGesture { withAnimation(.easeOut(duration: 0.25)) { sideOpen = false } }
                        .transition(.opacity)
                }
                Sidebar(open: $sideOpen, window: $window, menu: $menu)
                    .frame(width: sideW)
                    .offset(x: sideOpen ? 0 : -sideW - 12)
                    .gesture(DragGesture(minimumDistance: 20).onEnded { v in
                        if v.translation.width < -60 { withAnimation(.easeOut(duration: 0.25)) { sideOpen = false } }
                    })
                // #notesPane on a phone: over everything; the note window over it
                if chat.pane != nil {
                    NotesPane().environment(\.uiFont, true).tracking(-0.2).transition(.opacity).zIndex(4)
                }
                if let d = chat.noteDraft {
                    NoteWindow(draft: d).environment(\.uiFont, true).tracking(-0.2).id(ObjectIdentifier(d)).transition(.opacity).zIndex(4.5)
                }
                if let w = window {
                    WindowHost(window: w) { withAnimation(.easeOut(duration: 0.2)) { window = nil } }
                        .transition(.opacity)
                        .zIndex(5)
                }
                VStack(alignment: .trailing, spacing: 8) {
                    ForEach(chat.toasts) { t in
                        ToastView(toast: t).transition(.move(edge: .trailing).combined(with: .opacity))
                            .onTapGesture { chat.toasts.removeAll { $0.id == t.id } }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .trailing)
                .padding(.top, 52).padding(.trailing, 12)
                .zIndex(10)
            }
            // swipe from the left edge: the sidebar
            .simultaneousGesture(DragGesture(minimumDistance: 20).onEnded { v in
                if v.startLocation.x < 30 && v.translation.width > 60 { withAnimation(.easeOut(duration: 0.25)) { sideOpen = true } }
            })
            .animation(.timingCurve(0.25, 1, 0.5, 1, duration: 0.3), value: sideOpen)
        }
        .menuHost($menu)
        .menuHost($chat.popMenu)
        .environment(chat)
        .task {
            chat.theme = theme
            #if DEBUG
            switch ProcessInfo.processInfo.environment["NANOCODE_DEV_OPEN"] ?? "" {
            case "side": sideOpen = true
            case "theme": window = .theme
            case let t where t.hasPrefix("tool."): window = .tool(String(t.dropFirst(5)))
            default: break
            }
            #endif
            chat.onLeave = { note in store.leave(notice: note) }
            await chat.connect()
        }
    }
}

enum AppWindow: Equatable, Identifiable {
    case tool(String)
    case theme
    case search
    case context
    case servers
    var id: String {
        switch self { case .tool(let t): return "tool." + t; case .theme: return "theme"; case .search: return "search"; case .context: return "ctx"; case .servers: return "servers" }
    }
}

// MARK: - The chat column

struct ChatColumn: View {
    @Environment(ThemeStore.self) private var theme
    @Environment(ChatModel.self) private var chat
    @Binding var sideOpen: Bool
    @Binding var menu: MenuRequest?
    @Binding var window: AppWindow?
    @State private var atBottom = true
    @State private var renaming = false
    @State private var newTitle = ""
    @State private var share: URL?
    @State private var confirmDelete = false

    var body: some View {
        VStack(spacing: 0) {
            topBar
            if chat.offline || chat.updateNote != nil { banner }
            if let book = chat.books.open {
                // #nbView: the open notebook in place of the chat and the composer
                NotebookView(doc: book).id(ObjectIdentifier(book))
            } else {
            GeometryReader { geo in
                // .msg.user/.msg.ai: max-width min(92%, --b-max) of #chat, which keeps 12px on the right
                let maxW = (geo.size.width - 12) * min(0.92, theme.bubbles.max / 100)
                ZStack {
                    messages(maxW)
                    // over the (empty) list, so its buttons (Temporary chat) get the taps, not the scroll view
                    if chat.items.isEmpty && chat.sessionID == nil && chat.typing == nil && !chat.opening {
                        Hero().frame(maxWidth: .infinity, maxHeight: .infinity)
                    }
                }
            }
            Composer()
                .padding(.horizontal, 12)
                .overlay(alignment: .topTrailing) { scrollButton.padding(.trailing, 20).offset(y: -52) }
            }
        }
    }

    // #top + #meta: ☰, the title · messages · cost · ring · ⌄, centered
    private var topBar: some View {
        let p = theme.palette
        return ZStack {
            HStack(spacing: 0) {
                Button { withAnimation { sideOpen = true } } label: {
                    Icon("menu", size: 18, color: p.hamburger.color).frame(width: 40, height: 36)
                }
                .buttonStyle(.plain)
                if chat.temp {
                    Button { chat.setTemporary(false) } label: {
                        Icon("eye-x", size: 16, color: p.red.color).frame(width: 26, height: 26)
                            .background(p.red.alpha(0.12).color, in: RoundedRectangle(cornerRadius: 6)).opacity(0.7)
                    }
                    .buttonStyle(.plain)
                }
                Spacer()
                Button { chat.newChat() } label: { Icon("plus", size: 18, color: p.hamburger.color).frame(width: 40, height: 36) }
                    .buttonStyle(.plain).opacity(chat.sessionID == nil && chat.items.isEmpty ? 0 : 1)
            }
            if !chat.title.isEmpty || chat.sessionID != nil {
                HStack(spacing: 2) {
                    Text(chat.title.isEmpty ? "New chat" : chat.title).lineLimit(1).truncationMode(.tail)
                        .onTapGesture { if !chat.temp { newTitle = chat.title; renaming = true } }
                    if let c = chat.ctx {
                        ContextRing(percent: c.percent).padding(.leading, 7)
                            .onTapGesture { window = .context }
                    }
                    if !chat.temp {
                        GeometryReader { g in
                            Button { openMore(at: g.frame(in: .global)) } label: {
                                Icon("down", size: 12, color: p.fg.alpha(0.7).color, strokeWidth: 2.5).frame(width: 22, height: 22)
                            }
                            .buttonStyle(.plain)
                        }
                        .frame(width: 22, height: 22).padding(.leading, -2)
                    }
                }
                .font(theme.rem(0.75)).foregroundStyle(p.fg.alpha(0.7).color)
                .padding(.horizontal, 48)
                .transition(.opacity)
            }
        }
        .frame(height: 40)
        .alert("Rename chat", isPresented: $renaming) {
            TextField("Title", text: $newTitle)
            Button("Cancel", role: .cancel) {}
            Button("Rename") { Task { await chat.rename(newTitle) } }
        }
        .confirmationDialog("Delete “\(chat.title)”? This can't be undone.", isPresented: $confirmDelete, titleVisibility: .visible) {
            Button("Delete chat", role: .destructive) { if let id = chat.sessionID { Task { await chat.deleteChats([id]) } } }
        }
        .sheet(item: Binding(get: { share.map(ShareItem.init) }, set: { share = $0?.url })) { ShareSheet(items: [$0.url]) }
    }

    private func openMore(at r: CGRect) {
        let id = chat.sessionID
        menu = MenuRequest(items: [
            PopItem(label: "Rename", icon: "pencil") { newTitle = chat.title; renaming = true },
            PopItem(label: "Copy chat", icon: "copy") { Task { await chat.copyChat() } },
            PopItem(label: "Fork", icon: "fork") { Task { await chat.forkChat(id) } },
            PopItem(label: "Recap", icon: "list") { Task { await chat.command("/recap") } },
            PopItem(label: "Export Markdown", icon: "download") { Task { share = await chat.exportChat(id, format: "md") } },
            PopItem(label: "Export JSON", icon: "download") { Task { share = await chat.exportChat(id, format: "json") } },
            PopItem(label: "Delete chat", danger: true, icon: "trash") { confirmDelete = true },
        ], point: CGPoint(x: r.maxX, y: r.maxY), alignRight: true)
    }

    private var banner: some View {
        let p = theme.palette
        let text = chat.offline ? "Can't reach nanocode at \(chat.server.shortAddress): trying again…" : (chat.updateNote ?? "")
        let c = chat.offline ? p.colorWarning : p.red
        return HStack(spacing: 8) {
            if chat.offline { Whirl(size: 12) }
            Text(text).font(theme.font(12)).foregroundStyle(p.fg.color).lineLimit(2)
        }
        .padding(.vertical, 6).padding(.horizontal, 12)
        .frame(maxWidth: .infinity)
        .background(c.alpha(0.12).color)
        .overlay(alignment: .bottom) { Rectangle().fill(c.alpha(0.35).color).frame(height: 1) }
        .transition(.move(edge: .top).combined(with: .opacity))
    }

    private func messages(_ maxW: CGFloat) -> some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) {
                    if chat.hiddenEarlier > 0 {
                        Button("Show \(chat.hiddenEarlier) earlier") { Task { await chat.showEarlier() } }
                            .buttonStyle(PageButtonStyle(radius: 6, height: 28, fontSize: 12))
                            .frame(maxWidth: .infinity).padding(.vertical, 8)
                    }
                    ForEach(Array(chat.items.enumerated()), id: \.element.id) { n, item in
                        row(item, maxW, at: n).transition(.opacity.combined(with: .offset(y: 10)))
                    }
                    if let t = chat.typing { TypingView(label: t.label, since: t.since) }
                    Color.clear.frame(height: 16).id("end")
                        .onAppear { atBottom = true }
                        .onDisappear { atBottom = false }
                }
                .padding(.top, 8).padding(.trailing, 12)
                .animation(.easeOut(duration: 0.3), value: chat.items.count)
            }
            .scrollDismissesKeyboard(.interactively)
            .mask(LinearGradient(stops: [.init(color: .black, location: 0), .init(color: .black, location: 0.97), .init(color: .clear, location: 1)],
                                 startPoint: .top, endPoint: .bottom))
            .onChange(of: chat.scrollTick) { _, _ in
                if atBottom || chat.busy == false { proxy.scrollTo("end", anchor: .bottom) }
            }
            .onChange(of: chat.sessionID) { _, _ in proxy.scrollTo("end", anchor: .bottom) }
            .onChange(of: scrollRequest) { _, v in if v > 0 { withAnimation(.easeOut(duration: 0.3)) { proxy.scrollTo("end", anchor: .bottom) } } }
        }
    }

    @State private var scrollRequest = 0

    @ViewBuilder private func row(_ item: ChatItem, _ maxW: CGFloat, at n: Int) -> some View {
        switch item {
        case .user(let m): UserBubble(msg: m, maxWidth: maxW)
        case .ai(let m): AIBubble(msg: m, maxWidth: maxW)
        case .thread(let t):
            // link(): the line reaches up to the message before it (.has-top) and down to the one after (.has-bottom,
            // the Thinking bubble too)
            let prevMsg = n > 0 && !chat.items[n - 1].isThread
            let nextMsg = n + 1 < chat.items.count ? !chat.items[n + 1].isThread : chat.typing != nil
            ThreadView(thread: t, maxWidth: maxW, hasTop: prevMsg, hasBottom: nextMsg)
        case .term(let t): TermView(term: t)
        case .error(_, let text, let retry): LineView(text: text, error: true, retry: retry)
        case .meta(_, let text): LineView(text: "▣ " + text)
        case .sent(let s): SentView(sent: s)
        }
    }

    // #scrollBtn: 36×36, radius 10, panel, a spinning arc while working
    private var scrollButton: some View {
        let p = theme.palette
        return Button { scrollRequest += 1 } label: {
            Icon("down", size: 12, color: p.fg.color, strokeWidth: 2.5)
                .frame(width: 36, height: 36)
                .box(p.panel.color, border: p.border.color, radius: 10)
                .overlay { if chat.busy { SpinArc(color: p.red.color) } }
                .shadow(color: .black.opacity(0.3), radius: 7, y: 4)
        }
        .buttonStyle(.plain)
        .opacity(atBottom || chat.items.isEmpty ? 0 : 1)
        .offset(y: atBottom ? 20 : 0)
        .animation(.easeOut(duration: 0.2), value: atBottom)
    }
}

private struct SpinArc: View {
    let color: Color
    @State private var spin = false
    var body: some View {
        RoundedRectangle(cornerRadius: 10).trim(from: 0, to: 0.25).stroke(color, lineWidth: 2)
            .rotationEffect(.degrees(spin ? 360 : 0))
            .onAppear { withAnimation(.linear(duration: 1.2).repeatForever(autoreverses: false)) { spin = true } }
    }
}

/// #ctxPill's ring: how full the context is (warn from 70 %, danger from 90 %), and the percent.
struct ContextRing: View {
    @Environment(ThemeStore.self) private var theme
    let percent: Double
    var body: some View {
        let p = theme.palette
        let c = percent >= 90 ? p.colorError : percent >= 70 ? p.colorWarning : p.red
        HStack(spacing: 3) {
            ZStack {
                Circle().stroke(p.faint.color, lineWidth: 2)
                Circle().trim(from: 0, to: min(1, percent / 100)).stroke(c.color, style: StrokeStyle(lineWidth: 2, lineCap: .round)).rotationEffect(.degrees(-90))
            }
            .frame(width: 12, height: 12)
            Text("\(Int(percent.rounded()))%").font(theme.rem(0.7))
                .foregroundStyle(percent >= 90 ? p.colorError.color : percent >= 70 ? p.colorWarning.color : p.fg.alpha(0.35).color)
        }
    }
}

// MARK: - Welcome

/// #hero: the logo and the name in the brand gradient, where it works, the note, a tip, Temporary chat.
struct Hero: View {
    @Environment(ThemeStore.self) private var theme
    @Environment(ChatModel.self) private var chat
    @State private var tip = ["Tip: type / for commands.", "Tip: swipe from the left edge for your chats.", "Tip: the Build/Plan switch is next to Send.",
                              "Tip: paste or attach images.", "Tip: long-press a message for more."].randomElement()!
    @State private var shown = false

    var body: some View {
        let p = theme.palette
        let brand = p.brand
        VStack(spacing: 0) {
            HStack(spacing: 0) {
                if chat.temp { Icon("eye-x", size: 28.8, color: brand.color).padding(.trailing, 8) }
                else { Image(uiImage: theme.logo).resizable().scaledToFit().frame(width: 33.6, height: 33.6).padding(.trailing, 6.4) }
                Text(chat.temp ? "Temporary chat" : "nanocode").font(theme.rem(1.8, .bold)).tracking(1.8 * 16 * 0.03)
                    .foregroundStyle(LinearGradient(colors: [brand.color, brand.mix(p.fg, 0.6).color], startPoint: .topLeading, endPoint: .bottomTrailing))
            }
            .padding(.bottom, 10)
            .scaleEffect(shown ? 1 : 0.92, anchor: .leading)
            Text(chat.temp ? "Nobody will remember this." : chat.ws.folder.isEmpty ? "A small coding agent" : "Working in " + place(chat.ws.folder))
                .font(theme.rem(0.85)).foregroundStyle(p.fg.alpha(0.6).color).opacity(0.6).lineSpacing(4)
                .multilineTextAlignment(.center).frame(maxWidth: 300)
            if chat.ws.readOnly {
                Text("Read-only: this server doesn't allow edits or commands. Start it with nanocode serve --yes (or set \"api\": {\"permissions\": \"auto\"}) to allow them.")
                    .font(theme.rem(0.75)).foregroundStyle(p.colorWarning.color).multilineTextAlignment(.center).padding(.top, 10)
            }
            if !chat.temp {
                (Text("Edits and commands run on the machine running ") + Text("nanocode serve").foregroundColor(p.mdInlineCode.color) + Text("."))
                    .font(theme.rem(0.75)).foregroundStyle(p.fg.alpha(0.5).color).opacity(0.6).multilineTextAlignment(.center)
                    .lineSpacing(3).frame(maxWidth: 440).padding(.top, 14)
            }
            Group {
                if chat.temp {
                    VStack(spacing: 2) { Text("No memory or skill activation."); Text("Temporary chat — won’t be saved.") }.opacity(0.5 / 0.2).padding(.top, -8)
                } else { Text(tip) }
            }
            .font(theme.rem(0.75)).foregroundStyle(p.fg.color).opacity(0.2).multilineTextAlignment(.center).frame(maxWidth: 340).padding(.top, 24)
            Button { chat.setTemporary(!chat.temp) } label: {
                HStack(spacing: 6) {
                    Icon(chat.temp ? "eye-x" : "eye-open", size: 14, color: chat.temp ? p.red.color : p.fg.color)
                    Text("Temporary chat").font(theme.font(11, .medium)).tracking(0.3).foregroundStyle(chat.temp ? p.red.color : p.fg.color)
                }
                .padding(.vertical, 6).padding(.horizontal, 12)
                .background(chat.temp ? p.red.alpha(0.1).color : .clear, in: Capsule())
                .overlay(Capsule().strokeBorder(p.border.color))
                .opacity(chat.temp ? 1 : 0.25)
            }
            .buttonStyle(.plain).padding(.top, 16)
        }
        .padding(.horizontal, 16)
        .offset(y: -30)
        .opacity(shown ? 1 : 0)
        .onAppear { withAnimation(.spring(response: 0.55, dampingFraction: 0.7)) { shown = true } }
    }

    private func place(_ p: String) -> String {
        p.count > 28 ? "…/" + p.split(separator: "/").suffix(2).joined(separator: "/") : p
    }
}

// MARK: - Sidebar

struct Sidebar: View {
    @Environment(ThemeStore.self) private var theme
    @Environment(ChatModel.self) private var chat
    @Environment(ServerStore.self) private var store
    @Binding var open: Bool
    @Binding var window: AppWindow?
    @Binding var menu: MenuRequest?
    @AppStorage("nanocode.side.chats") private var chatsOpen = true
    @AppStorage("nanocode.side.tools") private var toolsOpen = true
    @AppStorage("nanocode.chats.days") private var closedDays = "{}"
    @State private var showAll = false
    @State private var share: URL?

    /// #tools: the page's PANELS, in its order (Settings is the gear at the foot).
    static let panels: [(id: String, label: String, icon: String)] = [
        ("notes", "Notes", "note"), ("notebooks", "Notebooks", "notebook"),
        ("memory", "Memory", "brain"), ("skills", "Skills", "spark"), ("agents", "Agents", "bot"), ("commands", "Commands", "slash"),
        ("tasks", "Tasks", "clock"), ("checkpoints", "Checkpoints", "undo"), ("stats", "Stats", "chart"), ("mcp", "MCP", "plug"),
        ("permissions", "Permissions", "shield"), ("env", "Environment", "env"), ("hooks", "Hooks", "hook"), ("plugins", "Plugins", "puzzle"),
        ("theme", "Theme", "palette"), ("help", "Help", "help"),
    ]
    static let allPanels = panels + [("settings", "Settings", "gear")]

    var body: some View {
        let p = theme.palette
        VStack(spacing: 0) {
            // .side-head: ☰ (the page's #menu) and the brand, its name only
            HStack(spacing: 8) {
                Button { withAnimation { open = false } } label: { Icon("menu", size: 18, color: p.hamburger.color).frame(width: 32, height: 32) }
                    .buttonStyle(.plain)
                Spacer()
                Text("nanocode").font(theme.rem(1, .semibold)).foregroundStyle(p.brand.color).lineLimit(1)
            }
            .padding(.leading, 4).padding(.trailing, 12).padding(.top, 8).frame(height: 44)
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    nav("New Chat", "plus", top: true) { chat.newChat(); close() }
                    nav("Search", "search", top: true) { window = .search; close() }
                    section("Chats", "chat", open: $chatsOpen)
                    if chatsOpen { sessions }
                    section("Tools", "tools", open: $toolsOpen)
                    if toolsOpen {
                        ForEach(Self.panels, id: \.id) { t in tool(t.id, t.label, t.icon) }
                    }
                }
                .padding(.horizontal, 8).padding(.top, 10).padding(.bottom, 8)
            }
            footer
        }
        .frame(maxHeight: .infinity)
        .background { Rectangle().fill(p.sidebarBg.color).ignoresSafeArea() }
        .overlay(alignment: .trailing) { Rectangle().fill(p.fg.alpha(0.11).color).frame(width: 1).ignoresSafeArea() }
        .shadow(color: .black.opacity(open ? 0.25 : 0), radius: 12, x: 4)
        .sheet(item: Binding(get: { share.map(ShareItem.init) }, set: { share = $0?.url })) { ShareSheet(items: [$0.url]) }
    }

    private func close() { withAnimation(.easeOut(duration: 0.25)) { open = false } }

    // .nav.top: padding 8, gap 6; the icon 15px in red (stroke 2), the label .6094rem
    private func nav(_ label: String, _ icon: String, top: Bool = false, _ action: @escaping () -> Void) -> some View {
        let p = theme.palette
        return Button(action: action) {
            HStack(spacing: 6) {
                Icon(icon, size: 15, color: p.red.color, strokeWidth: 2)
                Text(label).font(theme.rem(0.6094)).foregroundStyle(p.fg.color).lineLimit(1)
                Spacer(minLength: 0)
            }
            .padding(8).contentShape(Rectangle())
        }
        .buttonStyle(HoverTint(radius: 4))
    }

    // #tools .nav: the icon 14px in the text's color at .5 (.85 when it's the one open)
    private func tool(_ id: String, _ label: String, _ icon: String) -> some View {
        let p = theme.palette
        let active = (id == "notes" && chat.pane == .notes) || (id == "notebooks" && (chat.pane == .books || chat.books.open != nil))
            || window == (id == "theme" ? .theme : .tool(id))
        return Button {
            switch id {
            case "notes": chat.pane == .notes ? chat.closePane() : chat.openPane(.notes)
            case "notebooks": chat.pane == .books ? chat.closePane() : chat.openPane(.books)
            case "theme": window = .theme
            default: window = .tool(id)
            }
            close()
        } label: {
            HStack(spacing: 6) {
                Icon(icon, size: 14, color: p.fg.color, strokeWidth: 2).opacity(active ? 0.85 : 0.5)
                Text(label).font(theme.rem(0.6094)).foregroundStyle(p.fg.color).lineLimit(1)
                Spacer(minLength: 0)
            }
            .padding(8).contentShape(Rectangle())
        }
        .buttonStyle(HoverTint(radius: 4, active: active))
        .overlay(alignment: .topTrailing) {
            // a reminder went off: a red dot on Notes until it's opened
            if id == "notes" && chat.notes.fired { FiredDot().padding(.top, 8).padding(.trailing, 10) }
        }
    }

    // .nav.sec: 29 high, 10px, the icon 13px in red; the chevron only while it's closed
    private func section(_ label: String, _ icon: String, open: Binding<Bool>) -> some View {
        let p = theme.palette
        return Button { withAnimation(.easeOut(duration: 0.2)) { open.wrappedValue.toggle() } } label: {
            HStack(spacing: 6) {
                Icon(icon, size: 13, color: p.red.color, strokeWidth: 2)
                Text(label).font(theme.font(10)).foregroundStyle(p.fg.color)
                Spacer(minLength: 0)
                if !open.wrappedValue { Icon("chev", size: 13, color: p.red.color, strokeWidth: 2).opacity(0.45) }
            }
            .padding(.horizontal, 8).frame(height: 29).contentShape(Rectangle())
        }
        .buttonStyle(HoverTint(radius: 4))
        .padding(.vertical, 1)
    }

    private var closed: [String: Bool] {
        (try? JSONSerialization.jsonObject(with: Data(closedDays.utf8)) as? [String: Bool]) ?? [:]
    }

    private func flipDay(_ day: String) {
        var c = closed
        if c[day] != nil { c[day] = nil } else { c[day] = true }
        closedDays = (try? JSONSerialization.data(withJSONObject: c)).flatMap { String(data: $0, encoding: .utf8) } ?? "{}"
    }

    // #sessions: by day (a day's header hides it), the newest 10 until Show all
    private var sessions: some View {
        let p = theme.palette
        let list = showAll ? chat.sessions : Array(chat.sessions.prefix(10))
        let groups = Dictionary(grouping: list, by: { dayLabel($0.updated) })
        let order = list.map { dayLabel($0.updated) }.reduce(into: [String]()) { if !$0.contains($1) { $0.append($1) } }
        let shut = closed
        return VStack(alignment: .leading, spacing: 0) {
            if chat.sessions.isEmpty {
                Text("no chats yet").font(theme.rem(0.6875)).foregroundStyle(p.fg.alpha(0.45).color).padding(.horizontal, 8).padding(.vertical, 4)
            }
            ForEach(order, id: \.self) { day in
                let isClosed = shut[day] == true
                Button { withAnimation(.easeOut(duration: 0.15)) { flipDay(day) } } label: {
                    HStack(spacing: 7) {
                        Text(day.uppercased()).font(theme.font(10, .bold)).lineLimit(1).fixedSize()
                            .foregroundStyle(p.fg.alpha(isClosed ? 0.36 : 0.58).color)
                        Rectangle().fill(p.border.alpha(0.72).color).frame(height: 1).opacity(isClosed ? 0.45 : 1)
                    }
                    .padding(.leading, 10).padding(.trailing, 8).padding(.top, 8).padding(.bottom, 4).contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                if !isClosed { ForEach(groups[day] ?? []) { s in sessionRow(s) } }
            }
            if chat.sessions.count > 10 {
                Button(showAll ? "Show less" : "Show all") { withAnimation { showAll.toggle() } }
                    .font(theme.rem(0.8)).foregroundStyle(p.fg.color).opacity(0.4).buttonStyle(.plain)
                    .frame(maxWidth: .infinity).padding(.horizontal, 8).padding(.vertical, 6)
            }
        }
    }

    // .session: the provider's mark, the terminal mark, "title · model", the ⌄ for its menu
    private func sessionRow(_ s: SessionInfo) -> some View {
        let p = theme.palette
        let active = s.id == chat.sessionID
        let running = s.running || chat.running[s.id] != nil
        let model = s.model.split(separator: "/").last.map(String.init) ?? ""
        let title = (s.title.isEmpty ? "untitled" : s.title) + (running ? " · answering…" : model.isEmpty ? "" : " · " + model)
        return HStack(spacing: 6) {
            if let logo = Icons.provider(for: s.model) {
                Icon(def: logo, size: 12, color: p.fg.color).opacity(running ? 1 : 0.4).frame(width: 12, height: 12)
            } else {
                Circle().strokeBorder(running ? p.red.color : p.fg.alpha(0.22).color, lineWidth: 1.5).frame(width: 10, height: 10)
            }
            Icon("term", size: 12, color: p.fg.color, strokeWidth: 2).opacity(0.35)
            Text(title).font(theme.font(9.75)).foregroundStyle(p.fg.color).lineLimit(1).truncationMode(.tail)
                .frame(maxWidth: .infinity, alignment: .leading)
            GeometryReader { g in
                Icon("down", size: 13, color: p.fg.color).frame(width: 24, height: 18)
                    .contentShape(Rectangle())
                    .onTapGesture {
                        let f = g.frame(in: .global)
                        menu = MenuRequest(items: chatMenu(s), point: CGPoint(x: f.minX, y: f.maxY))
                    }
            }
            .frame(width: 24, height: 18).opacity(active ? 1 : 0.5)
        }
        .padding(.vertical, 3).padding(.horizontal, 8).frame(minHeight: 24)
        .background(p.red.alpha(active ? 0.10 : 0).color, in: RoundedRectangle(cornerRadius: 4, style: .continuous))
        .contentShape(Rectangle())
        .onTapGesture { Task { await chat.openSession(s.id) }; close() }
    }

    /// chatMenu: Open, Fork, Export Markdown, Export JSON, Delete.
    private func chatMenu(_ s: SessionInfo) -> [PopItem] {
        [
            PopItem(label: "Open") { Task { await chat.openSession(s.id) }; close() },
            PopItem(label: "Fork", desc: "a copy to try another direction") { Task { await chat.forkChat(s.id) }; close() },
            PopItem(label: "Export Markdown") { Task { share = await chat.exportChat(s.id, format: "md") } },
            PopItem(label: "Export JSON", desc: "the whole chat") { Task { share = await chat.exportChat(s.id, format: "json") } },
            PopItem(label: "Delete", desc: "can't be undone", danger: true) { Task { await chat.deleteChats([s.id]) } },
        ]
    }

    // .side-foot: the folder (#where), Settings (the gear), and the key (forget this server's key: back to the servers)
    private var footer: some View {
        let p = theme.palette
        return HStack(spacing: 4) {
            Text(chat.ws.folder.split(separator: "/").last.map(String.init) ?? "")
                .font(theme.rem(0.6094, .medium)).foregroundStyle(p.fg.color).opacity(0.8).lineLimit(1)
                .padding(.vertical, 6).padding(.horizontal, 8).frame(maxWidth: .infinity, alignment: .leading)
            footButton("gear") { window = .tool("settings"); close() }
            footButton("key") { store.leave(notice: nil) }
        }
        .padding(12).frame(minHeight: 60)
    }

    private func footButton(_ icon: String, _ action: @escaping () -> Void) -> some View {
        Button(action: action) { Icon(icon, size: 15, color: theme.palette.fg.color).opacity(0.35).frame(width: 28, height: 32) }
            .buttonStyle(HoverTint(radius: 6))
    }
}

/// The red dot on Notes when a reminder went off (pulsing, as the page's).
struct FiredDot: View {
    @Environment(ThemeStore.self) private var theme
    var body: some View {
        TimelineView(.animation(minimumInterval: 1 / 30)) { ctx in
            let t = ctx.date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: 1.6) / 1.6
            Circle().fill(theme.palette.red.color).frame(width: 7, height: 7)
                .opacity(0.55 + 0.45 * (0.5 + 0.5 * cos(2 * .pi * t)))
        }
        .frame(width: 7, height: 7).allowsHitTesting(false)
    }
}

/// dayLabel(ts): Today, Yesterday, the weekday, "30 days ago"…
func dayLabel(_ ts: Double) -> String {
    guard ts > 0 else { return "Older" }
    let cal = Calendar.current, d = Date(timeIntervalSince1970: ts)
    let diff = cal.dateComponents([.day], from: cal.startOfDay(for: d), to: cal.startOfDay(for: Date())).day ?? 0
    if diff <= 0 { return "Today" }
    if diff == 1 { return "Yesterday" }
    if diff < 7 { return d.formatted(.dateTime.weekday(.wide)) }
    if diff >= 365 { let y = diff / 365; return "\(y) " + (y == 1 ? "year" : "years") + " ago" }
    if diff >= 180 { return "6 months ago" }
    if diff >= 30 { return "\(diff / 30 * 30) days ago" }
    return cal.isDate(d, equalTo: Date(), toGranularity: .year) ? d.formatted(.dateTime.month(.wide).day()) : d.formatted(.dateTime.month(.wide).day().year())
}
