import SwiftUI
import PhotosUI

/// .theme-win chrome: the window over everything (backdrop rgba(0,0,0,.45)), var(--bg) (or a tint), 1px border,
/// radius 10, the head with its icon and title in red, tools, ×.
struct WinChrome<Tools: View, Content: View>: View {
    @Environment(ThemeStore.self) private var theme
    let icon: String
    let title: String
    var fill: RGB? = nil
    var maxWidth: CGFloat = 560
    let close: () -> Void
    @ViewBuilder var tools: Tools
    @ViewBuilder var content: Content
    @State private var shown = false

    var body: some View {
        let p = theme.palette
        ZStack {
            Color.black.opacity(0.45).ignoresSafeArea().onTapGesture(perform: close)
            VStack(alignment: .leading, spacing: 0) {
                HStack(spacing: 8) {
                    HStack(spacing: 6) {
                        Icon(icon, size: 14, color: p.red.color)
                        Text(title).font(theme.ui(14, .semibold)).foregroundStyle(p.red.color)
                    }
                    Spacer()
                    tools
                    Button(action: close) { Icon("x", size: 14, color: p.fg.alpha(0.58).color).frame(width: 28, height: 28) }
                        .buttonStyle(HoverTint(radius: 6))
                }
                .padding(.horizontal, 2).padding(.bottom, 6)
                content
            }
            .padding(10)
            .frame(maxWidth: maxWidth)
            .background { PanelBackground(fill: fill ?? p.bg, radius: 10) }
            .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(p.border.color))
            .shadow(color: .black.opacity(0.45), radius: 16, y: 8)
            .padding(.horizontal, 8).padding(.vertical, 12)
            .scaleEffect(shown ? 1 : 0.97).opacity(shown ? 1 : 0)
        }
        .onAppear { withAnimation(.easeOut(duration: 0.22)) { shown = true } }
    }
}

/// The note window (#noteWin): everything saves as you type (a moment after you stop), and when it closes.
struct NoteWindow: View {
    @Environment(ThemeStore.self) private var theme
    @Environment(ChatModel.self) private var chat
    @Bindable var draft: NoteDraft
    @FocusState private var focus: Field?
    enum Field { case title, body }
    @State private var photos: [PhotosPickerItem] = []
    @State private var confirmDelete = false
    @State private var drawing: DrawTarget? = nil
    @State private var gallery: Int? = nil
    @State private var versions: [JSON]? = nil
    @State private var version: (JSON, JSON)? = nil      // (the list entry, the full version)
    @State private var lastBody = ""

    struct DrawTarget: Identifiable { let id = UUID(); let from: String? }

