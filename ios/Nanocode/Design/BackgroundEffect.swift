import SwiftUI

/// The page's background, behind everything: the theme's color, then its pattern: Dots and Synapse's grid (CSS
/// gradients in the page) and the canvas effects (EFFECTS in nanokit/web/index.html), ported with the same numbers.
/// One clock for all: 30 draws a second, `k` = how many 60 Hz frames passed. The canvas is at the effect's intensity.
struct BackgroundEffect: View {
    @Environment(ThemeStore.self) private var theme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        let s = theme.spec
        ZStack {
            theme.bg
            switch s.pattern {
            case "dots": DotsPattern(color: theme.effectColor, intensity: s.effectIntensity)
            case "synapse": GridPattern(color: theme.effectColor, intensity: s.effectIntensity)
            default: EmptyView()
            }
            if s.pattern != "none" && s.pattern != "dots" {
                EffectCanvas(pattern: s.pattern, color: theme.effectColor, bg: theme.palette.bg, intensity: s.effectIntensity,
                             size: s.effectSize, speed: s.effectSpeed, still: reduceMotion)
                    .id(s.pattern)
                    .opacity(s.effectIntensity)          // #…-canvas { opacity: var(--bg-effect-intensity) }
            }
        }
        .ignoresSafeArea()
        .allowsHitTesting(false)
    }
}

/// body.bg-pattern-dots: radial-gradient(color-mix(effect 5%·intensity, transparent) 1px, transparent 1px) / 20px 20px
private struct DotsPattern: View {
    let color: RGB, intensity: Double
    var body: some View {
        Canvas { ctx, size in
            let c = color.alpha(0.05 * intensity).color
            var path = Path()
            var y = 0.0
            while y < size.height { var x = 0.0; while x < size.width { path.addEllipse(in: CGRect(x: x - 1, y: y - 1, width: 2, height: 2)); x += 20 }; y += 20 }
            ctx.fill(path, with: .color(c))
        }
    }
}

/// body.bg-pattern-synapse: 1px lines every 24px, color-mix(effect 3.5%·intensity, transparent).
private struct GridPattern: View {
    let color: RGB, intensity: Double
    var body: some View {
        Canvas { ctx, size in
            var path = Path()
            var x = 0.0; while x < size.width { path.addRect(CGRect(x: x, y: 0, width: 1, height: size.height)); x += 24 }
            var y = 0.0; while y < size.height { path.addRect(CGRect(x: 0, y: y, width: size.width, height: 1)); y += 24 }
            ctx.fill(path, with: .color(color.alpha(0.035 * intensity).color))
        }
    }
}

private struct EffectCanvas: View {
    let pattern: String, color: RGB, bg: RGB, intensity: Double, size: Double, speed: Double, still: Bool
    @State private var sim = EffectSim()

    var body: some View {
        TimelineView(.animation(minimumInterval: 1.0 / 30, paused: still)) { context in
            Canvas { ctx, canvasSize in
                sim.frame(pattern: pattern, now: context.date.timeIntervalSinceReferenceDate, size: canvasSize,
                          params: .init(color: color, bg: bg, intensity: intensity, size: size, speed: speed, still: still), ctx: &ctx)
            }
        }
    }
}

struct EffectParams { let color: RGB, bg: RGB, intensity: Double, size: Double, speed: Double, still: Bool }

/// The effects' state between frames (the page keeps it in each effect's closure).
final class EffectSim {
    private var last = 0.0
    private var pattern = ""
    private var bounds = CGSize.zero
    private let designFrame = 1.0 / 60, maxK = 4.0

    func frame(pattern: String, now: Double, size: CGSize, params p: EffectParams, ctx: inout GraphicsContext) {
        if pattern != self.pattern || bounds == .zero { self.pattern = pattern; reset(size) }
        bounds = size
        var k = last == 0 ? 1 : min((now - last) / designFrame, maxK)
        if p.still {                                       // reduced motion: a settled still frame
            if last == 0 { for _ in 1..<90 { step(1, p) } }
            k = 0
        }
        last = now
        if k > 0 { step(k, p) }
        draw(&ctx, p)
    }

