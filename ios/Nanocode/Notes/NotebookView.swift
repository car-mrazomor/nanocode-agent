import SwiftUI

/// #nbView: an open notebook in place of the chat: the bar (← Chat, its name, the kernel, Python, Run all, stop,
/// restart, shut down, delete), the setup note when Jupyter is missing, then the cells.
struct NotebookView: View {
    @Environment(ThemeStore.self) private var theme
    @Environment(ChatModel.self) private var chat
    @Bindable var doc: NBDoc
    @State private var renaming = false
    @State private var newName = ""
    @State private var confirm: Confirm? = nil
    @State private var pythons: [JSON]? = nil
    @State private var gallery: (images: [UIImage], start: Int)? = nil
    enum Confirm: String, Identifiable { case restart, shutdown, delete; var id: String { rawValue } }

    var body: some View {
        let p = theme.palette, books = chat.books
        VStack(spacing: 0) {
            bar(p)
            if setupMissing || books.setupNote != nil { setup(p) }
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(Array(doc.cells.enumerated()), id: \.element.id) { i, c in
                        CellView(cell: c, index: i, gallery: { imgs, at in gallery = (imgs, at) })
                        addBar(at: i + 1)
                    }
                }
                .padding(.horizontal, 12).padding(.top, 12).padding(.bottom, 40)
            }
            .scrollDismissesKeyboard(.interactively)
        }
        .overlay { if let g = gallery { Gallery(images: g.images, start: g.start, title: doc.name + " · figure") { gallery = nil } } }
        .confirmationDialog(confirmText, isPresented: Binding(get: { confirm != nil }, set: { if !$0 { confirm = nil } }), titleVisibility: .visible) {
            Button(confirm == .delete ? "Delete" : confirm == .restart ? "Restart" : "Shut down", role: .destructive) {
                let what = confirm
                Task {
                    switch what {
                    case .delete: await books.delete()
                    case .restart: await books.action("restart")
                    case .shutdown: await books.action("shutdown")
                    case nil: break
                    }
                }
            }
        }
        .alert("Rename", isPresented: $renaming) {
            TextField("Name", text: $newName)
            Button("Rename") { Task { await books.rename(newName.trimmingCharacters(in: .whitespaces)) } }
            Button("Cancel", role: .cancel) {}
        }
    }

    private var confirmText: String {
        switch confirm {
        case .restart: return "Restart the kernel? Its variables are forgotten."
        case .shutdown: return "Shut down the kernel? Its variables are forgotten; a new one starts when you run a cell."
        case .delete: return "Delete the notebook “" + doc.name + "”? This can't be undone."
        case nil: return ""
        }
    }

    private var setupMissing: Bool { !doc.jupyterClient || !doc.python.bool("ipykernel") }

    // .nb-bar: wraps on a phone; there the kernel's word and the + Code / + Text buttons are left out (the dot and the
    // + under the cells do it)
    private func bar(_ p: Palette) -> some View {
        let books = chat.books, k = doc.kernelState
        let py = (doc.python.str("version") ?? "?").split(separator: ".").prefix(2).joined(separator: ".")
        return VStack(spacing: 0) {
            FlowRow(spacing: 6) {
                Button("← Chat") { books.close() }.buttonStyle(PaneButtonStyle(fontSize: 12, padX: 10))
                Button { newName = doc.name; renaming = true } label: {
                    Text(doc.name).font(theme.font(14, .semibold)).foregroundStyle(p.fg.color).lineLimit(1).frame(maxWidth: 200)
                        .padding(.horizontal, 6).frame(height: 28)
                }
                .buttonStyle(HoverTint(radius: 6))
                KernelDot(state: k).frame(height: 28)
                Menu {
                    Section("Python for this project's notebooks") {
                        ForEach(Array((pythons ?? []).enumerated()), id: \.offset) { _, py in
                            Button {
                                Task { await books.choosePython(py) }
                            } label: {
                                Text(((py.str("path") == doc.python.str("path")) ? "● " : "") + (py.str("label") ?? "") + " " + (py.str("version") ?? ""))
                                Text(py.bool("ipykernel") ? (py.str("path") ?? "") : "needs setup · " + (py.str("path") ?? ""))
                            }
                        }
                    }
                } label: {
                    HStack(spacing: 5) { Icon("cpu", size: 13, color: p.fg.color); Text("Python " + py) }
                        .font(theme.font(12)).foregroundStyle(p.fg.color).padding(.horizontal, 10).frame(height: 28)
                        .box(p.bg.color, border: p.border.color, radius: 6)
                }
                .onAppear { Task { pythons = await books.pythons() } }
                Button { books.runAll() } label: { HStack(spacing: 5) { Icon("play", size: 13, color: p.fg.color); Text("Run all") } }
                    .buttonStyle(PaneButtonStyle(fontSize: 12, padX: 10))
                icoButton("stop") { Task { await books.action("interrupt") } }
                icoButton("reset") { confirm = .restart }
                icoButton("power") { confirm = .shutdown }.disabled(k == "off" || k == "dead")
                icoButton("trash", danger: true) { confirm = .delete }
            }
            .padding(.horizontal, 12).padding(.top, 6).padding(.bottom, 8)
            Rectangle().fill(p.border.color).frame(height: 1)
        }
    }

    private func icoButton(_ icon: String, danger: Bool = false, _ action: @escaping () -> Void) -> some View {
        Button(action: action) { Icon(icon, size: 13, color: theme.palette.fg.color).frame(width: 28) }
            .buttonStyle(PaneButtonStyle(fontSize: 12, padX: 0, danger: danger))
    }

    // .nb-setup: what Jupyter needs, and the button that installs it
    private func setup(_ p: Palette) -> some View {
        let books = chat.books
        var missing: [String] = []
        if !doc.jupyterClient { missing.append("jupyter_client in nanocode's Python") }
        if !doc.python.bool("ipykernel") { missing.append("ipykernel in " + (doc.python.str("path") ?? "the notebook's Python")) }
        return HStack(spacing: 10) {
            Text(books.setupNote ?? ("Notebooks run on Jupyter. Set up installs " + missing.joined(separator: " and ") + " with pip (once)."))
                .font(theme.font(12)).foregroundStyle(p.fg.color).lineSpacing(12 * 0.5).frame(maxWidth: .infinity, alignment: .leading)
            Button(books.setupBusy ? "Installing…" : books.setupNote?.hasPrefix("Setup failed") == true ? "Try again" : "Set up") { Task { await books.setup() } }
                .buttonStyle(PaneButtonStyle(fontSize: 12, padX: 12)).disabled(books.setupBusy)
        }
        .padding(.vertical, 10).padding(.horizontal, 12)
        .box(p.colorWarning.mix(p.panel, 0.08).color, border: p.colorWarning.mix(p.border, 0.5).color, radius: 8)
        .padding(.horizontal, 12).padding(.top, 10)
    }

    // .nb-add: + Code · + Text between the cells
    private func addBar(at: Int) -> some View {
        HStack(spacing: 6) {
            Button("+ Code") { chat.books.insert(at: at, kind: "code") }
            Button("+ Text") { chat.books.insert(at: at, kind: "markdown") }
        }
        .buttonStyle(PaneButtonStyle(height: 22, fontSize: 11, radius: 11, padX: 10))
        .frame(maxWidth: .infinity)
        .padding(.leading, 38).padding(.top, -4).padding(.bottom, 6)
    }
}

