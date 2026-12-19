import SwiftUI
import UniformTypeIdentifiers

/// The page's base `button`: var(--bg), a 1px border, and .on (red text, a red border, a 10% red fill).
struct PaneButtonStyle: ButtonStyle {
    @Environment(ThemeStore.self) private var theme
    @Environment(\.isEnabled) private var enabled
    var height: CGFloat = 28
    var fontSize: CGFloat = 11
    var radius: CGFloat = 6
    var padX: CGFloat = 9
    var on = false
    var danger = false
    var plain = false                      // .np-btn: no fill or border until pressed
    func makeBody(configuration: Configuration) -> some View {
        let p = theme.palette, pressed = configuration.isPressed
        let fg: RGB = on ? p.red : (danger && pressed ? p.colorError : p.fg)
        let fill: RGB = plain ? p.fg.alpha(pressed || on ? 0.08 : 0) : on ? p.red.alpha(0.10) : pressed ? p.red.mix(p.bg, 0.12) : p.bg
        let border: RGB? = plain ? nil : on ? p.red.mix(p.border, 0.45) : pressed ? (danger ? p.colorError : p.red.mix(p.border, 0.65)) : p.border
        return configuration.label
            .font(theme.ui(fontSize)).foregroundStyle(fg.color)
            .padding(.horizontal, padX).frame(height: height)
            .box(fill.color, border: border?.color, radius: radius)
            .opacity(enabled ? (plain && !on ? (pressed ? 1 : 0.75) : 1) : 0.45)
            .contentShape(Rectangle())
    }
}

/// #notesPane on a phone: over everything (inset 0), sliding up; your notes, or (its other tab) the notebooks.
struct NotesPane: View {
    @Environment(ThemeStore.self) private var theme
    @Environment(ChatModel.self) private var chat
    @State private var shown = false
    @State private var confirmDelete = false

