import Foundation
import Network
import UIKit

@MainActor
final class APIClient: ObservableObject {
    static weak var shared: APIClient?

    @Published private(set) var isAuthenticated: Bool = false
    @Published private(set) var userName: String = ""
    @Published private(set) var userHandle: String = ""
    @Published private(set) var serverURL: String = ""
    @Published private(set) var serverAppName: String = ""
    @Published private(set) var serverBotUsername: String = ""
    @Published var isConnected: Bool = false
    @Published var lastStats: LibraryStats = .empty
    @Published var libraryRevision: Int = 0

    let isPreviewMode: Bool
    private(set) var previewData: PreviewDataPayload?

    private let embeddedBaseURL: String
    var baseURL: String { serverURL }
    private var sessionToken: String = ""
    private var isNetworkReachable: Bool = true
    private var consecutiveTransportFailures: Int = 0
    private let pathMonitor = NWPathMonitor()
    private let monitorQueue = DispatchQueue(label: "com.freewave.music.netmon")
    private let cachePersistQueue = DispatchQueue(label: "com.freewave.music.cache.persist", qos: .utility)

    private static let serverURLKey = "fw_server_url"
    private static let tokenKey = "fw_session_token"
    private static let nameKey = "fw_user_name"
    private static let handleKey = "fw_user_handle"

    private let session: URLSession = {
        let cfg = URLSessionConfiguration.default
        cfg.urlCache = URLCache(memoryCapacity: 32 * 1024 * 1024, diskCapacity: 150 * 1024 * 1024)
        cfg.requestCachePolicy = .useProtocolCachePolicy
        cfg.httpMaximumConnectionsPerHost = 12
        cfg.waitsForConnectivity = false
        cfg.timeoutIntervalForRequest = 25
        cfg.timeoutIntervalForResource = 90
        return URLSession(configuration: cfg)
    }()

    static func normalizeServerURL(_ raw: String) -> String {
        var cleaned = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        while cleaned.hasSuffix("/") { cleaned.removeLast() }
        guard !cleaned.isEmpty else { return "" }
        if !cleaned.lowercased().hasPrefix("http://") && !cleaned.lowercased().hasPrefix("https://") {
            let lower = cleaned.lowercased()
            let isLocal = lower.hasPrefix("localhost")
                || lower.hasPrefix("127.")
                || lower.hasPrefix("10.")
                || lower.hasPrefix("192.168.")
                || lower.hasPrefix("100.")
            cleaned = (isLocal ? "http://" : "https://") + cleaned
        }
        return cleaned
    }

    init() {
        let previewFlag = ProcessInfo.processInfo.arguments.contains("--ui-preview")
        self.isPreviewMode = previewFlag
        let rawBase = Bundle.main.object(forInfoDictionaryKey: "FreeWaveAPIBaseURL") as? String ?? ""
        let embedded = Self.normalizeServerURL(rawBase)
        self.embeddedBaseURL = embedded
        let savedBase = Self.normalizeServerURL(UserDefaults.standard.string(forKey: Self.serverURLKey) ?? "")
        let activeBase = savedBase.isEmpty ? embedded : savedBase
        self.serverURL = activeBase

        if previewFlag, let data = Self.loadPreviewBundle() {
            self.previewData = data
            self.isAuthenticated = true
            self.userName = "Alex"
            self.userHandle = "@listener"
            self.isConnected = true
            self.lastStats = data.stats
        } else {
            let tok = (KeychainHelper.load(for: Self.tokenKey) ?? "")
                .trimmingCharacters(in: .whitespacesAndNewlines)
            self.sessionToken = tok
            self.userName = KeychainHelper.load(for: Self.nameKey) ?? ""
            self.userHandle = KeychainHelper.load(for: Self.handleKey) ?? ""
            self.isAuthenticated = !tok.isEmpty && !activeBase.isEmpty
            self.isConnected = self.isAuthenticated
            startNetworkMonitor()
        }
        Self.shared = self
    }

    @discardableResult
    func setServerURL(_ raw: String) -> String {
        let norm = Self.normalizeServerURL(raw)
        if norm.isEmpty {
            UserDefaults.standard.removeObject(forKey: Self.serverURLKey)
            self.serverURL = embeddedBaseURL
        } else {
            UserDefaults.standard.set(norm, forKey: Self.serverURLKey)
            self.serverURL = norm
        }
        return self.serverURL
    }

