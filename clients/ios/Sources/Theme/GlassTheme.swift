import QuartzCore
import SwiftUI
import UIKit

enum HMColors {
    static let bgBase = Color(red: 0.039, green: 0.043, blue: 0.063)
    static let bgElevated = Color(red: 0.082, green: 0.086, blue: 0.118)
    // Distinct bespoke Solar Coral + Electric Ultraviolet identity
    static let brandCoral = Color(red: 1.00, green: 0.42, blue: 0.21)
    static let brandViolet = Color(red: 0.58, green: 0.35, blue: 1.00)
    static let brandMint = Color(red: 0.24, green: 0.94, blue: 0.76)
    static let heartRed = Color(red: 1.00, green: 0.24, blue: 0.42)
    static let applePink = brandCoral
    static let glassStroke = Color.white.opacity(0.14)
    static let textSecondary = Color.white.opacity(0.66)

    static let brandGradient = LinearGradient(
        colors: [brandCoral, brandViolet],
        startPoint: .topLeading,
        endPoint: .bottomTrailing
    )
}

func waveAccentColor(_ accent: String) -> Color {
    switch accent {
    case "crimson": return HMColors.brandCoral
    case "orange":  return Color(red: 1.00, green: 0.58, blue: 0.16)
    case "teal":    return HMColors.brandMint
    case "indigo":  return Color(red: 0.45, green: 0.38, blue: 1.00)
    case "violet":  return HMColors.brandViolet
    default:        return HMColors.brandCoral
    }
}

func waveSecondaryColor(_ accent: String) -> Color {
    switch accent {
    case "crimson": return HMColors.brandViolet
    case "orange":  return Color(red: 0.96, green: 0.22, blue: 0.44)
    case "teal":    return Color(red: 0.18, green: 0.54, blue: 0.98)
    case "indigo":  return Color(red: 0.18, green: 0.22, blue: 0.72)
    case "violet":  return HMColors.brandCoral
    default:        return HMColors.brandViolet
    }
}

func waveModeSymbol(_ modeId: String) -> String {
    switch modeId {
    case "balance":       return "sparkles"
    case "balance:drive": return "bolt.fill"
    case "balance:chill": return "leaf.fill"
    case "balance:deep":  return "moon.stars.fill"
    case "discovery":     return "safari.fill"
    default:              return "waveform"
    }
}

/// Animated dark liquid-glass aurora background driven by artwork or wave accent colors.
struct AuroraMeshBackground: View, Equatable {
    let palette: ArtworkPalette
    var intensity: Double = 0.55

    var body: some View {
        HMColors.bgBase
            .ignoresSafeArea()
            .overlay {
                GeometryReader { geo in
                    ZStack {
                        Circle()
                            .fill(
                                RadialGradient(
                                    colors: [palette.primary.opacity(intensity * 0.72), palette.primary.opacity(intensity * 0.22), .clear],
                                    center: .center,
                                    startRadius: 10,
                                    endRadius: geo.size.width * 0.72
                                )
                            )
                            .frame(width: geo.size.width * 1.44, height: geo.size.width * 1.44)
                            .position(x: geo.size.width * 0.22, y: geo.size.height * 0.16)

                        Circle()
                            .fill(
                                RadialGradient(
                                    colors: [palette.secondary.opacity(intensity * 0.65), palette.secondary.opacity(intensity * 0.18), .clear],
                                    center: .center,
                                    startRadius: 10,
                                    endRadius: geo.size.width * 0.68
                                )
                            )
                            .frame(width: geo.size.width * 1.36, height: geo.size.width * 1.36)
                            .position(x: geo.size.width * 0.85, y: geo.size.height * 0.52)

                        Circle()
                            .fill(
                                RadialGradient(
                                    colors: [palette.accent.opacity(intensity * 0.42), palette.accent.opacity(intensity * 0.10), .clear],
                                    center: .center,
                                    startRadius: 8,
                                    endRadius: geo.size.width * 0.55
                                )
                            )
                            .frame(width: geo.size.width * 1.1, height: geo.size.width * 1.1)
                            .position(x: geo.size.width * 0.35, y: geo.size.height * 0.86)
                    }
                    .frame(width: geo.size.width, height: geo.size.height)
                    .drawingGroup(opaque: true)
                    .allowsHitTesting(false)
                }
                .ignoresSafeArea()
            }
            .clipped()
            .ignoresSafeArea()
    }
}

