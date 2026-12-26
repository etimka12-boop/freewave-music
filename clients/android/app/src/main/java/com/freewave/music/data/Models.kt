package com.freewave.music.data

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale

@Serializable
data class LibraryStats(
    @SerialName("cached_tracks") val cachedTracks: Int = 0,
    @SerialName("favorites_count") val favoritesCount: Int = 0,
    @SerialName("playlists_count") val playlistsCount: Int = 0,
    @SerialName("inbox_unseen") val inboxUnseen: Int = 0,
)

@Serializable
data class AppUserProfile(
    val name: String = "",
    val username: String = "",
)

@Serializable
data class AuthExchangeResponse(
    val ok: Boolean = false,
    val token: String = "",
    val user: AppUserProfile = AppUserProfile(),
)

@Serializable
data class MeResponse(
    val ok: Boolean = false,
    val user: AppUserProfile = AppUserProfile(),
    val stats: LibraryStats? = null,
)

@Serializable
data class WaveMode(
    val id: String,
    val title: String,
    val subtitle: String = "",
    val accent: String = "crimson",
)

@Serializable
data class Track(
    val id: Int = 0,
    val fingerprint: String = "",
    val artist: String = "",
    val title: String = "",
    val album: String = "",
    @SerialName("duration_s") val durationS: Int = 0,
    @SerialName("bitrate_kbps") val bitrateKbps: Int = 320,
    val source: String = "",
    @SerialName("is_uncensored") val isUncensored: Boolean = true,
    @SerialName("catalog_ref") val catalogRef: String = "",
    @SerialName("cover_url") val coverUrl: String = "",
    @SerialName("cover_proxy_path") val coverProxyPath: String = "",
    @SerialName("stream_path") val streamPath: String = "",
    val liked: Boolean = false,
) {
    val uniqueKey: String
        get() = fingerprint.ifBlank { "${artist.lowercase()}|${title.lowercase()}" }

    val parsedArtists: List<String>
        get() = ArtistParser.parse(artist, title)

    val formattedDuration: String
        get() {
            val s = maxOf(0, durationS)
            return String.format(Locale.US, "%d:%02d", s / 60, s % 60)
        }

    val qualityLabel: String
        get() {
            val br = if (bitrateKbps > 0) "${bitrateKbps}k" else "320k"
            return if (isUncensored) "$br • UNCENSORED" else br
        }
}

object ArtistParser {
    private val canonicalDuos = setOf(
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
    )

    private val titleFeatBracketRegex = Regex(
        """[\(\[]\s*(?:feat\.?|ft\.?|featuring|при\s+уч\.?|совм\.?\s+с)\s+([^\)\]]+)[\)\]]""",
        RegexOption.IGNORE_CASE,
    )
    private val titleFeatTrailingRegex = Regex(
        """\s+(?:feat\.?|ft\.?|featuring)\s+([^\(\[\)\]]+)$""",
        RegexOption.IGNORE_CASE,
    )
    private val primarySplitRegex = Regex(
        """(?:\s*(?:,|;|/|×)\s*|(?:^|\s)(?:feat\.?|ft\.?|featuring|при\s+уч\.?|совм\.?\s+с)(?:\s+|$)|\s+x\s+)""",
        RegexOption.IGNORE_CASE,
    )
    private val secondarySplitRegex = Regex(
        """\s*&\s*|\s+и\s+""",
        RegexOption.IGNORE_CASE,
    )
    private val prodTailRegex = Regex(
        """\s*,?\s*prod\.?\s+by\b.*$""",
        RegexOption.IGNORE_CASE,
    )
    private val trimChars = charArrayOf(' ', '\t', '\n', '\r', '(', ')', '[', ']', '"', '\'', '«', '»')

    fun parse(artist: String, title: String = ""): List<String> {
        val sources = mutableListOf<String>()
        val trimmedArtist = artist.trim()
        if (trimmedArtist.isNotEmpty()) {
            sources.add(trimmedArtist)
        }
        if (title.isNotBlank()) {
            for (rx in listOf(titleFeatBracketRegex, titleFeatTrailingRegex)) {
                for (m in rx.findAll(title)) {
                    val seg = m.groupValues.getOrNull(1)?.replace(prodTailRegex, "")?.trim().orEmpty()
                    if (seg.isNotEmpty()) sources.add(seg)
                }
            }
        }
        val result = mutableListOf<String>()
        val seen = HashSet<String>()
        for (src in sources) {
            for (rawPrimary in src.split(primarySplitRegex)) {
                val p = rawPrimary.trim(*trimChars)
                if (p.isEmpty()) continue
                val low = p.lowercase()
                if (low.startsWith("prod. by") || low.startsWith("prod by")) continue
                val subParts = if (low in canonicalDuos) listOf(p) else p.split(secondarySplitRegex)
                for (sub in subParts) {
                    val finalName = sub.trim(*trimChars)
                    val key = finalName.lowercase()
                    if (finalName.isEmpty() || key.startsWith("prod. by") || key.startsWith("prod by")) continue
                    if (seen.add(key)) {
                        result.add(finalName)
                    }
                }
            }
        }
        if (result.isEmpty() && trimmedArtist.isNotEmpty()) {
            return listOf(trimmedArtist)
        }
        return result
    }
}

