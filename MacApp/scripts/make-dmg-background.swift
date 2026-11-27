#!/usr/bin/env swift
// make-dmg-background.swift - draws the background picture of the Media Fixer disk image window.
//
//   swift MacApp/scripts/make-dmg-background.swift [OUTPUT_FOLDER]
//
// Writes (default OUTPUT_FOLDER = MacApp/Packaging):
//   dmg-background.tiff   1x + 2x (Retina) picture that build-app.sh puts in the disk image
//   dmg-background.png    1x preview
//
// The layout must match the DMG_* settings in build-app.sh: a 660 x 510 point design area,
// 104 point icons, Media Fixer.app centred at (170, 200), Applications at (490, 200) and
// "Read Me First.txt" at (330, 380) (Finder positions are icon centres, measured from the
// top-left corner of the window's content). The picture runs 40 points further to the right
// and 60 points further down in plain dark colour: the window is tall enough for the design
// even when Finder shows a tab bar, and without one the extra space is dark, never white.
//
// Finder draws the file names itself, in black (light mode) or white (dark mode). Each name
// sits on a mid-grey tag that keeps both readable (about 4.5:1 contrast either way).

import AppKit
import CoreGraphics
import CoreText
import Foundation
import ImageIO
import UniformTypeIdentifiers

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(("make-dmg-background: " + message + "\n").data(using: .utf8)!)
    exit(1)
}

