package com.freewave.music.data

import android.content.Context
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.builtins.ListSerializer
import okhttp3.Request
import java.io.File

data class BatchDownloadState(
    val title: String,
    val playlistId: Int,
    val total: Int,
    val completed: Int,
    val currentTrackName: String,
)

class OfflineManager(context: Context, private val apiClient: ApiClient) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)

    private val baseDir = File(context.filesDir, "offline").apply { mkdirs() }
    private val audioDir = File(baseDir, "audio").apply { mkdirs() }
    private val coverDir = File(baseDir, "covers").apply { mkdirs() }
    private val manifestFile = File(baseDir, "manifest.json")
    private val playlistsFile = File(baseDir, "playlists.json")

    private val _downloadedTracks = MutableStateFlow<List<Track>>(emptyList())
    val downloadedTracks: StateFlow<List<Track>> = _downloadedTracks.asStateFlow()

    private val _offlinePlaylists = MutableStateFlow<List<OfflinePlaylistRecord>>(emptyList())
    val offlinePlaylists: StateFlow<List<OfflinePlaylistRecord>> = _offlinePlaylists.asStateFlow()

    private val _activeDownloads = MutableStateFlow<Set<String>>(emptySet())
    val activeDownloads: StateFlow<Set<String>> = _activeDownloads.asStateFlow()

    private val _totalBytes = MutableStateFlow(0L)
    val totalBytes: StateFlow<Long> = _totalBytes.asStateFlow()

    private val _batchState = MutableStateFlow<BatchDownloadState?>(null)
    val batchState: StateFlow<BatchDownloadState?> = _batchState.asStateFlow()

    private var batchJob: Job? = null

    @Volatile
    private var downloadedKeys: Set<String> = emptySet()

    init {
        loadManifest()
        loadPlaylists()
    }

    private fun safeKey(raw: String): String =
        raw.replace(Regex("[^A-Za-z0-9._-]"), "_")

    fun localAudioFile(key: String): File? {
        val sk = safeKey(key)
        for (ext in listOf("mp3", "m4a")) {
            val f = File(audioDir, "$sk.$ext")
            if (f.isFile && f.length() > 4096L) return f
        }
        return null
    }

    fun localCoverFile(key: String): File? {
        val f = File(coverDir, "${safeKey(key)}.jpg")
        return if (f.isFile && f.length() > 256L) f else null
    }

    private fun syncDownloadedKeys() {
        downloadedKeys = _downloadedTracks.value.mapTo(HashSet()) { it.uniqueKey }
    }

    fun isDownloaded(key: String): Boolean = downloadedKeys.contains(key)

    fun isDownloading(key: String): Boolean = _activeDownloads.value.contains(key)

    fun downloadedCount(tracks: List<Track>): Int = tracks.count { isDownloaded(it.uniqueKey) }

    fun tracksForOfflinePlaylist(rec: OfflinePlaylistRecord): List<Track> {
        val byKey = _downloadedTracks.value.associateBy { it.uniqueKey }
        return rec.trackKeys.mapNotNull { byKey[it] }
    }

    fun offlineTracks(playlist: PlaylistSummary, isFavorites: Boolean): List<Track> {
        val rec = if (isFavorites) {
            _offlinePlaylists.value.firstOrNull { it.source == "favorites" }
        } else {
            _offlinePlaylists.value.firstOrNull { it.id == playlist.id && it.source == playlist.source }
                ?: if (playlist.id > 0) _offlinePlaylists.value.firstOrNull { it.id == playlist.id } else null
        }
        val result = (rec?.let { tracksForOfflinePlaylist(it) } ?: emptyList()).toMutableList()
        if (isFavorites) {
            val seen = result.mapTo(HashSet()) { it.uniqueKey }
            for (t in _downloadedTracks.value) {
                if (t.liked && seen.add(t.uniqueKey)) {
                    result.add(t)
                }
            }
        }
        return result
    }

    fun updateTrackLiked(key: String, liked: Boolean) {
        val cur = _downloadedTracks.value
        val idx = cur.indexOfFirst { it.uniqueKey == key }
        if (idx < 0 || cur[idx].liked == liked) return
        _downloadedTracks.value = cur.mapIndexed { i, t -> if (i == idx) t.copy(liked = liked) else t }
        saveManifest()
    }

    suspend fun download(track: Track): Boolean {
        val key = track.uniqueKey
        if (key.isBlank()) return false
        if (isDownloaded(key)) return true
        if (_activeDownloads.value.contains(key)) return false

        val streamUrl = apiClient.authenticatedUrl(track.streamPath) ?: return false
        _activeDownloads.value = _activeDownloads.value + key
        return try {
            val ok = withContext(Dispatchers.IO) {
                val req = Request.Builder().url(streamUrl).get().build()
                apiClient.httpClient.newCall(req).execute().use { resp ->
                    if (!resp.isSuccessful) return@withContext false
                    val ctype = (resp.header("Content-Type") ?: "").lowercase()
                    val ext = if (ctype.contains("mp4") || ctype.contains("m4a")) "m4a" else "mp3"
                    val sk = safeKey(key)
                    val part = File(audioDir, "$sk.$ext.part")
                    val dest = File(audioDir, "$sk.$ext")
                    resp.body?.byteStream()?.use { input ->
                        part.outputStream().use { out -> input.copyTo(out) }
                    } ?: return@withContext false
                    if (part.length() <= 4096L) {
                        part.delete()
                        return@withContext false
                    }
                    if (dest.exists()) dest.delete()
                    part.renameTo(dest)

                    val covUrl = apiClient.authenticatedUrl(track.coverProxyPath)
                    if (!covUrl.isNullOrBlank()) {
                        runCatching {
                            val creq = Request.Builder().url(covUrl).get().build()
                            apiClient.httpClient.newCall(creq).execute().use { cr ->
                                if (cr.isSuccessful) {
                                    val bytes = cr.body?.bytes()
                                    if (bytes != null && bytes.size > 256) {
                                        File(coverDir, "$sk.jpg").writeBytes(bytes)
                                    }
                                }
                            }
                        }
                    }
                    true
                }
            }
            if (ok) {
                if (_downloadedTracks.value.none { it.uniqueKey == key }) {
                    _downloadedTracks.value = listOf(track) + _downloadedTracks.value
                    syncDownloadedKeys()
                }
                saveManifest()
                recalcSize()
            }
            ok
        } catch (_: Exception) {
            false
        } finally {
            _activeDownloads.value = _activeDownloads.value - key
        }
    }

    fun downloadPlaylist(
        playlist: PlaylistSummary,
        preloadedTracks: List<Track>? = null,
        isFavorites: Boolean = false,
        onComplete: ((Int) -> Unit)? = null,
    ) {
        cancelBatch()
        _batchState.value = BatchDownloadState(
            title = playlist.title,
            playlistId = playlist.id,
            total = maxOf(1, preloadedTracks?.size ?: playlist.totalCount),
            completed = 0,
            currentTrackName = "Получаю список треков...",
        )

        batchJob = scope.launch {
            try {
                var resolved = playlist
                val allTracks: List<Track> = when {
                    !preloadedTracks.isNullOrEmpty() && preloadedTracks.size >= playlist.totalCount -> preloadedTracks
                    isFavorites -> runCatching { apiClient.fetchAllFavorites() }.getOrElse { preloadedTracks ?: emptyList() }
                    playlist.id > 0 -> runCatching {
                        val (meta, list) = apiClient.fetchAllPlaylistTracks(playlist.id)
                        resolved = meta
                        list
                    }.getOrElse { preloadedTracks ?: emptyList() }
                    else -> preloadedTracks ?: emptyList()
                }
                if (allTracks.isEmpty() || !isActive) return@launch

                val rec = OfflinePlaylistRecord(
                    id = resolved.id,
                    title = resolved.title,
                    source = if (isFavorites) "favorites" else resolved.source,
                    covers = resolved.covers,
                    trackKeys = allTracks.map { it.uniqueKey },
                )
                val nextPls = _offlinePlaylists.value.toMutableList()
                val idx = nextPls.indexOfFirst {
                    (rec.source == "favorites" && it.source == "favorites") || (it.id == rec.id && it.source == rec.source)
                }
                if (idx >= 0) nextPls[idx] = rec else nextPls.add(0, rec)
                _offlinePlaylists.value = nextPls
                savePlaylists()

                var done = 0
                for (tr in allTracks) {
                    if (!isActive) break
                    _batchState.value = BatchDownloadState(
                        title = resolved.title,
                        playlistId = resolved.id,
                        total = allTracks.size,
                        completed = done,
                        currentTrackName = "${tr.artist} — ${tr.title}",
                    )
                    if (!isDownloaded(tr.uniqueKey)) {
                        download(tr)
                    }
                    done += 1
                    _batchState.value = _batchState.value?.copy(completed = done)
                }
                if (isActive) onComplete?.invoke(done)
            } finally {
                _batchState.value = null
            }
        }
    }

    fun cancelBatch() {
        batchJob?.cancel()
        batchJob = null
        _batchState.value = null
    }

    fun removeOfflinePlaylist(playlistId: Int) {
        if (playlistId <= 0) return
        val next = _offlinePlaylists.value.filterNot { it.id == playlistId }
        if (next.size != _offlinePlaylists.value.size) {
            _offlinePlaylists.value = next
            savePlaylists()
        }
    }

    fun remove(key: String) {
        val sk = safeKey(key)
        for (ext in listOf("mp3", "m4a")) {
            File(audioDir, "$sk.$ext").delete()
        }
        File(coverDir, "$sk.jpg").delete()
        _downloadedTracks.value = _downloadedTracks.value.filterNot { it.uniqueKey == key }
        syncDownloadedKeys()
        saveManifest()
        recalcSize()
    }

    fun clearAll() {
        cancelBatch()
        audioDir.listFiles()?.forEach { it.delete() }
        coverDir.listFiles()?.forEach { it.delete() }
        _downloadedTracks.value = emptyList()
        syncDownloadedKeys()
        _offlinePlaylists.value = emptyList()
        saveManifest()
        savePlaylists()
        recalcSize()
    }

    fun formattedSize(): String {
        val b = _totalBytes.value
        val mb = b / (1024.0 * 1024.0)
        return if (mb >= 1024.0) String.format("%.2f ГБ", mb / 1024.0) else String.format("%.1f МБ", mb)
    }

    private fun loadManifest() {
        if (!manifestFile.isFile) return
        val items = runCatching {
            apiClient.json.decodeFromString(
                ListSerializer(Track.serializer()),
                manifestFile.readText()
            )
        }.getOrNull() ?: emptyList()
        _downloadedTracks.value = items.filter { localAudioFile(it.uniqueKey) != null }
        syncDownloadedKeys()
        recalcSize()
    }

    private fun saveManifest() {
        runCatching {
            manifestFile.writeText(
                apiClient.json.encodeToString(ListSerializer(Track.serializer()), _downloadedTracks.value)
            )
        }
    }

    private fun loadPlaylists() {
        if (!playlistsFile.isFile) return
        val loaded = runCatching {
            apiClient.json.decodeFromString(
                ListSerializer(OfflinePlaylistRecord.serializer()),
                playlistsFile.readText()
            )
        }.getOrNull() ?: emptyList()
        val favRecords = loaded.filter { it.source == "favorites" }
        val bestFav = if (favRecords.size > 1) favRecords.maxByOrNull { it.trackKeys.size } else null
        if (bestFav != null) {
            val deduped = mutableListOf<OfflinePlaylistRecord>()
            var keptFav = false
            for (item in loaded) {
                if (item.source == "favorites") {
                    if (!keptFav) {
                        deduped.add(bestFav)
                        keptFav = true
                    }
                } else {
                    deduped.add(item)
                }
            }
            _offlinePlaylists.value = deduped
            savePlaylists()
        } else {
            _offlinePlaylists.value = loaded
        }
    }

    private fun savePlaylists() {
        runCatching {
            playlistsFile.writeText(
                apiClient.json.encodeToString(ListSerializer(OfflinePlaylistRecord.serializer()), _offlinePlaylists.value)
            )
        }
    }

    private fun recalcSize() {
        var total = 0L
        audioDir.listFiles()?.forEach { total += it.length() }
        coverDir.listFiles()?.forEach { total += it.length() }
        _totalBytes.value = total
    }
}
