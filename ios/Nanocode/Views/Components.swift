import SwiftUI

// The page's pieces, for the app's screens. Each one is the CSS rule named above it, value for value
// (nanokit/web/index.html; sizes in px, which are points on iOS; 1rem = 16 px times the density).

extension View {
    /// A rounded rectangle's fill and 1px border at once.
    func box(_ fill: Color, border: Color?, radius: CGFloat, lineWidth: CGFloat = 1, dashed: Bool = false) -> some View {
        background(fill, in: RoundedRectangle(cornerRadius: radius, style: .continuous))
            .overlay {
                if let border {
                    RoundedRectangle(cornerRadius: radius, style: .continuous)
                        .strokeBorder(border, style: StrokeStyle(lineWidth: lineWidth, dash: dashed ? [4, 3] : []))
                }
            }
    }
}

/// #login: the dimmed page behind the card, the card a little below the top (padding: 15vh 16px 16px).
struct LoginBackdrop<Content: View>: View {
    @ViewBuilder var content: Content

    var body: some View {
        GeometryReader { geo in
            ZStack(alignment: .top) {
                BackgroundEffect()
                Color.black.opacity(0.5).ignoresSafeArea()
                ScrollView {
                    content
                        .frame(maxWidth: .infinity)
                        .padding(.top, geo.size.height * 0.15)
                        .padding(.horizontal, 16)
                        .padding(.bottom, 16)
                }
                .scrollBounceBehavior(.basedOnSize)
                .scrollDismissesKeyboard(.interactively)
            }
        }
    }
}

/// Frosted glass (body.frosted): translucent, blurred panels over the background.
struct PanelBackground: View {
    @Environment(ThemeStore.self) private var theme
    var fill: RGB? = nil
    var radius: CGFloat

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: radius, style: .continuous)
        if theme.spec.frosted {
            ZStack {
                shape.fill(.ultraThinMaterial)
                shape.fill((fill ?? theme.palette.panel).alpha(0.32).color)
                shape.fill(LinearGradient(stops: [.init(color: theme.fg.opacity(0.14), location: 0),
                                                 .init(color: theme.fg.opacity(0.04), location: 0.26),
                                                 .init(color: .clear, location: 0.55)], startPoint: .top, endPoint: .bottom))
            }
        } else {
            shape.fill((fill ?? theme.palette.panel).color)
        }
    }
}

/// .login-card: width 360px (max 90vw), padding 2rem, var(--panel), 1px var(--border), radius 12px,
/// box-shadow 0 8px 32px rgba(0,0,0,.45), modal-enter as it appears.
struct LoginCard<Content: View>: View {
    @Environment(ThemeStore.self) private var theme
    @ViewBuilder var content: Content
    @State private var shown = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) { content }
            .padding(32)
            .frame(maxWidth: 360)
            .frame(maxWidth: UIScreen.main.bounds.width * 0.9)
            .background { PanelBackground(radius: 12) }
            .overlay {
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .strokeBorder(theme.spec.frosted ? theme.fg.opacity(0.22) : theme.border, lineWidth: 1)
            }
            .shadow(color: .black.opacity(0.45), radius: 16, y: 8)
            .modalEnter(shown)
            .onAppear { withAnimation(.easeOut(duration: 0.25)) { shown = true } }
    }
}

extension View {
    /// @keyframes modal-enter: from opacity 0, scale(.95) translateY(8px).
    func modalEnter(_ shown: Bool) -> some View {
        opacity(shown ? 1 : 0).scaleEffect(shown ? 1 : 0.95).offset(y: shown ? 0 : 8)
    }
}

/// "nanocode" in the brand gradient: 135° from --brand-color to color-mix(brand 60%, fg).
struct BrandText: View {
    @Environment(ThemeStore.self) private var theme
    let text: String
    let font: Font
    var tracking: CGFloat = 0

    var body: some View {
        Text(text).font(font).tracking(tracking)
            .foregroundStyle(LinearGradient(colors: [theme.palette.brand.color, theme.palette.brand.mix(theme.palette.fg, 0.6).color],
                                             startPoint: .topLeading, endPoint: .bottomTrailing))
    }
}

/// .login-card .logo: the theme's logo (1.6rem) and "nanocode" at 2rem, 600, letter-spacing .04em; margin-bottom 1.5rem.
struct Wordmark: View {
    @Environment(ThemeStore.self) private var theme