/// GPU CoreAnimation 120 Hz continuous rotation (zero SwiftUI per-frame layout work) + manual DJ angle support.
struct ContinuousSpinView<Content: View>: View {
    let isSpinning: Bool
    let degreesPerSecond: Double
    let contentKey: String
    var manualAngleRadians: Double = 0
    var isManualDragging: Bool = false
    @ViewBuilder let content: () -> Content

    var body: some View {
        _CoreAnimationSpinBridge(
            isSpinning: isSpinning,
            degreesPerSecond: degreesPerSecond,
            contentKey: contentKey,
            manualAngleRadians: manualAngleRadians,
            isManualDragging: isManualDragging,
            content: content()
        )
    }
}

private final class _SpinHostContainer<Content: View>: UIView {
    let host: UIHostingController<Content>
    var isAnimationAdded = false
    var isPaused = false
    var currentManualMode = false
    var currentSpeed: Double = 0
    var resumeFromAngle: Double = 0
    var lastContentKey: String = ""

    init(rootView: Content) {
        self.host = UIHostingController(rootView: rootView)
        super.init(frame: .zero)
        isUserInteractionEnabled = false
        backgroundColor = .clear
        host.view.isUserInteractionEnabled = false
        host.view.backgroundColor = .clear
        addSubview(host.view)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    override func layoutSubviews() {
        super.layoutSubviews()
        if host.view.bounds.size != bounds.size || host.view.center != CGPoint(x: bounds.midX, y: bounds.midY) {
            host.view.bounds = CGRect(origin: .zero, size: bounds.size)
            host.view.center = CGPoint(x: bounds.midX, y: bounds.midY)
        }
    }

    private func currentPresentedRotation() -> Double {
        if let pres = host.view.layer.presentation(),
           let val = pres.value(forKeyPath: "transform.rotation.z") as? Double {
            return val
        }
        return resumeFromAngle
    }

    func ensureSpinAnimation(degreesPerSecond: Double) {
        let layer = host.view.layer
        let speed = max(1.0, degreesPerSecond)
        let speedChanged = abs(currentSpeed - speed) > 0.5
        if !isAnimationAdded || layer.animation(forKey: "hmSpin") == nil || speedChanged {
            let startAngle = isAnimationAdded ? currentPresentedRotation() : resumeFromAngle
            layer.removeAnimation(forKey: "hmSpin")
            let anim = CABasicAnimation(keyPath: "transform.rotation.z")
            anim.fromValue = startAngle
            anim.toValue = startAngle + Double.pi * 2.0
            anim.duration = 360.0 / speed
            anim.repeatCount = .infinity
            anim.isRemovedOnCompletion = false
            anim.preferredFrameRateRange = CAFrameRateRange(minimum: 80, maximum: 120, preferred: 120)
            layer.add(anim, forKey: "hmSpin")
            currentSpeed = speed
            isAnimationAdded = true
            isPaused = false
            layer.speed = 1.0
            layer.timeOffset = 0.0
            layer.beginTime = 0.0
        }
    }

    func setSpinState(spinning: Bool, manualDragging: Bool, manualAngle: Double, degreesPerSecond: Double) {
        let layer = host.view.layer
        if manualDragging {
            if !currentManualMode {
                resumeFromAngle = currentPresentedRotation()
                layer.removeAnimation(forKey: "hmSpin")
                isAnimationAdded = false
                isPaused = false
                layer.speed = 1.0
                layer.timeOffset = 0.0
                layer.beginTime = 0.0
                currentManualMode = true
            }
            resumeFromAngle = manualAngle
            CATransaction.begin()
            CATransaction.setDisableActions(true)
            layer.transform = CATransform3DMakeRotation(manualAngle, 0, 0, 1)
            CATransaction.commit()
            return
        }

        if currentManualMode {
            currentManualMode = false
            resumeFromAngle = manualAngle
            CATransaction.begin()
            CATransaction.setDisableActions(true)
            layer.transform = CATransform3DMakeRotation(resumeFromAngle, 0, 0, 1)
            CATransaction.commit()
        }

        ensureSpinAnimation(degreesPerSecond: degreesPerSecond)
        if spinning {
            if isPaused {
                let pausedTime = layer.timeOffset
                layer.speed = 1.0
                layer.timeOffset = 0.0
                layer.beginTime = 0.0
                let timeSincePause = layer.convertTime(CACurrentMediaTime(), from: nil) - pausedTime
                layer.beginTime = timeSincePause
                isPaused = false
            }
        } else {
            if !isPaused {
                let pausedTime = layer.convertTime(CACurrentMediaTime(), from: nil)
                layer.speed = 0.0
                layer.timeOffset = pausedTime
                isPaused = true
            }
        }
    }
}

private struct _CoreAnimationSpinBridge<Content: View>: UIViewRepresentable {
    let isSpinning: Bool
    let degreesPerSecond: Double
    let contentKey: String
    let manualAngleRadians: Double
    let isManualDragging: Bool
    let content: Content

