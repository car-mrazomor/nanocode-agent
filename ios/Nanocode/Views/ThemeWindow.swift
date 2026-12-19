import SwiftUI

// Shared with the offline app (../../nanocode-local): the theme window, the app icon picker, FlowRow.
// Nothing here may use the server (ChatModel, Client).

/// Wrapping row of buttons (.actions: flex-wrap, gap 8).
struct FlowRow: Layout {
    var spacing: CGFloat = 8
    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let w = proposal.width ?? .infinity
        var x: CGFloat = 0, y: CGFloat = 0, row: CGFloat = 0, maxX: CGFloat = 0
        for s in subviews {
            let d = s.sizeThatFits(.unspecified)
            if x > 0 && x + d.width > w { x = 0; y += row + spacing; row = 0 }
            x += d.width + spacing; row = max(row, d.height); maxX = max(maxX, x - spacing)
        }
        return CGSize(width: proposal.width ?? maxX, height: y + row)
    }
    func placeSubviews(in b: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var x = b.minX, y = b.minY, row: CGFloat = 0
        for s in subviews {
            let d = s.sizeThatFits(.unspecified)
            if x > b.minX && x + d.width > b.maxX { x = b.minX; y += row + spacing; row = 0 }
            s.place(at: CGPoint(x: x, y: y), proposal: ProposedViewSize(d))
            x += d.width + spacing; row = max(row, d.height)
        }
    }
}

// MARK: - Theme

