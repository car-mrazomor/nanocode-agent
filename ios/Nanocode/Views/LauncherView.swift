import SwiftUI

/// The page's Connect card (#login), for picking a server: the dimmed background, the card, the wordmark, the
/// servers you added, and the form to add one.
struct LauncherView: View {
    @Environment(ServerStore.self) private var store
    @Environment(ThemeStore.self) private var theme
    @State private var editing: Server?
    @State private var adding = false
    @State private var health: [UUID: NanocodeAPI.Health?] = [:]
    @State private var confirmDelete: Server?

    var body: some View {
        LoginBackdrop {
            if adding || editing != nil || store.servers.isEmpty || store.draft != nil {
                ServerEditor(server: editing, draft: store.draft, canCancel: !store.servers.isEmpty) {
                    adding = false; editing = nil; store.draft = nil
                }
                .id(editing?.id.uuidString ?? "new")
            } else {
                list
            }
        }
        .task { await refreshHealth() }
        .confirmationDialog("Remove \(confirmDelete?.name ?? "")? Its key is forgotten on this device.",
                            isPresented: Binding(get: { confirmDelete != nil }, set: { if !$0 { confirmDelete = nil } }),
                            titleVisibility: .visible) {
            Button("Remove", role: .destructive) { if let s = confirmDelete { store.delete(s) }; confirmDelete = nil }
        }
    }

    private var list: some View {
        LoginCard {
            Wordmark()
            CardLabel("Connect to nanocode")
            CardText("Pick a server where `nanocode serve` runs, or add one.")
            VStack(spacing: 8) {
                ForEach(store.servers) { s in row(s) }
            }
            .padding(.bottom, 16)
            Button { adding = true } label: { Label { Text("Add server") } icon: { Icon("plus", size: 14, color: theme.fg) } }
                .buttonStyle(PageButtonStyle(radius: 6, height: 36, fullWidth: true, fontSize: 14))
            CardError(text: store.notice)
        }
    }

    private func row(_ s: Server) -> some View {
        let p = theme.palette
        let h = health[s.id]
        let dot: Color = h == nil ? p.faint.color : (h! == nil ? p.colorError.color : p.colorSuccess.color)
        return Button { store.open(s) } label: {
            HStack(spacing: 10) {
                Circle().fill(dot).frame(width: 8, height: 8)
                VStack(alignment: .leading, spacing: 2) {
                    Text(s.name).font(theme.rem(0.95)).foregroundStyle(p.fg.color).lineLimit(1)
                    Text(s.shortAddress + ((h ?? nil)?.version.map { " · v" + $0 } ?? (h != nil && h! == nil ? " · not reachable" : "")))
                        .font(theme.rem(0.7)).foregroundStyle(p.fg.alpha(0.5).color).lineLimit(1)
                }
                Spacer(minLength: 0)
                Icon("chev", size: 14, color: p.fg.alpha(0.45).color)
            }
            .padding(.vertical, 9.6).padding(.horizontal, 12.8)
            .frame(maxWidth: .infinity, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(ServerRowStyle())
        .contextMenu {
            Button("Edit") { editing = s }
            Button("Remove", role: .destructive) { confirmDelete = s }
        }
    }

    private func refreshHealth() async {
        while !Task.isCancelled {
            await withTaskGroup(of: (UUID, NanocodeAPI.Health?).self) { group in
                for s in store.servers { group.addTask { (s.id, await NanocodeAPI.health(s)) } }
                for await (id, h) in group { health[id] = .some(h) }
            }
            try? await Task.sleep(nanoseconds: 8_000_000_000)
        }
    }
}

private struct ServerRowStyle: ButtonStyle {
    @Environment(ThemeStore.self) private var theme
    func makeBody(configuration: Configuration) -> some View {
        let p = theme.palette
        configuration.label
            .box(configuration.isPressed ? p.red.mix(p.bg, 0.12).color : p.bg.color,
                 border: configuration.isPressed ? p.red.color : p.border.color, radius: 6)
    }
}

/// Add or change a server: its address, the API key `nanocode serve` printed, a name.
struct ServerEditor: View {
    @Environment(ServerStore.self) private var store
    @Environment(ThemeStore.self) private var theme
    let server: Server?
    let draft: (address: String, key: String)?
    let canCancel: Bool
    let done: () -> Void

    @State private var address = ""
    @State private var key = ""
    @State private var name = ""
    @State private var trust = false
    @State private var error: String?
    @State private var working = false

    var body: some View {
        LoginCard {
            Wordmark()
            CardLabel(server == nil ? "Connect to nanocode" : "Change \(server!.name)")
            CardText("The address where `nanocode serve --host 0.0.0.0` runs, and the API key it printed (or from `~/.nanocode/config.json`, under \"api\").")
            CardLabel("Address")
            CardField(placeholder: "192.168.1.20:8765", text: $address, keyboard: .URL)
                .onChange(of: address) { _, v in
                    if let parsed = Address.parse(v), let k = parsed.key, key.isEmpty { key = k }
                }
            CardLabel("API key")
            CardField(placeholder: "API key", text: $key, secure: true) { Task { await save() } }
            CardLabel("Name")
            CardField(placeholder: Address.parse(address).map { Address.suggestedName(for: $0.url) } ?? "My Mac", text: $name)
            if address.lowercased().hasPrefix("https") {
                Button { trust.toggle() } label: {
                    HStack(spacing: 8) {
                        MiniSwitch(on: trust)
                        Text("Trust a self-signed certificate").font(theme.rem(0.8)).foregroundStyle(theme.palette.fg.alpha(0.65).color)
                    }
                }
                .buttonStyle(.plain).padding(.bottom, 16)
            }
            Button { Task { await save() } } label: {
                HStack(spacing: 8) {
                    if working { Whirl(size: 14, onButton: true) }
                    Text(working ? "Connecting" : "Connect")
                }
            }
            .buttonStyle(PrimaryButtonStyle())
            .disabled(working)
            if canCancel {
                Button("Cancel") { done() }
                    .buttonStyle(PageButtonStyle(radius: 6, height: 36, fullWidth: true, fontSize: 14)).padding(.top, 8)
            }
            CardError(text: error)
        }
        .onAppear {
            if let s = server { address = s.shortAddress; name = s.name; trust = s.trustSelfSigned; key = store.key(for: s) ?? "" }
            else if let d = draft { address = d.address; key = d.key }
        }
    }

    private func save() async {
        error = nil
        guard let parsed = Address.parse(address) else { error = "That isn't an address: try 192.168.1.20:8765"; return }
        let k = (parsed.key ?? key).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !k.isEmpty else { error = "Paste the API key too."; return }
        var s = server ?? Server(name: "", address: "")
        s.address = parsed.url.absoluteString
        s.name = name.trimmingCharacters(in: .whitespaces).isEmpty ? Address.suggestedName(for: parsed.url) : name
        s.trustSelfSigned = trust
        working = true
        defer { working = false }
        do { try await NanocodeAPI.check(s, key: k) } catch { self.error = error.localizedDescription; return }
        store.save(s, key: k)
        done()
        store.open(s)
    }
}