    var body: some View {
        HStack(spacing: 8) {
            Image(uiImage: theme.logo).resizable().interpolation(.high).scaledToFit().frame(width: 25.6, height: 25.6)
            BrandText(text: "nanocode", font: theme.rem(2, .semibold), tracking: 0.04 * 32)
        }
        .frame(maxWidth: .infinity)
        .padding(.bottom, 24)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("nanocode")
    }
}

/// .login-card label: .8rem, color-mix(fg 65%), margin-bottom .3rem.
struct CardLabel: View {
    @Environment(ThemeStore.self) private var theme
    let text: String
    init(_ text: String) { self.text = text }
    var body: some View {
        Text(text).font(theme.rem(0.8)).foregroundStyle(theme.palette.fg.alpha(0.65).color).padding(.bottom, 4.8)
    }
}

/// .login-card p: .8rem, color-mix(fg 65%), line-height 1.5, centered; `code` in var(--md-inline-code) at .9em.
struct CardText: View {
    @Environment(ThemeStore.self) private var theme
    let text: String
    init(_ text: String) { self.text = text }

    var body: some View {
        Text(rich).font(theme.rem(0.8)).lineSpacing(4).multilineTextAlignment(.center)
            .frame(maxWidth: .infinity).padding(.bottom, 16)
    }

    private var rich: AttributedString {
        var out = AttributedString()
        for (i, part) in text.components(separatedBy: "`").enumerated() {
            var piece = AttributedString(part)
            if i % 2 == 1 { piece.foregroundColor = theme.palette.mdInlineCode.color; piece.font = theme.rem(0.72) }
            else { piece.foregroundColor = theme.palette.fg.alpha(0.65).color }
            out += piece
        }
        return out
    }
}

/// .login-card input: padding .6rem .8rem, radius 6px, .95rem; var(--bg), 1px var(--border) → var(--red) when focused.
struct CardField: View {
    @Environment(ThemeStore.self) private var theme
    let placeholder: String
    @Binding var text: String
    var secure = false
    var keyboard: UIKeyboardType = .default
    var submit: (() -> Void)?
    @FocusState private var focused: Bool

    var body: some View {
        Group {
            if secure { SecureField("", text: $text, prompt: prompt) }
            else { TextField("", text: $text, prompt: prompt).keyboardType(keyboard) }
        }
        .font(theme.rem(0.95))
        .foregroundStyle(theme.fg)
        .tint(theme.accent)
        .textInputAutocapitalization(.never)
        .autocorrectionDisabled()
        .focused($focused)
        .submitLabel(.go)
        .onSubmit { submit?() }
        .padding(.vertical, 9.6).padding(.horizontal, 12.8)
        .box(theme.bg, border: focused ? theme.accent : theme.border, radius: 6)
        .animation(.linear(duration: 0.15), value: focused)
        .padding(.bottom, 16)
    }

    private var prompt: Text { Text(placeholder).foregroundStyle(theme.palette.faint.color) }
}

/// .login-card .primary: 100%, 36px, var(--send-btn-bg), white, radius 6px, 500.
struct PrimaryButtonStyle: ButtonStyle {
    @Environment(ThemeStore.self) private var theme
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(theme.rem(1, .medium)).foregroundStyle(.white)
            .frame(maxWidth: .infinity, minHeight: 36, maxHeight: 36)
            .background((configuration.isPressed ? theme.palette.sendBtnHover : theme.palette.sendBtn).color,
                        in: RoundedRectangle(cornerRadius: 6, style: .continuous))
            .opacity(enabled ? 1 : 0.45)
    }
}

/// The page's plain `button`: var(--bg), 1px var(--border), radius 4px, 32px, padding 0 10px; hovered/pressed:
/// color-mix(red 12%, bg) with a color-mix(red 65%, border) border.
struct PageButtonStyle: ButtonStyle {
    @Environment(ThemeStore.self) private var theme
    @Environment(\.isEnabled) private var enabled
    var radius: CGFloat = 4
    var height: CGFloat = 32
    var fullWidth = false
    var fontSize: CGFloat = 13
    var danger = false
    var primary = false

    func makeBody(configuration: Configuration) -> some View {
        let p = theme.palette, pressed = configuration.isPressed
        if primary {
            return AnyView(configuration.label
                .font(theme.font(fontSize, .medium)).foregroundStyle(.white)
                .padding(.horizontal, 12)
                .frame(maxWidth: fullWidth ? .infinity : nil, minHeight: height, maxHeight: height)
                .background((pressed ? p.sendBtnHover : p.sendBtn).color, in: RoundedRectangle(cornerRadius: radius, style: .continuous))
                .opacity(enabled ? 1 : 0.45))
        }
        return AnyView(configuration.label
            .font(theme.font(fontSize))
            .foregroundStyle(danger && pressed ? p.colorError.color : p.fg.color)
            .padding(.horizontal, 10)
            .frame(maxWidth: fullWidth ? .infinity : nil, minHeight: height, maxHeight: height)
            .box(pressed ? p.red.mix(p.bg, 0.12).color : p.bg.color,
                 border: pressed ? (danger ? p.colorError.color : p.red.mix(p.border, 0.65).color) : p.border.color, radius: radius)
            .opacity(enabled ? 1 : 0.45))
    }
}

