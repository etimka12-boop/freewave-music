package com.freewave.music.ui

import androidx.activity.compose.BackHandler
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.ui.zIndex
import com.freewave.music.data.ApiClient
import com.freewave.music.data.ArtistItem
import com.freewave.music.data.OfflineManager
import com.freewave.music.data.PlaylistSummary
import com.freewave.music.data.ReleaseItem
import com.freewave.music.data.Track
import com.freewave.music.playback.PlayerController

sealed interface DetailRoute {
    data class Playlist(val playlist: PlaylistSummary, val isFavorites: Boolean, val offlineTracks: List<Track>?) : DetailRoute
    data class Release(val release: ReleaseItem) : DetailRoute
    data class TrackAlbum(val track: Track) : DetailRoute
    data class Artist(val artist: ArtistItem) : DetailRoute
}

@Composable
fun FreeWaveRoot(
    apiClient: ApiClient,
    offlineManager: OfflineManager,
    playerController: PlayerController,
) {
    val isAuthenticated by apiClient.isAuthenticated.collectAsState()
    if (!isAuthenticated) {
        LoginScreen(apiClient)
        return
    }

    LaunchedEffect(Unit) { apiClient.refreshProfile() }

    var selectedTab by remember { mutableIntStateOf(0) }
    val detailStack = remember { mutableStateListOf<DetailRoute>() }
    var showNowPlaying by remember { mutableStateOf(false) }
    var showSettings by remember { mutableStateOf(false) }

    val currentTrack by playerController.currentTrack.collectAsState()
    val isPlaying by playerController.isPlaying.collectAsState()
    val activeRemote by playerController.activeRemoteDevice.collectAsState()
    val isBuffering by playerController.isBuffering.collectAsState()
    val currentTime by playerController.currentTimeSec.collectAsState()
    val duration by playerController.durationSec.collectAsState()
    val likeMap by playerController.likeStateMap.collectAsState()
    val toastMsg by playerController.toastMessage.collectAsState()

    BackHandler(enabled = showSettings || showNowPlaying || detailStack.isNotEmpty()) {
        when {
            showSettings -> showSettings = false
            showNowPlaying -> showNowPlaying = false
            detailStack.isNotEmpty() -> detailStack.removeAt(detailStack.lastIndex)
        }
    }

    Box(modifier = Modifier.fillMaxSize()) {
        AuroraMeshBackground(intensity = 0.34f)

        val topDetail = detailStack.lastOrNull()
        if (topDetail != null) {
            when (topDetail) {
                is DetailRoute.Playlist -> PlaylistDetailScreen(
                    playlist = topDetail.playlist,
                    isFavorites = topDetail.isFavorites,
                    offlineTracks = topDetail.offlineTracks,
                    apiClient = apiClient,
                    offlineManager = offlineManager,
                    playerController = playerController,
                    onBack = { detailStack.removeAt(detailStack.lastIndex) },
                )
                is DetailRoute.Release -> ReleaseDetailScreen(
                    release = topDetail.release,
                    trackForAlbum = null,
                    apiClient = apiClient,
                    offlineManager = offlineManager,
                    playerController = playerController,
                    onBack = { detailStack.removeAt(detailStack.lastIndex) },
                    onOpenArtist = { art -> detailStack.add(DetailRoute.Artist(art)) },
                )
                is DetailRoute.TrackAlbum -> ReleaseDetailScreen(
                    release = null,
                    trackForAlbum = topDetail.track,
                    apiClient = apiClient,
                    offlineManager = offlineManager,
                    playerController = playerController,
                    onBack = { detailStack.removeAt(detailStack.lastIndex) },
                    onOpenArtist = { art -> detailStack.add(DetailRoute.Artist(art)) },
                )
                is DetailRoute.Artist -> ArtistDetailScreen(
                    artist = topDetail.artist,
                    apiClient = apiClient,
                    offlineManager = offlineManager,
                    playerController = playerController,
                    onBack = { detailStack.removeAt(detailStack.lastIndex) },
                )
            }
        } else {
            when (selectedTab) {
                0 -> HomeScreen(
                    apiClient = apiClient,
                    offlineManager = offlineManager,
                    playerController = playerController,
                    onOpenSettings = { showSettings = true },
                    onOpenNowPlaying = { showNowPlaying = true },
                    onOpenRelease = { rel -> detailStack.add(DetailRoute.Release(rel)) },
                    onOpenArtist = { art -> detailStack.add(DetailRoute.Artist(art)) },
                )
                1 -> LibraryScreen(
                    apiClient = apiClient,
                    offlineManager = offlineManager,
                    playerController = playerController,
                    onOpenPlaylist = { pl, isFav, off -> detailStack.add(DetailRoute.Playlist(pl, isFav, off)) },
                )
                else -> SearchScreen(
                    apiClient = apiClient,
                    offlineManager = offlineManager,
                    playerController = playerController,
                    onOpenArtist = { art -> detailStack.add(DetailRoute.Artist(art)) },
                )
            }
        }

        Column(
            modifier = Modifier
                .align(Alignment.BottomCenter)
                .navigationBarsPadding()
                .padding(bottom = 8.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            currentTrack?.let { tr ->
                MiniPlayerCapsule(
                    track = tr,
                    isPlaying = isPlaying,
                    isBuffering = isBuffering,
                    isLiked = likeMap[tr.uniqueKey] ?: tr.liked,
                    progress = if (duration > 0) (currentTime / duration).toFloat() else 0f,
                    onTap = { showNowPlaying = true },
                    onToggleLike = { playerController.toggleLike(tr) },
                    onTogglePlay = { playerController.togglePlayPause() },
                    onNext = { playerController.nextTrackAsync() },
                    remoteDeviceName = activeRemote?.name,
                    modifier = Modifier.padding(horizontal = 16.dp),
                )
            }

            FloatingGlassDock(
                selectedTab = selectedTab,
                onSelect = { tab ->
                    detailStack.clear()
                    selectedTab = tab
                },
                modifier = Modifier.padding(horizontal = 20.dp),
            )
        }

        AnimatedVisibility(
            visible = toastMsg != null,
            enter = fadeIn() + slideInVertically { -it },
            exit = fadeOut() + slideOutVertically { -it },
            modifier = Modifier.align(Alignment.TopCenter).statusBarsPadding().padding(top = 12.dp).zIndex(40f),
        ) {
            toastMsg?.let { ToastBanner(it) }
        }

        AnimatedVisibility(
            visible = showNowPlaying && currentTrack != null,
            enter = slideInVertically { it } + fadeIn(),
            exit = slideOutVertically { it } + fadeOut(),
            modifier = Modifier.fillMaxSize().zIndex(50f),
        ) {
            NowPlayingSheet(
                apiClient = apiClient,
                offlineManager = offlineManager,
                playerController = playerController,
                onOpenArtist = { art ->
                    showNowPlaying = false
                    detailStack.add(DetailRoute.Artist(art))
                },
                onOpenAlbum = { tr ->
                    showNowPlaying = false
                    detailStack.add(DetailRoute.TrackAlbum(tr))
                },
                onClose = { showNowPlaying = false },
            )
        }

        AnimatedVisibility(
            visible = showSettings,
            enter = slideInVertically { it } + fadeIn(),
            exit = slideOutVertically { it } + fadeOut(),
            modifier = Modifier.fillMaxSize().zIndex(60f),
        ) {
            SettingsSheet(
                apiClient = apiClient,
                offlineManager = offlineManager,
                playerController = playerController,
                onClose = { showSettings = false },
            )
        }
    }
}
