import Foundation

struct LibraryStats: Codable, Equatable {
    let cachedTracks: Int
    let favoritesCount: Int
    let playlistsCount: Int
    let inboxUnseen: Int

    enum CodingKeys: String, CodingKey {
        case cachedTracks = "cached_tracks"
        case favoritesCount = "favorites_count"
        case playlistsCount = "playlists_count"
        case inboxUnseen = "inbox_unseen"
    }

    init(cachedTracks: Int, favoritesCount: Int, playlistsCount: Int, inboxUnseen: Int = 0) {
        self.cachedTracks = cachedTracks
        self.favoritesCount = favoritesCount
        self.playlistsCount = playlistsCount
        self.inboxUnseen = inboxUnseen
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.cachedTracks = (try? c.decodeIfPresent(Int.self, forKey: .cachedTracks)) ?? 0
        self.favoritesCount = (try? c.decodeIfPresent(Int.self, forKey: .favoritesCount)) ?? 0
        self.playlistsCount = (try? c.decodeIfPresent(Int.self, forKey: .playlistsCount)) ?? 0
        self.inboxUnseen = (try? c.decodeIfPresent(Int.self, forKey: .inboxUnseen)) ?? 0
    }

    static let empty = LibraryStats(cachedTracks: 0, favoritesCount: 0, playlistsCount: 0, inboxUnseen: 0)
}

struct HealthResponse: Codable {
    let ok: Bool
}

struct AppUserProfile: Codable, Equatable {
    let name: String
    let username: String
}

struct AuthExchangeResponse: Codable {
    let ok: Bool
    let token: String
    let user: AppUserProfile
}

struct MeResponse: Codable {
    let ok: Bool
    let user: AppUserProfile
    let stats: LibraryStats?
}

struct WaveMode: Codable, Identifiable, Equatable {
    let id: String
    let title: String
    let subtitle: String
    let accent: String
}

struct Track: Codable, Identifiable, Equatable, Hashable {
    let trackId: Int
    let fingerprint: String
    let artist: String
    let title: String
    let album: String
    let durationS: Int
    let bitrateKbps: Int
    let source: String
    let isUncensored: Bool
    let catalogRef: String
    let coverUrl: String
    let coverProxyPath: String
    let streamPath: String
    var liked: Bool

    var uniqueKey: String {
        fingerprint.isEmpty ? "\(artist.lowercased())|\(title.lowercased())" : fingerprint
    }

    var id: String { uniqueKey }

    enum CodingKeys: String, CodingKey {
        case fingerprint, artist, title, album, source, liked
        case trackId = "id"
        case durationS = "duration_s"
        case bitrateKbps = "bitrate_kbps"
        case isUncensored = "is_uncensored"
        case catalogRef = "catalog_ref"
        case coverUrl = "cover_url"
        case coverProxyPath = "cover_proxy_path"
        case streamPath = "stream_path"
    }

    var formattedDuration: String {
        let s = max(0, durationS)
        return String(format: "%d:%02d", s / 60, s % 60)
    }

    var qualityLabel: String {
        let br = bitrateKbps > 0 ? "\(bitrateKbps)k" : "320k"
        let tagged = bitrateKbps >= 300 ? "\(br) HI-FI" : br
        return isUncensored ? "\(tagged) • UNCENSORED" : tagged
    }
}

struct PlaylistSummary: Codable, Identifiable, Equatable, Hashable {
    let id: Int
    let title: String
    let source: String
    let totalCount: Int
    let covers: [String]
    let hasSourceUrl: Bool
    let shareCode: String

    enum CodingKeys: String, CodingKey {
        case id, title, source, covers
        case totalCount = "total_count"
        case hasSourceUrl = "has_source_url"
        case shareCode = "share_code"
    }

