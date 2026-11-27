import SwiftUI

/// Little stand-in "posters" drawn in code (no real artwork is used), saved as poster.jpg files
/// so the demo exercises the real ImageIO loading path.
enum ArtMotif {
    case moonCastle, sunHorizon, neonGrid, rings, dunes, skyline, vortex
}

struct DemoPosterArt: View {
    let title: String
    let tagline: String
    let motif: ArtMotif
    let colors: [Color]
    let accent: Color

    var body: some View {
        ZStack {
            LinearGradient(colors: colors, startPoint: .top, endPoint: .bottom)
            motifView
            LinearGradient(colors: [.clear, .black.opacity(0.55)], startPoint: .center, endPoint: .bottom)
            VStack(spacing: 5) {
                Spacer()
                Text(title.uppercased())
                    .font(.system(size: 18, weight: .heavy, design: .serif))
                    .tracking(1.1)
                    .multilineTextAlignment(.center)
                    .lineLimit(3)
                    .minimumScaleFactor(0.6)
                    .foregroundStyle(.white)
                    .shadow(color: .black.opacity(0.5), radius: 4, y: 2)
                Text(tagline.uppercased())
                    .font(.system(size: 7, weight: .semibold))
                    .tracking(2.2)
                    .foregroundStyle(.white.opacity(0.72))
            }
            .padding(.horizontal, 14)
            .padding(.bottom, 16)
        }
        .frame(width: 200, height: 300)
        .clipped()
    }

    @ViewBuilder
    private var motifView: some View {
        switch motif {
        case .moonCastle:
            ZStack {
                Stars(seed: 11, count: 80)
                Circle()
                    .fill(RadialGradient(colors: [.white, accent], center: .center, startRadius: 4, endRadius: 46))
                    .frame(width: 84, height: 84)
                    .shadow(color: accent.opacity(0.9), radius: 26)
                    .offset(x: 40, y: -80)
                Castle()
                    .fill(Color.black.opacity(0.9))
                    .frame(width: 200, height: 150)
                    .offset(y: 75)
            }
        case .sunHorizon:
            ZStack {
                Circle()
                    .fill(LinearGradient(colors: [accent, .orange], startPoint: .top, endPoint: .bottom))
                    .frame(width: 124, height: 124)
                    .shadow(color: accent.opacity(0.7), radius: 30)
                    .offset(y: -20)
                Mountains()
                    .fill(Color.black.opacity(0.82))
                    .frame(width: 200, height: 150)
                    .offset(y: 75)
            }
        case .neonGrid:
            NeonGrid(color: accent)
        case .rings:
            ZStack {
                ForEach(0..<7, id: \.self) { ring in
                    Circle()
                        .strokeBorder(accent.opacity(0.95 - Double(ring) * 0.12), lineWidth: 2)
                        .frame(width: CGFloat(34 + ring * 26), height: CGFloat(34 + ring * 26))
                }
                Circle().fill(accent).frame(width: 14, height: 14).shadow(color: accent, radius: 12)
            }
            .offset(y: -42)
        case .dunes:
            ZStack {
                Circle().fill(accent.opacity(0.9)).frame(width: 60, height: 60).offset(x: -44, y: -90)
                Dune(phase: 0.2, height: 0.42).fill(Color(red: 0.55, green: 0.33, blue: 0.16))
                Dune(phase: 1.4, height: 0.3).fill(Color(red: 0.36, green: 0.2, blue: 0.1))
            }
        case .skyline:
            ZStack {
                Stars(seed: 3, count: 40)
                Skyline(seed: 5, window: accent)
                    .frame(width: 200, height: 170)
                    .offset(y: 65)
            }
        case .vortex:
            ZStack {
                ForEach(0..<14, id: \.self) { step in
                    RoundedRectangle(cornerRadius: 6)
                        .strokeBorder(accent.opacity(1 - Double(step) / 15), lineWidth: 1.5)
                        .frame(width: CGFloat(150 - step * 9), height: CGFloat(150 - step * 9))
                        .rotationEffect(.degrees(Double(step) * 7))
                }
            }
            .offset(y: -36)
        }
    }
}

/// Deterministic star field.
private struct Stars: View {
    let seed: UInt64
    let count: Int

    var body: some View {
        Canvas { context, size in
            var state = seed &* 6_364_136_223_846_793_005 &+ 1
            func next() -> Double {
                state = state &* 6_364_136_223_846_793_005 &+ 1_442_695_040_888_963_407
                return Double(state >> 33) / Double(1 << 31)
            }
            for _ in 0..<count {
                let x = next() * size.width
                let y = next() * size.height * 0.7
                let radius = 0.4 + next() * 1.1
                context.fill(
                    Path(ellipseIn: CGRect(x: x, y: y, width: radius * 2, height: radius * 2)),
                    with: .color(.white.opacity(0.35 + next() * 0.6))
                )
            }
        }
    }
}

