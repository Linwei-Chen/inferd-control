import CoreGraphics
import Foundation
import ImageIO
import UniformTypeIdentifiers

let colorSpace = CGColorSpace(name: CGColorSpace.sRGB)!
func color(_ r: CGFloat, _ g: CGFloat, _ b: CGFloat, _ a: CGFloat = 1) -> CGColor {
    CGColor(colorSpace: colorSpace, components: [r, g, b, a])!
}

func render(size: Int, at url: URL) {
    let context = CGContext(data: nil, width: size, height: size, bitsPerComponent: 8,
                            bytesPerRow: size * 4, space: colorSpace,
                            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    let scale = CGFloat(size) / 1024
    context.scaleBy(x: scale, y: scale)
    let bounds = CGRect(x: 91, y: 91, width: 842, height: 842)
    let tile = CGPath(roundedRect: bounds, cornerWidth: 204, cornerHeight: 204, transform: nil)
    context.saveGState()
    context.setShadow(offset: CGSize(width: 0, height: -13), blur: 29, color: color(0.02, 0.07, 0.19, 0.35))
    context.setFillColor(color(0.04, 0.16, 0.37))
    context.addPath(tile)
    context.fillPath()
    context.restoreGState()
    context.saveGState()
    context.addPath(tile)
    context.clip()
    let gradient = CGGradient(colorsSpace: colorSpace,
        colors: [color(0.08, 0.40, 0.78), color(0.05, 0.18, 0.42), color(0.035, 0.08, 0.21)] as CFArray,
        locations: [0, 0.50, 1])!
    context.drawLinearGradient(gradient, start: CGPoint(x: 254, y: 916), end: CGPoint(x: 746, y: 94),
                               options: [.drawsBeforeStartLocation, .drawsAfterEndLocation])
    context.restoreGState()
    context.addPath(tile)
    context.setLineWidth(7)
    context.setStrokeColor(color(0.60, 0.85, 1, 0.35))
    context.strokePath()

    let center = CGPoint(x: 512, y: 441)
    let radius: CGFloat = 273
    func rad(_ degrees: CGFloat) -> CGFloat { degrees * .pi / 180 }
    func point(_ degrees: CGFloat, _ offset: CGFloat) -> CGPoint {
        CGPoint(x: center.x + cos(rad(degrees)) * offset, y: center.y + sin(rad(degrees)) * offset)
    }
    func arc(to end: CGFloat, ink: CGColor) {
        context.beginPath()
        context.addArc(center: center, radius: radius, startAngle: rad(214), endAngle: rad(end), clockwise: true)
        context.setStrokeColor(ink)
        context.strokePath()
    }
    context.setLineCap(.round)
    context.setLineWidth(42)
    arc(to: -34, ink: color(0.48, 0.74, 0.97, 0.36))
    arc(to: 45, ink: color(0.31, 0.91, 0.99))
    context.setLineWidth(17)
    context.setStrokeColor(color(0.77, 0.92, 1, 0.83))
    for angle: CGFloat in [188, 139, 90, 41, -8] {
        context.beginPath()
        context.move(to: point(angle, 198))
        context.addLine(to: point(angle, 220))
        context.strokePath()
    }
    context.beginPath()
    context.move(to: point(145, 35))
    context.addLine(to: point(36, 218))
    context.addLine(to: point(-60, 34))
    context.closePath()
    context.setFillColor(color(0.93, 0.99, 1))
    context.fillPath()
    context.fillEllipse(in: CGRect(x: center.x - 37, y: center.y - 37, width: 74, height: 74))
    context.setFillColor(color(0.20, 0.63, 0.91))
    context.fillEllipse(in: CGRect(x: center.x - 16, y: center.y - 16, width: 32, height: 32))

    let output = CGImageDestinationCreateWithURL(url as CFURL, UTType.png.identifier as CFString, 1, nil)!
    CGImageDestinationAddImage(output, context.makeImage()!, nil)
    precondition(CGImageDestinationFinalize(output))
}

let directory = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
for size in [16, 32, 128, 256, 512] {
    for factor in [1, 2] {
        let suffix = factor == 1 ? "" : "@2x"
        render(size: size * factor, at: directory.appendingPathComponent("icon_\(size)x\(size)\(suffix).png"))
    }
}