    var body: some View {
        let p = theme.palette
        let tint = noteTint(draft.color, p)
        WinChrome(icon: "note", title: draft.id == nil ? "New note" : "Note", fill: tint.map { $0.mix(p.bg, 0.10) }, close: { Task { await chat.closeNote() } }) {
            Text(draft.state).font(theme.ui(10)).foregroundStyle(p.fg.alpha(0.45).color)
        } content: {
            VStack(alignment: .leading, spacing: 8) {
                TextField("", text: $draft.title, prompt: Text("Title").foregroundColor(p.faint.color))
                    .focused($focus, equals: .title).submitLabel(.next).onSubmit { focus = .body }
                    .font(theme.ui(16, .semibold)).foregroundStyle(p.fg.color).tint(p.red.color)
                    .padding(.vertical, 6).padding(.horizontal, 2)
                    .overlay(alignment: .bottom) { Rectangle().fill((focus == .title ? p.red : p.border).color).frame(height: 1) }
                    .onChange(of: draft.title) { _, _ in draft.queue() }
                switch draft.panel {
                case .body: bodyEditor(p)
                case .history: history(p)
                case .share: share(p)
                }
                pictures(p)
                if draft.showRemind { remind(p) }
                bar(p)
            }
            .padding(2)
        }
        .onAppear {
            lastBody = draft.content
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) { focus = draft.id != nil || !draft.title.isEmpty ? .body : .title }
        }
        .onChange(of: photos) { _, items in
            guard !items.isEmpty else { return }
            photos = []
            Task {
                for item in items {
                    guard let data = try? await item.loadTransferable(type: Data.self) else { continue }
                    if data.count > 10 * 1_048_576 { chat.toast("A picture is over 10 MB", .warning); continue }
                    let png = data.starts(with: [0x89, 0x50, 0x4E, 0x47])
                    let body = png ? data : (UIImage(data: data)?.jpegData(compressionQuality: 0.9) ?? data)
                    if let name = await chat.notes.upload(body, type: png ? "image/png" : "image/jpeg"), !draft.images.contains(name) { draft.images.append(name) }
                }
                draft.queue(0)
            }
        }
        .confirmationDialog("Delete this note? This can't be undone.", isPresented: $confirmDelete, titleVisibility: .visible) {
            Button("Delete", role: .destructive) { Task { await chat.deleteNote(draft) } }
        }
        .overlay { if let d = drawing { DrawWindow(from: d.from, draft: draft) { drawing = nil } } }
        .overlay { if let i = gallery { Gallery(names: draft.images, start: i, title: draft.title.isEmpty ? "Note" : draft.title) { gallery = nil } } }
    }

    // .nw-body: the text, 13px, line-height 1.55; Enter in a checklist line starts the next item
    private func bodyEditor(_ p: Palette) -> some View {
        TextField("", text: $draft.content, prompt: Text("Take a note…  (a line like “- [ ] milk” is a checklist item)").foregroundColor(p.faint.color), axis: .vertical)
            .focused($focus, equals: .body)
            .font(theme.ui(13)).foregroundStyle(p.fg.color).tint(p.red.color).lineSpacing(13 * 0.55)
            .lineLimit(9...18)
            .frame(minHeight: 180, alignment: .topLeading)
            .padding(.vertical, 8).padding(.horizontal, 2)
            .onChange(of: draft.content) { old, new in
                if let next = draft.continueChecklist(old: lastBody, new: new) { lastBody = next; draft.content = next }
                else { lastBody = new }
                draft.queue()
                _ = old
            }
    }

    // .nw-pics: 84px squares; tap: the gallery; ✎ draws on it, × takes it out
    @ViewBuilder private func pictures(_ p: Palette) -> some View {
        if !draft.images.isEmpty {
            FlowRow(spacing: 6) {
                ForEach(Array(draft.images.enumerated()), id: \.element) { i, name in
                    NotePicture(name: name).frame(width: 84, height: 84)
                        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                        .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(p.border.color))
                        .overlay(alignment: .topTrailing) {
                            HStack(spacing: 4) {
                                picButton { Icon("pencil", size: 11, color: .white) } action: { drawing = DrawTarget(from: name) }
                                picButton { Text("×").font(.system(size: 12)).foregroundStyle(.white) } action: {
                                    draft.images.removeAll { $0 == name }; draft.queue(0)
                                }
                            }
                            .padding(3)
                        }
                        .onTapGesture { gallery = i }
                }
            }
        }
    }

    private func picButton<L: View>(@ViewBuilder _ label: () -> L, action: @escaping () -> Void) -> some View {
        Button(action: action) { label().frame(width: 20, height: 20).background(.black.opacity(0.6), in: Circle()) }.buttonStyle(.plain)
    }

    // .nw-remind: 🔔 the date and time, how it repeats, Remove
    private func remind(_ p: Palette) -> some View {
        HStack(spacing: 6) {
            Icon("bell", size: 14, color: p.red.color)
            DatePicker("", selection: Binding(get: { draft.due ?? Date() }, set: { draft.due = $0; draft.queue(0) }))
                .labelsHidden().tint(p.red.color)
            Menu {
                ForEach(repeatChoices, id: \.0) { v, label in Button(label) { draft.repeatRule = v; draft.queue(0) } }
            } label: {
                Text(repeatChoices.first { $0.0 == draft.repeatRule }?.1 ?? "Once").font(theme.ui(12)).foregroundStyle(p.fg.color)
                    .padding(.horizontal, 6).frame(height: 28).box(p.bg.color, border: p.border.color, radius: 6)
            }
            Button("Remove") { draft.due = nil; draft.repeatRule = "none"; draft.showRemind = false; draft.queue(0) }
                .buttonStyle(PaneButtonStyle(height: 28, fontSize: 12))
        }
        .font(theme.ui(12))
    }

    // .nw-bar: the color dots, Checklist, Remind, Pin, Picture, Draw, History, Share · To chat, Archive, Delete
    private func bar(_ p: Palette) -> some View {
        let saved = draft.id != nil
        return VStack(spacing: 0) {
            Rectangle().fill(p.border.color).frame(height: 1).padding(.bottom, 8)
            FlowRow(spacing: 6) {
                HStack(spacing: 5) {
                    ForEach(noteColorDots, id: \.0) { name, hex in
                        let on = draft.color == name
                        Button { draft.color = name; draft.queue(0) } label: {
                            Circle().fill(hex.map { RGB(hex: $0).color } ?? .clear)
                                .overlay(Circle().strokeBorder(on ? p.fg.color : (hex == nil ? p.border.color : .clear), lineWidth: 2))
                                .frame(width: 16, height: 16)
                        }
                        .buttonStyle(.plain)
                    }
                }
                .frame(height: 28)
                barButton("checklist", "Checklist") { draft.toggleChecklist() }
                barButton("bell", "Remind", on: draft.due != nil) {
                    if !draft.showRemind {
                        draft.showRemind = true
                        if draft.due == nil {
                            var t = Date().addingTimeInterval(3600)
                            t = Calendar.current.date(bySetting: .minute, value: 0, of: t) ?? t
                            if t < Date() { t = t.addingTimeInterval(3600) }
                            draft.due = t; draft.queue(0)
                        }
                    } else { draft.showRemind = false }
                }
                barButton("pin", "Pin", on: draft.pinned) { draft.pinned.toggle(); draft.queue(0) }
                PhotosPicker(selection: $photos, maxSelectionCount: 10, matching: .images) {
                    HStack(spacing: 5) { Icon("image", size: 13, color: p.fg.color); Text("Picture") }
                }
                .buttonStyle(PaneButtonStyle())
                barButton("pencil", "Draw") { drawing = DrawTarget(from: nil) }
                if saved {
                    barButton("clock", "History", on: draft.panel == .history) { Task { await toggleHistory() } }
                    barButton("link", "Share", on: draft.shareToken != nil) {
                        draft.panel = draft.panel == .share ? .body : .share
                    }
                    barButton("send", "To chat") { Task { await chat.noteToChat(draft) } }
                    Button { Task { await chat.archiveNote(draft) } } label: { Icon("archive", size: 13, color: p.fg.color) }
                        .buttonStyle(PaneButtonStyle())
                    Button { confirmDelete = true } label: { Icon("trash", size: 13, color: p.fg.color) }
                        .buttonStyle(PaneButtonStyle(danger: true))
                }
            }
        }
    }

    private func barButton(_ icon: String, _ label: String, on: Bool = false, _ action: @escaping () -> Void) -> some View {
        let p = theme.palette
        return Button(action: action) {
            HStack(spacing: 5) { Icon(icon, size: 13, color: (on ? p.red : p.fg).color); Text(label) }
        }
        .buttonStyle(PaneButtonStyle(on: on))
    }

    // MARK: History: the note's earlier versions (you typing, the model, a shared link); look at one, put it back.

    private func toggleHistory() async {
        if draft.panel == .history { draft.panel = .body; return }
        await draft.save()
        guard let id = draft.id else { return }
        do { versions = try await chat.client.get("/v1/notes/" + id + "/versions").arr("data"); version = nil; draft.panel = .history }
        catch { chat.toast(error.localizedDescription, .error) }
    }

    private static let sourceLabel = ["you": "you", "model": "the model", "shared link": "shared link", "restore": "before a restore"]

    @ViewBuilder private func history(_ p: Palette) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 6) {
                if let (v, full) = version {
                    HStack(spacing: 8) {
                        Text("As it was " + dueLabel(Date(timeIntervalSince1970: v.num("at") ?? 0)).lowercased()).font(theme.ui(12, .bold)).foregroundStyle(p.fg.color)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        Button("All versions") { version = nil }.buttonStyle(PaneButtonStyle(height: 26, padX: 10))
                        Button("Restore this") { Task { await restore(v) } }.buttonStyle(PaneButtonStyle(height: 26, padX: 10, on: true))
                    }
                    Text(((full.str("title") ?? "").isEmpty ? "" : (full.str("title") ?? "") + "\n\n") + ((full.str("content") ?? "").isEmpty ? "(empty)" : full.str("content") ?? ""))
                        .font(theme.ui(13)).foregroundStyle(p.fg.color).lineSpacing(13 * 0.5).textSelection(.enabled)
                        .padding(10).frame(maxWidth: .infinity, alignment: .leading)
                        .box(.clear, border: p.border.color, radius: 8, dashed: true)
                    let imgs = full["images"] as? [String] ?? []
                    if !imgs.isEmpty {
                        FlowRow(spacing: 6) { ForEach(imgs, id: \.self) { NotePicture(name: $0).frame(width: 84, height: 84).clipShape(RoundedRectangle(cornerRadius: 8)) } }
                    }
                } else {
                    HStack(spacing: 8) {
                        Text("Earlier versions").font(theme.ui(12, .bold)).foregroundStyle(p.fg.color).frame(maxWidth: .infinity, alignment: .leading)
                        Button("Back to the note") { draft.panel = .body }.buttonStyle(PaneButtonStyle(height: 26, padX: 10))
                    }
                    if versions?.isEmpty ?? true {
                        Text("No earlier versions yet: they come as you change the note.").font(theme.ui(12)).foregroundStyle(p.fg.alpha(0.45).color)
                            .multilineTextAlignment(.center).frame(maxWidth: .infinity).padding(.vertical, 30)
                    }
                    ForEach(Array((versions ?? []).enumerated()), id: \.offset) { _, v in
                        Button { Task { await showVersion(v) } } label: { versionRow(v, p) }.buttonStyle(.plain)
                    }
                }
            }
        }
        .frame(minHeight: 180, maxHeight: UIScreen.main.bounds.height * 0.46)
        .fixedSize(horizontal: false, vertical: true)
    }

    private func versionRow(_ v: JSON, _ p: Palette) -> some View {
        let src = v.str("source") ?? "you"
        let c: RGB? = src == "model" ? p.red : src == "shared link" ? p.function : nil
        let n = Int(v.num("images") ?? 0)
        let title: String = v.str("title") ?? "", pv: String = v.str("preview") ?? ""
        let badgeFg: RGB = c ?? p.fg.alpha(0.6)
        let badgeBg: RGB = c?.alpha(0.15) ?? p.fg.alpha(0.10)
        let when: String = dueLabel(Date(timeIntervalSince1970: v.num("at") ?? 0))
        let pics: String = n > 0 ? "  · \(n) picture" + (n > 1 ? "s" : "") : ""
        let line: String = (title.isEmpty ? "" : title + " — ") + (pv.isEmpty ? "(empty)" : pv) + pics
        let label: String = Self.sourceLabel[src] ?? src
        return VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 6) {
                Text(when)
                Text(label).font(theme.ui(9)).foregroundStyle(badgeFg.color)
                    .padding(.horizontal, 6).padding(.vertical, 1).background(badgeBg.color, in: Capsule())
            }
            .font(theme.ui(11)).foregroundStyle(p.fg.alpha(0.6).color)
            Text(line).font(theme.ui(12)).foregroundStyle(p.fg.color).lineLimit(1)
        }
        .padding(.vertical, 8).padding(.horizontal, 10).frame(maxWidth: .infinity, alignment: .leading)
        .box(p.panel.color, border: p.border.color, radius: 8)
    }

    private func showVersion(_ v: JSON) async {
        guard let id = draft.id, let vid = v.str("id") else { return }
        do { version = (v, try await chat.client.get("/v1/notes/" + id + "/versions/" + vid)) }
        catch { chat.toast(error.localizedDescription, .error) }
    }

    private func restore(_ v: JSON) async {
        guard let id = draft.id, let vid = v.str("id") else { return }
        do {
            let n = Note(try await chat.client.post("/v1/notes/" + id + "/versions/" + vid + "/restore", ["base_updated_at": draft.updatedAt]))
            chat.notes.replace(n)
            chat.openNote(n)
            chat.toast("Restored. The note as it was just before is in its history too.", .success)
        } catch { chat.toast(error.localizedDescription, .error) }
    }

    // MARK: Share: a link that opens the note without the API key (to view, or to edit), until you turn it off.

    private var shareURL: String { chat.client.url("/n/" + (draft.shareToken ?? "")).absoluteString }

    @ViewBuilder private func share(_ p: Palette) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            if draft.shareToken == nil {
                FlowRow(spacing: 6) {
                    Text("Share with a link").font(theme.ui(12, .bold)).foregroundStyle(p.fg.color).frame(height: 28)
                    Button("Anyone with the link can view") { Task { await setShare("view") } }.buttonStyle(PaneButtonStyle(padX: 10))
                    Button("…can edit") { Task { await setShare("edit") } }.buttonStyle(PaneButtonStyle(padX: 10))
                }
                Text("The link opens just this note, without your API key. It works for whoever can reach this nanocode server (on your network, or through a tunnel if you expose it). You can turn it off anytime.")
                    .font(theme.ui(11)).foregroundStyle(p.fg.alpha(0.55).color).lineSpacing(11 * 0.45)
            } else {
                HStack(spacing: 6) {
                    Text(shareURL).font(theme.ui(12)).foregroundStyle(p.fg.color).lineLimit(1).truncationMode(.middle)
                        .padding(.horizontal, 8).frame(height: 28).frame(maxWidth: .infinity, alignment: .leading)
                        .box(p.bg.color, border: p.border.color, radius: 6).textSelection(.enabled)
                    Button("Copy link") { UIPasteboard.general.string = shareURL; chat.toast("Link copied", .success) }.buttonStyle(PaneButtonStyle(padX: 10))
                    Button("Open") { if let u = URL(string: shareURL) { UIApplication.shared.open(u) } }.buttonStyle(PaneButtonStyle(padX: 10))
                }
                HStack(spacing: 6) {
                    Button("View only") { Task { await setShare("view") } }.buttonStyle(PaneButtonStyle(padX: 10, on: draft.shareMode == "view"))
                    Button("Can edit") { Task { await setShare("edit") } }.buttonStyle(PaneButtonStyle(padX: 10, on: draft.shareMode == "edit"))
                    Spacer()
                    Button("Stop sharing") { Task { await stopSharing() } }.buttonStyle(PaneButtonStyle(padX: 10, danger: true))
                }
                Text("Whoever has the link sees this note as it is now" + (draft.shareMode == "edit" ? ", and can change its text and tick its checklist (each change is in the history)." : "."))
                    .font(theme.ui(11)).foregroundStyle(p.fg.alpha(0.55).color).lineSpacing(11 * 0.45)
            }
        }
        .padding(10).frame(maxWidth: .infinity, alignment: .leading)
        .box(p.panel.color, border: p.border.color, radius: 8)
    }

    private func setShare(_ mode: String) async {
        await draft.save()
        guard let id = draft.id else { return }
        do {
            let n = Note(try await chat.client.post("/v1/notes/" + id + "/share", ["mode": mode]))
            draft.shareToken = n.shareToken; draft.shareMode = n.shareMode; draft.updatedAt = n.updatedAt
            chat.notes.replace(n)
        } catch { chat.toast(error.localizedDescription, .error) }
    }

    private func stopSharing() async {
        guard let id = draft.id else { return }
        do {
            let n = Note(try await chat.client.call("DELETE", "/v1/notes/" + id + "/share"))
            draft.shareToken = nil; draft.shareMode = nil; draft.updatedAt = n.updatedAt
            chat.notes.replace(n)
            chat.toast("The link doesn't work any more", .success)
        } catch { chat.toast(error.localizedDescription, .error) }
    }
}

