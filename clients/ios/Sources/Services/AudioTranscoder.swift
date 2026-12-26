import AVFoundation
import CoreMedia
import Foundation

enum OfflineQualityMode: String, CaseIterable, Identifiable, Sendable {
    case original = "original"
    case high256 = "aac256"
    case compact192 = "aac192"

    var id: String { rawValue }

    var title: String {
        switch self {
        case .high256: return "256k AAC • Как Spotify"
        case .compact192: return "192k AAC • Экономия ~40%"
        case .original: return "Оригинал 320k • Hi-Fi"
        }
    }

    var shortHint: String {
        switch self {
        case .high256: return "Прозрачное звучание Spotify-уровня, экономит ~20% места"
        case .compact192: return "Отличный баланс качества и максимальной экономии памяти"
        case .original: return "Без пересжатия и потери качества — максимальная детализация"
        }
    }

    var targetBitRate: Int {
        switch self {
        case .high256: return 256_000
        case .compact192: return 192_000
        case .original: return 0
        }
    }
}

enum AudioTranscoder {
    /// Hardware-accelerated CoreAudio AAC transcoding.
    /// Returns `true` only if `destM4AURL` was atomically written, saved >=5% space, and replaced `sourceURL`.
    nonisolated static func transcodeToAACIfBeneficial(
        sourceURL: URL,
        destM4AURL: URL,
        targetBitRate: Int
    ) async -> Bool {
        guard targetBitRate > 0 else { return false }
        guard FileManager.default.fileExists(atPath: sourceURL.path) else { return false }

        let tempOutURL = destM4AURL
            .deletingPathExtension()
            .appendingPathExtension("transcode_\(UUID().uuidString.prefix(8)).m4a")
        defer { try? FileManager.default.removeItem(at: tempOutURL) }

        do {
            let asset = AVURLAsset(url: sourceURL)
            let tracks = try await asset.loadTracks(withMediaType: .audio)
            guard let audioTrack = tracks.first else { return false }

            let estimatedRate = (try? await audioTrack.load(.estimatedDataRate)) ?? 0
            let srcExt = sourceURL.pathExtension.lowercased()

            // Anti-upcode & anti-double-lossy guards
            if estimatedRate > 0 {
                if Int(estimatedRate) <= Int(Double(targetBitRate) * 0.88) {
                    return false
                }
                if srcExt == "m4a" && Int(estimatedRate) <= Int(Double(targetBitRate) * 1.15) {
                    return false
                }
            } else if srcExt == "m4a" && targetBitRate >= 256_000 {
                return false
            }

            var sampleRate: Double = 44_100
            var channelCount: Int = 2
            if let descs = try? await audioTrack.load(.formatDescriptions),
               let first = descs.first,
               let asbd = CMAudioFormatDescriptionGetStreamBasicDescription(first)?.pointee {
                if asbd.mSampleRate >= 22_050 && asbd.mSampleRate <= 48_000 {
                    sampleRate = asbd.mSampleRate
                }
                if asbd.mChannelsPerFrame >= 1 && asbd.mChannelsPerFrame <= 2 {
                    channelCount = Int(asbd.mChannelsPerFrame)
                }
            }

            let reader = try AVAssetReader(asset: asset)
            let readerSettings: [String: Any] = [
                AVFormatIDKey: kAudioFormatLinearPCM,
                AVLinearPCMBitDepthKey: 32,
                AVLinearPCMIsBigEndianKey: false,
                AVLinearPCMIsFloatKey: true,
                AVLinearPCMIsNonInterleaved: false,
            ]
            let readerOutput = AVAssetReaderTrackOutput(track: audioTrack, outputSettings: readerSettings)
            readerOutput.alwaysCopiesSampleData = false
            guard reader.canAdd(readerOutput) else { return false }
            reader.add(readerOutput)

            let writer = try AVAssetWriter(outputURL: tempOutURL, fileType: .m4a)
            let writerSettings: [String: Any] = [
                AVFormatIDKey: kAudioFormatMPEG4AAC,
                AVEncoderBitRateKey: targetBitRate,
                AVEncoderAudioQualityKey: AVAudioQuality.max.rawValue,
                AVSampleRateKey: sampleRate,
                AVNumberOfChannelsKey: channelCount,
            ]
            let writerInput = AVAssetWriterInput(mediaType: .audio, outputSettings: writerSettings)
            writerInput.expectsMediaDataInRealTime = false
            guard writer.canAdd(writerInput) else { return false }
            writer.add(writerInput)

            guard reader.startReading(), writer.startWriting() else {
                reader.cancelReading()
                return false
            }
            writer.startSession(atSourceTime: .zero)

            let ok = await pumpSamples(reader: reader, readerOutput: readerOutput, writer: writer, writerInput: writerInput)
            guard ok else { return false }

            let origSize = (try? FileManager.default.attributesOfItem(atPath: sourceURL.path)[.size] as? NSNumber)?.int64Value ?? 0
            let newSize = (try? FileManager.default.attributesOfItem(atPath: tempOutURL.path)[.size] as? NSNumber)?.int64Value ?? 0
            guard newSize > 8192, origSize == 0 || newSize < Int64(Double(origSize) * 0.95) else {
                return false
            }

            var backupOld: URL?
            if FileManager.default.fileExists(atPath: destM4AURL.path) {
                let bak = destM4AURL.deletingPathExtension().appendingPathExtension("bak_\(UUID().uuidString.prefix(6)).m4a")
                try FileManager.default.moveItem(at: destM4AURL, to: bak)
                backupOld = bak
            }
            do {
                try FileManager.default.moveItem(at: tempOutURL, to: destM4AURL)
                if let backupOld {
                    try? FileManager.default.removeItem(at: backupOld)
                }
                if sourceURL != destM4AURL {
                    try? FileManager.default.removeItem(at: sourceURL)
                }
                return true
            } catch {
                if let backupOld, !FileManager.default.fileExists(atPath: destM4AURL.path) {
                    try? FileManager.default.moveItem(at: backupOld, to: destM4AURL)
                }
                return false
            }
        } catch {
            return false
        }
    }

    nonisolated private static func pumpSamples(
        reader: AVAssetReader,
        readerOutput: AVAssetReaderTrackOutput,
        writer: AVAssetWriter,
        writerInput: AVAssetWriterInput
    ) async -> Bool {
        await withCheckedContinuation { continuation in
            let queue = DispatchQueue(label: "hm.aac.transcode", qos: .utility)
            var resumed = false

            func finish(_ ok: Bool) {
                if !resumed {
                    resumed = true
                    continuation.resume(returning: ok)
                }
            }

            writerInput.requestMediaDataWhenReady(on: queue) {
                while writerInput.isReadyForMoreMediaData {
                    if let sampleBuffer = readerOutput.copyNextSampleBuffer() {
                        if !writerInput.append(sampleBuffer) {
                            reader.cancelReading()
                            writer.cancelWriting()
                            finish(false)
                            return
                        }
                    } else {
                        writerInput.markAsFinished()
                        if reader.status == .failed || reader.status == .cancelled {
                            writer.cancelWriting()
                            finish(false)
                        } else {
                            writer.finishWriting {
                                queue.async {
                                    finish(writer.status == .completed)
                                }
                            }
                        }
                        return
                    }
                }
            }
        }
    }
}