    private func count(_ p: Double, _ k: Double) -> Int { let n = p * k, w = n.rounded(.down); return Int(w) + (Double.random(in: 0..<1) < n - w ? 1 : 0) }
    private func chance(_ p: Double, _ k: Double) -> Bool { Double.random(in: 0..<1) < 1 - pow(1 - p, k) }
    private var W: Double { bounds.width }
    private var H: Double { bounds.height }
    private func rnd(_ n: Double = 1) -> Double { Double.random(in: 0..<1) * n }

    // MARK: state

    private struct Pulse { var x, y, dx, dy: Double }
    private struct Drop { var x, y, len, speed, alpha: Double }
    private struct Star { var x, y, vx, vy, r, phase: Double }
    private struct Particle { var x, y, life: Double }
    private struct Mark { var x, y, alpha, time: Double }
    private struct DepthStar { var x, y, z: Double; var trail: [CGPoint] = [] }
    private struct Petal { var x, y, size, rot, vr, vy, drift, driftSpeed, wobble: Double }
    private struct Sparkle { var x, y, size, phase, speed, life: Double }
    private struct Ember { var x, y, vx, vy, r, life, maxLife, wobble: Double; var spark = false; var trail: [CGPoint] = [] }
    private struct Fly { var x, y, phase, depth, drift, size: Double }

    private var pulses: [Pulse] = [], drops: [Drop] = [], stars: [Star] = [], particles: [Particle] = [], marks: [Mark] = []
    private var depthStars: [DepthStar] = [], petals: [Petal] = [], sparkles: [Sparkle] = [], embers: [Ember] = [], flies: [Fly] = []
    private var t = 0.0, clock = 0.0, tick = 0.0, asciiLast = 0.0, asciiLines: [String] = [], cols = 0, rows = 0

    private func reset(_ s: CGSize) {
        bounds = s; last = 0; t = 0
        pulses = []; drops = []; marks = []; particles = []; embers = []
        stars = (0..<50).map { _ in Star(x: rnd(s.width), y: rnd(s.height), vx: (rnd() - 0.5) * 0.15, vy: (rnd() - 0.5) * 0.15, r: 0.8 + rnd(0.8), phase: rnd(.pi * 2)) }
        depthStars = (0..<180).map { _ in DepthStar(x: rnd(s.width), y: rnd(s.height), z: 0.15 + rnd(0.9)) }
        petals = (0..<30).map { _ in var p = newPetal(s.width); p.y = rnd(s.height); return p }
        sparkles = (0..<35).map { _ in newSparkle(s) }
        embers = (0..<60).map { _ in var e = newEmber(s); e.y = rnd(s.height); e.life = rnd(e.maxLife); return e }
        flies = []; asciiLines = []
    }

    private func newPetal(_ w: Double) -> Petal {
        Petal(x: rnd(w), y: -10 - rnd(40), size: 3 + rnd(5), rot: rnd(.pi * 2), vr: (rnd() - 0.5) * 0.03, vy: 0.3 + rnd(0.6),
              drift: rnd(.pi * 2), driftSpeed: 0.008 + rnd(0.012), wobble: 0.3 + rnd(0.8))
    }
    private func newSparkle(_ s: CGSize) -> Sparkle {
        Sparkle(x: rnd(s.width), y: rnd(s.height), size: 2 + rnd(5), phase: rnd(.pi * 2), speed: 0.015 + rnd(0.03), life: 0.5 + rnd(0.5))
    }
    private func newEmber(_ s: CGSize) -> Ember {
        Ember(x: rnd(s.width), y: s.height + rnd(40), vx: (rnd() - 0.5) * 0.3, vy: -0.3 - rnd(0.8), r: 0.3 + rnd(0.6), life: 0,
              maxLife: 220 + rnd(220), wobble: rnd(.pi * 2))
    }

    // MARK: step