    func makeUIView(context: Context) -> _SpinHostContainer<Content> {
        let view = _SpinHostContainer(rootView: content)
        view.lastContentKey = contentKey
        view.setSpinState(
            spinning: isSpinning,
            manualDragging: isManualDragging,
            manualAngle: manualAngleRadians,
            degreesPerSecond: degreesPerSecond
        )
        return view
    }

    func updateUIView(_ uiView: _SpinHostContainer<Content>, context: Context) {
        if uiView.lastContentKey != contentKey {
            uiView.host.rootView = content
            uiView.lastContentKey = contentKey
        }
        uiView.setSpinState(
            spinning: isSpinning,
            manualDragging: isManualDragging,
            manualAngle: manualAngleRadians,
            degreesPerSecond: degreesPerSecond
        )
    }

    func sizeThatFits(_ proposal: ProposedViewSize, uiView: _SpinHostContainer<Content>, context: Context) -> CGSize? {
        let w = proposal.width ?? 180
        let h = proposal.height ?? 180
        return CGSize(width: w, height: h)
    }
}

/// Signature multi-ring "Живая Волна" liquid glowing orb.
struct PulseWaveOrb: View {
    let accent: Color
    var secondary: Color = HMColors.brandViolet
    let isPlaying: Bool
    var size: CGFloat = 152

    @State private var pulse = false
    @State private var rotate = false
    @State private var counterRotate = false

    var body: some View {
        ZStack {
            Circle()
                .fill(
                    RadialGradient(
                        colors: [accent.opacity(0.55), secondary.opacity(0.24), .clear],
                        center: .center,
                        startRadius: size * 0.15,
                        endRadius: size * 0.72
                    )
                )
                .frame(width: size * 1.38, height: size * 1.38)
                .scaleEffect(pulse ? 1.14 : 0.90)

            Circle()
                .stroke(
                    style: StrokeStyle(lineWidth: 1.4, dash: [4, 7])
                )
                .foregroundStyle(Color.white.opacity(0.26))
                .frame(width: size * 1.06, height: size * 1.06)
                .rotationEffect(.degrees(counterRotate ? -360 : 0))

            Circle()
                .stroke(
                    AngularGradient(
                        colors: [accent, .white.opacity(0.85), secondary, accent],
                        center: .center
                    ),
                    lineWidth: 2.8
                )
                .frame(width: size * 0.92, height: size * 0.92)
                .rotationEffect(.degrees(rotate ? 360 : 0))
                .opacity(0.92)

            if isPlaying {
                Circle()
                    .stroke(accent.opacity(pulse ? 0.0 : 0.42), lineWidth: 2)
                    .frame(width: size * (pulse ? 1.24 : 0.80), height: size * (pulse ? 1.24 : 0.80))
            }

            Circle()
                .fill(
                    LinearGradient(
                        colors: [accent.opacity(0.96), secondary.opacity(0.95)],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    )
                )
                .frame(width: size * 0.76, height: size * 0.76)
                .overlay(
                    Circle()
                        .fill(
                            LinearGradient(
                                colors: [Color.white.opacity(0.32), .clear],
                                startPoint: .top,
                                endPoint: .center
                            )
                        )
                )
                .overlay(
                    Circle()
                        .stroke(Color.white.opacity(0.42), lineWidth: 1.1)
                )
                .shadow(color: accent.opacity(0.60), radius: 22, y: 8)

            Image(systemName: isPlaying ? "waveform" : "play.fill")
                .font(.system(size: size * (isPlaying ? 0.28 : 0.26), weight: .bold))
                .foregroundStyle(.white)
                .symbolEffect(.variableColor.iterative, isActive: isPlaying)
                .offset(x: isPlaying ? 0 : 3)
        }
        .onAppear {
            withAnimation(.easeInOut(duration: 2.2).repeatForever(autoreverses: true)) {
                pulse = true
            }
            withAnimation(.linear(duration: 10.0).repeatForever(autoreverses: false)) {
                rotate = true
            }
            withAnimation(.linear(duration: 18.0).repeatForever(autoreverses: false)) {
                counterRotate = true
            }
        }
    }
}

/// Grooved spinning vinyl disc with live album artwork center label + DJ scratch angle support.
struct WaveVinylOrb: View {
    let coverPath: String
    let fingerprintKey: String
    let accent: Color
    var secondary: Color = HMColors.brandViolet
    var accentKey: String = ""
    let isPlaying: Bool
    var isLoading: Bool = false
    var isVisible: Bool = true
    var size: CGFloat = 162
    var spinSpeed: Double = 30
    var manualAngleRadians: Double = 0
    var isManualDragging: Bool = false
    var onImageLoaded: ((UIImage) -> Void)? = nil

