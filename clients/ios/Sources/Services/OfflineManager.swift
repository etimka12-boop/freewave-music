import Foundation
import UIKit

struct OfflinePlaylistRecord: Codable, Identifiable, Equatable {
    let id: Int
    let title: String
    let source: String
    let covers: [String]
    var trackKeys: [String]
    let savedAt: Date

    func toSummary() -> PlaylistSummary {
        PlaylistSummary(
            id: id,
            title: title,
            source: source,
            totalCount: trackKeys.count,
            covers: covers
        )
    }
}

private struct PendingDownloadItem: Codable, Equatable {
    let track: Track
    var streamURL: String
    let coverURL: String?
    var attempts: Int
    let isManual: Bool
}

private struct OfflineBatchMeta: Codable, Equatable {
    let title: String
    let playlistId: Int?
    let total: Int
    var completed: Int
    var succeeded: Int
}

private final class BackgroundDownloadBridge: NSObject, URLSessionDownloadDelegate {
    let sessionIdentifier: String
    private let audioDir: URL
    private weak var manager: OfflineManager?
    private let lock = NSLock()
    private var movedFiles: [Int: String] = [:]
    private var statusErrors: [Int: Int] = [:]
    private var systemCompletionHandler: (() -> Void)?

    lazy var session: URLSession = {
        let cfg = URLSessionConfiguration.background(withIdentifier: sessionIdentifier)
        cfg.isDiscretionary = false
        cfg.sessionSendsLaunchEvents = true
        cfg.waitsForConnectivity = true
        cfg.allowsCellularAccess = true
        cfg.timeoutIntervalForRequest = 65
        cfg.timeoutIntervalForResource = 300
        cfg.httpMaximumConnectionsPerHost = 3
        return URLSession(configuration: cfg, delegate: self, delegateQueue: nil)
    }()

    init(audioDir: URL, sessionIdentifier: String, manager: OfflineManager) {
        self.audioDir = audioDir
        self.sessionIdentifier = sessionIdentifier
        self.manager = manager
        super.init()
    }

    func storeSystemCompletionHandler(_ handler: @escaping () -> Void) {
        lock.lock()
        systemCompletionHandler = handler
        lock.unlock()
    }

    private func detectExt(fileURL: URL, mimeType: String) -> String {
        let lowMime = mimeType.lowercased()
        if lowMime.contains("mp4") || lowMime.contains("m4a") || lowMime.contains("aac") {
            return "m4a"
        }
        if let fh = try? FileHandle(forReadingFrom: fileURL) {
            let head = (try? fh.read(upToCount: 12)) ?? Data()
            try? fh.close()
            if head.count >= 8, String(data: head[4..<8], encoding: .ascii) == "ftyp" {
                return "m4a"
            }
        }
        return "mp3"
    }