    private func step(_ k: Double, _ p: EffectParams) {
        clock += k * designFrame
        switch pattern {
        case "synapse":
            let grid = 24.0
            for _ in 0..<count(0.12, k) where pulses.count < 20 {
                let sp = 2 + rnd(20)
                if rnd() > 0.5 { pulses.append(Pulse(x: -12, y: (rnd(ceil(H / grid) + 1)).rounded(.down) * grid, dx: sp, dy: 0)) }
                else { pulses.append(Pulse(x: (rnd(ceil(W / grid) + 1)).rounded(.down) * grid, y: -12, dx: 0, dy: sp)) }
            }
            let m = p.speed * k
            for i in pulses.indices.reversed() {
                pulses[i].x += pulses[i].dx * m; pulses[i].y += pulses[i].dy * m
                if pulses[i].x > W + 12 || pulses[i].y > H + 12 { pulses.remove(at: i) }
            }
        case "rain":
            let speedMult = (0.35 + p.intensity * 0.65) * p.speed * k
            for _ in 0..<count(0.6 * p.intensity, k) where Double(drops.count) < 130 * p.intensity {
                let len = 20 + rnd(40)
                drops.append(Drop(x: rnd(W), y: -len, len: len, speed: 4 + rnd(8), alpha: 0.32 + rnd(0.28)))
            }
            for i in drops.indices.reversed() {
                drops[i].y += drops[i].speed * speedMult
                if drops[i].y > H + drops[i].len * p.size { drops.remove(at: i) }
            }
        case "constellations":
            let m = p.speed * k; t += 0.01 * m
            for i in stars.indices {
                stars[i].x += stars[i].vx * m; stars[i].y += stars[i].vy * m
                if stars[i].x < 0 { stars[i].x = W }; if stars[i].x > W { stars[i].x = 0 }
                if stars[i].y < 0 { stars[i].y = H }; if stars[i].y > H { stars[i].y = 0 }
            }
        case "perlin-flow":
            let stepK = min(3, k) * p.speed
            if particles.isEmpty { particles = (0..<350).map { _ in Particle(x: rnd(W), y: rnd(H), life: rnd()) } }
            marks.removeAll { clock - $0.time > 0.4 }
            for i in particles.indices {
                var q = particles[i]
                let angle = Self.smoothNoise(q.x * 0.004 + t * 0.0008, q.y * 0.004 + 100) * .pi * 6
                let sp = 1 + Self.smoothNoise(q.x * 0.003, q.y * 0.003 + 50) * 1.5
                q.x += cos(angle) * sp * stepK; q.y += sin(angle) * sp * stepK; q.life -= 0.001 * stepK
                if q.life <= 0 || q.x < 0 || q.x > W || q.y < 0 || q.y > H { q.x = rnd(W); q.y = rnd(H); q.life = 1 }
                particles[i] = q
                marks.append(Mark(x: q.x, y: q.y, alpha: q.life * 0.15 * min(stepK, 1), time: clock))
            }
            t += stepK
        case "starfield-depth":
            for i in depthStars.indices {
                var s = depthStars[i]
                s.trail.insert(CGPoint(x: s.x, y: s.y), at: 0); if s.trail.count > 3 { s.trail.removeLast() }
                s.y += (0.12 + s.z * 0.8) * p.size * p.speed * k
                if s.y > H + 4 { s.y = -4; s.x = rnd(W); s.trail = [] }
                depthStars[i] = s
            }
        case "petals":
            let m = p.speed * k
            for i in petals.indices {
                petals[i].y += petals[i].vy * m; petals[i].rot += petals[i].vr * m; petals[i].drift += petals[i].driftSpeed * m
                petals[i].x += sin(petals[i].drift) * petals[i].wobble * m
                if petals[i].y > H + 15 { petals[i] = newPetal(W) }
            }
        case "sparkles":
            for i in sparkles.indices {
                sparkles[i].phase += sparkles[i].speed * p.speed * k
                if sparkles[i].phase > .pi * 6 { sparkles[i] = newSparkle(bounds) }
            }
        case "embers":
            for i in embers.indices.reversed() {
                var e = embers[i]; let m = p.speed * k
                e.trail.insert(CGPoint(x: e.x, y: e.y), at: 0); if e.trail.count > 8 { e.trail.removeLast() }
                e.wobble += 0.03 * m; e.x += (e.vx + sin(e.wobble) * 0.5) * m; e.y += e.vy * m; e.life += m
                if e.life > e.maxLife || e.y < -20 { embers.remove(at: i); if embers.count < 70 { embers.append(newEmber(bounds)) }; continue }
                e.spark = chance(0.003, k)
                embers[i] = e
            }
            if chance(0.015, k) {
                let bx = rnd(W)
                for _ in 0..<5 { var e = newEmber(bounds); e.x = bx + (rnd() - 0.5) * 40; e.y = H - 10; e.vy *= 1.5; embers.append(e) }
            }
        case "ascii-fireflies":
            asciiStep(p)
        default: break
        }
    }