/// A note's picture (fetched with the key, kept for the session); white under it, as the page's .nw-pic.
struct NotePicture: View {
    @Environment(ChatModel.self) private var chat
    let name: String
    var fit = false
    @State private var image: UIImage?
    var body: some View {
        ZStack {
            if !fit { Color.white }
            if let image {
                if fit { Image(uiImage: image).resizable().scaledToFit() } else { Image(uiImage: image).resizable().scaledToFill() }
            }
        }
        .clipped()
        .task(id: name) { image = await chat.notes.picture(name) }
    }
}

/// #gallery: a picture over everything, ‹ › between them, its name and number at the top, download and ×.
struct Gallery: View {
    @Environment(ChatModel.self) private var chat
    var names: [String] = []
    var images: [UIImage] = []
    var start = 0
    var title = ""
    let close: () -> Void
    @State private var i = 0
    @State private var current: UIImage?

    private var count: Int { images.isEmpty ? names.count : images.count }

    var body: some View {
        ZStack {
            Color.black.opacity(0.9).ignoresSafeArea().onTapGesture(perform: close)
            Group {
                if let img = images.isEmpty ? nil : images[i] { Image(uiImage: img).resizable().scaledToFit() }
                else if !names.isEmpty { NotePicture(name: names[i], fit: true) }
            }
            .clipShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
            .shadow(color: .black.opacity(0.5), radius: 16, y: 8)
            .padding(.top, 52).padding(.horizontal, 8).padding(.bottom, 12)
            .gesture(DragGesture(minimumDistance: 30).onEnded { v in
                if v.translation.width < -40, i < count - 1 { i += 1 } else if v.translation.width > 40, i > 0 { i -= 1 }
            })
            VStack {
                HStack(spacing: 10) {
                    Text(title + " · picture \(i + 1)").lineLimit(1).frame(maxWidth: .infinity, alignment: .leading)
                    Text("\(i + 1) / \(count)").foregroundStyle(.white.opacity(0.55)).monospacedDigit()
                    gbtn("download") { Task { await download() } }
                    gbtn("x", action: close)
                }
                .font(.system(size: 12)).foregroundStyle(.white.opacity(0.85))
                .padding(.vertical, 12).padding(.horizontal, 16)
                Spacer()
            }
            HStack {
                if i > 0 { gbtn("down", size: 40, rotate: 90) { i -= 1 }.opacity(0.8) }
                Spacer()
                if i < count - 1 { gbtn("down", size: 40, rotate: -90) { i += 1 }.opacity(0.8) }
            }
            .padding(.horizontal, 12)
        }
        .onAppear { i = min(start, max(0, count - 1)) }
        .transition(.opacity)
    }