    func fetchPublicInfo(for rawURL: String? = nil) async throws -> PublicInfoResponse {
        let target = Self.normalizeServerURL(rawURL ?? self.serverURL)
        guard !target.isEmpty, let url = URL(string: target + "/api/app/public_info") else {
            throw NSError(domain: "FreeWave", code: -1, userInfo: [NSLocalizedDescriptionKey: "Укажи корректный адрес сервера (https://...)"])
        }
        var req = URLRequest(url: url)
        req.httpMethod = "GET"
        req.timeoutInterval = 10
        let (data, resp) = try await session.data(for: req)
        guard let http = resp as? HTTPURLResponse, (200...299).contains(http.statusCode) else {
            throw NSError(domain: "FreeWave", code: -2, userInfo: [NSLocalizedDescriptionKey: "Сервер не отвечает — проверь адрес и порт"])
        }
        let parsed = try JSONDecoder().decode(PublicInfoResponse.self, from: data)
        guard parsed.ok else {
            throw NSError(domain: "FreeWave", code: -3, userInfo: [NSLocalizedDescriptionKey: "Сервер вернул некорректный ответ"])
        }
        _ = setServerURL(target)
        self.serverAppName = parsed.appName?.trimmingCharacters(in: .whitespacesAndNewlines) ?? "FreeWave"
        let botUser = (parsed.botUsername ?? "").trimmingCharacters(in: .whitespacesAndNewlines).trimmingCharacters(in: CharacterSet(charactersIn: "@"))
        self.serverBotUsername = botUser
        return parsed
    }

    private func startNetworkMonitor() {
        pathMonitor.pathUpdateHandler = { [weak self] path in
            let satisfied = (path.status == .satisfied)
            Task { @MainActor [weak self] in
                guard let self else { return }
                let wasDown = !self.isNetworkReachable || !self.isConnected
                self.isNetworkReachable = satisfied
                if !satisfied {
                    self.isConnected = false
                } else if wasDown && self.isAuthenticated {
                    await self.checkConnectionAndRecover()
                }
            }
        }
        pathMonitor.start(queue: monitorQueue)
    }

    func checkConnectionAndRecover() async {
        guard !isPreviewMode, isAuthenticated, isNetworkReachable else { return }
        let _: HealthResponse? = try? await requestJSON(
            path: "/api/app/health",
            method: "GET",
            timeoutInterval: 6,
            silent: true
        )
    }

    private static func loadPreviewBundle() -> PreviewDataPayload? {
        guard let url = Bundle.main.url(forResource: "PreviewData", withExtension: "json"),
              let data = try? Data(contentsOf: url) else {
            return nil
        }
        return try? JSONDecoder().decode(PreviewDataPayload.self, from: data)
    }

    func authenticatedURL(for pathOrURL: String) -> URL? {
        guard !pathOrURL.isEmpty, !baseURL.isEmpty else { return nil }
        let fullStr = pathOrURL.hasPrefix("http")
            ? pathOrURL
            : (baseURL + (pathOrURL.hasPrefix("/") ? "" : "/") + pathOrURL)
        guard var comps = URLComponents(string: fullStr) else { return nil }
        if !sessionToken.isEmpty {
            var items = comps.queryItems ?? []
            if !items.contains(where: { $0.name == "token" }) {
                items.append(URLQueryItem(name: "token", value: sessionToken))
            }
            comps.queryItems = items
        }
        return comps.url
    }

    private func persistSession(token: String, user: AppUserProfile) {
        self.sessionToken = token
        let cleanName = user.name.trimmingCharacters(in: .whitespacesAndNewlines)
        let rawHandle = user.username.trimmingCharacters(in: .whitespacesAndNewlines)
        let formattedHandle = rawHandle.isEmpty ? "" : (rawHandle.hasPrefix("@") ? rawHandle : "@\(rawHandle)")
        self.userName = cleanName.isEmpty ? "Слушатель" : cleanName
        self.userHandle = formattedHandle
        self.isAuthenticated = true
        self.isConnected = true
        KeychainHelper.save(token, for: Self.tokenKey)
        KeychainHelper.save(self.userName, for: Self.nameKey)
        KeychainHelper.save(self.userHandle, for: Self.handleKey)
    }

    private static func cacheFileURL(name: String) -> URL? {
        FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first?
            .appendingPathComponent(name)
    }

    func loadCachedHome() -> HomePayload? {
        guard !isPreviewMode,
              let url = Self.cacheFileURL(name: "hm_home_cache.json"),
              let data = try? Data(contentsOf: url) else {
            return nil
        }
        return try? JSONDecoder().decode(HomePayload.self, from: data)
    }

    func saveCachedHome(_ payload: HomePayload) {
        guard !isPreviewMode,
              let url = Self.cacheFileURL(name: "hm_home_cache.json") else {
            return
        }
        cachePersistQueue.async {
            if let data = try? JSONEncoder().encode(payload) {
                try? data.write(to: url, options: .atomic)
            }
        }
    }

    func loadCachedPlaylists() -> [PlaylistSummary]? {
        guard !isPreviewMode,
              let url = Self.cacheFileURL(name: "hm_playlists_cache.json"),
              let data = try? Data(contentsOf: url) else {
            return nil
        }
        return try? JSONDecoder().decode([PlaylistSummary].self, from: data)
    }

    func saveCachedPlaylists(_ list: [PlaylistSummary]) {
        guard !isPreviewMode,
              let url = Self.cacheFileURL(name: "hm_playlists_cache.json") else {
            return
        }
        cachePersistQueue.async {
            if let data = try? JSONEncoder().encode(list) {
                try? data.write(to: url, options: .atomic)
            }
        }
    }