/// A row that tints with the accent while pressed, as the page's :hover does (color-mix(red 8%, transparent)).
struct HoverTint: ButtonStyle {
    @Environment(ThemeStore.self) private var theme
    var radius: CGFloat = 4
    var amount: Double = 0.08
    var active = false
    var activeAmount: Double = 0.10
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .background(theme.palette.red.alpha(configuration.isPressed ? max(amount, active ? activeAmount : 0) + 0.04
                                                                          : active ? activeAmount : 0).color,
                        in: RoundedRectangle(cornerRadius: radius, style: .continuous))
            .contentShape(Rectangle())
    }
}

/// .login-card .error: .8rem, centered, margin-top .75rem.
struct CardError: View {
    @Environment(ThemeStore.self) private var theme
    let text: String?
    var body: some View {
        Text(text ?? " ").font(theme.rem(0.8)).foregroundStyle(theme.palette.error.color)
            .multilineTextAlignment(.center).frame(maxWidth: .infinity, minHeight: 15).padding(.top, 12)
    }
}

/// .switch: 22×12, var(--red) on, color-mix(fg 25%) off; an 8px white knob that springs.
struct MiniSwitch: View {
    @Environment(ThemeStore.self) private var theme
    let on: Bool
    var body: some View {
        Capsule().fill(on ? theme.accent : theme.palette.fg.alpha(0.25).color)
            .frame(width: 22, height: 12)
            .overlay(alignment: on ? .leading : .trailing) { Circle().fill(.white).frame(width: 8, height: 8).padding(2) }
            .animation(.spring(response: 0.25, dampingFraction: 0.55), value: on)
    }
}

/// The page's spinner, whirlpool(size): a spiral of 2.7 turns in 84 segments over a faint ring, a turn every 1.1 s,
/// in the theme's accent and border colors (white on the Connect button, where the page brightens it).
struct Whirl: View {
    @Environment(ThemeStore.self) private var theme
    var size: CGFloat = 14
    var onButton = false

    var body: some View {
        TimelineView(.animation) { context in
            Canvas { ctx, _ in
                let turns = 2.7, steps = 84, loop = 1.1
                let maxR = size / 2 - 1, lw: CGFloat = size > 30 ? 3 : size > 20 ? 2 : 1.5
                let rot = context.date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: loop) / loop * .pi * 2
                let c = size / 2
                func point(_ f: Double) -> CGPoint {
                    let a = f * turns * .pi * 2 + rot, r = Double(maxR) * pow(f, 0.82)
                    return CGPoint(x: Double(c) + cos(a) * r, y: Double(c) + sin(a) * r)
                }
                let fg = onButton ? Color.white : theme.accent, track = onButton ? Color.white : theme.border
                var ring = ctx; ring.opacity = 0.35
                let rr = maxR - lw / 2
                ring.stroke(Path(ellipseIn: CGRect(x: c - rr, y: c - rr, width: rr * 2, height: rr * 2)), with: .color(track), lineWidth: lw)
                for i in 1...steps {
                    let f = Double(i) / Double(steps)
                    var seg = Path(); seg.move(to: point(Double(i - 1) / Double(steps))); seg.addLine(to: point(f))
                    var g = ctx; g.opacity = 0.12 + pow(f, 1.8) * 0.72
                    g.stroke(seg, with: .color(fg), style: StrokeStyle(lineWidth: lw * (0.52 + f * 0.32), lineCap: .round, lineJoin: .round))
                }
                let head = point(1), hr = max(1.05, lw * 0.48)
                var h = ctx; h.opacity = 0.9
                h.fill(Path(ellipseIn: CGRect(x: head.x - hr, y: head.y - hr, width: hr * 2, height: hr * 2)), with: .color(fg))
            }
        }
        .frame(width: size, height: size)
        .accessibilityHidden(true)
    }
}

// MARK: - Menus (.pop)