    private func gbtn(_ icon: String, size: CGFloat = 36, rotate: Double = 0, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Icon(icon, size: 16, color: .white.opacity(0.85)).rotationEffect(.degrees(rotate))
                .frame(width: size, height: size).background(.black.opacity(0.45), in: Circle())
        }
        .buttonStyle(.plain)
    }

    private func download() async {
        let img = images.isEmpty ? await chat.notes.picture(names[i]) : images[i]
        guard let img else { return }
        UIImageWriteToSavedPhotosAlbum(img, nil, nil, nil)
        chat.toast("Saved to Photos", .success)
    }
}

/// The drawing window (#drawWin): pens, sizes, an eraser; saved as a picture of the note (drawing on a picture
/// starts from it, and replaces it).
struct DrawWindow: View {
    @Environment(ThemeStore.self) private var theme
    @Environment(ChatModel.self) private var chat
    let from: String?
    let draft: NoteDraft
    let close: () -> Void
    struct Stroke { var points: [CGPoint]; var color: Color; var width: CGFloat }
    @State private var strokes: [Stroke] = []
    @State private var current: Stroke? = nil
    @State private var pen = "#1b1d21"
    @State private var size: CGFloat = 4
    @State private var eraser = false
    @State private var base: UIImage? = nil
    @State private var canvasSize = CGSize(width: 1200, height: 800)
    private static let pens = ["#1b1d21", "#e5534b", "#e8913a", "#e5c07b", "#3fb950", "#2f81f7", "#a371f7", "#ffffff"]

