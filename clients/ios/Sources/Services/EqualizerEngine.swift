import AVFoundation
import Foundation
import MediaToolbox
import os
import SwiftUI

struct EqualizerPreset: Identifiable, Equatable {
    let id: String
    let label: String
    let gains: [Float]
}

private struct EQAudioPayload: Sendable {
    var enabled: Bool = false
    var bands: [Float] = [0, 0, 0, 0, 0]
    var effectMode: Int = 0
    var scratchIntensity: Float = 0.0
    var revision: UInt64 = 1
}

private struct EQBiquadCoeffs {
    var b0: Double = 1.0
    var b1: Double = 0.0
    var b2: Double = 0.0
    var a1: Double = 0.0
    var a2: Double = 0.0

    static let identity = EQBiquadCoeffs()

    static func design(bandIdx: Int, sampleRate: Double, gainDb: Double) -> EQBiquadCoeffs {
        guard abs(gainDb) >= 0.05, sampleRate >= 8000.0 else { return .identity }
        let f0 = min(EqualizerEngine.frequencies[bandIdx], sampleRate * 0.45)
        let a = pow(10.0, gainDb / 40.0)
        let w0 = 2.0 * Double.pi * f0 / sampleRate
        let cosW0 = cos(w0)
        let sinW0 = sin(w0)

        let b0, b1, b2, a0, a1, a2: Double
        switch bandIdx {
        case 0:
            let alpha = sinW0 / sqrt(2.0)
            let beta = 2.0 * sqrt(a) * alpha
            b0 = a * ((a + 1.0) - (a - 1.0) * cosW0 + beta)
            b1 = 2.0 * a * ((a - 1.0) - (a + 1.0) * cosW0)
            b2 = a * ((a + 1.0) - (a - 1.0) * cosW0 - beta)
            a0 = (a + 1.0) + (a - 1.0) * cosW0 + beta
            a1 = -2.0 * ((a - 1.0) + (a + 1.0) * cosW0)
            a2 = (a + 1.0) + (a - 1.0) * cosW0 - beta
        case 4:
            let alpha = sinW0 / sqrt(2.0)
            let beta = 2.0 * sqrt(a) * alpha
            b0 = a * ((a + 1.0) + (a - 1.0) * cosW0 + beta)
            b1 = -2.0 * a * ((a - 1.0) + (a + 1.0) * cosW0)
            b2 = a * ((a + 1.0) + (a - 1.0) * cosW0 - beta)
            a0 = (a + 1.0) - (a - 1.0) * cosW0 + beta
            a1 = 2.0 * ((a - 1.0) - (a + 1.0) * cosW0)
            a2 = (a + 1.0) - (a - 1.0) * cosW0 - beta
        default:
            let alpha = sinW0 / 2.0
            b0 = 1.0 + alpha * a
            b1 = -2.0 * cosW0
            b2 = 1.0 - alpha * a
            a0 = 1.0 + alpha / a
            a1 = -2.0 * cosW0
            a2 = 1.0 - alpha / a
        }

        guard abs(a0) > 1e-12 else { return .identity }
        let inv = 1.0 / a0
        return EQBiquadCoeffs(b0: b0 * inv, b1: b1 * inv, b2: b2 * inv, a1: a1 * inv, a2: a2 * inv)
    }
}

private final class EQTapContext {
    let lock: OSAllocatedUnfairLock<EQAudioPayload>
    var sampleRate: Double = 44100.0
    var channels: Int = 2
    var isFloat32: Bool = false
    var isNonInterleaved: Bool = true
    var seenRev: UInt64 = 0
    var active: Bool = false
    var eqActive: Bool = false
    var effectMode: Int = 0
    var scratchIntensity: Double = 0.0
    var preamp: Double = 1.0
    var coeffs: [EQBiquadCoeffs] = Array(repeating: .identity, count: 5)
    var z1: [[Double]] = Array(repeating: Array(repeating: 0.0, count: 5), count: 2)
    var z2: [[Double]] = Array(repeating: Array(repeating: 0.0, count: 5), count: 2)

