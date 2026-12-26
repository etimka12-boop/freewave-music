import SwiftUI
import UIKit

struct ArtworkPalette: Equatable {
    let primary: Color
    let secondary: Color
    let accent: Color

    static let fallback = ArtworkPalette(
        primary: Color(red: 1.00, green: 0.42, blue: 0.21),
        secondary: Color(red: 0.58, green: 0.35, blue: 1.00),
        accent: Color(red: 1.00, green: 0.58, blue: 0.26)
    )
}

enum ArtworkColorExtractor {
    /// Extracts a true-RGB 3-tone palette from artwork UIImage using an explicit RGBA CGContext.
    static func extract(from image: UIImage) -> ArtworkPalette {
        guard let cg = image.cgImage else { return .fallback }
        let width = 24
        let height = 24
        let bytesPerPixel = 4
        let bytesPerRow = width * bytesPerPixel
        var raw = [UInt8](repeating: 0, count: height * bytesPerRow)

        guard let ctx = CGContext(
            data: &raw,
            width: width,
            height: height,
            bitsPerComponent: 8,
            bytesPerRow: bytesPerRow,
            space: CGColorSpaceCreateDeviceRGB(),
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue | CGBitmapInfo.byteOrder32Big.rawValue
        ) else {
            return .fallback
        }

        ctx.interpolationQuality = .low
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: width, height: height))

        var buckets: [(r: Double, g: Double, b: Double, score: Double)] = []
        for y in 0..<height {
            for x in 0..<width {
                let idx = y * bytesPerRow + x * bytesPerPixel
                let r = Double(raw[idx]) / 255.0
                let g = Double(raw[idx + 1]) / 255.0
                let b = Double(raw[idx + 2]) / 255.0
                let mx = max(r, g, b)
                let mn = min(r, g, b)
                let sat = mx > 0.01 ? (mx - mn) / mx : 0
                let lum = 0.299 * r + 0.587 * g + 0.114 * b
                if lum > 0.09 && lum < 0.92 {
                    let score = sat * 2.6 + (0.56 - abs(lum - 0.48))
                    buckets.append((r, g, b, score))
                }
            }
        }

        guard !buckets.isEmpty else { return .fallback }
        let sorted = buckets.sorted { $0.score > $1.score }
        let p = sorted[0]
        let s = sorted[min(sorted.count - 1, max(1, sorted.count / 4))]
        let a = sorted[min(sorted.count - 1, max(2, sorted.count / 2))]

        func boosted(_ c: (r: Double, g: Double, b: Double, score: Double), minBright: Double) -> Color {
            let scale = max(1.0, minBright / max(0.08, max(c.r, c.g, c.b)))
            return Color(
                red: min(1.0, c.r * scale),
                green: min(1.0, c.g * scale),
                blue: min(1.0, c.b * scale)
            )
        }

        return ArtworkPalette(
            primary: boosted(p, minBright: 0.72),
            secondary: boosted(s, minBright: 0.58),
            accent: boosted(a, minBright: 0.80)
        )
    }
}