    var body: some View {
        let p = theme.palette
        WinChrome(icon: "pencil", title: "Drawing", maxWidth: 820, close: close) {
            EmptyView()
        } content: {
            VStack(alignment: .leading, spacing: 8) {
                FlowRow(spacing: 6) {
                    ForEach(Self.pens, id: \.self) { c in
                        Button { pen = c; eraser = false } label: {
                            Circle().fill(RGB(hex: c).color).frame(width: 22, height: 22)
                                .overlay(Circle().strokeBorder(!eraser && pen == c ? p.fg.color : .clear, lineWidth: 2))
                        }
                        .buttonStyle(.plain)
                    }
                    ForEach([CGFloat(2), 4, 9, 18], id: \.self) { z in
                        Button { size = z } label: { Circle().fill(.primary).frame(width: min(z, 14), height: min(z, 14)).frame(width: 28 - 18) }
                            .buttonStyle(PaneButtonStyle(on: size == z))
                    }
                    Button("Eraser") { eraser.toggle() }.buttonStyle(PaneButtonStyle(padX: 10, on: eraser))
                }
                pad
                HStack(spacing: 6) {
                    Button { if !strokes.isEmpty { strokes.removeLast() } } label: { HStack(spacing: 4) { Icon("undo", size: 13, color: p.fg.color); Text("Undo") } }
                        .buttonStyle(PaneButtonStyle(padX: 10))
                    Button("Clear") { strokes = []; base = nil }.buttonStyle(PaneButtonStyle(padX: 10))
                    Spacer()
                    Button("Cancel", action: close).buttonStyle(PaneButtonStyle(padX: 10))
                    Button("Save drawing") { Task { await save() } }.buttonStyle(PaneButtonStyle(padX: 10, on: true))
                }
            }
        }
        .task {
            if let from, let img = await chat.notes.picture(from) {
                base = img
                let w = min(2400, img.size.width * img.scale)
                canvasSize = CGSize(width: w, height: (img.size.height * img.scale) * w / (img.size.width * img.scale))
            }
        }
    }

