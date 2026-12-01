// make_icon.swift — draws the Logik Firestorm app icon (1024×1024 PNG).
// Usage: swift make_icon.swift <out.png>    (make_icon.sh wraps this into AppIcon.icns)
//
// Design: macOS-style rounded square, dark graphite gradient, an orange-to-red
// flame (the SF Symbol used in the menu bar), and a blue link badge.

import AppKit

let px = 1024
let out = CommandLine.arguments.dropFirst().first ?? "icon_1024.png"

let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: px, pixelsHigh: px,
                           bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                           colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
rep.size = NSSize(width: px, height: px)
NSGraphicsContext.saveGraphicsState()
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
let ctx = NSGraphicsContext.current!.cgContext

func rgb(_ r: CGFloat, _ g: CGFloat, _ b: CGFloat, _ a: CGFloat = 1) -> NSColor {
    NSColor(srgbRed: r / 255, green: g / 255, blue: b / 255, alpha: a)
}

// Tile: Apple's icon grid puts an 824 pt rounded square inside the 1024 canvas.
let tile = NSRect(x: 100, y: 100, width: 824, height: 824)
let tilePath = NSBezierPath(roundedRect: tile, xRadius: 185, yRadius: 185)

// Soft drop shadow under the tile.
ctx.saveGState()
let shadow = NSShadow()
shadow.shadowColor = rgb(0, 0, 0, 0.45)
shadow.shadowBlurRadius = 28
shadow.shadowOffset = NSSize(width: 0, height: -12)
shadow.set()
rgb(30, 30, 34).setFill()
tilePath.fill()
ctx.restoreGState()

// Graphite background gradient.
NSGradient(colors: [rgb(58, 60, 68), rgb(22, 23, 28)])!.draw(in: tilePath, angle: -90)

// Warm glow behind the flame.
ctx.saveGState()
tilePath.addClip()
NSGradient(colors: [rgb(255, 120, 40, 0.38), rgb(255, 80, 20, 0)])!
    .draw(fromCenter: NSPoint(x: 512, y: 470), radius: 0,
          toCenter: NSPoint(x: 512, y: 470), radius: 380, options: [])
ctx.restoreGState()

// Flame: render the SF Symbol as a mask, then fill it with a vertical gradient.
let symbolConfig = NSImage.SymbolConfiguration(pointSize: 520, weight: .regular)
guard let flame = NSImage(systemSymbolName: "flame.fill", accessibilityDescription: nil)?
    .withSymbolConfiguration(symbolConfig) else { fatalError("flame.fill symbol unavailable") }
let fs = flame.size
let scale = min(500 / fs.width, 560 / fs.height)
let flameRect = NSRect(x: 512 - fs.width * scale / 2, y: 190,
                       width: fs.width * scale, height: fs.height * scale)

let maskImage = NSImage(size: NSSize(width: px, height: px), flipped: false) { _ in
    flame.draw(in: flameRect)
    return true
}
var maskRect = NSRect(x: 0, y: 0, width: px, height: px)
if let mask = maskImage.cgImage(forProposedRect: &maskRect, context: nil, hints: nil) {
    ctx.saveGState()
    ctx.clip(to: CGRect(x: 0, y: 0, width: px, height: px), mask: mask)
    NSGradient(colors: [rgb(255, 214, 90), rgb(255, 128, 32), rgb(230, 52, 38)],
               atLocations: [0, 0.45, 1], colorSpace: .sRGB)!
        .draw(in: flameRect, angle: -90)
    ctx.restoreGState()
}

// Link badge: blue disc with a white link glyph, lower right.
let badge = NSRect(x: 628, y: 150, width: 236, height: 236)
ctx.saveGState()
let badgeShadow = NSShadow()
badgeShadow.shadowColor = rgb(0, 0, 0, 0.5)
badgeShadow.shadowBlurRadius = 18
badgeShadow.shadowOffset = NSSize(width: 0, height: -6)
badgeShadow.set()
rgb(22, 23, 28).setFill()
NSBezierPath(ovalIn: badge.insetBy(dx: -14, dy: -14)).fill()   // dark ring separates it from the tile
ctx.restoreGState()
NSGradient(colors: [rgb(64, 156, 255), rgb(20, 104, 220)])!
    .draw(in: NSBezierPath(ovalIn: badge), angle: -90)

let linkConfig = NSImage.SymbolConfiguration(pointSize: 120, weight: .bold)
    .applying(.init(paletteColors: [.white]))
if let link = NSImage(systemSymbolName: "link", accessibilityDescription: nil)?
    .withSymbolConfiguration(linkConfig) {
    let ls = link.size
    let k = min(150 / ls.width, 150 / ls.height)
    link.draw(in: NSRect(x: badge.midX - ls.width * k / 2, y: badge.midY - ls.height * k / 2,
                         width: ls.width * k, height: ls.height * k))
}

NSGraphicsContext.restoreGraphicsState()
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: out))
print("wrote \(out)")
