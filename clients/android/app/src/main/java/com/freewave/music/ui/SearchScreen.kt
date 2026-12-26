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
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.GraphicEq
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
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
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.freewave.music.data.ApiClient
import com.freewave.music.data.ArtistItem
import com.freewave.music.data.OfflineManager
import com.freewave.music.data.SearchPayload
import com.freewave.music.data.Track
import com.freewave.music.playback.PlayerController
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

@Composable
fun SearchScreen(
    apiClient: ApiClient,
    offlineManager: OfflineManager,
    playerController: PlayerController,
    onOpenArtist: (ArtistItem) -> Unit,
) {
    val scope = rememberCoroutineScope()
    val downloadedTracks by offlineManager.downloadedTracks.collectAsState()
    val activeDownloads by offlineManager.activeDownloads.collectAsState()
    val currentTrack by playerController.currentTrack.collectAsState()
    val isPlaying by playerController.isPlaying.collectAsState()
    val likeMap by playerController.likeStateMap.collectAsState()

    val quickQueries = remember { listOf("NLE Choppa", "Kizaru", "Three 6 Mafia", "Polo G", "Miyagi") }
    var query by remember { mutableStateOf("") }
    var result by remember { mutableStateOf<SearchPayload?>(null) }
    var isSearching by remember { mutableStateOf(false) }

    suspend fun runSearch(q: String) {
        val clean = q.trim()
        if (clean.isEmpty()) return
        isSearching = true
        runCatching { apiClient.search(clean) }.getOrNull()?.let { res ->
            result = res
            playerController.syncLikedState(res.tracks)
        }
        isSearching = false
    }

    LaunchedEffect(query) {
        val trimmed = query.trim()
        if (trimmed.isEmpty()) return@LaunchedEffect
        delay(350)
        runSearch(trimmed)
    }

    LazyColumn(
        modifier = Modifier.fillMaxSize().statusBarsPadding(),
        contentPadding = PaddingValues(start = 18.dp, end = 18.dp, top = 10.dp, bottom = 175.dp),
        verticalArrangement = Arrangement.spacedBy(18.dp),
    ) {
        item {
            Text("Поиск", color = Color.White, fontSize = 27.sp, fontWeight = FontWeight.Bold)
        }
        item {
            OutlinedTextField(
                value = query,
                onValueChange = {
                    query = it
                    if (it.isBlank()) result = null
                },
                leadingIcon = { Icon(Icons.Rounded.Search, contentDescription = null, tint = HMColors.TextSecondary) },
                trailingIcon = {
                    if (query.isNotEmpty()) {
                        IconButton(onClick = { query = ""; result = null }) {
                            Icon(Icons.Rounded.Close, contentDescription = null, tint = Color.White.copy(alpha = 0.6f))
                        }
                    }
                },
                placeholder = { Text("Артист, трек или строчка...", color = HMColors.TextSecondary) },
                singleLine = true,
                textStyle = TextStyle(color = Color.White, fontSize = 15.sp),
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                keyboardActions = KeyboardActions(onSearch = { scope.launch { runSearch(query) } }),
                colors = OutlinedTextFieldDefaults.colors(
                    focusedBorderColor = HMColors.BrandCoral,
                    unfocusedBorderColor = HMColors.GlassStroke,
                    focusedContainerColor = HMColors.GlassFill,
                    unfocusedContainerColor = HMColors.GlassFill,
                ),
                shape = RoundedCornerShape(14.dp),
                modifier = Modifier.fillMaxWidth(),
            )
        }
        item {
            Row(
                modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                quickQueries.forEach { tag ->
                    Text(
                        text = tag,
                        color = Color.White.copy(alpha = 0.9f),
                        fontSize = 13.sp,
                        fontWeight = FontWeight.SemiBold,
                        modifier = Modifier
                            .liquidGlass(16.dp)
                            .clickable {
                                query = tag
                                scope.launch { runSearch(tag) }
                            }
                            .padding(horizontal = 12.dp, vertical = 7.dp),
                    )
                }
            }
        }
        if (isSearching) {
            item {
                Box(modifier = Modifier.fillMaxWidth().padding(28.dp), contentAlignment = Alignment.Center) {
                    CircularProgressIndicator(color = Color.White)
                }
            }
        } else if (result != null) {
            val res = result!!
            if (res.artists.isNotEmpty()) {
                item {
                    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        Text("Исполнители", color = Color.White, fontSize = 18.sp, fontWeight = FontWeight.Bold)
                        LazyRow(horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                            items(res.artists, key = { it.artistId.ifBlank { it.name } }) { art ->
                                Column(
                                    modifier = Modifier.width(88.dp).clickable { onOpenArtist(art) },
                                    horizontalAlignment = Alignment.CenterHorizontally,
                                    verticalArrangement = Arrangement.spacedBy(8.dp),
                                ) {
                                    CoverImage(coverProxyPath = art.pictureProxyPath, isCircle = true, modifier = Modifier.size(84.dp))
                                    Text(art.name, color = Color.White, fontSize = 13.sp, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                }
                            }
                        }
                    }
                }
            }
            if (res.tracks.isNotEmpty()) {
                item {
                    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        Text("Треки", color = Color.White, fontSize = 18.sp, fontWeight = FontWeight.Bold)
                        Column(modifier = Modifier.fillMaxWidth().liquidGlass(20.dp).padding(12.dp)) {
                            res.tracks.forEach { tr ->
                                TrackRow(
                                    track = tr,
                                    isCurrent = currentTrack?.uniqueKey == tr.uniqueKey,
                                    isPlaying = isPlaying,
                                    isLiked = likeMap[tr.uniqueKey] ?: tr.liked,
                                    isDownloaded = downloadedTracks.any { it.uniqueKey == tr.uniqueKey },
                                    isDownloading = activeDownloads.contains(tr.uniqueKey),
                                    onTap = { playerController.play(tr, inList = res.tracks) },
                                    onToggleLike = { playerController.toggleLike(tr) },
                                    onDownload = { scope.launch { offlineManager.download(tr) } },
                                )
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
fun ArtistDetailScreen(
    artist: ArtistItem,
    apiClient: ApiClient,
    offlineManager: OfflineManager,
    playerController: PlayerController,
    onBack: () -> Unit,
) {
    val scope = rememberCoroutineScope()
    val downloadedTracks by offlineManager.downloadedTracks.collectAsState()
    val activeDownloads by offlineManager.activeDownloads.collectAsState()
    val currentTrack by playerController.currentTrack.collectAsState()
    val isPlaying by playerController.isPlaying.collectAsState()
    val likeMap by playerController.likeStateMap.collectAsState()

    var shownArtist by remember { mutableStateOf(artist) }
    var tracks by remember { mutableStateOf<List<Track>>(emptyList()) }
    var isLoading by remember { mutableStateOf(true) }
    var loadError by remember { mutableStateOf<String?>(null) }
    var reloadToken by remember { mutableIntStateOf(0) }

    LaunchedEffect(artist.artistId, artist.name, reloadToken) {
        isLoading = true
        loadError = null
        try {
            val res = apiClient.fetchArtistDetail(artist.artistId, artist.name)
            shownArtist = res.artist
            tracks = res.tracks
            playerController.syncLikedState(res.tracks)
        } catch (_: Exception) {
            if (tracks.isEmpty()) {
                loadError = "Не удалось загрузить карточку артиста"
            }
        }
        isLoading = false
    }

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
                CoverImage(
                    coverProxyPath = shownArtist.pictureProxyPath,
                    isCircle = true,
                    modifier = Modifier.size(164.dp).border(2.5.dp, HMColors.BrandGradient, CircleShape),
                )
                Text(shownArtist.name, color = Color.White, fontSize = 27.sp, fontWeight = FontWeight.Bold)
                if (shownArtist.nbFan > 0) {
                    Text("${shownArtist.nbFan} слушателей", color = HMColors.TextSecondary, fontSize = 13.sp)
                }
            }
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
                    Text("Топ треки", color = Color.White, fontWeight = FontWeight.Bold)
                }
                Button(
                    onClick = {
                        scope.launch {
                            playerController.startWave("seed", seedArtist = shownArtist.name, seedTitle = tracks.firstOrNull()?.title ?: "")
                        }
                    },
                    colors = ButtonDefaults.buttonColors(containerColor = HMColors.GlassFill),
                    shape = RoundedCornerShape(14.dp),
                    modifier = Modifier.weight(1f).height(46.dp).border(0.8.dp, HMColors.GlassStroke, RoundedCornerShape(14.dp)),
                ) {
                    Icon(Icons.Rounded.GraphicEq, contentDescription = null, tint = HMColors.BrandMint)
                    Spacer(Modifier.width(6.dp))
                    Text("Волна", color = Color.White, fontWeight = FontWeight.Bold)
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
                    modifier = Modifier.fillMaxWidth().liquidGlass(20.dp).padding(22.dp),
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
                Box(modifier = Modifier.fillMaxWidth().liquidGlass(20.dp).padding(22.dp), contentAlignment = Alignment.Center) {
                    Text("Треки артиста не найдены", color = HMColors.TextSecondary, fontSize = 14.sp)
                }
            } else {
                Column(modifier = Modifier.fillMaxWidth().liquidGlass(20.dp).padding(12.dp)) {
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
                        )
                    }
                }
            }
        }
    }
}