    // Preallocated DJ DSP state (never allocated on real-time audio callback thread)
    var delayBufL: [Double] = []
    var delayBufR: [Double] = []
    var delayWriteIdx: Int = 0
    var delayLenL: Int = 3400
    var delayLenR: Int = 4600
    var revLpL: Double = 0.0
    var revLpR: Double = 0.0
    var lofiHpState: [Double] = [0.0, 0.0]
    var lofiPrevX: [Double] = [0.0, 0.0]
    var lofiLpState: [Double] = [0.0, 0.0]
    var lfoPhase: Double = 0.0
    var subBassState: [Double] = [0.0, 0.0]
    var sparklePrevX: [Double] = [0.0, 0.0]
    var scratchLpState: [Double] = [0.0, 0.0]
    var noiseSeed: UInt32 = 0x1357_9BDF

    init(lock: OSAllocatedUnfairLock<EQAudioPayload>) {
        self.lock = lock
    }

    func prepare(format: AudioStreamBasicDescription) {
        sampleRate = max(8000.0, format.mSampleRate)
        channels = max(1, Int(format.mChannelsPerFrame))
        let flags = format.mFormatFlags
        isFloat32 = (flags & kAudioFormatFlagIsFloat) != 0 && format.mBitsPerChannel == 32
        isNonInterleaved = (flags & kAudioFormatFlagIsNonInterleaved) != 0
        z1 = Array(repeating: Array(repeating: 0.0, count: 5), count: channels)
        z2 = Array(repeating: Array(repeating: 0.0, count: 5), count: channels)
        let maxDelay = max(4096, Int(sampleRate * 0.14))
        delayBufL = Array(repeating: 0.0, count: maxDelay)
        delayBufR = Array(repeating: 0.0, count: maxDelay)
        delayLenL = max(1024, min(maxDelay - 1, Int(sampleRate * 0.078)))
        delayLenR = max(1200, min(maxDelay - 1, Int(sampleRate * 0.104)))
        delayWriteIdx = 0
        lofiHpState = Array(repeating: 0.0, count: channels)
        lofiPrevX = Array(repeating: 0.0, count: channels)
        lofiLpState = Array(repeating: 0.0, count: channels)
        subBassState = Array(repeating: 0.0, count: channels)
        sparklePrevX = Array(repeating: 0.0, count: channels)
        scratchLpState = Array(repeating: 0.0, count: channels)
        seenRev = 0
        syncIfNeeded()
    }

    func clearStates() {
        for c in 0..<z1.count {
            for b in 0..<5 {
                z1[c][b] = 0.0
                z2[c][b] = 0.0
            }
        }
        for i in 0..<delayBufL.count { delayBufL[i] = 0.0 }
        for i in 0..<delayBufR.count { delayBufR[i] = 0.0 }
        revLpL = 0.0
        revLpR = 0.0
        for c in 0..<lofiHpState.count {
            lofiHpState[c] = 0.0
            lofiPrevX[c] = 0.0
            lofiLpState[c] = 0.0
            subBassState[c] = 0.0
            sparklePrevX[c] = 0.0
            scratchLpState[c] = 0.0
        }
    }

    func syncIfNeeded() {
        let snap = lock.withLock { $0 }
        guard snap.revision != seenRev else { return }
        seenRev = snap.revision
        var anyNonZero = false
        var maxBoost = 0.0
        for b in 0..<5 {
            let db = Double(snap.bands[b])
            if abs(db) >= 0.05 { anyNonZero = true }
            if db > maxBoost { maxBoost = db }
            coeffs[b] = EQBiquadCoeffs.design(bandIdx: b, sampleRate: sampleRate, gainDb: db)
        }
        eqActive = snap.enabled && anyNonZero
        effectMode = snap.effectMode
        scratchIntensity = Double(snap.scratchIntensity)
        active = eqActive || effectMode != 0 || scratchIntensity > 0.05
        let excessBoost = max(0.0, maxBoost - 1.0)
        preamp = excessBoost <= 0.05 ? 1.0 : pow(10.0, (-0.35 * excessBoost) / 20.0)
        if !active {
            clearStates()
        }
    }

