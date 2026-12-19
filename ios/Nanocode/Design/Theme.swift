import SwiftUI
import Observation

// The page's theme engine (nanokit/web/index.html, "The theme engine"), ported: five colors per theme from which
// everything else is derived, the same presets, the terminal's themes from the server, and the same defaults.

/// A theme's colors: the five, plus what a theme may override (`advanced`, by the page's ADV keys) and the full
/// palette a terminal theme carries (`extra`).
struct ThemeColors: Codable, Equatable, Hashable {
    var bg: String, fg: String, panel: String, border: String, red: String
    var advanced: [String: String]? = nil
    var extra: [String: String]? = nil
}

/// What is applied: a theme's colors and the options it comes with (resolve() in the page).
struct ThemeSpec: Codable, Equatable {
    var name: String
    var colors: ThemeColors
    var pattern: String = "none"
    var effectColor: String = ""
    var effectIntensity: Double = 1
    var effectSize: Double = 1
    var effectSpeed: Double = 1
    var font: String = "mono"            // mono, sans, serif
    var density: String = "comfortable"  // comfortable, compact, spacious
    var frosted: Bool = false
}

enum Presets {
    static let defaultTheme = "midnight"
    static let order = ["dark", "light", "midnight", "cyberpunk", "retrowave", "forest", "ocean", "ume", "terminal", "organs",
                        "gpt", "claude", "cute", "eclipse", "porcelain", "arcade", "blueprint", "monolith", "yoyo"]
    static let themes: [String: ThemeColors] = [
        "dark": .init(bg: "#282c34", fg: "#9cdef2", panel: "#111111", border: "#355a66", red: "#e06c75"),
        "light": .init(bg: "#f3f5f7", fg: "#26313a", panel: "#ffffff", border: "#cbd3da", red: "#b34d5c"),
        "midnight": .init(bg: "#0d1117", fg: "#c9d1d9", panel: "#161b22", border: "#30363d", red: "#f85149"),
        "cyberpunk": .init(bg: "#10121a", fg: "#9bdde0", panel: "#171a26", border: "#514b78", red: "#d45aa8"),
        "retrowave": .init(bg: "#1a1a2e", fg: "#e94560", panel: "#16213e", border: "#533483", red: "#e94560"),
        "forest": .init(bg: "#1b2a1b", fg: "#a8d5a2", panel: "#142414", border: "#3d6b3d", red: "#7cb871"),
        "ocean": .init(bg: "#0b1a2c", fg: "#64d2ff", panel: "#091422", border: "#1e5074", red: "#4facfe"),
        "ume": .init(bg: "#271d2b", fg: "#f1d8e9", panel: "#1d1721", border: "#66475f", red: "#d98bb7"),
        "terminal": .init(bg: "#0b1110", fg: "#b8e6c1", panel: "#080d0c", border: "#28553a", red: "#6bd38b"),
        "organs": .init(bg: "#0a0406", fg: "#efe1c8", panel: "#15080a", border: "#3a1519", red: "#c83240"),
        "gpt": .init(bg: "#212121", fg: "#ececec", panel: "#171717", border: "#424242", red: "#949494",
                     advanced: ["sendBtnBg": "#949494", "sendBtnHover": "#7f7f7f", "userBubbleBg": "#2f2f2f", "aiBubbleBg": "#171717",
                                "inputBg": "#2f2f2f", "brandColor": "#ffffff"]),
        "claude": .init(bg: "#1f1e1b", fg: "#f5f1e8", panel: "#2b2926", border: "#514b43", red: "#d97757"),
        "cute": .init(bg: "#fff4f7", fg: "#63394d", panel: "#fffafd", border: "#edc7d5", red: "#d65f88"),
        "eclipse": .init(bg: "#17191c", fg: "#e8e4dc", panel: "#0f1113", border: "#3c4248", red: "#46c2b3"),
        "porcelain": .init(bg: "#edf0f2", fg: "#252a30", panel: "#ffffff", border: "#c7cdd2", red: "#3478c9"),
        "arcade": .init(bg: "#15131d", fg: "#f4e85c", panel: "#0b1720", border: "#305f68", red: "#ff4f91"),
        "blueprint": .init(bg: "#10263b", fg: "#e8f1f5", panel: "#091a29", border: "#48758d", red: "#e6b84a"),
        "monolith": .init(bg: "#202020", fg: "#d8d8d2", panel: "#121212", border: "#50504b", red: "#b6e05c"),
        "yoyo": .init(bg: "#211f23", fg: "#dfdbd7", panel: "#141415", border: "#3e5146", red: "#e09d6c"),
    ]
    static let display = ["dark": "original", "ocean": "starfield", "gpt": "GPT"]
    static let pattern = ["dark": "none", "light": "dots", "midnight": "rain", "cyberpunk": "synapse", "retrowave": "embers",
                          "forest": "petals", "ocean": "starfield-depth", "terminal": "ascii-fireflies", "organs": "rain", "ume": "petals",
                          "cute": "sparkles", "eclipse": "starfield-depth", "porcelain": "dots", "arcade": "synapse", "blueprint": "dots",
                          "monolith": "perlin-flow", "yoyo": "ascii-fireflies"]
    static let effectColor = ["midnight": "#ffffff", "cyberpunk": "#62c4c7", "organs": "#451616", "cute": "#ff8cb8", "ume": "#f5a0c0",
                              "eclipse": "#46c2b3", "arcade": "#ff4f91", "blueprint": "#e6b84a", "monolith": "#b6e05c", "yoyo": "#b8e6c1"]
    static let intensity = ["midnight": 0.5, "cyberpunk": 0.55, "terminal": 0.8, "yoyo": 0.8, "organs": 0.75]
    static let size = ["organs": 0.75]
    static let speed = ["organs": 0.05]
    /// Backgrounds that suit the terminal themes, which don't name one (SERVER_PATTERN).
    static let serverPattern: [String: (String, String)] = [
        "tokyonight": ("constellations", "#7aa2f7"), "catppuccin": ("sparkles", "#cba6f7"), "gruvbox": ("embers", "#fe8019"),
        "nord": ("rain", "#88c0d0"), "dracula": ("rain", "#bd93f9"), "everforest": ("petals", "#d699b6"),
        "solarized-dark": ("constellations", "#268bd2"), "kanagawa": ("petals", "#d27e99"), "rosepine": ("petals", "#ebbcba"),
        "github-light": ("dots", ""),
    ]
    static let patterns: [(String, String)] = [("none", "None"), ("dots", "Dots"), ("synapse", "Synapse"), ("rain", "Rain"),
        ("constellations", "Constellations"), ("petals", "Petals"), ("sparkles", "Sparkles"), ("embers", "Embers"),
        ("starfield-depth", "Starfield"), ("ascii-fireflies", "ASCII Fireflies"), ("perlin-flow", "Perlin Flow")]
    static let fonts: [(String, String)] = [("mono", "Monospace"), ("sans", "Sans-serif"), ("serif", "Serif")]
    static let densities: [(String, String)] = [("comfortable", "Comfortable"), ("compact", "Compact"), ("spacious", "Spacious")]

