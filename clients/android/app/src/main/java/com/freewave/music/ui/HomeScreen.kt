package com.freewave.music.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.Bolt
import androidx.compose.material.icons.rounded.Explore
import androidx.compose.material.icons.rounded.GraphicEq
import androidx.compose.material.icons.rounded.Inbox
import androidx.compose.material.icons.rounded.NightsStay
import androidx.compose.material.icons.rounded.Computer
import androidx.compose.material.icons.rounded.Devices
import androidx.compose.material.icons.rounded.Person
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Spa
import androidx.compose.material.icons.rounded.WifiOff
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
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.freewave.music.data.ApiClient
import com.freewave.music.data.ArtistItem
import com.freewave.music.data.HomePayload
import com.freewave.music.data.LibraryStats
import com.freewave.music.data.OfflineManager
import com.freewave.music.data.ReleaseItem
import com.freewave.music.data.Track
import com.freewave.music.data.WaveMode
import com.freewave.music.playback.PlayerController
import kotlinx.coroutines.launch

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun HomeScreen(
    apiClient: ApiClient,
    offlineManager: OfflineManager,
    playerController: PlayerController,
    onOpenSettings: () -> Unit,
    onOpenNowPlaying: () -> Unit,
    onOpenRelease: (ReleaseItem) -> Unit,
    onOpenArtist: (ArtistItem) -> Unit,
) {
    val scope = rememberCoroutineScope()
    val isConnected by apiClient.isConnected.collectAsState()
    val lastStats by apiClient.lastStats.collectAsState()
    val currentTrack by playerController.currentTrack.collectAsState()
    val isPlaying by playerController.isPlaying.collectAsState()
    val isStartingWave by playerController.isStartingWave.collectAsState()
    val activeWaveMode by playerController.activeWaveMode.collectAsState()
    val likeMap by playerController.likeStateMap.collectAsState()
    val downloadedTracks by offlineManager.downloadedTracks.collectAsState()
    val activeDownloads by offlineManager.activeDownloads.collectAsState()

    var payload by remember { mutableStateOf<HomePayload?>(null) }
    var releases by remember { mutableStateOf<List<ReleaseItem>>(emptyList()) }
    var selectedMode by remember { mutableStateOf("balance") }
    var showDevices by remember { mutableStateOf(false) }
    var showInbox by remember { mutableStateOf(false) }
    val activeRemote by playerController.activeRemoteDevice.collectAsState()
    val availableDevices by playerController.availableDevices.collectAsState()

    LaunchedEffect(isConnected) {
        if (isConnected) playerController.refreshConnectDevices()
    }
    var isRefreshing by remember { mutableStateOf(false) }
    var errorMsg by remember { mutableStateOf<String?>(null) }

    val defaultModes = remember {
        listOf(
            WaveMode("balance", "Поток", "Умный баланс вкуса", "crimson"),
            WaveMode("balance:drive", "Драйв", "Энергия и бас", "orange"),
            WaveMode("balance:chill", "Чилл", "Спокойный грув", "teal"),
            WaveMode("balance:deep", "Ночь", "Глубокая атмосфера", "indigo"),
            WaveMode("discovery", "Открытия", "Свежие находки", "violet"),
        )
    }

    suspend fun loadHome() {
        if (payload == null) {
            apiClient.loadCachedHome()?.let { cached ->
                payload = cached
                if (cached.newReleases.isNotEmpty()) releases = cached.newReleases
                playerController.syncLikedState(cached.recent + cached.favoritesPreview)
            }
        }
        isRefreshing = payload == null
        try {
            val fresh = apiClient.fetchHome()
            payload = fresh
            playerController.syncLikedState(fresh.recent + fresh.favoritesPreview)
            apiClient.saveCachedHome(fresh)
            errorMsg = null
            if (fresh.newReleases.isNotEmpty()) {
                releases = fresh.newReleases
            } else {
                scope.launch {
                    runCatching { apiClient.fetchReleases() }.getOrNull()?.let { releases = it.releases }
                }
            }
            scope.launch { apiClient.prefetchTracks(fresh.recent.take(2)) }
        } catch (e: Exception) {
            if (payload == null) errorMsg = e.message ?: "Нет связи с медиатекой"
        } finally {
            isRefreshing = false
        }
    }

    LaunchedEffect(Unit) { loadHome() }

    val stats = payload?.stats ?: lastStats
    val modes = payload?.waveModes?.takeIf { it.isNotEmpty() } ?: defaultModes

    PullToRefreshBox(
        isRefreshing = isRefreshing,
        onRefresh = { scope.launch { loadHome() } },
        modifier = Modifier.fillMaxSize(),
    ) {
        LazyColumn(
            modifier = Modifier.fillMaxSize().statusBarsPadding(),
            contentPadding = PaddingValues(start = 18.dp, end = 18.dp, top = 10.dp, bottom = 175.dp),
            verticalArrangement = Arrangement.spacedBy(22.dp),
        ) {
            item {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Box(
                                modifier = Modifier
                                    .size(8.dp)
                                    .clip(CircleShape)
                                    .background(if (isConnected) HMColors.BrandMint else Color(0xFFFF9F43)),
                            )
                            Text(
                                text = if (isConnected) "Моя музыка" else "Офлайн-режим",
                                color = Color.White,
                                fontSize = 21.sp,
                                fontWeight = FontWeight.Bold,
                            )
                        }
                        if (isConnected && stats.favoritesCount > 0) {
                            Text(
                                text = "${stats.favoritesCount} любимых • ${stats.cachedTracks} в кэше",
                                color = HMColors.TextSecondary,
                                fontSize = 12.sp,
                            )
                        }
                    }

                    if (isConnected) {
                        val unseenCount = lastStats.inboxUnseen
                        Box {
                            IconButton(
                                onClick = { showInbox = true },
                                modifier = Modifier
                                    .size(40.dp)
                                    .clip(CircleShape)
                                    .background(HMColors.GlassFill)
                                    .border(
                                        0.9.dp,
                                        if (unseenCount > 0) HMColors.BrandCoral.copy(alpha = 0.65f) else HMColors.GlassStroke,
                                        CircleShape,
                                    ),
                            ) {
                                Icon(
                                    imageVector = Icons.Rounded.Inbox,
                                    contentDescription = "Входящие",
                                    tint = if (unseenCount > 0) HMColors.BrandCoral else Color.White,
                                    modifier = Modifier.size(19.dp),
                                )
                            }
                            if (unseenCount > 0) {
                                Box(
                                    modifier = Modifier
                                        .size(16.dp)
                                        .align(Alignment.TopEnd)
                                        .clip(CircleShape)
                                        .background(HMColors.BrandCoral),
                                    contentAlignment = Alignment.Center,
                                ) {
                                    Text("${minOf(unseenCount, 9)}", color = Color.White, fontSize = 9.sp, fontWeight = FontWeight.Bold)
                                }
                            }
                        }
                        Spacer(Modifier.width(8.dp))

                        Box {
                            IconButton(
                                onClick = { showDevices = true },
                                modifier = Modifier
                                    .size(40.dp)
                                    .clip(CircleShape)
                                    .background(HMColors.GlassFill)
                                    .border(
                                        0.9.dp,
                                        if (activeRemote != null) HMColors.BrandMint.copy(alpha = 0.55f) else HMColors.GlassStroke,
                                        CircleShape,
                                    ),
                            ) {
                                Icon(
                                    imageVector = if (activeRemote != null) Icons.Rounded.Computer else Icons.Rounded.Devices,
                                    contentDescription = "Устройства",
                                    tint = if (activeRemote != null) HMColors.BrandMint else Color.White,
                                    modifier = Modifier.size(19.dp),
                                )
                            }
                            if (availableDevices.isNotEmpty()) {
                                Box(
                                    modifier = Modifier
                                        .size(9.dp)
                                        .align(Alignment.TopEnd)
                                        .clip(CircleShape)
                                        .background(HMColors.BrandMint),
                                )
                            }
                        }
                        Spacer(Modifier.width(8.dp))
                    }

                    IconButton(
                        onClick = onOpenSettings,
                        modifier = Modifier
                            .size(40.dp)
                            .clip(CircleShape)
                            .background(HMColors.GlassFill)
                            .border(0.8.dp, HMColors.GlassStroke, CircleShape),
                    ) {
                        Icon(Icons.Rounded.Person, contentDescription = "Профиль", tint = Color.White, modifier = Modifier.size(20.dp))
                    }
                }
            }

            item {
                WaveStageHeroCard(
                    modes = modes,
                    selectedMode = selectedMode,
                    stats = stats,
                    currentTrack = currentTrack,
                    fallbackTrack = payload?.recent?.firstOrNull() ?: payload?.favoritesPreview?.firstOrNull(),
                    isPlaying = isPlaying || (isPlaying && activeWaveMode != null),
                    isLoadingWave = isStartingWave,
                    onStartWave = {
                        scope.launch {
                            val ok = playerController.startWave(mode = selectedMode)
                            if (ok || playerController.currentTrack.value != null) {
                                onOpenNowPlaying()
                            }
                        }
                    },
                    onSelectVibe = { modeId ->
                        selectedMode = modeId
                        scope.launch { playerController.startWave(mode = modeId) }
                    },
                )
            }

            if (errorMsg != null) {
                item {
                    Row(
                        modifier = Modifier.fillMaxWidth().liquidGlass(16.dp).padding(12.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Icon(Icons.Rounded.WifiOff, contentDescription = null, tint = Color(0xFFFF9F43), modifier = Modifier.size(18.dp))
                        Spacer(Modifier.width(10.dp))
                        Text(errorMsg!!, color = Color.White.copy(alpha = 0.88f), fontSize = 13.sp, modifier = Modifier.weight(1f))
                        TextButton(onClick = { scope.launch { loadHome() } }) {
                            Text("Повторить", color = HMColors.BrandCoral, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
                        }
                    }
                }
            }

            if (releases.isNotEmpty()) {
                item {
                    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        Row(modifier = Modifier.fillMaxWidth(), verticalAlignment = Alignment.Bottom) {
                            Text("Новые релизы", color = Color.White, fontSize = 20.sp, fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
                            Text("Ежедневно", color = HMColors.TextSecondary, fontSize = 12.sp, fontWeight = FontWeight.Medium)
                        }
                        LazyRow(horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                            items(releases, key = { it.stableId }) { rel ->
                                NewReleaseCard(release = rel, onClick = { onOpenRelease(rel) })
                            }
                        }
                    }
                }
            }

            val recent = payload?.recent ?: emptyList()
            if (recent.isNotEmpty()) {
                item {
                    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        Text("Недавно слушал", color = Color.White, fontSize = 20.sp, fontWeight = FontWeight.Bold)
                        LazyRow(horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                            items(recent, key = { it.uniqueKey }) { tr ->
                                EditorialCoverCard(track = tr) {
                                    if (!isConnected) {
                                        if (offlineManager.isDownloaded(tr.uniqueKey)) {
                                            val dl = recent.filter { offlineManager.isDownloaded(it.uniqueKey) }.ifEmpty { listOf(tr) }
                                            playerController.play(tr, inList = dl)
                                        } else {
                                            playerController.showToast("Трек не скачан для офлайн-режима")
                                        }
                                    } else {
                                        playerController.play(tr, inList = recent)
                                    }
                                }
                            }
                        }
                    }
                }
            }

            val favs = payload?.favoritesPreview ?: emptyList()
            if (favs.isNotEmpty()) {
                item {
                    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        Row(modifier = Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                            Text("Любимые треки", color = Color.White, fontSize = 20.sp, fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
                            Text("Сначала новые", color = HMColors.TextSecondary, fontSize = 12.sp)
                        }
                        Column(
                            modifier = Modifier.fillMaxWidth().liquidGlass(22.dp).padding(12.dp),
                            verticalArrangement = Arrangement.spacedBy(2.dp),
                        ) {
                            favs.take(6).forEach { tr ->
                                TrackRow(
                                    track = tr,
                                    isCurrent = currentTrack?.uniqueKey == tr.uniqueKey,
                                    isPlaying = isPlaying,
                                    isLiked = likeMap[tr.uniqueKey] ?: tr.liked,
                                    isDownloaded = downloadedTracks.any { it.uniqueKey == tr.uniqueKey },
                                    isDownloading = activeDownloads.contains(tr.uniqueKey),
                                    onTap = {
                                        if (!isConnected) {
                                            if (offlineManager.isDownloaded(tr.uniqueKey)) {
                                                val dl = favs.filter { offlineManager.isDownloaded(it.uniqueKey) }.ifEmpty { listOf(tr) }
                                                playerController.play(tr, inList = dl)
                                            } else {
                                                playerController.showToast("Трек не скачан для офлайн-режима")
                                            }
                                        } else {
                                            playerController.play(tr, inList = favs)
                                        }
                                    },
                                    onToggleLike = { playerController.toggleLike(tr) },
                                    onDownload = { scope.launch { offlineManager.download(tr) } },
                                )
                            }
                        }
                    }
                }
            }

            val artists = payload?.topArtists ?: emptyList()
            if (artists.isNotEmpty()) {
                item {
                    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        Text("Твои артисты", color = Color.White, fontSize = 20.sp, fontWeight = FontWeight.Bold)
                        LazyRow(horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                            items(artists, key = { it.artistId.ifBlank { it.name } }) { art ->
                                Column(
                                    modifier = Modifier.width(94.dp).clickable { onOpenArtist(art) },
                                    horizontalAlignment = Alignment.CenterHorizontally,
                                    verticalArrangement = Arrangement.spacedBy(8.dp),
                                ) {
                                    CoverImage(
                                        coverProxyPath = art.pictureProxyPath,
                                        isCircle = true,
                                        modifier = Modifier.size(90.dp),
                                    )
                                    Text(art.name, color = Color.White, fontSize = 13.sp, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    if (showDevices) {
        ConnectDeviceSheet(
            playerController = playerController,
            onDismiss = { showDevices = false },
        )
    }
    if (showInbox) {
        InboxDialog(
            apiClient = apiClient,
            playerController = playerController,
            onDismiss = { showInbox = false },
        )
    }
}

private fun modeIcon(id: String): ImageVector = when (id) {
    "balance" -> Icons.Rounded.AutoAwesome
    "balance:drive" -> Icons.Rounded.Bolt
    "balance:chill" -> Icons.Rounded.Spa
    "balance:deep" -> Icons.Rounded.NightsStay
    "discovery" -> Icons.Rounded.Explore
    else -> Icons.Rounded.GraphicEq
}

@Composable
private fun WaveStageHeroCard(
    modes: List<WaveMode>,
    selectedMode: String,
    stats: LibraryStats,
    currentTrack: Track?,
    fallbackTrack: Track?,
    isPlaying: Boolean,
    isLoadingWave: Boolean = false,
    onStartWave: () -> Unit,
    onSelectVibe: (String) -> Unit,
) {
    val curMode = modes.firstOrNull { it.id == selectedMode } ?: modes.first()
    val accent = waveAccentColor(curMode.accent)
    val secondary = waveSecondaryColor(curMode.accent)
    val displayTrack = currentTrack ?: fallbackTrack

    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(28.dp))
            .background(
                Brush.verticalGradient(
                    listOf(Color(0xFF1A1628), Color(0xFF10101A)),
                )
            )
            .border(
                1.dp,
                Brush.linearGradient(listOf(accent.copy(0.55f), Color.White.copy(0.16f), secondary.copy(0.45f))),
                RoundedCornerShape(28.dp),
            )
            .padding(16.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Row(modifier = Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Row(
                modifier = Modifier
                    .clip(CircleShape)
                    .background(accent.copy(alpha = 0.16f))
                    .border(0.8.dp, accent.copy(alpha = 0.45f), CircleShape)
                    .padding(horizontal = 10.dp, vertical = 5.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(5.dp),
            ) {
                Icon(Icons.Rounded.AutoAwesome, contentDescription = null, tint = accent, modifier = Modifier.size(12.dp))
                Text("ПОТОК", color = accent, fontSize = 10.sp, fontWeight = FontWeight.ExtraBold, letterSpacing = 0.6.sp)
            }

            Spacer(Modifier.weight(1f))

            Text(
                text = "${stats.favoritesCount} ❤️ • ${stats.cachedTracks}",
                color = Color.White.copy(alpha = 0.78f),
                fontSize = 11.sp,
                fontWeight = FontWeight.SemiBold,
                modifier = Modifier
                    .clip(CircleShape)
                    .background(Color.White.copy(alpha = 0.08f))
                    .padding(horizontal = 10.dp, vertical = 5.dp),
            )
        }

        Box(modifier = Modifier.clickable(onClick = onStartWave)) {
            WaveVinylOrb(
                coverPath = displayTrack?.coverProxyPath ?: "",
                fingerprintKey = displayTrack?.uniqueKey ?: "",
                accent = accent,
                secondary = secondary,
                isPlaying = isPlaying,
                isLoading = isLoadingWave,
                sizeDp = 162.dp,
            )
        }

        Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text("Моя Волна", color = Color.White, fontSize = 23.sp, fontWeight = FontWeight.Bold)
            Text(
                text = if (isLoadingWave) "Подбираю поток..." else (currentTrack?.let { "${it.title} • ${it.artist}" } ?: curMode.subtitle),
                color = Color.White.copy(alpha = 0.75f),
                fontSize = 13.sp,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }

        Row(
            modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(7.dp),
        ) {
            modes.forEach { m ->
                val sel = m.id == selectedMode
                val c = waveAccentColor(m.accent)
                Row(
                    modifier = Modifier
                        .clip(CircleShape)
                        .background(if (sel) c.copy(alpha = 0.42f) else Color.White.copy(alpha = 0.08f))
                        .border(1.dp, if (sel) c.copy(alpha = 0.9f) else Color.White.copy(alpha = 0.14f), CircleShape)
                        .clickable { onSelectVibe(m.id) }
                        .padding(horizontal = 12.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(5.dp),
                ) {
                    Icon(modeIcon(m.id), contentDescription = null, tint = if (sel) Color.White else c, modifier = Modifier.size(13.dp))
                    Text(m.title, color = if (sel) Color.White else Color.White.copy(alpha = 0.85f), fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
                }
            }
        }
    }
}

@Composable
private fun NewReleaseCard(release: ReleaseItem, onClick: () -> Unit) {
    Column(
        modifier = Modifier.width(154.dp).clickable(onClick = onClick),
        verticalArrangement = Arrangement.spacedBy(7.dp),
    ) {
        Box(modifier = Modifier.size(154.dp)) {
            CoverImage(
                coverProxyPath = release.coverProxyPath,
                cornerRadius = 18.dp,
                modifier = Modifier.fillMaxSize(),
            )
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .clip(RoundedCornerShape(18.dp))
                    .background(Brush.verticalGradient(listOf(Color.Black.copy(alpha = 0.45f), Color.Transparent, Color.Black.copy(alpha = 0.30f)))),
            )
            Row(
                modifier = Modifier.fillMaxWidth().padding(8.dp),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = release.recordTypeBadge,
                    color = Color.White,
                    fontSize = 10.sp,
                    fontWeight = FontWeight.Bold,
                    modifier = Modifier
                        .clip(CircleShape)
                        .background(Color(0x90101218))
                        .padding(horizontal = 7.dp, vertical = 3.dp),
                )
                Text(
                    text = release.formattedReleaseDate,
                    color = HMColors.BrandMint,
                    fontSize = 10.sp,
                    fontWeight = FontWeight.SemiBold,
                    modifier = Modifier
                        .clip(CircleShape)
                        .background(Color(0xA6000000))
                        .padding(horizontal = 7.dp, vertical = 3.dp),
                )
            }
        }
        Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(release.title, color = Color.White, fontSize = 13.5.sp, fontWeight = FontWeight.Bold, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(release.artist, color = HMColors.TextSecondary, fontSize = 11.5.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
}

@Composable
private fun EditorialCoverCard(track: Track, onClick: () -> Unit) {
    Box(
        modifier = Modifier
            .width(168.dp)
            .height(196.dp)
            .clip(RoundedCornerShape(22.dp))
            .clickable(onClick = onClick),
    ) {
        CoverImage(
            coverProxyPath = track.coverProxyPath,
            fingerprintKey = track.uniqueKey,
            cornerRadius = 22.dp,
            modifier = Modifier.fillMaxSize(),
        )
        Box(
            modifier = Modifier
                .fillMaxSize()
                .background(Brush.verticalGradient(listOf(Color.Transparent, Color.Transparent, Color.Black.copy(0.65f), Color.Black.copy(0.92f)))),
        )
        Column(
            modifier = Modifier.fillMaxSize().padding(12.dp),
            verticalArrangement = Arrangement.SpaceBetween,
        ) {
            Text(
                text = if (track.bitrateKbps > 0) "${track.bitrateKbps}k" else "320k",
                color = Color.White.copy(alpha = 0.92f),
                fontSize = 10.sp,
                fontWeight = FontWeight.Bold,
                modifier = Modifier
                    .clip(CircleShape)
                    .background(Color(0x90101218))
                    .padding(horizontal = 8.dp, vertical = 3.dp),
            )
            Row(modifier = Modifier.fillMaxWidth(), verticalAlignment = Alignment.Bottom) {
                Column(modifier = Modifier.weight(1f)) {
                    Text(track.title, color = Color.White, fontSize = 14.sp, fontWeight = FontWeight.Bold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(track.artist, color = Color.White.copy(alpha = 0.76f), fontSize = 11.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
                Spacer(Modifier.width(6.dp))
                Box(
                    modifier = Modifier.size(28.dp).clip(CircleShape).background(HMColors.BrandGradient),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(Icons.Rounded.PlayArrow, contentDescription = null, tint = Color.White, modifier = Modifier.size(16.dp))
                }
            }
        }
    }
}