    var body: some View {
        ZStack {
            Circle()
                .fill(
                    RadialGradient(
                        colors: [accent.opacity(0.46), secondary.opacity(0.22), .clear],
                        center: .center,
                        startRadius: size * 0.18,
                        endRadius: size * 0.72
                    )
                )
                .frame(width: size * 1.32, height: size * 1.32)
                .scaleEffect((isPlaying || isManualDragging) ? 1.06 : 0.96)
                .animation(.easeInOut(duration: 0.45), value: isPlaying)

            // Rotating grooved vinyl + cover center label (GPU CoreAnimation 120 Hz, paused when hidden)
            ContinuousSpinView(
                isSpinning: isPlaying && isVisible,
                degreesPerSecond: spinSpeed,
                contentKey: "\(coverPath)|\(fingerprintKey)|\(accentKey)|\(Int(size))",
                manualAngleRadians: manualAngleRadians,
                isManualDragging: isManualDragging
            ) {
                ZStack {
                    Circle()
                        .fill(
                            RadialGradient(
                                colors: [
                                    Color(red: 0.13, green: 0.13, blue: 0.17),
                                    Color(red: 0.04, green: 0.04, blue: 0.06),
                                    Color(red: 0.11, green: 0.11, blue: 0.15),
                                    Color(red: 0.04, green: 0.04, blue: 0.06)
                                ],
                                center: .center,
                                startRadius: size * 0.15,
                                endRadius: size * 0.50
                            )
                        )
                        .overlay(
                            Circle()
                                .stroke(
                                    AngularGradient(
                                        colors: [
                                            accent.opacity(0.85),
                                            .white.opacity(0.45),
                                            secondary.opacity(0.80),
                                            .white.opacity(0.25),
                                            accent.opacity(0.85)
                                        ],
                                        center: .center
                                    ),
                                    lineWidth: 2.0
                                )
                        )

                    ForEach([0.62, 0.72, 0.82, 0.91], id: \.self) { ratio in
                        Circle()
                            .stroke(Color.white.opacity(0.11), lineWidth: 0.8)
                            .frame(width: size * ratio, height: size * ratio)
                    }

                    // Specular vinyl reflection highlight
                    Circle()
                        .trim(from: 0.05, to: 0.22)
                        .stroke(Color.white.opacity(0.22), style: StrokeStyle(lineWidth: 2.5, lineCap: .round))
                        .frame(width: size * 0.84, height: size * 0.84)

                    Circle()
                        .trim(from: 0.55, to: 0.72)
                        .stroke(Color.white.opacity(0.16), style: StrokeStyle(lineWidth: 2.0, lineCap: .round))
                        .frame(width: size * 0.84, height: size * 0.84)

                    // Live album artwork center label
                    TrackArtworkView(
                        pathOrName: coverPath,
                        fingerprintKey: fingerprintKey,
                        cornerRadius: size * 0.285,
                        isCircular: true,
                        maxPixelSize: 360,
                        onImageLoaded: onImageLoaded
                    )
                    .frame(width: size * 0.57, height: size * 0.57)
                    .overlay(
                        Circle().stroke(Color.white.opacity(0.45), lineWidth: 1.5)
                    )
                }
                .frame(width: size, height: size)
                .drawingGroup()
            }
            .frame(width: size, height: size)

            // Lightweight center play medallion (no backdrop blur inside animated vinyl)
            Circle()
                .fill(
                    RadialGradient(
                        colors: [accent.opacity(0.55), Color.black.opacity(0.72)],
                        center: .center,
                        startRadius: 2,
                        endRadius: 24
                    )
                )
                .frame(width: 44, height: 44)
                .overlay(
                    Circle().stroke(Color.white.opacity(0.55), lineWidth: 1.1)
                )
                .shadow(color: .black.opacity(0.45), radius: 6, y: 2)

            if isLoading {
                ProgressView()
                    .tint(.white)
                    .scaleEffect(0.85)
            } else {
                Image(systemName: isPlaying ? "waveform" : "play.fill")
                    .font(.system(size: isPlaying ? 17 : 16, weight: .bold))
                    .foregroundStyle(.white)
                    .symbolEffect(.variableColor.iterative, isActive: isPlaying && isVisible)
                    .offset(x: isPlaying ? 0 : 1.5)
            }
        }
    }
}

/// Spinning vinyl disc peeking behind rounded album sleeve in Now Playing.
struct VinylSleeveArtwork: View {
    let coverPath: String
    let fingerprintKey: String
    let isPlaying: Bool
    let palette: ArtworkPalette
    let onImageLoaded: (UIImage) -> Void