@Serializable
data class PlaylistSummary(
    val id: Int,
    val title: String,
    val source: String = "custom",
    @SerialName("total_count") val totalCount: Int = 0,
    val covers: List<String> = emptyList(),
    @SerialName("has_source_url") val hasSourceUrl: Boolean = false,
    @SerialName("share_code") val shareCode: String = "",
) {
    val sourceBadge: String
        get() = when (source) {
            "favorites" -> "❤️ Коллекция"
            "vk" -> "VK Музыка"
            "yandex" -> "Яндекс"
            "spotify" -> "Spotify"
            "youtube" -> "YouTube"
            "soundcloud" -> "SoundCloud"
            "shared" -> "От друга"
            "deezer_release" -> "Релиз"
            else -> "Плейлист"
        }
}

@Serializable
data class ArtistItem(
    @SerialName("artist_id") val artistId: String = "",
    val name: String = "",
    @SerialName("nb_fan") val nbFan: Int = 0,
    @SerialName("picture_url") val pictureUrl: String = "",
    @SerialName("picture_proxy_path") val pictureProxyPath: String = "",
)

@Serializable
data class ReleaseItem(
    @SerialName("album_id") val albumId: String = "",
    @SerialName("release_key") val releaseKey: String = "",
    val artist: String = "",
    @SerialName("artist_id") val artistId: String = "",
    val title: String = "",
    @SerialName("record_type") val recordType: String = "single",
    @SerialName("release_date") val releaseDate: String = "",
    @SerialName("track_count") val trackCount: Int = 0,
    @SerialName("cover_url") val coverUrl: String = "",
    @SerialName("cover_proxy_path") val coverProxyPath: String = "",
    @SerialName("match_reason") val matchReason: String = "artist",
) {
    val stableId: String get() = albumId.ifBlank { releaseKey }

    val recordTypeBadge: String
        get() = when (recordType.lowercase()) {
            "album" -> "Альбом"
            "ep" -> "EP"
            else -> "Сингл"
        }

    val formattedReleaseDate: String
        get() {
            val dt = runCatching { LocalDate.parse(releaseDate) }.getOrNull() ?: return releaseDate
            val today = LocalDate.now()
            return when {
                dt == today -> "Сегодня"
                dt == today.minusDays(1) -> "Вчера"
                dt.year == today.year -> dt.format(ruShortFmt).replace(".", "")
                else -> dt.format(ruFullFmt).replace(".", "")
            }
        }

    companion object {
        private val ruLocale = Locale("ru", "RU")
        private val ruShortFmt = DateTimeFormatter.ofPattern("d MMM", ruLocale)
        private val ruFullFmt = DateTimeFormatter.ofPattern("d MMM yyyy", ruLocale)
    }
}

@Serializable
data class ReleasesResponse(
    val ok: Boolean = false,
    @SerialName("updated_date") val updatedDate: String = "",
    val releases: List<ReleaseItem> = emptyList(),
)

@Serializable
data class ReleaseDetailResponse(
    val ok: Boolean = false,
    @SerialName("album_id") val albumId: String = "",
    val title: String = "",
    val artist: String = "",
    @SerialName("release_date") val releaseDate: String = "",
    @SerialName("record_type") val recordType: String = "single",
    @SerialName("cover_proxy_path") val coverProxyPath: String = "",
    @SerialName("saved_playlist_id") val savedPlaylistId: Int = 0,
    val tracks: List<Track> = emptyList(),
)

@Serializable
data class HomePayload(
    val ok: Boolean = false,
    val stats: LibraryStats = LibraryStats(),
    @SerialName("wave_modes") val waveModes: List<WaveMode> = emptyList(),
    val recent: List<Track> = emptyList(),
    @SerialName("favorites_preview") val favoritesPreview: List<Track> = emptyList(),
    val playlists: List<PlaylistSummary> = emptyList(),
    @SerialName("top_artists") val topArtists: List<ArtistItem> = emptyList(),
    @SerialName("new_releases") val newReleases: List<ReleaseItem> = emptyList(),
    @SerialName("releases_updated_date") val releasesUpdatedDate: String = "",
)

@Serializable
data class FavoritesResponse(
    val ok: Boolean = false,
    @SerialName("playlist_id") val playlistId: Int = 0,
    val total: Int = 0,
    val offset: Int = 0,
    val tracks: List<Track> = emptyList(),
)

@Serializable
data class PlaylistsResponse(
    val ok: Boolean = false,
    val playlists: List<PlaylistSummary> = emptyList(),
)

@Serializable
data class PlaylistDetailResponse(
    val ok: Boolean = false,
    val playlist: PlaylistSummary,
    val offset: Int = 0,
    val tracks: List<Track> = emptyList(),
)

@Serializable
data class SearchPayload(
    val ok: Boolean = false,
    val query: String = "",
    val artists: List<ArtistItem> = emptyList(),
    val tracks: List<Track> = emptyList(),
)

@Serializable
data class ArtistDetailResponse(
    val ok: Boolean = false,
    val artist: ArtistItem = ArtistItem(),
    val tracks: List<Track> = emptyList(),
)

