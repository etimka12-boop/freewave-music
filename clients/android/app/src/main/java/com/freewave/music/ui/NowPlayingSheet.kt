package com.freewave.music.ui

import androidx.compose.animation.core.animateDpAsState
import androidx.compose.animation.core.spring
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.FormatListBulleted
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowRight
import androidx.compose.material.icons.rounded.Album
import androidx.compose.material.icons.rounded.ArrowCircleDown
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Favorite
import androidx.compose.material.icons.rounded.FavoriteBorder
import androidx.compose.material.icons.rounded.GraphicEq
import androidx.compose.material.icons.rounded.Computer
import androidx.compose.material.icons.rounded.Devices
import androidx.compose.material.icons.rounded.KeyboardArrowDown
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.MusicNote
import androidx.compose.material.icons.rounded.Pause
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Share
import androidx.compose.material.icons.rounded.SkipNext
import androidx.compose.material.icons.rounded.SkipPrevious
import androidx.compose.material.icons.rounded.ThumbDown
import androidx.compose.material.icons.rounded.Tune
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableDoubleStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.freewave.music.data.ApiClient
import com.freewave.music.data.ArtistItem
import com.freewave.music.data.OfflineManager
import com.freewave.music.data.Track
import com.freewave.music.playback.PlayerController
import kotlinx.coroutines.launch
import java.util.Locale

private fun fmtSec(secs: Double): String {
    val t = maxOf(0, secs.toInt())
    return String.format(Locale.US, "%d:%02d", t / 60, t % 60)
}