    var body: some View {
        ZStack {
            // Sliding & 120 Hz spinning grooved vinyl disc
            ContinuousSpinView(
                isSpinning: isPlaying,
                degreesPerSecond: 51.4,
                contentKey: palette.cacheKey
            ) {
                ZStack {
                    Circle()
                        .fill(
                            RadialGradient(
                                colors: [
                                    Color(red: 0.14, green: 0.14, blue: 0.17),
                                    Color(red: 0.05, green: 0.05, blue: 0.07),
                                    Color(red: 0.12, green: 0.12, blue: 0.15),
                                    Color(red: 0.04, green: 0.04, blue: 0.06)
                                ],
                                center: .center,
                                startRadius: 24,
                                endRadius: 120
                            )
                        )
                        .overlay(
                            Circle().stroke(Color.white.opacity(0.18), lineWidth: 1)
                        )

                    // Grooves + light reflection arc
                    ForEach([76.0, 96.0, 114.0], id: \.self) { r in
                        Circle()
                            .stroke(Color.white.opacity(0.08), lineWidth: 0.8)
                            .frame(width: r * 2, height: r * 2)
                    }

                    // Tinted center label + spindle dot
                    Circle()
                        .fill(
                            LinearGradient(
                                colors: [palette.primary, palette.secondary],
                                startPoint: .topLeading,
                                endPoint: .bottomTrailing
                            )
                        )
                        .frame(width: 74, height: 74)
                        .overlay(
                            Circle()
                                .fill(Color.black.opacity(0.75))
                                .frame(width: 14, height: 14)
                        )
                        .overlay(
                            Circle().stroke(Color.white.opacity(0.35), lineWidth: 1)
                        )
                }
                .frame(width: 228, height: 228)
                .drawingGroup()
            }
            .frame(width: 228, height: 228)
            .offset(x: isPlaying ? 52 : 12)
            .animation(.spring(response: 0.65, dampingFraction: 0.78), value: isPlaying)

            // Front glossy album sleeve
            TrackArtworkView(
                pathOrName: coverPath,
                fingerprintKey: fingerprintKey,
                cornerRadius: 26,
                maxPixelSize: 600,
                onImageLoaded: onImageLoaded
            )
            .frame(width: 244, height: 244)
            .background(
                RoundedRectangle(cornerRadius: 26, style: .continuous)
                    .fill(Color.black.opacity(0.5))
                    .shadow(
                        color: palette.primary.opacity(isPlaying ? 0.52 : 0.22),
                        radius: isPlaying ? 26 : 14,
                        y: 12
                    )
            )
            .offset(x: isPlaying ? -22 : 0)
            .scaleEffect(isPlaying ? 1.0 : 0.94)
            .animation(.spring(response: 0.55, dampingFraction: 0.76), value: isPlaying)
        }
        .offset(x: isPlaying ? -14 : 0)
        .frame(height: 258)
    }
}

/// Single-pass Canvas spectrum visualizer synced with playback state (zero per-bar SwiftUI diffing).
struct LiveWaveformBars: View {
    let isPlaying: Bool
    var tint: Color = .white
    var barCount: Int = 26

