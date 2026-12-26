package com.freewave.music.data

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.Uri
import android.os.Build
import android.util.Base64
import com.freewave.music.BuildConfig
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.net.URLEncoder
import java.util.concurrent.TimeUnit

class ApiException(val statusCode: Int, message: String) : IOException(message)

class ApiClient(context: Context) {
    private val appContext = context.applicationContext
    private val prefs = appContext.getSharedPreferences("fw_auth", Context.MODE_PRIVATE)
    private val embeddedBaseUrl = BuildConfig.API_BASE_URL.trim().trimEnd('/')

    private val _serverUrl = MutableStateFlow(resolveInitialUrl())
    val serverUrl: StateFlow<String> = _serverUrl.asStateFlow()

    private val _serverAppName = MutableStateFlow("")
    val serverAppName: StateFlow<String> = _serverAppName.asStateFlow()

    private val _serverBotUsername = MutableStateFlow("")
    val serverBotUsername: StateFlow<String> = _serverBotUsername.asStateFlow()

    val baseUrl: String
        get() = _serverUrl.value

    private fun resolveInitialUrl(): String {
        val custom = normalizeServerUrl(prefs.getString("custom_server_url", "") ?: "")
        return if (custom.isNotEmpty()) custom else normalizeServerUrl(embeddedBaseUrl)
    }

    fun normalizeServerUrl(raw: String): String {
        var cleaned = raw.trim().trimEnd('/')
        if (cleaned.isEmpty()) return ""
        val lower = cleaned.lowercase()
        if (!lower.startsWith("http://") && !lower.startsWith("https://")) {
            val isLocal = lower.startsWith("localhost") ||
                lower.startsWith("127.") ||
                lower.startsWith("10.") ||
                lower.startsWith("192.168.") ||
                lower.startsWith("100.")
            cleaned = (if (isLocal) "http://" else "https://") + cleaned
        }
        return cleaned
    }

    fun setServerUrl(raw: String): String {
        val norm = normalizeServerUrl(raw)
        if (norm.isEmpty()) {
            prefs.edit().remove("custom_server_url").apply()
            _serverUrl.value = normalizeServerUrl(embeddedBaseUrl)
        } else {
            prefs.edit().putString("custom_server_url", norm).apply()
            _serverUrl.value = norm
        }
        return _serverUrl.value
    }

    suspend fun fetchPublicInfo(rawUrl: String? = null): PublicInfoResponse = withContext(Dispatchers.IO) {
        val target = normalizeServerUrl(rawUrl ?: _serverUrl.value)
        if (target.isBlank()) throw ApiException(-1, "Укажи адрес сервера (https://...)")
        val req = Request.Builder().url("$target/api/app/public_info").get().build()
        val client = httpClient.newBuilder().readTimeout(10, TimeUnit.SECONDS).build()
        val resp = try {
            client.newCall(req).execute()
        } catch (_: Exception) {
            throw ApiException(-1, "Сервер не отвечает — проверь адрес и порт")
        }
        resp.use { r ->
            val raw = r.body?.string() ?: ""
            if (!r.isSuccessful) throw ApiException(r.code, "Сервер вернул ошибку (${r.code})")
            val parsed = runCatching { json.decodeFromString<PublicInfoResponse>(raw) }.getOrNull()
                ?: throw ApiException(-2, "Некорректный ответ сервера")
            if (!parsed.ok) throw ApiException(-3, "Это не сервер FreeWave")
            setServerUrl(target)
            _serverAppName.value = parsed.appName.trim().ifEmpty { "FreeWave" }
            _serverBotUsername.value = parsed.botUsername.trim().trimStart('@')
            parsed
        }
    }

    val json = Json {
        ignoreUnknownKeys = true
        coerceInputValues = true
    }

    val httpClient: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(45, TimeUnit.SECONDS)
        .writeTimeout(30, TimeUnit.SECONDS)
        .build()

    private val _isAuthenticated = MutableStateFlow(false)
    val isAuthenticated: StateFlow<Boolean> = _isAuthenticated.asStateFlow()