    /// The logos drawn in a theme's colors (nanokit/web/logos/<theme>.png).
    static let logos: Set<String> = ["arcade", "blueprint", "catppuccin", "claude", "cute", "cyberpunk", "dark", "dracula", "eclipse",
        "everforest", "forest", "github-light", "gpt", "gruvbox", "kanagawa", "light", "monolith", "nanocode", "nord", "ocean", "one-dark",
        "opencode", "organs", "porcelain", "retrowave", "rosepine", "solarized-dark", "terminal", "tokyonight", "ume", "yoyo"]

    /// fromServer: a terminal theme (bg, panel, text, accent, accent2…) in the page's five-color form.
    static func fromServer(_ t: [String: String]) -> ThemeColors? {
        guard let bg = t["bg"], let text = t["text"] else { return nil }
        var extra: [String: String] = [:]
        for k in ["accent2", "pink", "cyan", "success", "error", "warning", "think", "muted", "faint", "panel2"] {
            if let v = t[k], RGB.isHex(v) { extra[k] = v }
        }
        let panel = t["panel"] ?? bg, border = t["border"] ?? t["panel2"] ?? bg, accent = t["accent"] ?? text
        var adv: [String: String] = ["userBubbleBg": bg, "aiBubbleBg": panel, "bubbleBorder": border, "sidebarBg": panel,
                                     "inputBg": panel, "inputBorder": border, "sendBtnBg": accent, "sendBtnHover": accent,
                                     "codeBg": t["panel2"] ?? panel, "codeFg": text]
        adv = adv.filter { RGB.isHex($0.value) }
        return ThemeColors(bg: bg, fg: text, panel: panel, border: border, red: accent, advanced: adv, extra: extra)
    }
}