    private var pad: some View {
        let p = theme.palette
        return GeometryReader { g in
            let scale = g.size.width / canvasSize.width
            Canvas { ctx, sz in
                ctx.fill(Path(CGRect(origin: .zero, size: sz)), with: .color(.white))
                if let base { ctx.draw(Image(uiImage: base), in: CGRect(origin: .zero, size: sz)) }
                for s in strokes + (current.map { [$0] } ?? []) { draw(s, in: &ctx, scale: scale) }
            }
            .gesture(DragGesture(minimumDistance: 0).onChanged { v in
                let pt = CGPoint(x: v.location.x / scale, y: v.location.y / scale)
                if current == nil { current = Stroke(points: [pt], color: eraser ? .white : RGB(hex: pen).color, width: (eraser ? size * 3 : size) / scale) }
                else { current?.points.append(pt) }
            }.onEnded { _ in if let c = current { strokes.append(c) }; current = nil })
        }
        .aspectRatio(canvasSize.width / canvasSize.height, contentMode: .fit)
        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(p.border.color))
    }

    private func draw(_ s: Stroke, in ctx: inout GraphicsContext, scale: CGFloat) {
        var path = Path()
        guard let first = s.points.first else { return }
        path.move(to: CGPoint(x: first.x * scale, y: first.y * scale))
        for pt in s.points.dropFirst() { path.addLine(to: CGPoint(x: pt.x * scale, y: pt.y * scale)) }
        if s.points.count == 1 { path.addLine(to: CGPoint(x: first.x * scale + 0.01, y: first.y * scale)) }
        ctx.stroke(path, with: .color(s.color), style: StrokeStyle(lineWidth: s.width * scale, lineCap: .round, lineJoin: .round))
    }

    private func save() async {
        let size = canvasSize
        let renderer = UIGraphicsImageRenderer(size: size, format: { let f = UIGraphicsImageRendererFormat(); f.scale = 1; return f }())
        let img = renderer.image { r in
            UIColor.white.setFill(); r.fill(CGRect(origin: .zero, size: size))
            base?.draw(in: CGRect(origin: .zero, size: size))
            for s in strokes {
                let path = UIBezierPath()
                guard let first = s.points.first else { continue }
                path.move(to: first)
                for pt in s.points.dropFirst() { path.addLine(to: pt) }
                if s.points.count == 1 { path.addLine(to: CGPoint(x: first.x + 0.01, y: first.y)) }
                path.lineWidth = s.width; path.lineCapStyle = .round; path.lineJoinStyle = .round
                UIColor(s.color).setStroke(); path.stroke()
            }
        }
        guard let data = img.pngData(), let name = await chat.notes.upload(data, type: "image/png") else { return }
        if let from, let i = draft.images.firstIndex(of: from) { draft.images[i] = name }
        else if !draft.images.contains(name) { draft.images.append(name) }
        draft.queue(0)
        close()
        chat.toast("Drawing saved in the note", .success)
    }
}
