import SwiftUI

struct EqualizerSheet: View {
    @Environment(\.dismiss) private var dismiss
    @EnvironmentObject private var equalizer: EqualizerEngine

    var body: some View {
        NavigationStack {
            ZStack {
                HMColors.bgBase.ignoresSafeArea()

                ScrollView(showsIndicators: false) {
                    VStack(spacing: 16) {
                        // Master toggle
                        HStack {
                            VStack(alignment: .leading, spacing: 3) {
                                Text("Активный эквалайзер")
                                    .font(.system(size: 16, weight: .semibold, design: .rounded))
                                    .foregroundStyle(.white)
                                Text(equalizer.isProcessingActive ? "Пресет: \(equalizer.currentPresetLabel)" : "Выкл — прямой Bit-Perfect аппаратный тракт")
                                    .font(.system(size: 12.5))
                                    .foregroundStyle(equalizer.enabled ? HMColors.brandMint : .secondary)
                            }
                            Spacer()
                            Toggle("", isOn: Binding(
                                get: { equalizer.enabled },
                                set: { equalizer.setEnabled($0) }
                            ))
                            .labelsHidden()
                            .tint(HMColors.brandMint)
                        }
                        .padding(16)
                        .liquidGlass(cornerRadius: 20)

                        // Live frequency-response curve
                        Canvas { context, size in
                            let midY = size.height / 2
                            var zeroLine = Path()
                            zeroLine.move(to: CGPoint(x: 0, y: midY))
                            zeroLine.addLine(to: CGPoint(x: size.width, y: midY))
                            context.stroke(zeroLine, with: .color(.white.opacity(0.16)), lineWidth: 1)

                            let fMin = log(32.0)
                            let fMax = log(18000.0)
                            let samples = 64
                            var curve = Path()
                            for s in 0..<samples {
                                let t = Double(s) / Double(samples - 1)
                                let freq = exp(fMin + t * (fMax - fMin))
                                let db = equalizer.frequencyResponseDb(at: freq)
                                let x = CGFloat(t) * size.width
                                let norm = CGFloat(max(-1, min(1, db / EqualizerEngine.maxDb)))
                                let y = midY - norm * (size.height * 0.42)
                                if s == 0 {
                                    curve.move(to: CGPoint(x: x, y: y))
                                } else {
                                    curve.addLine(to: CGPoint(x: x, y: y))
                                }
                            }
                            let lineCol: Color = equalizer.enabled ? HMColors.brandMint : .white.opacity(0.35)
                            context.stroke(curve, with: .color(lineCol), style: StrokeStyle(lineWidth: 2.5, lineCap: .round, lineJoin: .round))

                            for idx in 0..<EqualizerEngine.bandCount {
                                let freq = EqualizerEngine.frequencies[idx]
                                let t = max(0, min(1, (log(freq) - fMin) / (fMax - fMin)))
                                let db = equalizer.frequencyResponseDb(at: freq)
                                let x = CGFloat(t) * size.width
                                let norm = CGFloat(max(-1, min(1, db / EqualizerEngine.maxDb)))
                                let y = midY - norm * (size.height * 0.42)
                                let dotCol: Color = (equalizer.enabled && abs(equalizer.bands[idx]) > 0.05) ? HMColors.brandCoral : lineCol
                                let rect = CGRect(x: x - 4, y: y - 4, width: 8, height: 8)
                                context.fill(Path(ellipseIn: rect), with: .color(dotCol))
                            }
                        }
                        .frame(height: 108)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 10)
                        .liquidGlass(cornerRadius: 20)

                        // Preset chips
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack(spacing: 8) {
                                ForEach(EqualizerEngine.presets) { preset in
                                    let selected = equalizer.enabled && equalizer.presetId == preset.id
                                    Button {
                                        equalizer.applyPreset(preset.id)
                                    } label: {
                                        Text(preset.label)
                                            .font(.system(size: 13, weight: selected ? .bold : .medium, design: .rounded))
                                            .foregroundStyle(.white)
                                            .padding(.horizontal, 14)
                                            .padding(.vertical, 9)
                                            .background(
                                                selected ? AnyShapeStyle(HMColors.brandCoral) : AnyShapeStyle(Color.white.opacity(0.08)),
                                                in: RoundedRectangle(cornerRadius: 12, style: .continuous)
                                            )
                                            .overlay(
                                                RoundedRectangle(cornerRadius: 12, style: .continuous)
                                                    .stroke(selected ? HMColors.brandCoral : .white.opacity(0.12), lineWidth: 1)
                                            )
                                    }
                                    .buttonStyle(.plain)
                                }
                            }
                            .padding(.horizontal, 2)
                        }

                        // 5 Band Sliders
                        VStack(spacing: 12) {
                            ForEach(0..<EqualizerEngine.bandCount, id: \.self) { idx in
                                let gain = equalizer.bands[idx]
                                let sign = gain > 0.05 ? "+" : ""
                                HStack(spacing: 10) {
                                    Text(EqualizerEngine.labels[idx])
                                        .font(.system(size: 13, weight: .semibold, design: .rounded))
                                        .foregroundStyle(.white)
                                        .frame(width: 56, alignment: .leading)

                                    Slider(
                                        value: Binding(
                                            get: { Double(equalizer.bands[idx]) },
                                            set: { equalizer.setBand(idx, gainDb: Float($0)) }
                                        ),
                                        in: Double(EqualizerEngine.minDb)...Double(EqualizerEngine.maxDb),
                                        step: 0.5
                                    )
                                    .tint(equalizer.enabled ? HMColors.brandCoral : .gray)

                                    Text(String(format: "%@%.1f дБ", sign, gain))
                                        .font(.system(size: 12, weight: .semibold, design: .monospaced))
                                        .foregroundStyle((equalizer.enabled && abs(gain) > 0.05) ? HMColors.brandMint : .secondary)
                                        .frame(width: 62, alignment: .trailing)
                                }
                            }
                        }
                        .padding(16)
                        .liquidGlass(cornerRadius: 20)

                        Text("Автоматический запас по громкости и мягкий лимитер защищают от хрипов при усилении басов.")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(.horizontal, 4)
                    }
                    .padding(18)
                }
            }
            .navigationTitle("Эквалайзер")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button("Сброс") {
                        equalizer.reset()
                    }
                    .foregroundStyle(.secondary)
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Готово") { dismiss() }
                        .foregroundStyle(HMColors.brandCoral)
                }
            }
        }
    }
}