    private static func playlistTracksCacheName(playlistId: Int, isFavorites: Bool) -> String {
        isFavorites ? "hm_pl_tracks_fav.json" : "hm_pl_tracks_\(playlistId).json"
    }

    func loadCachedPlaylistTracks(playlistId: Int, isFavorites: Bool) -> [Track]? {
        guard !isPreviewMode,
              let url = Self.cacheFileURL(name: Self.playlistTracksCacheName(playlistId: playlistId, isFavorites: isFavorites)),
              let data = try? Data(contentsOf: url) else {
            return nil
        }
        return try? JSONDecoder().decode([Track].self, from: data)
    }

    func saveCachedPlaylistTracks(_ tracks: [Track], playlistId: Int, isFavorites: Bool) {
        guard !isPreviewMode,
              let url = Self.cacheFileURL(name: Self.playlistTracksCacheName(playlistId: playlistId, isFavorites: isFavorites)) else {
            return
        }
        cachePersistQueue.async {
            if let data = try? JSONEncoder().encode(tracks) {
                try? data.write(to: url, options: .atomic)
            }
        }
    }

    private func clearLocalSession() {
        self.sessionToken = ""
        self.userName = ""
        self.userHandle = ""
        self.isAuthenticated = false
        self.isConnected = false
        KeychainHelper.delete(for: Self.tokenKey)
        KeychainHelper.delete(for: Self.nameKey)
        KeychainHelper.delete(for: Self.handleKey)
        if let u1 = Self.cacheFileURL(name: "hm_home_cache.json") {
            try? FileManager.default.removeItem(at: u1)
        }
        if let u2 = Self.cacheFileURL(name: "hm_playlists_cache.json") {
            try? FileManager.default.removeItem(at: u2)
        }
        if let cachesDir = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first,
           let urls = try? FileManager.default.contentsOfDirectory(at: cachesDir, includingPropertiesForKeys: nil) {
            for u in urls where u.lastPathComponent.hasPrefix("hm_pl_tracks_") && u.pathExtension == "json" {
                try? FileManager.default.removeItem(at: u)
            }
        }
    }

    private func consumerError(status: Int, data: Data? = nil) -> NSError {
        var serverMsg = ""
        if status >= 400 && status < 500 && status != 401 && status != 429,
           let data,
           let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
           let errStr = obj["error"] as? String {
            serverMsg = errStr.trimmingCharacters(in: .whitespacesAndNewlines)
        }
        let msg: String
        if !serverMsg.isEmpty {
            msg = serverMsg
        } else {
            switch status {
            case 401:
                msg = "Неверный или просроченный код"
            case 429:
                msg = "Слишком много попыток — подожди немного"
            default:
                msg = "Нет связи с медиатекой"
            }
        }
        return NSError(domain: "FreeWave", code: status, userInfo: [NSLocalizedDescriptionKey: msg])
    }

    func exchangeLoginCode(_ code: String) async throws {
        guard !baseURL.isEmpty else {
            throw consumerError(status: -1)
        }
        let devName = UIDevice.current.name
        let res: AuthExchangeResponse = try await requestJSON(
            path: "/api/app/auth/exchange",
            method: "POST",
            body: ["code": code, "device_name": devName],
            includeAuth: false
        )
        persistSession(token: res.token, user: res.user)
    }

    func refreshProfile() async {
        guard !isPreviewMode, isAuthenticated else { return }
        if let me: MeResponse = try? await requestJSON(path: "/api/app/me", method: "GET") {
            let cleanName = me.user.name.trimmingCharacters(in: .whitespacesAndNewlines)
            let rawHandle = me.user.username.trimmingCharacters(in: .whitespacesAndNewlines)
            let formatted = rawHandle.isEmpty ? "" : (rawHandle.hasPrefix("@") ? rawHandle : "@\(rawHandle)")
            self.userName = cleanName.isEmpty ? self.userName : cleanName
            self.userHandle = formatted
            if let st = me.stats {
                self.lastStats = st
            }
            self.isConnected = true
        }
    }

    func logout() async {
        if !isPreviewMode, !sessionToken.isEmpty, !baseURL.isEmpty {
            struct EmptyResp: Codable { let ok: Bool }
            let _: EmptyResp? = try? await requestJSON(path: "/api/app/auth/logout", method: "POST", body: [:])
        }
        clearLocalSession()
    }