/// Every CSS variable the page sets from a theme (applyColors), resolved.
struct Palette {
    let bg, fg, panel, border, red: RGB
    // syntax (--hl-*)
    let hlBg, hlFg, keyword, string, comment, function, number, builtin, variable, params: RGB
    // advanced (ADV) with their derived defaults
    let userBubbleBg, aiBubbleBg, bubbleBorder, sidebarBg, brand, brandMixTo, hamburger, inputBg, inputBorder, sendBtn,
        sendBtnHover, codeBg, codeFg: RGB
    let h1, h2, h3, h4, h5, h6, mdBold, mdItalic, mdBoldItalic, mdStrike, mdInlineCode, mdQuoteText, mdQuoteBorder, mdRule,
        mdListMarker, mdLink, mdLinkUnderline, mdTableHeader, toggleActive: RGB
    let modelName: RGB
    // nanocode's names (command output, tool pages)
    let accent2, cyan, pink, think, error, success, warning, muted, faint, panel2: RGB
    // :root constants the themes don't change
    let colorError = RGB(hex: "#ff4444"), colorSuccess = RGB(hex: "#4caf50"), colorWarning = RGB(hex: "#f0ad4e"),
        colorMutedAlt = RGB(hex: "#6b7280")
    let light: Bool

    init(_ c: ThemeColors) {
        bg = RGB(hex: c.bg); fg = RGB(hex: c.fg); panel = RGB(hex: c.panel); border = RGB(hex: c.border); red = RGB(hex: c.red)
        // deriveSyntaxColors
        let (fgH, fgS, fgL) = fg.hsl, (bgH, bgS, bgL) = bg.hsl, (redH, redS, _) = red.hsl
        let dark = bgL < 50
        let codeBgL = dark ? max(bgL - 4, 0) : min(bgL + 4, 100)
        let synBg = RGB.hsl(bgH, bgS, codeBgL)
        var kw = RGB.hsl((redH + 280).truncatingRemainder(dividingBy: 360), min(redS + 10, 80), dark ? 70 : 45)
        var str = RGB.hsl(40, min(fgS + 20, 70), dark ? 72 : 42)
        var com = RGB.hsl(fgH, max(fgS - 20, 5), fgL * 0.5 + bgL * 0.5)
        var fn = RGB.hsl(210, min(fgS + 20, 75), dark ? 70 : 45)
        var numC = RGB.hsl(20, min(fgS + 15, 65), dark ? 68 : 48)
        var bi = RGB.hsl(180, min(fgS + 15, 60), dark ? 65 : 40)
        var va = RGB.hsl((fgH + 30).truncatingRemainder(dividingBy: 360), min(fgS + 5, 60), fgL)
        let pa = RGB.hsl(fgH, max(fgS - 5, 10), dark ? min(fgL + 8, 85) : max(fgL - 8, 25))
        var hb = synBg
        let x = (c.extra ?? [:]).mapValues { RGB(hex: $0) }
        if let v = x["accent"] { fn = v }
        if let v = x["accent2"] { kw = v }
        if let v = x["cyan"] { bi = v }
        if let v = x["warning"] { str = v }
        if let v = x["think"] { numC = v }
        if let v = x["muted"] { com = v }
        if let v = x["text"] { va = v }
        if let v = x["panel2"] { hb = v }
        hlBg = hb; hlFg = fg; keyword = kw; string = str; comment = com; function = fn; number = numC; builtin = bi; variable = va; params = pa
        // computeAdvancedDefaults (from the derived syntax, before a terminal theme's palette replaced it)
        let synKw = RGB.hsl((redH + 280).truncatingRemainder(dividingBy: 360), min(redS + 10, 80), dark ? 70 : 45)
        let synStr = RGB.hsl(40, min(fgS + 20, 70), dark ? 72 : 42)
        let synFn = RGB.hsl(210, min(fgS + 20, 75), dark ? 70 : 45)
        let synNum = RGB.hsl(20, min(fgS + 15, 65), dark ? 68 : 48)
        let synBi = RGB.hsl(180, min(fgS + 15, 60), dark ? 65 : 40)
        let synVa = RGB.hsl((fgH + 30).truncatingRemainder(dividingBy: 360), min(fgS + 5, 60), fgL)
        let adv = (c.advanced ?? [:]).filter { RGB.isHex($0.value) }.mapValues { RGB(hex: $0) }
        func a(_ k: String, _ d: RGB) -> RGB { adv[k] ?? d }
        userBubbleBg = a("userBubbleBg", bg); aiBubbleBg = a("aiBubbleBg", panel); bubbleBorder = a("bubbleBorder", border)
        sidebarBg = a("sidebarBg", panel); brand = a("brandColor", red); brandMixTo = a("brandMixTo", fg); hamburger = a("hamburgerColor", fg)
        inputBg = a("inputBg", panel); inputBorder = a("inputBorder", border); sendBtn = a("sendBtnBg", red); sendBtnHover = a("sendBtnHover", red)
        codeBg = a("codeBg", synBg); codeFg = a("codeFg", fg)
        h1 = a("markdownHeading1", synKw); h2 = a("markdownHeading2", synFn); h3 = a("markdownHeading3", synStr)
        h4 = a("markdownHeading4", synBi); h5 = a("markdownHeading5", synVa); h6 = a("markdownHeading6", synNum)
        mdBold = a("markdownBold", synBi); mdItalic = a("markdownItalic", pa); mdBoldItalic = a("markdownBoldItalic", synKw)
        mdStrike = a("markdownStrikethrough", fg); mdInlineCode = a("markdownInlineCode", synStr); mdQuoteText = a("markdownQuoteText", fg)
        mdQuoteBorder = a("markdownQuoteBorder", synFn); mdRule = a("markdownRule", border); mdListMarker = a("markdownListMarker", synFn)
        mdLink = a("markdownLink", synFn); mdLinkUnderline = a("markdownLinkUnderline", synFn); mdTableHeader = a("markdownTableHeader", synKw)
        toggleActive = a("toggleActive", red)
        modelName = adv["modelNameColor"] ?? RGB.hsl(32, 55, 65)
        accent2 = x["accent2"] ?? synKw; cyan = x["cyan"] ?? synBi; pink = x["pink"] ?? red; think = x["think"] ?? synNum
        error = x["error"] ?? RGB(hex: "#ff4444"); success = x["success"] ?? RGB(hex: "#4caf50"); warning = x["warning"] ?? RGB(hex: "#f0ad4e")
        muted = x["muted"] ?? fg.alpha(0.65); faint = x["faint"] ?? fg.alpha(0.40)
        panel2 = x["panel2"] ?? panel.mix(fg, 0.82)
        light = bg.luminance > 0.6
    }
}