    static func smoothNoise(_ x: Double, _ y: Double) -> Double {
        func n2(_ x: Double, _ y: Double) -> Double { let n = sin(x * 12.9898 + y * 78.233) * 43758.5453; return n - n.rounded(.down) }
        let ix = x.rounded(.down), iy = y.rounded(.down), fx = x - ix, fy = y - iy
        let a = n2(ix, iy), b = n2(ix + 1, iy), c = n2(ix, iy + 1), d = n2(ix + 1, iy + 1)
        let ux = fx * fx * (3 - 2 * fx), uy = fy * fy * (3 - 2 * fy)
        return a + (b - a) * ux + (c - a) * uy + (a - b - c + d) * ux * uy
    }

    /// Fireflies drawn in characters: a scene at twice the grid's size, sampled 2×2 into a glyph ramp, every 66 ms.
    private func asciiStep(_ p: EffectParams) {
        let cw = 7.22                                   // 12px ui-monospace "M"
        let c = max(40, Int((W - 32) / cw)), r = max(18, Int((H - 28) / 12))
        let sw = c * 2, sh = r * 2
        if c != cols || r != rows || flies.isEmpty {
            cols = c; rows = r
            let n = min(135, Int(Double(c * r) * 0.08)), near = min(90, Int(Double(c * r) * 0.055))
            flies = (0..<n).map { i in
                let depth = i < near ? rnd(0.32) : 0.32 + rnd(0.68)
                return Fly(x: rnd(Double(sw)), y: rnd(Double(sh)), phase: rnd(7), depth: depth, drift: 0.02 + depth * 0.42, size: 0.4 + depth * 1.7)
            }
        }
        guard clock - asciiLast >= 0.066 || asciiLines.isEmpty else { return }
        asciiLast = clock
        tick += p.speed
        let Wd = Double(sw), Hd = Double(sh)
        var lum = [Double](repeating: 2, count: sw * sh)
        let vort = [(Wd * (0.3 + sin(tick * 0.002) * 0.08), Hd * (0.42 + cos(tick * 0.0017) * 0.08), 1.0),
                    (Wd * (0.72 + cos(tick * 0.0015) * 0.06), Hd * (0.62 + sin(tick * 0.0022) * 0.07), -1.0)]
        for i in flies.indices {
            var f = flies[i]
            let sp = 0.004 + f.depth * 0.028
            f.x += sin(tick * sp + f.phase) * f.drift
            f.y += cos(tick * sp * 0.72 + f.phase) * f.drift * 0.55
            for v in vort {
                let dx = f.x - v.0, dy = f.y - v.1, dist = max(hypot(dx, dy), 1)
                let turn = max(0, 1 - dist / (Wd * 0.25)) * (0.006 + f.depth * 0.052) * v.2
                f.x += -dy / dist * turn; f.y += dx / dist * turn
            }
            if f.x < 0 || f.x >= Wd || f.y < 0 || f.y >= Hd { f.x = rnd(Wd); f.y = rnd(Hd) }
            flies[i] = f
            let pulse = (sin(tick * (0.018 + f.depth * 0.045) + f.phase) + 1) / 2
            let bright = 45 + (75 + f.depth * 135) * pulse
            let rad = f.size * (0.7 + pulse * 0.8)
            let x0 = max(0, Int(f.x - rad)), x1 = min(sw - 1, Int(f.x + rad)), y0 = max(0, Int(f.y - rad)), y1 = min(sh - 1, Int(f.y + rad))
            if x0 <= x1 && y0 <= y1 {
                for yy in y0...y1 { for xx in x0...x1 {
                    let ddx = Double(xx) + 0.5 - f.x, ddy = Double(yy) + 0.5 - f.y
                    if ddx * ddx + ddy * ddy <= rad * rad + 0.25 { lum[yy * sw + xx] = max(lum[yy * sw + xx], bright) }
                } }
            }
        }
        let ramp = Array(" .,:;irsXA253hMHGS#9B&@")
        asciiLines = (0..<r).map { y in
            String((0..<c).map { x in
                var l = 0.0
                for sy in 0..<2 { for sx in 0..<2 { l += lum[(y * 2 + sy) * sw + x * 2 + sx] } }
                return ramp[min(ramp.count - 1, Int(l / 4 / 256 * Double(ramp.count)))]
            })
        }
    }