    private func requestJSON<T: Decodable>(
        path: String,
        method: String = "GET",
        body: [String: Any]? = nil,
        includeAuth: Bool = true,
        timeoutInterval: TimeInterval? = nil,
        silent: Bool = false
    ) async throws -> T {
        guard !baseURL.isEmpty, let url = URL(string: baseURL + path) else {
            throw consumerError(status: -1)
        }
        var req = URLRequest(url: url)
        req.httpMethod = method
        if let timeoutInterval {
            req.timeoutInterval = timeoutInterval
        }
        if includeAuth && !sessionToken.isEmpty {
            req.setValue("Bearer \(sessionToken)", forHTTPHeaderField: "Authorization")
        }
        if let body {
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try JSONSerialization.data(withJSONObject: body)
        }
        let maxAttempts = (method == "GET" && isNetworkReachable && !silent) ? 2 : 1
        var data = Data()
        var response: URLResponse?
        var lastError: Error?

        for attempt in 0..<maxAttempts {
            do {
                (data, response) = try await session.data(for: req)
                lastError = nil
                break
            } catch {
                lastError = error
                if attempt + 1 < maxAttempts && isNetworkReachable {
                    try? await Task.sleep(nanoseconds: 450_000_000)
                }
            }
        }

        if lastError != nil {
            if includeAuth {
                if !isNetworkReachable {
                    self.isConnected = false
                } else if !silent {
                    self.consecutiveTransportFailures += 1
                    if self.consecutiveTransportFailures >= 2 {
                        self.isConnected = false
                    }
                }
            }
            throw consumerError(status: -1)
        }

        if let http = response as? HTTPURLResponse, !(200...299).contains(http.statusCode) {
            if includeAuth && http.statusCode == 401 {
                let bodyStr = (String(data: data, encoding: .utf8) ?? "").lowercased()
                if bodyStr.contains("unauthorized") {
                    clearLocalSession()
                }
            }
            throw consumerError(status: http.statusCode, data: data)
        }
        if includeAuth {
            self.consecutiveTransportFailures = 0
            if !self.isConnected {
                self.isConnected = true
            }
        }
        return try JSONDecoder().decode(T.self, from: data)
    }

    func prefetchTracks(_ tracks: [Track]) async {
        guard !isPreviewMode, isAuthenticated, !tracks.isEmpty else { return }
        let payload: [[String: Any]] = tracks.prefix(3).map { tr in
            [
                "track_id": tr.trackId,
                "fingerprint": tr.fingerprint,
                "artist": tr.artist,
                "title": tr.title,
                "catalog_ref": tr.catalogRef,
                "cover_url": tr.coverUrl,
                "duration_s": tr.durationS,
            ]
        }
        struct EmptyResp: Codable { let ok: Bool }
        let _: EmptyResp? = try? await requestJSON(
            path: "/api/app/prefetch",
            method: "POST",
            body: ["tracks": payload],
            silent: true
        )
    }

    func fetchHome() async throws -> HomePayload {
        if isPreviewMode, let pd = previewData {
            return HomePayload(
                ok: true,
                stats: pd.stats,
                waveModes: pd.waveModes,
                recent: pd.recent,
                favoritesPreview: pd.favorites,
                playlists: pd.playlists,
                topArtists: pd.topArtists,
                newReleases: pd.newReleases ?? [],
                releasesUpdatedDate: "2026-12-22"
            )
        }
        let res: HomePayload = try await requestJSON(path: "/api/app/home")
        self.isConnected = true
        self.lastStats = res.stats
        return res
    }

    func fetchReleases(forceRefresh: Bool = false) async throws -> ReleasesResponse {
        if isPreviewMode, let pd = previewData {
            return ReleasesResponse(ok: true, updatedDate: "2026-12-22", releases: pd.newReleases ?? [])
        }
        let suffix = forceRefresh ? "?refresh=1" : ""
        return try await requestJSON(path: "/api/app/releases\(suffix)")
    }

    func fetchReleaseDetail(albumId: String) async throws -> ReleaseDetailResponse {
        if isPreviewMode, let pd = previewData {
            let rel = (pd.newReleases ?? []).first(where: { $0.albumId == albumId })
            return ReleaseDetailResponse(
                ok: true,
                albumId: albumId,
                title: rel?.title ?? "Новый релиз",
                artist: rel?.artist ?? "Исполнитель",
                releaseDate: rel?.releaseDate ?? "2026-12-22",
                recordType: rel?.recordType ?? "album",
                coverProxyPath: rel?.coverProxyPath ?? "",
                tracks: Array((pd.recent + pd.favorites).prefix(6))
            )
        }
        let clean = albumId.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? albumId
        return try await requestJSON(path: "/api/app/releases/\(clean)")
    }

    private static func buildPath(_ basePath: String, queryItems: [URLQueryItem]) -> String {
        var comps = URLComponents()
        comps.path = basePath
        comps.queryItems = queryItems
        if let q = comps.percentEncodedQuery {
            comps.percentEncodedQuery = q.replacingOccurrences(of: "+", with: "%2B")
        }
        return comps.string ?? basePath
    }

    func fetchTrackAlbum(track: Track) async throws -> ReleaseDetailResponse {
        if isPreviewMode, let pd = previewData {
            return ReleaseDetailResponse(
                ok: true,
                albumId: "900101",
                title: track.album.isEmpty ? track.title : track.album,
                artist: track.artist,
                releaseDate: "2026-12-20",
                recordType: "album",
                coverProxyPath: track.coverProxyPath,
                tracks: [track] + Array(pd.recent.filter { $0.uniqueKey != track.uniqueKey }.prefix(5))
            )
        }
        let path = Self.buildPath(
            "/api/app/track/album",
            queryItems: [
                URLQueryItem(name: "artist", value: track.artist),
                URLQueryItem(name: "title", value: track.title),
                URLQueryItem(name: "album", value: track.album),
                URLQueryItem(name: "catalog_ref", value: track.catalogRef),
            ]
        )
        return try await requestJSON(path: path)
    }