    @inline(__always)
    private func nextVinylNoise() -> Double {
        noiseSeed = noiseSeed &* 1_664_525 &+ 1_013_904_223
        let raw = Double(noiseSeed & 0xFFFF) / 65535.0
        // Subtle crackle spikes + whisper hiss
        return (noiseSeed & 0x3FF) == 0 ? (raw - 0.5) * 0.09 : (raw - 0.5) * 0.004
    }

    @inline(__always)
    func processSample(ch: Int, raw: Float, lfoAngle: Double) -> Float {
        var x = Double(raw) * preamp
        if eqActive {
            for b in 0..<5 {
                let c = coeffs[b]
                let y = c.b0 * x + z1[ch][b]
                z1[ch][b] = c.b1 * x - c.a1 * y + z2[ch][b]
                z2[ch][b] = c.b2 * x - c.a2 * y
                x = y
            }
        }

        let safeCh = min(ch, lofiHpState.count - 1)
        switch effectMode {
        case 1: // Slowed + Reverb: warm stereo cross-feedback room tail
            if !delayBufL.isEmpty {
                let cap = delayBufL.count
                if ch == 0 {
                    let rd = (delayWriteIdx - delayLenL + cap) % cap
                    let wet = delayBufL[rd]
                    revLpL = revLpL * 0.65 + (x + wet * 0.42) * 0.35
                    delayBufL[delayWriteIdx] = revLpL
                    x = x * 0.82 + wet * 0.34
                } else {
                    let rd = (delayWriteIdx - delayLenR + cap) % cap
                    let wet = delayBufR[rd]
                    revLpR = revLpR * 0.65 + (x + wet * 0.42) * 0.35
                    delayBufR[delayWriteIdx] = revLpR
                    x = x * 0.82 + wet * 0.34
                }
            }
        case 2: // Nightcore: crisp upper presence sparkle
            let hp = x - sparklePrevX[safeCh]
            sparklePrevX[safeCh] = x
            x = x * 0.96 + hp * 0.22
        case 3: // Lo-Fi Vinyl: warm band-pass + vinyl crackle
            let hp = 0.975 * (lofiHpState[safeCh] + x - lofiPrevX[safeCh])
            lofiPrevX[safeCh] = x
            lofiHpState[safeCh] = hp
            lofiLpState[safeCh] += 0.32 * (hp - lofiLpState[safeCh])
            x = lofiLpState[safeCh] * 1.08 + nextVinylNoise()
        case 4: // 8D Bass: 0.18 Hz stereo pan sweep + sub-bass shelf
            subBassState[safeCh] += 0.03 * (x - subBassState[safeCh])
            let boosted = x * 0.84 + subBassState[safeCh] * 0.52
            let panSin = sin(lfoAngle)
            let gain = ch == 0 ? (0.72 + 0.28 * panSin) : (0.72 - 0.28 * panSin)
            x = boosted * gain
        default:
            break
        }

        if scratchIntensity > 0.05 {
            let cutoff = max(0.08, 0.55 - 0.42 * min(1.0, scratchIntensity))
            scratchLpState[safeCh] += cutoff * (x - scratchLpState[safeCh])
            x = scratchLpState[safeCh] * 1.04 + nextVinylNoise() * min(1.0, scratchIntensity) * 1.8
        }

        guard x.isFinite else { return 0.0 }
        let ax = abs(x)
        if ax <= 0.975 {
            return Float(x)
        }
        let limited = 0.975 + 0.025 * tanh((ax - 0.975) / 0.025)
        return Float(x < 0 ? -limited : limited)
    }