    func urlSession(
        _ session: URLSession,
        downloadTask: URLSessionDownloadTask,
        didFinishDownloadingTo location: URL
    ) {
        let key = downloadTask.taskDescription ?? ""
        let tid = downloadTask.taskIdentifier
        if let http = downloadTask.response as? HTTPURLResponse, http.statusCode >= 400 {
            lock.lock()
            statusErrors[tid] = http.statusCode
            lock.unlock()
            try? FileManager.default.removeItem(at: location)
            return
        }
        let sz = (try? location.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0
        guard !key.isEmpty, sz > 4096 else {
            lock.lock()
            statusErrors[tid] = -1
            lock.unlock()
            try? FileManager.default.removeItem(at: location)
            return
        }

        let mime = (downloadTask.response as? HTTPURLResponse)?.value(forHTTPHeaderField: "Content-Type") ?? ""
        let ext = detectExt(fileURL: location, mimeType: mime)
        let dest = audioDir.appendingPathComponent("\(key).\(ext)")
        do {
            for oldExt in ["mp3", "m4a"] where oldExt != ext {
                try? FileManager.default.removeItem(at: audioDir.appendingPathComponent("\(key).\(oldExt)"))
            }
            try? FileManager.default.removeItem(at: dest)
            try FileManager.default.moveItem(at: location, to: dest)
            lock.lock()
            movedFiles[tid] = ext
            lock.unlock()
        } catch {
            lock.lock()
            statusErrors[tid] = -2
            lock.unlock()
            try? FileManager.default.removeItem(at: location)
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        let tid = task.taskIdentifier
        let key = task.taskDescription ?? ""
        lock.lock()
        let movedExt = movedFiles.removeValue(forKey: tid)
        let statusErr = statusErrors.removeValue(forKey: tid)
        lock.unlock()

        Task { @MainActor [weak manager] in
            manager?.handleBackgroundTaskCompletion(
                taskIdentifier: tid,
                key: key,
                movedExt: movedExt,
                statusError: statusErr,
                error: error
            )
        }
    }

    func urlSessionDidFinishEvents(forBackgroundURLSession session: URLSession) {
        lock.lock()
        let handler = systemCompletionHandler
        systemCompletionHandler = nil
        lock.unlock()
        if let handler {
            DispatchQueue.main.async {
                handler()
            }
        }
    }
}

@MainActor
final class OfflineManager: ObservableObject {
    static let shared = OfflineManager()

    @Published private(set) var downloadedTracks: [Track] = []
    @Published private(set) var offlinePlaylists: [OfflinePlaylistRecord] = []
    @Published private(set) var activeDownloads: Set<String> = []
    @Published private(set) var totalBytes: Int64 = 0
    @Published private(set) var offlineFavoritesCount: Int = 0

    // Batch download progress
    @Published private(set) var batchTitle: String?
    @Published private(set) var batchPlaylistId: Int?
    @Published private(set) var batchTotal: Int = 0
    @Published private(set) var batchCompleted: Int = 0
    @Published private(set) var batchCurrentTrackName: String = ""

    // Storage optimization
    @Published var qualityMode: OfflineQualityMode {
        didSet {
            UserDefaults.standard.set(qualityMode.rawValue, forKey: Self.qualityModeKey)
        }
    }
    @Published private(set) var isOptimizingStorage: Bool = false
    @Published private(set) var optimizeStatusText: String?

    var isBatchDownloading: Bool { batchTitle != nil }

    private static let qualityModeKey = "hm.offline.qualityMode"
    private static let maxConcurrentDownloads = 3

    private var batchResolveTask: Task<Void, Never>?
    private var batchOnComplete: ((Int) -> Void)?
    private var downloadedKeys: Set<String> = []
    private var pendingKeys: Set<String> = []
    private let persistQueue = DispatchQueue(label: "com.freewave.music.offline.persist", qos: .utility)

    private var pendingQueue: [PendingDownloadItem] = []
    private var inFlightKeys: [String: Int] = [:] // uniqueKey -> URLSessionTask.taskIdentifier
    private var singleWaiters: [String: [CheckedContinuation<Bool, Never>]] = [:]
    private var batchMeta: OfflineBatchMeta?
    private var bgTaskId: UIBackgroundTaskIdentifier = .invalid
    private var hasInitializedSession = false

    private let baseDir: URL
    private let audioDir: URL
    private let coverDir: URL
    private let manifestURL: URL
    private let playlistsURL: URL
    private let pendingQueueURL: URL
    private let batchMetaURL: URL
    private var bgBridge: BackgroundDownloadBridge?

    private static var staticCoverDir: URL?
    private static var knownCoverKeys: Set<String> = []
    private static var missingCoverKeys: Set<String> = []

    static func cachedLocalCoverURL(for fp: String) -> URL? {
        guard !fp.isEmpty, let dir = staticCoverDir else { return nil }
        let p = dir.appendingPathComponent("\(fp).jpg")
        if knownCoverKeys.contains(fp) { return p }
        if missingCoverKeys.contains(fp) { return nil }
        if FileManager.default.fileExists(atPath: p.path) {
            knownCoverKeys.insert(fp)
            return p
        }
        missingCoverKeys.insert(fp)
        return nil
    }

    init() {
        let rawMode = UserDefaults.standard.string(forKey: Self.qualityModeKey) ?? OfflineQualityMode.original.rawValue
        self.qualityMode = OfflineQualityMode(rawValue: rawMode) ?? .original

        let appSupport = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? FileManager.default.temporaryDirectory
        self.baseDir = appSupport.appendingPathComponent("FreeWaveOffline", isDirectory: true)
        self.audioDir = baseDir.appendingPathComponent("audio", isDirectory: true)
        self.coverDir = baseDir.appendingPathComponent("covers", isDirectory: true)
        Self.staticCoverDir = coverDir
        self.manifestURL = baseDir.appendingPathComponent("manifest.json")
        self.playlistsURL = baseDir.appendingPathComponent("playlists.json")
        self.pendingQueueURL = baseDir.appendingPathComponent("pending_queue.json")
        self.batchMetaURL = baseDir.appendingPathComponent("batch_meta.json")

        try? FileManager.default.createDirectory(at: audioDir, withIntermediateDirectories: true)
        try? FileManager.default.createDirectory(at: coverDir, withIntermediateDirectories: true)
        excludeBaseFromBackup()
        loadManifest()
        loadPlaylists()
        loadPendingState()
        ensureBackgroundSessionAttached()
    }

    private func ensureBackgroundSessionAttached() {
        guard !hasInitializedSession else { return }
        hasInitializedSession = true
        let bid = "\(Bundle.main.bundleIdentifier ?? "com.freewave.music").offline.bg"
        let bridge = BackgroundDownloadBridge(audioDir: audioDir, sessionIdentifier: bid, manager: self)
        self.bgBridge = bridge
        let session = bridge.session
        session.getAllTasks { [weak self] tasks in
            Task { @MainActor [weak self] in
                guard let self else { return }
                var activeMap: [String: Int] = [:]
                for t in tasks where t.state == .running || t.state == .suspended {
                    if let key = t.taskDescription, !key.isEmpty {
                        activeMap[key] = t.taskIdentifier
                    }
                }
                for (k, tid) in activeMap where self.inFlightKeys[k] == nil {
                    self.inFlightKeys[k] = tid
                    self.activeDownloads.insert(k)
                }
                self.pumpQueue()
            }
        }
    }

    func handleBackgroundSessionEvents(identifier: String, completionHandler: @escaping () -> Void) {
        ensureBackgroundSessionAttached()
        guard let bridge = bgBridge, bridge.sessionIdentifier == identifier else {
            completionHandler()
            return
        }
        bridge.storeSystemCompletionHandler(completionHandler)
        _ = bridge.session
    }

    func resumePendingIfNeeded() {
        ensureBackgroundSessionAttached()
        pumpQueue()
    }

    func isDownloaded(_ fp: String) -> Bool {
        downloadedKeys.contains(fp)
    }

    func isDownloading(_ fp: String) -> Bool {
        activeDownloads.contains(fp) || pendingKeys.contains(fp)
    }

    func downloadedCount(in tracks: [Track]) -> Int {
        tracks.filter { isDownloaded($0.uniqueKey) }.count
    }

    func areAllDownloaded(_ tracks: [Track]) -> Bool {
        !tracks.isEmpty && tracks.allSatisfy { isDownloaded($0.uniqueKey) }
    }

    func tracksForOfflinePlaylist(_ rec: OfflinePlaylistRecord) -> [Track] {
        let byKey = Dictionary(downloadedTracks.map { ($0.uniqueKey, $0) }, uniquingKeysWith: { first, _ in first })
        return rec.trackKeys.compactMap { byKey[$0] }
    }

    func offlineTracks(for playlist: PlaylistSummary, isFavorites: Bool) -> [Track] {
        let rec: OfflinePlaylistRecord? = if isFavorites {
            offlinePlaylists.first(where: { $0.source == "favorites" })
        } else {
            offlinePlaylists.first(where: { $0.id == playlist.id && $0.source == playlist.source })
                ?? (playlist.id > 0 ? offlinePlaylists.first(where: { $0.id == playlist.id }) : nil)
        }
        var result = rec.map { tracksForOfflinePlaylist($0) } ?? []
        if isFavorites {
            var seen = Set(result.map(\.uniqueKey))
            for t in downloadedTracks where t.liked && !seen.contains(t.uniqueKey) {
                seen.insert(t.uniqueKey)
                result.append(t)
            }
        }
        return result
    }

    func updateTrackLiked(key: String, liked: Bool) {
        guard let idx = downloadedTracks.firstIndex(where: { $0.uniqueKey == key }),
              downloadedTracks[idx].liked != liked else { return }
        downloadedTracks[idx].liked = liked
        saveManifest()
    }

    private func syncDownloadedKeys() {
        downloadedKeys = Set(downloadedTracks.map(\.uniqueKey))
        updateOfflineFavoritesCount()
    }

    private func syncPendingKeys() {
        pendingKeys = Set(pendingQueue.map { $0.track.uniqueKey })
    }

    private func updateOfflineFavoritesCount() {
        let rec = offlinePlaylists.first(where: { $0.source == "favorites" })
        var keys = Set<String>()
        if let rec {
            for k in rec.trackKeys where downloadedKeys.contains(k) {
                keys.insert(k)
            }
        }
        for t in downloadedTracks where t.liked {
            keys.insert(t.uniqueKey)
        }
        if offlineFavoritesCount != keys.count {
            offlineFavoritesCount = keys.count
        }
    }

    func localAudioURL(for fp: String) -> URL? {
        for ext in ["mp3", "m4a"] {
            let p = audioDir.appendingPathComponent("\(fp).\(ext)")
            if FileManager.default.fileExists(atPath: p.path) {
                return p
            }
        }
        return nil
    }

    func localCoverURL(for fp: String) -> URL? {
        guard !fp.isEmpty else { return nil }
        let p = coverDir.appendingPathComponent("\(fp).jpg")
        if Self.knownCoverKeys.contains(fp) { return p }
        if FileManager.default.fileExists(atPath: p.path) {
            Self.missingCoverKeys.remove(fp)
            Self.knownCoverKeys.insert(fp)
            return p
        }
        return nil
    }

    static func markLocalCoverSaved(_ fp: String) {
        guard !fp.isEmpty else { return }
        missingCoverKeys.remove(fp)
        knownCoverKeys.insert(fp)
    }

    static func clearLocalCoverCache(fp: String? = nil) {
        if let fp {
            knownCoverKeys.remove(fp)
            missingCoverKeys.insert(fp)
        } else {
            knownCoverKeys.removeAll()
            missingCoverKeys.removeAll()
        }
    }

    private func urlWithRetryFlag(_ rawURL: String) -> String {
        guard var comps = URLComponents(string: rawURL) else { return rawURL }
        var qi = comps.queryItems ?? []
        if !qi.contains(where: { $0.name == "retry" }) {
            qi.append(URLQueryItem(name: "retry", value: "1"))
            comps.queryItems = qi
        }
        return comps.url?.absoluteString ?? rawURL
    }

    @discardableResult
    func download(track: Track, apiClient: APIClient) async -> Bool {
        let key = track.uniqueKey
        guard !key.isEmpty else { return false }
        if isDownloaded(key) { return true }

        if apiClient.isPreviewMode {
            activeDownloads.insert(key)
            defer { activeDownloads.remove(key) }
            try? await Task.sleep(nanoseconds: 80_000_000)
            if !downloadedTracks.contains(where: { $0.uniqueKey == key }) {
                downloadedTracks.insert(track, at: 0)
                syncDownloadedKeys()
            }
            return true
        }

        guard let rawStreamURL = apiClient.authenticatedURL(for: track.streamPath) else { return false }
        let retryStreamStr = urlWithRetryFlag(rawStreamURL.absoluteString)
        let coverStr = apiClient.authenticatedURL(for: track.coverProxyPath)?.absoluteString

        return await withCheckedContinuation { cont in
            singleWaiters[key, default: []].append(cont)
            if let existingIdx = pendingQueue.firstIndex(where: { $0.track.uniqueKey == key }) {
                if !pendingQueue[existingIdx].isManual {
                    var item = pendingQueue.remove(at: existingIdx)
                    item.streamURL = retryStreamStr
                    pendingQueue.insert(item, at: 0)
                    savePendingState()
                }
            } else {
                let item = PendingDownloadItem(
                    track: track,
                    streamURL: retryStreamStr,
                    coverURL: coverStr,
                    attempts: 0,
                    isManual: true
                )
                pendingQueue.insert(item, at: 0)
                savePendingState()
            }
            activeDownloads.insert(key)
            pumpQueue()
        }
    }

    func downloadPlaylist(
        playlist: PlaylistSummary,
        preloadedTracks: [Track]? = nil,
        isFavorites: Bool = false,
        apiClient: APIClient,
        onComplete: ((Int) -> Void)? = nil
    ) {
        cancelBatch()
        batchTitle = playlist.title
        batchPlaylistId = playlist.id
        batchCompleted = 0
        batchTotal = max(1, preloadedTracks?.count ?? playlist.totalCount)
        batchCurrentTrackName = "Получаю список треков..."
        batchOnComplete = onComplete

        batchResolveTask = Task {
            var resolvedPlaylist = playlist
            var allTracks: [Track] = []

            if let preloadedTracks, !preloadedTracks.isEmpty, preloadedTracks.count >= playlist.totalCount {
                allTracks = preloadedTracks
            } else {
                do {
                    if isFavorites {
                        allTracks = try await apiClient.fetchAllFavorites()
                    } else if playlist.id > 0 {
                        let (meta, list) = try await apiClient.fetchAllPlaylistTracks(playlistId: playlist.id)
                        resolvedPlaylist = meta
                        allTracks = list
                    } else {
                        allTracks = preloadedTracks ?? []
                    }
                } catch {
                    allTracks = preloadedTracks ?? []
                }
            }

            guard !Task.isCancelled else { return }
            guard !allTracks.isEmpty else {
                self.finishBatchIfIdle(cancelled: true)
                return
            }

            let rec = OfflinePlaylistRecord(
                id: resolvedPlaylist.id,
                title: resolvedPlaylist.title,
                source: isFavorites ? "favorites" : resolvedPlaylist.source,
                covers: resolvedPlaylist.covers,
                trackKeys: allTracks.map(\.uniqueKey),
                savedAt: Date()
            )
            upsertOfflinePlaylist(rec)

            if apiClient.isPreviewMode {
                self.batchTotal = allTracks.count
                var doneCount = 0
                for track in allTracks {
                    if Task.isCancelled { break }
                    self.batchCurrentTrackName = "\(track.artist) — \(track.title)"
                    if !isDownloaded(track.uniqueKey) {
                        try? await Task.sleep(nanoseconds: 120_000_000)
                        _ = await download(track: track, apiClient: apiClient)
                    }
                    doneCount += 1
                    self.batchCompleted = doneCount
                }
                let cb = self.batchOnComplete
                self.finishBatchIfIdle(cancelled: Task.isCancelled)
                if !Task.isCancelled { cb?(doneCount) }
                return
            }

            let alreadyDone = allTracks.filter { isDownloaded($0.uniqueKey) }.count
            self.batchTotal = allTracks.count
            self.batchCompleted = alreadyDone
            let meta = OfflineBatchMeta(
                title: resolvedPlaylist.title,
                playlistId: resolvedPlaylist.id,
                total: allTracks.count,
                completed: alreadyDone,
                succeeded: alreadyDone
            )
            self.batchMeta = meta

            var existingKeys = Set(self.pendingQueue.map { $0.track.uniqueKey })
            for track in allTracks {
                let k = track.uniqueKey
                if k.isEmpty || isDownloaded(k) || existingKeys.contains(k) { continue }
                guard let rawStreamURL = apiClient.authenticatedURL(for: track.streamPath) else { continue }
                let coverStr = apiClient.authenticatedURL(for: track.coverProxyPath)?.absoluteString
                self.pendingQueue.append(
                    PendingDownloadItem(
                        track: track,
                        streamURL: rawStreamURL.absoluteString,
                        coverURL: coverStr,
                        attempts: 0,
                        isManual: false
                    )
                )
                existingKeys.insert(k)
            }
            self.savePendingState()
            if self.pendingQueue.isEmpty && self.inFlightKeys.isEmpty {
                let cb = self.batchOnComplete
                self.finishBatchIfIdle(cancelled: false)
                cb?(alreadyDone)
            } else {
                self.pumpQueue()
            }
        }
    }

    func cancelBatch() {
        batchResolveTask?.cancel()
        batchResolveTask = nil
        let batchKeys = Set(pendingQueue.filter { !$0.isManual }.map { $0.track.uniqueKey })
        pendingQueue.removeAll { !$0.isManual }
        let cancelTids = batchKeys.compactMap { inFlightKeys[$0] }
        for k in batchKeys where singleWaiters[k] == nil {
            inFlightKeys.removeValue(forKey: k)
            activeDownloads.remove(k)
        }
        if !cancelTids.isEmpty, let session = bgBridge?.session {
            session.getAllTasks { tasks in
                for t in tasks where cancelTids.contains(t.taskIdentifier) {
                    t.cancel()
                }
            }
        }
        finishBatchIfIdle(cancelled: true)
        savePendingState()
    }

    private func finishBatchIfIdle(cancelled: Bool) {
        batchTitle = nil
        batchPlaylistId = nil
        batchCurrentTrackName = ""
        batchMeta = nil
        batchOnComplete = nil
        savePendingState()
        if pendingQueue.isEmpty && inFlightKeys.isEmpty {
            endBackgroundAssertionIfNeeded()
        }
    }

    private func beginBackgroundAssertionIfNeeded() {
        guard bgTaskId == .invalid else { return }
        bgTaskId = UIApplication.shared.beginBackgroundTask(withName: "FreeWaveOfflineQueue") { [weak self] in
            Task { @MainActor [weak self] in
                self?.endBackgroundAssertionIfNeeded()
            }
        }
    }

    private func endBackgroundAssertionIfNeeded() {
        guard bgTaskId != .invalid else { return }
        let id = bgTaskId
        bgTaskId = .invalid
        UIApplication.shared.endBackgroundTask(id)
    }

    private func pumpQueue() {
        ensureBackgroundSessionAttached()
        guard let session = bgBridge?.session else { return }

        // Prune items already saved on disk
        var removedAny = false
        pendingQueue.removeAll { item in
            let k = item.track.uniqueKey
            if isDownloaded(k) {
                removedAny = true
                resolveSingleWaiters(k, ok: true)
                return true
            }
            return false
        }
        if removedAny {
            savePendingState()
        }

        if !pendingQueue.isEmpty {
            beginBackgroundAssertionIfNeeded()
            if let firstBatch = pendingQueue.first(where: { !$0.isManual }) {
                batchCurrentTrackName = "\(firstBatch.track.artist) — \(firstBatch.track.title)"
            }
        }

        for item in pendingQueue {
            if inFlightKeys.count >= Self.maxConcurrentDownloads { break }
            let key = item.track.uniqueKey
            if inFlightKeys[key] != nil { continue }
            guard let url = URL(string: item.streamURL) else { continue }
            var req = URLRequest(url: url)
            req.timeoutInterval = 65
            let task = session.downloadTask(with: req)
            task.taskDescription = key
            inFlightKeys[key] = task.taskIdentifier
            activeDownloads.insert(key)
            task.resume()
        }

        if pendingQueue.isEmpty && inFlightKeys.isEmpty {
            if var meta = batchMeta {
                let done = meta.succeeded
                let cb = batchOnComplete
                meta.completed = meta.total
                finishBatchIfIdle(cancelled: false)
                cb?(done)
            } else {
                endBackgroundAssertionIfNeeded()
            }
        }
    }

    fileprivate func handleBackgroundTaskCompletion(
        taskIdentifier: Int,
        key: String,
        movedExt: String?,
        statusError: Int?,
        error: Error?
    ) {
        let resolvedKey: String
        if !key.isEmpty {
            resolvedKey = key
        } else {
            resolvedKey = inFlightKeys.first(where: { $0.value == taskIdentifier })?.key ?? ""
        }
        guard !resolvedKey.isEmpty else {
            pumpQueue()
            return
        }

        inFlightKeys.removeValue(forKey: resolvedKey)
        let queueIdx = pendingQueue.firstIndex(where: { $0.track.uniqueKey == resolvedKey })
        let itemOpt = queueIdx.map { pendingQueue[$0] }

        if let movedExt {
            if let idx = queueIdx {
                pendingQueue.remove(at: idx)
            }
            activeDownloads.remove(resolvedKey)
            if let item = itemOpt {
                if !downloadedTracks.contains(where: { $0.uniqueKey == resolvedKey }) {
                    downloadedTracks.insert(item.track, at: 0)
                    syncDownloadedKeys()
                }
                if !item.isManual, var meta = batchMeta {
                    meta.completed = min(meta.total, meta.completed + 1)
                    meta.succeeded += 1
                    batchMeta = meta
                    batchCompleted = meta.completed
                }
                let targetBR = qualityMode.targetBitRate
                let covURLStr = item.coverURL
                let destAudio = audioDir.appendingPathComponent("\(resolvedKey).\(movedExt)")
                let destM4A = audioDir.appendingPathComponent("\(resolvedKey).m4a")
                let covFile = coverDir.appendingPathComponent("\(resolvedKey).jpg")
                Task { [weak self] in
                    if targetBR > 0 {
                        _ = await AudioTranscoder.transcodeToAACIfBeneficial(
                            sourceURL: destAudio,
                            destM4AURL: destM4A,
                            targetBitRate: targetBR
                        )
                    }
                    if let covURLStr, let covURL = URL(string: covURLStr),
                       let (covData, _) = try? await URLSession.shared.data(from: covURL),
                       covData.count > 256 {
                        try? covData.write(to: covFile)
                        Self.markLocalCoverSaved(resolvedKey)
                    }
                    await MainActor.run {
                        self?.recalcSize()
                    }
                }
            }
            saveManifest()
            savePendingState()
            recalcSize()
            resolveSingleWaiters(resolvedKey, ok: true)
            pumpQueue()
            return
        }

        // Handle failure / retry
        let nsErr = error as NSError?
        let isCancelled = (nsErr?.domain == NSURLErrorDomain && nsErr?.code == NSURLErrorCancelled)
        let _ = statusError
        if !isCancelled, var item = itemOpt, item.attempts < 2 {
            if let idx = queueIdx {
                pendingQueue.remove(at: idx)
            }
            item.attempts += 1
            item.streamURL = urlWithRetryFlag(item.streamURL)
            if item.isManual {
                pendingQueue.insert(item, at: 0)
            } else {
                pendingQueue.append(item)
            }
            savePendingState()
            Task { @MainActor [weak self] in
                try? await Task.sleep(nanoseconds: 1_200_000_000)
                self?.pumpQueue()
            }
            return
        }

        if let idx = queueIdx {
            pendingQueue.remove(at: idx)
        }
        activeDownloads.remove(resolvedKey)
        if let item = itemOpt, !item.isManual, var meta = batchMeta {
            meta.completed = min(meta.total, meta.completed + 1)
            batchMeta = meta
            batchCompleted = meta.completed
        }
        savePendingState()
        resolveSingleWaiters(resolvedKey, ok: false)
        pumpQueue()
    }

    private func resolveSingleWaiters(_ key: String, ok: Bool) {
        guard let list = singleWaiters.removeValue(forKey: key) else { return }
        for cont in list {
            cont.resume(returning: ok)
        }
    }

    func removeOfflinePlaylist(id: Int) {
        offlinePlaylists.removeAll { $0.id == id }
        savePlaylists()
    }

    func remove(fingerprint key: String) {
        for ext in ["mp3", "m4a"] {
            try? FileManager.default.removeItem(at: audioDir.appendingPathComponent("\(key).\(ext)"))
        }
        try? FileManager.default.removeItem(at: coverDir.appendingPathComponent("\(key).jpg"))
        Self.clearLocalCoverCache(fp: key)
        downloadedTracks.removeAll { $0.uniqueKey == key }
        syncDownloadedKeys()
        saveManifest()
        recalcSize()
    }

    func clearAll() {
        cancelBatch()
        pendingQueue.removeAll()
        let allTids = Array(inFlightKeys.values)
        inFlightKeys.removeAll()
        activeDownloads.removeAll()
        if !allTids.isEmpty, let session = bgBridge?.session {
            session.getAllTasks { tasks in
                for t in tasks where allTids.contains(t.taskIdentifier) {
                    t.cancel()
                }
            }
        }
        for k in Array(singleWaiters.keys) {
            resolveSingleWaiters(k, ok: false)
        }
        savePendingState()

        for t in downloadedTracks {
            for ext in ["mp3", "m4a"] {
                try? FileManager.default.removeItem(at: audioDir.appendingPathComponent("\(t.uniqueKey).\(ext)"))
            }
            try? FileManager.default.removeItem(at: coverDir.appendingPathComponent("\(t.uniqueKey).jpg"))
        }
        downloadedTracks.removeAll()
        Self.clearLocalCoverCache()
        syncDownloadedKeys()
        offlinePlaylists.removeAll()
        saveManifest()
        savePlaylists()
        recalcSize()
    }

    var formattedTotalSize: String {
        ByteCountFormatter.string(fromByteCount: totalBytes, countStyle: .file)
    }

    @discardableResult
    func optimizeExistingDownloads() async -> (converted: Int, savedBytes: Int64) {
        guard !isOptimizingStorage else { return (0, 0) }
        let targetBR = qualityMode.targetBitRate
        guard targetBR > 0, !downloadedTracks.isEmpty else { return (0, 0) }

        isOptimizingStorage = true
        optimizeStatusText = "Подготовка..."
        defer {
            isOptimizingStorage = false
            optimizeStatusText = nil
            recalcSize()
        }

        let snapshot = downloadedTracks
        var converted = 0
        var savedBytes: Int64 = 0

        for (index, track) in snapshot.enumerated() {
            if Task.isCancelled { break }
            optimizeStatusText = "Сжатие \(index + 1) из \(snapshot.count)..."
            guard let srcURL = localAudioURL(for: track.uniqueKey) else { continue }
            let beforeSize = (try? srcURL.resourceValues(forKeys: [.fileSizeKey]).fileSize).map(Int64.init) ?? 0
            let destM4A = audioDir.appendingPathComponent("\(track.uniqueKey).m4a")
            let ok = await AudioTranscoder.transcodeToAACIfBeneficial(
                sourceURL: srcURL,
                destM4AURL: destM4A,
                targetBitRate: targetBR
            )
            if ok {
                converted += 1
                let afterSize = (try? destM4A.resourceValues(forKeys: [.fileSizeKey]).fileSize).map(Int64.init) ?? beforeSize
                if beforeSize > afterSize {
                    savedBytes += (beforeSize - afterSize)
                }
                if converted % 5 == 0 {
                    recalcSize()
                }
            }
        }
        return (converted, savedBytes)
    }

    private func excludeBaseFromBackup() {
        var url = baseDir
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try? url.setResourceValues(values)
    }

    private func upsertOfflinePlaylist(_ rec: OfflinePlaylistRecord) {
        if let idx = offlinePlaylists.firstIndex(where: {
            (rec.source == "favorites" && $0.source == "favorites")
                || ($0.id == rec.id && $0.source == rec.source)
        }) {
            offlinePlaylists[idx] = rec
        } else {
            offlinePlaylists.insert(rec, at: 0)
        }
        savePlaylists()
    }

    private func loadManifest() {
        guard let data = try? Data(contentsOf: manifestURL),
              let items = try? JSONDecoder().decode([Track].self, from: data) else {
            downloadedTracks = []
            syncDownloadedKeys()
            recalcSize()
            return
        }
        downloadedTracks = items.filter { localAudioURL(for: $0.uniqueKey) != nil }
        syncDownloadedKeys()
        recalcSize()
    }

    private func saveManifest() {
        let snapshot = downloadedTracks
        let url = manifestURL
        persistQueue.async {
            if let data = try? JSONEncoder().encode(snapshot) {
                try? data.write(to: url, options: .atomic)
            }
        }
    }

    private func loadPendingState() {
        if let qData = try? Data(contentsOf: pendingQueueURL),
           let items = try? JSONDecoder().decode([PendingDownloadItem].self, from: qData) {
            pendingQueue = items.filter { !isDownloaded($0.track.uniqueKey) }
        } else {
            pendingQueue = []
        }
        syncPendingKeys()
        if let mData = try? Data(contentsOf: batchMetaURL),
           let meta = try? JSONDecoder().decode(OfflineBatchMeta.self, from: mData),
           pendingQueue.contains(where: { !$0.isManual }) {
            batchMeta = meta
            batchTitle = meta.title
            batchPlaylistId = meta.playlistId
            batchTotal = meta.total
            batchCompleted = meta.completed
        } else {
            batchMeta = nil
            try? FileManager.default.removeItem(at: batchMetaURL)
        }
    }

    private func savePendingState() {
        syncPendingKeys()
        let qSnapshot = pendingQueue
        let mSnapshot = batchMeta
        let qURL = pendingQueueURL
        let mURL = batchMetaURL
        persistQueue.async {
            if qSnapshot.isEmpty {
                try? FileManager.default.removeItem(at: qURL)
            } else if let data = try? JSONEncoder().encode(qSnapshot) {
                try? data.write(to: qURL, options: .atomic)
            }
            if let meta = mSnapshot, let data = try? JSONEncoder().encode(meta) {
                try? data.write(to: mURL, options: .atomic)
            } else {
                try? FileManager.default.removeItem(at: mURL)
            }
        }
    }

    private func loadPlaylists() {
        guard let data = try? Data(contentsOf: playlistsURL),
              let items = try? JSONDecoder().decode([OfflinePlaylistRecord].self, from: data) else {
            offlinePlaylists = []
            return
        }
        let favRecords = items.filter { $0.source == "favorites" }
        if favRecords.count > 1,
           let bestFav = favRecords.max(by: {
               ($0.trackKeys.count, $0.savedAt) < ($1.trackKeys.count, $1.savedAt)
           }) {
            var deduped: [OfflinePlaylistRecord] = []
            var keptFav = false
            for item in items {
                if item.source == "favorites" {
                    if !keptFav {
                        deduped.append(bestFav)
                        keptFav = true
                    }
                } else {
                    deduped.append(item)
                }
            }
            offlinePlaylists = deduped
            savePlaylists()
        } else {
            offlinePlaylists = items
        }
        updateOfflineFavoritesCount()
    }

    private func savePlaylists() {
        updateOfflineFavoritesCount()
        let snapshot = offlinePlaylists
        let url = playlistsURL
        persistQueue.async {
            if let data = try? JSONEncoder().encode(snapshot) {
                try? data.write(to: url, options: .atomic)
            }
        }
    }

    private func recalcSize() {
        var bytes: Int64 = 0
        for dir in [audioDir, coverDir] {
            if let urls = try? FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: [.fileSizeKey]) {
                for u in urls {
                    if let sz = try? u.resourceValues(forKeys: [.fileSizeKey]).fileSize {
                        bytes += Int64(sz)
                    }
                }
            }
        }
        totalBytes = bytes
    }
}
