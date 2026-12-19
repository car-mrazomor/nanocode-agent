import SwiftUI

/// One of the page's SVG icons, drawn from its own path data (Icons.generated.swift).
struct IconDef {
    enum Mode { case stroke, fill, both }
    enum Shape {
        case path(String, Mode)
        case circle(Double, Double, Double, Mode)
        case ellipse(Double, Double, Double, Double, Mode)
        case rect(Double, Double, Double, Double, Double, Mode)
        case line(Double, Double, Double, Double)
        case poly([Double], closed: Bool, Mode)
    }
    let viewBox: CGRect
    let shapes: [Shape]
    var strokeWidth: CGFloat? = nil

    init(viewBox: CGRect, shapes: [Shape], strokeWidth: CGFloat? = nil) {
        self.viewBox = viewBox
        self.shapes = shapes
        self.strokeWidth = strokeWidth
    }
}

enum Icons {
    static func named(_ name: String) -> IconDef { IconData.symbols[name] ?? IconData.symbols["tools"]! }

    private static let compiled: [(NSRegularExpression, IconDef)] = IconData.providers.compactMap { item in
        (try? NSRegularExpression(pattern: item.pattern, options: .caseInsensitive)).map { ($0, item.icon) }
    }

    /// The logo of a model's maker, as the page's providerLogo(model) finds it; nil: nanocode's own.
    static func provider(for model: String?) -> IconDef? {
        guard let model, !model.isEmpty else { return nil }
        let range = NSRange(model.startIndex..., in: model)
        return compiled.first { $0.0.firstMatch(in: model, range: range) != nil }?.1
    }
}

/// `svg.i`: 16 px, no fill, stroke currentColor 1.8, round caps and joins.
struct Icon: View {
    let def: IconDef
    var size: CGFloat = 16
    var color: Color = .primary
    var strokeWidth: CGFloat? = nil

    init(_ name: String, size: CGFloat = 16, color: Color = .primary, strokeWidth: CGFloat? = nil) {
        self.def = Icons.named(name); self.size = size; self.color = color; self.strokeWidth = strokeWidth
    }
    init(def: IconDef, size: CGFloat = 16, color: Color = .primary, strokeWidth: CGFloat? = nil) {
        self.def = def; self.size = size; self.color = color; self.strokeWidth = strokeWidth
    }

    var body: some View {
        Canvas { ctx, canvasSize in
            let vb = def.viewBox
            let scale = min(canvasSize.width / vb.width, canvasSize.height / vb.height)
            let dx = (canvasSize.width - vb.width * scale) / 2 - vb.minX * scale
            let dy = (canvasSize.height - vb.height * scale) / 2 - vb.minY * scale
            ctx.translateBy(x: dx, y: dy)
            ctx.scaleBy(x: scale, y: scale)
            let width = strokeWidth ?? def.strokeWidth ?? 1.8
            let style = StrokeStyle(lineWidth: width, lineCap: .round, lineJoin: .round)
            for shape in def.shapes {
                let (path, mode) = IconPath.make(shape)
                if mode != .stroke { ctx.fill(path, with: .color(color)) }
                if mode != .fill { ctx.stroke(path, with: .color(color), style: style) }
            }
        }
        .frame(width: size, height: size)
        .accessibilityHidden(true)
    }
}

enum IconPath {
    private static var cache: [String: Path] = [:]

    static func make(_ shape: IconDef.Shape) -> (Path, IconDef.Mode) {
        switch shape {
        case .path(let d, let mode):
            if let p = cache[d] { return (p, mode) }
            let p = SVGPath.parse(d)
            cache[d] = p
            return (p, mode)
        case .circle(let cx, let cy, let r, let mode):
            return (Path(ellipseIn: CGRect(x: cx - r, y: cy - r, width: r * 2, height: r * 2)), mode)
        case .ellipse(let cx, let cy, let rx, let ry, let mode):
            return (Path(ellipseIn: CGRect(x: cx - rx, y: cy - ry, width: rx * 2, height: ry * 2)), mode)
        case .rect(let x, let y, let w, let h, let rx, let mode):
            let r = CGRect(x: x, y: y, width: w, height: h)
            return (rx > 0 ? Path(roundedRect: r, cornerRadius: rx) : Path(r), mode)
        case .line(let x1, let y1, let x2, let y2):
            var p = Path(); p.move(to: CGPoint(x: x1, y: y1)); p.addLine(to: CGPoint(x: x2, y: y2))
            return (p, .stroke)
        case .poly(let pts, let closed, let mode):
            var p = Path()
            for i in stride(from: 0, to: pts.count - 1, by: 2) {
                let pt = CGPoint(x: pts[i], y: pts[i + 1])
                if i == 0 { p.move(to: pt) } else { p.addLine(to: pt) }
            }
            if closed { p.closeSubpath() }
            return (p, mode)
        }
    }
}

