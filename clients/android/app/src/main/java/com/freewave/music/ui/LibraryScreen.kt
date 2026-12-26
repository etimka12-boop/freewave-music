package com.freewave.music.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowRight
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.ArrowCircleDown
import androidx.compose.material.icons.rounded.Bookmark
import androidx.compose.material.icons.rounded.BookmarkBorder
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Favorite
import androidx.compose.material.icons.rounded.FavoriteBorder
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.QueueMusic
import androidx.compose.material.icons.rounded.Share
import androidx.compose.material.icons.rounded.Sync
import androidx.compose.material.icons.rounded.WifiOff
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.freewave.music.data.ApiClient
import com.freewave.music.data.ArtistItem
import com.freewave.music.data.ArtistParser
import com.freewave.music.data.OfflineManager
import com.freewave.music.data.PlaylistSummary
import com.freewave.music.data.ReleaseDetailResponse
import com.freewave.music.data.ReleaseItem
import com.freewave.music.data.Track
import com.freewave.music.playback.PlayerController
import kotlinx.coroutines.launch

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun LibraryScreen(
    apiClient: ApiClient,
    offlineManager: OfflineManager,
    playerController: PlayerController,
    onOpenPlaylist: (PlaylistSummary, Boolean, List<Track>?) -> Unit,
) {
    val scope = rememberCoroutineScope()
    val isConnected by apiClient.isConnected.collectAsState()
    val stats by apiClient.lastStats.collectAsState()
    val libraryRevision by apiClient.libraryRevision.collectAsState()
    val batchState by offlineManager.batchState.collectAsState()
    val downloadedTracks by offlineManager.downloadedTracks.collectAsState()
    val offlinePlaylists by offlineManager.offlinePlaylists.collectAsState()
    val totalBytes by offlineManager.totalBytes.collectAsState()
    val currentTrack by playerController.currentTrack.collectAsState()
    val isPlaying by playerController.isPlaying.collectAsState()
    val likeMap by playerController.likeStateMap.collectAsState()

    var playlists by remember { mutableStateOf<List<PlaylistSummary>>(emptyList()) }
    var filterOffline by remember { mutableStateOf(false) }
    var isRefreshing by remember { mutableStateOf(false) }
    var showImportDialog by remember { mutableStateOf(false) }

    suspend fun loadPlaylists() {
        if (playlists.isEmpty()) {
            apiClient.loadCachedPlaylists()?.let { playlists = it }
        }
        isRefreshing = playlists.isEmpty()
        runCatching { apiClient.fetchPlaylists() }.getOrNull()?.let { list ->
            playlists = list
            apiClient.saveCachedPlaylists(list)
        }
        isRefreshing = false
    }

    LaunchedEffect(libraryRevision, isConnected) { loadPlaylists() }

    val favPl = playlists.firstOrNull { it.source == "favorites" }
        ?: PlaylistSummary(id = 0, title = "❤️ Любимые", source = "favorites", totalCount = stats.favoritesCount)
    val nonFavs = remember(playlists, offlinePlaylists) {
        val base = playlists.filter { it.source != "favorites" }.toMutableList()
        val seenIds = base.mapTo(HashSet()) { it.id }
        for (rec in offlinePlaylists) {
            if (rec.source != "favorites" && seenIds.add(rec.id)) {
                base.add(rec.toSummary())
            }
        }
        base
    }

    PullToRefreshBox(
        isRefreshing = isRefreshing,
        onRefresh = { scope.launch { loadPlaylists() } },
        modifier = Modifier.fillMaxSize(),
    ) {
        LazyColumn(
            modifier = Modifier.fillMaxSize().statusBarsPadding(),
            contentPadding = PaddingValues(start = 18.dp, end = 18.dp, top = 10.dp, bottom = 175.dp),
            verticalArrangement = Arrangement.spacedBy(18.dp),
        ) {
            item {
                Row(modifier = Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Text("Медиатека", color = Color.White, fontSize = 27.sp, fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
                    if (isConnected) {
                        IconButton(
                            onClick = { showImportDialog = true },
                            modifier = Modifier.padding(end = 8.dp).size(36.dp).clip(CircleShape).background(HMColors.BrandCoral.copy(alpha = 0.22f)),
                        ) {
                            Icon(Icons.Rounded.Add, contentDescription = "Импорт", tint = HMColors.BrandCoral)
                        }
                    }
                    Row(
                        modifier = Modifier
                            .clip(RoundedCornerShape(12.dp))
                            .background(Color.White.copy(alpha = 0.08f))
                            .padding(3.dp),
                    ) {
                        listOf(false to "Все", true to "Офлайн").forEach { (isOff, lbl) ->
                            val sel = filterOffline == isOff
                            Text(
                                text = lbl,
                                color = if (sel) Color.White else HMColors.TextSecondary,
                                fontSize = 12.sp,
                                fontWeight = FontWeight.SemiBold,
                                modifier = Modifier
                                    .clip(RoundedCornerShape(9.dp))
                                    .background(if (sel) HMColors.BrandCoral else Color.Transparent)
                                    .clickable { filterOffline = isOff }
                                    .padding(horizontal = 12.dp, vertical = 6.dp),
                            )
                        }
                    }
                }
            }

            if (batchState != null) {
                item {
                    BatchDownloadBanner(batch = batchState, onCancel = { offlineManager.cancelBatch() })
                }
            }

            if (!filterOffline) {
                item {
                    val isDownloadingFavs = batchState?.title == favPl.title
                    val offlineFavCount = remember(downloadedTracks, offlinePlaylists, favPl) {
                        offlineManager.offlineTracks(favPl, isFavorites = true).size
                    }
                    val favSubtitle = when {
                        !isConnected -> if (offlineFavCount > 0) "$offlineFavCount треков офлайн" else "${favPl.totalCount} треков • Офлайн"
                        offlineFavCount > 0 -> "${maxOf(favPl.totalCount, offlineFavCount)} треков • $offlineFavCount офлайн"
                        else -> "${favPl.totalCount} треков • Синхронно"
                    }
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .liquidGlass(22.dp)
                            .clickable { onOpenPlaylist(favPl, true, null) }
                            .padding(14.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Box(
                            modifier = Modifier.size(68.dp).clip(RoundedCornerShape(18.dp)).background(HMColors.BrandGradient),
                            contentAlignment = Alignment.Center,
                        ) {
                            Icon(Icons.Rounded.Favorite, contentDescription = null, tint = Color.White, modifier = Modifier.size(30.dp))
                        }
                        Spacer(Modifier.width(14.dp))
                        Column(modifier = Modifier.weight(1f)) {
                            Text("Любимые треки", color = Color.White, fontSize = 17.sp, fontWeight = FontWeight.Bold)
                            Text(favSubtitle, color = HMColors.TextSecondary, fontSize = 12.5.sp)
                        }
                        IconButton(
                            onClick = {
                                if (isDownloadingFavs) offlineManager.cancelBatch()
                                else if (!isConnected) playerController.showToast("Скачивание доступно при подключении к сети")
                                else offlineManager.downloadPlaylist(favPl, isFavorites = true) { cnt ->
                                    playerController.showToast("✓ Скачано $cnt любимых треков")
                                }
                            },
                            modifier = Modifier.size(40.dp).clip(CircleShape).background(Color.White.copy(alpha = 0.1f)),
                        ) {
                            if (isDownloadingFavs) {
                                CircularProgressIndicator(color = HMColors.BrandCoral, strokeWidth = 2.dp, modifier = Modifier.size(18.dp))
                            } else {
                                Icon(Icons.Rounded.ArrowCircleDown, contentDescription = null, tint = HMColors.BrandCoral, modifier = Modifier.size(22.dp))
                            }
                        }
                    }
                }

                item {
                    Text("Плейлисты", color = Color.White, fontSize = 20.sp, fontWeight = FontWeight.Bold)
                }

                val rows = nonFavs.chunked(2)
                items(rows.size) { rowIdx ->
                    val pair = rows[rowIdx]
                    Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                        pair.forEach { pl ->
                            StackedPlaylistCard(
                                playlist = pl,
                                modifier = Modifier.weight(1f).clickable { onOpenPlaylist(pl, false, null) },
                            )
                        }
                        if (pair.size == 1) Spacer(Modifier.weight(1f))
                    }
                }
            } else {
                item {
                    Row(modifier = Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        Text("Скачано на устройство", color = Color.White, fontSize = 18.sp, fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
                        val sizeStr = remember(totalBytes) { offlineManager.formattedSize() }
                        Text(sizeStr, color = HMColors.TextSecondary, fontSize = 13.sp)
                    }
                }

                if (offlinePlaylists.isNotEmpty()) {
                    item {
                        Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                            Text("Офлайн-плейлисты", color = HMColors.TextSecondary, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
                            offlinePlaylists.forEach { rec ->
                                val saved = offlineManager.tracksForOfflinePlaylist(rec)
                                Row(
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .liquidGlass(18.dp)
                                        .clickable { onOpenPlaylist(rec.toSummary(), rec.source == "favorites", saved) }
                                        .padding(12.dp),
                                    verticalAlignment = Alignment.CenterVertically,
                                ) {
                                    PlaylistGridCover(rec.covers, rec.source, 14.dp, modifier = Modifier.size(54.dp))
                                    Spacer(Modifier.width(12.dp))
                                    Column(modifier = Modifier.weight(1f)) {
                                        Text(rec.title, color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                        Text("${saved.size} треков офлайн", color = HMColors.TextSecondary, fontSize = 12.sp)
                                    }
                                }
                            }
                        }
                    }
                }

                item {
                    if (downloadedTracks.isEmpty()) {
                        Column(
                            modifier = Modifier.fillMaxWidth().liquidGlass(20.dp).padding(28.dp),
                            horizontalAlignment = Alignment.CenterHorizontally,
                            verticalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            Icon(Icons.Rounded.ArrowCircleDown, contentDescription = null, tint = Color.White.copy(0.4f), modifier = Modifier.size(36.dp))
                            Text("Пока нет скачанных треков", color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                            Text("Нажми ↓ рядом с плейлистом или треком, чтобы слушать без интернета", color = HMColors.TextSecondary, fontSize = 13.sp, textAlign = TextAlign.Center)
                        }
                    } else {
                        Column(
                            modifier = Modifier.fillMaxWidth().liquidGlass(20.dp).padding(12.dp),
                            verticalArrangement = Arrangement.spacedBy(2.dp),
                        ) {
                            downloadedTracks.forEach { tr ->
                                TrackRow(
                                    track = tr,
                                    isCurrent = currentTrack?.uniqueKey == tr.uniqueKey,
                                    isPlaying = isPlaying,
                                    isLiked = likeMap[tr.uniqueKey] ?: tr.liked,
                                    isDownloaded = true,
                                    isDownloading = false,
                                    onTap = { playerController.play(tr, inList = downloadedTracks) },
                                    onToggleLike = { playerController.toggleLike(tr) },
                                )
                            }
                        }
                    }
                }
            }
        }
    }

    if (showImportDialog) {
        ImportPlaylistDialog(
            apiClient = apiClient,
            playerController = playerController,
            onDismiss = { showImportDialog = false },
        )
    }
}

@Composable
private fun StackedPlaylistCard(playlist: PlaylistSummary, modifier: Modifier = Modifier) {
    Column(modifier = modifier) {
        Box(modifier = Modifier.fillMaxWidth().aspectRatio(1f)) {
            PlaylistGridCover(playlist.covers, playlist.source, 18.dp, modifier = Modifier.fillMaxSize())
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .clip(RoundedCornerShape(18.dp))
                    .background(Brush.verticalGradient(listOf(Color.Transparent, Color.Black.copy(0.6f), Color.Black.copy(0.92f)))),
            )
            Column(modifier = Modifier.fillMaxSize().padding(10.dp), verticalArrangement = Arrangement.SpaceBetween) {
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                    Text(
                        text = playlist.sourceBadge,
                        color = Color.White.copy(alpha = 0.9f),
                        fontSize = 10.sp,
                        fontWeight = FontWeight.Bold,
                        modifier = Modifier.clip(CircleShape).background(Color(0x90101218)).padding(horizontal = 8.dp, vertical = 3.dp),
                    )
                }
                Column {
                    Text(playlist.title, color = Color.White, fontSize = 14.5.sp, fontWeight = FontWeight.Bold, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    Text("${playlist.totalCount} треков", color = Color.White.copy(alpha = 0.75f), fontSize = 11.sp)
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun PlaylistDetailScreen(
    playlist: PlaylistSummary,
    isFavorites: Boolean,
    offlineTracks: List<Track>?,
    apiClient: ApiClient,
    offlineManager: OfflineManager,
    playerController: PlayerController,
    onBack: () -> Unit,
) {
    val scope = rememberCoroutineScope()
    val isConnected by apiClient.isConnected.collectAsState()
    val batchState by offlineManager.batchState.collectAsState()
    val downloadedTracks by offlineManager.downloadedTracks.collectAsState()
    val activeDownloads by offlineManager.activeDownloads.collectAsState()
    val currentTrack by playerController.currentTrack.collectAsState()
    val isPlaying by playerController.isPlaying.collectAsState()
    val likeMap by playerController.likeStateMap.collectAsState()

    var tracks by remember { mutableStateOf(offlineTracks ?: emptyList()) }
    var isLoading by remember { mutableStateOf(offlineTracks == null) }
    var isShowingOfflineFallback by remember { mutableStateOf(offlineTracks != null) }
    var isRefreshing by remember { mutableStateOf(false) }
    var reloadToken by remember { mutableIntStateOf(0) }
    var isLikingAll by remember { mutableStateOf(false) }
    var isSyncing by remember { mutableStateOf(false) }
    var showDeleteConfirm by remember { mutableStateOf(false) }
    var showSyncTokenPrompt by remember { mutableStateOf(false) }
    var syncToken by remember { mutableStateOf("") }
    var shareTarget by remember { mutableStateOf<AndroidShareTarget?>(null) }

    val allLiked = tracks.isNotEmpty() && tracks.all { likeMap[it.uniqueKey] ?: it.liked }

    val isOfflineView = offlineTracks != null || isShowingOfflineFallback || !isConnected
    val playableTracks = remember(tracks, downloadedTracks, isOfflineView) {
        if (isOfflineView) tracks.filter { offlineManager.isDownloaded(it.uniqueKey) } else tracks
    }

    LaunchedEffect(playlist.id, isFavorites, offlineTracks, reloadToken) {
        if (offlineTracks != null) {
            tracks = offlineTracks
            playerController.syncLikedState(offlineTracks)
            isShowingOfflineFallback = true
            isLoading = false
            isRefreshing = false
            return@LaunchedEffect
        }

        val offlineLocal = offlineManager.offlineTracks(playlist, isFavorites = isFavorites)
        val cached = apiClient.loadCachedPlaylistTracks(playlist.id, isFavorites) ?: emptyList()
        val initial = if (cached.isNotEmpty()) {
            val seen = cached.mapTo(HashSet()) { it.uniqueKey }
            cached + offlineLocal.filter { it.uniqueKey !in seen }
        } else {
            offlineLocal
        }
        if (initial.isNotEmpty()) {
            tracks = initial
            playerController.syncLikedState(initial)
        }

        isLoading = tracks.isEmpty()
        try {
            val fetched = if (isFavorites) apiClient.fetchAllFavorites() else apiClient.fetchAllPlaylistTracks(playlist.id).second
            tracks = fetched
            playerController.syncLikedState(fetched)
            apiClient.saveCachedPlaylistTracks(fetched, playlist.id, isFavorites)
            isShowingOfflineFallback = false
        } catch (_: Exception) {
            isShowingOfflineFallback = true
            if (tracks.isEmpty()) {
                val fb = offlineManager.offlineTracks(playlist, isFavorites = isFavorites)
                if (fb.isNotEmpty()) {
                    tracks = fb
                    playerController.syncLikedState(fb)
                }
            }
        } finally {
            isLoading = false
            isRefreshing = false
        }
    }

    val isDownloadingThis = batchState?.playlistId == playlist.id
    val allDownloaded = tracks.isNotEmpty() && tracks.all { t -> downloadedTracks.any { it.uniqueKey == t.uniqueKey } }
    val dlCount = remember(tracks, downloadedTracks) { offlineManager.downloadedCount(tracks) }
    val heroCovers = playlist.covers.ifEmpty { tracks.mapNotNull { it.coverProxyPath.takeIf(String::isNotBlank) }.distinct().take(4) }

    PullToRefreshBox(
        isRefreshing = isRefreshing,
        onRefresh = {
            isRefreshing = true
            reloadToken += 1
        },
        modifier = Modifier.fillMaxSize(),
    ) {
        LazyColumn(
            modifier = Modifier.fillMaxSize().statusBarsPadding(),
            contentPadding = PaddingValues(start = 18.dp, end = 18.dp, top = 8.dp, bottom = 175.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            item {
                Row(modifier = Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    IconButton(onClick = onBack, modifier = Modifier.size(38.dp).clip(CircleShape).background(HMColors.GlassFill)) {
                        Icon(Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = "Назад", tint = Color.White)
                    }
                    Spacer(Modifier.weight(1f))
                    if (!isFavorites && playlist.source != "favorites" && playlist.id > 0 && isConnected) {
                        if (playlist.hasSourceUrl) {
                            IconButton(
                                enabled = !isSyncing,
                                onClick = {
                                    scope.launch {
                                        isSyncing = true
                                        runCatching { apiClient.syncPlaylist(playlist.id) }
                                            .onSuccess { res ->
                                                reloadToken += 1
                                                playerController.showToast(if (res.added > 0) "🔄 Синхронизировано: +${res.added}" else "🔄 Плейлист актуален")
                                            }
                                            .onFailure { e ->
                                                val m = e.message.orEmpty()
                                                if (m.contains("OAuth", true) || m.contains("токен", true)) {
                                                    showSyncTokenPrompt = true
                                                } else {
                                                    playerController.showToast(m.ifBlank { "Ошибка синхронизации" })
                                                }
                                            }
                                        isSyncing = false
                                    }
                                },
                                modifier = Modifier.padding(end = 6.dp).size(38.dp).clip(CircleShape).background(HMColors.GlassFill),
                            ) {
                                if (isSyncing) CircularProgressIndicator(color = HMColors.BrandMint, strokeWidth = 2.dp, modifier = Modifier.size(18.dp))
                                else Icon(Icons.Rounded.Sync, contentDescription = "Синхронизировать", tint = HMColors.BrandMint)
                            }
                        }
                        IconButton(
                            onClick = { shareTarget = AndroidShareTarget.PlaylistTarget(playlist) },
                            modifier = Modifier.padding(end = 6.dp).size(38.dp).clip(CircleShape).background(HMColors.GlassFill),
                        ) {
                            Icon(Icons.Rounded.Share, contentDescription = "Поделиться", tint = HMColors.BrandCoral)
                        }
                        IconButton(
                            onClick = { showDeleteConfirm = true },
                            modifier = Modifier.size(38.dp).clip(CircleShape).background(HMColors.GlassFill),
                        ) {
                            Icon(Icons.Rounded.Delete, contentDescription = "Удалить", tint = Color.White.copy(alpha = 0.78f))
                        }
                    }
                }
            }
            item {
                Column(modifier = Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    PlaylistGridCover(heroCovers, playlist.source, 24.dp, modifier = Modifier.size(196.dp))
                    Text(playlist.title, color = Color.White, fontSize = 23.sp, fontWeight = FontWeight.Bold, textAlign = TextAlign.Center)
                    val totalStr = "${tracks.size.takeIf { it > 0 } ?: playlist.totalCount} треков"
                    Text(
                        text = if (dlCount > 0) "${playlist.sourceBadge} • $totalStr • $dlCount офлайн" else "${playlist.sourceBadge} • $totalStr",
                        color = HMColors.TextSecondary,
                        fontSize = 13.sp,
                    )
                }
            }
            if (batchState != null) {
                item { BatchDownloadBanner(batch = batchState, onCancel = { offlineManager.cancelBatch() }) }
            }
            item {
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    Button(
                        onClick = {
                            val first = playableTracks.firstOrNull()
                            if (first != null) {
                                playerController.play(first, inList = playableTracks)
                            } else if (tracks.isNotEmpty()) {
                                playerController.showToast("Нет скачанных треков в этом плейлисте")
                            }
                        },
                        enabled = tracks.isNotEmpty(),
                        colors = ButtonDefaults.buttonColors(containerColor = Color.Transparent),
                        modifier = Modifier.weight(1f).height(46.dp).clip(RoundedCornerShape(14.dp)).background(HMColors.BrandGradient),
                    ) {
                        Icon(Icons.Rounded.PlayArrow, contentDescription = null, tint = Color.White)
                        Spacer(Modifier.width(6.dp))
                        Text("Слушать", color = Color.White, fontWeight = FontWeight.Bold)
                    }
                    Button(
                        onClick = {
                            if (isDownloadingThis) offlineManager.cancelBatch()
                            else if (!allDownloaded && !isConnected) playerController.showToast("Скачивание доступно при подключении к сети")
                            else offlineManager.downloadPlaylist(playlist, preloadedTracks = tracks, isFavorites = isFavorites) { cnt ->
                                playerController.showToast("✓ Скачано треков: $cnt")
                            }
                        },
                        enabled = tracks.isNotEmpty(),
                        colors = ButtonDefaults.buttonColors(containerColor = HMColors.GlassFill),
                        shape = RoundedCornerShape(14.dp),
                        modifier = Modifier.weight(1f).height(46.dp).border(0.8.dp, HMColors.GlassStroke, RoundedCornerShape(14.dp)),
                    ) {
                        Icon(
                            imageVector = if (isDownloadingThis) Icons.Rounded.Close else if (allDownloaded) Icons.Rounded.CheckCircle else Icons.Rounded.ArrowCircleDown,
                            contentDescription = null,
                            tint = if (allDownloaded) HMColors.BrandMint else Color.White,
                        )
                        Spacer(Modifier.width(6.dp))
                        Text(if (isDownloadingThis) "Отмена" else if (allDownloaded) "Офлайн" else "Скачать", color = if (allDownloaded) HMColors.BrandMint else Color.White, fontWeight = FontWeight.Bold)
                    }
                }
                if (!isFavorites && playlist.source != "favorites" && playlist.id > 0 && isConnected && tracks.isNotEmpty()) {
                    Spacer(Modifier.height(10.dp))
                    Button(
                        enabled = !isLikingAll,
                        onClick = {
                            scope.launch {
                                isLikingAll = true
                                runCatching { apiClient.likeAllPlaylist(playlist.id) }
                                    .onSuccess { res ->
                                        playerController.markTracksLiked(tracks)
                                        playerController.showToast(if (res.added > 0) "❤️ Добавлено в Любимые: +${res.added}" else "Все треки уже в Любимых")
                                    }
                                    .onFailure { playerController.showToast("Не удалось добавить в Любимые") }
                                isLikingAll = false
                            }
                        },
                        colors = ButtonDefaults.buttonColors(containerColor = HMColors.GlassFill),
                        shape = RoundedCornerShape(14.dp),
                        modifier = Modifier.fillMaxWidth().height(44.dp).border(0.8.dp, HMColors.GlassStroke, RoundedCornerShape(14.dp)),
                    ) {
                        Icon(
                            imageVector = if (allLiked) Icons.Rounded.CheckCircle else Icons.Rounded.Favorite,
                            contentDescription = null,
                            tint = if (allLiked) HMColors.BrandMint else HMColors.HeartRed,
                        )
                        Spacer(Modifier.width(6.dp))
                        Text(if (allLiked) "Все в Любимых" else "Лайкнуть всё в Любимые", color = Color.White, fontWeight = FontWeight.Bold)
                    }
                }
            }
            if (isOfflineView && tracks.isNotEmpty()) {
                item {
                    Row(
                        modifier = Modifier.fillMaxWidth().liquidGlass(14.dp).padding(horizontal = 14.dp, vertical = 10.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Icon(Icons.Rounded.WifiOff, contentDescription = null, tint = Color(0xFFFF9F43), modifier = Modifier.size(16.dp))
                        Text(
                            text = "Офлайн-режим • доступно $dlCount скачанных треков",
                            color = Color.White.copy(alpha = 0.88f),
                            fontSize = 12.5.sp,
                            fontWeight = FontWeight.Medium,
                        )
                    }
                }
            }
            item {
                if (isLoading && tracks.isEmpty()) {
                    Box(modifier = Modifier.fillMaxWidth().padding(30.dp), contentAlignment = Alignment.Center) {
                        CircularProgressIndicator(color = Color.White)
                    }
                } else if (tracks.isEmpty()) {
                    Column(
                        modifier = Modifier.fillMaxWidth().liquidGlass(22.dp).padding(24.dp),
                        horizontalAlignment = Alignment.CenterHorizontally,
                        verticalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        Icon(
                            imageVector = if (isOfflineView) Icons.Rounded.WifiOff else Icons.Rounded.QueueMusic,
                            contentDescription = null,
                            tint = Color.White.copy(alpha = 0.45f),
                            modifier = Modifier.size(34.dp),
                        )
                        Text(
                            text = if (isOfflineView) "Треки недоступны офлайн" else "В этом плейлисте пока нет треков",
                            color = Color.White,
                            fontSize = 15.sp,
                            fontWeight = FontWeight.SemiBold,
                            textAlign = TextAlign.Center,
                        )
                        Button(
                            onClick = { reloadToken += 1 },
                            colors = ButtonDefaults.buttonColors(containerColor = Color.Transparent),
                            modifier = Modifier.clip(CircleShape).background(HMColors.BrandGradient),
                        ) {
                            Text("Повторить", color = Color.White, fontWeight = FontWeight.Bold)
                        }
                    }
                } else {
                    Column(modifier = Modifier.fillMaxWidth().liquidGlass(22.dp).padding(12.dp)) {
                        tracks.forEach { tr ->
                            val isSaved = downloadedTracks.any { it.uniqueKey == tr.uniqueKey }
                            val unavailableOffline = isOfflineView && !isSaved
                            TrackRow(
                                track = tr,
                                isCurrent = currentTrack?.uniqueKey == tr.uniqueKey,
                                isPlaying = isPlaying,
                                isLiked = likeMap[tr.uniqueKey] ?: tr.liked,
                                isDownloaded = isSaved,
                                isDownloading = activeDownloads.contains(tr.uniqueKey),
                                dimmed = unavailableOffline,
                                onTap = {
                                    if (unavailableOffline) {
                                        playerController.showToast("Трек не скачан для офлайн-режима")
                                    } else {
                                        val q = playableTracks
                                        playerController.play(tr, inList = if (q.isNotEmpty()) q else listOf(tr))
                                    }
                                },
                                onToggleLike = { playerController.toggleLike(tr) },
                                onDownload = if (isOfflineView) null else { { scope.launch { offlineManager.download(tr) } } },
                                onShare = if (isConnected) { { shareTarget = AndroidShareTarget.TrackTarget(tr) } } else null,
                            )
                        }
                    }
                }
            }
        }
    }

    shareTarget?.let { tgt ->
        ShareDialog(target = tgt, apiClient = apiClient, playerController = playerController, onDismiss = { shareTarget = null })
    }

    if (showDeleteConfirm) {
        AlertDialog(
            onDismissRequest = { showDeleteConfirm = false },
            containerColor = Color(0xFF171923),
            titleContentColor = Color.White,
            textContentColor = Color.White,
            title = { Text("Удалить плейлист?") },
            text = { Text("«${playlist.title}» будет удалён из медиатеки.") },
            confirmButton = {
                TextButton(onClick = {
                    showDeleteConfirm = false
                    scope.launch {
                        runCatching { apiClient.deletePlaylist(playlist.id) }
                            .onSuccess {
                                offlineManager.removeOfflinePlaylist(playlist.id)
                                playerController.showToast("Плейлист удалён")
                                onBack()
                            }
                    }
                }) { Text("Удалить", color = Color(0xFFFF6B6B)) }
            },
            dismissButton = {
                TextButton(onClick = { showDeleteConfirm = false }) { Text("Отмена", color = HMColors.TextSecondary) }
            },
        )
    }

    if (showSyncTokenPrompt) {
        AlertDialog(
            onDismissRequest = { showSyncTokenPrompt = false; syncToken = "" },
            containerColor = Color(0xFF171923),
            titleContentColor = Color.White,
            textContentColor = Color.White,
            title = { Text("OAuth-токен Яндекса") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("Нужен только в памяти для обновления закрытого плейлиста или «Мне нравится».", color = HMColors.TextSecondary, fontSize = 13.sp)
                    OutlinedTextField(
                        value = syncToken,
                        onValueChange = { syncToken = it },
                        singleLine = true,
                        visualTransformation = PasswordVisualTransformation(),
                        label = { Text("y0_...") },
                        colors = OutlinedTextFieldDefaults.colors(
                            focusedTextColor = Color.White,
                            unfocusedTextColor = Color.White,
                            focusedBorderColor = HMColors.BrandCoral,
                            unfocusedBorderColor = Color.White.copy(alpha = 0.25f),
                            focusedLabelColor = HMColors.BrandCoral,
                            unfocusedLabelColor = HMColors.TextSecondary,
                            cursorColor = HMColors.BrandCoral,
                        ),
                    )
                }
            },
            confirmButton = {
                TextButton(onClick = {
                    val tok = syncToken.trim()
                    syncToken = ""
                    showSyncTokenPrompt = false
                    if (tok.isNotEmpty()) {
                        scope.launch {
                            isSyncing = true
                            runCatching { apiClient.syncPlaylist(playlist.id, tok) }
                                .onSuccess {
                                    reloadToken += 1
                                    playerController.showToast(if (it.added > 0) "🔄 Синхронизировано: +${it.added}" else "🔄 Плейлист актуален")
                                }
                                .onFailure { playerController.showToast(it.message ?: "Ошибка синхронизации") }
                            isSyncing = false
                        }
                    }
                }) { Text("Обновить", color = HMColors.BrandMint) }
            },
            dismissButton = {
                TextButton(onClick = { showSyncTokenPrompt = false; syncToken = "" }) { Text("Отмена", color = HMColors.TextSecondary) }
            },
        )
    }
}

@Composable
fun ReleaseDetailScreen(
    release: ReleaseItem? = null,
    trackForAlbum: Track? = null,
    apiClient: ApiClient,
    offlineManager: OfflineManager,
    playerController: PlayerController,
    onBack: () -> Unit,
    onOpenArtist: (ArtistItem) -> Unit = {},
) {
    val scope = rememberCoroutineScope()
    val batchState by offlineManager.batchState.collectAsState()
    val downloadedTracks by offlineManager.downloadedTracks.collectAsState()
    val activeDownloads by offlineManager.activeDownloads.collectAsState()
    val currentTrack by playerController.currentTrack.collectAsState()
    val isPlaying by playerController.isPlaying.collectAsState()
    val likeMap by playerController.likeStateMap.collectAsState()

    var detail by remember { mutableStateOf<ReleaseDetailResponse?>(null) }
    var tracks by remember { mutableStateOf<List<Track>>(emptyList()) }
    var coverPath by remember { mutableStateOf(release?.coverProxyPath ?: trackForAlbum?.coverProxyPath.orEmpty()) }
    var isLoading by remember { mutableStateOf(true) }
    var loadError by remember { mutableStateOf<String?>(null) }
    var reloadToken by remember { mutableIntStateOf(0) }
    var savedPlaylistId by remember { mutableIntStateOf(0) }
    var isSavingPlaylist by remember { mutableStateOf(false) }
    var isLikingAll by remember { mutableStateOf(false) }
    var artistChoices by remember { mutableStateOf<List<String>?>(null) }
    var shareTarget by remember { mutableStateOf<AndroidShareTarget?>(null) }
    val isConnected by apiClient.isConnected.collectAsState()

    val loadKey = "${release?.albumId.orEmpty()}|${trackForAlbum?.uniqueKey.orEmpty()}|$reloadToken"
    LaunchedEffect(loadKey) {
        isLoading = true
        loadError = null
        try {
            val res = when {
                release != null -> apiClient.fetchReleaseDetail(release.albumId)
                trackForAlbum != null -> apiClient.fetchTrackAlbum(trackForAlbum)
                else -> null
            }
            if (res != null) {
                detail = res
                tracks = res.tracks
                savedPlaylistId = res.savedPlaylistId
                if (res.coverProxyPath.isNotBlank()) coverPath = res.coverProxyPath
                playerController.syncLikedState(res.tracks)
            }
        } catch (_: Exception) {
            if (tracks.isEmpty()) {
                loadError = "Список треков недоступен"
            }
        }
        isLoading = false
    }

    val resolvedTitle = detail?.title?.takeIf { it.isNotBlank() }
        ?: release?.title
        ?: trackForAlbum?.album?.takeIf { it.isNotBlank() }
        ?: trackForAlbum?.title
        ?: "Релиз"
    val resolvedArtist = detail?.artist?.takeIf { it.isNotBlank() }
        ?: release?.artist
        ?: trackForAlbum?.artist
        ?: ""
    val resolvedType = detail?.recordType?.takeIf { it.isNotBlank() }
        ?: release?.recordType
        ?: if (tracks.size > 3) "album" else "single"
    val resolvedDate = detail?.releaseDate?.takeIf { it.isNotBlank() }
        ?: release?.releaseDate
        ?: ""
    val resolvedMeta = ReleaseItem(
        albumId = detail?.albumId?.takeIf { it.isNotBlank() } ?: release?.albumId.orEmpty(),
        artist = resolvedArtist,
        title = resolvedTitle,
        recordType = resolvedType,
        releaseDate = resolvedDate,
        trackCount = maxOf(release?.trackCount ?: 0, tracks.size),
        coverProxyPath = coverPath,
    )

    fun openArtist() {
        val parsed = ArtistParser.parse(resolvedArtist)
        if (parsed.size > 1) {
            artistChoices = parsed
        } else {
            val name = parsed.firstOrNull() ?: resolvedArtist.trim()
            if (name.isNotEmpty()) {
                onOpenArtist(ArtistItem(artistId = "0", name = name))
            }
        }
    }

    val synthId = resolvedMeta.albumId.toIntOrNull() ?: 0
    val isDownloadingThis = synthId > 0 && batchState?.playlistId == synthId
    val allDownloaded = tracks.isNotEmpty() && tracks.all { t -> downloadedTracks.any { it.uniqueKey == t.uniqueKey } }

    LazyColumn(
        modifier = Modifier.fillMaxSize().statusBarsPadding(),
        contentPadding = PaddingValues(start = 18.dp, end = 18.dp, top = 8.dp, bottom = 175.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        item {
            IconButton(onClick = onBack, modifier = Modifier.size(38.dp).clip(CircleShape).background(HMColors.GlassFill)) {
                Icon(Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = "Назад", tint = Color.White)
            }
        }
        item {
            Column(modifier = Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(10.dp)) {
                CoverImage(coverProxyPath = coverPath, fingerprintKey = trackForAlbum?.uniqueKey.orEmpty(), cornerRadius = 24.dp, modifier = Modifier.size(210.dp))
                val badgeText = listOfNotNull(
                    resolvedMeta.recordTypeBadge,
                    resolvedMeta.formattedReleaseDate.takeIf { it.isNotBlank() },
                ).joinToString(" • ")
                Text(
                    text = badgeText,
                    color = HMColors.BrandMint,
                    fontSize = 12.sp,
                    fontWeight = FontWeight.Bold,
                    modifier = Modifier.liquidGlass(50.dp).padding(horizontal = 12.dp, vertical = 5.dp),
                )
                Text(resolvedTitle, color = Color.White, fontSize = 23.sp, fontWeight = FontWeight.Bold, textAlign = TextAlign.Center)
                if (resolvedArtist.isNotBlank()) {
                    Row(
                        modifier = Modifier.clickable { openArtist() },
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(resolvedArtist, color = HMColors.TextSecondary, fontSize = 15.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Icon(Icons.AutoMirrored.Rounded.KeyboardArrowRight, contentDescription = null, tint = Color.White.copy(alpha = 0.45f), modifier = Modifier.size(16.dp))
                    }
                }
            }
        }
        if (batchState != null) {
            item { BatchDownloadBanner(batch = batchState, onCancel = { offlineManager.cancelBatch() }) }
        }
        item {
            Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                Button(
                    onClick = { tracks.firstOrNull()?.let { playerController.play(it, inList = tracks) } },
                    enabled = tracks.isNotEmpty(),
                    colors = ButtonDefaults.buttonColors(containerColor = Color.Transparent),
                    modifier = Modifier.weight(1f).height(46.dp).clip(RoundedCornerShape(14.dp)).background(HMColors.BrandGradient),
                ) {
                    Icon(Icons.Rounded.PlayArrow, contentDescription = null, tint = Color.White)
                    Spacer(Modifier.width(6.dp))
                    Text("Слушать", color = Color.White, fontWeight = FontWeight.Bold)
                }
                Button(
                    onClick = {
                        if (isDownloadingThis) offlineManager.cancelBatch()
                        else {
                            val summary = PlaylistSummary(
                                id = synthId,
                                title = "$resolvedArtist — $resolvedTitle",
                                source = "deezer_release",
                                totalCount = tracks.size,
                                covers = if (coverPath.isBlank()) emptyList() else listOf(coverPath),
                            )
                            offlineManager.downloadPlaylist(summary, preloadedTracks = tracks, isFavorites = false) { cnt ->
                                playerController.showToast("✓ Скачано треков: $cnt")
                            }
                        }
                    },
                    enabled = tracks.isNotEmpty(),
                    colors = ButtonDefaults.buttonColors(containerColor = HMColors.GlassFill),
                    shape = RoundedCornerShape(14.dp),
                    modifier = Modifier.weight(1f).height(46.dp).border(0.8.dp, HMColors.GlassStroke, RoundedCornerShape(14.dp)),
                ) {
                    Icon(
                        imageVector = if (isDownloadingThis) Icons.Rounded.Close else if (allDownloaded) Icons.Rounded.CheckCircle else Icons.Rounded.ArrowCircleDown,
                        contentDescription = null,
                        tint = if (allDownloaded) HMColors.BrandMint else Color.White,
                    )
                    Spacer(Modifier.width(6.dp))
                    Text(if (isDownloadingThis) "Отмена" else if (allDownloaded) "Офлайн" else "Скачать", color = if (allDownloaded) HMColors.BrandMint else Color.White, fontWeight = FontWeight.Bold)
                }
            }
            if (tracks.isNotEmpty()) {
                Spacer(Modifier.height(10.dp))
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    val isSavedPl = savedPlaylistId > 0
                    Button(
                        enabled = !isSavingPlaylist,
                        onClick = {
                            scope.launch {
                                isSavingPlaylist = true
                                val fullTitle = if (resolvedArtist.isNotBlank()) "$resolvedArtist — $resolvedTitle" else resolvedTitle
                                runCatching {
                                    apiClient.savePlaylistToLibrary(
                                        albumId = resolvedMeta.albumId.ifBlank { null },
                                        title = fullTitle,
                                        tracks = tracks,
                                        mode = if (isSavedPl) "remove" else "save",
                                    )
                                }.onSuccess { res ->
                                    savedPlaylistId = if (res.saved) res.playlistId else 0
                                    playerController.showToast(if (res.saved) "✓ Альбом добавлен в медиатеку" else "Альбом убран из медиатеки")
                                }
                                isSavingPlaylist = false
                            }
                        },
                        colors = ButtonDefaults.buttonColors(containerColor = HMColors.GlassFill),
                        shape = RoundedCornerShape(14.dp),
                        modifier = Modifier.weight(1f).height(44.dp).border(0.8.dp, HMColors.GlassStroke, RoundedCornerShape(14.dp)),
                    ) {
                        Icon(
                            imageVector = if (isSavedPl) Icons.Rounded.Bookmark else Icons.Rounded.BookmarkBorder,
                            contentDescription = null,
                            tint = if (isSavedPl) HMColors.BrandMint else Color.White,
                        )
                        Spacer(Modifier.width(6.dp))
                        Text(if (isSavedPl) "В медиатеке" else "В медиатеку", color = Color.White, fontSize = 13.sp, fontWeight = FontWeight.Bold)
                    }
                    val allRelLiked = tracks.all { likeMap[it.uniqueKey] ?: it.liked }
                    Button(
                        enabled = !isLikingAll,
                        onClick = {
                            scope.launch {
                                isLikingAll = true
                                runCatching { apiClient.addFavoritesBatch(tracks) }.onSuccess { res ->
                                    playerController.markTracksLiked(tracks)
                                    playerController.showToast(if (res.added > 0) "❤️ В Любимые: +${res.added}" else "Все треки уже в Любимых")
                                }
                                isLikingAll = false
                            }
                        },
                        colors = ButtonDefaults.buttonColors(containerColor = HMColors.GlassFill),
                        shape = RoundedCornerShape(14.dp),
                        modifier = Modifier.weight(1f).height(44.dp).border(0.8.dp, HMColors.GlassStroke, RoundedCornerShape(14.dp)),
                    ) {
                        Icon(
                            imageVector = if (allRelLiked) Icons.Rounded.CheckCircle else Icons.Rounded.FavoriteBorder,
                            contentDescription = null,
                            tint = if (allRelLiked) HMColors.BrandMint else HMColors.HeartRed,
                        )
                        Spacer(Modifier.width(6.dp))
                        Text(if (allRelLiked) "В Любимых" else "Лайкнуть всё", color = Color.White, fontSize = 13.sp, fontWeight = FontWeight.Bold)
                    }
                }
            }
        }
        item {
            if (isLoading && tracks.isEmpty()) {
                Box(modifier = Modifier.fillMaxWidth().padding(30.dp), contentAlignment = Alignment.Center) {
                    CircularProgressIndicator(color = Color.White)
                }
            } else if (loadError != null && tracks.isEmpty()) {
                Column(
                    modifier = Modifier.fillMaxWidth().liquidGlass(22.dp).padding(22.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Text(loadError!!, color = HMColors.TextSecondary, fontSize = 14.sp)
                    Button(
                        onClick = { reloadToken += 1 },
                        colors = ButtonDefaults.buttonColors(containerColor = Color.Transparent),
                        modifier = Modifier.clip(CircleShape).background(HMColors.BrandGradient),
                    ) {
                        Text("Повторить", color = Color.White, fontWeight = FontWeight.Bold)
                    }
                }
            } else if (tracks.isEmpty()) {
                Box(modifier = Modifier.fillMaxWidth().liquidGlass(22.dp).padding(22.dp), contentAlignment = Alignment.Center) {
                    Text("Список треков недоступен", color = HMColors.TextSecondary, fontSize = 14.sp)
                }
            } else {
                Column(modifier = Modifier.fillMaxWidth().liquidGlass(22.dp).padding(12.dp)) {
                    tracks.forEach { tr ->
                        TrackRow(
                            track = tr,
                            isCurrent = currentTrack?.uniqueKey == tr.uniqueKey,
                            isPlaying = isPlaying,
                            isLiked = likeMap[tr.uniqueKey] ?: tr.liked,
                            isDownloaded = downloadedTracks.any { it.uniqueKey == tr.uniqueKey },
                            isDownloading = activeDownloads.contains(tr.uniqueKey),
                            onTap = { playerController.play(tr, inList = tracks) },
                            onToggleLike = { playerController.toggleLike(tr) },
                            onDownload = { scope.launch { offlineManager.download(tr) } },
                            onShare = if (isConnected) { { shareTarget = AndroidShareTarget.TrackTarget(tr) } } else null,
                        )
                    }
                }
            }
        }
    }

    shareTarget?.let { tgt ->
        ShareDialog(target = tgt, apiClient = apiClient, playerController = playerController, onDismiss = { shareTarget = null })
    }

    artistChoices?.let { choices ->
        AlertDialog(
            onDismissRequest = { artistChoices = null },
            containerColor = Color(0xFF171923),
            titleContentColor = Color.White,
            textContentColor = Color.White,
            title = { Text("Выберите артиста", fontWeight = FontWeight.Bold) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    choices.forEach { name ->
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .clip(RoundedCornerShape(12.dp))
                                .background(Color.White.copy(alpha = 0.08f))
                                .clickable {
                                    artistChoices = null
                                    onOpenArtist(ArtistItem(artistId = "0", name = name))
                                }
                                .padding(horizontal = 14.dp, vertical = 12.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Icon(Icons.Rounded.Mic, contentDescription = null, tint = HMColors.BrandCoral, modifier = Modifier.size(16.dp))
                            Spacer(Modifier.width(10.dp))
                            Text(name, color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.Medium)
                        }
                    }
                }
            },
            confirmButton = {},
            dismissButton = {
                TextButton(onClick = { artistChoices = null }) {
                    Text("Отмена", color = HMColors.TextSecondary)
                }
            },
        )
    }
}
