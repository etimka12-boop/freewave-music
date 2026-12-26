import AVFoundation
import CryptoKit
import Foundation
import MediaPlayer
import SwiftUI
import UIKit

@MainActor
final class PlaybackProgressStore: ObservableObject {
    @Published var currentTime: Double = 0
    @Published var duration: Double = 0
}

@MainActor
final class AudioPlayerManager: ObservableObject {
    let progressStore = PlaybackProgressStore()
    let equalizer = EqualizerEngine.shared

    @Published private(set) var currentTrack: Track?
    @Published private(set) var queue: [Track] = []
    @Published private(set) var currentIndex: Int = 0
    @Published private(set) var isPlaying: Bool = false
    @Published private(set) var isBuffering: Bool = false
    @Published private(set) var isStartingWave: Bool = false
    @Published private(set) var activeWaveMode: String?
    @Published private(set) var activePalette: ArtworkPalette = .fallback
    @Published private(set) var likeStateMap: [String: Bool] = [:]
    @Published var toastMessage: String?
    @Published private(set) var availableDevices: [RemoteDevice] = []
    @Published private(set) var activeRemoteDevice: RemoteDevice? = nil
    @Published private(set) var remoteVolume: Double = 0.85
    @Published private(set) var isLoadingDevices: Bool = false

    var currentTime: Double {
        get { progressStore.currentTime }
        set { progressStore.currentTime = newValue }
    }

    var duration: Double {
        get { progressStore.duration }
        set { progressStore.duration = newValue }
    }

    @Published var crossfadeSeconds: Double {
        didSet {
            UserDefaults.standard.set(crossfadeSeconds, forKey: Self.crossfadeDefaultsKey)
        }
    }

    private static let crossfadeDefaultsKey = "hm.player.crossfadeSeconds"

    private var player: AVPlayer?
    private var outgoingPlayer: AVPlayer?
    private var timeObserver: Any?
    private var endObserver: Any?
    private var failedEndObserver: Any?
    private var stalledObserver: Any?
    private var timeControlObserver: NSKeyValueObservation?
    private var itemStatusObserver: NSKeyValueObservation?
    private nonisolated(unsafe) var sessionObservers: [NSObjectProtocol] = []

    private var previewTimer: Timer?
    private var toastTask: Task<Void, Never>?
    private var crossfadeTask: Task<Void, Never>?
    private var fadePauseTask: Task<Void, Never>?
    private var retryTask: Task<Void, Never>?
    private var stallWatchdogTask: Task<Void, Never>?
    private var prebufferTask: Task<Void, Never>?
    private var connectVersion: Int = 0
    private var remoteWatchTask: Task<Void, Never>?
    private var remoteTickTask: Task<Void, Never>?
    private var volumeDebounceTask: Task<Void, Never>?
    private var lastRemoteBasePos: Double = 0
    private var lastRemoteUpdatedAt: Date = Date()

