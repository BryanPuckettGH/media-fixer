#!/usr/bin/env swift
// make-icon.swift - draws the Media Fixer app icon and builds AppIcon.icns.
//
//   swift MacApp/scripts/make-icon.swift [OUTPUT_FOLDER]
//
// Writes (default OUTPUT_FOLDER = MacApp/Packaging next to this script's folder):
//   AppIcon-1024.png   the 1024 x 1024 master (also the preview)
//   AppIcon.icns       every size from 16 to 1024 (@1x and @2x), used by build-app.sh
// The .iconset is assembled in a temporary folder outside any cloud-synced folder, then removed.
//
// The artwork is drawn with plain CoreGraphics shapes (no SF Symbols: their licence
// does not allow them in app icons). It follows the macOS (Big Sur and later) icon
// grid: an 824 x 824 rounded square with continuous corners, centred on a
// 1024 x 1024 canvas, with a soft drop shadow.

import AppKit
import CoreGraphics
import Foundation
import SwiftUI  // only for the continuous-corner rounded-square path
import UniformTypeIdentifiers

// MARK: - Paths and helpers

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(("make-icon: " + message + "\n").data(using: .utf8)!)
    exit(1)
}

let scriptURL = URL(fileURLWithPath: #filePath).standardizedFileURL
let defaultOutput = scriptURL.deletingLastPathComponent()      // MacApp/scripts
    .deletingLastPathComponent()                                // MacApp
    .appendingPathComponent("Packaging", isDirectory: true)
let args = Array(CommandLine.arguments.dropFirst())
let outputDir = args.first.map { URL(fileURLWithPath: $0, isDirectory: true).standardizedFileURL } ?? defaultOutput

let fm = FileManager.default
let workRoot: URL = {
    if let scratch = ProcessInfo.processInfo.environment["PLEXFIXER_SCRATCH"], !scratch.isEmpty {
        return URL(fileURLWithPath: scratch, isDirectory: true).appendingPathComponent("packaging", isDirectory: true)
    }
    return fm.temporaryDirectory
}()
let workDir = workRoot.appendingPathComponent("icon-work-\(getpid())", isDirectory: true)

let sRGB = CGColorSpace(name: CGColorSpace.sRGB)!

func color(_ hex: UInt32, _ alpha: CGFloat = 1) -> CGColor {
    CGColor(srgbRed: CGFloat((hex >> 16) & 0xFF) / 255,
            green: CGFloat((hex >> 8) & 0xFF) / 255,
            blue: CGFloat(hex & 0xFF) / 255,
            alpha: alpha)
}

func gradient(_ stops: [(CGFloat, CGColor)]) -> CGGradient {
    CGGradient(colorsSpace: sRGB, colors: stops.map { $0.1 } as CFArray, locations: stops.map { $0.0 })!
}

/// A polygon whose corners are rounded with the given radius.
func roundedPolygon(_ points: [CGPoint], radius: CGFloat) -> CGPath {
    let path = CGMutablePath()
    let n = points.count
    let last = points[n - 1], first = points[0]
    path.move(to: CGPoint(x: (last.x + first.x) / 2, y: (last.y + first.y) / 2))
    for i in 0..<n {
        path.addArc(tangent1End: points[i], tangent2End: points[(i + 1) % n], radius: radius)
    }
    path.closeSubpath()
    return path
}

/// A four-pointed "twinkle" star with curved, pinched sides.
func sparkle(center c: CGPoint, radius r: CGFloat, pinch: CGFloat = 0.16) -> CGPath {
    let tips = [CGPoint(x: c.x, y: c.y - r), CGPoint(x: c.x + r, y: c.y),
                CGPoint(x: c.x, y: c.y + r), CGPoint(x: c.x - r, y: c.y)]
    let path = CGMutablePath()
    path.move(to: tips[0])
    for i in 0..<4 {
        let a = tips[i], b = tips[(i + 1) % 4]
        let mid = CGPoint(x: (a.x + b.x) / 2, y: (a.y + b.y) / 2)
        path.addQuadCurve(to: b, control: CGPoint(x: c.x + (mid.x - c.x) * pinch, y: c.y + (mid.y - c.y) * pinch))
    }
    path.closeSubpath()
    return path
}

func roundedRect(_ rect: CGRect, _ radius: CGFloat) -> CGPath {
    CGPath(roundedRect: rect, cornerWidth: radius, cornerHeight: radius, transform: nil)
}

// MARK: - Drawing (top-left origin, 1024 x 1024 points = pixels)

let size = 1024
guard let ctx = CGContext(data: nil, width: size, height: size, bitsPerComponent: 8, bytesPerRow: 0,
                          space: sRGB, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else {
    fail("could not create a drawing canvas")
}
ctx.translateBy(x: 0, y: CGFloat(size))
ctx.scaleBy(x: 1, y: -1)   // y grows downwards from here on (shadow offsets stay in device space: -y = down)
ctx.setAllowsAntialiasing(true)
ctx.setShouldAntialias(true)
ctx.interpolationQuality = .high

let body = CGRect(x: 100, y: 100, width: 824, height: 824)
let bodyPath = RoundedRectangle(cornerRadius: 185.4, style: .continuous).path(in: body).cgPath

// 1. Drop shadow under the rounded square.
ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: -10), blur: 26, color: color(0x000000, 0.42))
ctx.addPath(bodyPath)
ctx.setFillColor(color(0x18191D))
ctx.fillPath()
ctx.restoreGState()