@Serializable
data class WaveNextResponse(
    val ok: Boolean = false,
    val mode: String = "balance",
    val tracks: List<Track> = emptyList(),
)

@Serializable
data class LikeActionResponse(
    val ok: Boolean = false,
    val liked: Boolean = false,
    val disliked: Boolean = false,
    @SerialName("track_id") val trackId: Int = 0,
)

@Serializable
data class OfflinePlaylistRecord(
    val id: Int,
    val title: String,
    val source: String = "custom",
    val covers: List<String> = emptyList(),
    val trackKeys: List<String> = emptyList(),
) {
    fun toSummary(): PlaylistSummary = PlaylistSummary(
        id = id,
        title = title,
        source = source,
        totalCount = trackKeys.size,
        covers = covers,
    )
}


@Serializable
data class RemoteDeviceState(
    val track: Track? = null,
    val queue: List<Track> = emptyList(),
    @SerialName("queue_index") val queueIndex: Int = 0,
    @SerialName("is_playing") val isPlaying: Boolean = false,
    @SerialName("is_buffering") val isBuffering: Boolean = false,
    val position: Double = 0.0,
    val duration: Double = 0.0,
    val volume: Double = 0.85,
    @SerialName("active_wave_mode") val activeWaveMode: String? = null,
    @SerialName("updated_at") val updatedAt: Double = 0.0,
)

@Serializable
data class RemoteDevice(
    @SerialName("device_id") val deviceId: String = "",
    val name: String = "Windows PC",
    val platform: String = "windows",
    @SerialName("can_receive") val canReceive: Boolean = true,
    val online: Boolean = true,
    val state: RemoteDeviceState = RemoteDeviceState(),
)

@Serializable
data class ConnectDevicesResponse(
    val ok: Boolean = false,
    val version: Int = 0,
    @SerialName("server_time") val serverTime: Double = 0.0,
    val devices: List<RemoteDevice> = emptyList(),
)

@Serializable
data class ConnectCommandResponse(
    val ok: Boolean = false,
    @SerialName("command_id") val commandId: String? = null,
)

@Serializable
data class BatchFavoritesResponse(
    val ok: Boolean = false,
    val added: Int = 0,
    val total: Int = 0,
    @SerialName("favorites_count") val favoritesCount: Int = 0,
)

@Serializable
data class SavePlaylistResponse(
    val ok: Boolean = false,
    val saved: Boolean = false,
    @SerialName("playlist_id") val playlistId: Int = 0,
    @SerialName("removed_id") val removedId: Int = 0,
    @SerialName("already_exists") val alreadyExists: Boolean = false,
    val playlist: PlaylistSummary? = null,
)

@Serializable
data class ShareableUser(
    @SerialName("user_id") val userId: Int = 0,
    val username: String = "",
    @SerialName("first_name") val firstName: String = "",
    @SerialName("display_name") val displayName: String = "",
)

@Serializable
data class UsersListResponse(
    val ok: Boolean = false,
    val users: List<ShareableUser> = emptyList(),
)

@Serializable
data class SharedInboxItem(
    val id: Int = 0,
    val kind: String = "track",
    @SerialName("sender_id") val senderId: Int = 0,
    @SerialName("sender_name") val senderName: String = "",
    val title: String = "",
    val subtitle: String = "",
    val note: String = "",
    val seen: Boolean = false,
    @SerialName("created_at") val createdAt: Long = 0,
    val track: Track? = null,
    val playlist: PlaylistSummary? = null,
)

@Serializable
data class InboxResponse(
    val ok: Boolean = false,
    val items: List<SharedInboxItem> = emptyList(),
    @SerialName("unseen_count") val unseenCount: Int = 0,
)

@Serializable
data class ImportPlaylistResponse(
    val ok: Boolean = false,
    @SerialName("playlist_id") val playlistId: Int = 0,
    @SerialName("imported_count") val importedCount: Int = 0,
    val playlist: PlaylistSummary? = null,
    val error: String? = null,
)

@Serializable
data class SyncPlaylistResponse(
    val ok: Boolean = false,
    @SerialName("playlist_id") val playlistId: Int = 0,
    val added: Int = 0,
    val moved: Int = 0,
    val removed: Int = 0,
    @SerialName("total_count") val totalCount: Int = 0,
    val playlist: PlaylistSummary? = null,
    val error: String? = null,
)

@Serializable
data class ShareCodeResponse(
    val ok: Boolean = false,
    @SerialName("share_code") val shareCode: String? = null,
    @SerialName("shared_id") val sharedId: Int? = null,
    val error: String? = null,
)

@Serializable
data class SimpleActionResponse(
    val ok: Boolean = false,
    val kind: String? = null,
    @SerialName("playlist_id") val playlistId: Int? = null,
    @SerialName("inbox_unseen") val inboxUnseen: Int? = null,
    val error: String? = null,
)

@Serializable
data class PublicInfoResponse(
    val ok: Boolean = false,
    @SerialName("app_name") val appName: String = "",
    @SerialName("bot_username") val botUsername: String = "",
)