    func processBufferList(_ bufferList: UnsafeMutablePointer<AudioBufferList>, frameCount: Int) {
        syncIfNeeded()
        guard active, isFloat32, frameCount > 0 else { return }

        let phaseStep = (2.0 * Double.pi * 0.18) / max(8000.0, sampleRate)
        let cap = delayBufL.count
        let startDelayIdx = delayWriteIdx
        let startLfo = lfoPhase

        let abl = UnsafeMutableAudioBufferListPointer(bufferList)
        if isNonInterleaved {
            let count = min(abl.count, z1.count)
            for ch in 0..<count {
                guard let mData = abl[ch].mData else { continue }
                let samples = mData.assumingMemoryBound(to: Float.self)
                let n = min(frameCount, Int(abl[ch].mDataByteSize) / MemoryLayout<Float>.size)
                if ch == 0 {
                    for i in 0..<n {
                        if cap > 0 { delayWriteIdx = (startDelayIdx + i) % cap }
                        samples[i] = processSample(ch: ch, raw: samples[i], lfoAngle: startLfo + Double(i) * phaseStep)
                    }
                } else {
                    for i in 0..<n {
                        if cap > 0 { delayWriteIdx = (startDelayIdx + i) % cap }
                        samples[i] = processSample(ch: ch, raw: samples[i], lfoAngle: startLfo + Double(i) * phaseStep)
                    }
                }
            }
        } else if let first = abl.first, let mData = first.mData {
            let samples = mData.assumingMemoryBound(to: Float.self)
            let chCount = max(1, min(channels, z1.count))
            let totalSamples = min(frameCount * chCount, Int(first.mDataByteSize) / MemoryLayout<Float>.size)
            var ch = 0
            var frameIdx = 0
            for i in 0..<totalSamples {
                if cap > 0 { delayWriteIdx = (startDelayIdx + frameIdx) % cap }
                samples[i] = processSample(ch: ch, raw: samples[i], lfoAngle: startLfo + Double(frameIdx) * phaseStep)
                ch += 1
                if ch >= chCount {
                    ch = 0
                    frameIdx += 1
                }
            }
        }

        if cap > 0 {
            delayWriteIdx = (startDelayIdx + frameCount) % cap
        }
        lfoPhase = (startLfo + Double(frameCount) * phaseStep).truncatingRemainder(dividingBy: 2.0 * Double.pi)
    }
}

private let eqTapInit: MTAudioProcessingTapInitCallback = { _, clientInfo, tapStorageOut in
    tapStorageOut.pointee = clientInfo
}

private let eqTapFinalize: MTAudioProcessingTapFinalizeCallback = { tap in
    let storage = MTAudioProcessingTapGetStorage(tap)
    Unmanaged<EQTapContext>.fromOpaque(storage).release()
}

private let eqTapPrepare: MTAudioProcessingTapPrepareCallback = { tap, _, processingFormat in
    let storage = MTAudioProcessingTapGetStorage(tap)
    let ctx = Unmanaged<EQTapContext>.fromOpaque(storage).takeUnretainedValue()
    ctx.prepare(format: processingFormat.pointee)
}

private let eqTapUnprepare: MTAudioProcessingTapUnprepareCallback = { tap in
    let storage = MTAudioProcessingTapGetStorage(tap)
    let ctx = Unmanaged<EQTapContext>.fromOpaque(storage).takeUnretainedValue()
    ctx.clearStates()
}

private let eqTapProcess: MTAudioProcessingTapProcessCallback = { tap, numberFrames, _, bufferListInOut, numberFramesOut, flagsOut in
    let status = MTAudioProcessingTapGetSourceAudio(tap, numberFrames, bufferListInOut, flagsOut, nil, numberFramesOut)
    guard status == noErr else { return }
    let storage = MTAudioProcessingTapGetStorage(tap)
    let ctx = Unmanaged<EQTapContext>.fromOpaque(storage).takeUnretainedValue()
    ctx.processBufferList(bufferListInOut, frameCount: Int(numberFramesOut.pointee))
}

@MainActor
final class EqualizerEngine: ObservableObject {
    static let shared = EqualizerEngine()

    static let bandCount = 5
    static let minDb: Float = -12.0
    static let maxDb: Float = 12.0
    static let frequencies: [Double] = [60.0, 230.0, 910.0, 3600.0, 14000.0]
    static let labels: [String] = ["60 Гц", "230 Гц", "910 Гц", "3.6 кГц", "14 кГц"]