// Everything else stays inside the rounded square.
ctx.saveGState()
ctx.addPath(bodyPath)
ctx.clip()

// 2. Background: deep charcoal at the top, warming to a rich amber at the bottom,
//    plus a soft amber glow behind the artwork.
ctx.drawLinearGradient(gradient([(0, color(0x34363E)), (0.38, color(0x202127)), (0.62, color(0x2A1F14)),
                                 (0.86, color(0x7A4308)), (1, color(0xB8650A))]),
                       start: CGPoint(x: 512, y: 100), end: CGPoint(x: 512, y: 924), options: [])
let glowCenter = CGPoint(x: 560, y: 560)
ctx.drawRadialGradient(gradient([(0, color(0xFFB020, 0.50)), (0.4, color(0xF39A12, 0.16)), (1, color(0xE5A00D, 0))]),
                       startCenter: glowCenter, startRadius: 0, endCenter: glowCenter, endRadius: 430, options: [])

// 3. Film strip running across the icon, tilted slightly upwards to the right.
ctx.saveGState()
ctx.translateBy(x: 512, y: 548)
ctx.rotate(by: -12 * .pi / 180)
let stripHalfHeight: CGFloat = 132
let strip = CGRect(x: -640, y: -stripHalfHeight, width: 1280, height: stripHalfHeight * 2)
let holes = CGMutablePath()
var x: CGFloat = -640 + 18
while x < 640 {
    holes.addPath(roundedRect(CGRect(x: x, y: -stripHalfHeight + 20, width: 44, height: 32), 9))
    holes.addPath(roundedRect(CGRect(x: x, y: stripHalfHeight - 52, width: 44, height: 32), 9))
    x += 78
}
let stripPath = CGMutablePath()
stripPath.addRect(strip)
stripPath.addPath(holes)
// Shadow below the strip so it floats above the background.
ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: -12), blur: 30, color: color(0x000000, 0.55))
ctx.addPath(stripPath)
ctx.setFillColor(color(0x2C2E35))
ctx.fillPath(using: .evenOdd)
ctx.restoreGState()
// Strip body with sprocket holes cut out (the glow shows through them).
ctx.saveGState()
ctx.addPath(stripPath)
ctx.clip(using: .evenOdd)
ctx.drawLinearGradient(gradient([(0, color(0x5A5D67)), (0.5, color(0x40434B)), (1, color(0x2E3037))]),
                       start: CGPoint(x: 0, y: -stripHalfHeight), end: CGPoint(x: 0, y: stripHalfHeight), options: [])