/// The bubbles (Theme → Customize → Bubbles): the same in every theme.
struct Bubbles: Codable, Equatable {
    struct Side: Codable, Equatable {
        var bg = true, border = true, bar = false, name = true, time = true
        var radius: Double = 18, pad: Double = 10
    }
    var user = Side(), ai = Side()
    var max: Double = 85, size: Double = 100
    var footer = true, copy = true, shadow = false

    static let styles: [(String, String, Bubbles)] = {
        var compact = Bubbles(); compact.user.pad = 6; compact.user.radius = 12; compact.ai.pad = 6; compact.ai.radius = 12
        compact.size = 92; compact.max = 100
        var minimal = Bubbles(); minimal.ai.bg = false; minimal.ai.border = false; minimal.ai.radius = 0; minimal.ai.pad = 4; minimal.max = 100
        var flat = Bubbles(); flat.user.border = false; flat.user.bar = true; flat.user.radius = 6; flat.user.pad = 8
        flat.ai.bg = false; flat.ai.border = false; flat.ai.radius = 0; flat.ai.pad = 4; flat.max = 100
        return [("bubbles", "Bubbles", Bubbles()), ("compact", "Compact", compact),
                ("minimal", "Minimal (plain replies)", minimal), ("flat", "Flat (like the terminal)", flat)]
    }()
}