    init(
        id: Int,
        title: String,
        source: String,
        totalCount: Int,
        covers: [String],
        hasSourceUrl: Bool = false,
        shareCode: String = ""
    ) {
        self.id = id
        self.title = title
        self.source = source
        self.totalCount = totalCount
        self.covers = covers
        self.hasSourceUrl = hasSourceUrl
        self.shareCode = shareCode
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.id = (try? c.decodeIfPresent(Int.self, forKey: .id)) ?? 0
        self.title = (try? c.decodeIfPresent(String.self, forKey: .title)) ?? "Плейлист"
        self.source = (try? c.decodeIfPresent(String.self, forKey: .source)) ?? "custom"
        self.totalCount = (try? c.decodeIfPresent(Int.self, forKey: .totalCount)) ?? 0
        self.covers = (try? c.decodeIfPresent([String].self, forKey: .covers)) ?? []
        self.hasSourceUrl = (try? c.decodeIfPresent(Bool.self, forKey: .hasSourceUrl)) ?? false
        self.shareCode = (try? c.decodeIfPresent(String.self, forKey: .shareCode)) ?? ""
    }

    var sourceBadge: String {
        switch source {
        case "favorites": return "❤️ Коллекция"
        case "vk": return "VK Музыка"
        case "yandex": return "Яндекс"
        case "spotify": return "Spotify"
        case "youtube": return "YouTube"
        case "soundcloud": return "SoundCloud"
        case "shared": return "От друга"
        case "deezer_release": return "Релиз"
        default: return "Плейлист"
        }
    }
}

enum ArtistParser {
    private static let canonicalDuos: Set<String> = [
        "король и шут",
        "маша и медведи",
        "miyagi & эндшпиль",
        "мияги & эндшпиль",
        "miyagi и эндшпиль",
        "мияги и эндшпиль",
        "above & beyond",
        "chase & status",
        "simon & garfunkel",
        "hall & oates",
        "of monsters and men",
    ]

    private static let titleFeatBracketRegex = try? NSRegularExpression(
        pattern: #"[\(\[]\s*(?:feat\.?|ft\.?|featuring|при\s+уч\.?|совм\.?\s+с)\s+([^\)\]]+)[\)\]]"#,
        options: [.caseInsensitive]
    )

    private static let titleFeatTrailingRegex = try? NSRegularExpression(
        pattern: #"\s+(?:feat\.?|ft\.?|featuring)\s+([^\(\[\)\]]+)$"#,
        options: [.caseInsensitive]
    )

    private static let primarySplitRegex = try? NSRegularExpression(
        pattern: #"(?:\s*(?:,|;|/|×)\s*|(?:^|\s)(?:feat\.?|ft\.?|featuring|при\s+уч\.?|совм\.?\s+с)(?:\s+|$)|\s+x\s+)"#,
        options: [.caseInsensitive]
    )

    private static let secondarySplitRegex = try? NSRegularExpression(
        pattern: #"\s*&\s*|\s+и\s+"#,
        options: [.caseInsensitive]
    )

    private static let prodTailRegex = try? NSRegularExpression(
        pattern: #"\s*,?\s*prod\.?\s+by\b.*$"#,
        options: [.caseInsensitive]
    )

    private static func splitWithRegex(_ text: String, regex: NSRegularExpression?) -> [String] {
        guard let regex else { return [text] }
        let ns = text as NSString
        let matches = regex.matches(in: text, range: NSRange(location: 0, length: ns.length))
        guard !matches.isEmpty else { return [text] }
        var out: [String] = []
        var cursor = 0
        for m in matches {
            if m.range.location > cursor {
                out.append(ns.substring(with: NSRange(location: cursor, length: m.range.location - cursor)))
            }
            cursor = m.range.location + m.range.length
        }
        if cursor < ns.length {
            out.append(ns.substring(from: cursor))
        }
        return out
    }

    private static func cleanPiece(_ raw: String) -> String {
        let trimSet = CharacterSet.whitespacesAndNewlines.union(CharacterSet(charactersIn: "()[]\"'«»"))
        return raw.trimmingCharacters(in: trimSet)
    }