@Composable
fun NowPlayingSheet(
    apiClient: ApiClient,
    offlineManager: OfflineManager,
    playerController: PlayerController,
    onOpenArtist: (ArtistItem) -> Unit,
    onOpenAlbum: (Track) -> Unit,
    onClose: () -> Unit,
) {
    val scope = rememberCoroutineScope()
    val track by playerController.currentTrack.collectAsState()
    val queue by playerController.queue.collectAsState()
    val isPlaying by playerController.isPlaying.collectAsState()
    val isBuffering by playerController.isBuffering.collectAsState()
    val currentTime by playerController.currentTimeSec.collectAsState()
    val duration by playerController.durationSec.collectAsState()
    val likeMap by playerController.likeStateMap.collectAsState()
    val downloadedTracks by offlineManager.downloadedTracks.collectAsState()
    val activeDownloads by offlineManager.activeDownloads.collectAsState()

    var showQueue by remember { mutableStateOf(false) }
    var showDevices by remember { mutableStateOf(false) }
    var showEqualizer by remember { mutableStateOf(false) }
    var showShare by remember { mutableStateOf(false) }
    val eqState by playerController.equalizer.state.collectAsState()
    val activeRemote by playerController.activeRemoteDevice.collectAsState()
    var isSeeking by remember { mutableStateOf(false) }
    var seekVal by remember { mutableDoubleStateOf(0.0) }
    var artistChoices by remember { mutableStateOf<List<String>?>(null) }

    val cur = track
    if (cur == null) {
        Box(modifier = Modifier.fillMaxSize()) {
            AuroraMeshBackground(intensity = 0.55f)
            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .statusBarsPadding()
                    .navigationBarsPadding()
                    .padding(horizontal = 22.dp, vertical = 10.dp),
            ) {
                IconButton(
                    onClick = onClose,
                    modifier = Modifier.size(40.dp).clip(CircleShape).background(HMColors.GlassFill),
                ) {
                    Icon(Icons.Rounded.KeyboardArrowDown, contentDescription = "Закрыть", tint = Color.White)
                }
                Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    Text("Ничего не играет", color = Color.White.copy(alpha = 0.7f), fontSize = 16.sp, fontWeight = FontWeight.SemiBold)
                }
            }
        }
        return
    }
    val isLiked = likeMap[cur.uniqueKey] ?: cur.liked
    val isSaved = downloadedTracks.any { it.uniqueKey == cur.uniqueKey }
    val isSaving = activeDownloads.contains(cur.uniqueKey)

    fun openArtistFor(tr: Track) {
        val parsed = tr.parsedArtists
        if (parsed.size > 1) {
            artistChoices = parsed
        } else {
            val name = parsed.firstOrNull() ?: tr.artist.trim()
            if (name.isNotEmpty()) {
                onOpenArtist(ArtistItem(artistId = "0", name = name))
            }
        }
    }

    Box(modifier = Modifier.fillMaxSize()) {
        AuroraMeshBackground(intensity = 0.55f)

        Column(
            modifier = Modifier
                .fillMaxSize()
                .statusBarsPadding()
                .navigationBarsPadding()
                .padding(horizontal = 22.dp, vertical = 10.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Row(modifier = Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                IconButton(
                    onClick = onClose,
                    modifier = Modifier.size(40.dp).clip(CircleShape).background(HMColors.GlassFill),
                ) {
                    Icon(Icons.Rounded.KeyboardArrowDown, contentDescription = "Закрыть", tint = Color.White)
                }

                Spacer(Modifier.weight(1f))

                if (activeRemote != null) {
                    Row(
                        modifier = Modifier
                            .clip(RoundedCornerShape(50.dp))
                            .background(HMColors.BrandMint.copy(alpha = 0.16f))
                            .border(1.dp, HMColors.BrandMint.copy(alpha = 0.45f), RoundedCornerShape(50.dp))
                            .clickable { showDevices = true }
                            .padding(horizontal = 12.dp, vertical = 6.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        Icon(Icons.Rounded.Computer, contentDescription = null, tint = HMColors.BrandMint, modifier = Modifier.size(14.dp))
                        Text(activeRemote!!.name, color = HMColors.BrandMint, fontSize = 11.sp, fontWeight = FontWeight.Bold)
                    }
                } else {
                    Text(
                        text = cur.qualityLabel,
                        color = Color.White.copy(alpha = 0.92f),
                        fontSize = 11.sp,
                        fontWeight = FontWeight.SemiBold,
                        modifier = Modifier.liquidGlass(50.dp).padding(horizontal = 12.dp, vertical = 6.dp),
                    )
                }

                Spacer(Modifier.weight(1f))

                IconButton(
                    onClick = { showShare = true },
                    modifier = Modifier.size(40.dp).clip(CircleShape).background(HMColors.GlassFill),
                ) {
                    Icon(
                        imageVector = Icons.Rounded.Share,
                        contentDescription = "Поделиться",
                        tint = Color.White,
                        modifier = Modifier.size(18.dp),
                    )
                }

                Spacer(Modifier.width(8.dp))

                IconButton(
                    onClick = { showEqualizer = true },
                    modifier = Modifier.size(40.dp).clip(CircleShape).background(HMColors.GlassFill),
                ) {
                    Icon(
                        imageVector = Icons.Rounded.Tune,
                        contentDescription = "Эквалайзер",
                        tint = if (eqState.enabled) HMColors.BrandMint else Color.White,
                        modifier = Modifier.size(19.dp),
                    )
                }

                Spacer(Modifier.width(8.dp))

                IconButton(
                    onClick = { showDevices = true },
                    modifier = Modifier.size(40.dp).clip(CircleShape).background(HMColors.GlassFill),
                ) {
                    Icon(
                        imageVector = if (activeRemote != null) Icons.Rounded.Computer else Icons.Rounded.Devices,
                        contentDescription = "Устройства",
                        tint = if (activeRemote != null) HMColors.BrandMint else Color.White,
                        modifier = Modifier.size(19.dp),
                    )
                }

                Spacer(Modifier.width(8.dp))

                IconButton(
                    onClick = { showQueue = !showQueue },
                    modifier = Modifier.size(40.dp).clip(CircleShape).background(HMColors.GlassFill),
                ) {
                    Icon(
                        imageVector = if (showQueue) Icons.Rounded.MusicNote else Icons.AutoMirrored.Rounded.FormatListBulleted,
                        contentDescription = "Очередь",
                        tint = Color.White,
                    )
                }
            }

            if (showQueue) {
                Spacer(Modifier.height(14.dp))
                Text("Очередь воспроизведения", color = Color.White, fontSize = 20.sp, fontWeight = FontWeight.Bold, modifier = Modifier.align(Alignment.Start))
                Spacer(Modifier.height(10.dp))
                LazyColumn(
                    modifier = Modifier.fillMaxWidth().weight(1f).liquidGlass(20.dp).padding(12.dp),
                ) {
                    items(queue.size) { idx ->
                        val item = queue[idx]
                        TrackRow(
                            track = item,
                            isCurrent = item.uniqueKey == cur.uniqueKey,
                            isPlaying = isPlaying,
                            isLiked = likeMap[item.uniqueKey] ?: item.liked,
                            isDownloaded = downloadedTracks.any { it.uniqueKey == item.uniqueKey },
                            isDownloading = activeDownloads.contains(item.uniqueKey),
                            onTap = { playerController.play(item, inList = queue, waveMode = playerController.activeWaveMode.value) },
                            onToggleLike = { playerController.toggleLike(item) },
                        )
                    }
                }
            } else {
                Spacer(Modifier.weight(1f))

                val spinAngle = rememberSpinAngle120Hz(isSpinning = isPlaying, degreesPerSecond = 51.4f)
                val vinylOffset by animateDpAsState(targetValue = if (isPlaying) 48.dp else 10.dp, animationSpec = spring(dampingRatio = 0.78f), label = "vinylOff")
                val coverOffset by animateDpAsState(targetValue = if (isPlaying) (-22).dp else 0.dp, animationSpec = spring(dampingRatio = 0.78f), label = "covOff")

                Box(modifier = Modifier.height(254.dp).fillMaxWidth(), contentAlignment = Alignment.Center) {
                    Box(
                        modifier = Modifier
                            .offset(x = vinylOffset)
                            .size(220.dp)
                            .graphicsLayer { rotationZ = spinAngle }
                            .clip(CircleShape)
                            .background(Brush.radialGradient(listOf(Color(0xFF23232B), Color(0xFF0B0B10), Color(0xFF1D1D25), Color(0xFF09090D))))
                            .border(1.dp, Color.White.copy(alpha = 0.18f), CircleShape),
                        contentAlignment = Alignment.Center,
                    ) {
                        Canvas(modifier = Modifier.fillMaxSize()) {
                            listOf(0.64f, 0.80f, 0.92f).forEach { r ->
                                drawCircle(Color.White.copy(alpha = 0.08f), radius = (this.size.minDimension / 2f) * r, style = Stroke(1.5f))
                            }
                        }
                        Box(
                            modifier = Modifier.size(72.dp).clip(CircleShape).background(HMColors.BrandGradient).border(1.dp, Color.White.copy(0.35f), CircleShape),
                            contentAlignment = Alignment.Center,
                        ) {
                            Box(modifier = Modifier.size(14.dp).clip(CircleShape).background(Color.Black.copy(alpha = 0.8f)))
                        }
                    }

                    CoverImage(
                        coverProxyPath = cur.coverProxyPath,
                        fingerprintKey = cur.uniqueKey,
                        cornerRadius = 26.dp,
                        modifier = Modifier.offset(x = coverOffset).size(240.dp),
                    )
                }

                Spacer(Modifier.height(14.dp))
                LiveWaveformBars120Hz(isPlaying = isPlaying, tint = HMColors.BrandCoral)
                Spacer(Modifier.weight(1f))

                Row(modifier = Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text(cur.title, color = Color.White, fontSize = 20.sp, fontWeight = FontWeight.Bold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Spacer(Modifier.height(3.dp))
                        Row(
                            modifier = Modifier.clickable { openArtistFor(cur) },
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(
                                text = cur.artist,
                                color = Color.White.copy(alpha = 0.78f),
                                fontSize = 15.sp,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                                modifier = Modifier.weight(1f, fill = false),
                            )
                            Icon(
                                imageVector = Icons.AutoMirrored.Rounded.KeyboardArrowRight,
                                contentDescription = null,
                                tint = Color.White.copy(alpha = 0.48f),
                                modifier = Modifier.size(16.dp),
                            )
                        }
                    }
                    IconButton(
                        onClick = {
                            scope.launch {
                                if (isSaved) {
                                    offlineManager.remove(cur.uniqueKey)
                                    playerController.showToast("Удалено из офлайна")
                                } else if (offlineManager.download(cur)) {
                                    playerController.showToast("✓ Скачано на устройство")
                                }
                            }
                        },
                    ) {
                        if (isSaving) CircularProgressIndicator(color = Color.White, strokeWidth = 2.dp, modifier = Modifier.size(20.dp))
                        else Icon(
                            imageVector = if (isSaved) Icons.Rounded.CheckCircle else Icons.Rounded.ArrowCircleDown,
                            contentDescription = "Скачать",
                            tint = if (isSaved) HMColors.BrandMint else Color.White.copy(alpha = 0.78f),
                            modifier = Modifier.size(24.dp),
                        )
                    }
                    IconButton(onClick = { playerController.toggleLike(cur) }) {
                        Icon(
                            imageVector = if (isLiked) Icons.Rounded.Favorite else Icons.Rounded.FavoriteBorder,
                            contentDescription = "Любимое",
                            tint = if (isLiked) HMColors.HeartRed else Color.White.copy(alpha = 0.85f),
                            modifier = Modifier.size(28.dp),
                        )
                    }
                }

                Spacer(Modifier.height(10.dp))

                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    Row(
                        modifier = Modifier
                            .weight(1f)
                            .liquidGlass(12.dp)
                            .clickable { openArtistFor(cur) }
                            .padding(horizontal = 12.dp, vertical = 9.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.Center,
                    ) {
                        Icon(Icons.Rounded.Mic, contentDescription = null, tint = HMColors.BrandCoral, modifier = Modifier.size(15.dp))
                        Spacer(Modifier.width(6.dp))
                        Text("К артисту", color = Color.White.copy(alpha = 0.92f), fontSize = 12.5.sp, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                    Row(
                        modifier = Modifier
                            .weight(1f)
                            .liquidGlass(12.dp)
                            .clickable { onOpenAlbum(cur) }
                            .padding(horizontal = 12.dp, vertical = 9.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.Center,
                    ) {
                        Icon(Icons.Rounded.Album, contentDescription = null, tint = HMColors.BrandMint, modifier = Modifier.size(15.dp))
                        Spacer(Modifier.width(6.dp))
                        Text(
                            text = cur.album.ifBlank { "К альбому" },
                            color = Color.White.copy(alpha = 0.92f),
                            fontSize = 12.5.sp,
                            fontWeight = FontWeight.SemiBold,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }

                Spacer(Modifier.height(8.dp))

                val sliderPos = if (isSeeking) seekVal else currentTime
                val maxDur = maxOf(1.0, duration)
                Slider(
                    value = sliderPos.coerceIn(0.0, maxDur).toFloat(),
                    onValueChange = { v ->
                        isSeeking = true
                        seekVal = v.toDouble()
                    },
                    onValueChangeFinished = {
                        playerController.seekTo(seekVal)
                        isSeeking = false
                    },
                    valueRange = 0f..maxDur.toFloat(),
                    colors = SliderDefaults.colors(
                        thumbColor = Color.White,
                        activeTrackColor = HMColors.BrandCoral,
                        inactiveTrackColor = Color.White.copy(alpha = 0.18f),
                    ),
                    modifier = Modifier.fillMaxWidth(),
                )

                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                    Text(fmtSec(sliderPos), color = Color.White.copy(alpha = 0.65f), fontSize = 11.sp, fontFamily = FontFamily.Monospace)
                    Text("-" + fmtSec(maxOf(0.0, maxDur - sliderPos)), color = Color.White.copy(alpha = 0.65f), fontSize = 11.sp, fontFamily = FontFamily.Monospace)
                }

                Spacer(Modifier.height(14.dp))

                Row(
                    modifier = Modifier.fillMaxWidth().padding(bottom = 14.dp),
                    horizontalArrangement = Arrangement.SpaceEvenly,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    IconButton(onClick = { playerController.dislikeAndSkip(cur) }) {
                        Icon(Icons.Rounded.ThumbDown, contentDescription = "Дизлайк", tint = Color.White.copy(alpha = 0.68f), modifier = Modifier.size(22.dp))
                    }
                    IconButton(onClick = { playerController.previousTrackAsync() }) {
                        Icon(Icons.Rounded.SkipPrevious, contentDescription = "Назад", tint = Color.White, modifier = Modifier.size(34.dp))
                    }
                    Box(
                        modifier = Modifier.size(72.dp).clip(CircleShape).background(HMColors.BrandGradient).clickable { playerController.togglePlayPause() },
                        contentAlignment = Alignment.Center,
                    ) {
                        if (isBuffering && !isPlaying) {
                            CircularProgressIndicator(color = Color.White, strokeWidth = 2.5.dp, modifier = Modifier.size(26.dp))
                        } else {
                            Icon(
                                imageVector = if (isPlaying) Icons.Rounded.Pause else Icons.Rounded.PlayArrow,
                                contentDescription = "Пауза",
                                tint = Color.White,
                                modifier = Modifier.size(34.dp),
                            )
                        }
                    }
                    IconButton(onClick = { playerController.nextTrackAsync() }) {
                        Icon(Icons.Rounded.SkipNext, contentDescription = "Вперёд", tint = Color.White, modifier = Modifier.size(34.dp))
                    }
                    IconButton(onClick = {
                        scope.launch {
                            val ok = playerController.startWave("seed", seedArtist = cur.artist, seedTitle = cur.title)
                            if (ok) playerController.showToast("🌊 Запустил волну по треку")
                        }
                    }) {
                        Icon(Icons.Rounded.GraphicEq, contentDescription = "Волна по треку", tint = HMColors.BrandMint, modifier = Modifier.size(24.dp))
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

    if (showEqualizer) {
        EqualizerSheet(
            equalizer = playerController.equalizer,
            onClose = { showEqualizer = false },
        )
    }

    if (showShare) {
        ShareDialog(
            target = AndroidShareTarget.TrackTarget(cur),
            apiClient = apiClient,
            playerController = playerController,
            onDismiss = { showShare = false },
        )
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