    var body: some View {
        let p = theme.palette, notes = chat.notes
        let books = chat.pane == .books
        let archiveTint = RGB(hex: "#b48a4a")
        VStack(spacing: 0) {
            // .np-head
            HStack(spacing: 4) {
                HStack(spacing: 6) {
                    Icon(books ? "notebook" : "note", size: 14, color: p.red.color)
                    Text(books ? "Notebooks" : notes.archive ? "Notes · Archive" : "Notes").font(theme.ui(14, .semibold)).foregroundStyle(p.red.color)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                if !books {
                    Button { notes.archive.toggle(); notes.select = nil } label: {
                        HStack(spacing: 5) { Icon("archive", size: 14, color: (notes.archive ? p.red : p.fg).color); Text("Archive") }
                    }
                    .buttonStyle(PaneButtonStyle(height: 26, padX: 8, on: notes.archive, plain: true))
                    Button { notes.view = notes.view == "list" ? "grid" : "list" } label: {
                        HStack(spacing: 5) { Icon(notes.view == "list" ? "grid" : "list", size: 14, color: p.fg.color); Text(notes.view == "list" ? "Cards" : "List") }
                    }
                    .buttonStyle(PaneButtonStyle(height: 26, padX: 8, plain: true))
                }
                Button { chat.closePane() } label: { Icon("x", size: 14, color: p.fg.color) }
                    .buttonStyle(PaneButtonStyle(height: 26, padX: 8, plain: true))
            }
            .frame(minHeight: 30)
            .padding(.bottom, 6)
            .background(notes.archive && !books ? archiveTint.alpha(0.12).color : .clear)
            .overlay(alignment: .bottom) {
                Rectangle().fill((notes.archive && !books ? archiveTint.mix(p.border, 0.35) : p.border).color).frame(height: 1)
            }
            .padding(.horizontal, 10).padding(.top, 10)
            if !books {
                // .np-search
                HStack(spacing: 6) {
                    TextField("", text: Bindable(notes).query, prompt: Text("Search notes…").foregroundColor(p.faint.color))
                        .font(theme.ui(12)).foregroundStyle(p.fg.color).autocorrectionDisabled().textInputAutocapitalization(.never)
                        .padding(.horizontal, 10).frame(height: 30)
                        .box(p.bg.color, border: p.border.color, radius: 6)
                    Button(notes.select == nil ? "Select" : "Done") { notes.select = notes.select == nil ? [] : nil }
                        .buttonStyle(PaneButtonStyle(height: 30, padX: 10))
                }
                .padding(.horizontal, 10).padding(.top, 8)
                if let sel = notes.select { bulk(sel) }
            }
            ScrollView {
                Group {
                    if books { BooksList() } else { notesBody }
                }
                .padding(10)
            }
            .scrollDismissesKeyboard(.interactively)
        }
        .background((notes.archive && !books ? archiveTint.mix(p.bg, 0.06) : p.panel).color.ignoresSafeArea())
        .offset(y: shown ? 0 : 30).opacity(shown ? 1 : 0)
        .onAppear { withAnimation(.timingCurve(0.2, 0.8, 0.2, 1, duration: 0.25)) { shown = true } }
        .task(id: chat.pane) {
            if books { await chat.books.load() } else { notes.fired = false; await notes.load() }
        }
        .confirmationDialog("Delete \(notes.select?.count == 1 ? "this note" : "\(notes.select?.count ?? 0) notes")? This can't be undone.",
                            isPresented: $confirmDelete, titleVisibility: .visible) {
            Button("Delete", role: .destructive) {
                let ids = notes.select ?? []
                Task { await notes.delete(ids); chat.toast("Deleted \(ids.count) note" + (ids.count == 1 ? "" : "s"), .success); notes.select = [] }
            }
        }
    }

    // .np-bulk: All, N selected, To chat, Archive, Delete, ×
    private func bulk(_ sel: Set<String>) -> some View {
        let p = theme.palette, notes = chat.notes
        let visible = notes.shown.map(\.id)
        let all = !visible.isEmpty && visible.allSatisfy(sel.contains)
        return HStack(spacing: 6) {
            Button {
                notes.select = all ? sel.subtracting(visible) : sel.union(visible)
            } label: {
                HStack(spacing: 4) { CheckBox(on: all); Text("All") }
            }
            .buttonStyle(.plain)
            Text("\(sel.count) selected")
            Spacer(minLength: 0)
            Group {
                Button { sendToChat(notes.list.filter { sel.contains($0.id) }) } label: { HStack(spacing: 4) { Icon("send", size: 12, color: p.fg.color); Text("To chat") } }
                Button {
                    Task {
                        for n in notes.list where sel.contains(n.id) { await notes.saveFields(n, ["archived": !notes.archive]) }
                        chat.toast((notes.archive ? "Unarchived " : "Archived ") + "\(sel.count) note" + (sel.count == 1 ? "" : "s"), .success)
                        notes.select = []
                    }
                } label: { HStack(spacing: 4) { Icon("archive", size: 12, color: p.fg.color); Text(notes.archive ? "Unarchive" : "Archive") } }
                Button { confirmDelete = true } label: { HStack(spacing: 4) { Icon("trash", size: 12, color: p.fg.color); Text("Delete") } }
            }
            .buttonStyle(PaneButtonStyle(height: 26, padX: 8))
            .disabled(sel.isEmpty)
            Button { notes.select = nil } label: { Icon("x", size: 12, color: p.fg.color) }.buttonStyle(PaneButtonStyle(height: 26, padX: 8))
        }
        .font(theme.ui(11)).foregroundStyle(p.fg.color)
        .padding(.horizontal, 10).padding(.top, 8)
    }

    private func sendToChat(_ list: [Note]) {
        chat.attachments.append(contentsOf: list.map(NotesStore.attachment))
        chat.toast(list.count == 1 ? "The note goes with your next message" : "\(list.count) notes go with your next message", .success)
        chat.notes.select = nil
        chat.closePane()
    }

    @ViewBuilder private var notesBody: some View {
        let p = theme.palette, notes = chat.notes
        let shown = notes.shown
        VStack(alignment: .leading, spacing: 0) {
            if !notes.archive && notes.select == nil { QuickAdd(placeholder: "Add a note…", icon: "checklist") { checklist in chat.openNote(nil, checklist: checklist) } }
            if shown.isEmpty {
                Text(!notes.loaded ? "loading…" : !notes.query.isEmpty ? "No note mentions that"
                     : notes.archive ? "Nothing archived" : "No notes yet. Add one above, or ask in the chat: “add milk to my shopping list”.")
                    .font(theme.ui(12)).foregroundStyle(p.fg.alpha(0.45).color).multilineTextAlignment(.center)
                    .frame(maxWidth: .infinity).padding(.vertical, 30).padding(.horizontal, 10)
            }
            let groups: [(String, [Note])] = notes.archive ? [("", shown)] : [("Pinned", shown.filter(\.pinned)), ("Others", shown.filter { !$0.pinned })]
            let both = groups.filter { !$0.1.isEmpty }.count > 1
            ForEach(groups, id: \.0) { label, group in
                if !group.isEmpty {
                    if !label.isEmpty && both {
                        Text(label.uppercased()).font(theme.ui(10)).tracking(0.5).foregroundStyle(p.fg.alpha(0.5).color)
                            .padding(.horizontal, 2).padding(.top, 4).padding(.bottom, 6)
                    }
                    // a phone: one column (.np-cards { columns: 1 })
                    VStack(spacing: 8) { ForEach(group) { NoteCard(note: $0) } }.padding(.bottom, 12)
                }
            }
        }
    }
}

/// .np-quick: the box that starts a note (or a notebook), breathing a red ring until it's used.
struct QuickAdd: View {
    @Environment(ThemeStore.self) private var theme
    let placeholder: String
    let icon: String
    var input = false                      // a name typed here (a notebook), not a tap that opens a window (a note)
    let action: (Bool) -> Void
    var submit: ((String) -> Void)? = nil
    @State private var text = ""
    @FocusState private var focused: Bool