    static func parse(artist: String, title: String = "") -> [String] {
        var sources: [String] = []
        let trimmedArtist = artist.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedArtist.isEmpty {
            sources.append(trimmedArtist)
        }

        if !title.isEmpty {
            let nsTitle = title as NSString
            let fullRange = NSRange(location: 0, length: nsTitle.length)
            for rx in [titleFeatBracketRegex, titleFeatTrailingRegex].compactMap({ $0 }) {
                for m in rx.matches(in: title, range: fullRange) where m.numberOfRanges > 1 {
                    var seg = nsTitle.substring(with: m.range(at: 1))
                    if let prodTailRegex {
                        seg = prodTailRegex.stringByReplacingMatches(
                            in: seg,
                            range: NSRange(location: 0, length: (seg as NSString).length),
                            withTemplate: ""
                        )
                    }
                    let cleanedSeg = seg.trimmingCharacters(in: .whitespacesAndNewlines)
                    if !cleanedSeg.isEmpty {
                        sources.append(cleanedSeg)
                    }
                }
            }
        }

        var result: [String] = []
        var seen: Set<String> = []
        for src in sources {
            for primaryPart in splitWithRegex(src, regex: primarySplitRegex) {
                let p = cleanPiece(primaryPart)
                guard !p.isEmpty else { continue }
                let low = p.lowercased()
                if low.hasPrefix("prod. by") || low.hasPrefix("prod by") { continue }

                let subParts: [String] = canonicalDuos.contains(low)
                    ? [p]
                    : splitWithRegex(p, regex: secondarySplitRegex)

                for sub in subParts {
                    let finalName = cleanPiece(sub)
                    let key = finalName.lowercased()
                    guard !finalName.isEmpty,
                          !key.hasPrefix("prod. by"),
                          !key.hasPrefix("prod by"),
                          !seen.contains(key) else { continue }
                    seen.insert(key)
                    result.append(finalName)
                }
            }
        }

        if result.isEmpty && !trimmedArtist.isEmpty {
            return [trimmedArtist]
        }
        return result
    }
}

extension Track {
    var parsedArtists: [String] {
        ArtistParser.parse(artist: artist, title: title)
    }
}

struct ArtistItem: Codable, Identifiable, Equatable, Hashable {
    let artistId: String
    let name: String
    let nbFan: Int
    let pictureUrl: String
    let pictureProxyPath: String

    var id: String { (artistId.isEmpty || artistId == "0") ? name : artistId }

    enum CodingKeys: String, CodingKey {
        case name
        case artistId = "artist_id"
        case nbFan = "nb_fan"
        case pictureUrl = "picture_url"
        case pictureProxyPath = "picture_proxy_path"
    }
}

struct ReleaseItem: Codable, Identifiable, Equatable, Hashable {
    let albumId: String
    let releaseKey: String
    let artist: String
    let artistId: String
    let title: String
    let recordType: String
    let releaseDate: String
    let trackCount: Int
    let coverUrl: String
    let coverProxyPath: String
    let matchReason: String

    var id: String { albumId.isEmpty ? releaseKey : albumId }

    enum CodingKeys: String, CodingKey {
        case artist, title
        case albumId = "album_id"
        case releaseKey = "release_key"
        case artistId = "artist_id"
        case recordType = "record_type"
        case releaseDate = "release_date"
        case trackCount = "track_count"
        case coverUrl = "cover_url"
        case coverProxyPath = "cover_proxy_path"
        case matchReason = "match_reason"
    }

    var recordTypeBadge: String {
        switch recordType.lowercased() {
        case "album": return "Альбом"
        case "ep": return "EP"
        default: return "Сингл"
        }
    }

    private static let isoParser: DateFormatter = {
        let df = DateFormatter()
        df.locale = Locale(identifier: "en_US_POSIX")
        df.dateFormat = "yyyy-MM-dd"
        return df
    }()

    private static let ruShortDate: DateFormatter = {
        let df = DateFormatter()
        df.locale = Locale(identifier: "ru_RU")
        df.dateFormat = "d MMM"
        return df
    }()

