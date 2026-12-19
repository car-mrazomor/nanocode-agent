import SwiftUI
import PhotosUI
import UniformTypeIdentifiers

/// #composer: #box with the input and the model button (or the plan pill), the chips, and #bar: attach, /, think,
/// Build|Plan, Send or Stop. The slash menu (#slash) rolls up above it.
struct Composer: View {
    @Environment(ThemeStore.self) private var theme
    @Environment(ChatModel.self) private var chat
    @FocusState private var focused: Bool
    @State private var photos: [PhotosPickerItem] = []
    @State private var showPhotos = false
    @State private var showFiles = false
    @State private var attachMenu = false
    @State private var launch = false

    var body: some View {
        @Bindable var chat = chat
        let p = theme.palette
        let plan = chat.mode == "plan"
        VStack(spacing: 0) {
            if showSlash { SlashMenu(query: slashQuery) { pick in chat.input = pick + " "; focused = true }.padding(.bottom, 6) }
            VStack(alignment: .leading, spacing: 8) {
                if !chat.attachments.isEmpty { chips }
                HStack(alignment: .top, spacing: 6) {
                    TextField("", text: $chat.input, prompt: Text("Message nanocode…").foregroundStyle(p.fg.alpha(0.35).color), axis: .vertical)
                        .font(theme.font(16)).foregroundStyle(p.fg.color).tint(p.red.color)
                        .lineLimit(1...8)
                        .focused($focused)
                        .frame(minHeight: 24)
                        .onChange(of: chat.input) { old, new in pasteCheck(old, new) }
                    if plan { planPill } else { modelButton }
                }
                bar(plan)
            }
            .padding(.vertical, 10).padding(.horizontal, 12)
            .background(plan ? p.red.mix(p.inputBg, 0.08).color : p.inputBg.color, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
            .overlay {
                RoundedRectangle(cornerRadius: 16, style: .continuous)
                    .strokeBorder(plan ? p.red.alpha(0.55).color : p.inputBorder.color, style: StrokeStyle(lineWidth: 1, dash: plan ? [5, 3] : []))
            }
            .animation(.easeOut(duration: 0.16), value: plan)
        }
        .padding(.bottom, 6)
        .photosPicker(isPresented: $showPhotos, selection: $photos, maxSelectionCount: 10, matching: .images)
        .onChange(of: photos) { _, items in
            Task {
                for it in items { if let d = try? await it.loadTransferable(type: Data.self) { chat.addImage(d) } }
                photos = []
            }
        }
        .fileImporter(isPresented: $showFiles, allowedContentTypes: [.item], allowsMultipleSelection: true) { r in
            guard case .success(let urls) = r else { return }
            for u in urls {
                let ok = u.startAccessingSecurityScopedResource()
                defer { if ok { u.stopAccessingSecurityScopedResource() } }
                if let d = try? Data(contentsOf: u) {
                    let type = UTType(filenameExtension: u.pathExtension)?.preferredMIMEType ?? ""
                    chat.addFile(d, name: u.lastPathComponent, type: type)
                }
            }
        }
        .confirmationDialog("Attach", isPresented: $attachMenu) {
            Button("Photos") { showPhotos = true }
            Button("Files") { showFiles = true }
            if UIPasteboard.general.hasImages { Button("Paste image") { if let i = UIPasteboard.general.image, let d = i.pngData() { chat.addImage(d) } } }
        }
    }

    private var slashQuery: String { chat.input.hasPrefix("/") && !chat.input.contains(" ") ? String(chat.input.dropFirst()) : "" }
    private var showSlash: Bool { focused && chat.input.hasPrefix("/") && !chat.input.contains(" ") }

    /// A long paste becomes a file chip (as the page does past 1500 characters or 25 lines).
    private func pasteCheck(_ old: String, _ new: String) {
        let added = new.count - old.count
        guard added > ChatModel.pasteChars || (added > 200 && new.components(separatedBy: "\n").count - old.components(separatedBy: "\n").count > ChatModel.pasteLines),
              new.hasPrefix(old) else { return }
        let pasted = String(new.dropFirst(old.count))
        chat.input = old
        chat.pasteAsFile(pasted)
        chat.toast("Long paste attached as a file: tap it to put it back in the box")
    }

    // #modelBtn: 11px, the short model name, a chevron
    private var modelButton: some View {
        let p = theme.palette
        return Menu {
            Section("Model") {
                ForEach(chat.ws.models, id: \.id) { m in
                    Button { chat.setModel(m.id) } label: {
                        if m.id == chat.ws.model { Label(m.id, systemImage: "checkmark") } else { Text(m.id) }
                    }
                }
            }
            Section("Provider: " + chat.ws.providerLabel) {
                Button("Change provider…") { Task { await chat.loadProviders(force: true) }; providerSheet = true }
            }
        } label: {
            HStack(spacing: 4) {
                if let logo = Icons.provider(for: chat.ws.model) { Icon(def: logo, size: 11, color: p.fg.alpha(0.65).color) }
                Text(shortModel(chat.ws.model)).lineLimit(1).frame(maxWidth: 120).fixedSize()
                Icon("up", size: 10, color: p.fg.alpha(0.65).color, strokeWidth: 3).opacity(0.5).rotationEffect(.degrees(180))
            }
            .font(theme.font(11, .medium)).foregroundStyle(p.fg.alpha(0.65).color)
            .padding(.horizontal, 6).frame(height: 21)
            .fixedSize()
        }
        .fixedSize()
        .sheet(isPresented: $providerSheet) { ProviderPicker().presentationDetents([.medium, .large]) }
    }
    @State private var providerSheet = false

    // #planPill: PLAN and a switch back to Build
    private var planPill: some View {
        let p = theme.palette
        return Button { chat.setMode("build") } label: {
            HStack(spacing: 7) {
                Text("PLAN").font(theme.font(10, .bold)).foregroundStyle(p.red.color)
                MiniSwitch(on: true)
            }
            .padding(.leading, 8).padding(.trailing, 6).frame(height: 22)
            .background(p.red.mix(p.panel, 0.12).color, in: Capsule())
            .overlay(Capsule().strokeBorder(p.red.alpha(0.35).color))
        }
        .buttonStyle(.plain)
        .transition(.opacity)
    }

    private var chips: some View {
        let p = theme.palette
        return ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(chat.attachments) { a in
                    ZStack(alignment: .topTrailing) {
                        Group {
                            if a.image, let t = a.thumbnail {
                                Image(uiImage: t).resizable().scaledToFill().frame(width: 54, height: 54)
                                    .clipShape(RoundedRectangle(cornerRadius: 8)).overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(p.border.color))
                            } else if let lines = a.pastedLines {
                                VStack(alignment: .leading, spacing: 0) {
                                    HStack(spacing: 6) { Icon("file", size: 14, color: p.red.color); Text("Pasted text").font(theme.font(12, .medium)).foregroundStyle(p.fg.color) }
                                    Text("\(lines) lines").font(theme.font(10)).foregroundStyle(p.fg.alpha(0.5).color)
                                }
                                .padding(.horizontal, 10).frame(height: 40).box(p.bg.color, border: p.border.color, radius: 8)
                                .onTapGesture { chat.unpaste(a) }
                            } else {
                                HStack(spacing: 6) {
                                    Icon("file", size: 14, color: p.red.color)
                                    Text(a.name).font(theme.font(12)).foregroundStyle(p.fg.alpha(0.7).color).lineLimit(1).frame(maxWidth: 150)
                                }
                                .padding(.horizontal, 10).frame(height: 40).box(p.bg.color, border: p.border.color, radius: 8)
                            }
                        }
                        Button { chat.attachments.removeAll { $0.id == a.id } } label: {
                            Text("×").font(.system(size: 11)).foregroundStyle(p.fg.color).frame(width: 18, height: 18)
                                .background(p.panel.color, in: Circle()).overlay(Circle().strokeBorder(p.border.color))
                        }
                        .buttonStyle(.plain).offset(x: 6, y: -6)
                    }
                    .transition(.scale.combined(with: .opacity))
                }
            }
            .padding(.top, 6).padding(.trailing, 6).padding(.leading, 2)
        }
    }

    private func bar(_ plan: Bool) -> some View {
        let p = theme.palette
        let canSend = !chat.input.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !chat.attachments.isEmpty
        return HStack(spacing: 8) {
            HStack(spacing: 4) {
                iconButton("paperclip") { attachMenu = true }
                iconButton("slash") { if !chat.input.hasPrefix("/") { chat.input = "/" + chat.input }; focused = true }
                Menu {
                    ForEach(chat.ws.thinkLevels, id: \.self) { l in
                        Button { chat.setThink(l) } label: { if l == chat.ws.think { Label(l, systemImage: "checkmark") } else { Text(l) } }
                    }
                } label: {
                    HStack(spacing: 4) { Icon("brain", size: 14, color: p.red.color) }
                        .foregroundStyle(chat.ws.think == "high" ? p.red.color : p.fg.color)
                        .padding(.vertical, 6).padding(.horizontal, 8).frame(height: 32)
                        .opacity(chat.ws.think == "high" ? 0.85 : 0.5)
                }
                Spacer(minLength: 0)
            }
            HStack(spacing: 8) {
                ModeSeg(plan: plan) { chat.setMode($0) }
                if chat.busy {
                    Button { Task { await chat.stop() } } label: {
                        Icon("stop", size: 12, color: p.fg.color).frame(width: 32, height: 32)
                            .box(p.sendBtn.mix(p.panel, 0.3).color, border: p.border.color, radius: 8)
                    }
                    .buttonStyle(.plain)
                    .transition(.scale(scale: 0.6).combined(with: .opacity))
                } else {
                    Button { send() } label: {
                        Icon("up", size: 16, color: .white, strokeWidth: 2.5)
                            .offset(y: launch ? -26 : 0).opacity(launch ? 0 : 1)
                            .frame(width: 32, height: 32)
                            .background(p.sendBtn.color, in: RoundedRectangle(cornerRadius: 8, style: .continuous))
                            .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                    }
                    .buttonStyle(PressScale())
                    .opacity(canSend || chat.held != nil ? 1 : 0.55)
                    .transition(.scale(scale: 0.6).combined(with: .opacity))
                }
            }
        }
        .padding(.top, 4)
        .animation(.spring(response: 0.3, dampingFraction: 0.6), value: chat.busy)
    }

    private func send() {
        guard !chat.input.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !chat.attachments.isEmpty else { return }
        withAnimation(.timingCurve(0.6, 0, 0.4, 1, duration: 0.3)) { launch = true }
        Task {
            try? await Task.sleep(nanoseconds: 300_000_000)
            launch = false
        }
        Task { await chat.submit() }
    }

    private func iconButton(_ icon: String, _ action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Icon(icon, size: 16, color: theme.fg).frame(width: 28, height: 32).opacity(0.5)
        }
        .buttonStyle(PressScale())
    }
}