    static let presets: [EqualizerPreset] = [
        EqualizerPreset(id: "flat", label: "Ровный", gains: [0, 0, 0, 0, 0]),
        EqualizerPreset(id: "hifi", label: "Hi-Fi / Воздух", gains: [2.5, 1.0, 0.0, 1.5, 3.0]),
        EqualizerPreset(id: "bass", label: "Бас-буст", gains: [6, 4, 0, 1, 2]),
        EqualizerPreset(id: "rock", label: "Рок", gains: [4, 2, -1, 3, 4]),
        EqualizerPreset(id: "pop", label: "Поп", gains: [-1, 2, 4, 2, -1]),
        EqualizerPreset(id: "electronic", label: "Электроника", gains: [5, 3, 0, 2, 5]),
        EqualizerPreset(id: "vocal", label: "Вокал", gains: [-2, 0, 4, 4, 1]),
        EqualizerPreset(id: "night", label: "Ночной", gains: [2, 1, -1, -2, -3]),
    ]

    private static let enabledKey = "hm.eq.enabled"
    private static let presetKey = "hm.eq.preset"
    private static let bandsKey = "hm.eq.bands"

    @Published private(set) var enabled: Bool
    @Published private(set) var presetId: String
    @Published private(set) var bands: [Float]
    @Published private(set) var djEffect: DJEffectMode = .normal
    private var scratchIntensity: Float = 0.0

    private let audioLock: OSAllocatedUnfairLock<EQAudioPayload>
    private var lastProcessingActive: Bool = false
    var onProcessingModeChanged: ((Bool) -> Void)?
    var onDJEffectChanged: ((DJEffectMode) -> Void)?

    var isProcessingActive: Bool {
        (enabled && bands.contains(where: { abs($0) >= 0.05 })) || djEffect != .normal
    }

    init() {
        let ud = UserDefaults.standard
        let en = ud.bool(forKey: Self.enabledKey)
        let pr = ud.string(forKey: Self.presetKey) ?? "flat"
        let saved = (ud.array(forKey: Self.bandsKey) as? [NSNumber])?.map {
            max(Self.minDb, min(Self.maxDb, $0.floatValue))
        }
        let b = (saved?.count == Self.bandCount ? saved! : [0, 0, 0, 0, 0])
        self.enabled = en
        self.presetId = pr
        self.bands = b
        self.lastProcessingActive = en && b.contains(where: { abs($0) >= 0.05 })
        self.audioLock = OSAllocatedUnfairLock(
            initialState: EQAudioPayload(enabled: en, bands: b, effectMode: 0, scratchIntensity: 0, revision: 1)
        )
    }

    var currentPresetLabel: String {
        if presetId == "custom" { return "Свой" }
        return Self.presets.first(where: { $0.id == presetId })?.label ?? "Свой"
    }

    private func persistAndNotify() {
        let en = enabled
        let b = bands
        let pr = presetId
        let eff = djEffect.dspIndex
        let scr = scratchIntensity
        audioLock.withLock { state in
            state.enabled = en
            state.bands = b
            state.effectMode = eff
            state.scratchIntensity = scr
            state.revision &+= 1
        }
        let ud = UserDefaults.standard
        ud.set(en, forKey: Self.enabledKey)
        ud.set(pr, forKey: Self.presetKey)
        ud.set(b, forKey: Self.bandsKey)
        let nowActive = isProcessingActive
        if nowActive != lastProcessingActive {
            lastProcessingActive = nowActive
            onProcessingModeChanged?(nowActive)
        }
    }

    func setDJEffect(_ mode: DJEffectMode) {
        djEffect = mode
        persistAndNotify()
        onDJEffectChanged?(mode)
    }

    func setScratchIntensity(_ value: Float) {
        let clamped = max(0, min(1.0, value))
        if abs(clamped - scratchIntensity) < 0.02 && (clamped > 0 || scratchIntensity == 0) {
            return
        }
        scratchIntensity = clamped
        persistAndNotify()
    }