    func fetchFavorites(offset: Int = 0, limit: Int = 50) async throws -> FavoritesResponse {
        if isPreviewMode, let pd = previewData {
            return FavoritesResponse(ok: true, playlistId: 1, total: pd.favorites.count, offset: 0, tracks: pd.favorites)
        }
        return try await requestJSON(path: "/api/app/favorites?offset=\(offset)&limit=\(limit)")
    }

    func fetchAllFavorites() async throws -> [Track] {
        if isPreviewMode, let pd = previewData {
            return pd.favorites
        }
        var all: [Track] = []
        var offset = 0
        let pageSize = 200
        while true {
            let resp = try await fetchFavorites(offset: offset, limit: pageSize)
            all.append(contentsOf: resp.tracks)
            if resp.tracks.count < pageSize || all.count >= resp.total {
                break
            }
            offset += pageSize
        }
        return all
    }

    func fetchPlaylists() async throws -> [PlaylistSummary] {
        if isPreviewMode, let pd = previewData {
            return pd.playlists
        }
        struct Wrapper: Codable { let ok: Bool; let playlists: [PlaylistSummary] }
        let res: Wrapper = try await requestJSON(path: "/api/app/playlists")
        return res.playlists
    }

    func fetchPlaylistDetail(playlistId: Int, offset: Int = 0, limit: Int = 100) async throws -> PlaylistDetailResponse {
        if isPreviewMode, let pd = previewData {
            let pl = pd.playlists.first(where: { $0.id == playlistId }) ?? pd.playlists.first ?? PlaylistSummary(id: playlistId, title: "❤️ Любимые", source: "favorites", totalCount: pd.favorites.count, covers: [])
            let list = pl.source == "favorites" ? pd.favorites : pd.recent
            return PlaylistDetailResponse(ok: true, playlist: pl, offset: 0, tracks: list)
        }
        return try await requestJSON(path: "/api/app/playlists/\(playlistId)?offset=\(offset)&limit=\(limit)")
    }

    func fetchAllPlaylistTracks(playlistId: Int) async throws -> (PlaylistSummary, [Track]) {
        if isPreviewMode {
            let resp = try await fetchPlaylistDetail(playlistId: playlistId, offset: 0, limit: 200)
            return (resp.playlist, resp.tracks)
        }
        var all: [Track] = []
        var offset = 0
        let pageSize = 200
        var meta: PlaylistSummary?
        while true {
            let resp = try await fetchPlaylistDetail(playlistId: playlistId, offset: offset, limit: pageSize)
            meta = resp.playlist
            all.append(contentsOf: resp.tracks)
            if resp.tracks.count < pageSize || all.count >= resp.playlist.totalCount {
                break
            }
            offset += pageSize
        }
        return (meta ?? PlaylistSummary(id: playlistId, title: "Плейлист", source: "custom", totalCount: all.count, covers: []), all)
    }

    func search(query: String) async throws -> SearchPayload {
        if isPreviewMode, let pd = previewData {
            return SearchPayload(ok: true, query: query.isEmpty ? pd.search.query : query, artists: pd.search.artists, tracks: pd.search.tracks)
        }
        let path = Self.buildPath("/api/app/search", queryItems: [URLQueryItem(name: "q", value: query)])
        return try await requestJSON(path: path)
    }

    func fetchArtistDetail(artistId: String, name: String) async throws -> ArtistDetailResponse {
        if isPreviewMode, let pd = previewData {
            let resolved = name.isEmpty ? pd.artistDetail.artist : ArtistItem(
                artistId: artistId.isEmpty ? "0" : artistId,
                name: name,
                nbFan: pd.artistDetail.artist.nbFan,
                pictureUrl: pd.artistDetail.artist.pictureUrl,
                pictureProxyPath: pd.artistDetail.artist.pictureProxyPath
            )
            return ArtistDetailResponse(ok: true, artist: resolved, tracks: pd.artistDetail.tracks)
        }
        let trimmedId = artistId.trimmingCharacters(in: .whitespacesAndNewlines)
        let safeId = trimmedId.isEmpty ? "0" : trimmedId
        let aid = safeId.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? "0"
        let path = Self.buildPath(
            "/api/app/artist/\(aid)",
            queryItems: [URLQueryItem(name: "name", value: name)]
        )
        return try await requestJSON(path: path)
    }