/// .seg: Build | Plan, 28px, radius 10, the highlight springs across; Plan in the warning color.
struct ModeSeg: View {
    @Environment(ThemeStore.self) private var theme
    let plan: Bool
    let set: (String) -> Void
    @Namespace private var ns
    var body: some View {
        let p = theme.palette
        HStack(spacing: 0) {
            ForEach(["build", "plan"], id: \.self) { m in
                let on = (m == "plan") == plan
                Button { if !on { set(m) } } label: {
                    Text(m == "plan" ? "Plan" : "Build").font(theme.font(11, .medium))
                        .foregroundStyle(on ? (m == "plan" ? p.colorWarning.color : p.fg.color) : p.fg.alpha(0.4).color)
                        .padding(.horizontal, 10).frame(maxHeight: .infinity)
                        .background {
                            if on { RoundedRectangle(cornerRadius: 9, style: .continuous).fill(p.fg.alpha(0.1).color).matchedGeometryEffect(id: "seg", in: ns) }
                        }
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
        }
        .frame(height: 28)
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(p.border.color))
        .animation(.spring(response: 0.3, dampingFraction: 0.62), value: plan)
    }
}

/// #slash: the commands, filtered as you type, rolling up over the box.
struct SlashMenu: View {
    @Environment(ThemeStore.self) private var theme
    @Environment(ChatModel.self) private var chat
    let query: String
    let pick: (String) -> Void
    var body: some View {
        let local: [(String, String)] = [("new", "Start a new chat"), ("plan", "Plan mode"), ("build", "Build mode"), ("fork", "Fork this chat")]
        let all = local + chat.ws.commands.map { ($0.name.hasPrefix("/") ? String($0.name.dropFirst()) : $0.name, $0.description) }
        var seen = Set<String>()
        let items = all.filter { seen.insert($0.0).inserted }
            .filter { query.isEmpty || $0.0.lowercased().hasPrefix(query.lowercased()) || $0.0.lowercased().contains(query.lowercased()) }
        Group {
            if !items.isEmpty {
                PopMenu(items: items.prefix(40).map { c in PopItem(label: "/" + c.0, desc: c.1) { pick("/" + c.0) } }, wide: true) {}
                    .frame(maxWidth: .infinity)
                    .transition(.move(edge: .bottom).combined(with: .opacity))
            }
        }
    }
}

/// Settings' providers, as a sheet from the model button.
struct ProviderPicker: View {
    @Environment(ThemeStore.self) private var theme
    @Environment(ChatModel.self) private var chat
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        let p = theme.palette
        NavigationStack {
            ScrollView {
                ProvidersList { dismiss() }.padding(16)
            }
            .background(p.bg.color)
            .navigationTitle("Providers").navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .topBarTrailing) { Button("Done") { dismiss() } } }
        }
        .tint(p.red.color)
    }
}