/// The theme in use, for every view: what it is (spec), its resolved colors (palette), the bubbles, and the
/// terminal's themes the server offers. Remembered between launches, the same for every server.
@Observable
final class ThemeStore {
    private(set) var spec: ThemeSpec
    private(set) var palette: Palette
    var bubbles: Bubbles { didSet { save() } }
    private(set) var serverThemes: [String: ThemeColors] = [:]
    var customThemes: [String: ThemeSpec] = [:] { didSet { save() } }

    private let key = "nanocode.native.theme.v2", bubblesKey = "nanocode.native.bubbles", serverKey = "nanocode.native.serverThemes",
                customKey = "nanocode.native.customThemes"

    init() {
        let d = UserDefaults.standard, dec = JSONDecoder()
        let s = d.data(forKey: key).flatMap { try? dec.decode(ThemeSpec.self, from: $0) } ?? ThemeStore.resolve(Presets.defaultTheme, server: [:])
        spec = s
        palette = Palette(s.colors)
        bubbles = d.data(forKey: bubblesKey).flatMap { try? dec.decode(Bubbles.self, from: $0) } ?? Bubbles()
        serverThemes = d.data(forKey: serverKey).flatMap { try? dec.decode([String: ThemeColors].self, from: $0) } ?? [:]
        customThemes = d.data(forKey: customKey).flatMap { try? dec.decode([String: ThemeSpec].self, from: $0) } ?? [:]
        #if DEBUG
        if let t = ProcessInfo.processInfo.environment["NANOCODE_DEV_THEME"] { pick(t) }
        #endif
    }

    /// resolve(name): a theme with the background and options it comes with.
    static func resolve(_ name: String, server: [String: ThemeColors], custom: [String: ThemeSpec] = [:]) -> ThemeSpec {
        if let c = Presets.themes[name] {
            return ThemeSpec(name: name, colors: c, pattern: Presets.pattern[name] ?? "none", effectColor: Presets.effectColor[name] ?? "",
                             effectIntensity: Presets.intensity[name] ?? 1, effectSize: Presets.size[name] ?? 1,
                             effectSpeed: Presets.speed[name] ?? 1)
        }
        if let c = custom[name] { return c }
        if let c = server[name] {
            let (p, ec) = Presets.serverPattern[name] ?? ("none", "")
            return ThemeSpec(name: name, colors: c, pattern: p, effectColor: ec)
        }
        return resolve(Presets.defaultTheme, server: [:])
    }

    func exists(_ name: String) -> Bool { Presets.themes[name] != nil || serverThemes[name] != nil || customThemes[name] != nil }

    /// Pick a theme from the list (Theme → Themes).
    func pick(_ name: String) {
        apply(ThemeStore.resolve(name, server: serverThemes, custom: customThemes))
    }