struct ThemeWindow: View {
    @Environment(ThemeStore.self) private var theme
    @State private var tab = "browse"
    var body: some View {
        let p = theme.palette
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 0) {
                ForEach([("browse", "Themes"), ("customize", "Customize")], id: \.0) { t in
                    Button { withAnimation(.easeOut(duration: 0.1)) { tab = t.0 } } label: {
                        Text(t.1).font(theme.font(12)).foregroundStyle(tab == t.0 ? p.red.color : p.fg.alpha(0.5).color)
                            .padding(.horizontal, 14).frame(height: 32)
                            .overlay(alignment: .bottom) { Rectangle().fill(tab == t.0 ? p.red.color : .clear).frame(height: 2) }
                    }
                    .buttonStyle(.plain)
                }
                Spacer()
            }
            .overlay(alignment: .bottom) { Rectangle().fill(p.border.color).frame(height: 1) }
            .padding(.horizontal, -10)
            ScrollView {
                VStack(alignment: .leading, spacing: 8) {
                    if tab == "browse" { browse } else { customize }
                }
            }
            HStack {
                Text("Saved on this device").font(theme.font(11)).foregroundStyle(p.fg.alpha(0.45).color)
                Spacer()
                Button("Reset to default") { theme.pick(Presets.defaultTheme); theme.bubbles = Bubbles() }
                    .font(theme.font(11, .medium)).foregroundStyle(p.colorError.color).padding(.horizontal, 10).frame(height: 28)
                    .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(p.colorError.mix(p.border, 0.65).color))
                    .buttonStyle(.plain)
            }
        }
    }

    private func card<C: View>(_ title: String, _ icon: String, count: Int? = nil, @ViewBuilder _ c: () -> C) -> some View {
        let p = theme.palette
        return VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                Icon(icon, size: 14, color: p.fg.color).opacity(0.6)
                Text(title).font(theme.font(14, .semibold)).foregroundStyle(p.fg.color)
                Spacer()
                if let count { Text("\(count)").font(theme.font(11)).foregroundStyle(p.fg.alpha(0.45).color) }
            }
            .padding(.bottom, 6)
            .overlay(alignment: .bottom) { Rectangle().fill(p.fg.alpha(0.07).color).frame(height: 1) }
            c()
        }
        .padding(12)
        .box(p.panel.color, border: p.border.color, radius: 8)
    }

    private var browse: some View {
        let all = theme.allThemes
        let groups: [(String, String, [(name: String, label: String, kind: String, colors: ThemeColors)])] = [
            ("Themes", "palette", all.filter { $0.kind == "preset" }),
            ("Yours", "pencil", all.filter { $0.kind == "custom" }),
            ("From your terminal", "term", all.filter { $0.kind == "terminal" }),
        ]
        return ForEach(groups.filter { !$0.2.isEmpty }, id: \.0) { g in
            card(g.0, g.1, count: g.2.count) {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 72), spacing: 6)], spacing: 6) {
                    ForEach(g.2, id: \.name) { t in swatch(t.name, t.label, t.colors) }
                }
            }
        }
    }

    // .swatch: 2px border (red + glow when on), three overlapping dots, the name at .65rem
    private func swatch(_ name: String, _ label: String, _ c: ThemeColors) -> some View {
        let p = theme.palette, on = theme.spec.name == name
        return Button { withAnimation(.easeOut(duration: 0.25)) { theme.pick(name) } } label: {
            VStack(spacing: 3) {
                HStack(spacing: -6) {
                    ForEach([c.bg, c.red, c.fg], id: \.self) { h in
                        Circle().fill(RGB(hex: h).color).frame(width: 15, height: 15).overlay(Circle().strokeBorder(p.fg.alpha(0.12).color))
                    }
                }
                Text(label).font(theme.rem(0.65)).foregroundStyle(p.fg.color).lineLimit(1)
            }
            .padding(5).frame(maxWidth: .infinity, minHeight: 46)
            .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(on ? p.red.color : p.border.color, lineWidth: 2))
            .background { if on { RoundedRectangle(cornerRadius: 8).stroke(p.red.alpha(0.33).color, lineWidth: 2).padding(-2) } }
        }
        .buttonStyle(PressScale())
    }

    private var customize: some View {
        let p = theme.palette
        @Bindable var theme = theme
        return VStack(alignment: .leading, spacing: 8) {
            card("Colors", "palette") {
                LazyVGrid(columns: [GridItem(.flexible(), spacing: 6), GridItem(.flexible(), spacing: 6)], spacing: 6) {
                    colorRow("Background", \.bg); colorRow("Text", \.fg); colorRow("Panels", \.panel); colorRow("Borders", \.border); colorRow("Accent", \.red)
                }
            }
            card("Background", "image") {
                field("Pattern") {
                    Picker("", selection: specBinding(\.pattern)) { ForEach(Presets.patterns, id: \.0) { Text($0.1).tag($0.0) } }
                }
                if theme.spec.pattern != "none" {
                    slider("Intensity", specBinding(\.effectIntensity), 0...1)
                    if theme.spec.pattern != "dots" && theme.spec.pattern != "synapse" {
                        slider("Size", specBinding(\.effectSize), 0.25...2)
                        slider("Speed", specBinding(\.effectSpeed), 0.05...2)
                    }
                    HStack {
                        Text("Effect color").font(theme.font(11)).foregroundStyle(p.fg.alpha(0.55).color)
                        Spacer()
                        ColorPicker("", selection: Binding(get: { theme.effectColor.color },
                                                           set: { var s = theme.spec; s.effectColor = RGB(UIColor($0)).hex; theme.apply(s) }), supportsOpacity: false)
                            .labelsHidden()
                    }
                }
                toggle("Frosted glass", specBinding(\.frosted))
            }
            card("Text", "type") {
                field("Font") { Picker("", selection: specBinding(\.font)) { ForEach(Presets.fonts, id: \.0) { Text($0.1).tag($0.0) } } }
                field("Density") { Picker("", selection: specBinding(\.density)) { ForEach(Presets.densities, id: \.0) { Text($0.1).tag($0.0) } } }
            }
            card("Bubbles", "chat") {
                FlowRow(spacing: 6) {
                    ForEach(Bubbles.styles, id: \.0) { s in
                        Button(s.1) { withAnimation { theme.bubbles = s.2 } }
                            .font(theme.font(11, .medium)).foregroundStyle(theme.bubbles == s.2 ? p.red.color : p.fg.color)
                            .padding(.horizontal, 10).frame(height: 28)
                            .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(theme.bubbles == s.2 ? p.red.color : p.border.color))
                            .buttonStyle(.plain)
                    }
                }
                slider("Width", $theme.bubbles.max, 50...100, unit: "%")
                slider("Text size", $theme.bubbles.size, 80...130, unit: "%")
                slider("Corner radius", Binding(get: { theme.bubbles.ai.radius }, set: { theme.bubbles.ai.radius = $0; theme.bubbles.user.radius = $0 }), 0...24, unit: "px")
                toggle("Numbers under replies", $theme.bubbles.footer)
                toggle("Copy button", $theme.bubbles.copy)
            }
        }
    }

    private func specBinding<V>(_ kp: WritableKeyPath<ThemeSpec, V>) -> Binding<V> {
        Binding(get: { theme.spec[keyPath: kp] }, set: { var s = theme.spec; s[keyPath: kp] = $0; theme.apply(s) })
    }

    // .color-row: the name, the hex (red when changed), the round color input
    private func colorRow(_ label: String, _ kp: WritableKeyPath<ThemeColors, String>) -> some View {
        let p = theme.palette
        let hex = theme.spec.colors[keyPath: kp]
        let base = Presets.themes[theme.spec.name]?[keyPath: kp]
        return HStack(spacing: 8) {
            Text(label).font(theme.font(12)).foregroundStyle(p.fg.color).lineLimit(1)
            Spacer(minLength: 0)
            Text(hex.lowercased()).font(theme.font(11)).foregroundStyle(base != nil && base != hex ? p.red.color : p.fg.alpha(0.55).color)
            ColorPicker("", selection: Binding(get: { RGB(hex: hex).color }, set: { c in
                var s = theme.spec; s.colors[keyPath: kp] = RGB(UIColor(c)).hex; theme.apply(s)
            }), supportsOpacity: false).labelsHidden().frame(width: 24, height: 24)
        }
        .padding(.vertical, 6).padding(.horizontal, 10)
        .box(p.bg.color, border: p.border.color, radius: 8)
    }

    private func field<C: View>(_ label: String, @ViewBuilder _ c: () -> C) -> some View {
        let p = theme.palette
        return HStack {
            Text(label).font(theme.font(11)).foregroundStyle(p.fg.alpha(0.55).color)
            Spacer()
            c().pickerStyle(.menu).tint(p.fg.color)
        }
        .padding(.horizontal, 10).frame(height: 34)
        .box(p.bg.color, border: p.border.color, radius: 8)
    }

    private func slider(_ label: String, _ v: Binding<Double>, _ r: ClosedRange<Double>, unit: String = "") -> some View {
        let p = theme.palette
        return VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(label).font(theme.font(11)).foregroundStyle(p.fg.alpha(0.55).color)
                Spacer()
                Text(unit.isEmpty ? String(format: "%.2f", v.wrappedValue) : "\(Int(v.wrappedValue))" + unit).font(theme.font(11)).foregroundStyle(p.fg.alpha(0.55).color)
            }
            Slider(value: v, in: r).tint(p.toggleActive.color)
        }
    }

    // .tswitch: 30×18, the knob springs
    private func toggle(_ label: String, _ v: Binding<Bool>) -> some View {
        let p = theme.palette
        return Button { withAnimation { v.wrappedValue.toggle() } } label: {
            HStack {
                Text(label).font(theme.font(12)).foregroundStyle(p.fg.color)
                Spacer()
                Capsule().fill(v.wrappedValue ? p.toggleActive.color : p.fg.alpha(0.2).color).frame(width: 30, height: 18)
                    .overlay(alignment: v.wrappedValue ? .trailing : .leading) { Circle().fill(p.fg.color).frame(width: 14, height: 14).padding(2) }
                    .animation(.spring(response: 0.25, dampingFraction: 0.55), value: v.wrappedValue)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }
}

// MARK: - App icon

/// Settings → App icon: any theme's logo (logos/<theme>.png, the page's favicons) on a black, dark or light
/// background. AppIcon is the original theme's logo on dark; the rest are alternate icons (tools/gen_app_icons.py).
struct AppIconPicker: View {
    @Environment(ThemeStore.self) private var theme
    @State private var current = AppIconPicker.parse(UIApplication.shared.alternateIconName)
    @Namespace private var ns

    static let backgrounds: [(id: String, label: String, color: Color)] = [
        ("black", "Black", Color(red: 0, green: 0, blue: 0)),
        ("dark", "Dark", Color(red: 0x28 / 255, green: 0x2C / 255, blue: 0x34 / 255)),
        ("light", "Light", Color(red: 0xF5 / 255, green: 0xF5 / 255, blue: 0xF7 / 255)),
    ]

    /// Logos an app adds of its own (its Logo-<name> image and Icon-<name>-<bg> icons), listed first.
    static var extraLogos: [String] = []
    /// The logo and background of the app's primary icon (AppIcon): no alternate icon set means this one.
    static var primary = (logo: "dark", bg: "dark")

    /// Every theme's logo, and the ones made for icons only (tools/gen_app_icons.py EXTRA): a whitish and gray η.
    static var logos: [String] { extraLogos + (Presets.logos + ["white"]).sorted() }

    static func parse(_ name: String?) -> (logo: String, bg: String) {
        guard let name, name.hasPrefix("Icon-") else { return primary }
        let rest = name.dropFirst(5)
        guard let dash = rest.lastIndex(of: "-") else { return primary }
        return (String(rest[..<dash]), String(rest[rest.index(after: dash)...]))
    }

    private func set(logo: String, bg: String) {
        guard UIApplication.shared.supportsAlternateIcons, (logo, bg) != current else { return }
        let name: String? = (logo, bg) == Self.primary ? nil : "Icon-\(logo)-\(bg)"
        let was = current
        withAnimation(.easeOut(duration: 0.15)) { current = (logo, bg) }
        UIApplication.shared.setAlternateIconName(name) { error in
            if error != nil { DispatchQueue.main.async { current = was } }
        }
    }

    var body: some View {
        let p = theme.palette
        let bgColor = Self.backgrounds.first { $0.id == current.bg }?.color ?? .black
        VStack(alignment: .leading, spacing: 12) {
            // the background: a segmented switch like Build / Plan
            HStack(spacing: 0) {
                ForEach(Self.backgrounds, id: \.id) { b in
                    let on = b.id == current.bg
                    Button { set(logo: current.logo, bg: b.id) } label: {
                        HStack(spacing: 6) {
                            Circle().fill(b.color).frame(width: 10, height: 10).overlay(Circle().strokeBorder(p.border.color))
                            Text(b.label).font(theme.font(12, .medium)).foregroundStyle(on ? p.fg.color : p.fg.alpha(0.45).color)
                        }
                        .padding(.horizontal, 12).frame(maxHeight: .infinity)
                        .background {
                            if on { RoundedRectangle(cornerRadius: 9, style: .continuous).fill(p.fg.alpha(0.1).color).matchedGeometryEffect(id: "iconbg", in: ns) }
                        }
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
            }
            .frame(height: 30)
            .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(p.border.color))
            .animation(.spring(response: 0.3, dampingFraction: 0.62), value: current.bg)
            // the logos: every theme that has one
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 58, maximum: 72), spacing: 10)], spacing: 12) {
                ForEach(AppIconPicker.logos, id: \.self) { logo in
                    let on = logo == current.logo
                    Button { set(logo: logo, bg: current.bg) } label: {
                        VStack(spacing: 5) {
                            ZStack {
                                RoundedRectangle(cornerRadius: 12, style: .continuous).fill(bgColor)
                                if let img = UIImage(named: "Logo-" + logo) ?? Bundle.main.path(forResource: logo, ofType: "png", inDirectory: "logos").flatMap(UIImage.init(contentsOfFile:)) {
                                    Image(uiImage: img).resizable().interpolation(.high).scaledToFit().padding(9)
                                }
                            }
                            .frame(width: 52, height: 52)
                            .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(on ? p.red.color : p.border.color, lineWidth: on ? 2 : 1))
                            .overlay(alignment: .topTrailing) {
                                if on {
                                    Icon("check", size: 9, color: p.bg.color, strokeWidth: 3.5).frame(width: 16, height: 16)
                                        .background(p.red.color, in: Circle()).offset(x: 5, y: -5)
                                        .transition(.scale.combined(with: .opacity))
                                }
                            }
                            .scaleEffect(on ? 1 : 0.94)
                            Text(logo).font(theme.font(10)).foregroundStyle(on ? p.red.color : p.fg.alpha(0.55).color).lineLimit(1).truncationMode(.tail)
                        }
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
            }
            if !UIApplication.shared.supportsAlternateIcons {
                Text("This device can't change the app icon.").font(theme.font(11)).foregroundStyle(p.colorWarning.color)
            }
        }
    }
}