    var body: some View {
        let p = theme.palette
        HStack(spacing: 4) {
            if input {
                TextField("", text: $text, prompt: Text(placeholder).foregroundColor(p.faint.color))
                    .focused($focused).submitLabel(.done)
                    .onSubmit { submit?(text); text = "" }
                    .font(theme.ui(12)).foregroundStyle(p.fg.color).tint(p.red.color).padding(.vertical, 6)
            } else {
                Text(placeholder).font(theme.ui(12)).foregroundStyle(p.faint.color).padding(.vertical, 6)
                    .frame(maxWidth: .infinity, alignment: .leading).contentShape(Rectangle())
                    .onTapGesture { action(false) }
            }
            Button { if input { submit?(text); text = "" } else { action(true) } } label: {
                Icon(icon, size: 14, color: p.fg.color).opacity(0.45).padding(5)
            }
            .buttonStyle(HoverTint(radius: 4))
        }
        .padding(.vertical, 4).padding(.horizontal, 6)
        .background(p.panel.color, in: RoundedRectangle(cornerRadius: 6, style: .continuous))
        .overlay {
            RoundedRectangle(cornerRadius: 6, style: .continuous)
                .strokeBorder(p.red.mix(p.border, focused ? 0.6 : 0.35).color)
        }
        .background {
            TimelineView(.animation(minimumInterval: 1 / 30, paused: focused)) { ctx in
                let t = ctx.date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: 2.8) / 2.8
                let k = focused ? 1 : 0.5 - 0.5 * cos(2 * .pi * t)
                RoundedRectangle(cornerRadius: 9, style: .continuous).fill(p.red.alpha(focused ? 0.18 : 0.10 * k).color).padding(-3)
            }
        }
        .padding(.bottom, 10)
    }
}

/// A checkbox in the theme's red (accent-color: var(--red)).
struct CheckBox: View {
    @Environment(ThemeStore.self) private var theme
    let on: Bool
    var body: some View {
        let p = theme.palette
        RoundedRectangle(cornerRadius: 3, style: .continuous)
            .fill(on ? p.red.color : p.bg.color)
            .overlay { if !on { RoundedRectangle(cornerRadius: 3, style: .continuous).strokeBorder(p.fg.alpha(0.45).color, lineWidth: 1) } }
            .overlay { if on { Icon("check", size: 9, color: p.bg.color, strokeWidth: 3) } }
            .frame(width: 13, height: 13)
    }
}

/// .note-card: the title, the body (its checklist tickable), the reminder · progress · shared tags, the pin.
struct NoteCard: View {
    @Environment(ThemeStore.self) private var theme
    @Environment(ChatModel.self) private var chat
    let note: Note
    @State private var thumb: UIImage?
    @State private var drop: Bool? = nil      // a card dragged over this one: above (true) or below (false)