    private static let ruFullDate: DateFormatter = {
        let df = DateFormatter()
        df.locale = Locale(identifier: "ru_RU")
        df.dateFormat = "d MMM yyyy"
        return df
    }()

    var formattedReleaseDate: String {
        guard let dt = Self.isoParser.date(from: releaseDate) else { return releaseDate }
        let cal = Calendar.current
        if cal.isDateInToday(dt) { return "Сегодня" }
        if cal.isDateInYesterday(dt) { return "Вчера" }
        let sameYear = cal.component(.year, from: dt) == cal.component(.year, from: Date())
        let formatted = sameYear ? Self.ruShortDate.string(from: dt) : Self.ruFullDate.string(from: dt)
        return formatted.replacingOccurrences(of: ".", with: "")
    }
}

struct ReleasesResponse: Codable {
    let ok: Bool
    let updatedDate: String
    let releases: [ReleaseItem]

    enum CodingKeys: String, CodingKey {
        case ok, releases
        case updatedDate = "updated_date"
    }
}

struct ReleaseDetailResponse: Codable {
    let ok: Bool
    let albumId: String
    let title: String
    let artist: String
    let releaseDate: String
    let recordType: String
    let coverProxyPath: String
    let savedPlaylistId: Int?
    let tracks: [Track]

    enum CodingKeys: String, CodingKey {
        case ok, title, artist, tracks
        case albumId = "album_id"
        case releaseDate = "release_date"
        case recordType = "record_type"
        case coverProxyPath = "cover_proxy_path"
        case savedPlaylistId = "saved_playlist_id"
    }

    init(
        ok: Bool,
        albumId: String,
        title: String,
        artist: String,
        releaseDate: String,
        recordType: String,
        coverProxyPath: String,
        savedPlaylistId: Int? = nil,
        tracks: [Track]
    ) {
        self.ok = ok
        self.albumId = albumId
        self.title = title
        self.artist = artist
        self.releaseDate = releaseDate
        self.recordType = recordType
        self.coverProxyPath = coverProxyPath
        self.savedPlaylistId = savedPlaylistId
        self.tracks = tracks
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.ok = (try? c.decodeIfPresent(Bool.self, forKey: .ok)) ?? true
        self.albumId = (try? c.decodeIfPresent(String.self, forKey: .albumId)) ?? ""
        self.title = (try? c.decodeIfPresent(String.self, forKey: .title)) ?? ""
        self.artist = (try? c.decodeIfPresent(String.self, forKey: .artist)) ?? ""
        self.releaseDate = (try? c.decodeIfPresent(String.self, forKey: .releaseDate)) ?? ""
        self.recordType = (try? c.decodeIfPresent(String.self, forKey: .recordType)) ?? "album"
        self.coverProxyPath = (try? c.decodeIfPresent(String.self, forKey: .coverProxyPath)) ?? ""
        self.savedPlaylistId = try? c.decodeIfPresent(Int.self, forKey: .savedPlaylistId)
        self.tracks = (try? c.decodeIfPresent([Track].self, forKey: .tracks)) ?? []
    }
}

struct SavePlaylistResponse: Codable {
    let ok: Bool
    let saved: Bool
    let playlistId: Int
    let removedId: Int?
    let alreadyExists: Bool?
    let playlist: PlaylistSummary?

    enum CodingKeys: String, CodingKey {
        case ok, saved, playlist
        case playlistId = "playlist_id"
        case removedId = "removed_id"
        case alreadyExists = "already_exists"
    }
}

struct BatchFavoritesResponse: Codable {
    let ok: Bool
    let added: Int
    let total: Int
    let favoritesCount: Int

    enum CodingKeys: String, CodingKey {
        case ok, added, total
        case favoritesCount = "favorites_count"
    }
}

struct DeletePlaylistResponse: Codable {
    let ok: Bool
    let deleted: Bool
    let playlistId: Int

    enum CodingKeys: String, CodingKey {
        case ok, deleted
        case playlistId = "playlist_id"
    }
}