    private let baseHeights: [CGFloat] = [
        0.25, 0.48, 0.72, 0.40, 0.88, 0.60, 0.95, 0.50,
        0.78, 0.35, 0.90, 0.62, 0.84, 0.44, 0.70, 0.92,
        0.52, 0.76, 0.38, 0.68, 0.45, 0.28, 0.82, 0.56,
        0.74, 0.34
    ]

    var body: some View {
        TimelineView(.animation(paused: !isPlaying)) { context in
            let t = context.date.timeIntervalSinceReferenceDate
            Canvas { ctx, size in
                drawBars(ctx: &ctx, size: size, t: t)
            }
        }
        .frame(height: 30)
    }

    private func drawBars(ctx: inout GraphicsContext, size: CGSize, t: Double) {
        let count = max(1, barCount)
        let spacing: CGFloat = 4
        let totalSpacing = spacing * CGFloat(count - 1)
        let rawBarW = (size.width - totalSpacing) / CGFloat(count)
        let barW = max(2.0, min(4.0, rawBarW))
        let totalDrawW = barW * CGFloat(count) + totalSpacing
        let startX = max(0.0, (size.width - totalDrawW) * 0.5)
        let barColor = tint.opacity(isPlaying ? 0.92 : 0.38)
        for idx in 0..<count {
            let base = baseHeights[idx % baseHeights.count]
            let osc = CGFloat(abs(sin(t * 4.2 + Double(idx) * 0.48)))
            let wave: CGFloat = isPlaying ? (0.28 + 0.72 * osc * base) : (0.22 + 0.20 * base)
            let barH = max(5.0, min(size.height, 28.0 * wave))
            let x = startX + CGFloat(idx) * (barW + spacing)
            let y = (size.height - barH) * 0.5
            let rect = CGRect(x: x, y: y, width: barW, height: barH)
            ctx.fill(Path(roundedRect: rect, cornerRadius: barW * 0.5), with: .color(barColor))
        }
    }
}

struct QualityBadgePill: View {
    let text: String
    var uncensored: Bool = true

    var body: some View {
        HStack(spacing: 5) {
            Image(systemName: uncensored ? "sparkles" : "hifispeaker.fill")
                .font(.system(size: 10, weight: .semibold))
                .foregroundStyle(HMColors.brandMint)
            Text(text)
                .font(.system(size: 11, weight: .semibold, design: .rounded))
                .tracking(0.3)
                .lineLimit(1)
                .minimumScaleFactor(0.75)
        }
        .foregroundStyle(Color.white.opacity(0.92))
        .padding(.horizontal, 10)
        .padding(.vertical, 5)
        .background(.ultraThinMaterial, in: Capsule())
        .overlay(
            Capsule().stroke(Color.white.opacity(0.18), lineWidth: 0.8)
        )
    }
}

struct ToastBannerView: View {
    let message: String

    var body: some View {
        Text(message)
            .font(.system(size: 13, weight: .semibold, design: .rounded))
            .foregroundStyle(.white)
            .padding(.horizontal, 16)
            .padding(.vertical, 9)
            .background(.ultraThinMaterial, in: Capsule())
            .overlay(
                Capsule().stroke(Color.white.opacity(0.22), lineWidth: 0.9)
            )
            .shadow(color: .black.opacity(0.45), radius: 14, y: 6)
    }
}

struct GlassCardModifier: ViewModifier {
    var cornerRadius: CGFloat = 20

    func body(content: Content) -> some View {
        content
            .background(
                RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                    .fill(Color(red: 0.11, green: 0.12, blue: 0.16).opacity(0.78))
                    .overlay(
                        RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                            .fill(
                                LinearGradient(
                                    colors: [Color.white.opacity(0.06), Color.clear],
                                    startPoint: .topLeading,
                                    endPoint: .bottomTrailing
                                )
                            )
                    )
            )
            .overlay(
                RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                    .stroke(HMColors.glassStroke, lineWidth: 0.8)
            )
    }
}

extension View {
    func liquidGlass(cornerRadius: CGFloat = 20) -> some View {
        modifier(GlassCardModifier(cornerRadius: cornerRadius))
    }
}