    var body: some View {
        let p = theme.palette, notes = chat.notes
        let tint = noteTint(note.color, p)
        let selected = notes.select?.contains(note.id) ?? false
        let fired = notes.isFiredNow(note)
        VStack(alignment: .leading, spacing: 4) {
            if !note.images.isEmpty {
                ZStack(alignment: .topLeading) {
                    Color.white
                    if let thumb { Image(uiImage: thumb).resizable().scaledToFill() }
                    if note.images.count > 1 {
                        Text("+\(note.images.count - 1)").font(.system(size: 10)).foregroundStyle(.white)
                            .padding(.horizontal, 6).padding(.vertical, 1).background(.black.opacity(0.55), in: Capsule()).padding(6)
                    }
                }
                .frame(maxWidth: .infinity).frame(height: 150).clipped()
                .overlay(alignment: .bottom) { Rectangle().fill(p.border.color).frame(height: 1) }
                .padding(.top, -10).padding(.leading, -14).padding(.trailing, -30).padding(.bottom, 4)
                .task { thumb = await notes.picture(note.images[0]) }
            }
            if !note.title.isEmpty {
                Text(note.title).font(theme.ui(15, .semibold)).foregroundStyle(p.fg.color)
            }
            body(p)
            tags(p)
        }
        .padding(.top, 10).padding(.bottom, 10).padding(.leading, 14).padding(.trailing, 30)
        .frame(maxWidth: .infinity, minHeight: 52, alignment: .topLeading)
        .background((tint.map { $0.mix(p.panel, 0.18) } ?? p.fg.alpha(0.03)).color, in: RoundedRectangle(cornerRadius: 8, style: .continuous))
        .overlay { RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder((tint.map { $0.mix(p.border, 0.30) } ?? p.border).color) }
        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
        .overlay {
            if selected { RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(p.red.color, lineWidth: 2).padding(-2) }
            else if fired {
                RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(p.red.alpha(0.55).color, lineWidth: 2).padding(-2)
                    .shadow(color: p.red.alpha(0.35).color, radius: 7)
            }
        }
        .overlay(alignment: .topTrailing) {
            if notes.select != nil {
                CheckBox(on: selected).padding(8)
            } else if note.pinned {
                Button { Task { await notes.saveFields(note, ["pinned": false]) } } label: {
                    Icon("pin", size: 12, color: p.red.color).frame(width: 22, height: 22)
                        .background(p.red.mix(p.bg, 0.12).color, in: Circle())
                        .overlay(Circle().strokeBorder(p.red.mix(p.border, 0.45).color))
                }
                .buttonStyle(.plain).padding(6)
            }
        }
        .overlay(alignment: drop == true ? .top : .bottom) {
            if drop != nil { Rectangle().fill(p.red.color).frame(height: 3).offset(y: drop == true ? -5 : 5) }
        }
        .contentShape(Rectangle())
        .onTapGesture {
            if var s = notes.select { if s.contains(note.id) { s.remove(note.id) } else { s.insert(note.id) }; notes.select = s; return }
            chat.openNote(note)
        }
        .contextMenu {
            if notes.select == nil {
                Button { Task { await notes.saveFields(note, ["pinned": !note.pinned]) } } label: { Label(note.pinned ? "Unpin" : "Pin", systemImage: "pin") }
                Button { Task { await notes.saveFields(note, ["archived": !note.archived]) } } label: { Label(note.archived ? "Unarchive" : "Archive", systemImage: "archivebox") }
            }
        }
        // press and hold, then drag onto another card: it moves there (within its group)
        .draggable(note.id) {
            Text(note.title.isEmpty ? String(note.content.prefix(40)) : note.title).font(theme.ui(13)).padding(10)
                .background(p.panel.color, in: RoundedRectangle(cornerRadius: 8)).rotationEffect(.degrees(2))
        }
        .dropDestination(for: String.self) { ids, loc in
            let above = drop ?? true
            drop = nil
            guard let id = ids.first, id != note.id, let moved = notes.list.first(where: { $0.id == id }), moved.pinned == note.pinned else { return false }
            Task { await notes.move(moved, before: note, after: !above) }
            _ = loc
            return true
        } isTargeted: { over in drop = over ? true : nil }
        .transition(.opacity.combined(with: .offset(y: 10)))
    }

    /// noteBodyHtml: up to 40 lines; checklist lines as boxes you can tick, the rest as Markdown.
    @ViewBuilder private func body(_ p: Palette) -> some View {
        let parts = Self.parts(note.content)
        if !parts.isEmpty {
            VStack(alignment: .leading, spacing: 4) {
                ForEach(Array(parts.enumerated()), id: \.offset) { _, part in
                    switch part {
                    case .text(let t): MarkdownView(text: t, size: 14).foregroundStyle(p.fg.alpha(0.75).color)
                    case .task(let i, let done, let t):
                        HStack(alignment: .top, spacing: 6) {
                            CheckBox(on: done).padding(.top, 3)
                            Text(Markdown.inline(t, p, font: theme.ui(14), codeFont: theme.font(12, mono: true), base: p.fg.alpha(0.75)))
                                .strikethrough(done).opacity(done ? 0.55 : 1)
                        }
                        .padding(.bottom, 3)
                        .contentShape(Rectangle())
                        .onTapGesture {
                            if chat.notes.select != nil { return }
                            Task { await chat.notes.toggle(note, index: i, done: !done) }
                        }
                    }
                }
            }
            .frame(maxHeight: 240, alignment: .top).clipped()
        }
    }