struct HomePayload: Codable {
    let ok: Bool
    let stats: LibraryStats
    let waveModes: [WaveMode]
    let recent: [Track]
    let favoritesPreview: [Track]
    let playlists: [PlaylistSummary]
    let topArtists: [ArtistItem]
    let newReleases: [ReleaseItem]?
    let releasesUpdatedDate: String?

    enum CodingKeys: String, CodingKey {
        case ok, stats, recent, playlists
        case waveModes = "wave_modes"
        case favoritesPreview = "favorites_preview"
        case topArtists = "top_artists"
        case newReleases = "new_releases"
        case releasesUpdatedDate = "releases_updated_date"
    }
}

struct FavoritesResponse: Codable {
    let ok: Bool
    let playlistId: Int
    let total: Int
    let offset: Int
    let tracks: [Track]

    enum CodingKeys: String, CodingKey {
        case ok, total, offset, tracks
        case playlistId = "playlist_id"
    }
}

struct PlaylistDetailResponse: Codable {
    let ok: Bool
    let playlist: PlaylistSummary
    let offset: Int
    let tracks: [Track]
}

struct SearchPayload: Codable {
    let ok: Bool
    let query: String
    let artists: [ArtistItem]
    let tracks: [Track]
}

struct ArtistDetailResponse: Codable {
    let ok: Bool
    let artist: ArtistItem
    let tracks: [Track]
}

struct WaveNextResponse: Codable {
    let ok: Bool
    let mode: String
    let tracks: [Track]
}

struct LikeActionResponse: Codable {
    let ok: Bool
    let liked: Bool
    let disliked: Bool
    let trackId: Int

    enum CodingKeys: String, CodingKey {
        case ok, liked, disliked
        case trackId = "track_id"
    }
}

struct PreviewDataPayload: Codable {
    let stats: LibraryStats
    let waveModes: [WaveMode]
    let recent: [Track]
    let favorites: [Track]
    let playlists: [PlaylistSummary]
    let topArtists: [ArtistItem]
    let newReleases: [ReleaseItem]?
    let search: SearchData
    let artistDetail: ArtistDetailData

    struct SearchData: Codable {
        let query: String
        let artists: [ArtistItem]
        let tracks: [Track]
    }

    struct ArtistDetailData: Codable {
        let artist: ArtistItem
        let tracks: [Track]
    }

    enum CodingKeys: String, CodingKey {
        case stats, recent, favorites, playlists, search
        case waveModes = "wave_modes"
        case topArtists = "top_artists"
        case newReleases = "new_releases"
        case artistDetail = "artist_detail"
    }
}


// MARK: - FreeWave Connect (Remote Playback)

extension Track {
    func toRemoteDictionary() -> [String: Any] {
        [
            "id": trackId,
            "fingerprint": fingerprint,
            "artist": artist,
            "title": title,
            "album": album,
            "duration_s": durationS,
            "bitrate_kbps": bitrateKbps,
            "source": source,
            "is_uncensored": isUncensored,
            "catalog_ref": catalogRef,
            "cover_url": coverUrl,
            "cover_proxy_path": coverProxyPath,
            "stream_path": streamPath,
            "liked": liked,
        ]
    }
}

struct RemoteDeviceState: Codable, Equatable {
    let track: Track?
    let queue: [Track]
    let queueIndex: Int
    let isPlaying: Bool
    let isBuffering: Bool
    let position: Double
    let duration: Double
    let volume: Double
    let activeWaveMode: String?
    let updatedAt: Double

    static let empty = RemoteDeviceState(
        track: nil,
        queue: [],
        queueIndex: 0,
        isPlaying: false,
        isBuffering: false,
        position: 0,
        duration: 0,
        volume: 0.85,
        activeWaveMode: nil,
        updatedAt: 0
    )

    enum CodingKeys: String, CodingKey {
        case track, queue, position, duration, volume
        case queueIndex = "queue_index"
        case isPlaying = "is_playing"
        case isBuffering = "is_buffering"
        case activeWaveMode = "active_wave_mode"
        case updatedAt = "updated_at"
    }