/// One row of a .pop menu: "●" if current, the name, a description on the right; or a section head.
struct PopItem: Identifiable {
    let id = UUID()
    var head: String? = nil
    var label = ""
    var desc = ""
    var on = false
    var off = false
    var danger = false
    var icon: String? = nil
    var glyph: String? = nil       // a character for an icon (the reply actions' ✎ ✂ ? ⫝)
    var resendIcon = false
    var run: () -> Void = {}

    static func header(_ text: String) -> PopItem { PopItem(head: text) }
}

/// .pop: var(--panel), 1px border, radius 10px, padding 4px, shadow; items 32px tall, 13px, at .7 opacity, each
/// sliding in a little after the one before (overflow-item-in, 18 ms apart).
struct PopMenu: View {
    @Environment(ThemeStore.self) private var theme
    let items: [PopItem]
    var wide = false
    var close: () -> Void
    @State private var shown = false

    var body: some View {
        let p = theme.palette
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                ForEach(Array(items.enumerated()), id: \.element.id) { n, it in
                    if let head = it.head {
                        Text(head.uppercased()).font(theme.font(10)).tracking(0.4).foregroundStyle(p.fg.alpha(0.4).color)
                            .lineLimit(1).padding(.horizontal, 12).padding(.top, 6).padding(.bottom, 4)
                    } else {
                        Button { close(); it.run() } label: {
                            HStack(spacing: 10) {
                                if let icon = it.icon {
                                    Icon(icon, size: 14, color: it.danger ? p.colorError.color : p.fg.color)
                                } else {
                                    Text(it.on ? "●" : "").font(.system(size: 10)).foregroundStyle(p.red.color).frame(width: 12)
                                }
                                Text(it.label).font(theme.font(13)).foregroundStyle(it.danger ? p.colorError.color : p.fg.color)
                                    .lineLimit(1).fixedSize()
                                Text(it.desc).font(theme.font(11)).foregroundStyle(p.fg.alpha(0.45).color).lineLimit(1)
                                    .frame(maxWidth: .infinity, alignment: .trailing)
                            }
                            .padding(.horizontal, 12).frame(minHeight: 32)
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(PopRowStyle(danger: it.danger))
                        .opacity(it.off ? 0.45 : 1)
                        .offset(x: shown ? 0 : -6, y: shown ? 0 : 10)
                        .animation(.easeOut(duration: 0.08).delay(min(Double(n) * 0.018, 0.2)), value: shown)
                    }
                }
            }
            .padding(4)
        }
        .scrollBounceBehavior(.basedOnSize)
        .frame(minWidth: wide ? 260 : 170, maxWidth: min(380, UIScreen.main.bounds.width - 16))
        .frame(maxHeight: 340)
        .fixedSize(horizontal: false, vertical: true)
        .background { PanelBackground(radius: 10) }
        .overlay { RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(p.border.color, lineWidth: 1) }
        .shadow(color: .black.opacity(0.3), radius: 8, y: 4)
        .onAppear { shown = true }
    }
}

/// .msg-overflow-menu: var(--panel), 1px border, radius 6px, padding 4px, min-width 150px; items .8rem, 5px 8px,
/// a 16px icon, a faint line between them.
struct OverflowMenu: View {
    @Environment(ThemeStore.self) private var theme
    let items: [PopItem]
    var close: () -> Void

    var body: some View {
        let p = theme.palette
        VStack(alignment: .leading, spacing: 0) {
            ForEach(Array(items.enumerated()), id: \.element.id) { n, it in
                Button { close(); it.run() } label: {
                    HStack(spacing: 6) {
                        Group {
                            if it.resendIcon { Icon(def: IconData.resend, size: 13, color: p.fg.color) }
                            else if let icon = it.icon { Icon(icon, size: 14, color: p.fg.color) }
                            else if let g = it.glyph { Text(g).font(.system(size: 16)).foregroundStyle(p.fg.color) }
                        }
                        .frame(width: 16)
                        Text(it.label).font(theme.font(12.8)).foregroundStyle(p.fg.color).lineLimit(1).fixedSize()
                        Spacer(minLength: 0)
                    }
                    .padding(.vertical, 5).padding(.horizontal, 8)
                    .contentShape(Rectangle())
                }
                .buttonStyle(OverflowRowStyle())
                if n < items.count - 1 { Rectangle().fill(p.border.alpha(0.4).color).frame(height: 1) }
            }
        }
        .padding(4)
        .frame(minWidth: 150)
        .fixedSize()
        .background { PanelBackground(radius: 6) }
        .overlay { RoundedRectangle(cornerRadius: 6, style: .continuous).strokeBorder(p.border.color, lineWidth: 1) }
        .shadow(color: .black.opacity(0.4), radius: 8, y: 4)
    }
}