let scriptURL = URL(fileURLWithPath: #filePath).standardizedFileURL
let defaultOutput = scriptURL.deletingLastPathComponent().deletingLastPathComponent()
    .appendingPathComponent("Packaging", isDirectory: true)
let outputDir = CommandLine.arguments.dropFirst().first
    .map { URL(fileURLWithPath: $0, isDirectory: true).standardizedFileURL } ?? defaultOutput

// Layout (points, top-left origin). Keep in sync with build-app.sh.
let windowWidth: CGFloat = 660
let windowHeight: CGFloat = 510
let bleedRight: CGFloat = 40
let bleedBottom: CGFloat = 60
let iconSize: CGFloat = 104
let appCenter = CGPoint(x: 170, y: 200)
let applicationsCenter = CGPoint(x: 490, y: 200)
let readMeCenter = CGPoint(x: 330, y: 380)

let canvasWidth = windowWidth + bleedRight
let canvasHeight = windowHeight + bleedBottom
let sRGB = CGColorSpace(name: CGColorSpace.sRGB)!

func color(_ hex: UInt32, _ alpha: CGFloat = 1) -> CGColor {
    CGColor(srgbRed: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255,
            blue: CGFloat(hex & 0xFF) / 255, alpha: alpha)
}

func gradient(_ stops: [(CGFloat, CGColor)]) -> CGGradient {
    CGGradient(colorsSpace: sRGB, colors: stops.map { $0.1 } as CFArray, locations: stops.map { $0.0 })!
}

/// Draws one line of text; `parts` may use different colours. Returns the line's width.
@discardableResult
func drawText(_ ctx: CGContext, _ parts: [(String, CGColor)], font: NSFont, kern: CGFloat = 0,
              baseline: CGFloat, centerX: CGFloat? = nil, rightX: CGFloat? = nil) -> CGFloat {
    let text = NSMutableAttributedString()
    for (string, partColor) in parts {
        text.append(NSAttributedString(string: string, attributes: [
            NSAttributedString.Key(kCTFontAttributeName as String): font,
            NSAttributedString.Key(kCTForegroundColorAttributeName as String): partColor,
            NSAttributedString.Key(kCTKernAttributeName as String): kern,
        ]))
    }
    let line = CTLineCreateWithAttributedString(text)
    let width = CGFloat(CTLineGetTypographicBounds(line, nil, nil, nil)) - kern  // no trailing kern
    var x: CGFloat = 0
    if let cx = centerX { x = cx - width / 2 }
    if let rx = rightX { x = rx - width }
    ctx.saveGState()
    ctx.textMatrix = CGAffineTransform(scaleX: 1, y: -1)   // upright glyphs in the flipped context
    ctx.textPosition = CGPoint(x: x, y: baseline)
    CTLineDraw(line, ctx)
    ctx.restoreGState()
    return width
}

func render(scale: CGFloat) -> CGImage {
    let pixelWidth = Int(canvasWidth * scale), pixelHeight = Int(canvasHeight * scale)
    guard let ctx = CGContext(data: nil, width: pixelWidth, height: pixelHeight, bitsPerComponent: 8,
                              bytesPerRow: 0, space: sRGB,
                              bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else {
        fail("could not create a drawing canvas")
    }
    ctx.translateBy(x: 0, y: CGFloat(pixelHeight))
    ctx.scaleBy(x: scale, y: -scale)   // points, y grows downwards
    ctx.setShouldAntialias(true)
    ctx.setShouldSmoothFonts(true)

    // Dark charcoal, warming slightly towards the bottom (the app icon's palette).
    ctx.drawLinearGradient(gradient([(0, color(0x2A2B31)), (0.55, color(0x1D1E23)), (1, color(0x141518))]),
                           start: .zero, end: CGPoint(x: 0, y: canvasHeight), options: [])
    let floor = CGPoint(x: windowWidth / 2, y: windowHeight + 60)
    ctx.drawRadialGradient(gradient([(0, color(0xE5A00D, 0.20)), (1, color(0xE5A00D, 0))]),
                           startCenter: floor, startRadius: 0, endCenter: floor, endRadius: 420, options: [])

    // Soft pools of light where the two big icons sit.
    for center in [appCenter, applicationsCenter] {
        let pool = CGPoint(x: center.x, y: center.y + 8)
        ctx.drawRadialGradient(gradient([(0, color(0xFFFFFF, 0.075)), (1, color(0xFFFFFF, 0))]),
                               startCenter: pool, startRadius: 0, endCenter: pool, endRadius: 118, options: [])
    }

    // Headline.
    let white = color(0xF4F4F6), amber = color(0xF5B33C)
    drawText(ctx, [("Drag ", white), ("Media Fixer", amber), (" to Applications", white)],
             font: NSFont.systemFont(ofSize: 22, weight: .semibold), baseline: 62, centerX: windowWidth / 2)

    // Name tags under each icon (Finder writes the names on them).
    func tag(_ center: CGPoint, width: CGFloat) {
        let rect = CGRect(x: center.x - width / 2, y: center.y + iconSize / 2 + 3, width: width, height: 24)
        let path = CGPath(roundedRect: rect, cornerWidth: 12, cornerHeight: 12, transform: nil)
        ctx.addPath(path)
        ctx.setFillColor(color(0x76787E))
        ctx.fillPath()
        ctx.addPath(path)
        ctx.setStrokeColor(color(0xFFFFFF, 0.10))
        ctx.setLineWidth(1)
        ctx.strokePath()
    }
    tag(appCenter, width: 132)
    tag(applicationsCenter, width: 132)
    tag(readMeCenter, width: 150)

    // Arrow from the app to Applications: a gentle amber arc with a rounded head.
    let start = CGPoint(x: appCenter.x + iconSize / 2 + 26, y: appCenter.y + 2)
    let end = CGPoint(x: applicationsCenter.x - iconSize / 2 - 30, y: applicationsCenter.y + 2)
    let control = CGPoint(x: (start.x + end.x) / 2, y: start.y - 34)
    let shaft = CGMutablePath()
    shaft.move(to: start)
    shaft.addQuadCurve(to: end, control: control)
    let arrowGradient = gradient([(0, color(0xFFD36B)), (1, color(0xF08A1C))])
    ctx.saveGState()
    ctx.addPath(shaft.copy(strokingWithWidth: 7, lineCap: .round, lineJoin: .round, miterLimit: 10))
    ctx.clip()
    ctx.drawLinearGradient(arrowGradient, start: start, end: end, options: [.drawsBeforeStartLocation, .drawsAfterEndLocation])
    ctx.restoreGState()
    let angle = atan2(end.y - control.y, end.x - control.x)
    func rotated(_ dx: CGFloat, _ dy: CGFloat) -> CGPoint {
        CGPoint(x: end.x + dx * cos(angle) - dy * sin(angle), y: end.y + dx * sin(angle) + dy * cos(angle))
    }
    let head = CGMutablePath()
    let tip = rotated(17, 0), left = rotated(-6, -13), right = rotated(-6, 13)
    head.move(to: CGPoint(x: (left.x + right.x) / 2, y: (left.y + right.y) / 2))
    head.addArc(tangent1End: left, tangent2End: tip, radius: 3)
    head.addArc(tangent1End: tip, tangent2End: right, radius: 3)
    head.addArc(tangent1End: right, tangent2End: left, radius: 3)
    head.closeSubpath()
    ctx.addPath(head)
    ctx.setFillColor(color(0xF08A1C))
    ctx.fillPath()

    // A hint pointing at the Read Me.
    drawText(ctx, [("Opening it for the first time?", color(0xB9BCC4))],
             font: NSFont.systemFont(ofSize: 13, weight: .medium),
             baseline: readMeCenter.y - 4, rightX: readMeCenter.x - iconSize / 2 - 18)
    drawText(ctx, [("Read this first \u{2192}", color(0xF5B33C))],
             font: NSFont.systemFont(ofSize: 13, weight: .semibold),
             baseline: readMeCenter.y + 14, rightX: readMeCenter.x - iconSize / 2 - 18)

    // Wordmark.
    let markFont = NSFont.systemFont(ofSize: 10.5, weight: .semibold)
    let markBaseline = windowHeight - 22
    let markWidth = drawText(ctx, [("SOUTH FLORIDA MEDIA", color(0x8E9199))], font: markFont, kern: 2.6,
                             baseline: markBaseline, centerX: windowWidth / 2)
    ctx.setStrokeColor(color(0xE5A00D, 0.75))
    ctx.setLineWidth(1)
    for side: CGFloat in [-1, 1] {
        let inner = windowWidth / 2 + side * (markWidth / 2 + 12)
        ctx.move(to: CGPoint(x: inner, y: markBaseline - 4))
        ctx.addLine(to: CGPoint(x: inner + side * 26, y: markBaseline - 4))
    }
    ctx.strokePath()

    guard let image = ctx.makeImage() else { fail("could not render the picture") }
    return image
}

func writePNG(_ image: CGImage, dpi: Int, to url: URL) {
    guard let dest = CGImageDestinationCreateWithURL(url as CFURL, UTType.png.identifier as CFString, 1, nil) else {
        fail("could not create \(url.path)")
    }
    let properties: [CFString: Any] = [kCGImagePropertyDPIWidth: dpi, kCGImagePropertyDPIHeight: dpi]
    CGImageDestinationAddImage(dest, image, properties as CFDictionary)
    guard CGImageDestinationFinalize(dest) else { fail("could not write \(url.path)") }
}

let fm = FileManager.default
let work = fm.temporaryDirectory.appendingPathComponent("dmg-background-\(getpid())", isDirectory: true)
do {
    try fm.createDirectory(at: work, withIntermediateDirectories: true)
    try fm.createDirectory(at: outputDir, withIntermediateDirectories: true)
} catch {
    fail("could not create folders: \(error)")
}
defer { try? fm.removeItem(at: work) }

let png1x = work.appendingPathComponent("dmg-background.png")
let png2x = work.appendingPathComponent("dmg-background@2x.png")
let tiff = work.appendingPathComponent("dmg-background.tiff")
writePNG(render(scale: 1), dpi: 72, to: png1x)
writePNG(render(scale: 2), dpi: 144, to: png2x)

// One TIFF holding both sizes, so the picture is sharp on Retina screens.
let tiffutil = Process()
tiffutil.executableURL = URL(fileURLWithPath: "/usr/bin/tiffutil")
tiffutil.arguments = ["-cathidpicheck", png1x.path, png2x.path, "-out", tiff.path]
tiffutil.standardOutput = FileHandle.nullDevice
do { try tiffutil.run() } catch { fail("could not run tiffutil: \(error)") }
tiffutil.waitUntilExit()
guard tiffutil.terminationStatus == 0 else { fail("tiffutil failed (exit \(tiffutil.terminationStatus))") }

for (source, name) in [(tiff, "dmg-background.tiff"), (png1x, "dmg-background.png")] {
    let target = outputDir.appendingPathComponent(name)
    do {
        if fm.fileExists(atPath: target.path) { try fm.removeItem(at: target) }
        try fm.copyItem(at: source, to: target)
    } catch {
        fail("could not save \(target.path): \(error)")
    }
    print("Wrote \(target.path)")
}