/// .nb-cell: [n] on the left, the code (or the text's Markdown), its outputs, and the cell's tools when selected.
struct CellView: View {
    @Environment(ThemeStore.self) private var theme
    @Environment(ChatModel.self) private var chat
    @Bindable var cell: NBCell
    let index: Int
    let gallery: ([UIImage], Int) -> Void

    var body: some View {
        let p = theme.palette, books = chat.books
        let sel = books.sel == index
        let running = books.runningId == cell.id, queued = books.queued.contains(cell.id)
        HStack(alignment: .top, spacing: 8) {
            Text(cell.kind == "code" ? "[" + (running || queued ? "*" : cell.count.map(String.init) ?? " ") + "]" : "")
                .font(theme.font(11, mono: true)).foregroundStyle((running ? p.colorWarning : p.fg.alpha(0.45)).color)
                .frame(width: 30, alignment: .trailing).padding(.top, 9)
            VStack(alignment: .leading, spacing: 6) {
                if cell.kind == "markdown" && books.editing != cell.id {
                    Group {
                        if cell.source.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                            Text("Empty text cell · double-tap to write").italic().foregroundStyle(p.fg.alpha(0.4).color).font(theme.font(15))
                        } else { MarkdownView(text: cell.source, size: 15, plainHeadings: true) }
                    }
                    .padding(.vertical, 6).padding(.horizontal, 4).frame(maxWidth: .infinity, minHeight: 28, alignment: .leading)
                    .contentShape(Rectangle())
                    .onTapGesture(count: 2) { books.editing = cell.id; books.sel = index }
                    .onTapGesture { books.sel = index }
                } else {
                    CodeEditor(text: $cell.source, lang: cell.kind == "code" ? "py" : nil, palette: p, focused: books.editing == cell.id,
                               onFocus: { books.sel = index },
                               onChange: { books.changed() },
                               onBlur: { if cell.kind == "markdown" && books.editing == cell.id { books.editing = nil } })
                        .frame(maxWidth: .infinity, minHeight: 37, alignment: .topLeading)
                        .background(p.hlBg.color, in: RoundedRectangle(cornerRadius: 8, style: .continuous))
                        .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder((sel ? p.red.mix(p.border, 0.55) : p.border).color))
                }
                if cell.kind == "code" && !cell.outputs.isEmpty {
                    VStack(alignment: .leading, spacing: 4) {
                        ForEach(Array(cell.outputs.enumerated()), id: \.offset) { _, o in output(o, p) }
                    }
                }
            }
        }
        .padding(.vertical, 4)
        .background(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(sel ? p.red.mix(p.border, 0.45).color : .clear))
        .overlay(alignment: .topTrailing) { if sel { tools(p).offset(y: -10).padding(.trailing, 8) } }
        .padding(.bottom, 10)
        .contentShape(Rectangle())
        .onTapGesture { books.sel = index }
    }

    // .nb-tools: ▶ run, ↑ ↓, M↓ / Py, delete
    private func tools(_ p: Palette) -> some View {
        let books = chat.books
        return HStack(spacing: 2) {
            if cell.kind == "code" { tool { Icon("play", size: 13, color: p.colorSuccess.color) } action: { books.run([cell.id]) } }
            tool { Icon("up", size: 13, color: p.fg.color) } action: { books.move(index, by: -1) }
            tool { Icon("up", size: 13, color: p.fg.color).rotationEffect(.degrees(180)) } action: { books.move(index, by: 1) }
            tool { Text(cell.kind == "code" ? "M↓" : "Py").font(theme.font(11, .semibold)).foregroundStyle(p.fg.alpha(0.65).color).padding(.horizontal, 6) } action: { books.flip(cell) }
            tool { Icon("trash", size: 13, color: p.fg.color) } action: { books.remove(index) }
        }
        .padding(2)
        .background(p.panel.color, in: RoundedRectangle(cornerRadius: 7, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 7, style: .continuous).strokeBorder(p.border.color))
        .shadow(color: .black.opacity(0.25), radius: 4, y: 2)
    }

    private func tool<L: View>(@ViewBuilder _ label: () -> L, action: @escaping () -> Void) -> some View {
        Button(action: action) { label().frame(minWidth: 26, minHeight: 24) }.buttonStyle(HoverTint(radius: 5))
    }

    /// outputEl: a stream (stderr in red), an error's traceback, a picture, rich HTML (as text), or plain text.
    @ViewBuilder private func output(_ o: JSON, _ p: Palette) -> some View {
        let font = theme.font(12.5, mono: true), bold = theme.font(12.5, .bold, mono: true)
        switch o.str("output_type") {
        case "stream":
            let t = (o.str("text") ?? "").replacingOccurrences(of: #"\n$"#, with: "", options: .regularExpression)
            Text(ANSI.attributed(t, p, font: font, boldFont: bold))
                .foregroundStyle((o.str("name") == "stderr" ? p.colorError.mix(p.fg, 0.8) : p.fg).color)
                .lineSpacing(12.5 * 0.45).textSelection(.enabled).padding(.horizontal, 10).padding(.vertical, 2)
                .frame(maxWidth: .infinity, alignment: .leading)
        case "error":
            let tb = (o["traceback"] as? [String]) ?? []
            Text(tb.isEmpty ? AttributedString((o.str("ename") ?? "Error") + ": " + (o.str("evalue") ?? "")) : ANSI.attributed(tb.joined(separator: "\n"), p, font: font, boldFont: bold))
                .font(font).foregroundStyle(p.fg.color).textSelection(.enabled)
                .padding(.vertical, 6).padding(.horizontal, 10).frame(maxWidth: .infinity, alignment: .leading)
                .background(p.colorError.alpha(0.08).color, in: RoundedRectangle(cornerRadius: 6))
                .overlay(alignment: .leading) { Rectangle().fill(p.colorError.color).frame(width: 3) }
        default:
            if let img = Self.image(o.str("image")) {
                Image(uiImage: img).resizable().scaledToFit().frame(maxWidth: img.size.width)
                    .background(Color.white).clipShape(RoundedRectangle(cornerRadius: 6))
                    .onTapGesture {
                        let all = chat.books.open?.cells.flatMap { $0.outputs.compactMap { Self.image($0.str("image")) } } ?? [img]
                        gallery(all, all.firstIndex { $0 === img } ?? 0)
                    }
            } else if let html = o.str("html") ?? o.str("svg"), let rich = Self.html(html, p) {
                ScrollView(.horizontal) { Text(rich).textSelection(.enabled) }
            } else {
                let t = o.str("text") ?? ((o["json"]).flatMap { try? JSONSerialization.data(withJSONObject: $0, options: [.prettyPrinted]) }.flatMap { String(data: $0, encoding: .utf8) } ?? "")
                Text(ANSI.attributed(t, p, font: font, boldFont: bold)).foregroundStyle(p.fg.color).textSelection(.enabled)
                    .padding(.horizontal, 10).padding(.vertical, 2).frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }

    private static var images: [String: UIImage] = [:]
    static func image(_ dataURL: String?) -> UIImage? {
        guard let s = dataURL, let comma = s.firstIndex(of: ",") else { return nil }
        if let img = images[s] { return img }
        guard let data = Data(base64Encoded: String(s[s.index(after: comma)...])), let img = UIImage(data: data) else { return nil }
        images[s] = img
        return img
    }

    /// A table or other HTML a cell showed, drawn natively (the server has made it safe: no scripts).
    static func html(_ html: String, _ p: Palette) -> AttributedString? {
        let css = "<style>body{font-family:-apple-system;font-size:12px;color:\(p.fg.hex)} table{border-collapse:collapse} td,th{border:1px solid \(p.border.hex);padding:2px 6px}</style>"
        guard let data = (css + html).data(using: .utf8),
              let ns = try? NSAttributedString(data: data, options: [.documentType: NSAttributedString.DocumentType.html, .characterEncoding: String.Encoding.utf8.rawValue], documentAttributes: nil)
        else { return nil }
        return try? AttributedString(ns, including: \.uiKit)
    }
}

/// .nb-code: the cell's text, colored as you type (Python), 13px with line-height 1.5; Tab indents four spaces,
/// a new line keeps the indent (one more after a ":").
struct CodeEditor: UIViewRepresentable {
    @Binding var text: String
    let lang: String?
    let palette: Palette
    var focused = false
    var onFocus: () -> Void = {}
    var onChange: () -> Void = {}
    var onBlur: () -> Void = {}

    func makeUIView(context: Context) -> UITextView {
        let v = UITextView()
        v.delegate = context.coordinator
        v.isScrollEnabled = false
        v.backgroundColor = .clear
        v.textContainerInset = UIEdgeInsets(top: 8, left: 12, bottom: 8, right: 12)
        v.textContainer.lineFragmentPadding = 0
        v.autocapitalizationType = .none
        v.autocorrectionType = .no
        v.smartQuotesType = .no
        v.smartDashesType = .no
        v.spellCheckingType = .no
        v.keyboardType = .asciiCapable
        v.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        paint(v)
        if focused { DispatchQueue.main.async { v.becomeFirstResponder() } }
        return v
    }

    func updateUIView(_ v: UITextView, context: Context) {
        context.coordinator.parent = self
        if v.text != text { paint(v) }
    }

    func sizeThatFits(_ proposal: ProposedViewSize, uiView: UITextView, context: Context) -> CGSize? {
        let w = proposal.width ?? 300
        return CGSize(width: w, height: uiView.sizeThatFits(CGSize(width: w, height: .greatestFiniteMagnitude)).height)
    }

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    fileprivate func paint(_ v: UITextView) {
        let sel = v.selectedRange
        v.attributedText = Self.colored(text, lang: lang, palette)
        v.typingAttributes = Self.base(palette)
        v.tintColor = UIColor(palette.fg.color)
        if sel.location + sel.length <= (text as NSString).length { v.selectedRange = sel }
    }

    static func base(_ p: Palette) -> [NSAttributedString.Key: Any] {
        let style = NSMutableParagraphStyle()
        style.minimumLineHeight = 13 * 1.5; style.maximumLineHeight = 13 * 1.5
        return [.font: UIFont.monospacedSystemFont(ofSize: 13, weight: .regular), .foregroundColor: UIColor(p.hlFg.color), .paragraphStyle: style]
    }

    static func colored(_ text: String, lang: String?, _ p: Palette) -> NSAttributedString {
        let a = NSMutableAttributedString(string: text, attributes: base(p))
        guard lang != nil else { return a }
        for (range, color, italic) in Highlight.spans(text, lang: lang, p) {
            a.addAttribute(.foregroundColor, value: UIColor(color.color), range: range)
            if italic {
                let f = UIFont.monospacedSystemFont(ofSize: 13, weight: .regular)
                a.addAttribute(.font, value: UIFont(descriptor: f.fontDescriptor.withSymbolicTraits(.traitItalic) ?? f.fontDescriptor, size: 13), range: range)
            }
        }
        return a
    }

    final class Coordinator: NSObject, UITextViewDelegate {
        var parent: CodeEditor
        init(_ p: CodeEditor) { parent = p }

        func textViewDidBeginEditing(_ textView: UITextView) { parent.onFocus() }
        func textViewDidEndEditing(_ textView: UITextView) { parent.onBlur() }

        func textView(_ tv: UITextView, shouldChangeTextIn range: NSRange, replacementText rep: String) -> Bool {
            let ns = tv.text as NSString
            if rep == "\t" {
                insert(tv, "    ", at: range); return false
            }
            if rep == "\n" && parent.lang == "py" {
                let lineStart = ns.lineRange(for: NSRange(location: range.location, length: 0)).location
                let line = ns.substring(with: NSRange(location: lineStart, length: range.location - lineStart))
                let indent = String(line.prefix { $0 == " " || $0 == "\t" })
                let more = line.range(of: #":\s*(#.*)?$"#, options: .regularExpression) != nil ? "    " : ""
                insert(tv, "\n" + indent + more, at: range); return false
            }
            return true
        }

        private func insert(_ tv: UITextView, _ s: String, at range: NSRange) {
            let new = (tv.text as NSString).replacingCharacters(in: range, with: s)
            parent.text = new
            tv.attributedText = CodeEditor.colored(new, lang: parent.lang, parent.palette)
            tv.selectedRange = NSRange(location: range.location + (s as NSString).length, length: 0)
            parent.onChange()
            tv.invalidateIntrinsicContentSize()
        }

        func textViewDidChange(_ tv: UITextView) {
            parent.text = tv.text
            let sel = tv.selectedRange
            tv.attributedText = CodeEditor.colored(tv.text, lang: parent.lang, parent.palette)
            tv.selectedRange = sel
            tv.typingAttributes = CodeEditor.base(parent.palette)
            parent.onChange()
            tv.invalidateIntrinsicContentSize()
        }
    }
}