/// SVG path data → Path: M L H V C S Q T A Z, absolute and relative, with the number shorthand SVG allows
/// ("1.5.5", "-.3", arc flags written together).
enum SVGPath {
    static func parse(_ d: String) -> Path {
        var path = Path()
        let chars = Array(d.utf8)
        var i = 0
        var cmd: UInt8 = 0
        var cur = CGPoint.zero, start = CGPoint.zero
        var lastCtrl: CGPoint? = nil, lastCmd: UInt8 = 0

        func skip() { while i < chars.count, chars[i] == 32 || chars[i] == 44 || chars[i] == 10 || chars[i] == 9 || chars[i] == 13 { i += 1 } }
        func isNumStart(_ c: UInt8) -> Bool { (c >= 48 && c <= 57) || c == 45 || c == 43 || c == 46 }
        func number() -> Double? {
            skip()
            guard i < chars.count, isNumStart(chars[i]) else { return nil }
            let s = i
            if chars[i] == 45 || chars[i] == 43 { i += 1 }
            var dot = false
            while i < chars.count {
                let c = chars[i]
                if c >= 48 && c <= 57 { i += 1 }
                else if c == 46 && !dot { dot = true; i += 1 }
                else if (c == 101 || c == 69) {
                    i += 1
                    if i < chars.count, chars[i] == 45 || chars[i] == 43 { i += 1 }
                } else { break }
            }
            return Double(String(decoding: chars[s..<i], as: UTF8.self))
        }
        func flag() -> Bool? {
            skip()
            guard i < chars.count else { return nil }
            let c = chars[i]
            if c == 48 || c == 49 { i += 1; return c == 49 }
            return nil
        }

        while true {
            skip()
            guard i < chars.count else { break }
            let c = chars[i]
            if (c >= 65 && c <= 90) || (c >= 97 && c <= 122) { cmd = c; i += 1 }
            else if cmd == 0 { break }
            let rel = cmd >= 97
            let up = rel ? cmd - 32 : cmd
            func pt(_ x: Double, _ y: Double) -> CGPoint { rel ? CGPoint(x: cur.x + x, y: cur.y + y) : CGPoint(x: x, y: y) }
            switch up {
            case 77: // M
                guard let x = number(), let y = number() else { i = chars.count; break }
                cur = pt(x, y); start = cur; path.move(to: cur)
                cmd = rel ? 108 : 76            // later pairs are lines
                lastCtrl = nil
            case 76: // L
                guard let x = number(), let y = number() else { i = chars.count; break }
                cur = pt(x, y); path.addLine(to: cur); lastCtrl = nil
            case 72: // H
                guard let x = number() else { i = chars.count; break }
                cur = CGPoint(x: rel ? cur.x + x : x, y: cur.y); path.addLine(to: cur); lastCtrl = nil
            case 86: // V
                guard let y = number() else { i = chars.count; break }
                cur = CGPoint(x: cur.x, y: rel ? cur.y + y : y); path.addLine(to: cur); lastCtrl = nil
            case 67: // C
                guard let x1 = number(), let y1 = number(), let x2 = number(), let y2 = number(), let x = number(), let y = number()
                else { i = chars.count; break }
                let c1 = pt(x1, y1), c2 = pt(x2, y2), e = pt(x, y)
                path.addCurve(to: e, control1: c1, control2: c2); lastCtrl = c2; cur = e
            case 83: // S
                guard let x2 = number(), let y2 = number(), let x = number(), let y = number() else { i = chars.count; break }
                let c1 = (lastCmd == 67 || lastCmd == 83) && lastCtrl != nil
                    ? CGPoint(x: 2 * cur.x - lastCtrl!.x, y: 2 * cur.y - lastCtrl!.y) : cur
                let c2 = pt(x2, y2), e = pt(x, y)
                path.addCurve(to: e, control1: c1, control2: c2); lastCtrl = c2; cur = e
            case 81: // Q
                guard let x1 = number(), let y1 = number(), let x = number(), let y = number() else { i = chars.count; break }
                let c1 = pt(x1, y1), e = pt(x, y)
                path.addQuadCurve(to: e, control: c1); lastCtrl = c1; cur = e
            case 84: // T
                guard let x = number(), let y = number() else { i = chars.count; break }
                let c1 = (lastCmd == 81 || lastCmd == 84) && lastCtrl != nil
                    ? CGPoint(x: 2 * cur.x - lastCtrl!.x, y: 2 * cur.y - lastCtrl!.y) : cur
                let e = pt(x, y)
                path.addQuadCurve(to: e, control: c1); lastCtrl = c1; cur = e
            case 65: // A
                guard let rx = number(), let ry = number(), let rot = number(), let large = flag(), let sweep = flag(),
                      let x = number(), let y = number() else { i = chars.count; break }
                let e = pt(x, y)
                arc(&path, from: cur, to: e, rx: rx, ry: ry, angle: rot, large: large, sweep: sweep)
                cur = e; lastCtrl = nil
            case 90: // Z
                path.closeSubpath(); cur = start; lastCtrl = nil
            default:
                i = chars.count
            }
            lastCmd = up
        }
        return path
    }