    private lazy var prebufDir: URL = {
        let base = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first
            ?? FileManager.default.temporaryDirectory
        let dir = base.appendingPathComponent("hm_prebuf", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }()

    private let prebufSession: URLSession = {
        let cfg = URLSessionConfiguration.default
        cfg.timeoutIntervalForRequest = 35
        cfg.timeoutIntervalForResource = 90
        cfg.httpMaximumConnectionsPerHost = 4
        return URLSession(configuration: cfg)
    }()

    private var retryCountForCurrent: Int = 0
    private var isRefillingWave = false
    private var isPausedByFade = false
    private var wasPlayingBeforeInterruption = false
    private var crossfadeTriggeredForCurrent = false
    private var lastNowPlayingDurationSynced: Double = 0

    private var currentAsset: AVURLAsset?
    private weak var apiClient: APIClient?
    private weak var offlineManager: OfflineManager?

    init() {
        if UserDefaults.standard.object(forKey: Self.crossfadeDefaultsKey) != nil {
            self.crossfadeSeconds = UserDefaults.standard.double(forKey: Self.crossfadeDefaultsKey)
        } else {
            self.crossfadeSeconds = 4.0
        }
        configureAudioSession()
        configureSessionObservers()
        configureRemoteCommands()
        equalizer.onProcessingModeChanged = { [weak self] active in
            guard let self, let item = self.player?.currentItem else { return }
            if active {
                if item.audioMix == nil, let asset = self.currentAsset {
                    self.equalizer.attachAudioTap(to: item, asset: asset)
                }
            } else {
                item.audioMix = nil
            }
        }
        equalizer.onDJEffectChanged = { [weak self] mode in
            self?.applyDJMode(mode)
        }
    }

    private var lastScratchSeekAt: Date = .distantPast
    private var scratchRateOverride: Float?
    private var cumulativeScratchHapticAngle: Double = 0

    private func applyEffectivePlaybackRate() {
        guard let pl = player else { return }
        if isPlaying {
            let target = scratchRateOverride ?? equalizer.djEffect.rate
            if abs(pl.rate - target) > 0.01 {
                pl.rate = target
            }
        }
    }

    private func applyDJMode(_ mode: DJEffectMode) {
        if let item = player?.currentItem {
            item.audioTimePitchAlgorithm = (mode == .slowedReverb || mode == .nightcore) ? .varispeed : .timeDomain
        }
        if isPlaying {
            applyEffectivePlaybackRate()
            updateNowPlayingInfo()
        }
    }

    func handleVinylScratch(deltaAngle: Double, angularVelocity: Double) {
        guard currentTrack != nil else { return }
        cumulativeScratchHapticAngle += abs(deltaAngle)
        if cumulativeScratchHapticAngle >= 0.45 {
            cumulativeScratchHapticAngle = 0
            let haptic = UIImpactFeedbackGenerator(style: .rigid)
            haptic.impactOccurred(intensity: 0.6)
        }
        let mag = min(1.0, Float(abs(angularVelocity) / 8.0))
        equalizer.setScratchIntensity(max(0.25, mag))
        let now = Date()
        if apiClient?.isPreviewMode != true, isPlaying, let pl = player {
            if let item = pl.currentItem, item.audioTimePitchAlgorithm != .varispeed {
                item.audioTimePitchAlgorithm = .varispeed
            }
            // Forward spin speeds up / nudges ahead; backward spin creates turntable rewind drag
            let warble = Float(max(0.55, min(1.65, 1.0 + deltaAngle * 0.65)))
            scratchRateOverride = warble
            pl.rate = warble
            if deltaAngle < -0.14 && now.timeIntervalSince(lastScratchSeekAt) > 0.09 && currentTime > 0.3 {
                lastScratchSeekAt = now
                let jump = max(0, currentTime - 0.14)
                pl.seek(to: CMTime(seconds: jump, preferredTimescale: 600), toleranceBefore: .zero, toleranceAfter: .zero)
            } else if deltaAngle > 0.18 && now.timeIntervalSince(lastScratchSeekAt) > 0.09 && duration > currentTime + 0.3 {
                lastScratchSeekAt = now
                let jump = min(duration - 0.1, currentTime + 0.14)
                pl.seek(to: CMTime(seconds: jump, preferredTimescale: 600), toleranceBefore: .zero, toleranceAfter: .zero)
            }
        }
    }

    func endVinylScratch() {
        cumulativeScratchHapticAngle = 0
        scratchRateOverride = nil
        equalizer.setScratchIntensity(0)
        if let item = player?.currentItem {
            let mode = equalizer.djEffect
            item.audioTimePitchAlgorithm = (mode == .slowedReverb || mode == .nightcore) ? .varispeed : .timeDomain
        }
        applyEffectivePlaybackRate()
    }

    deinit {
        for obs in sessionObservers {
            NotificationCenter.default.removeObserver(obs)
        }
    }

    func bind(apiClient: APIClient, offlineManager: OfflineManager) {
        self.apiClient = apiClient
        self.offlineManager = offlineManager
    }

    // MARK: - Instant 1-Tap Heart Sync & Toast

    func isLiked(_ track: Track) -> Bool {
        likeStateMap[track.uniqueKey] ?? track.liked
    }

    private func setPlaying(_ v: Bool) {
        if isPlaying != v {
            isPlaying = v
        }
    }

    private func setBuffering(_ v: Bool) {
        if isBuffering != v {
            isBuffering = v
        }
    }

    func syncLikedState(from tracks: [Track]) {
        var updated = likeStateMap
        var changed = false
        for t in tracks {
            let k = t.uniqueKey
            if updated[k] != t.liked {
                updated[k] = t.liked
                changed = true
            }
        }
        if changed {
            likeStateMap = updated
        }
        if var cur = currentTrack {
            let nextLiked = updated[cur.uniqueKey] ?? cur.liked
            if cur.liked != nextLiked {
                cur.liked = nextLiked
                currentTrack = cur
            }
        }
    }

    func toggleLike(_ track: Track) {
        let next = !isLiked(track)
        let key = track.uniqueKey
        likeStateMap[key] = next
        updateLikedState(for: key, liked: next)

        let haptic = UIImpactFeedbackGenerator(style: next ? .medium : .light)
        haptic.impactOccurred()

        showToast(next ? "❤️ Добавлено в Любимые" : "Убрано из Любимых")

        Task {
            _ = try? await apiClient?.toggleLike(track: track, targetLiked: next)
        }
    }

    func showToast(_ message: String) {
        toastTask?.cancel()
        withAnimation(.spring(response: 0.32, dampingFraction: 0.85)) {
            toastMessage = message
        }
        toastTask = Task {
            try? await Task.sleep(nanoseconds: 1_400_000_000)
            guard !Task.isCancelled else { return }
            withAnimation(.easeOut(duration: 0.25)) {
                toastMessage = nil
            }
        }
    }

    func markTracksLiked(_ tracks: [Track]) {
        let keySet = Set(tracks.map(\.uniqueKey))
        var updated = likeStateMap
        var changed = false
        for k in keySet {
            if updated[k] != true {
                updated[k] = true
                changed = true
            }
            offlineManager?.updateTrackLiked(key: k, liked: true)
        }
        if changed {
            likeStateMap = updated
        }
        if var cur = currentTrack, keySet.contains(cur.uniqueKey), !cur.liked {
            cur.liked = true
            currentTrack = cur
            updateNowPlayingInfo()
        }
        for i in queue.indices where keySet.contains(queue[i].uniqueKey) && !queue[i].liked {
            queue[i].liked = true
        }
    }

    func updateLikedState(for fingerprintKey: String, liked: Bool) {
        likeStateMap[fingerprintKey] = liked
        offlineManager?.updateTrackLiked(key: fingerprintKey, liked: liked)
        if var cur = currentTrack, cur.uniqueKey == fingerprintKey {
            cur.liked = liked
            currentTrack = cur
            updateNowPlayingInfo()
        }
        for i in queue.indices where queue[i].uniqueKey == fingerprintKey {
            queue[i].liked = liked
        }
    }

    func dislikeAndSkip(_ track: Track) async {
        updateLikedState(for: track.uniqueKey, liked: false)
        showToast("Пропускаю — учту для Волны")
        Task {
            _ = try? await apiClient?.sendDislike(track: track)
        }
        await nextTrack()
    }

    // MARK: - Audio Session & Remote Control

    private func configureAudioSession() {
        do {
            let session = AVAudioSession.sharedInstance()
            try session.setCategory(.playback, mode: .default, options: [])
            try session.setActive(true)
        } catch {
            // Simulator or restricted environment
        }
    }

    private func configureSessionObservers() {
        let nc = NotificationCenter.default
        let intObs = nc.addObserver(
            forName: AVAudioSession.interruptionNotification,
            object: AVAudioSession.sharedInstance(),
            queue: .main
        ) { [weak self] notif in
            let userInfo = notif.userInfo
            let rawType = userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt
            let rawOptions = userInfo?[AVAudioSessionInterruptionOptionKey] as? UInt
            Task { @MainActor [weak self] in
                self?.handleAudioInterruption(rawType: rawType, rawOptions: rawOptions)
            }
        }
        let routeObs = nc.addObserver(
            forName: AVAudioSession.routeChangeNotification,
            object: AVAudioSession.sharedInstance(),
            queue: .main
        ) { [weak self] notif in
            let rawReason = notif.userInfo?[AVAudioSessionRouteChangeReasonKey] as? UInt
            Task { @MainActor [weak self] in
                self?.handleRouteChange(rawReason: rawReason)
            }
        }
        let resetObs = nc.addObserver(
            forName: AVAudioSession.mediaServicesWereResetNotification,
            object: AVAudioSession.sharedInstance(),
            queue: .main
        ) { [weak self] _ in
            Task { @MainActor [weak self] in
                self?.handleMediaServicesReset()
            }
        }
        sessionObservers = [intObs, routeObs, resetObs]
    }

    private func handleAudioInterruption(rawType: UInt?, rawOptions: UInt?) {
        guard let rawType,
              let type = AVAudioSession.InterruptionType(rawValue: rawType) else { return }
        switch type {
        case .began:
            let active = isPlaying
                || player?.timeControlStatus == .playing
                || player?.timeControlStatus == .waitingToPlayAtSpecifiedRate
            wasPlayingBeforeInterruption = active
            pauseImmediate()
        case .ended:
            configureAudioSession()
            let opts = AVAudioSession.InterruptionOptions(rawValue: rawOptions ?? 0)
            let shouldResume = opts.contains(.shouldResume) && wasPlayingBeforeInterruption
            wasPlayingBeforeInterruption = false
            if shouldResume {
                resume()
            } else {
                isPlaying = false
                isBuffering = false
                updateNowPlayingInfo()
            }
        @unknown default:
            break
        }
    }

    private func handleRouteChange(rawReason: UInt?) {
        guard let rawReason,
              let reason = AVAudioSession.RouteChangeReason(rawValue: rawReason) else { return }
        if reason == .oldDeviceUnavailable {
            wasPlayingBeforeInterruption = false
            pauseImmediate()
        }
    }

    private func handleMediaServicesReset() {
        let shouldResume = isPlaying || wasPlayingBeforeInterruption
        wasPlayingBeforeInterruption = false
        configureAudioSession()
        if currentTrack != nil {
            let savedPos = currentTime
            startPlayingCurrent(initialSeek: savedPos, crossfadeDuration: 0)
            if !shouldResume {
                pauseImmediate()
            }
        }
    }

    private func configureRemoteCommands() {
        let cc = MPRemoteCommandCenter.shared()
        cc.playCommand.isEnabled = true
        cc.playCommand.addTarget { [weak self] _ in
            Task { @MainActor in self?.resume() }
            return .success
        }
        cc.pauseCommand.isEnabled = true
        cc.pauseCommand.addTarget { [weak self] _ in
            Task { @MainActor in self?.pause() }
            return .success
        }
        cc.togglePlayPauseCommand.isEnabled = true
        cc.togglePlayPauseCommand.addTarget { [weak self] _ in
            Task { @MainActor in self?.togglePlayPause() }
            return .success
        }
        cc.nextTrackCommand.isEnabled = true
        cc.nextTrackCommand.addTarget { [weak self] _ in
            Task { @MainActor in await self?.nextTrack() }
            return .success
        }
        cc.previousTrackCommand.isEnabled = true
        cc.previousTrackCommand.addTarget { [weak self] _ in
            Task { @MainActor in await self?.previousTrack() }
            return .success
        }
        cc.changePlaybackPositionCommand.isEnabled = true
        cc.changePlaybackPositionCommand.addTarget { [weak self] event in
            if let posEvent = event as? MPChangePlaybackPositionCommandEvent {
                Task { @MainActor in self?.seek(to: posEvent.positionTime) }
                return .success
            }
            return .commandFailed
        }
        cc.likeCommand.isEnabled = true
        cc.likeCommand.localizedTitle = "Нравится"
        cc.likeCommand.localizedShortTitle = "Лайк"
        cc.likeCommand.addTarget { [weak self] _ in
            Task { @MainActor in
                guard let self, let tr = self.currentTrack else { return }
                self.toggleLike(tr)
            }
            return .success
        }
        cc.dislikeCommand.isEnabled = true
        cc.dislikeCommand.localizedTitle = "Не нравится"
        cc.dislikeCommand.localizedShortTitle = "Дизлайк"
        cc.dislikeCommand.addTarget { [weak self] _ in
            Task { @MainActor in
                guard let self, let tr = self.currentTrack else { return }
                await self.dislikeAndSkip(tr)
            }
            return .success
        }
    }

    private func manualCrossfadeDuration(forTrackAt idx: Int) -> Double {
        guard isPlaying,
              crossfadeSeconds > 0,
              apiClient?.isPreviewMode != true,
              queue.indices.contains(idx) else {
            return 0.0
        }
        let key = queue[idx].uniqueKey
        let readyLocally = (offlineManager?.isDownloaded(key) == true) || (prebufferFileURL(for: key) != nil)
        return readyLocally ? 0.45 : 0.0
    }

    private func prebufKeyHash(_ uniqueKey: String) -> String {
        let digest = SHA256.hash(data: Data(uniqueKey.utf8))
        return digest.prefix(12).map { String(format: "%02x", $0) }.joined()
    }

    private func prebufferFileURL(for uniqueKey: String) -> URL? {
        let h = prebufKeyHash(uniqueKey)
        let fm = FileManager.default
        for ext in ["mp3", "m4a"] {
            let url = prebufDir.appendingPathComponent("\(h).\(ext)")
            if let attrs = try? fm.attributesOfItem(atPath: url.path),
               let sz = attrs[.size] as? Int64,
               sz > 8192 {
                return url
            }
        }
        return nil
    }

    private func prunePrebufferCache(keepingCurrentKey: String?) {
        let fm = FileManager.default
        let keepHash = keepingCurrentKey.map { prebufKeyHash($0) }
        guard let urls = try? fm.contentsOfDirectory(
            at: prebufDir,
            includingPropertiesForKeys: [.contentModificationDateKey],
            options: [.skipsHiddenFiles]
        ) else { return }

        var candidates: [(URL, Date)] = []
        for u in urls {
            if u.pathExtension == "part" {
                try? fm.removeItem(at: u)
                continue
            }
            if let keepHash, u.deletingPathExtension().lastPathComponent == keepHash {
                continue
            }
            let dt = (try? u.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast
            candidates.append((u, dt))
        }
        let sorted = candidates.sorted { $0.1 > $1.1 }
        if sorted.count > 3 {
            for (u, _) in sorted.dropFirst(3) {
                try? fm.removeItem(at: u)
            }
        }
    }

    private func prebufferUpcoming(from startIndex: Int) {
        prebufferTask?.cancel()
        prebufferTask = nil
        guard let apiClient, !apiClient.isPreviewMode, apiClient.isConnected, startIndex < queue.count else { return }
        let end = min(queue.count, startIndex + 2)
        let targets = Array(queue[startIndex..<end]).filter { tr in
            (offlineManager?.isDownloaded(tr.uniqueKey) != true) && (prebufferFileURL(for: tr.uniqueKey) == nil)
        }
        guard !targets.isEmpty else { return }

        let currentKey = currentTrack?.uniqueKey
        prebufferTask = Task { [weak self] in
            guard let self else { return }
            let fm = FileManager.default
            for tr in targets {
                if Task.isCancelled { return }
                guard let url = apiClient.authenticatedURL(for: tr.streamPath) else { continue }
                let h = self.prebufKeyHash(tr.uniqueKey)
                do {
                    var req = URLRequest(url: url)
                    req.timeoutInterval = 45
                    let (tmpURL, resp) = try await self.prebufSession.download(for: req)
                    if Task.isCancelled {
                        try? fm.removeItem(at: tmpURL)
                        return
                    }
                    guard let http = resp as? HTTPURLResponse, (200...299).contains(http.statusCode) else {
                        try? fm.removeItem(at: tmpURL)
                        continue
                    }
                    let ct = (http.value(forHTTPHeaderField: "Content-Type") ?? "").lowercased()
                    let ext = ct.contains("mp4") ? "m4a" : "mp3"
                    let dest = self.prebufDir.appendingPathComponent("\(h).\(ext)")
                    let part = self.prebufDir.appendingPathComponent("\(h).\(ext).part")
                    try? fm.removeItem(at: part)
                    try fm.moveItem(at: tmpURL, to: part)
                    if let attrs = try? fm.attributesOfItem(atPath: part.path),
                       let sz = attrs[.size] as? Int64,
                       sz > 8192 {
                        try? fm.removeItem(at: dest)
                        try fm.moveItem(at: part, to: dest)
                    } else {
                        try? fm.removeItem(at: part)
                    }
                } catch {
                    if Task.isCancelled { return }
                }
            }
            self.prunePrebufferCache(keepingCurrentKey: currentKey)
        }
    }

    // MARK: - Playback & Wave Controls

    func play(track: Track, in list: [Track]? = nil, waveMode: String? = nil) {
        if let list, !list.isEmpty {
            syncLikedState(from: list)
            self.queue = list
            self.currentIndex = list.firstIndex(where: { $0.uniqueKey == track.uniqueKey }) ?? 0
        } else if queue.isEmpty {
            self.queue = [track]
            self.currentIndex = 0
        } else if let idx = queue.firstIndex(where: { $0.uniqueKey == track.uniqueKey }) {
            self.currentIndex = idx
        } else {
            self.queue.insert(track, at: min(currentIndex + 1, queue.count))
            self.currentIndex = min(currentIndex + 1, queue.count - 1)
        }
        self.activeWaveMode = waveMode
        if let remote = activeRemoteDevice {
            self.currentTrack = track
            self.currentTime = 0
            self.duration = Double(max(1, track.durationS))
            self.isPlaying = true
            self.isBuffering = true
            self.lastRemoteBasePos = 0
            self.lastRemoteUpdatedAt = Date()
            let (qSlice, localIdx) = remoteQueueSlice(queue: self.queue, index: self.currentIndex)
            let payload: [String: Any] = [
                "track": track.toRemoteDictionary(),
                "queue": qSlice.map { $0.toRemoteDictionary() },
                "queue_index": localIdx,
                "wave_mode": waveMode as Any,
            ]
            sendRemoteAction(remote, action: "play_track", payload: payload)
            return
        }
        let skipCF = manualCrossfadeDuration(forTrackAt: self.currentIndex)
        startPlayingCurrent(initialSeek: 0, crossfadeDuration: skipCF)
    }

    func playNext(_ track: Track) {
        if queue.isEmpty || currentTrack == nil {
            play(track: track, in: [track])
            showToast("▶️ Запускаю: \(track.title)")
            return
        }
        let key = track.uniqueKey
        if key == currentTrack?.uniqueKey {
            showToast("Этот трек уже играет")
            return
        }
        syncLikedState(from: [track])
        let curIdx = max(0, min(currentIndex, queue.count - 1))
        var idx = curIdx + 1
        while idx < queue.count {
            if queue[idx].uniqueKey == key {
                queue.remove(at: idx)
            } else {
                idx += 1
            }
        }
        let insertIdx = min(curIdx + 1, queue.count)
        queue.insert(track, at: insertIdx)

        let haptic = UIImpactFeedbackGenerator(style: .light)
        haptic.impactOccurred()

        if let remote = activeRemoteDevice {
            let (qSlice, localIdx) = remoteQueueSlice(queue: self.queue, index: curIdx)
            if let cur = currentTrack {
                let payload: [String: Any] = [
                    "track": cur.toRemoteDictionary(),
                    "queue": qSlice.map { $0.toRemoteDictionary() },
                    "queue_index": localIdx,
                    "wave_mode": activeWaveMode as Any,
                ]
                sendRemoteAction(remote, action: "play_track", payload: payload)
            }
        } else {
            prefetchUpcoming(from: insertIdx)
        }
        showToast("⏭ Следующим: \(track.title)")
    }

    @discardableResult
    func startWave(mode: String = "balance", seedTrack: Track? = nil, seedArtist: String = "", seedTitle: String = "") async -> Bool {
        guard !isStartingWave, let apiClient else { return false }
        if let remote = activeRemoteDevice {
            isStartingWave = true
            isBuffering = true
            defer { isStartingWave = false }
            let sa = seedArtist.isEmpty ? (seedTrack?.artist ?? "") : seedArtist
            let st = seedTitle.isEmpty ? (seedTrack?.title ?? "") : seedTitle
            do {
                _ = try await apiClient.sendConnectCommand(
                    targetDeviceId: remote.deviceId,
                    action: "start_wave",
                    payload: ["mode": mode, "seed_artist": sa, "seed_title": st]
                )
                return true
            } catch {
                handleRemoteCommandFailure(remote)
                return false
            }
        }
        isStartingWave = true
        isBuffering = true
        defer {
            isStartingWave = false
            isBuffering = false
        }
        do {
            let resp = try await apiClient.nextWave(
                mode: mode,
                seedArtist: seedArtist.isEmpty ? (seedTrack?.artist ?? "") : seedArtist,
                seedTitle: seedTitle.isEmpty ? (seedTrack?.title ?? "") : seedTitle,
                count: 10
            )
            if !resp.tracks.isEmpty {
                syncLikedState(from: resp.tracks)
                self.activeWaveMode = resp.mode
                self.queue = resp.tracks
                self.currentIndex = 0
                startPlayingCurrent(initialSeek: 0, crossfadeDuration: 0)
                prefetchUpcoming(from: 1)
                return true
            } else {
                showToast("Волна пока пустая — попробуй ещё раз")
                return false
            }
        } catch {
            showToast("Нет связи с медиатекой")
            return false
        }
    }

    func togglePlayPause() {
        if isPlaying {
            pause()
        } else {
            resume()
        }
    }

    func pause() {
        if let remote = activeRemoteDevice {
            isPlaying = false
            isBuffering = false
            lastRemoteBasePos = currentTime
            lastRemoteUpdatedAt = Date()
            sendRemoteAction(remote, action: "pause")
            return
        }
        wasPlayingBeforeInterruption = false
        previewTimer?.invalidate()
        cancelCrossfadeAndDropOutgoing()
        fadePauseTask?.cancel()

        guard apiClient?.isPreviewMode != true,
              let pl = player,
              pl.timeControlStatus != .paused || isPlaying else {
            pauseImmediate()
            return
        }

        // Crisp 150ms fade-down to avoid hard click on manual pause
        isPausedByFade = true
        isPlaying = false
        isBuffering = false
        updateNowPlayingInfo()

        fadePauseTask = Task { @MainActor [weak self] in
            guard let self else { return }
            let startVol = pl.volume
            let steps = 6
            for step in 1...steps {
                if Task.isCancelled { return }
                let ratio = Float(steps - step) / Float(steps)
                pl.volume = startVol * ratio
                try? await Task.sleep(nanoseconds: 25_000_000)
            }
            if !Task.isCancelled {
                pl.pause()
                pl.volume = 1.0
                self.isPausedByFade = false
            }
        }
    }

    private func pauseImmediate() {
        fadePauseTask?.cancel()
        fadePauseTask = nil
        isPausedByFade = false
        cancelCrossfadeAndDropOutgoing()
        player?.pause()
        player?.volume = 1.0
        previewTimer?.invalidate()
        isPlaying = false
        isBuffering = false
        updateNowPlayingInfo()
    }

    func resume() {
        if let remote = activeRemoteDevice {
            isPlaying = true
            lastRemoteBasePos = currentTime
            lastRemoteUpdatedAt = Date()
            sendRemoteAction(remote, action: "play")
            return
        }
        guard currentTrack != nil else { return }
        fadePauseTask?.cancel()
        fadePauseTask = nil
        isPausedByFade = false

        if apiClient?.isPreviewMode == true {
            isPlaying = true
            startPreviewProgressTimer()
            updateNowPlayingInfo()
            return
        }

        configureAudioSession()

        let needsRebuild = (player == nil)
            || (player?.status == .failed)
            || (player?.currentItem == nil)
            || (player?.currentItem?.status == .failed)
            || (player?.currentItem?.error != nil)

        if needsRebuild {
            let savedPos = currentTime
            startPlayingCurrent(initialSeek: savedPos, crossfadeDuration: 0)
            return
        }

        player?.volume = 1.0
        player?.play()
        isPlaying = true
        applyEffectivePlaybackRate()
        updateNowPlayingInfo()
    }

    func seek(to seconds: Double) {
        let clamped = max(0, min(seconds, max(duration, 1)))
        currentTime = clamped
        if let remote = activeRemoteDevice {
            lastRemoteBasePos = clamped
            lastRemoteUpdatedAt = Date()
            sendRemoteAction(remote, action: "seek", payload: ["position": clamped])
            return
        }
        if apiClient?.isPreviewMode == true {
            return
        }
        let cm = CMTime(seconds: clamped, preferredTimescale: 600)
        player?.seek(to: cm, toleranceBefore: .zero, toleranceAfter: .zero)
        updateNowPlayingInfo()
    }

    func nextTrack() async {
        if let remote = activeRemoteDevice {
            sendRemoteAction(remote, action: "next")
            return
        }
        let nextIdx: Int
        if currentIndex + 1 < queue.count {
            nextIdx = currentIndex + 1
        } else {
            nextIdx = 0
        }
        let skipCF = manualCrossfadeDuration(forTrackAt: nextIdx)
        await advanceTrack(crossfadeDuration: skipCF)
    }

    private func advanceWithCrossfade(duration: Double) async {
        await advanceTrack(crossfadeDuration: duration)
    }

    private func advanceTrack(crossfadeDuration: Double) async {
        guard !queue.isEmpty else { return }
        if currentIndex + 1 < queue.count {
            currentIndex += 1
            startPlayingCurrent(initialSeek: 0, crossfadeDuration: crossfadeDuration)
        } else if let waveMode = activeWaveMode {
            await refillWaveQueue(mode: waveMode)
            if currentIndex + 1 < queue.count {
                currentIndex += 1
                startPlayingCurrent(initialSeek: 0, crossfadeDuration: crossfadeDuration)
            }
        } else {
            currentIndex = 0
            startPlayingCurrent(initialSeek: 0, crossfadeDuration: crossfadeDuration)
        }
        maybePrefetchWaveTail()
    }

    func previousTrack() async {
        if currentTime > 4.0 {
            seek(to: 0)
            return
        }
        if let remote = activeRemoteDevice {
            sendRemoteAction(remote, action: "prev")
            return
        }
        guard !queue.isEmpty else { return }
        let targetIdx = max(0, currentIndex - 1)
        let skipCF = manualCrossfadeDuration(forTrackAt: targetIdx)
        currentIndex = targetIdx
        startPlayingCurrent(initialSeek: 0, crossfadeDuration: skipCF)
    }

    func updatePalette(from image: UIImage) {
        updateNowPlayingArtwork(image)
        Task.detached(priority: .utility) { [weak self] in
            let next = ArtworkColorExtractor.extract(from: image)
            await MainActor.run {
                guard let self, self.activePalette != next else { return }
                withAnimation(.easeInOut(duration: 0.6)) {
                    self.activePalette = next
                }
            }
        }
    }

    private func scheduleRetryOrFail(expectedItem: AVPlayerItem?) {
        guard let track = currentTrack,
              apiClient?.isPreviewMode != true,
              expectedItem == nil || player?.currentItem === expectedItem else {
            return
        }
        retryTask?.cancel()
        if retryCountForCurrent < 2 {
            retryCountForCurrent += 1
            let attempt = retryCountForCurrent
            isBuffering = true
            let savedPos = currentTime
            retryTask = Task { @MainActor [weak self] in
                try? await Task.sleep(nanoseconds: attempt == 1 ? 800_000_000 : 1_600_000_000)
                guard !Task.isCancelled, let self, self.currentTrack?.uniqueKey == track.uniqueKey else { return }
                self.startPlayingCurrent(initialSeek: savedPos, crossfadeDuration: 0, preserveRetryCount: true)
            }
        } else {
            isBuffering = false
            isPlaying = false
            updateNowPlayingInfo()
        }
    }

    private func startPlayingCurrent(
        initialSeek: Double = 0,
        crossfadeDuration: Double = 0,
        preserveRetryCount: Bool = false
    ) {
        guard queue.indices.contains(currentIndex) else { return }
        var track = queue[currentIndex]
        track.liked = isLiked(track)
        self.currentTrack = track
        self.currentTime = max(0, initialSeek)
        self.duration = Double(max(1, track.durationS))
        self.crossfadeTriggeredForCurrent = false
        self.isPausedByFade = false
        self.fadePauseTask?.cancel()
        self.fadePauseTask = nil
        self.retryTask?.cancel()
        self.retryTask = nil
        self.stallWatchdogTask?.cancel()
        self.stallWatchdogTask = nil
        if !preserveRetryCount {
            self.retryCountForCurrent = 0
        }

        if let apiClient, apiClient.isPreviewMode {
            cleanupPlayer()
            self.isPlaying = true
            self.isBuffering = false
            self.currentTime = 44
            startPreviewProgressTimer()
            updateNowPlayingInfo()
            return
        }

        let isLocalFile: Bool
        var playURL: URL?
        if let local = offlineManager?.localAudioURL(for: track.uniqueKey) {
            playURL = local
            isLocalFile = true
        } else if let prebuf = prebufferFileURL(for: track.uniqueKey) {
            playURL = prebuf
            isLocalFile = true
        } else if let remote = apiClient?.authenticatedURL(for: track.streamPath) {
            playURL = remote
            isLocalFile = false
        } else {
            isLocalFile = false
        }
        guard let url = playURL else {
            cleanupPlayer()
            return
        }

        cancelCrossfadeAndDropOutgoing()

        let useCrossfade = crossfadeDuration > 0.05 && self.player != nil
        if useCrossfade {
            let oldDeck = detachCurrentPlayerForCrossfade()
            self.outgoingPlayer = oldDeck
        } else {
            cleanupPlayer()
        }

        configureAudioSession()

        self.isBuffering = !isLocalFile
        self.lastNowPlayingDurationSynced = self.duration
        let asset = AVURLAsset(url: url)
        self.currentAsset = asset
        let item = AVPlayerItem(asset: asset)
        item.preferredForwardBufferDuration = 8.0
        let mode = equalizer.djEffect
        item.audioTimePitchAlgorithm = (mode == .slowedReverb || mode == .nightcore) ? .varispeed : .timeDomain
        if equalizer.isProcessingActive {
            equalizer.attachAudioTap(to: item, asset: asset)
        }
        let av = AVPlayer(playerItem: item)
        self.player = av
        av.automaticallyWaitsToMinimizeStalling = true
        av.volume = (self.outgoingPlayer != nil) ? 0.0 : 1.0

        if initialSeek > 0.5 {
            let target = CMTime(seconds: initialSeek, preferredTimescale: 600)
            av.seek(to: target, toleranceBefore: .zero, toleranceAfter: .zero)
        }

        self.timeControlObserver = av.observe(\.timeControlStatus, options: [.new]) { [weak self] pl, _ in
            Task { @MainActor [weak self] in
                guard let self, self.player === pl, !self.isPausedByFade else { return }
                switch pl.timeControlStatus {
                case .playing:
                    self.setPlaying(true)
                    self.setBuffering(false)
                    self.retryCountForCurrent = 0
                    self.stallWatchdogTask?.cancel()
                    self.stallWatchdogTask = nil
                    self.updateNowPlayingInfo()
                case .waitingToPlayAtSpecifiedRate:
                    self.setPlaying(true)
                    self.setBuffering(true)
                    self.updateNowPlayingInfo()
                case .paused:
                    self.setPlaying(false)
                    self.setBuffering(false)
                    self.updateNowPlayingInfo()
                @unknown default:
                    break
                }
            }
        }

        self.itemStatusObserver = item.observe(\.status, options: [.new]) { [weak self] observedItem, _ in
            Task { @MainActor [weak self] in
                guard let self, self.player?.currentItem === observedItem else { return }
                if observedItem.status == .failed {
                    self.scheduleRetryOrFail(expectedItem: observedItem)
                }
            }
        }

        let interval = CMTime(seconds: 0.25, preferredTimescale: 600)
        self.timeObserver = av.addPeriodicTimeObserver(forInterval: interval, queue: .main) { [weak self] time in
            let secs = CMTimeGetSeconds(time)
            MainActor.assumeIsolated {
                guard let self, self.player === av else { return }
                if secs.isFinite && secs >= 0 && abs(self.progressStore.currentTime - secs) > 0.08 {
                    self.progressStore.currentTime = secs
                }
                if let dur = av.currentItem?.duration {
                    let d = CMTimeGetSeconds(dur)
                    if d.isFinite && d > 0 {
                        if abs(self.progressStore.duration - d) > 0.25 {
                            self.progressStore.duration = d
                        }
                        if abs(d - self.lastNowPlayingDurationSynced) > 0.5 {
                            self.lastNowPlayingDurationSynced = d
                            self.updateNowPlayingInfo()
                        }
                    }
                }
                if av.timeControlStatus == .playing {
                    self.setBuffering(false)
                }

                let cf = self.crossfadeSeconds
                if cf >= 1.0,
                   !self.crossfadeTriggeredForCurrent,
                   self.progressStore.duration > cf + 6.0,
                   secs > 1.0,
                   (self.progressStore.duration - secs) <= cf {
                    self.crossfadeTriggeredForCurrent = true
                    Task { @MainActor [weak self] in
                        await self?.advanceWithCrossfade(duration: cf)
                    }
                }
            }
        }

        self.endObserver = NotificationCenter.default.addObserver(
            forName: .AVPlayerItemDidPlayToEndTime,
            object: item,
            queue: .main
        ) { [weak self] _ in
            Task { @MainActor in
                guard let self, !self.crossfadeTriggeredForCurrent else { return }
                await self.advanceTrack(crossfadeDuration: 0)
            }
        }

        self.failedEndObserver = NotificationCenter.default.addObserver(
            forName: .AVPlayerItemFailedToPlayToEndTime,
            object: item,
            queue: .main
        ) { [weak self, weak item] _ in
            Task { @MainActor [weak self] in
                self?.scheduleRetryOrFail(expectedItem: item)
            }
        }

        self.stalledObserver = NotificationCenter.default.addObserver(
            forName: .AVPlayerItemPlaybackStalled,
            object: item,
            queue: .main
        ) { [weak self, weak av] _ in
            Task { @MainActor [weak self] in
                guard let self, let av, self.player === av, self.isPlaying else { return }
                try? await Task.sleep(nanoseconds: 450_000_000)
                if self.player === av && self.isPlaying && av.timeControlStatus != .playing {
                    av.play()
                    self.applyEffectivePlaybackRate()
                }
            }
        }

        av.play()
        self.isPlaying = true
        applyEffectivePlaybackRate()
        updateNowPlayingInfo()

        if !isLocalFile && retryCountForCurrent == 0 {
            stallWatchdogTask = Task { @MainActor [weak self, weak av] in
                try? await Task.sleep(nanoseconds: 18_000_000_000)
                guard !Task.isCancelled,
                      let self,
                      let av,
                      self.player === av,
                      self.isPlaying,
                      av.timeControlStatus == .waitingToPlayAtSpecifiedRate,
                      self.currentTime < 0.25 else { return }
                self.retryCountForCurrent += 1
                self.startPlayingCurrent(initialSeek: 0, crossfadeDuration: 0, preserveRetryCount: true)
            }
        }

        if let outPl = self.outgoingPlayer {
            runEqualPowerCrossfade(outgoing: outPl, incoming: av, duration: crossfadeDuration)
        }

        Task {
            await apiClient?.recordPlayEvent(track: track)
        }
        maybePrefetchWaveTail()
        prefetchUpcoming(from: currentIndex + 1)
        prebufferUpcoming(from: currentIndex + 1)
    }

    private func runEqualPowerCrossfade(outgoing: AVPlayer, incoming: AVPlayer, duration: Double) {
        crossfadeTask?.cancel()
        crossfadeTask = Task { @MainActor [weak self] in
            guard let self else {
                outgoing.pause()
                return
            }

            // Keep outgoing playing cleanly (up to 5s) until incoming stream/file actually produces audio
            for _ in 0..<166 {
                if Task.isCancelled || self.player !== incoming {
                    outgoing.pause()
                    if self.outgoingPlayer === outgoing { self.outgoingPlayer = nil }
                    incoming.volume = 1.0
                    return
                }
                if incoming.timeControlStatus == .playing || outgoing.timeControlStatus == .paused {
                    break
                }
                try? await Task.sleep(nanoseconds: 30_000_000)
            }
            if incoming.timeControlStatus != .playing {
                outgoing.pause()
                if self.outgoingPlayer === outgoing { self.outgoingPlayer = nil }
                incoming.volume = 1.0
                return
            }

            let steps = max(8, Int(duration * 25.0))
            let stepNs = UInt64((duration / Double(steps)) * 1_000_000_000.0)
            let startOutgoingVol = outgoing.volume

            for idx in 1...steps {
                if Task.isCancelled || self.player !== incoming {
                    outgoing.pause()
                    if self.outgoingPlayer === outgoing { self.outgoingPlayer = nil }
                    incoming.volume = 1.0
                    return
                }
                let p = Double(idx) / Double(steps)
                let outVol = Float(cos(p * .pi / 2.0)) * startOutgoingVol
                let inVol = Float(sin(p * .pi / 2.0))
                outgoing.volume = outVol
                incoming.volume = inVol
                try? await Task.sleep(nanoseconds: stepNs)
            }

            incoming.volume = 1.0
            outgoing.pause()
            if self.outgoingPlayer === outgoing {
                self.outgoingPlayer = nil
            }
        }
    }

    private func cancelCrossfadeAndDropOutgoing() {
        crossfadeTask?.cancel()
        crossfadeTask = nil
        outgoingPlayer?.pause()
        outgoingPlayer = nil
        player?.volume = 1.0
    }

    private func detachCurrentPlayerForCrossfade() -> AVPlayer? {
        previewTimer?.invalidate()
        previewTimer = nil
        timeControlObserver?.invalidate()
        timeControlObserver = nil
        itemStatusObserver?.invalidate()
        itemStatusObserver = nil
        if let obs = timeObserver, let player {
            player.removeTimeObserver(obs)
        }
        timeObserver = nil
        if let endObserver {
            NotificationCenter.default.removeObserver(endObserver)
        }
        endObserver = nil
        if let failedEndObserver {
            NotificationCenter.default.removeObserver(failedEndObserver)
        }
        failedEndObserver = nil
        if let stalledObserver {
            NotificationCenter.default.removeObserver(stalledObserver)
        }
        stalledObserver = nil
        let old = player
        player = nil
        return old
    }

    private func prefetchUpcoming(from startIndex: Int) {
        guard let apiClient, !apiClient.isPreviewMode, apiClient.isConnected, startIndex < queue.count else { return }
        let end = min(queue.count, startIndex + 3)
        let candidates = queue[startIndex..<end].filter {
            !(offlineManager?.isDownloaded($0.uniqueKey) ?? false) && (prebufferFileURL(for: $0.uniqueKey) == nil)
        }
        guard !candidates.isEmpty else { return }
        Task {
            await apiClient.prefetchTracks(candidates)
        }
    }

    private func startPreviewProgressTimer() {
        previewTimer?.invalidate()
        previewTimer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in
            Task { @MainActor in
                guard let self, self.isPlaying else { return }
                if self.currentTime + 1 < self.duration {
                    self.currentTime += 1
                } else {
                    self.currentTime = 0
                }
            }
        }
    }

    private func cleanupPlayer() {
        currentAsset = nil
        cancelCrossfadeAndDropOutgoing()
        fadePauseTask?.cancel()
        fadePauseTask = nil
        retryTask?.cancel()
        retryTask = nil
        stallWatchdogTask?.cancel()
        stallWatchdogTask = nil
        previewTimer?.invalidate()
        previewTimer = nil
        timeControlObserver?.invalidate()
        timeControlObserver = nil
        itemStatusObserver?.invalidate()
        itemStatusObserver = nil
        if let obs = timeObserver, let player {
            player.removeTimeObserver(obs)
        }
        timeObserver = nil
        if let endObserver {
            NotificationCenter.default.removeObserver(endObserver)
        }
        endObserver = nil
        if let failedEndObserver {
            NotificationCenter.default.removeObserver(failedEndObserver)
        }
        failedEndObserver = nil
        if let stalledObserver {
            NotificationCenter.default.removeObserver(stalledObserver)
        }
        stalledObserver = nil
        player?.pause()
        player = nil
    }

    private func maybePrefetchWaveTail() {
        guard let mode = activeWaveMode,
              !isRefillingWave,
              queue.count - currentIndex <= 3 else { return }
        Task {
            await refillWaveQueue(mode: mode)
        }
    }

    private func refillWaveQueue(mode: String) async {
        guard let apiClient, !isRefillingWave else { return }
        isRefillingWave = true
        defer { isRefillingWave = false }
        if let resp = try? await apiClient.nextWave(mode: mode, count: 10) {
            syncLikedState(from: resp.tracks)
            let existing = Set(queue.map(\.uniqueKey))
            let fresh = resp.tracks.filter { !existing.contains($0.uniqueKey) }
            queue.append(contentsOf: fresh)
        }
    }

    private func updateNowPlayingInfo() {
        guard let track = currentTrack else { return }
        var info = MPNowPlayingInfoCenter.default().nowPlayingInfo ?? [:]
        info[MPMediaItemPropertyTitle] = track.title
        info[MPMediaItemPropertyArtist] = track.artist
        info[MPMediaItemPropertyAlbumTitle] = track.album.isEmpty ? "FreeWave" : track.album
        info[MPMediaItemPropertyPlaybackDuration] = duration
        info[MPNowPlayingInfoPropertyElapsedPlaybackTime] = currentTime
        info[MPNowPlayingInfoPropertyPlaybackRate] = isPlaying ? Double(equalizer.djEffect.rate) : 0.0
        MPNowPlayingInfoCenter.default().nowPlayingInfo = info

        let cc = MPRemoteCommandCenter.shared()
        cc.likeCommand.isActive = isLiked(track)
        cc.dislikeCommand.isActive = false
    }

    private func updateNowPlayingArtwork(_ image: UIImage) {
        var info = MPNowPlayingInfoCenter.default().nowPlayingInfo ?? [:]
        info[MPMediaItemPropertyArtwork] = MPMediaItemArtwork(boundsSize: image.size) { _ in image }
        MPNowPlayingInfoCenter.default().nowPlayingInfo = info
    }
    // MARK: - FreeWave Connect (Control PC from iPhone)

    private func remoteQueueSlice(queue: [Track], index: Int) -> ([Track], Int) {
        let maxCount = 50
        guard queue.count > maxCount else {
            return (queue, max(0, min(index, max(0, queue.count - 1))))
        }
        let start = max(0, min(index - 10, queue.count - maxCount))
        let end = min(queue.count, start + maxCount)
        let slice = Array(queue[start..<end])
        let localIdx = max(0, min(index - start, slice.count - 1))
        return (slice, localIdx)
    }

    func refreshConnectDevices() async {
        guard let apiClient, !apiClient.isPreviewMode, apiClient.isAuthenticated else {
            availableDevices = []
            return
        }
        isLoadingDevices = true
        defer { isLoadingDevices = false }
        if let resp = try? await apiClient.fetchConnectDevices() {
            availableDevices = resp.devices
            connectVersion = max(connectVersion, resp.version)
            if let cur = activeRemoteDevice {
                if let updated = resp.devices.first(where: { $0.deviceId == cur.deviceId }) {
                    applyRemoteDeviceSnapshot(updated, serverTime: resp.serverTime)
                } else {
                    handleRemoteOffline(cur.name)
                }
            }
        }
    }

    func switchToRemoteDevice(_ device: RemoteDevice) async {
        guard let apiClient, !apiClient.isPreviewMode else { return }
        let localTrack = currentTrack
        let localQueue = queue
        let localIdx = currentIndex
        let localPos = currentTime
        let localWave = activeWaveMode

        // Always silence local iPhone AVPlayer first
        pauseImmediate()

        let haptic = UIImpactFeedbackGenerator(style: .medium)
        haptic.impactOccurred()

        if let localTrack {
            let effectiveQueue = localQueue.isEmpty ? [localTrack] : localQueue
            let (qSlice, relIdx) = remoteQueueSlice(queue: effectiveQueue, index: localIdx)
            let payload: [String: Any] = [
                "track": localTrack.toRemoteDictionary(),
                "queue": qSlice.map { $0.toRemoteDictionary() },
                "queue_index": relIdx,
                "position": localPos,
                "is_playing": true,
                "wave_mode": localWave as Any,
            ]
            do {
                _ = try await apiClient.sendConnectCommand(
                    targetDeviceId: device.deviceId,
                    action: "transfer",
                    payload: payload
                )
                activeRemoteDevice = device
                remoteVolume = device.state.volume
                isPlaying = true
                isBuffering = true
                lastRemoteBasePos = localPos
                lastRemoteUpdatedAt = Date()
                showToast("💻 Играет на \(device.name)")
                startRemoteWatcher(deviceId: device.deviceId)
            } catch {
                showToast("💻 \(device.name) сейчас не в сети")
                await refreshConnectDevices()
            }
        } else {
            // Nothing queued locally: attach as remote controller to PC state
            activeRemoteDevice = device
            applyRemoteDeviceSnapshot(device, serverTime: Date().timeIntervalSince1970)
            showToast("💻 Подключено к \(device.name)")
            startRemoteWatcher(deviceId: device.deviceId)
        }
    }

    func switchToLocalDevice() async {
        guard let remote = activeRemoteDevice else { return }
        let wasPlayingRemote = isPlaying
        let resumePos = currentTime
        let hasTrack = currentTrack != nil

        stopRemoteWatcher()
        activeRemoteDevice = nil

        if let apiClient {
            _ = try? await apiClient.sendConnectCommand(targetDeviceId: remote.deviceId, action: "pause")
        }

        let haptic = UIImpactFeedbackGenerator(style: .light)
        haptic.impactOccurred()

        if hasTrack && wasPlayingRemote {
            startPlayingCurrent(initialSeek: resumePos, crossfadeDuration: 0)
        } else {
            isPlaying = false
            isBuffering = false
        }
        showToast("📱 Воспроизведение на iPhone")
    }

    func setRemoteVolume(_ vol: Double) {
        let clamped = max(0.0, min(1.0, vol))
        remoteVolume = clamped
        guard let remote = activeRemoteDevice else { return }
        volumeDebounceTask?.cancel()
        volumeDebounceTask = Task { @MainActor [weak self] in
            try? await Task.sleep(nanoseconds: 110_000_000)
            if Task.isCancelled { return }
            self?.sendRemoteAction(remote, action: "volume", payload: ["volume": clamped])
        }
    }

    private func sendRemoteAction(_ device: RemoteDevice, action: String, payload: [String: Any] = [:]) {
        guard let apiClient else { return }
        Task { @MainActor [weak self] in
            do {
                _ = try await apiClient.sendConnectCommand(
                    targetDeviceId: device.deviceId,
                    action: action,
                    payload: payload
                )
            } catch {
                self?.handleRemoteCommandFailure(device)
            }
        }
    }

    private func handleRemoteCommandFailure(_ device: RemoteDevice) {
        if activeRemoteDevice?.deviceId == device.deviceId {
            handleRemoteOffline(device.name)
        }
    }

    private func handleRemoteOffline(_ name: String) {
        stopRemoteWatcher()
        activeRemoteDevice = nil
        isPlaying = false
        isBuffering = false
        availableDevices.removeAll { $0.name == name }
        showToast("💻 \(name) отключился")
    }

    private func applyRemoteDeviceSnapshot(_ device: RemoteDevice, serverTime: Double) {
        if activeRemoteDevice != device {
            activeRemoteDevice = device
        }
        let st = device.state
        if abs(remoteVolume - st.volume) > 0.005 {
            remoteVolume = st.volume
        }
        if !st.queue.isEmpty {
            syncLikedState(from: st.queue)
            if queue != st.queue {
                queue = st.queue
            }
            let newIdx = max(0, min(st.queueIndex, st.queue.count - 1))
            if currentIndex != newIdx {
                currentIndex = newIdx
            }
        }
        if let tr = st.track {
            syncLikedState(from: [tr])
            if currentTrack != tr {
                currentTrack = tr
            }
        }
        setPlaying(st.isPlaying)
        setBuffering(st.isBuffering)
        if activeWaveMode != st.activeWaveMode {
            activeWaveMode = st.activeWaveMode
        }
        let effDuration = st.duration > 0 ? st.duration : Double(st.track?.durationS ?? 0)
        if abs(progressStore.duration - effDuration) > 0.25 {
            progressStore.duration = effDuration
        }
        let lag = (st.isPlaying && serverTime > 0 && st.updatedAt > 0)
            ? max(0, min(serverTime - st.updatedAt, 15.0))
            : 0
        let estPos = min(max(effDuration, st.position + lag), st.position + lag)
        if abs(progressStore.currentTime - estPos) > 0.25 {
            progressStore.currentTime = estPos
        }
        lastRemoteBasePos = estPos
        lastRemoteUpdatedAt = Date()
    }

    private func startRemoteWatcher(deviceId: String) {
        stopRemoteWatcher()

        remoteTickTask = Task { @MainActor [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 500_000_000)
                guard let self, self.activeRemoteDevice != nil else { break }
                if self.isPlaying && !self.isBuffering {
                    let elapsed = Date().timeIntervalSince(self.lastRemoteUpdatedAt)
                    let nextPos = self.lastRemoteBasePos + max(0, elapsed)
                    self.currentTime = self.duration > 0 ? min(self.duration, nextPos) : nextPos
                }
            }
        }

        remoteWatchTask = Task { @MainActor [weak self] in
            var missedPolls = 0
            while !Task.isCancelled {
                guard let self, let apiClient = self.apiClient,
                      let cur = self.activeRemoteDevice, cur.deviceId == deviceId else { break }
                do {
                    let resp = try await apiClient.fetchConnectDevices(waitVersion: self.connectVersion, timeout: 15)
                    if Task.isCancelled { break }
                    self.connectVersion = max(self.connectVersion, resp.version)
                    self.availableDevices = resp.devices
                    if let updated = resp.devices.first(where: { $0.deviceId == deviceId }) {
                        missedPolls = 0
                        self.applyRemoteDeviceSnapshot(updated, serverTime: resp.serverTime)
                    } else {
                        missedPolls += 1
                        if missedPolls >= 2 {
                            self.handleRemoteOffline(cur.name)
                            break
                        }
                        try? await Task.sleep(nanoseconds: 1_500_000_000)
                    }
                } catch {
                    if Task.isCancelled { break }
                    missedPolls += 1
                    try? await Task.sleep(nanoseconds: 2_500_000_000)
                }
            }
        }
    }

    private func stopRemoteWatcher() {
        remoteWatchTask?.cancel()
        remoteWatchTask = nil
        remoteTickTask?.cancel()
        remoteTickTask = nil
        volumeDebounceTask?.cancel()
        volumeDebounceTask = nil
    }
}