    func nextWave(mode: String? = nil, seedArtist: String = "", seedTitle: String = "", count: Int = 10) async throws -> WaveNextResponse {
        if isPreviewMode, let pd = previewData {
            let tracks = (mode == "discovery" ? pd.search.tracks : pd.recent + pd.favorites)
            return WaveNextResponse(ok: true, mode: mode ?? "balance", tracks: Array(tracks.prefix(count)))
        }
        var body: [String: Any] = ["count": count]
        if let mode, !mode.isEmpty { body["mode"] = mode }
        if !seedArtist.isEmpty { body["seed_artist"] = seedArtist }
        if !seedTitle.isEmpty { body["seed_title"] = seedTitle }
        return try await requestJSON(path: "/api/app/wave/next", method: "POST", body: body, timeoutInterval: 35)
    }

    func toggleLike(track: Track, targetLiked: Bool) async throws -> LikeActionResponse {
        if isPreviewMode {
            return LikeActionResponse(ok: true, liked: targetLiked, disliked: false, trackId: track.trackId)
        }
        let body: [String: Any] = [
            "track_id": track.trackId,
            "artist": track.artist,
            "title": track.title,
            "album": track.album,
            "duration_s": track.durationS,
            "catalog_ref": track.catalogRef,
            "mode": targetLiked ? "like" : "unlike",
        ]
        return try await requestJSON(path: "/api/app/like", method: "POST", body: body)
    }

    func sendDislike(track: Track) async throws -> LikeActionResponse {
        if isPreviewMode {
            return LikeActionResponse(ok: true, liked: false, disliked: true, trackId: track.trackId)
        }
        let body: [String: Any] = [
            "track_id": track.trackId,
            "artist": track.artist,
            "title": track.title,
            "album": track.album,
            "duration_s": track.durationS,
            "catalog_ref": track.catalogRef,
        ]
        return try await requestJSON(path: "/api/app/dislike", method: "POST", body: body)
    }

    func savePlaylistToLibrary(
        albumId: String?,
        title: String,
        source: String = "deezer_release",
        tracks: [Track],
        mode: String = "toggle"
    ) async throws -> SavePlaylistResponse {
        if isPreviewMode {
            let fakeId = 9901
            let savedNow = (mode != "remove")
            libraryRevision += 1
            return SavePlaylistResponse(
                ok: true,
                saved: savedNow,
                playlistId: savedNow ? fakeId : 0,
                removedId: savedNow ? nil : fakeId,
                alreadyExists: false,
                playlist: PlaylistSummary(
                    id: fakeId,
                    title: title,
                    source: source,
                    totalCount: tracks.count,
                    covers: tracks.compactMap { $0.coverProxyPath.isEmpty ? nil : $0.coverProxyPath }.prefix(4).map { $0 }
                )
            )
        }
        let items: [[String: Any]] = tracks.prefix(500).map { tr in
            [
                "artist": tr.artist,
                "title": tr.title,
                "album": tr.album,
                "duration_s": tr.durationS,
                "catalog_ref": tr.catalogRef,
                "cover_url": tr.coverUrl,
                "cover_proxy_path": tr.coverProxyPath,
            ]
        }
        var body: [String: Any] = [
            "title": title,
            "source": source,
            "tracks": items,
            "mode": mode,
        ]
        if let albumId, !albumId.isEmpty {
            body["album_id"] = albumId
            body["source_url"] = "https://www.deezer.com/album/\(albumId)"
        }
        let res: SavePlaylistResponse = try await requestJSON(
            path: "/api/app/playlists/save",
            method: "POST",
            body: body,
            timeoutInterval: 25
        )
        if let u = Self.cacheFileURL(name: "hm_playlists_cache.json") {
            try? FileManager.default.removeItem(at: u)
        }
        libraryRevision += 1
        return res
    }

    func likeAllPlaylist(playlistId: Int) async throws -> BatchFavoritesResponse {
        if isPreviewMode {
            return BatchFavoritesResponse(ok: true, added: 5, total: 10, favoritesCount: lastStats.favoritesCount + 5)
        }
        let res: BatchFavoritesResponse = try await requestJSON(
            path: "/api/app/playlists/\(playlistId)/like_all",
            method: "POST",
            body: [:],
            timeoutInterval: 30
        )
        if let u = Self.cacheFileURL(name: Self.playlistTracksCacheName(playlistId: playlistId, isFavorites: true)) {
            try? FileManager.default.removeItem(at: u)
        }
        lastStats = LibraryStats(
            cachedTracks: lastStats.cachedTracks,
            favoritesCount: res.favoritesCount,
            playlistsCount: lastStats.playlistsCount
        )
        libraryRevision += 1
        return res
    }

    func likeTracksBatch(tracks: [Track]) async throws -> BatchFavoritesResponse {
        if isPreviewMode {
            return BatchFavoritesResponse(ok: true, added: tracks.count, total: tracks.count, favoritesCount: lastStats.favoritesCount + tracks.count)
        }
        let items: [[String: Any]] = tracks.prefix(500).map { tr in
            [
                "artist": tr.artist,
                "title": tr.title,
                "album": tr.album,
                "duration_s": tr.durationS,
                "catalog_ref": tr.catalogRef,
            ]
        }
        let res: BatchFavoritesResponse = try await requestJSON(
            path: "/api/app/favorites/batch",
            method: "POST",
            body: ["tracks": items],
            timeoutInterval: 30
        )
        if let u = Self.cacheFileURL(name: Self.playlistTracksCacheName(playlistId: 0, isFavorites: true)) {
            try? FileManager.default.removeItem(at: u)
        }
        lastStats = LibraryStats(
            cachedTracks: lastStats.cachedTracks,
            favoritesCount: res.favoritesCount,
            playlistsCount: lastStats.playlistsCount
        )
        libraryRevision += 1
        return res
    }