    private val _isConnected = MutableStateFlow(false)
    val isConnected: StateFlow<Boolean> = _isConnected.asStateFlow()

    private val _userName = MutableStateFlow("")
    val userName: StateFlow<String> = _userName.asStateFlow()

    private val _userHandle = MutableStateFlow("")
    val userHandle: StateFlow<String> = _userHandle.asStateFlow()

    private val _lastStats = MutableStateFlow(LibraryStats())
    val lastStats: StateFlow<LibraryStats> = _lastStats.asStateFlow()

    private val _libraryRevision = MutableStateFlow(0)
    val libraryRevision: StateFlow<Int> = _libraryRevision.asStateFlow()

    @Volatile
    var sessionToken: String = ""
        private set

    init {
        val tok = (prefs.getString("token", "") ?: "").trim()
        sessionToken = tok
        _userName.value = prefs.getString("name", "") ?: ""
        _userHandle.value = prefs.getString("handle", "") ?: ""
        _isAuthenticated.value = tok.isNotEmpty() && baseUrl.isNotEmpty()
        _isConnected.value = _isAuthenticated.value
        registerNetworkCallback()
    }

    private fun registerNetworkCallback() {
        runCatching {
            val cm = appContext.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager ?: return
            val active = cm.getNetworkCapabilities(cm.activeNetwork)
            if (active == null || !active.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)) {
                _isConnected.value = false
            }
            cm.registerDefaultNetworkCallback(object : ConnectivityManager.NetworkCallback() {
                override fun onAvailable(network: Network) {
                    if (_isAuthenticated.value) {
                        _isConnected.value = true
                    }
                }

                override fun onLost(network: Network) {
                    val cap = cm.getNetworkCapabilities(cm.activeNetwork)
                    val stillOnline = cap != null && cap.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
                    if (!stillOnline) {
                        _isConnected.value = false
                    }
                }
            })
        }
    }

    fun authenticatedUrl(pathOrUrl: String): String? {
        if (pathOrUrl.isBlank() || baseUrl.isBlank()) return null
        val full = when {
            pathOrUrl.startsWith("http://") || pathOrUrl.startsWith("https://") -> pathOrUrl
            pathOrUrl.startsWith("/") -> baseUrl + pathOrUrl
            else -> "$baseUrl/$pathOrUrl"
        }
        val uri = Uri.parse(full)
        val tok = sessionToken
        if (tok.isBlank() || uri.getQueryParameter("token") != null) return full
        return uri.buildUpon().appendQueryParameter("token", tok).build().toString()
    }

    private fun persistSession(token: String, user: AppUserProfile) {
        val cleanName = user.name.trim().ifEmpty { "Слушатель" }
        val rawHandle = user.username.trim()
        val formattedHandle = when {
            rawHandle.isEmpty() -> ""
            rawHandle.startsWith("@") -> rawHandle
            else -> "@$rawHandle"
        }
        sessionToken = token
        _userName.value = cleanName
        _userHandle.value = formattedHandle
        _isAuthenticated.value = true
        _isConnected.value = true
        prefs.edit()
            .putString("token", token)
            .putString("name", cleanName)
            .putString("handle", formattedHandle)
            .apply()
    }

    private fun clearLocalSession() {
        sessionToken = ""
        _userName.value = ""
        _userHandle.value = ""
        _isAuthenticated.value = false
        _isConnected.value = false
        prefs.edit()
            .remove("token")
            .remove("name")
            .remove("handle")
            .apply()
        runCatching { File(appContext.cacheDir, "hm_home_cache.json").delete() }
        runCatching { File(appContext.cacheDir, "hm_playlists_cache.json").delete() }
        runCatching {
            appContext.cacheDir.listFiles()?.forEach { f ->
                if (f.name.startsWith("hm_pl_tracks_") && f.name.endsWith(".json")) {
                    f.delete()
                }
            }
        }
    }

    private fun friendlyError(status: Int, body: String = ""): ApiException {
        val serverErr = runCatching { JSONObject(body).optString("error", "").trim() }.getOrDefault("")
        val msg = when {
            serverErr.isNotBlank() && status in 400..499 && status != 401 -> serverErr
            status == 401 -> "Неверный или просроченный код"
            status == 429 -> "Слишком много попыток — подожди немного"
            else -> "Нет связи с медиатекой"
        }
        return ApiException(status, msg)
    }

    private suspend inline fun <reified T> requestJson(
        path: String,
        method: String = "GET",
        jsonBody: String? = null,
        includeAuth: Boolean = true,
        silent: Boolean = false,
        timeoutMs: Long? = null,
    ): T = withContext(Dispatchers.IO) {
        if (baseUrl.isBlank()) throw friendlyError(-1)
        val client = if (timeoutMs != null) {
            httpClient.newBuilder().readTimeout(timeoutMs, TimeUnit.MILLISECONDS).build()
        } else {
            httpClient
        }
        val maxAttempts = if (method == "GET") 2 else 1
        var lastError: ApiException? = null
        for (attempt in 0 until maxAttempts) {
            val reqBuilder = Request.Builder().url(baseUrl + path)
            if (includeAuth && sessionToken.isNotBlank()) {
                reqBuilder.header("Authorization", "Bearer $sessionToken")
            }
            if (jsonBody != null) {
                reqBuilder.method(method, jsonBody.toRequestBody("application/json; charset=utf-8".toMediaType()))
            } else if (method == "POST") {
                reqBuilder.post("{}".toRequestBody("application/json; charset=utf-8".toMediaType()))
            } else {
                reqBuilder.get()
            }

            val resp = try {
                client.newCall(reqBuilder.build()).execute()
            } catch (_: Exception) {
                if (attempt + 1 < maxAttempts) {
                    kotlinx.coroutines.delay(450)
                    continue
                }
                if (includeAuth && !silent) _isConnected.value = false
                throw friendlyError(-1)
            }

            var retryNeeded = false
            resp.use { r ->
                val raw = r.body?.string() ?: ""
                if (!r.isSuccessful) {
                    if (attempt + 1 < maxAttempts && r.code in listOf(502, 503, 504)) {
                        retryNeeded = true
                        lastError = friendlyError(r.code, raw)
                        return@use
                    }
                    if (includeAuth && r.code == 401 && raw.contains("unauthorized", ignoreCase = true)) {
                        clearLocalSession()
                    }
                    throw friendlyError(r.code, raw)
                }
                if (includeAuth && !silent) _isConnected.value = true
                return@withContext json.decodeFromString<T>(raw)
            }
            if (retryNeeded) {
                kotlinx.coroutines.delay(450)
                continue
            }
        }
        throw (lastError ?: friendlyError(-1))
    }

    suspend fun exchangeLoginCode(code: String) {
        val dev = "${Build.MANUFACTURER} ${Build.MODEL}".trim().take(48).ifEmpty { "Android" }
        val payload = JSONObject().put("code", code.trim()).put("device_name", dev).toString()
        val res: AuthExchangeResponse = requestJson(
            path = "/api/app/auth/exchange",
            method = "POST",
            jsonBody = payload,
            includeAuth = false,
        )
        persistSession(res.token, res.user)
    }

    suspend fun refreshProfile() {
        if (!_isAuthenticated.value) return
        runCatching {
            val me: MeResponse = requestJson("/api/app/me")
            if (me.user.name.isNotBlank()) _userName.value = me.user.name.trim()
            val h = me.user.username.trim()
            _userHandle.value = if (h.isEmpty()) "" else if (h.startsWith("@")) h else "@$h"
            me.stats?.let { _lastStats.value = it }
            _isConnected.value = true
        }
    }

    suspend fun logout() {
        if (sessionToken.isNotBlank() && baseUrl.isNotBlank()) {
            runCatching {
                requestJson<JSONObject>("/api/app/auth/logout", method = "POST")
            }
        }
        clearLocalSession()
    }

    fun loadCachedHome(): HomePayload? {
        val f = File(appContext.cacheDir, "hm_home_cache.json")
        if (!f.isFile) return null
        return runCatching { json.decodeFromString<HomePayload>(f.readText()) }.getOrNull()
    }

    fun saveCachedHome(payload: HomePayload) {
        runCatching {
            File(appContext.cacheDir, "hm_home_cache.json")
                .writeText(json.encodeToString(HomePayload.serializer(), payload))
        }
    }

    fun loadCachedPlaylists(): List<PlaylistSummary>? {
        val f = File(appContext.cacheDir, "hm_playlists_cache.json")
        if (!f.isFile) return null
        return runCatching { json.decodeFromString<List<PlaylistSummary>>(f.readText()) }.getOrNull()
    }

    fun saveCachedPlaylists(list: List<PlaylistSummary>) {
        runCatching {
            val wrapper = json.encodeToString(PlaylistsResponse.serializer(), PlaylistsResponse(ok = true, playlists = list))
            File(appContext.cacheDir, "hm_playlists_cache.json")
                .writeText(json.decodeFromString<PlaylistsResponse>(wrapper).playlists.let {
                    json.encodeToString(kotlinx.serialization.builtins.ListSerializer(PlaylistSummary.serializer()), it)
                })
        }
    }

    private fun playlistTracksCacheFile(playlistId: Int, isFavorites: Boolean): File =
        File(appContext.cacheDir, if (isFavorites) "hm_pl_tracks_fav.json" else "hm_pl_tracks_${playlistId}.json")

    fun loadCachedPlaylistTracks(playlistId: Int, isFavorites: Boolean): List<Track>? {
        val f = playlistTracksCacheFile(playlistId, isFavorites)
        if (!f.isFile) return null
        return runCatching {
            json.decodeFromString(kotlinx.serialization.builtins.ListSerializer(Track.serializer()), f.readText())
        }.getOrNull()
    }

    fun saveCachedPlaylistTracks(tracks: List<Track>, playlistId: Int, isFavorites: Boolean) {
        runCatching {
            playlistTracksCacheFile(playlistId, isFavorites).writeText(
                json.encodeToString(kotlinx.serialization.builtins.ListSerializer(Track.serializer()), tracks)
            )
        }
    }

    suspend fun fetchHome(): HomePayload {
        val res: HomePayload = requestJson("/api/app/home")
        _lastStats.value = res.stats
        return res
    }

    suspend fun fetchReleases(forceRefresh: Boolean = false): ReleasesResponse {
        val suffix = if (forceRefresh) "?refresh=1" else ""
        return requestJson("/api/app/releases$suffix")
    }

    suspend fun fetchReleaseDetail(albumId: String): ReleaseDetailResponse {
        val enc = URLEncoder.encode(albumId.trim(), "UTF-8").replace("+", "%20")
        return requestJson("/api/app/releases/$enc")
    }

    suspend fun fetchTrackAlbum(track: Track): ReleaseDetailResponse {
        val qs = listOf(
            "artist" to track.artist,
            "title" to track.title,
            "album" to track.album,
            "catalog_ref" to track.catalogRef,
        ).joinToString("&") { (k, v) -> "${k}=${URLEncoder.encode(v, "UTF-8")}" }
        return requestJson("/api/app/track/album?$qs")
    }

    suspend fun fetchFavorites(offset: Int = 0, limit: Int = 50): FavoritesResponse =
        requestJson("/api/app/favorites?offset=$offset&limit=$limit")

    suspend fun fetchAllFavorites(): List<Track> {
        val all = mutableListOf<Track>()
        var offset = 0
        val pageSize = 200
        while (true) {
            val resp = fetchFavorites(offset = offset, limit = pageSize)
            all.addAll(resp.tracks)
            if (resp.tracks.size < pageSize || all.size >= resp.total) break
            offset += pageSize
        }
        return all
    }

    suspend fun fetchPlaylists(): List<PlaylistSummary> =
        requestJson<PlaylistsResponse>("/api/app/playlists").playlists

    suspend fun fetchPlaylistDetail(playlistId: Int, offset: Int = 0, limit: Int = 100): PlaylistDetailResponse =
        requestJson("/api/app/playlists/$playlistId?offset=$offset&limit=$limit")

    suspend fun fetchAllPlaylistTracks(playlistId: Int): Pair<PlaylistSummary, List<Track>> {
        val all = mutableListOf<Track>()
        var offset = 0
        val pageSize = 200
        var meta: PlaylistSummary? = null
        while (true) {
            val resp = fetchPlaylistDetail(playlistId, offset = offset, limit = pageSize)
            meta = resp.playlist
            all.addAll(resp.tracks)
            if (resp.tracks.size < pageSize || all.size >= resp.playlist.totalCount) break
            offset += pageSize
        }
        return (meta ?: PlaylistSummary(id = playlistId, title = "Плейлист", totalCount = all.size)) to all
    }

    suspend fun search(query: String): SearchPayload {
        val enc = URLEncoder.encode(query, "UTF-8")
        return requestJson("/api/app/search?q=$enc")
    }

    suspend fun fetchArtistDetail(artistId: String, name: String): ArtistDetailResponse {
        val safeId = artistId.trim().ifBlank { "0" }
        val aid = URLEncoder.encode(safeId, "UTF-8").replace("+", "%20")
        val nm = URLEncoder.encode(name, "UTF-8")
        return requestJson("/api/app/artist/$aid?name=$nm")
    }

    suspend fun nextWave(mode: String? = null, seedArtist: String = "", seedTitle: String = "", count: Int = 10): WaveNextResponse {
        val body = JSONObject().put("count", count)
        if (!mode.isNullOrBlank()) body.put("mode", mode)
        if (seedArtist.isNotBlank()) body.put("seed_artist", seedArtist)
        if (seedTitle.isNotBlank()) body.put("seed_title", seedTitle)
        return requestJson("/api/app/wave/next", method = "POST", jsonBody = body.toString())
    }

    suspend fun toggleLike(track: Track, targetLiked: Boolean): LikeActionResponse {
        val body = JSONObject()
            .put("track_id", track.id)
            .put("artist", track.artist)
            .put("title", track.title)
            .put("album", track.album)
            .put("duration_s", track.durationS)
            .put("catalog_ref", track.catalogRef)
            .put("mode", if (targetLiked) "like" else "unlike")
        return requestJson("/api/app/like", method = "POST", jsonBody = body.toString())
    }

    suspend fun sendDislike(track: Track): LikeActionResponse {
        val body = JSONObject()
            .put("track_id", track.id)
            .put("artist", track.artist)
            .put("title", track.title)
            .put("album", track.album)
            .put("duration_s", track.durationS)
            .put("catalog_ref", track.catalogRef)
        return requestJson("/api/app/dislike", method = "POST", jsonBody = body.toString())
    }

    suspend fun recordPlayEvent(track: Track) {
        val body = JSONObject()
            .put("artist", track.artist)
            .put("title", track.title)
            .put("catalog_ref", track.catalogRef)
        runCatching {
            requestJson<LikeActionResponse>("/api/app/play_event", method = "POST", jsonBody = body.toString())
        }
    }

    suspend fun prefetchTracks(tracks: List<Track>) {
        if (!_isAuthenticated.value || tracks.isEmpty()) return
        val arr = JSONArray()
        for (tr in tracks.take(3)) {
            arr.put(
                JSONObject()
                    .put("track_id", tr.id)
                    .put("fingerprint", tr.fingerprint)
                    .put("artist", tr.artist)
                    .put("title", tr.title)
                    .put("catalog_ref", tr.catalogRef)
                    .put("cover_url", tr.coverUrl)
                    .put("duration_s", tr.durationS)
            )
        }
        val body = JSONObject().put("tracks", arr).toString()
        runCatching {
            requestJson<AuthExchangeResponse>("/api/app/prefetch", method = "POST", jsonBody = body)
        }
    }
    private fun trackToJsonObject(tr: Track): JSONObject = JSONObject()
        .put("id", tr.id)
        .put("fingerprint", tr.fingerprint)
        .put("artist", tr.artist)
        .put("title", tr.title)
        .put("album", tr.album)
        .put("duration_s", tr.durationS)
        .put("bitrate_kbps", tr.bitrateKbps)
        .put("source", tr.source)
        .put("is_uncensored", tr.isUncensored)
        .put("catalog_ref", tr.catalogRef)
        .put("cover_url", tr.coverUrl)
        .put("cover_proxy_path", tr.coverProxyPath)
        .put("stream_path", tr.streamPath)
        .put("liked", tr.liked)

    fun tracksToJsonArray(tracks: List<Track>): org.json.JSONArray {
        val arr = org.json.JSONArray()
        for (tr in tracks) arr.put(trackToJsonObject(tr))
        return arr
    }

    fun trackToJson(tr: Track): JSONObject = trackToJsonObject(tr)

    suspend fun fetchConnectDevices(waitVersion: Int? = null, timeout: Int = 15): ConnectDevicesResponse {
        if (sessionToken.isBlank()) return ConnectDevicesResponse(ok = true)
        val path = if (waitVersion != null) {
            "/api/app/connect/devices?wait_version=$waitVersion&timeout=$timeout"
        } else {
            "/api/app/connect/devices"
        }
        return requestJson(path = path, method = "GET", silent = waitVersion != null)
    }

    suspend fun sendConnectCommand(
        targetDeviceId: String,
        action: String,
        payload: JSONObject = JSONObject(),
    ): ConnectCommandResponse {
        val dev = "${Build.MANUFACTURER} ${Build.MODEL}".trim().take(48).ifEmpty { "Android" }
        val body = JSONObject()
            .put("target_device_id", targetDeviceId)
            .put("action", action)
            .put("payload", payload)
            .put("from_device", dev)
            .toString()
        return requestJson(
            path = "/api/app/connect/command",
            method = "POST",
            jsonBody = body,
            silent = true,
        )
    }

    // ---- Playlist Save / Like-All / Import / Sync / Social ----

    suspend fun savePlaylistToLibrary(
        albumId: String? = null,
        title: String,
        source: String = "deezer_release",
        tracks: List<Track>,
        mode: String = "toggle",
    ): SavePlaylistResponse {
        val obj = JSONObject()
            .put("title", title)
            .put("source", source)
            .put("mode", mode)
            .put("tracks", tracksToJsonArray(tracks))
        if (!albumId.isNullOrBlank()) {
            obj.put("album_id", albumId)
            obj.put("source_url", "https://www.deezer.com/album/$albumId")
        }
        val res: SavePlaylistResponse = requestJson(
            path = "/api/app/playlists/save",
            method = "POST",
            jsonBody = obj.toString(),
        )
        if (res.ok) _libraryRevision.value += 1
        return res
    }

    suspend fun likeAllPlaylist(playlistId: Int): BatchFavoritesResponse {
        val res: BatchFavoritesResponse = requestJson(
            path = "/api/app/playlists/$playlistId/like_all",
            method = "POST",
            jsonBody = "{}",
        )
        if (res.ok) _libraryRevision.value += 1
        return res
    }

    suspend fun addFavoritesBatch(tracks: List<Track>): BatchFavoritesResponse {
        val body = JSONObject().put("tracks", tracksToJsonArray(tracks)).toString()
        val res: BatchFavoritesResponse = requestJson(
            path = "/api/app/favorites/batch",
            method = "POST",
            jsonBody = body,
        )
        if (res.ok) _libraryRevision.value += 1
        return res
    }

    suspend fun deletePlaylist(playlistId: Int): SimpleActionResponse {
        val res: SimpleActionResponse = requestJson(
            path = "/api/app/playlists/$playlistId/delete",
            method = "POST",
            jsonBody = "{}",
        )
        if (res.ok) _libraryRevision.value += 1
        return res
    }

    suspend fun importPlaylist(
        url: String? = null,
        yandexToken: String? = null,
        yandexLikes: Boolean = false,
        title: String? = null,
        text: String? = null,
        filename: String? = null,
        fileBytes: ByteArray? = null,
    ): ImportPlaylistResponse {
        val obj = JSONObject()
        if (!url.isNullOrBlank()) obj.put("url", url.trim())
        if (!yandexToken.isNullOrBlank()) obj.put("yandex_token", yandexToken.trim())
        if (yandexLikes) obj.put("yandex_likes", true)
        if (!title.isNullOrBlank()) obj.put("title", title.trim())
        if (!text.isNullOrBlank()) obj.put("text", text.trim())
        if (!filename.isNullOrBlank()) obj.put("filename", filename.trim())
        if (fileBytes != null && fileBytes.isNotEmpty()) {
            obj.put("file_base64", Base64.encodeToString(fileBytes, Base64.NO_WRAP))
        }
        val res: ImportPlaylistResponse = requestJson(
            path = "/api/app/playlists/import",
            method = "POST",
            jsonBody = obj.toString(),
            timeoutMs = 90_000L,
        )
        if (res.ok) _libraryRevision.value += 1
        return res
    }

    suspend fun syncPlaylist(playlistId: Int, yandexToken: String? = null): SyncPlaylistResponse {
        val obj = JSONObject()
        if (!yandexToken.isNullOrBlank()) obj.put("yandex_token", yandexToken.trim())
        val res: SyncPlaylistResponse = requestJson(
            path = "/api/app/playlists/$playlistId/sync",
            method = "POST",
            jsonBody = obj.toString(),
            timeoutMs = 75_000L,
        )
        if (res.ok) _libraryRevision.value += 1
        return res
    }

    suspend fun ensureShareCode(playlistId: Int): String {
        val res: ShareCodeResponse = requestJson(
            path = "/api/app/playlists/$playlistId/share_code",
            method = "POST",
            jsonBody = "{}",
        )
        return res.shareCode ?: ""
    }

    suspend fun fetchShareUsers(): List<ShareableUser> {
        val res: UsersListResponse = requestJson("/api/app/users")
        return res.users
    }

    suspend fun shareTrack(track: Track, recipientId: Int, note: String = "") {
        val body = JSONObject()
            .put("recipient_id", recipientId)
            .put("artist", track.artist)
            .put("title", track.title)
            .put("album", track.album)
            .put("duration_s", track.durationS)
            .put("catalog_ref", track.catalogRef)
            .put("cover_url", track.coverUrl)
            .put("note", note)
            .toString()
        requestJson<SimpleActionResponse>("/api/app/share/track", method = "POST", jsonBody = body)
    }

    suspend fun sharePlaylist(playlistId: Int, recipientId: Int, note: String = ""): String {
        val body = JSONObject()
            .put("recipient_id", recipientId)
            .put("playlist_id", playlistId)
            .put("note", note)
            .toString()
        val res: ShareCodeResponse = requestJson("/api/app/share/playlist", method = "POST", jsonBody = body)
        return res.shareCode ?: ""
    }

    suspend fun fetchInbox(): InboxResponse {
        val res: InboxResponse = requestJson("/api/app/inbox")
        _lastStats.value = _lastStats.value.copy(inboxUnseen = res.unseenCount)
        return res
    }

    suspend fun markInboxSeen() {
        runCatching {
            val res: SimpleActionResponse = requestJson("/api/app/inbox/seen", method = "POST", jsonBody = "{}", silent = true)
            res.inboxUnseen?.let { _lastStats.value = _lastStats.value.copy(inboxUnseen = it) }
        }
    }

    suspend fun acceptInboxItem(id: Int): SimpleActionResponse {
        val res: SimpleActionResponse = requestJson("/api/app/inbox/$id/accept", method = "POST", jsonBody = "{}")
        if (res.ok) _libraryRevision.value += 1
        return res
    }

    suspend fun deleteInboxItem(id: Int) {
        requestJson<SimpleActionResponse>("/api/app/inbox/$id/delete", method = "POST", jsonBody = "{}")
    }
}
