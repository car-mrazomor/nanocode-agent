import SwiftUI

// Shared with the offline app (../../nanocode-local): Markdown and code blocks in the theme, the share sheet.
// Nothing here may use the server (ChatModel, Client).

/// The text size inside bubbles: .95em × --b-size of the chat's 16px (on a phone: the same).
struct ChatMetrics {
    let theme: ThemeStore
    var size: CGFloat? = nil             // another text size (a note card's 14px)
    var body: CGFloat { size ?? 16 * 0.95 * theme.bubbles.size / 100 }
    var bodyFont: Font { theme.font(body) }
    var codeFont: Font { theme.font(body * 0.85, mono: true) }
}

// MARK: - Markdown body

private struct UIFontKey: EnvironmentKey { static let defaultValue = false }
extension EnvironmentValues {
    /// Text in var(--ui-font) (the Notes pane, the windows) instead of the theme's family.
    var uiFont: Bool { get { self[UIFontKey.self] } set { self[UIFontKey.self] = newValue } }
}

struct MarkdownView: View {
    @Environment(ThemeStore.self) private var theme
    let text: String
    var size: CGFloat? = nil
    var plainHeadings = false              // outside a message (a notebook's text cell): the browser's h1–h4, in the text's color
    @Environment(\.uiFont) private var uiFont
    private func tf(_ px: CGFloat, _ w: Font.Weight = .regular) -> Font { uiFont ? theme.ui(px, w) : theme.font(px, w) }
    var body: some View {
        let p = theme.palette, m = ChatMetrics(theme: theme, size: size)
        let blocks = Markdown.parse(text)
        VStack(alignment: .leading, spacing: 8) {
            ForEach(Array(blocks.enumerated()), id: \.offset) { _, b in block(b, p, m) }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder private func block(_ b: MDBlock, _ p: Palette, _ m: ChatMetrics) -> some View {
        let f = tf(m.body), cf = theme.font(m.body * 0.9, mono: true)
        switch b {
        case .heading(let l, let t):
            let scale: CGFloat = (plainHeadings ? [2, 1.5, 1.17, 1] : [1.15, 1.1, 1.05, 1.02])[min(l, 4) - 1]
            let color = plainHeadings ? p.fg : [p.h1, p.h2, p.h3, p.h4][min(l, 4) - 1]
            let hf = tf(m.body * scale, l == 1 ? .bold : .semibold)
            Text(Markdown.inline(t, p, font: hf, codeFont: cf, base: color)).lineSpacing(m.body * 0.3).padding(.top, 2)
        case .paragraph(let lines):
            Text(Markdown.inline(lines.joined(separator: "\n"), p, font: f, codeFont: cf, base: p.fg))
                .lineSpacing(m.body * 0.5).textSelection(.enabled)
        case .list(let ordered, let items):
            VStack(alignment: .leading, spacing: m.body * 0.3) {
                ForEach(Array(items.enumerated()), id: \.offset) { i, it in
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        Text(ordered ? "\(i + 1)." : "•").font(f).foregroundStyle(p.mdListMarker.color)
                        Text(Markdown.inline(it, p, font: f, codeFont: cf, base: p.fg)).lineSpacing(m.body * 0.5)
                    }
                }
            }
            .padding(.leading, m.body * 0.4)
        case .table(let rows):
            ScrollView(.horizontal, showsIndicators: false) {
                Grid(alignment: .leading, horizontalSpacing: 0, verticalSpacing: 0) {
                    ForEach(Array(rows.enumerated()), id: \.offset) { r, row in
                        GridRow {
                            ForEach(Array(row.enumerated()), id: \.offset) { _, cell in
                                Text(Markdown.inline(cell, p, font: tf(m.body * 0.9, r == 0 ? .semibold : .regular), codeFont: cf,
                                                     base: r == 0 ? p.mdTableHeader : p.fg))
                                    .padding(.horizontal, 12).padding(.vertical, r == 0 ? 6 : 5)
                                    .frame(minWidth: 70, maxHeight: .infinity, alignment: .leading)
                                    .background(r == 0 ? p.fg.alpha(0.07).color : .clear)
                                    .border(p.border.color, width: 0.5)
                            }
                        }
                    }
                }
                .overlay(Rectangle().strokeBorder(p.border.color, lineWidth: 0.5))
            }
        case .quote(let q):
            Text(Markdown.inline(q, p, font: f, codeFont: cf, base: p.mdQuoteText.alpha(0.75)))
                .lineSpacing(m.body * 0.5)
                .padding(.vertical, 4).padding(.horizontal, 12)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(p.bg.color, in: UnevenRoundedRectangle(bottomTrailingRadius: 6, topTrailingRadius: 6))
                .overlay(alignment: .leading) { Rectangle().fill(p.mdQuoteBorder.color).frame(width: 3) }
        case .rule:
            LinearGradient(colors: [.clear, p.mdRule.color, .clear], startPoint: .leading, endPoint: .trailing).frame(height: 1).padding(.vertical, 4)
        case .code(let lang, let code):
            CodeBlock(lang: lang, code: code)
        }
    }
}

/// .msg .body pre: var(--hl-bg), 1px border, radius 8, padding 10 14, .85em, and the copy button (always shown on touch).
struct CodeBlock: View {
    @Environment(ThemeStore.self) private var theme
    let lang: String
    let code: String
    @State private var copied = false
    var body: some View {
        let p = theme.palette, m = ChatMetrics(theme: theme)
        ScrollView(.horizontal, showsIndicators: false) {
            Text(Highlight.attributed(code, lang: lang, p, font: m.codeFont))
                .lineSpacing(m.body * 0.85 * 0.5)
                .fixedSize()
                .padding(.vertical, 10).padding(.leading, 14).padding(.trailing, 40)
                .textSelection(.enabled)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(p.hlBg.color, in: RoundedRectangle(cornerRadius: 8, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(p.border.color))
        .overlay(alignment: .topTrailing) {
            Button {
                UIPasteboard.general.string = code
                copied = true
                Task { try? await Task.sleep(nanoseconds: 1_500_000_000); copied = false }
            } label: {
                Icon(copied ? "check" : "copy", size: 13, color: copied ? p.colorSuccess.color : p.fg.alpha(0.65).color)
                    .frame(width: 24, height: 24)
                    .box(p.panel.color, border: copied ? p.colorSuccess.color : p.border.color, radius: 6)
            }
            .buttonStyle(.plain).padding(6)
        }
    }
}

struct ShareItem: Identifiable { let url: URL; var id: String { url.absoluteString } }

struct ShareSheet: UIViewControllerRepresentable {
    let items: [Any]
    func makeUIViewController(context: Context) -> UIActivityViewController { UIActivityViewController(activityItems: items, applicationActivities: nil) }
    func updateUIViewController(_ vc: UIActivityViewController, context: Context) {}
}

// MARK: - Typing

/// .msg.typing: the wave (▁▂▃ …, 120 ms a frame) in red and "Processing request · 1.2s" with the dots.