    func deletePlaylist(playlistId: Int) async throws -> DeletePlaylistResponse {
        if isPreviewMode {
            libraryRevision += 1
            return DeletePlaylistResponse(ok: true, deleted: true, playlistId: playlistId)
        }
        let res: DeletePlaylistResponse = try await requestJSON(
            path: "/api/app/playlists/\(playlistId)/delete",
            method: "POST",
            body: [:],
            timeoutInterval: 15
        )
        if let u = Self.cacheFileURL(name: "hm_playlists_cache.json") {
            try? FileManager.default.removeItem(at: u)
        }
        if let u2 = Self.cacheFileURL(name: Self.playlistTracksCacheName(playlistId: playlistId, isFavorites: false)) {
            try? FileManager.default.removeItem(at: u2)
        }
        libraryRevision += 1
        return res
    }

    func recordPlayEvent(track: Track) async {
        guard !isPreviewMode else { return }
        let body: [String: Any] = [
            "artist": track.artist,
            "title": track.title,
            "catalog_ref": track.catalogRef,
        ]
        struct EmptyResp: Codable { let ok: Bool }
        let _: EmptyResp? = try? await requestJSON(
            path: "/api/app/play_event",
            method: "POST",
            body: body,
            silent: true
        )
    }
    // MARK: - FreeWave Connect

    func fetchConnectDevices(waitVersion: Int? = nil, timeout: Int = 15) async throws -> ConnectDevicesResponse {
        if isPreviewMode || !isAuthenticated {
            return ConnectDevicesResponse(ok: true, version: 0, serverTime: 0, devices: [])
        }
        var path = "/api/app/connect/devices"
        if let waitVersion {
            path += "?wait_version=\(waitVersion)&timeout=\(timeout)"
        }
        return try await requestJSON(
            path: path,
            method: "GET",
            timeoutInterval: waitVersion != nil ? TimeInterval(timeout + 10) : 12,
            silent: waitVersion != nil
        )
    }

    @discardableResult
    func sendConnectCommand(
        targetDeviceId: String,
        action: String,
        payload: [String: Any] = [:]
    ) async throws -> ConnectCommandResponse {
        if isPreviewMode || !isAuthenticated {
            return ConnectCommandResponse(ok: true, commandId: nil)
        }
        let body: [String: Any] = [
            "target_device_id": targetDeviceId,
            "action": action,
            "payload": payload,
            "from_device": UIDevice.current.name,
        ]
        return try await requestJSON(
            path: "/api/app/connect/command",
            method: "POST",
            body: body,
            timeoutInterval: 12,
            silent: true
        )
    }

    // MARK: - Playlist Import, Sync & Friend Sharing

    func importPlaylist(
        url: String? = nil,
        yandexToken: String? = nil,
        yandexLikes: Bool = false,
        shareCode: String? = nil,
        title: String? = nil,
        text: String? = nil,
        filename: String? = nil,
        fileData: Data? = nil
    ) async throws -> ImportPlaylistResponse {
        if isPreviewMode {
            let sim = PlaylistSummary(id: Int.random(in: 1000...9999), title: title ?? "Импорт (превью)", source: "custom", totalCount: 12, covers: [])
            libraryRevision += 1
            return ImportPlaylistResponse(ok: true, playlistId: sim.id, importedCount: 12, playlist: sim, error: nil)
        }
        var body: [String: Any] = [:]
        if let url, !url.isEmpty { body["url"] = url }
        if let yandexToken, !yandexToken.isEmpty { body["yandex_token"] = yandexToken }
        if yandexLikes { body["yandex_likes"] = true }
        if let shareCode, !shareCode.isEmpty { body["share_code"] = shareCode }
        if let title, !title.isEmpty { body["title"] = title }
        if let text, !text.isEmpty { body["text"] = text }
        if let filename, !filename.isEmpty { body["filename"] = filename }
        if let fileData, !fileData.isEmpty {
            body["file_base64"] = fileData.base64EncodedString()
        }
        let res: ImportPlaylistResponse = try await requestJSON(
            path: "/api/app/playlists/import",
            method: "POST",
            body: body,
            timeoutInterval: 90
        )
        if res.ok {
            libraryRevision += 1
        }
        return res
    }