    /// An SVG elliptical arc as cubic curves (the endpoint → center conversion of the SVG spec, F.6.5).
    private static func arc(_ path: inout Path, from p0: CGPoint, to p1: CGPoint, rx: Double, ry: Double,
                            angle: Double, large: Bool, sweep: Bool) {
        var rx = abs(rx), ry = abs(ry)
        if rx == 0 || ry == 0 || p0 == p1 { path.addLine(to: p1); return }
        let phi = angle * .pi / 180, cosP = cos(phi), sinP = sin(phi)
        let dx = (p0.x - p1.x) / 2, dy = (p0.y - p1.y) / 2
        let x1 = cosP * dx + sinP * dy, y1 = -sinP * dx + cosP * dy
        let lambda = (x1 * x1) / (rx * rx) + (y1 * y1) / (ry * ry)
        if lambda > 1 { rx *= sqrt(lambda); ry *= sqrt(lambda) }
        let num = rx * rx * ry * ry - rx * rx * y1 * y1 - ry * ry * x1 * x1
        let den = rx * rx * y1 * y1 + ry * ry * x1 * x1
        var coef = sqrt(max(0, num / den))
        if large == sweep { coef = -coef }
        let cx1 = coef * rx * y1 / ry, cy1 = -coef * ry * x1 / rx
        let cx = cosP * cx1 - sinP * cy1 + (p0.x + p1.x) / 2
        let cy = sinP * cx1 + cosP * cy1 + (p0.y + p1.y) / 2
        func ang(_ ux: Double, _ uy: Double, _ vx: Double, _ vy: Double) -> Double {
            let a = atan2(ux * vy - uy * vx, ux * vx + uy * vy); return a
        }
        let t1 = ang(1, 0, (x1 - cx1) / rx, (y1 - cy1) / ry)
        var dt = ang((x1 - cx1) / rx, (y1 - cy1) / ry, (-x1 - cx1) / rx, (-y1 - cy1) / ry)
        if !sweep && dt > 0 { dt -= 2 * .pi } else if sweep && dt < 0 { dt += 2 * .pi }
        let segs = Int(ceil(abs(dt) / (.pi / 2)))
        let delta = dt / Double(segs)
        let k = 4.0 / 3.0 * tan(delta / 4)
        var t = t1
        for _ in 0..<segs {
            let c1 = cos(t), s1 = sin(t), c2 = cos(t + delta), s2 = sin(t + delta)
            let e1 = CGPoint(x: c1 - k * s1, y: s1 + k * c1), e2 = CGPoint(x: c2 + k * s2, y: s2 - k * c2), e = CGPoint(x: c2, y: s2)
            func map(_ p: CGPoint) -> CGPoint {
                CGPoint(x: cx + rx * p.x * cosP - ry * p.y * sinP, y: cy + rx * p.x * sinP + ry * p.y * cosP)
            }
            path.addCurve(to: map(e), control1: map(e1), control2: map(e2))
            t += delta
        }
    }
}