    // MARK: draw

    private func draw(_ ctx: inout GraphicsContext, _ p: EffectParams) {
        let c = p.color.color
        switch pattern {
        case "synapse":
            for q in pulses {
                let tx = q.x - (q.dx > 0 ? 12 : 0), ty = q.y - (q.dy > 0 ? 12 : 0)
                var line = Path(); line.move(to: CGPoint(x: tx, y: ty)); line.addLine(to: CGPoint(x: q.x, y: q.y))
                var g = ctx; g.opacity = 0.35
                g.stroke(line, with: .linearGradient(Gradient(colors: [c.opacity(0), c]), startPoint: CGPoint(x: tx, y: ty), endPoint: CGPoint(x: q.x, y: q.y)), lineWidth: 1)
                var d = ctx; d.opacity = 0.55
                d.fill(Path(ellipseIn: CGRect(x: q.x - 1.2, y: q.y - 1.2, width: 2.4, height: 2.4)), with: .color(c))
            }
        case "rain":
            let w = 1.3 * min(2, max(0.6, p.size))
            for d in drops {
                let len = d.len * p.size
                var line = Path(); line.move(to: CGPoint(x: d.x, y: d.y - len)); line.addLine(to: CGPoint(x: d.x, y: d.y))
                var g = ctx; g.opacity = d.alpha
                g.stroke(line, with: .linearGradient(Gradient(colors: [c.opacity(0), c]), startPoint: CGPoint(x: d.x, y: d.y - len), endPoint: CGPoint(x: d.x, y: d.y)), lineWidth: w)
            }
        case "constellations":
            for i in stars.indices { for j in (i + 1)..<stars.count {
                let dx = stars[i].x - stars[j].x, dy = stars[i].y - stars[j].y, dist = sqrt(dx * dx + dy * dy)
                if dist < 120 {
                    var line = Path(); line.move(to: CGPoint(x: stars[i].x, y: stars[i].y)); line.addLine(to: CGPoint(x: stars[j].x, y: stars[j].y))
                    var g = ctx; g.opacity = (1 - dist / 120) * 0.15
                    g.stroke(line, with: .color(c), lineWidth: 0.5)
                }
            } }
            for s in stars {
                var g = ctx; g.opacity = 0.15 + (0.5 + 0.5 * sin(t * 2 + s.phase)) * 0.25
                g.fill(Path(ellipseIn: CGRect(x: s.x - s.r, y: s.y - s.r, width: s.r * 2, height: s.r * 2)), with: .color(c))
            }
        case "perlin-flow":
            for m in marks {
                let rem = 1 - (clock - m.time) / 0.4
                var g = ctx; g.opacity = m.alpha * rem * rem
                g.fill(Path(ellipseIn: CGRect(x: m.x - 1, y: m.y - 1, width: 2, height: 2)), with: .color(c))
            }
        case "starfield-depth":
            for s in depthStars {
                let r = (0.35 + s.z * 1.3) * p.size, a = (0.1 + s.z * 0.4) * p.intensity
                for (n, pt) in s.trail.enumerated() {             // the canvas fades 72 % a frame: what's left of earlier frames
                    var g = ctx; g.opacity = a * pow(0.28, Double(n + 1))
                    g.fill(Path(ellipseIn: CGRect(x: pt.x - r, y: pt.y - r, width: r * 2, height: r * 2)), with: .color(c))
                }
                var g = ctx; g.opacity = a
                g.fill(Path(ellipseIn: CGRect(x: s.x - r, y: s.y - r, width: r * 2, height: r * 2)), with: .color(c))
            }
        case "petals":
            for q in petals {
                var g = ctx
                g.translateBy(x: q.x, y: q.y); g.rotate(by: .radians(q.rot))
                let s = q.size * p.size
                var a = g; a.opacity = 0.2
                a.fill(Path(ellipseIn: CGRect(x: -s * 0.2 - s * 0.6, y: -s * 0.3, width: s * 1.2, height: s * 0.6))
                        .applying(CGAffineTransform(translationX: -s * 0.2, y: 0).rotated(by: 0.3).translatedBy(x: s * 0.2, y: 0)), with: .color(c))
                var b = g; b.opacity = 0.15
                b.fill(Path(ellipseIn: CGRect(x: s * 0.2 - s * 0.6, y: -s * 0.3, width: s * 1.2, height: s * 0.6))
                        .applying(CGAffineTransform(translationX: s * 0.2, y: 0).rotated(by: -0.3).translatedBy(x: -s * 0.2, y: 0)), with: .color(c))
            }
        case "sparkles":
            for s in sparkles {
                let tw = sin(s.phase), alpha = max(0, tw) * 0.25 * s.life
                guard alpha > 0.01 else { continue }
                let r = s.size * (0.5 + max(0, tw) * 0.5) * p.size
                var path = Path()
                path.move(to: CGPoint(x: s.x, y: s.y - r))
                path.addQuadCurve(to: CGPoint(x: s.x + r, y: s.y), control: CGPoint(x: s.x + r * 0.15, y: s.y - r * 0.15))
                path.addQuadCurve(to: CGPoint(x: s.x, y: s.y + r), control: CGPoint(x: s.x + r * 0.15, y: s.y + r * 0.15))
                path.addQuadCurve(to: CGPoint(x: s.x - r, y: s.y), control: CGPoint(x: s.x - r * 0.15, y: s.y + r * 0.15))
                path.addQuadCurve(to: CGPoint(x: s.x, y: s.y - r), control: CGPoint(x: s.x - r * 0.15, y: s.y - r * 0.15))
                var g = ctx; g.opacity = alpha
                g.fill(path, with: .color(c))
            }
        case "embers":
            var g = ctx
            g.blendMode = .plusLighter                            // globalCompositeOperation = 'lighter'
            for e in embers {
                let ratio = e.life / e.maxLife, fade = min(1, min(ratio * 4, (1 - ratio) * 3))
                let r = e.r * (e.spark ? 2.4 : 1) * p.size, a = (e.spark ? 0.9 : 0.55) * fade
                guard a > 0 else { continue }
                for (n, pt) in e.trail.enumerated() {             // the canvas keeps 82 % of the last frame
                    let ta = a * pow(0.82, Double(n + 1)) * 0.5
                    g.fill(Path(ellipseIn: CGRect(x: pt.x - r, y: pt.y - r, width: r * 2, height: r * 2)), with: .color(p.color.alpha(ta).color))
                }
                let rect = CGRect(x: e.x - r * 4, y: e.y - r * 4, width: r * 8, height: r * 8)
                g.fill(Path(rect), with: .radialGradient(Gradient(stops: [
                    .init(color: p.color.alpha(a).color, location: 0), .init(color: p.color.alpha(a * 0.3).color, location: 0.4),
                    .init(color: p.color.alpha(0).color, location: 1)]), center: CGPoint(x: e.x, y: e.y), startRadius: 0, endRadius: r * 4))
                g.fill(Path(ellipseIn: CGRect(x: e.x - r * 0.5, y: e.y - r * 0.5, width: r, height: r)), with: .color(.white.opacity(a * 0.6)))
            }
        case "ascii-fireflies":
            // <pre> at 14px 16px padding, 12px ui-monospace, line-height 1, in the effect color
            for (i, line) in asciiLines.enumerated() {          // line-height 1: a row every 12px
                let text = Text(line).font(.system(size: 12, design: .monospaced)).foregroundColor(c)
                ctx.draw(text, at: CGPoint(x: 16, y: 14 + Double(i) * 12), anchor: .topLeading)
            }
        default: break
        }
    }
}