    func syncPlaylist(playlistId: Int, yandexToken: String? = nil) async throws -> SyncPlaylistResponse {
        if isPreviewMode {
            return SyncPlaylistResponse(ok: true, playlistId: playlistId, added: 1, moved: 0, removed: 0, totalCount: 15, playlist: nil, error: nil)
        }
        var body: [String: Any] = [:]
        if let yandexToken, !yandexToken.isEmpty { body["yandex_token"] = yandexToken }
        let res: SyncPlaylistResponse = try await requestJSON(
            path: "/api/app/playlists/\(playlistId)/sync",
            method: "POST",
            body: body,
            timeoutInterval: 75
        )
        if res.ok {
            libraryRevision += 1
        }
        return res
    }

    func clonePlaylistByCode(code: String) async throws -> ImportPlaylistResponse {
        if isPreviewMode {
            let sim = PlaylistSummary(id: Int.random(in: 1000...9999), title: "Код \(code)", source: "shared", totalCount: 8, covers: [])
            libraryRevision += 1
            return ImportPlaylistResponse(ok: true, playlistId: sim.id, importedCount: 8, playlist: sim, error: nil)
        }
        let res: ImportPlaylistResponse = try await requestJSON(
            path: "/api/app/playlists/clone_code",
            method: "POST",
            body: ["code": code.trimmingCharacters(in: .whitespacesAndNewlines).uppercased()],
            timeoutInterval: 30
        )
        if res.ok {
            libraryRevision += 1
        }
        return res
    }

    func ensureShareCode(playlistId: Int) async throws -> String {
        if isPreviewMode { return "PREVIEW123" }
        let res: ShareCodeResponse = try await requestJSON(
            path: "/api/app/playlists/\(playlistId)/share_code",
            method: "POST",
            body: [:],
            timeoutInterval: 15
        )
        return res.shareCode ?? ""
    }

    func fetchShareUsers() async throws -> [ShareableUser] {
        if isPreviewMode {
            return [ShareableUser(userId: 101, username: "demo_friend", firstName: "Макс", displayName: "Макс (@demo_friend)")]
        }
        let res: UsersListResponse = try await requestJSON(path: "/api/app/users", method: "GET", timeoutInterval: 15)
        return res.users
    }

    func shareTrack(_ track: Track, to recipientId: Int, note: String = "") async throws {
        if isPreviewMode { return }
        let body: [String: Any] = [
            "recipient_id": recipientId,
            "artist": track.artist,
            "title": track.title,
            "album": track.album,
            "duration_s": track.durationS,
            "catalog_ref": track.catalogRef,
            "cover_url": track.coverUrl,
            "note": note,
        ]
        let _: SimpleActionResponse = try await requestJSON(
            path: "/api/app/share/track",
            method: "POST",
            body: body,
            timeoutInterval: 15
        )
    }

    @discardableResult
    func sharePlaylist(playlistId: Int, to recipientId: Int, note: String = "") async throws -> String {
        if isPreviewMode { return "PREVIEW123" }
        let res: ShareCodeResponse = try await requestJSON(
            path: "/api/app/share/playlist",
            method: "POST",
            body: ["recipient_id": recipientId, "playlist_id": playlistId, "note": note],
            timeoutInterval: 20
        )
        return res.shareCode ?? ""
    }

    func fetchInbox() async throws -> InboxResponse {
        if isPreviewMode {
            return InboxResponse(ok: true, items: [], unseenCount: 0)
        }
        let res: InboxResponse = try await requestJSON(path: "/api/app/inbox", method: "GET", timeoutInterval: 18)
        lastStats = LibraryStats(
            cachedTracks: lastStats.cachedTracks,
            favoritesCount: lastStats.favoritesCount,
            playlistsCount: lastStats.playlistsCount,
            inboxUnseen: res.unseenCount
        )
        return res
    }

    func markInboxSeen(itemId: Int? = nil) async throws {
        if isPreviewMode { return }
        var body: [String: Any] = [:]
        if let itemId { body["item_id"] = itemId }
        let res: SimpleActionResponse = try await requestJSON(
            path: "/api/app/inbox/seen",
            method: "POST",
            body: body,
            timeoutInterval: 12,
            silent: true
        )
        if let u = res.inboxUnseen {
            lastStats = LibraryStats(
                cachedTracks: lastStats.cachedTracks,
                favoritesCount: lastStats.favoritesCount,
                playlistsCount: lastStats.playlistsCount,
                inboxUnseen: u
            )
        }
    }

    func acceptInboxItem(id: Int) async throws -> SimpleActionResponse {
        if isPreviewMode {
            return SimpleActionResponse(ok: true, kind: "track", playlistId: 0, inboxUnseen: 0, error: nil)
        }
        let res: SimpleActionResponse = try await requestJSON(
            path: "/api/app/inbox/\(id)/accept",
            method: "POST",
            body: [:],
            timeoutInterval: 25
        )
        if res.ok {
            libraryRevision += 1
        }
        return res
    }

    func deleteInboxItem(id: Int) async throws {
        if isPreviewMode { return }
        let _: SimpleActionResponse = try await requestJSON(
            path: "/api/app/inbox/\(id)/delete",
            method: "POST",
            body: [:],
            timeoutInterval: 15
        )
    }
}