    init(
        track: Track?,
        queue: [Track],
        queueIndex: Int,
        isPlaying: Bool,
        isBuffering: Bool,
        position: Double,
        duration: Double,
        volume: Double,
        activeWaveMode: String?,
        updatedAt: Double
    ) {
        self.track = track
        self.queue = queue
        self.queueIndex = queueIndex
        self.isPlaying = isPlaying
        self.isBuffering = isBuffering
        self.position = position
        self.duration = duration
        self.volume = volume
        self.activeWaveMode = activeWaveMode
        self.updatedAt = updatedAt
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.track = try? c.decodeIfPresent(Track.self, forKey: .track)
        self.queue = (try? c.decodeIfPresent([Track].self, forKey: .queue)) ?? []
        self.queueIndex = (try? c.decodeIfPresent(Int.self, forKey: .queueIndex)) ?? 0
        self.isPlaying = (try? c.decodeIfPresent(Bool.self, forKey: .isPlaying)) ?? false
        self.isBuffering = (try? c.decodeIfPresent(Bool.self, forKey: .isBuffering)) ?? false
        self.position = (try? c.decodeIfPresent(Double.self, forKey: .position)) ?? 0
        self.duration = (try? c.decodeIfPresent(Double.self, forKey: .duration)) ?? 0
        self.volume = (try? c.decodeIfPresent(Double.self, forKey: .volume)) ?? 0.85
        self.activeWaveMode = try? c.decodeIfPresent(String.self, forKey: .activeWaveMode)
        self.updatedAt = (try? c.decodeIfPresent(Double.self, forKey: .updatedAt)) ?? 0
    }
}

struct RemoteDevice: Codable, Identifiable, Equatable {
    let deviceId: String
    let name: String
    let platform: String
    let canReceive: Bool
    let online: Bool
    let state: RemoteDeviceState

    var id: String { deviceId }

    enum CodingKeys: String, CodingKey {
        case name, platform, online, state
        case deviceId = "device_id"
        case canReceive = "can_receive"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.deviceId = try c.decode(String.self, forKey: .deviceId)
        self.name = (try? c.decodeIfPresent(String.self, forKey: .name)) ?? "Windows PC"
        self.platform = (try? c.decodeIfPresent(String.self, forKey: .platform)) ?? "windows"
        self.canReceive = (try? c.decodeIfPresent(Bool.self, forKey: .canReceive)) ?? true
        self.online = (try? c.decodeIfPresent(Bool.self, forKey: .online)) ?? true
        self.state = (try? c.decodeIfPresent(RemoteDeviceState.self, forKey: .state)) ?? .empty
    }
}

struct ConnectDevicesResponse: Codable {
    let ok: Bool
    let version: Int
    let serverTime: Double
    let devices: [RemoteDevice]

    enum CodingKeys: String, CodingKey {
        case ok, version, devices
        case serverTime = "server_time"
    }

    init(ok: Bool, version: Int, serverTime: Double, devices: [RemoteDevice]) {
        self.ok = ok
        self.version = version
        self.serverTime = serverTime
        self.devices = devices
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.ok = (try? c.decodeIfPresent(Bool.self, forKey: .ok)) ?? false
        self.version = (try? c.decodeIfPresent(Int.self, forKey: .version)) ?? 0
        self.serverTime = (try? c.decodeIfPresent(Double.self, forKey: .serverTime)) ?? 0
        self.devices = (try? c.decodeIfPresent([RemoteDevice].self, forKey: .devices)) ?? []
    }
}

struct ConnectCommandResponse: Codable {
    let ok: Bool
    let commandId: String?

    enum CodingKeys: String, CodingKey {
        case ok
        case commandId = "command_id"
    }
}

enum DJEffectMode: String, CaseIterable, Identifiable, Equatable {
    case normal = "normal"
    case slowedReverb = "slowed"
    case nightcore = "nightcore"
    case lofiVinyl = "lofi"
    case bass8D = "bass8d"

    var id: String { rawValue }

