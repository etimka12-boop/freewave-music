import Foundation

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

@MainActor
final class OfflineManager: ObservableObject {
    @Published private(set) var downloadedTracks: [Track] = []
    @Published private(set) var offlinePlaylists: [OfflinePlaylistRecord] = []
    @Published private(set) var activeDownloads: Set<String> = []
    @Published private(set) var totalBytes: Int64 = 0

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
    private var batchTask: Task<Void, Never>?
    private var downloadedKeys: Set<String> = []

    private let baseDir: URL
    private let audioDir: URL
    private let coverDir: URL
    private let manifestURL: URL
    private let playlistsURL: URL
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

        try? FileManager.default.createDirectory(at: audioDir, withIntermediateDirectories: true)
        try? FileManager.default.createDirectory(at: coverDir, withIntermediateDirectories: true)
        excludeBaseFromBackup()
        loadManifest()
        loadPlaylists()
    }

    func isDownloaded(_ fp: String) -> Bool {
        downloadedKeys.contains(fp)
    }

    func isDownloading(_ fp: String) -> Bool {
        activeDownloads.contains(fp)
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

    @discardableResult
    func download(track: Track, apiClient: APIClient) async -> Bool {
        let key = track.uniqueKey
        guard !key.isEmpty, !activeDownloads.contains(key) else { return isDownloaded(key) }
        if isDownloaded(key) { return true }

        if apiClient.isPreviewMode {
            if !downloadedTracks.contains(where: { $0.uniqueKey == key }) {
                downloadedTracks.insert(track, at: 0)
                syncDownloadedKeys()
            }
            return true
        }
        guard let streamURL = apiClient.authenticatedURL(for: track.streamPath) else { return false }

        activeDownloads.insert(key)
        defer { activeDownloads.remove(key) }

        do {
            let (tmpURL, resp) = try await URLSession.shared.download(from: streamURL)
            if let http = resp as? HTTPURLResponse, http.statusCode >= 400 {
                try? FileManager.default.removeItem(at: tmpURL)
                return false
            }
            let mime = (resp as? HTTPURLResponse)?.value(forHTTPHeaderField: "Content-Type")?.lowercased() ?? ""
            let ext = mime.contains("mp4") || mime.contains("m4a") ? "m4a" : "mp3"
            let dest = audioDir.appendingPathComponent("\(key).\(ext)")
            try? FileManager.default.removeItem(at: dest)
            try FileManager.default.moveItem(at: tmpURL, to: dest)

            let targetBR = qualityMode.targetBitRate
            if targetBR > 0 {
                let m4aDest = audioDir.appendingPathComponent("\(key).m4a")
                _ = await AudioTranscoder.transcodeToAACIfBeneficial(
                    sourceURL: dest,
                    destM4AURL: m4aDest,
                    targetBitRate: targetBR
                )
            }

            if let covURL = apiClient.authenticatedURL(for: track.coverProxyPath) {
                if let (covData, _) = try? await URLSession.shared.data(from: covURL), covData.count > 256 {
                    try? covData.write(to: coverDir.appendingPathComponent("\(key).jpg"))
                    Self.markLocalCoverSaved(key)
                }
            }

            if !downloadedTracks.contains(where: { $0.uniqueKey == key }) {
                downloadedTracks.insert(track, at: 0)
                syncDownloadedKeys()
            }
            saveManifest()
            recalcSize()
            return true
        } catch {
            return false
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

        batchTask = Task {
            defer {
                self.batchTitle = nil
                self.batchPlaylistId = nil
                self.batchCurrentTrackName = ""
            }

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

            guard !Task.isCancelled, !allTracks.isEmpty else { return }

            self.batchTotal = allTracks.count
            let rec = OfflinePlaylistRecord(
                id: resolvedPlaylist.id,
                title: resolvedPlaylist.title,
                source: isFavorites ? "favorites" : resolvedPlaylist.source,
                covers: resolvedPlaylist.covers,
                trackKeys: allTracks.map(\.uniqueKey),
                savedAt: Date()
            )
            upsertOfflinePlaylist(rec)

            var doneCount = 0
            for track in allTracks {
                if Task.isCancelled { break }
                self.batchCurrentTrackName = "\(track.artist) — \(track.title)"
                if isDownloaded(track.uniqueKey) {
                    doneCount += 1
                    self.batchCompleted = doneCount
                    continue
                }
                if apiClient.isPreviewMode {
                    try? await Task.sleep(nanoseconds: 120_000_000)
                }
                _ = await download(track: track, apiClient: apiClient)
                doneCount += 1
                self.batchCompleted = doneCount
            }

            if !Task.isCancelled {
                onComplete?(doneCount)
            }
        }
    }

    func cancelBatch() {
        batchTask?.cancel()
        batchTask = nil
        batchTitle = nil
        batchPlaylistId = nil
        batchCurrentTrackName = ""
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
        if let data = try? JSONEncoder().encode(downloadedTracks) {
            try? data.write(to: manifestURL, options: .atomic)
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
    }

    private func savePlaylists() {
        if let data = try? JSONEncoder().encode(offlinePlaylists) {
            try? data.write(to: playlistsURL, options: .atomic)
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
