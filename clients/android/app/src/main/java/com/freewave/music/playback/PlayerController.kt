package com.freewave.music.playback

import android.content.ComponentName
import android.content.Context
import android.net.Uri
import androidx.annotation.OptIn
import androidx.core.content.ContextCompat
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.DefaultDataSource
import androidx.media3.datasource.okhttp.OkHttpDataSource
import androidx.media3.exoplayer.DefaultRenderersFactory
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.audio.AudioSink
import androidx.media3.exoplayer.audio.DefaultAudioSink
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.session.MediaController
import androidx.media3.session.SessionToken
import com.freewave.music.data.ApiClient
import com.freewave.music.data.OfflineManager
import com.freewave.music.data.RemoteDevice
import com.freewave.music.data.Track
import org.json.JSONObject
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import okhttp3.Request
import java.io.File
import java.security.MessageDigest
import java.util.concurrent.TimeUnit
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.sin

@OptIn(UnstableApi::class)
class PlayerController(
    context: Context,
    private val apiClient: ApiClient,
    private val offlineManager: OfflineManager,
) {
    private val appContext = context.applicationContext
    private val prefs = appContext.getSharedPreferences("hm_player", Context.MODE_PRIVATE)
    val equalizer = EqualizerEngine(appContext)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)

    private val _currentTrack = MutableStateFlow<Track?>(null)
    val currentTrack: StateFlow<Track?> = _currentTrack.asStateFlow()

    private val _queue = MutableStateFlow<List<Track>>(emptyList())
    val queue: StateFlow<List<Track>> = _queue.asStateFlow()

    private val _currentIndex = MutableStateFlow(0)
    val currentIndex: StateFlow<Int> = _currentIndex.asStateFlow()

    private val _isPlaying = MutableStateFlow(false)
    val isPlaying: StateFlow<Boolean> = _isPlaying.asStateFlow()

    private val _isBuffering = MutableStateFlow(false)
    val isBuffering: StateFlow<Boolean> = _isBuffering.asStateFlow()

    private val _isStartingWave = MutableStateFlow(false)
    val isStartingWave: StateFlow<Boolean> = _isStartingWave.asStateFlow()

    private val _currentTimeSec = MutableStateFlow(0.0)
    val currentTimeSec: StateFlow<Double> = _currentTimeSec.asStateFlow()

    private val _durationSec = MutableStateFlow(0.0)
    val durationSec: StateFlow<Double> = _durationSec.asStateFlow()

    private val _activeWaveMode = MutableStateFlow<String?>(null)
    val activeWaveMode: StateFlow<String?> = _activeWaveMode.asStateFlow()

    private val _likeStateMap = MutableStateFlow<Map<String, Boolean>>(emptyMap())
    val likeStateMap: StateFlow<Map<String, Boolean>> = _likeStateMap.asStateFlow()

    private val _toastMessage = MutableStateFlow<String?>(null)
    val toastMessage: StateFlow<String?> = _toastMessage.asStateFlow()

    private val _crossfadeSeconds = MutableStateFlow(
        if (prefs.contains("crossfade_s")) prefs.getFloat("crossfade_s", 4.0f).toDouble() else 4.0
    )
    val crossfadeSeconds: StateFlow<Double> = _crossfadeSeconds.asStateFlow()

    private val _availableDevices = MutableStateFlow<List<RemoteDevice>>(emptyList())
    val availableDevices: StateFlow<List<RemoteDevice>> = _availableDevices.asStateFlow()

    private val _activeRemoteDevice = MutableStateFlow<RemoteDevice?>(null)
    val activeRemoteDevice: StateFlow<RemoteDevice?> = _activeRemoteDevice.asStateFlow()

    private val _remoteVolume = MutableStateFlow(0.85)
    val remoteVolume: StateFlow<Double> = _remoteVolume.asStateFlow()

    private val _isLoadingDevices = MutableStateFlow(false)
    val isLoadingDevices: StateFlow<Boolean> = _isLoadingDevices.asStateFlow()

    private var connectVersion: Int = 0
    private var remoteWatchJob: Job? = null
    private var remoteTickJob: Job? = null
    private var volumeDebounceJob: Job? = null
    private var lastRemoteBasePos: Double = 0.0
    private var lastRemoteUpdatedMs: Long = 0L

    var onActivePlayerChanged: ((ExoPlayer) -> Unit)? = null
    var onMetadataStateChanged: (() -> Unit)? = null

    private var primaryPlayer: ExoPlayer = createDeck()
    private var outgoingPlayer: ExoPlayer? = null
    private var mediaControllerBound = false

    private val prebufDir = File(appContext.cacheDir, "hm_prebuf").apply { mkdirs() }
    private val prebufHttpClient = apiClient.httpClient.newBuilder()
        .readTimeout(45, TimeUnit.SECONDS)
        .build()

    private var progressJob: Job? = null
    private var crossfadeJob: Job? = null
    private var retryJob: Job? = null
    private var stallWatchdogJob: Job? = null
    private var prebufferJob: Job? = null
    private var toastJob: Job? = null
    private var isRefillingWave = false
    private var crossfadeTriggeredForCurrent = false
    private var lastPositionSavedMs = 0L
    private var retryCountForCurrent = 0
    private var isCurrentStreamOnline = false

    private val activeListener = object : Player.Listener {
        override fun onIsPlayingChanged(isPlayingNow: Boolean) {
            _isPlaying.value = isPlayingNow
            if (isPlayingNow) {
                _isBuffering.value = false
                retryCountForCurrent = 0
                stallWatchdogJob?.cancel()
                stallWatchdogJob = null
            }
        }

        override fun onPlaybackStateChanged(playbackState: Int) {
            when (playbackState) {
                Player.STATE_BUFFERING -> {
                    _isBuffering.value = true
                    if (isCurrentStreamOnline && primaryPlayer.playWhenReady) {
                        scheduleStallWatchdog()
                    }
                }
                Player.STATE_READY -> {
                    _isBuffering.value = false
                    retryCountForCurrent = 0
                    stallWatchdogJob?.cancel()
                    stallWatchdogJob = null
                    val durMs = primaryPlayer.duration
                    if (durMs > 0 && durMs != C.TIME_UNSET) {
                        _durationSec.value = durMs / 1000.0
                    }
                }
                Player.STATE_ENDED -> {
                    if (!crossfadeTriggeredForCurrent) {
                        scope.launch { advanceTrack(crossfadeDuration = 0.0) }
                    }
                }
                Player.STATE_IDLE -> Unit
            }
        }

        override fun onPlayerError(error: PlaybackException) {
            stallWatchdogJob?.cancel()
            stallWatchdogJob = null
            scheduleRetryOrFail()
        }
    }

    init {
        primaryPlayer.addListener(activeListener)
        startProgressTicker()
    }

    fun activeExoPlayer(): ExoPlayer = primaryPlayer

    private fun createDeck(): ExoPlayer {
        val okClient = apiClient.httpClient.newBuilder()
            .addInterceptor { chain ->
                val req = chain.request()
                val tok = apiClient.sessionToken
                val next = if (tok.isNotBlank() && req.header("Authorization") == null) {
                    req.newBuilder().header("Authorization", "Bearer $tok").build()
                } else {
                    req
                }
                chain.proceed(next)
            }
            .build()
        val httpFactory = OkHttpDataSource.Factory(okClient)
        val dataFactory = DefaultDataSource.Factory(appContext, httpFactory)
        val mediaSourceFactory = DefaultMediaSourceFactory(dataFactory)

        val audioAttrs = AudioAttributes.Builder()
            .setContentType(C.AUDIO_CONTENT_TYPE_MUSIC)
            .setUsage(C.USAGE_MEDIA)
            .build()

        val renderersFactory = object : DefaultRenderersFactory(appContext) {
            override fun buildAudioSink(
                context: Context,
                enableFloatOutput: Boolean,
                enableAudioTrackPlaybackParams: Boolean,
            ): AudioSink {
                return DefaultAudioSink.Builder(context)
                    .setEnableFloatOutput(enableFloatOutput)
                    .setAudioProcessors(arrayOf(EqAudioProcessor(equalizer)))
                    .build()
            }
        }

        return ExoPlayer.Builder(appContext, renderersFactory)
            .setMediaSourceFactory(mediaSourceFactory)
            .setAudioAttributes(audioAttrs, true)
            .setHandleAudioBecomingNoisy(true)
            .setWakeMode(C.WAKE_MODE_NETWORK)
            .build()
    }

    private fun ensureServiceBound() {
        if (mediaControllerBound) return
        mediaControllerBound = true
        runCatching {
            val token = SessionToken(appContext, ComponentName(appContext, PlaybackService::class.java))
            val future = MediaController.Builder(appContext, token).buildAsync()
            future.addListener({}, ContextCompat.getMainExecutor(appContext))
        }
    }

    fun setCrossfadeSeconds(secs: Double) {
        _crossfadeSeconds.value = secs
        prefs.edit().putFloat("crossfade_s", secs.toFloat()).apply()
    }

    fun isLiked(track: Track): Boolean = _likeStateMap.value[track.uniqueKey] ?: track.liked

    fun syncLikedState(tracks: List<Track>) {
        if (tracks.isEmpty()) return
        val next = _likeStateMap.value.toMutableMap()
        for (t in tracks) {
            next[t.uniqueKey] = t.liked
        }
        _likeStateMap.value = next
        _currentTrack.value?.let { cur ->
            val likedNow = next[cur.uniqueKey] ?: cur.liked
            if (cur.liked != likedNow) {
                _currentTrack.value = cur.copy(liked = likedNow)
                onMetadataStateChanged?.invoke()
            }
        }
    }

    fun markTracksLiked(tracks: List<Track>) {
        for (t in tracks) {
            updateLikedState(t.uniqueKey, true)
        }
    }

    fun updateLikedState(key: String, liked: Boolean) {
        val next = _likeStateMap.value.toMutableMap()
        next[key] = liked
        _likeStateMap.value = next
        offlineManager.updateTrackLiked(key, liked)
        _currentTrack.value?.let { cur ->
            if (cur.uniqueKey == key) {
                _currentTrack.value = cur.copy(liked = liked)
                onMetadataStateChanged?.invoke()
            }
        }
        _queue.value = _queue.value.map { if (it.uniqueKey == key) it.copy(liked = liked) else it }
    }

    fun toggleLike(track: Track) {
        val target = !isLiked(track)
        updateLikedState(track.uniqueKey, target)
        showToast(if (target) "❤️ Добавлено в Любимые" else "Убрано из Любимых")
        scope.launch {
            runCatching { apiClient.toggleLike(track, target) }
        }
    }

    fun dislikeAndSkip(track: Track) {
        updateLikedState(track.uniqueKey, false)
        showToast("Пропускаю — учту для Волны")
        scope.launch {
            runCatching { apiClient.sendDislike(track) }
            nextTrack()
        }
    }

    private fun manualCrossfadeForIndex(idx: Int): Double {
        val q = _queue.value
        if (!_isPlaying.value || _crossfadeSeconds.value <= 0.0 || idx !in q.indices) return 0.0
        val key = q[idx].uniqueKey
        val readyLocally = offlineManager.isDownloaded(key) || prebufferFile(key) != null
        return if (readyLocally) 0.45 else 0.0
    }

    private fun prebufHash(key: String): String {
        val digest = MessageDigest.getInstance("SHA-256").digest(key.toByteArray(Charsets.UTF_8))
        return digest.take(12).joinToString("") { "%02x".format(it) }
    }

    private fun prebufferFile(uniqueKey: String): File? {
        val h = prebufHash(uniqueKey)
        for (ext in listOf("mp3", "m4a")) {
            val f = File(prebufDir, "$h.$ext")
            if (f.isFile && f.length() > 8192L) return f
        }
        return null
    }

    private fun prunePrebufferCache(keepingCurrentKey: String?) {
        val keepHash = keepingCurrentKey?.let { prebufHash(it) }
        val files = prebufDir.listFiles() ?: return
        val candidates = mutableListOf<File>()
        for (f in files) {
            if (f.name.endsWith(".part")) {
                runCatching { f.delete() }
                continue
            }
            if (keepHash != null && f.nameWithoutExtension == keepHash) continue
            candidates.add(f)
        }
        candidates.sortByDescending { it.lastModified() }
        if (candidates.size > 3) {
            candidates.drop(3).forEach { runCatching { it.delete() } }
        }
    }

    private fun prebufferUpcoming(startIndex: Int) {
        prebufferJob?.cancel()
        if (!apiClient.isConnected.value) return
        val q = _queue.value
        if (startIndex >= q.size) return
        val end = minOf(q.size, startIndex + 2)
        val targets = q.subList(startIndex, end).filter { tr ->
            !offlineManager.isDownloaded(tr.uniqueKey) && prebufferFile(tr.uniqueKey) == null
        }
        if (targets.isEmpty()) return

        val keepKey = _currentTrack.value?.uniqueKey
        prebufferJob = scope.launch {
            withContext(Dispatchers.IO) {
                for (tr in targets) {
                    if (!isActive) return@withContext
                    val streamUrl = apiClient.authenticatedUrl(tr.streamPath) ?: continue
                    val tok = apiClient.sessionToken
                    val reqBuilder = Request.Builder().url(streamUrl)
                    if (tok.isNotBlank()) {
                        reqBuilder.header("Authorization", "Bearer $tok")
                    }
                    val h = prebufHash(tr.uniqueKey)
                    runCatching {
                        prebufHttpClient.newCall(reqBuilder.build()).execute().use { resp ->
                            if (!resp.isSuccessful) return@use
                            val body = resp.body ?: return@use
                            val ct = (resp.header("Content-Type") ?: "").lowercase()
                            val ext = if ("mp4" in ct) "m4a" else "mp3"
                            val part = File(prebufDir, "$h.$ext.part")
                            val dest = File(prebufDir, "$h.$ext")
                            body.byteStream().use { input ->
                                part.outputStream().use { out ->
                                    input.copyTo(out)
                                }
                            }
                            if (part.isFile && part.length() > 8192L) {
                                dest.delete()
                                part.renameTo(dest)
                            } else {
                                part.delete()
                            }
                        }
                    }
                }
                prunePrebufferCache(keepKey)
            }
        }
    }

    fun showToast(msg: String) {
        toastJob?.cancel()
        _toastMessage.value = msg
        toastJob = scope.launch {
            delay(1500)
            _toastMessage.value = null
        }
    }

    fun play(track: Track, inList: List<Track>? = null, waveMode: String? = null) {
        if (!inList.isNullOrEmpty()) {
            syncLikedState(inList)
            _queue.value = inList
            val idx = inList.indexOfFirst { it.uniqueKey == track.uniqueKey }
            _currentIndex.value = if (idx >= 0) idx else 0
        } else if (_queue.value.isEmpty()) {
            _queue.value = listOf(track)
            _currentIndex.value = 0
        } else {
            val idx = _queue.value.indexOfFirst { it.uniqueKey == track.uniqueKey }
            if (idx >= 0) {
                _currentIndex.value = idx
            } else {
                val ins = minOf(_currentIndex.value + 1, _queue.value.size)
                val nextQ = _queue.value.toMutableList().apply { add(ins, track) }
                _queue.value = nextQ
                _currentIndex.value = ins
            }
        }
        _activeWaveMode.value = waveMode
        val remote = _activeRemoteDevice.value
        if (remote != null) {
            _currentTrack.value = track
            _currentTimeSec.value = 0.0
            _durationSec.value = maxOf(1, track.durationS).toDouble()
            _isPlaying.value = true
            _isBuffering.value = true
            lastRemoteBasePos = 0.0
            lastRemoteUpdatedMs = System.currentTimeMillis()
            val (qSlice, localIdx) = remoteQueueSlice(_queue.value, _currentIndex.value)
            val payload = JSONObject()
                .put("track", apiClient.trackToJson(track))
                .put("queue", apiClient.tracksToJsonArray(qSlice))
                .put("queue_index", localIdx)
            if (waveMode != null) payload.put("wave_mode", waveMode)
            sendRemoteAction(remote, "play_track", payload)
            return
        }
        val skipCF = manualCrossfadeForIndex(_currentIndex.value)
        startPlayingCurrent(initialSeekMs = 0L, crossfadeDuration = skipCF)
    }

    suspend fun startWave(mode: String = "balance", seedArtist: String = "", seedTitle: String = ""): Boolean {
        if (_isStartingWave.value) return false
        val remote = _activeRemoteDevice.value
        if (remote != null) {
            _isStartingWave.value = true
            _isBuffering.value = true
            return try {
                val payload = JSONObject()
                    .put("mode", mode)
                    .put("seed_artist", seedArtist)
                    .put("seed_title", seedTitle)
                apiClient.sendConnectCommand(remote.deviceId, "start_wave", payload)
                true
            } catch (_: Exception) {
                handleRemoteOffline(remote.name)
                false
            } finally {
                _isStartingWave.value = false
            }
        }
        _isStartingWave.value = true
        _isBuffering.value = true
        try {
            val resp = apiClient.nextWave(mode = mode, seedArtist = seedArtist, seedTitle = seedTitle, count = 10)
            return if (resp.tracks.isNotEmpty()) {
                syncLikedState(resp.tracks)
                _activeWaveMode.value = resp.mode
                _queue.value = resp.tracks
                _currentIndex.value = 0
                startPlayingCurrent(initialSeekMs = 0L, crossfadeDuration = 0.0)
                prefetchUpcoming(1)
                true
            } else {
                showToast("Волна пока пустая — попробуй ещё раз")
                false
            }
        } catch (_: Exception) {
            showToast("Нет связи с медиатекой")
            return false
        } finally {
            _isStartingWave.value = false
            _isBuffering.value = false
        }
    }

    fun togglePlayPause() {
        if (_isPlaying.value) pause() else resume()
    }

    fun pause() {
        val remote = _activeRemoteDevice.value
        if (remote != null) {
            _isPlaying.value = false
            _isBuffering.value = false
            lastRemoteBasePos = _currentTimeSec.value
            lastRemoteUpdatedMs = System.currentTimeMillis()
            sendRemoteAction(remote, "pause")
            return
        }
        retryJob?.cancel()
        retryJob = null
        stallWatchdogJob?.cancel()
        stallWatchdogJob = null
        cancelCrossfadeAndReleaseOutgoing()
        primaryPlayer.playWhenReady = false
        primaryPlayer.pause()
        primaryPlayer.volume = 1f
        _isPlaying.value = false
        _isBuffering.value = false
    }

    fun resume() {
        val remote = _activeRemoteDevice.value
        if (remote != null) {
            _isPlaying.value = true
            lastRemoteBasePos = _currentTimeSec.value
            lastRemoteUpdatedMs = System.currentTimeMillis()
            sendRemoteAction(remote, "play")
            return
        }
        val track = _currentTrack.value ?: return
        val err = primaryPlayer.playerError
        if (err != null || primaryPlayer.playbackState == Player.STATE_IDLE || primaryPlayer.mediaItemCount == 0) {
            val seekMs = lastPositionSavedMs.coerceAtLeast((_currentTimeSec.value * 1000.0).toLong())
            startPlayingCurrent(initialSeekMs = seekMs, crossfadeDuration = 0.0)
            return
        }
        ensureServiceBound()
        primaryPlayer.volume = 1f
        primaryPlayer.playWhenReady = true
        primaryPlayer.play()
        _isPlaying.value = true
        if (track.durationS > 0 && _durationSec.value <= 0) {
            _durationSec.value = track.durationS.toDouble()
        }
    }

    fun seekTo(seconds: Double) {
        val clamped = seconds.coerceIn(0.0, maxOf(_durationSec.value, 1.0))
        _currentTimeSec.value = clamped
        val remote = _activeRemoteDevice.value
        if (remote != null) {
            lastRemoteBasePos = clamped
            lastRemoteUpdatedMs = System.currentTimeMillis()
            sendRemoteAction(remote, "seek", JSONObject().put("position", clamped))
            return
        }
        val ms = (clamped * 1000.0).toLong()
        lastPositionSavedMs = ms
        primaryPlayer.seekTo(ms)
    }

    fun nextTrackAsync() {
        scope.launch { nextTrack() }
    }

    fun previousTrackAsync() {
        scope.launch { previousTrack() }
    }

    suspend fun nextTrack() {
        val remote = _activeRemoteDevice.value
        if (remote != null) {
            sendRemoteAction(remote, "next")
            return
        }
        val q = _queue.value
        val nextIdx = if (_currentIndex.value + 1 < q.size) _currentIndex.value + 1 else 0
        val skipCF = manualCrossfadeForIndex(nextIdx)
        advanceTrack(crossfadeDuration = skipCF)
    }

    suspend fun previousTrack() {
        if (_currentTimeSec.value > 4.0) {
            seekTo(0.0)
            return
        }
        val remote = _activeRemoteDevice.value
        if (remote != null) {
            sendRemoteAction(remote, "prev")
            return
        }
        val q = _queue.value
        if (q.isEmpty()) return
        val targetIdx = maxOf(0, _currentIndex.value - 1)
        val skipCF = manualCrossfadeForIndex(targetIdx)
        _currentIndex.value = targetIdx
        startPlayingCurrent(initialSeekMs = 0L, crossfadeDuration = skipCF)
    }

    private suspend fun advanceTrack(crossfadeDuration: Double) {
        val q = _queue.value
        if (q.isEmpty()) return
        val idx = _currentIndex.value
        if (idx + 1 < q.size) {
            _currentIndex.value = idx + 1
            startPlayingCurrent(initialSeekMs = 0L, crossfadeDuration = crossfadeDuration)
        } else if (!_activeWaveMode.value.isNullOrBlank()) {
            refillWaveQueue(_activeWaveMode.value!!)
            if (_currentIndex.value + 1 < _queue.value.size) {
                _currentIndex.value += 1
                startPlayingCurrent(initialSeekMs = 0L, crossfadeDuration = crossfadeDuration)
            }
        } else {
            _currentIndex.value = 0
            startPlayingCurrent(initialSeekMs = 0L, crossfadeDuration = crossfadeDuration)
        }
        maybePrefetchWaveTail()
    }

    private fun resolveMediaUri(track: Track): Uri? {
        offlineManager.localAudioFile(track.uniqueKey)?.let { return Uri.fromFile(it) }
        prebufferFile(track.uniqueKey)?.let { return Uri.fromFile(it) }
        return apiClient.authenticatedUrl(track.streamPath)?.let { Uri.parse(it) }
    }

    private fun buildMediaItem(track: Track, uri: Uri): MediaItem {
        val covUri = offlineManager.localCoverFile(track.uniqueKey)?.let { Uri.fromFile(it) }
            ?: apiClient.authenticatedUrl(track.coverProxyPath)?.let { Uri.parse(it) }
        val md = MediaMetadata.Builder()
            .setTitle(track.title)
            .setArtist(track.artist)
            .setAlbumTitle(track.album.ifBlank { "FreeWave" })
            .apply { if (covUri != null) setArtworkUri(covUri) }
            .build()
        return MediaItem.Builder()
            .setUri(uri)
            .setMediaId(track.uniqueKey)
            .setMediaMetadata(md)
            .build()
    }

    private fun scheduleRetryOrFail() {
        val track = _currentTrack.value ?: return
        retryJob?.cancel()
        if (retryCountForCurrent < 2) {
            retryCountForCurrent += 1
            val attempt = retryCountForCurrent
            _isBuffering.value = true
            val savedMs = lastPositionSavedMs.coerceAtLeast((_currentTimeSec.value * 1000.0).toLong())
            retryJob = scope.launch {
                delay(if (attempt == 1) 800L else 1600L)
                if (_currentTrack.value?.uniqueKey == track.uniqueKey) {
                    startPlayingCurrent(initialSeekMs = savedMs, crossfadeDuration = 0.0, preserveRetry = true)
                }
            }
        } else {
            _isBuffering.value = false
            _isPlaying.value = false
        }
    }

    private fun scheduleStallWatchdog() {
        val track = _currentTrack.value ?: return
        stallWatchdogJob?.cancel()
        stallWatchdogJob = scope.launch {
            delay(9000L)
            if (_currentTrack.value?.uniqueKey == track.uniqueKey && primaryPlayer.playWhenReady && !primaryPlayer.isPlaying) {
                if (retryCountForCurrent < 2) {
                    retryCountForCurrent += 1
                    val savedMs = lastPositionSavedMs.coerceAtLeast((_currentTimeSec.value * 1000.0).toLong())
                    startPlayingCurrent(initialSeekMs = savedMs, crossfadeDuration = 0.0, preserveRetry = true)
                }
            }
        }
    }

    private fun startPlayingCurrent(initialSeekMs: Long, crossfadeDuration: Double, preserveRetry: Boolean = false) {
        val q = _queue.value
        val idx = _currentIndex.value
        if (idx !in q.indices) return
        val rawTrack = q[idx]
        val track = rawTrack.copy(liked = isLiked(rawTrack))
        _currentTrack.value = track
        _currentTimeSec.value = initialSeekMs / 1000.0
        _durationSec.value = maxOf(1, track.durationS).toDouble()
        lastPositionSavedMs = initialSeekMs
        crossfadeTriggeredForCurrent = false
        retryJob?.cancel()
        retryJob = null
        stallWatchdogJob?.cancel()
        stallWatchdogJob = null
        if (!preserveRetry) {
            retryCountForCurrent = 0
        }

        val uri = resolveMediaUri(track) ?: return
        isCurrentStreamOnline = uri.scheme != "file"
        ensureServiceBound()
        onMetadataStateChanged?.invoke()

        cancelCrossfadeAndReleaseOutgoing()

        val useCrossfade = crossfadeDuration > 0.05 && primaryPlayer.isPlaying
        if (useCrossfade) {
            val oldDeck = primaryPlayer
            oldDeck.removeListener(activeListener)
            outgoingPlayer = oldDeck

            val nextDeck = createDeck()
            nextDeck.addListener(activeListener)
            nextDeck.volume = 0f
            primaryPlayer = nextDeck
            onActivePlayerChanged?.invoke(nextDeck)
        } else {
            primaryPlayer.stop()
            primaryPlayer.clearMediaItems()
            primaryPlayer.volume = 1f
        }

        _isBuffering.value = isCurrentStreamOnline
        if (isCurrentStreamOnline) {
            scheduleStallWatchdog()
        }
        val item = buildMediaItem(track, uri)
        primaryPlayer.setMediaItem(item)
        primaryPlayer.prepare()
        if (initialSeekMs > 500L) {
            primaryPlayer.seekTo(initialSeekMs)
        }
        primaryPlayer.playWhenReady = true
        primaryPlayer.play()
        _isPlaying.value = true

        outgoingPlayer?.let { outDeck ->
            runEqualPowerCrossfade(outgoing = outDeck, incoming = primaryPlayer, durationSec = crossfadeDuration)
        }

        scope.launch { apiClient.recordPlayEvent(track) }
        maybePrefetchWaveTail()
        prefetchUpcoming(idx + 1)
        prebufferUpcoming(idx + 1)
    }

    private fun runEqualPowerCrossfade(outgoing: ExoPlayer, incoming: ExoPlayer, durationSec: Double) {
        crossfadeJob?.cancel()
        crossfadeJob = scope.launch {
            for (i in 0 until 166) {
                if (!isActive || primaryPlayer !== incoming) {
                    runCatching { outgoing.stop(); outgoing.release() }
                    if (outgoingPlayer === outgoing) outgoingPlayer = null
                    incoming.volume = 1f
                    return@launch
                }
                if (incoming.isPlaying || !outgoing.isPlaying) break
                delay(30)
            }
            if (!incoming.isPlaying) {
                runCatching { outgoing.stop(); outgoing.release() }
                if (outgoingPlayer === outgoing) outgoingPlayer = null
                incoming.volume = 1f
                return@launch
            }

            val steps = maxOf(8, (durationSec * 25.0).toInt())
            val stepMs = ((durationSec * 1000.0) / steps).toLong().coerceAtLeast(16L)
            val startOutVol = outgoing.volume

            for (step in 1..steps) {
                if (!isActive || primaryPlayer !== incoming) {
                    runCatching { outgoing.stop(); outgoing.release() }
                    if (outgoingPlayer === outgoing) outgoingPlayer = null
                    incoming.volume = 1f
                    return@launch
                }
                val p = step.toDouble() / steps.toDouble()
                outgoing.volume = (cos(p * PI / 2.0)).toFloat() * startOutVol
                incoming.volume = (sin(p * PI / 2.0)).toFloat()
                delay(stepMs)
            }

            incoming.volume = 1f
            runCatching {
                outgoing.stop()
                outgoing.release()
            }
            if (outgoingPlayer === outgoing) outgoingPlayer = null
        }
    }

    private fun cancelCrossfadeAndReleaseOutgoing() {
        crossfadeJob?.cancel()
        crossfadeJob = null
        outgoingPlayer?.let {
            runCatching {
                it.stop()
                it.release()
            }
        }
        outgoingPlayer = null
        primaryPlayer.volume = 1f
    }

    private fun startProgressTicker() {
        progressJob?.cancel()
        progressJob = scope.launch {
            while (isActive) {
                val p = primaryPlayer
                if (p.playbackState == Player.STATE_READY || p.isPlaying) {
                    val posMs = maxOf(0L, p.currentPosition)
                    val secs = posMs / 1000.0
                    _currentTimeSec.value = secs
                    lastPositionSavedMs = posMs
                    val durMs = p.duration
                    if (durMs > 0 && durMs != C.TIME_UNSET) {
                        _durationSec.value = durMs / 1000.0
                    }
                    val cf = _crossfadeSeconds.value
                    val dur = _durationSec.value
                    if (p.isPlaying && cf >= 1.0 && !crossfadeTriggeredForCurrent && dur > cf + 6.0 && secs > 1.0 && (dur - secs) <= cf) {
                        crossfadeTriggeredForCurrent = true
                        advanceTrack(crossfadeDuration = cf)
                    }
                }
                delay(150)
            }
        }
    }

    private fun maybePrefetchWaveTail() {
        val mode = _activeWaveMode.value ?: return
        if (isRefillingWave || _queue.value.size - _currentIndex.value > 3) return
        scope.launch { refillWaveQueue(mode) }
    }

    private suspend fun refillWaveQueue(mode: String) {
        if (isRefillingWave) return
        isRefillingWave = true
        try {
            val resp = runCatching { apiClient.nextWave(mode = mode, count = 10) }.getOrNull() ?: return
            syncLikedState(resp.tracks)
            val existing = _queue.value.mapTo(HashSet()) { it.uniqueKey }
            val fresh = resp.tracks.filter { it.uniqueKey !in existing }
            if (fresh.isNotEmpty()) {
                _queue.value = _queue.value + fresh
            }
        } finally {
            isRefillingWave = false
        }
    }

    private fun prefetchUpcoming(startIndex: Int) {
        if (!apiClient.isConnected.value) return
        val q = _queue.value
        if (startIndex >= q.size) return
        val end = minOf(q.size, startIndex + 3)
        val cands = q.subList(startIndex, end).filter { !offlineManager.isDownloaded(it.uniqueKey) && prebufferFile(it.uniqueKey) == null }
        if (cands.isNotEmpty()) {
            scope.launch { apiClient.prefetchTracks(cands) }
        }
    }
    private fun remoteQueueSlice(q: List<Track>, index: Int): Pair<List<Track>, Int> {
        val maxCount = 50
        if (q.size <= maxCount) {
            return q to index.coerceIn(0, maxOf(0, q.size - 1))
        }
        val start = (index - 10).coerceIn(0, q.size - maxCount)
        val slice = q.subList(start, minOf(q.size, start + maxCount)).toList()
        val localIdx = (index - start).coerceIn(0, maxOf(0, slice.size - 1))
        return slice to localIdx
    }

    suspend fun refreshConnectDevices() {
        _isLoadingDevices.value = true
        try {
            val resp = apiClient.fetchConnectDevices()
            _availableDevices.value = resp.devices
            connectVersion = maxOf(connectVersion, resp.version)
            val cur = _activeRemoteDevice.value
            if (cur != null) {
                val updated = resp.devices.firstOrNull { it.deviceId == cur.deviceId }
                if (updated != null) {
                    applyRemoteDeviceSnapshot(updated, resp.serverTime)
                } else {
                    handleRemoteOffline(cur.name)
                }
            }
        } catch (_: Exception) {
            // keep last list
        } finally {
            _isLoadingDevices.value = false
        }
    }

    suspend fun switchToRemoteDevice(device: RemoteDevice) {
        val localTrack = _currentTrack.value
        val localQueue = _queue.value
        val localIdx = _currentIndex.value
        val localPos = _currentTimeSec.value
        val localWave = _activeWaveMode.value

        // Stop local ExoPlayer immediately
        retryJob?.cancel()
        stallWatchdogJob?.cancel()
        cancelCrossfadeAndReleaseOutgoing()
        primaryPlayer.playWhenReady = false
        primaryPlayer.pause()

        if (localTrack != null) {
            val effQ = if (localQueue.isEmpty()) listOf(localTrack) else localQueue
            val (qSlice, relIdx) = remoteQueueSlice(effQ, localIdx)
            val payload = JSONObject()
                .put("track", apiClient.trackToJson(localTrack))
                .put("queue", apiClient.tracksToJsonArray(qSlice))
                .put("queue_index", relIdx)
                .put("position", localPos)
                .put("is_playing", true)
            if (localWave != null) payload.put("wave_mode", localWave)
            try {
                apiClient.sendConnectCommand(device.deviceId, "transfer", payload)
                _activeRemoteDevice.value = device
                _remoteVolume.value = device.state.volume
                _isPlaying.value = true
                _isBuffering.value = true
                lastRemoteBasePos = localPos
                lastRemoteUpdatedMs = System.currentTimeMillis()
                showToast("💻 Играет РЅР° ${device.name}")
                startRemoteWatcher(device.deviceId)
            } catch (_: Exception) {
                showToast("💻 ${device.name} сейчас не в сети")
                refreshConnectDevices()
            }
        } else {
            _activeRemoteDevice.value = device
            applyRemoteDeviceSnapshot(device, System.currentTimeMillis() / 1000.0)
            showToast("💻 Подключено к ${device.name}")
            startRemoteWatcher(device.deviceId)
        }
    }

    suspend fun switchToLocalDevice() {
        val remote = _activeRemoteDevice.value ?: return
        val wasPlayingRemote = _isPlaying.value
        val resumePosMs = (_currentTimeSec.value * 1000.0).toLong().coerceAtLeast(0L)
        val hasTrack = _currentTrack.value != null

        stopRemoteWatcher()
        _activeRemoteDevice.value = null

        runCatching { apiClient.sendConnectCommand(remote.deviceId, "pause") }

        if (hasTrack && wasPlayingRemote) {
            startPlayingCurrent(initialSeekMs = resumePosMs, crossfadeDuration = 0.0)
        } else {
            _isPlaying.value = false
            _isBuffering.value = false
        }
        showToast("📱 Воспроизведение на телефоне")
    }

    fun setRemoteVolume(vol: Double) {
        val clamped = vol.coerceIn(0.0, 1.0)
        _remoteVolume.value = clamped
        val remote = _activeRemoteDevice.value ?: return
        volumeDebounceJob?.cancel()
        volumeDebounceJob = scope.launch {
            delay(110)
            sendRemoteAction(remote, "volume", JSONObject().put("volume", clamped))
        }
    }

    private fun sendRemoteAction(device: RemoteDevice, action: String, payload: JSONObject = JSONObject()) {
        scope.launch {
            try {
                apiClient.sendConnectCommand(device.deviceId, action, payload)
            } catch (_: Exception) {
                if (_activeRemoteDevice.value?.deviceId == device.deviceId) {
                    handleRemoteOffline(device.name)
                }
            }
        }
    }

    private fun handleRemoteOffline(name: String) {
        stopRemoteWatcher()
        _activeRemoteDevice.value = null
        _isPlaying.value = false
        _isBuffering.value = false
        _availableDevices.value = _availableDevices.value.filterNot { it.name == name }
        showToast("💻 $name отключился")
    }

    private fun applyRemoteDeviceSnapshot(device: RemoteDevice, serverTime: Double) {
        _activeRemoteDevice.value = device
        val st = device.state
        _remoteVolume.value = st.volume
        if (st.queue.isNotEmpty()) {
            syncLikedState(st.queue)
            _queue.value = st.queue
            _currentIndex.value = st.queueIndex.coerceIn(0, st.queue.size - 1)
        }
        st.track?.let { tr ->
            syncLikedState(listOf(tr))
            _currentTrack.value = tr
        }
        _isPlaying.value = st.isPlaying
        _isBuffering.value = st.isBuffering
        _activeWaveMode.value = st.activeWaveMode
        val effDur = if (st.duration > 0) st.duration else (st.track?.durationS?.toDouble() ?: 0.0)
        _durationSec.value = effDur
        val lag = if (st.isPlaying && serverTime > 0 && st.updatedAt > 0) {
            (serverTime - st.updatedAt).coerceIn(0.0, 15.0)
        } else {
            0.0
        }
        val estPos = if (effDur > 0) minOf(effDur, st.position + lag) else (st.position + lag)
        _currentTimeSec.value = estPos
        lastRemoteBasePos = estPos
        lastRemoteUpdatedMs = System.currentTimeMillis()
    }

    private fun startRemoteWatcher(deviceId: String) {
        stopRemoteWatcher()
        remoteTickJob = scope.launch {
            while (isActive) {
                delay(500)
                if (_activeRemoteDevice.value == null) break
                if (_isPlaying.value && !_isBuffering.value) {
                    val elapsed = (System.currentTimeMillis() - lastRemoteUpdatedMs) / 1000.0
                    val nextPos = lastRemoteBasePos + maxOf(0.0, elapsed)
                    val dur = _durationSec.value
                    _currentTimeSec.value = if (dur > 0) minOf(dur, nextPos) else nextPos
                }
            }
        }
        remoteWatchJob = scope.launch {
            while (isActive) {
                val cur = _activeRemoteDevice.value ?: break
                if (cur.deviceId != deviceId) break
                try {
                    val resp = apiClient.fetchConnectDevices(waitVersion = connectVersion, timeout = 15)
                    connectVersion = maxOf(connectVersion, resp.version)
                    _availableDevices.value = resp.devices
                    val updated = resp.devices.firstOrNull { it.deviceId == deviceId }
                    if (updated != null) {
                        applyRemoteDeviceSnapshot(updated, resp.serverTime)
                    } else {
                        handleRemoteOffline(cur.name)
                        break
                    }
                } catch (_: Exception) {
                    delay(2500)
                }
            }
        }
    }

    private fun stopRemoteWatcher() {
        remoteWatchJob?.cancel()
        remoteWatchJob = null
        remoteTickJob?.cancel()
        remoteTickJob = null
        volumeDebounceJob?.cancel()
        volumeDebounceJob = null
    }
}