private struct Castle: Shape {
    func path(in rect: CGRect) -> Path {
        var path = Path()
        let w = rect.width, h = rect.height
        func tower(_ x: CGFloat, _ width: CGFloat, _ top: CGFloat, spire: CGFloat) {
            path.addRect(CGRect(x: x, y: top, width: width, height: h - top))
            path.move(to: CGPoint(x: x - 3, y: top))
            path.addLine(to: CGPoint(x: x + width / 2, y: top - spire))
            path.addLine(to: CGPoint(x: x + width + 3, y: top))
            path.closeSubpath()
        }
        path.addRect(CGRect(x: 0, y: h * 0.72, width: w, height: h * 0.28))
        tower(w * 0.10, w * 0.10, h * 0.50, spire: h * 0.16)
        tower(w * 0.27, w * 0.08, h * 0.40, spire: h * 0.14)
        tower(w * 0.42, w * 0.14, h * 0.22, spire: h * 0.22)
        tower(w * 0.62, w * 0.09, h * 0.36, spire: h * 0.15)
        tower(w * 0.78, w * 0.11, h * 0.52, spire: h * 0.12)
        return path
    }
}

private struct Mountains: Shape {
    func path(in rect: CGRect) -> Path {
        var path = Path()
        let w = rect.width, h = rect.height
        path.move(to: CGPoint(x: 0, y: h))
        let peaks: [(CGFloat, CGFloat)] = [(0, 0.55), (0.18, 0.2), (0.34, 0.5), (0.52, 0.08), (0.7, 0.45), (0.86, 0.25), (1, 0.5)]
        for (x, y) in peaks { path.addLine(to: CGPoint(x: x * w, y: y * h)) }
        path.addLine(to: CGPoint(x: w, y: h))
        path.closeSubpath()
        return path
    }
}

private struct Dune: Shape {
    let phase: Double
    let height: Double

    func path(in rect: CGRect) -> Path {
        var path = Path()
        path.move(to: CGPoint(x: 0, y: rect.height))
        for step in 0...40 {
            let t = Double(step) / 40
            let y = rect.height * (1 - height) + sin(t * .pi * 2 + phase) * rect.height * 0.05
            path.addLine(to: CGPoint(x: t * rect.width, y: y))
        }
        path.addLine(to: CGPoint(x: rect.width, y: rect.height))
        path.closeSubpath()
        return path
    }
}

private struct NeonGrid: View {
    let color: Color

    var body: some View {
        Canvas { context, size in
            let horizon = size.height * 0.48
            var lines = Path()
            for index in 0...16 {
                let x = size.width * CGFloat(index) / 16
                lines.move(to: CGPoint(x: size.width / 2 + (x - size.width / 2) * 0.08, y: horizon))
                lines.addLine(to: CGPoint(x: size.width / 2 + (x - size.width / 2) * 3, y: size.height))
            }
            for index in 1...10 {
                let t = pow(CGFloat(index) / 10, 2)
                let y = horizon + (size.height - horizon) * t
                lines.move(to: CGPoint(x: 0, y: y))
                lines.addLine(to: CGPoint(x: size.width, y: y))
            }
            context.stroke(lines, with: .color(color.opacity(0.85)), lineWidth: 1)
            let sun = CGRect(x: size.width / 2 - 44, y: horizon - 70, width: 88, height: 88)
            context.fill(Path(ellipseIn: sun), with: .linearGradient(
                Gradient(colors: [.yellow, color]),
                startPoint: CGPoint(x: sun.midX, y: sun.minY),
                endPoint: CGPoint(x: sun.midX, y: sun.maxY)
            ))
        }
    }
}

private struct Skyline: View {
    let seed: UInt64
    let window: Color

    var body: some View {
        Canvas { context, size in
            var state = seed
            func next() -> CGFloat {
                state = state &* 6_364_136_223_846_793_005 &+ 1_442_695_040_888_963_407
                return CGFloat(state >> 33) / CGFloat(1 << 31)
            }
            var x: CGFloat = 0
            while x < size.width {
                let width = 16 + next() * 22
                let height = size.height * (0.35 + next() * 0.6)
                let rect = CGRect(x: x, y: size.height - height, width: width, height: height)
                context.fill(Path(rect), with: .color(.black.opacity(0.9)))
                var wy = rect.minY + 6
                while wy < rect.maxY - 6 {
                    var wx = rect.minX + 4
                    while wx < rect.maxX - 5 {
                        if next() > 0.55 {
                            context.fill(Path(CGRect(x: wx, y: wy, width: 2.5, height: 3.5)), with: .color(window.opacity(0.85)))
                        }
                        wx += 6
                    }
                    wy += 8
                }
                x += width + 2
            }
        }
    }
}
