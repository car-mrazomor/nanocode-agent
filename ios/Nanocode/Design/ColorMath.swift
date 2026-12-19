import SwiftUI

/// A color as the page computes with it: sRGB, 0…255 channels, an alpha. Everything the theme derives (hsl
/// syntax colors, color-mix(), luminance) is done here, value for value as in nanokit/web/index.html.
struct RGB: Equatable, Hashable, Codable {
    var r: Double, g: Double, b: Double, a: Double = 1

    init(_ r: Double, _ g: Double, _ b: Double, _ a: Double = 1) { self.r = r; self.g = g; self.b = b; self.a = a }

    /// hexToRgb: #rgb or #rrggbb (#rrggbbaa too); anything else is black, as the page's fallback.
    init(hex: String) {
        var h = hex.trimmingCharacters(in: .whitespaces)
        if h.hasPrefix("#") { h.removeFirst() }
        if h.count == 3 { h = h.map { "\($0)\($0)" }.joined() }
        var v: UInt64 = 0
        guard (h.count == 6 || h.count == 8), Scanner(string: h).scanHexInt64(&v) else { self.init(0, 0, 0); return }
        if h.count == 8 {
            self.init(Double((v >> 24) & 255), Double((v >> 16) & 255), Double((v >> 8) & 255), Double(v & 255) / 255)
        } else {
            self.init(Double((v >> 16) & 255), Double((v >> 8) & 255), Double(v & 255))
        }
    }

    static func isHex(_ s: String) -> Bool { s.range(of: "^#[0-9a-fA-F]{6}$", options: .regularExpression) != nil }

    var hex: String {
        let c = { (x: Double) in String(format: "%02x", Int(max(0, min(255, x.rounded())))) }
        return "#" + c(r) + c(g) + c(b)
    }

    var color: Color { Color(.sRGB, red: r / 255, green: g / 255, blue: b / 255, opacity: a) }
    var uiColor: UIColor { UIColor(red: r / 255, green: g / 255, blue: b / 255, alpha: a) }

    /// color-mix(in srgb, self p, other): premultiplied, as CSS mixes.
    func mix(_ other: RGB, _ p: Double) -> RGB {
        let q = 1 - p
        let a = self.a * p + other.a * q
        guard a > 0 else { return RGB(0, 0, 0, 0) }
        return RGB((r * self.a * p + other.r * other.a * q) / a, (g * self.a * p + other.g * other.a * q) / a,
                   (b * self.a * p + other.b * other.a * q) / a, a)
    }
    /// color-mix(in srgb, self p, transparent)
    func alpha(_ p: Double) -> RGB { RGB(r, g, b, a * p) }

    /// The page's luminance(): (0.299 r + 0.587 g + 0.114 b) / 255.
    var luminance: Double { (0.299 * r + 0.587 * g + 0.114 * b) / 255 }

    /// hexToHSL: [h 0…360, s 0…100, l 0…100]
    var hsl: (h: Double, s: Double, l: Double) {
        let R = r / 255, G = g / 255, B = b / 255, mx = max(R, G, B), mn = min(R, G, B)
        let l = (mx + mn) / 2
        var h = 0.0, s = 0.0
        if mx != mn {
            let d = mx - mn
            s = l > 0.5 ? d / (2 - mx - mn) : d / (mx + mn)
            if mx == R { h = ((G - B) / d + (G < B ? 6 : 0)) / 6 }
            else if mx == G { h = ((B - R) / d + 2) / 6 }
            else { h = ((R - G) / d + 4) / 6 }
        }
        return (h * 360, s * 100, l * 100)
    }

    /// hslToHex
    static func hsl(_ h: Double, _ s: Double, _ l: Double) -> RGB {
        let h = (h.truncatingRemainder(dividingBy: 360) + 360).truncatingRemainder(dividingBy: 360)
        let s = max(0, min(100, s)) / 100, l = max(0, min(100, l)) / 100
        let a = s * min(l, 1 - l)
        func f(_ n: Double) -> Double {
            let k = (n + h / 30).truncatingRemainder(dividingBy: 12)
            return l - a * max(-1, min(k - 3, 9 - k, 1))
        }
        // the page rounds each channel to a byte through hex
        return RGB((f(0) * 255).rounded(), (f(8) * 255).rounded(), (f(4) * 255).rounded())
    }
}

extension Color {
    init(rgb: RGB) { self = rgb.color }
}

extension RGB {
    /// A color from a color picker.
    init(_ ui: UIColor) {
        var r: CGFloat = 0, g: CGFloat = 0, b: CGFloat = 0, a: CGFloat = 0
        ui.getRed(&r, green: &g, blue: &b, alpha: &a)
        self.init(Double(r) * 255, Double(g) * 255, Double(b) * 255, Double(a))
    }
}