    func setEnabled(_ value: Bool) {
        enabled = value
        persistAndNotify()
    }

    func setBand(_ index: Int, gainDb: Float) {
        guard index >= 0 && index < Self.bandCount else { return }
        let clamped = max(Self.minDb, min(Self.maxDb, gainDb))
        let snapped = (clamped * 2.0).rounded() / 2.0
        bands[index] = snapped
        enabled = true
        presetId = "custom"
        persistAndNotify()
    }

    func applyPreset(_ id: String) {
        guard let preset = Self.presets.first(where: { $0.id == id }) else { return }
        bands = preset.gains
        presetId = preset.id
        enabled = true
        persistAndNotify()
    }

    func reset() {
        bands = [0, 0, 0, 0, 0]
        presetId = "flat"
        persistAndNotify()
    }

    func frequencyResponseDb(at freqHz: Double, sampleRate: Double = 44100.0) -> Float {
        let activeBands = enabled ? bands : [0, 0, 0, 0, 0]
        let w = 2.0 * Double.pi * freqHz / sampleRate
        let cos1 = cos(w)
        let sin1 = sin(w)
        let cos2 = cos(2.0 * w)
        let sin2 = sin(2.0 * w)
        var magSq = 1.0
        for i in 0..<Self.bandCount {
            let c = EQBiquadCoeffs.design(bandIdx: i, sampleRate: sampleRate, gainDb: Double(activeBands[i]))
            let nr = c.b0 + c.b1 * cos1 + c.b2 * cos2
            let ni = -c.b1 * sin1 - c.b2 * sin2
            let dr = 1.0 + c.a1 * cos1 + c.a2 * cos2
            let di = -c.a1 * sin1 - c.a2 * sin2
            let num = nr * nr + ni * ni
            let den = max(1e-18, dr * dr + di * di)
            magSq *= num / den
        }
        return Float(max(Double(Self.minDb), min(Double(Self.maxDb), 10.0 * log10(max(1e-12, magSq)))))
    }

    /// Asynchronously attaches a real-time MTAudioProcessingTap to the AVPlayerItem's audio tracks.
    func attachAudioTap(to item: AVPlayerItem, asset: AVURLAsset) {
        guard isProcessingActive else {
            item.audioMix = nil
            return
        }
        let lock = self.audioLock
        Task { [weak item, weak self] in
            guard let tracks = try? await asset.loadTracks(withMediaType: .audio), !tracks.isEmpty else {
                return
            }
            var paramsList: [AVMutableAudioMixInputParameters] = []
            for track in tracks {
                let ctx = EQTapContext(lock: lock)
                let retained = Unmanaged.passRetained(ctx).toOpaque()
                var callbacks = MTAudioProcessingTapCallbacks(
                    version: kMTAudioProcessingTapCallbacksVersion_0,
                    clientInfo: retained,
                    init: eqTapInit,
                    finalize: eqTapFinalize,
                    prepare: eqTapPrepare,
                    unprepare: eqTapUnprepare,
                    process: eqTapProcess
                )
                var tap: Unmanaged<MTAudioProcessingTap>?
                let status = MTAudioProcessingTapCreate(
                    kCFAllocatorDefault,
                    &callbacks,
                    kMTAudioProcessingTapCreationFlag_PostEffects,
                    &tap
                )
                if status == noErr, let createdTap = tap?.takeRetainedValue() {
                    let params = AVMutableAudioMixInputParameters(track: track)
                    params.audioTapProcessor = createdTap
                    paramsList.append(params)
                } else {
                    Unmanaged<EQTapContext>.fromOpaque(retained).release()
                }
            }
            guard !paramsList.isEmpty else { return }
            let mix = AVMutableAudioMix()
            mix.inputParameters = paramsList
            await MainActor.run {
                guard let self, let item, item.status != .failed, self.isProcessingActive else { return }
                item.audioMix = mix
            }
        }
    }
}