/// .provlist: a row per provider; the dot (on / ready / not), its model, and Use.
struct ProvidersList: View {
    @Environment(ThemeStore.self) private var theme
    @Environment(ChatModel.self) private var chat
    var picked: () -> Void = {}
    var body: some View {
        let p = theme.palette
        VStack(spacing: 0) {
            if let list = chat.providers {
                ForEach(list) { pr in
                    let on = pr.id == chat.ws.provider
                    HStack(spacing: 10) {
                        Circle().fill(on ? p.red.color : pr.ready ? p.colorSuccess.color : p.fg.alpha(0.22).color).frame(width: 8, height: 8)
                            .overlay { if on { Circle().stroke(p.red.alpha(0.25).color, lineWidth: 3).frame(width: 14, height: 14) } }
                        VStack(alignment: .leading, spacing: 1) {
                            HStack(spacing: 6) {
                                Text(pr.label).font(theme.font(13)).foregroundStyle(p.fg.color)
                                Text(pr.id).font(theme.font(11)).foregroundStyle(p.fg.alpha(0.45).color)
                            }
                            .lineLimit(1)
                            Text(pr.problem ?? (pr.model.isEmpty ? pr.description : pr.model)).font(theme.font(11))
                                .foregroundStyle(pr.problem != nil ? p.colorWarning.color : p.fg.alpha(0.45).color).lineLimit(1)
                        }
                        Spacer(minLength: 0)
                        if !on {
                            Button("Use") { Task { await chat.switchProvider(pr); picked() } }
                                .buttonStyle(PageButtonStyle(radius: 6, height: 24, fontSize: 12)).disabled(!pr.ready)
                        }
                    }
                    .padding(.vertical, 8).padding(.horizontal, 10)
                    .background(on ? p.red.alpha(0.07).color : .clear)
                    .overlay(alignment: .bottom) { Rectangle().fill(p.fg.alpha(0.07).color).frame(height: 1) }
                }
            } else {
                Whirl(size: 20).padding(20)
            }
        }
        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(p.border.color))
        .task { await chat.loadProviders() }
    }
}