private struct OverflowRowStyle: ButtonStyle {
    @Environment(ThemeStore.self) private var theme
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .background(theme.palette.red.alpha(configuration.isPressed ? 0.08 : 0).color, in: RoundedRectangle(cornerRadius: 4, style: .continuous))
    }
}

private struct PopRowStyle: ButtonStyle {
    @Environment(ThemeStore.self) private var theme
    var danger = false
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .opacity(configuration.isPressed ? 1 : 0.85)
            .background((danger ? theme.palette.colorError.alpha(configuration.isPressed ? 0.12 : 0)
                                : theme.palette.fg.alpha(configuration.isPressed ? 0.08 : 0)).color,
                        in: RoundedRectangle(cornerRadius: 6, style: .continuous))
    }
}

/// Shows a .pop menu over everything, anchored to a point; a tap beside it closes it.
struct MenuHost: ViewModifier {
    @Binding var menu: MenuRequest?

    func body(content: Content) -> some View {
        content.overlay {
            if let m = menu {
                GeometryReader { geo in
                    ZStack(alignment: .topLeading) {
                        Color.black.opacity(0.001).ignoresSafeArea().onTapGesture { menu = nil }
                        Group {
                            if m.overflow { OverflowMenu(items: m.items) { menu = nil } }
                            else { PopMenu(items: m.items, wide: m.wide) { menu = nil } }
                        }
                            .fixedSize()
                            .alignmentGuide(.leading) { d in
                                let px = m.point.x - geo.frame(in: .global).minX     // the point is in screen coordinates
                                let x = m.alignRight ? px - d.width : px
                                return -max(8, min(x, geo.size.width - d.width - 8))
                            }
                            .alignmentGuide(.top) { d in
                                let py = m.point.y - geo.frame(in: .global).minY
                                let y = m.above ? py - d.height - (m.overflow ? 4 : 8) : py + 6
                                return -max(8, min(y, geo.size.height - d.height - 8))
                            }
                            .transition(.scale(scale: 0.96, anchor: m.above ? .bottom : .top).combined(with: .opacity))
                    }
                }
                .ignoresSafeArea(.keyboard)
            }
        }
        .animation(.easeOut(duration: 0.12), value: menu?.id)
    }
}

struct MenuRequest: Identifiable {
    let id = UUID()
    var items: [PopItem]
    var point: CGPoint
    var above = false
    var alignRight = false
    var wide = false
    var overflow = false           // .msg-overflow-menu (a reply's ···) instead of a .pop
}

extension View {
    func menuHost(_ menu: Binding<MenuRequest?>) -> some View { modifier(MenuHost(menu: menu)) }
}

// MARK: - Toasts

/// .toast: var(--panel), a 3px colored left border, radius 8px, 12px text, sliding in from the right.
struct ToastView: View {
    @Environment(ThemeStore.self) private var theme
    let toast: Toast

    var body: some View {
        let p = theme.palette
        let c: RGB = toast.kind == .success ? p.colorSuccess : toast.kind == .error ? p.colorError : toast.kind == .warning ? p.colorWarning : p.red
        HStack(alignment: .top, spacing: 8) {
            Icon(toast.kind == .success ? "check" : toast.kind == .error ? "x" : toast.kind == .warning ? "alert" : "info",
                 size: 16, color: c.color, strokeWidth: 2.2).padding(.top, 3)
            Text(toast.text).font(theme.font(12)).foregroundStyle(p.fg.color).lineSpacing(2)
                .padding(.vertical, 3).frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(.vertical, 9).padding(.leading, 10).padding(.trailing, 12)
        .frame(minWidth: min(240, UIScreen.main.bounds.width - 32), maxWidth: min(420, UIScreen.main.bounds.width - 32), alignment: .leading)
        .fixedSize(horizontal: true, vertical: false)
        .background { PanelBackground(radius: 8) }
        .overlay {
            RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(c.alpha(0.3).color, lineWidth: 1)
        }
        .overlay(alignment: .leading) {
            UnevenRoundedRectangle(topLeadingRadius: 8, bottomLeadingRadius: 8).fill(c.color).frame(width: 3)
        }
        .shadow(color: .black.opacity(0.2), radius: 6, y: 4)
    }
}

struct Toast: Identifiable, Equatable {
    enum Kind { case info, success, error, warning }
    let id = UUID()
    let text: String
    let kind: Kind
}

struct PressScale: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.scaleEffect(configuration.isPressed ? 0.92 : 1).animation(.easeOut(duration: 0.15), value: configuration.isPressed)
    }
}
