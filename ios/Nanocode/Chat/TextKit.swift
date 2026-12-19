import SwiftUI

// The page's text handling (nanokit/web/index.html), ported rule for rule: markdown() and inline() for replies,
// highlight() for code, ansi() for command output, diffLines() for edits.

// MARK: - Markdown

enum MDBlock: Identifiable {
    case heading(Int, String)
    case paragraph([String])                 // lines joined with <br>
    case list(ordered: Bool, items: [String])
    case table([[String]])                   // first row: the header
    case quote(String)
    case rule
    case code(lang: String, text: String)

    var id: String {
        switch self {
        case .heading(let l, let t): return "h\(l)\(t)"
        case .paragraph(let p): return "p" + p.joined(separator: "\n")
        case .list(let o, let i): return "l\(o)" + i.joined(separator: "\n")
        case .table(let r): return "t" + r.map { $0.joined(separator: "|") }.joined(separator: "\n")
        case .quote(let q): return "q" + q
        case .rule: return "hr"
        case .code(let l, let t): return "c" + l + t
        }
    }
}

enum Markdown {
    private static func m(_ s: String, _ re: String) -> Bool { s.range(of: re, options: .regularExpression) != nil }

    /// markdown(src): fenced code, #–#### headings, lists, |tables|, > quotes, rules, paragraphs.
    static func parse(_ src: String) -> [MDBlock] {
        let lines = src.replacingOccurrences(of: "\r", with: "").components(separatedBy: "\n")
        var out: [MDBlock] = [], i = 0
        let listRe = #"^\s*([-*+]|\d+[.)])\s+"#
        while i < lines.count {
            let line = lines[i]
            if let r = line.range(of: #"^\s*(```|~~~)\s*([\w+-]*)"#, options: .regularExpression) {
                let head = String(line[r]).trimmingCharacters(in: .whitespaces)
                let fence = String(head.prefix(3)), lang = String(head.dropFirst(3)).trimmingCharacters(in: .whitespaces)
                var body: [String] = []; i += 1
                while i < lines.count && !lines[i].trimmingCharacters(in: .whitespaces).hasPrefix(fence) { body.append(lines[i]); i += 1 }
                i += 1
                out.append(.code(lang: lang, text: body.joined(separator: "\n"))); continue
            }
            if let r = line.range(of: #"^(#{1,4})\s+"#, options: .regularExpression) {
                let level = line[r].filter { $0 == "#" }.count
                out.append(.heading(level, String(line[r.upperBound...]))); i += 1; continue
            }
            if m(line, listRe) {
                let ordered = m(line, #"^\s*\d"#)
                var items: [String] = []
                while i < lines.count && m(lines[i], listRe) {
                    items.append(lines[i].replacingOccurrences(of: listRe, with: "", options: .regularExpression)); i += 1
                }
                out.append(.list(ordered: ordered, items: items)); continue
            }
            if m(line, #"^\s*\|.*\|\s*$"#) {
                var rows: [String] = []
                while i < lines.count && m(lines[i], #"^\s*\|.*\|\s*$"#) { rows.append(lines[i]); i += 1 }
                let cells = rows.filter { !m($0, #"^\s*\|[\s:|-]+\|\s*$"#) }.map { r -> [String] in
                    let t = r.trimmingCharacters(in: .whitespaces)
                    return String(t.dropFirst().dropLast()).components(separatedBy: "|").map { $0.trimmingCharacters(in: .whitespaces) }
                }
                out.append(.table(cells)); continue
            }
            if m(line, #"^>\s?"#) {
                var q: [String] = []
                while i < lines.count && m(lines[i], #"^>\s?"#) { q.append(lines[i].replacingOccurrences(of: #"^>\s?"#, with: "", options: .regularExpression)); i += 1 }
                out.append(.quote(q.joined(separator: " "))); continue
            }
            if m(line, #"^\s*(-{3,}|\*{3,}|_{3,})\s*$"#) { out.append(.rule); i += 1; continue }
            if line.trimmingCharacters(in: .whitespaces).isEmpty { i += 1; continue }
            var para: [String] = []
            while i < lines.count && !lines[i].trimmingCharacters(in: .whitespaces).isEmpty
                    && !m(lines[i], #"^\s*(```|~~~|#{1,4}\s|[-*+]\s|\d+[.)]\s|>|\||-{3,}\s*$|\*{3,}\s*$|_{3,}\s*$)"#) {
                para.append(lines[i]); i += 1
            }
            if para.isEmpty { para.append(lines[i]); i += 1 }
            out.append(.paragraph(para))
        }
        return out
    }

    /// inline(s): `code`, **bold**, *italic*, [links](https://…) and bare https:// links, in the theme's markdown colors
    /// (.msg .body strong/em/code/a).
    static func inline(_ s: String, _ p: Palette, font: Font, codeFont: Font, base: RGB? = nil) -> AttributedString {
        // `code` first (its text is never emphasis or a link), as the page does
        let re = try! NSRegularExpression(pattern: "`([^`\\n]+)`")
        let ns = s as NSString
        var out = AttributedString(), last = 0
        for match in re.matches(in: s, range: NSRange(location: 0, length: ns.length)) {
            out += emphasis(ns.substring(with: NSRange(location: last, length: match.range.location - last)), p, font: font, base: base)
            // code:not(pre code): var(--md-inline-code) on color-mix(fg 6%), padding 1px 5px, .9em
            var c = AttributedString("\u{2009}" + ns.substring(with: match.range(at: 1)) + "\u{2009}")
            c.foregroundColor = p.mdInlineCode.color
            c.backgroundColor = p.fg.alpha(0.06).color
            c.font = codeFont
            out += c
            last = match.range.location + match.range.length
        }
        out += emphasis(ns.substring(from: last), p, font: font, base: base)
        return out
    }

    private static func emphasis(_ s: String, _ p: Palette, font: Font, base: RGB?) -> AttributedString {
        // tokens: **bold**, *italic*, [text](url), bare url
        let re = try! NSRegularExpression(pattern:
            #"\*\*([^*\n]+)\*\*|(?<=^|[^\w*])\*([^*\n]+)\*(?=[^\w*]|$)|\[([^\]\n]+)\]\((https?://[^\s)]+)\)|(?<=^|[\s(])(https?://[^\s<)]+)"#)
        var out = AttributedString(), last = s.startIndex
        let ns = s as NSString
        for match in re.matches(in: s, range: NSRange(location: 0, length: ns.length)) {
            guard let r = Range(match.range, in: s) else { continue }
            out += plain(String(s[last..<r.lowerBound]), font, base)
            func g(_ i: Int) -> String? { Range(match.range(at: i), in: s).map { String(s[$0]) } }
            if let b = g(1) {
                // bold, with italic inside it in the bold-italic color
                var piece = emphasis(b, p, font: font, base: base)
                for run in piece.runs {
                    let italic = run.inlinePresentationIntent?.contains(.emphasized) ?? false
                    piece[run.range].foregroundColor = italic ? p.mdBoldItalic.color : (run.link != nil ? p.mdLink.color : p.mdBold.color)
                    piece[run.range].inlinePresentationIntent = italic ? [.stronglyEmphasized, .emphasized] : .stronglyEmphasized
                }
                out += piece
            } else if let it = g(2) {
                var piece = AttributedString(it)
                piece.foregroundColor = p.mdItalic.color; piece.inlinePresentationIntent = .emphasized; piece.font = font.italic()
                out += piece
            } else if let text = g(3), let url = g(4) {
                var piece = AttributedString(text)
                piece.link = URL(string: url); piece.foregroundColor = p.mdLink.color; piece.font = font
                piece.underlineStyle = .single; piece.underlineColor = UIColor(p.mdLinkUnderline.alpha(0.3).color)
                out += piece
            } else if let url = g(5) {
                var piece = AttributedString(url)
                piece.link = URL(string: url); piece.foregroundColor = p.mdLink.color; piece.font = font
                piece.underlineStyle = .single; piece.underlineColor = UIColor(p.mdLinkUnderline.alpha(0.3).color)
                out += piece
            }
            last = r.upperBound
        }
        out += plain(String(s[last...]), font, base)
        return out
    }

    private static func plain(_ s: String, _ font: Font, _ base: RGB?) -> AttributedString {
        var a = AttributedString(s); a.font = font
        if let base { a.foregroundColor = base.color }
        return a
    }

    /// The text a reply's copy button copies: what you read, without the markup.
    static func plainText(_ src: String) -> String {
        parse(src).map { b -> String in
            switch b {
            case .heading(_, let t): return String(inline(t, Palette(Presets.themes["dark"]!), font: .body, codeFont: .body).characters)
            case .paragraph(let lines): return lines.joined(separator: "\n")
            case .list(let o, let items): return items.enumerated().map { (o ? "\($0 + 1). " : "• ") + $1 }.joined(separator: "\n")
            case .table(let rows): return rows.map { $0.joined(separator: "\t") }.joined(separator: "\n")
            case .quote(let q): return q
            case .rule: return "———"
            case .code(_, let t): return t
            }
        }.joined(separator: "\n\n")
    }
}

// MARK: - Syntax colors

enum Highlight {
    private static let words: [String: String] = [
        "js": "const|let|var|function|return|if|else|for|while|of|in|new|class|extends|import|export|from|default|async|await|try|catch|finally|throw|switch|case|break|continue|typeof|instanceof|this|super|null|undefined|true|false|yield|static|type|interface|enum|implements|readonly|as",
        "py": "def|class|return|if|elif|else|for|while|in|not|and|or|is|None|True|False|import|from|as|try|except|finally|raise|with|lambda|yield|global|pass|break|continue|assert|del|async|await|print|self",
        "sh": "if|then|else|elif|fi|for|while|do|done|case|esac|function|in|echo|exit|return|local|export|source|alias|set|unset|shift|read|cd|sudo",
        "json": "true|false|null",
        "css": "import|media|keyframes|important|from|to|root|hover|focus|active",
        "html": "",
        "go": "package|import|func|return|if|else|for|range|switch|case|default|go|defer|chan|select|type|struct|interface|map|const|var|nil|true|false|break|continue",
        "rs": "fn|let|mut|const|static|pub|struct|enum|impl|trait|use|mod|match|if|else|for|while|loop|return|in|as|move|ref|self|Self|crate|true|false|None|Some|Ok|Err",
    ]
    private static let comments: [String: String] = [
        "js": #"//[^\n]*|/\*[\s\S]*?\*/"#, "py": "#[^\\n]*", "sh": "#[^\\n]*", "json": "", "css": #"/\*[\s\S]*?\*/"#,
        "html": #"/\*[\s\S]*?\*/|<!--[\s\S]*?-->"#, "go": #"//[^\n]*|/\*[\s\S]*?\*/"#, "rs": #"//[^\n]*|/\*[\s\S]*?\*/"#,
    ]
    static let alias = ["javascript": "js", "typescript": "js", "ts": "js", "tsx": "js", "jsx": "js", "node": "js", "mjs": "js", "cjs": "js",
                        "python": "py", "python3": "py", "bash": "sh", "zsh": "sh", "shell": "sh", "console": "sh", "sh": "sh", "scss": "css",
                        "less": "css", "xml": "html", "svg": "html", "rust": "rs", "golang": "go"]

    static func langId(_ lang: String?) -> String {
        let l = (lang ?? "").lowercased()
        return alias[l] ?? (words[l] != nil ? l : "plain")
    }
    /// A file's language from its extension (langOf).
    static func langOf(path: String?) -> String? {
        guard let ext = path?.split(separator: ".").last.map({ $0.lowercased() }) else { return nil }
        return alias[ext] ?? (words[ext] != nil ? ext : nil)
    }

    private static var cache: [String: NSRegularExpression] = [:]
    private static func regex(_ id: String) -> NSRegularExpression {
        if let r = cache[id] { return r }
        var parts: [String] = []
        if id != "plain" {
            if let c = comments[id], !c.isEmpty { parts.append("(?<c>" + c + ")") }
            if id == "html" { parts.append(#"(?<t></?[A-Za-z][\w-]*)"#); parts.append(#"(?<a>\b[A-Za-z_:-]+(?=\s*=))"#) }
        }
        parts.append(#"(?<s>"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`)"#)
        parts.append(id == "plain" ? #"(?<n>\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b)"# : #"(?<n>\b0x[\da-fA-F]+\b|\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b)"#)
        if id != "plain", let w = words[id], !w.isEmpty { parts.append("(?<k>\\b(?:" + w + ")\\b)") }
        parts.append(#"(?<f>\b[A-Za-z_]\w*(?=\s*\())"#)
        let r = try! NSRegularExpression(pattern: parts.joined(separator: "|"))
        cache[id] = r
        return r
    }

    /// The colored ranges of highlight(code, lang), for an editor that colors its own text (a notebook cell).
    static func spans(_ code: String, lang: String?, _ p: Palette) -> [(NSRange, RGB, Bool)] {
        let id = langId(lang), re = regex(id), ns = code as NSString
        return re.matches(in: code, range: NSRange(location: 0, length: ns.length)).compactMap { match in
            for (g, color) in [("c", p.comment), ("t", p.function), ("a", p.variable), ("s", p.string), ("n", p.number), ("k", p.keyword), ("f", p.function)]
            where match.range(withName: g).location != NSNotFound { return (match.range, color, g == "c") }
            return nil
        }
    }

    /// highlight(code, lang): .tok-k keyword, -s string, -c comment (italic), -n number, -f function, -t tag, -a attribute.
    static func attributed(_ code: String, lang: String?, _ p: Palette, font: Font, base: RGB? = nil) -> AttributedString {
        let id = langId(lang), re = regex(id), ns = code as NSString
        var out = AttributedString(), last = 0
        func plain(_ s: String) -> AttributedString { var a = AttributedString(s); a.font = font; a.foregroundColor = (base ?? p.hlFg).color; return a }
        for match in re.matches(in: code, range: NSRange(location: 0, length: ns.length)) {
            if match.range.location > last { out += plain(ns.substring(with: NSRange(location: last, length: match.range.location - last))) }
            var a = AttributedString(ns.substring(with: match.range)); a.font = font
            for (g, color) in [("c", p.comment), ("t", p.function), ("a", p.variable), ("s", p.string), ("n", p.number), ("k", p.keyword), ("f", p.function)]
            where match.range(withName: g).location != NSNotFound {
                a.foregroundColor = color.color
                if g == "c" { a.font = font.italic() }
                break
            }
            out += a
            last = match.range.location + match.range.length
        }
        if last < ns.length { out += plain(ns.substring(from: last)) }
        return out
    }
}

// MARK: - Terminal output

enum ANSI {
    /// ansi(text): bold, dim, italic, underline and the 16 colors in the theme's names (--error, --success…); 24-bit
    /// colors as they are.
    static func attributed(_ text: String, _ p: Palette, font: Font, boldFont: Font) -> AttributedString {
        var t = text.replacingOccurrences(of: #"\u{1b}\][^\u{07}\u{1b}]*(\u{07}|\u{1b}\\)"#, with: "", options: .regularExpression)
        t = t.replacingOccurrences(of: #"\u{1b}\[[0-9;?]*[A-LN-Za-ln-z]"#, with: "", options: .regularExpression)
        let colors: [RGB] = [RGB(0, 0, 0), p.error, p.success, p.warning, p.red, p.accent2, p.cyan, p.fg]
        var b = false, d = false, it = false, u = false
        var color: RGB? = nil
        var out = AttributedString()
        let re = try! NSRegularExpression(pattern: "\u{1b}\\[([0-9;]*)m")
        let ns = t as NSString
        var last = 0
        func emit(_ s: String) {
            guard !s.isEmpty else { return }
            var a = AttributedString(s)
            a.font = b ? boldFont : font
            if it { a.font = (b ? boldFont : font).italic() }
            a.foregroundColor = (color ?? p.fg).alpha(d ? 0.6 : 1).color
            if u { a.underlineStyle = .single }
            out += a
        }
        for m in re.matches(in: t, range: NSRange(location: 0, length: ns.length)) {
            emit(ns.substring(with: NSRange(location: last, length: m.range.location - last)))
            last = m.range.location + m.range.length
            let raw = ns.substring(with: m.range(at: 1))
            let codes = raw.isEmpty ? [0] : raw.split(separator: ";", omittingEmptySubsequences: false).map { Int($0) ?? 0 }
            var i = 0
            while i < codes.count {
                let c = codes[i]
                switch c {
                case 0: b = false; d = false; it = false; u = false; color = nil
                case 1: b = true
                case 2: d = true
                case 3: it = true
                case 4: u = true
                case 22: b = false; d = false
                case 23: it = false
                case 24: u = false
                case 39: color = nil
                case 30...37: color = colors[c - 30]
                case 90...97: color = colors[c - 90]
                case 38, 48:
                    if i + 1 < codes.count, codes[i + 1] == 2 {
                        if c == 38, i + 4 < codes.count { color = RGB(Double(codes[i + 2]), Double(codes[i + 3]), Double(codes[i + 4])) }
                        i += 4
                    } else if i + 1 < codes.count, codes[i + 1] == 5 { i += 2 }
                default: break
                }
                i += 1
            }
        }
        if last < ns.length { emit(ns.substring(from: last)) }
        return out
    }

    static func strip(_ text: String) -> String {
        text.replacingOccurrences(of: #"\u{1b}\[[0-9;?]*[A-Za-z]|\u{1b}\][^\u{07}\u{1b}]*(\u{07}|\u{1b}\\)"#, with: "", options: .regularExpression)
    }
}

// MARK: - Diffs

enum Diff {
    enum Kind { case del, add, same, dots }
    /// diffLines(old, new): line by line with a couple of unchanged lines around each change, the rest folded into "…".
    static func lines(_ old: String?, _ new: String?) -> [(Kind, String)] {
        let a = (old ?? "").components(separatedBy: "\n"), b = (new ?? "").components(separatedBy: "\n"), n = a.count, m = b.count
        if n * m > 250_000 { return a.map { (.del, $0) } + b.map { (.add, $0) } }
        let w = m + 1
        var dp = [UInt16](repeating: 0, count: (n + 1) * w)
        if n > 0 && m > 0 {
            for i in stride(from: n - 1, through: 0, by: -1) {
                for j in stride(from: m - 1, through: 0, by: -1) {
                    dp[i * w + j] = a[i] == b[j] ? dp[(i + 1) * w + j + 1] &+ 1 : max(dp[(i + 1) * w + j], dp[i * w + j + 1])
                }
            }
        }
        var all: [(Kind, String)] = [], i = 0, j = 0
        while i < n || j < m {
            if i < n && j < m && a[i] == b[j] { all.append((.same, a[i])); i += 1; j += 1 }
            else if i < n && (j == m || dp[(i + 1) * w + j] >= dp[i * w + j + 1]) { all.append((.del, a[i])); i += 1 }
            else { all.append((.add, b[j])); j += 1 }
        }
        var kept: [(Kind, String)] = [], skipping = false
        for k in all.indices {
            let near = [1, 2, -1, -2].contains { d in let x = k + d; return x >= 0 && x < all.count && all[x].0 != .same }
            if all[k].0 != .same || near {
                if skipping { kept.append((.dots, "")) }
                skipping = false
                kept.append(all[k])
            } else { skipping = true }
        }
        return kept.isEmpty ? all : kept
    }
}