    /// Apply a spec as it is (Customize changes one value at a time).
    func apply(_ s: ThemeSpec) {
        withAnimation(.easeInOut(duration: 0.25)) {     // body { transition: background-color .25s, color .25s }
            spec = s
            palette = Palette(s.colors)
        }
        save()
    }

    /// The terminal's themes, as /v1/workspace lists them.
    func registerServerThemes(_ themes: [String: [String: String]]) {
        var out: [String: ThemeColors] = [:]
        for (name, t) in themes { if let c = Presets.fromServer(t) { out[name] = c } }
        serverThemes = out
        if let data = try? JSONEncoder().encode(out) { UserDefaults.standard.set(data, forKey: serverKey) }
        // a terminal theme picked before: its colors as the server has them now
        if let c = out[spec.name], Presets.themes[spec.name] == nil, customThemes[spec.name] == nil, c != spec.colors {
            var s = spec; s.colors = c; apply(s)
        }
    }

    private func save() {
        let e = JSONEncoder(), d = UserDefaults.standard
        if let data = try? e.encode(spec) { d.set(data, forKey: key) }
        if let data = try? e.encode(bubbles) { d.set(data, forKey: bubblesKey) }
        if let data = try? e.encode(customThemes) { d.set(data, forKey: customKey) }
    }

    // MARK: Shortcuts for views

    var p: Palette { palette }
    var bg: Color { palette.bg.color }
    var fg: Color { palette.fg.color }
    var panel: Color { palette.panel.color }
    var border: Color { palette.border.color }
    var accent: Color { palette.red.color }
    var scheme: ColorScheme { palette.light ? .light : .dark }
    var effectColor: RGB { RGB.isHex(spec.effectColor) ? RGB(hex: spec.effectColor) : palette.fg }

    /// The density: the page's root font size (87.5 %, 100 %, 112.5 %).
    var scale: CGFloat { spec.density == "compact" ? 0.875 : spec.density == "spacious" ? 1.125 : 1 }

    /// A font at the page's size in px (scaled by the density), in the theme's family.
    func font(_ px: CGFloat, _ weight: Font.Weight = .regular, mono: Bool = false) -> Font {
        let size = px * scale
        if mono { return .system(size: size, weight: weight, design: .monospaced) }
        switch spec.font {
        case "sans": return .system(size: size, weight: weight, design: .default)
        case "serif": return .system(size: size, weight: weight, design: .serif)
        default: return .system(size: size, weight: weight, design: .monospaced)
        }
    }
    /// var(--ui-font): the system's sans, for the Notes pane and the windows (.theme-win).
    func ui(_ px: CGFloat, _ weight: Font.Weight = .regular) -> Font { .system(size: px * scale, weight: weight) }
    /// A font at a rem size (1rem = 16 px).
    func rem(_ r: CGFloat, _ weight: Font.Weight = .regular) -> Font { font(r * 16, weight) }

    var logo: UIImage {
        if Presets.logos.contains(spec.name), let path = Bundle.main.path(forResource: spec.name, ofType: "png", inDirectory: "logos"),
           let image = UIImage(contentsOfFile: path) { return image }
        return UIImage(named: "logo.png") ?? UIImage()
    }

    /// All themes to pick from: presets, the terminal's, and yours.
    var allThemes: [(name: String, label: String, kind: String, colors: ThemeColors)] {
        var out: [(String, String, String, ThemeColors)] = Presets.order.compactMap { n in
            Presets.themes[n].map { (n, Presets.display[n] ?? n, "preset", $0) }
        }
        for n in customThemes.keys.sorted() { out.append((n, n, "custom", customThemes[n]!.colors)) }
        for n in serverThemes.keys.sorted() where Presets.themes[n] == nil && customThemes[n] == nil {
            out.append((n, n, "terminal", serverThemes[n]!))
        }
        return out
    }
}