    enum Part { case text(String), task(Int, Bool, String) }
    static func parts(_ content: String) -> [Part] {
        var out: [Part] = [], text: [String] = [], idx = 0
        func flush() { if !text.joined().trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { out.append(.text(text.joined(separator: "\n"))) }; text = [] }
        for line in content.components(separatedBy: "\n").prefix(40) {
            let ns = line as NSString
            guard let m = taskLine.firstMatch(in: line, range: NSRange(location: 0, length: ns.length)) else { text.append(line); continue }
            flush()
            out.append(.task(idx, ns.substring(with: m.range(at: 2)).lowercased() == "x", ns.substring(with: m.range(at: 3))))
            idx += 1
        }
        flush()
        return out
    }

    @ViewBuilder private func tags(_ p: Palette) -> some View {
        let overdue = (note.due ?? .distantFuture) < Date()
        if note.due != nil || note.total > 0 || note.shareToken != nil {
            HStack(spacing: 4) {
                if let due = note.due {
                    let c = overdue ? p.colorError : p.red
                    HStack(spacing: 4) {
                        Icon("bell", size: 10, color: c.color)
                        Text(dueLabel(due) + (note.repeatRule != "none" ? " · " + (repeatLabel[note.repeatRule] ?? "") : ""))
                    }
                    .tag(c, bg: c.alpha(overdue ? 0.18 : 0.12), theme)
                }
                if note.total > 0 { Text("\(note.done)/\(note.total)").tag(p.fg.alpha(0.7), bg: p.fg.alpha(0.08), theme) }
                if note.shareToken != nil {
                    HStack(spacing: 3) { Icon("link", size: 10, color: p.function.color); Text(note.shareMode == "edit" ? "can edit" : "shared") }
                        .tag(p.function, bg: p.function.alpha(0.14), theme)
                }
            }
        }
    }
}

private extension View {
    /// .nt-reminder / .nt-progress / .nt-shared: 9px, a pill.
    func tag(_ fg: RGB, bg: RGB, _ theme: ThemeStore) -> some View {
        font(theme.ui(9, .medium)).foregroundStyle(fg.color).padding(.horizontal, 7).padding(.vertical, 2)
            .background(bg.color, in: Capsule())
    }
}

/// The notebooks tab: the name box, then each notebook with its kernel's dot.
struct BooksList: View {
    @Environment(ThemeStore.self) private var theme
    @Environment(ChatModel.self) private var chat

    var body: some View {
        let p = theme.palette, books = chat.books
        VStack(alignment: .leading, spacing: 0) {
            QuickAdd(placeholder: "New notebook…", icon: "plus", input: true, action: { _ in }) { name in
                Task { if await books.make(name) { chat.closePane() } }
            }
            if books.list.isEmpty {
                Text(!books.loaded ? "loading…" : "No notebooks yet. Name one above, or ask in the chat: “make a notebook that charts data.csv”.")
                    .font(theme.ui(12)).foregroundStyle(p.fg.alpha(0.45).color).multilineTextAlignment(.center)
                    .frame(maxWidth: .infinity).padding(.vertical, 30).padding(.horizontal, 10)
            }
            ForEach(books.list) { n in
                Button { Task { await books.openBook(n.name); chat.closePane() } } label: {
                    HStack(spacing: 10) {
                        Icon("notebook", size: 16, color: p.red.color)
                        VStack(alignment: .leading, spacing: 1) {
                            Text(n.name).font(theme.ui(13, .semibold)).foregroundStyle(p.fg.color).lineLimit(1)
                            Text("\(n.cells) cell" + (n.cells == 1 ? "" : "s") + " · " + agoLabel(n.updated)).font(theme.ui(11)).foregroundStyle(p.fg.alpha(0.5).color)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        KernelDot(state: n.kernel)
                    }
                    .padding(.vertical, 10).padding(.horizontal, 12)
                    .box(p.fg.alpha(0.03).color, border: p.border.color, radius: 8)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .padding(.bottom, 8)
            }
        }
    }
}

/// .kdot: off (faint), idle (green), busy / starting (amber, pulsing), dead (red).
struct KernelDot: View {
    @Environment(ThemeStore.self) private var theme
    let state: String
    var body: some View {
        let p = theme.palette
        let c: RGB = state == "idle" ? p.colorSuccess : state == "busy" || state == "starting" ? p.colorWarning : state == "dead" ? p.colorError : p.fg.alpha(0.25)
        TimelineView(.animation(minimumInterval: 1 / 30, paused: !(state == "busy" || state == "starting"))) { ctx in
            let t = ctx.date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: 1)
            Circle().fill(c.color).frame(width: 8, height: 8)
                .opacity(state == "busy" || state == "starting" ? 0.85 + 0.15 * cos(2 * .pi * t) : 1)
        }
        .frame(width: 8, height: 8)
    }
}