ctx.restoreGState()
// Picture frames between the two rows of holes.
let frameTop = -stripHalfHeight + 66
let frameHeight = (stripHalfHeight - 66) * 2
var fx: CGFloat = -95 - 200 * 3
while fx < 640 {
    let frame = roundedRect(CGRect(x: fx, y: frameTop, width: 190, height: frameHeight), 12)
    ctx.saveGState()
    ctx.addPath(frame)
    ctx.clip()
    ctx.drawLinearGradient(gradient([(0, color(0x15161A, 0.92)), (1, color(0x24252B, 0.92))]),
                           start: CGPoint(x: 0, y: frameTop), end: CGPoint(x: 0, y: frameTop + frameHeight), options: [])
    ctx.restoreGState()
    fx += 200
}
// Thin highlight along the strip's top edge.
ctx.setStrokeColor(color(0xFFFFFF, 0.16))
ctx.setLineWidth(3)
ctx.move(to: CGPoint(x: -640, y: -stripHalfHeight + 1.5))
ctx.addLine(to: CGPoint(x: 640, y: -stripHalfHeight + 1.5))
ctx.strokePath()
ctx.restoreGState()

// 4. Big amber "play" triangle in the middle.
let triangle = roundedPolygon([CGPoint(x: 392, y: 300), CGPoint(x: 752, y: 512), CGPoint(x: 392, y: 724)], radius: 54)
ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: -16), blur: 38, color: color(0x000000, 0.55))
ctx.addPath(triangle)
ctx.setFillColor(color(0xE89A12))
ctx.fillPath()
ctx.restoreGState()
ctx.saveGState()
ctx.addPath(triangle)
ctx.clip()
ctx.drawLinearGradient(gradient([(0, color(0xFFD866)), (0.5, color(0xF5A623)), (1, color(0xE0701A))]),
                       start: CGPoint(x: 400, y: 300), end: CGPoint(x: 700, y: 724), options: [])
// Glossy light on the upper half.
ctx.drawLinearGradient(gradient([(0, color(0xFFFFFF, 0.38)), (1, color(0xFFFFFF, 0))]),
                       start: CGPoint(x: 512, y: 300), end: CGPoint(x: 512, y: 540), options: [])
ctx.restoreGState()
ctx.saveGState()
ctx.addPath(triangle)
ctx.setStrokeColor(color(0xFFE7A0, 0.55))
ctx.setLineWidth(4)
ctx.clip()           // keep only the inner half of the stroke
ctx.addPath(triangle)
ctx.strokePath()
ctx.restoreGState()

// 5. Sparkles: "this gets tidied up".
func drawSparkle(_ path: CGPath, center: CGPoint, radius: CGFloat, glow: CGFloat) {
    ctx.saveGState()
    ctx.setShadow(offset: .zero, blur: glow, color: color(0xFFC94A, 0.85))
    ctx.addPath(path)
    ctx.setFillColor(color(0xFFF4D6))
    ctx.fillPath()
    ctx.restoreGState()
    ctx.saveGState()
    ctx.addPath(path)
    ctx.clip()
    ctx.drawRadialGradient(gradient([(0, color(0xFFFFFF)), (0.55, color(0xFFF1C9)), (1, color(0xFFD978))]),
                           startCenter: center, startRadius: 0, endCenter: center, endRadius: radius, options: [])
    ctx.restoreGState()
}
// (The strip's top edge runs from about y = 420 at x = 512 to y = 340 at x = 860;
//  the sparkles stay above it.)
let mainSparkle = CGPoint(x: 724, y: 236)
drawSparkle(sparkle(center: mainSparkle, radius: 104), center: mainSparkle, radius: 104, glow: 46)
let smallSparkle = CGPoint(x: 862, y: 296)
drawSparkle(sparkle(center: smallSparkle, radius: 26, pinch: 0.2), center: smallSparkle, radius: 26, glow: 16)
let tinySparkle = CGPoint(x: 600, y: 160)
drawSparkle(sparkle(center: tinySparkle, radius: 30, pinch: 0.2), center: tinySparkle, radius: 30, glow: 16)