    var title: String {
        switch self {
        case .normal: return "Чистый"
        case .slowedReverb: return "Slowed + Reverb"
        case .nightcore: return "Nightcore"
        case .lofiVinyl: return "Lo-Fi Винил"
        case .bass8D: return "8D Бас"
        }
    }

    var shortTitle: String {
        switch self {
        case .normal: return "Оригинал"
        case .slowedReverb: return "Slowed"
        case .nightcore: return "Nightcore"
        case .lofiVinyl: return "Lo-Fi"
        case .bass8D: return "8D Бас"
        }
    }

    var icon: String {
        switch self {
        case .normal: return "waveform"
        case .slowedReverb: return "moon.stars.fill"
        case .nightcore: return "bolt.fill"
        case .lofiVinyl: return "record.circle"
        case .bass8D: return "headphones"
        }
    }

    var rate: Float {
        switch self {
        case .slowedReverb: return 0.84
        case .nightcore: return 1.18
        default: return 1.0
        }
    }

    var dspIndex: Int {
        switch self {
        case .normal: return 0
        case .slowedReverb: return 1
        case .nightcore: return 2
        case .lofiVinyl: return 3
        case .bass8D: return 4
        }
    }
}

struct ShareableUser: Codable, Identifiable, Equatable {
    let userId: Int
    let username: String
    let firstName: String
    let displayName: String

    var id: Int { userId }

    enum CodingKeys: String, CodingKey {
        case username
        case userId = "user_id"
        case firstName = "first_name"
        case displayName = "display_name"
    }
}

struct UsersListResponse: Codable {
    let ok: Bool
    let users: [ShareableUser]
}

struct SharedInboxItem: Codable, Identifiable, Equatable {
    let id: Int
    let kind: String
    let senderId: Int
    let senderName: String
    let title: String
    let subtitle: String
    let note: String
    let seen: Bool
    let createdAt: Int
    let track: Track?
    let playlist: PlaylistSummary?

    enum CodingKeys: String, CodingKey {
        case id, kind, title, subtitle, note, seen, track, playlist
        case senderId = "sender_id"
        case senderName = "sender_name"
        case createdAt = "created_at"
    }
}

struct InboxResponse: Codable {
    let ok: Bool
    let items: [SharedInboxItem]
    let unseenCount: Int

    enum CodingKeys: String, CodingKey {
        case ok, items
        case unseenCount = "unseen_count"
    }
}

struct ImportPlaylistResponse: Codable {
    let ok: Bool
    let playlistId: Int
    let importedCount: Int
    let playlist: PlaylistSummary?
    let error: String?

    enum CodingKeys: String, CodingKey {
        case ok, playlist, error
        case playlistId = "playlist_id"
        case importedCount = "imported_count"
    }
}

struct SyncPlaylistResponse: Codable {
    let ok: Bool
    let playlistId: Int
    let added: Int
    let moved: Int
    let removed: Int
    let totalCount: Int
    let playlist: PlaylistSummary?
    let error: String?

    enum CodingKeys: String, CodingKey {
        case ok, added, moved, removed, playlist, error
        case playlistId = "playlist_id"
        case totalCount = "total_count"
    }
}

struct ShareCodeResponse: Codable {
    let ok: Bool
    let shareCode: String?
    let sharedId: Int?
    let error: String?

    enum CodingKeys: String, CodingKey {
        case ok, error
        case shareCode = "share_code"
        case sharedId = "shared_id"
    }
}

struct SimpleActionResponse: Codable {
    let ok: Bool
    let kind: String?
    let playlistId: Int?
    let inboxUnseen: Int?
    let error: String?

    enum CodingKeys: String, CodingKey {
        case ok, kind, error
        case playlistId = "playlist_id"
        case inboxUnseen = "inbox_unseen"
    }
}

struct PublicInfoResponse: Codable {
    let ok: Bool
    let appName: String?
    let botUsername: String?

    enum CodingKeys: String, CodingKey {
        case ok
        case appName = "app_name"
        case botUsername = "bot_username"
    }
}