// 6. Soft sheen from the top and a faint rim, for a glassy finish.
ctx.drawRadialGradient(gradient([(0, color(0xFFFFFF, 0.10)), (1, color(0xFFFFFF, 0))]),
                       startCenter: CGPoint(x: 330, y: 110), startRadius: 0,
                       endCenter: CGPoint(x: 330, y: 110), endRadius: 620, options: [])
ctx.addPath(bodyPath)
ctx.setStrokeColor(color(0xFFFFFF, 0.13))
ctx.setLineWidth(4)   // clipped to the body, so 2 px show on the inside
ctx.strokePath()
ctx.restoreGState()

guard let image = ctx.makeImage() else { fail("could not render the icon") }

// MARK: - Write the PNG, the .iconset and the .icns

func run(_ tool: String, _ arguments: [String], timeout: TimeInterval = 60) {
    let process = Process()
    process.executableURL = URL(fileURLWithPath: tool)
    process.arguments = arguments
    process.standardOutput = FileHandle.nullDevice
    let done = DispatchSemaphore(value: 0)
    process.terminationHandler = { _ in done.signal() }
    do { try process.run() } catch { fail("could not run \(tool): \(error)") }
    if done.wait(timeout: .now() + timeout) == .timedOut {
        process.terminate()
        fail("\(tool) took longer than \(Int(timeout)) s and was stopped")
    }
    if process.terminationStatus != 0 {
        fail("\(tool) \(arguments.joined(separator: " ")) failed (exit \(process.terminationStatus))")
    }
}

do {
    try fm.createDirectory(at: workDir, withIntermediateDirectories: true)
    try fm.createDirectory(at: outputDir, withIntermediateDirectories: true)
} catch {
    fail("could not create folders: \(error)")
}
defer { try? fm.removeItem(at: workDir) }

let masterURL = workDir.appendingPathComponent("AppIcon-1024.png")
guard let dest = CGImageDestinationCreateWithURL(masterURL as CFURL, UTType.png.identifier as CFString, 1, nil) else {
    fail("could not create \(masterURL.path)")
}
CGImageDestinationAddImage(dest, image, nil)
guard CGImageDestinationFinalize(dest) else { fail("could not write \(masterURL.path)") }

let iconset = workDir.appendingPathComponent("AppIcon.iconset", isDirectory: true)
try? fm.createDirectory(at: iconset, withIntermediateDirectories: true)
let variants: [(String, Int)] = [
    ("16x16", 16), ("16x16@2x", 32), ("32x32", 32), ("32x32@2x", 64),
    ("128x128", 128), ("128x128@2x", 256), ("256x256", 256), ("256x256@2x", 512),
    ("512x512", 512), ("512x512@2x", 1024),
]
for (name, pixels) in variants {
    let out = iconset.appendingPathComponent("icon_\(name).png").path
    run("/usr/bin/sips", ["-z", "\(pixels)", "\(pixels)", masterURL.path, "--out", out])
}
let icnsURL = workDir.appendingPathComponent("AppIcon.icns")
run("/usr/bin/iconutil", ["-c", "icns", iconset.path, "-o", icnsURL.path])

for (source, name) in [(masterURL, "AppIcon-1024.png"), (icnsURL, "AppIcon.icns")] {
    let target = outputDir.appendingPathComponent(name)
    do {
        if fm.fileExists(atPath: target.path) { try fm.removeItem(at: target) }
        try fm.copyItem(at: source, to: target)
    } catch {
        fail("could not save \(target.path): \(error)")
    }
    print("Wrote \(target.path)")
}
