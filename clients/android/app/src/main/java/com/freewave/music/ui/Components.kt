package com.freewave.music.ui

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.spring
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ArrowCircleDown
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Favorite
import androidx.compose.material.icons.rounded.FavoriteBorder
import androidx.compose.material.icons.rounded.GraphicEq
import androidx.compose.material.icons.rounded.Home
import androidx.compose.material.icons.rounded.LibraryMusic
import androidx.compose.material.icons.rounded.MusicNote
import androidx.compose.material.icons.rounded.Pause
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.QueueMusic
import androidx.compose.material.icons.rounded.Share
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.SkipNext
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import coil.compose.AsyncImage
import com.freewave.music.FreeWaveApp
import com.freewave.music.data.BatchDownloadState
import com.freewave.music.data.Track
import java.io.File

@Composable
fun CoverImage(
    coverProxyPath: String,
    fingerprintKey: String = "",
    cornerRadius: Dp = 12.dp,
    isCircle: Boolean = false,
    modifier: Modifier = Modifier,
) {
    val ctx = LocalContext.current
    val app = ctx.applicationContext as FreeWaveApp
    val offlineFile: File? = remember(fingerprintKey) {
        if (fingerprintKey.isNotBlank()) app.offlineManager.localCoverFile(fingerprintKey) else null
    }
    val model: Any? = remember(coverProxyPath, offlineFile) {
        offlineFile ?: app.apiClient.authenticatedUrl(coverProxyPath)
    }
    val shape = if (isCircle) CircleShape else RoundedCornerShape(cornerRadius)

    Box(
        modifier = modifier
            .clip(shape)
            .background(
                Brush.linearGradient(listOf(Color(0xFF282638), Color(0xFF161621)))
            )
            .border(0.8.dp, Color.White.copy(alpha = 0.14f), shape),
        contentAlignment = Alignment.Center,
    ) {
        Icon(
            imageVector = Icons.Rounded.MusicNote,
            contentDescription = null,
            tint = Color.White.copy(alpha = 0.30f),
            modifier = Modifier.size(20.dp),
        )
        if (model != null) {
            AsyncImage(
                model = model,
                contentDescription = null,
                contentScale = ContentScale.Crop,
                modifier = Modifier.fillMaxSize(),
            )
        }
    }
}

@Composable
fun PlaylistGridCover(
    covers: List<String>,
    source: String,
    cornerRadius: Dp = 18.dp,
    modifier: Modifier = Modifier,
) {
    val shape = RoundedCornerShape(cornerRadius)
    Box(
        modifier = modifier
            .clip(shape)
            .background(Brush.linearGradient(listOf(Color(0xFF2E2A45), Color(0xFF151520)))),
        contentAlignment = Alignment.Center,
    ) {
        when {
            source == "favorites" && covers.isEmpty() -> {
                Box(
                    modifier = Modifier.fillMaxSize().background(HMColors.BrandGradient),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(Icons.Rounded.Favorite, contentDescription = null, tint = Color.White, modifier = Modifier.size(34.dp))
                }
            }
            covers.size >= 4 -> {
                Column(modifier = Modifier.fillMaxSize(), verticalArrangement = Arrangement.spacedBy(1.5.dp)) {
                    Row(modifier = Modifier.weight(1f).fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(1.5.dp)) {
                        CoverImage(covers[0], cornerRadius = 0.dp, modifier = Modifier.weight(1f).fillMaxSize())
                        CoverImage(covers[1], cornerRadius = 0.dp, modifier = Modifier.weight(1f).fillMaxSize())
                    }
                    Row(modifier = Modifier.weight(1f).fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(1.5.dp)) {
                        CoverImage(covers[2], cornerRadius = 0.dp, modifier = Modifier.weight(1f).fillMaxSize())
                        CoverImage(covers[3], cornerRadius = 0.dp, modifier = Modifier.weight(1f).fillMaxSize())
                    }
                }
            }
            covers.isNotEmpty() -> {
                CoverImage(covers[0], cornerRadius = cornerRadius, modifier = Modifier.fillMaxSize())
            }
            else -> {
                Icon(Icons.Rounded.QueueMusic, contentDescription = null, tint = Color.White.copy(alpha = 0.5f), modifier = Modifier.size(28.dp))
            }
        }
    }
}

@Composable
fun TrackRow(
    track: Track,
    isCurrent: Boolean,
    isPlaying: Boolean,
    isLiked: Boolean,
    isDownloaded: Boolean,
    isDownloading: Boolean,
    dimmed: Boolean = false,
    onTap: () -> Unit,
    onToggleLike: () -> Unit,
    onDownload: (() -> Unit)? = null,
    onShare: (() -> Unit)? = null,
) {
    val heartScale by animateFloatAsState(
        targetValue = if (isLiked) 1.12f else 1.0f,
        animationSpec = spring(stiffness = Spring.StiffnessMediumLow, dampingRatio = Spring.DampingRatioMediumBouncy),
        label = "heartScale",
    )

    Row(
        modifier = Modifier
            .fillMaxWidth()
            .alpha(if (dimmed) 0.45f else 1f)
            .clip(RoundedCornerShape(12.dp))
            .clickable(onClick = onTap)
            .padding(vertical = 7.dp, horizontal = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(modifier = Modifier.size(50.dp), contentAlignment = Alignment.Center) {
            CoverImage(
                coverProxyPath = track.coverProxyPath,
                fingerprintKey = track.uniqueKey,
                cornerRadius = 10.dp,
                modifier = Modifier.fillMaxSize(),
            )
            if (isCurrent) {
                Box(
                    modifier = Modifier
                        .fillMaxSize()
                        .clip(RoundedCornerShape(10.dp))
                        .background(Color.Black.copy(alpha = 0.48f)),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(
                        imageVector = if (isPlaying) Icons.Rounded.GraphicEq else Icons.Rounded.Pause,
                        contentDescription = null,
                        tint = HMColors.BrandCoral,
                        modifier = Modifier.size(20.dp),
                    )
                }
            }
        }

        Spacer(Modifier.width(12.dp))

        Column(modifier = Modifier.weight(1f)) {
            Text(
                text = track.title,
                color = if (isCurrent) HMColors.BrandCoral else Color.White,
                fontSize = 15.sp,
                fontWeight = FontWeight.SemiBold,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            Spacer(Modifier.height(2.dp))
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                if (isDownloaded) {
                    Icon(
                        imageVector = Icons.Rounded.CheckCircle,
                        contentDescription = null,
                        tint = HMColors.BrandMint,
                        modifier = Modifier.size(13.dp),
                    )
                }
                Text(
                    text = track.artist,
                    color = HMColors.TextSecondary,
                    fontSize = 13.sp,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }

        if (isDownloading) {
            CircularProgressIndicator(
                color = Color.White,
                strokeWidth = 2.dp,
                modifier = Modifier.padding(horizontal = 8.dp).size(18.dp),
            )
        } else if (onDownload != null && !isDownloaded) {
            IconButton(onClick = onDownload, modifier = Modifier.size(34.dp)) {
                Icon(
                    imageVector = Icons.Rounded.ArrowCircleDown,
                    contentDescription = "Скачать",
                    tint = Color.White.copy(alpha = 0.55f),
                    modifier = Modifier.size(20.dp),
                )
            }
        }

        if (onShare != null) {
            IconButton(onClick = onShare, modifier = Modifier.size(34.dp)) {
                Icon(
                    imageVector = Icons.Rounded.Share,
                    contentDescription = "Поделиться",
                    tint = Color.White.copy(alpha = 0.55f),
                    modifier = Modifier.size(18.dp),
                )
            }
        }

        IconButton(onClick = onToggleLike, modifier = Modifier.size(36.dp)) {
            Icon(
                imageVector = if (isLiked) Icons.Rounded.Favorite else Icons.Rounded.FavoriteBorder,
                contentDescription = "Любимое",
                tint = if (isLiked) HMColors.HeartRed else Color.White.copy(alpha = 0.5f),
                modifier = Modifier.size(20.dp).scale(heartScale),
            )
        }
    }
}

@Composable
fun BatchDownloadBanner(
    batch: BatchDownloadState?,
    onCancel: () -> Unit,
) {
    AnimatedVisibility(visible = batch != null) {
        if (batch != null) {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .liquidGlass(18.dp)
                    .padding(14.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            text = "Скачивание: ${batch.title}",
                            color = Color.White,
                            fontSize = 14.sp,
                            fontWeight = FontWeight.Bold,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                        Text(
                            text = "${batch.completed} / ${batch.total} • ${batch.currentTrackName}",
                            color = HMColors.TextSecondary,
                            fontSize = 12.sp,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                    IconButton(onClick = onCancel, modifier = Modifier.size(32.dp)) {
                        Icon(Icons.Rounded.Close, contentDescription = "Отмена", tint = Color.White.copy(alpha = 0.7f))
                    }
                }
                LinearProgressIndicator(
                    progress = { (batch.completed.toFloat() / maxOf(1, batch.total).toFloat()).coerceIn(0f, 1f) },
                    color = HMColors.BrandMint,
                    trackColor = Color.White.copy(alpha = 0.12f),
                    modifier = Modifier.fillMaxWidth().height(4.dp).clip(CircleShape),
                )
            }
        }
    }
}

@Composable
fun MiniPlayerCapsule(
    track: Track,
    isPlaying: Boolean,
    isBuffering: Boolean = false,
    isLiked: Boolean,
    progress: Float,
    onTap: () -> Unit,
    onToggleLike: () -> Unit,
    onTogglePlay: () -> Unit,
    onNext: () -> Unit,
    remoteDeviceName: String? = null,
    modifier: Modifier = Modifier,
) {
    Column(
        modifier = modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(18.dp))
            .background(Color(0xE8161722))
            .border(0.8.dp, Color.White.copy(alpha = 0.18f), RoundedCornerShape(18.dp)),
    ) {
        Box(modifier = Modifier.fillMaxWidth().height(2.5.dp).background(Color.White.copy(alpha = 0.08f))) {
            Box(
                modifier = Modifier
                    .fillMaxWidth(progress.coerceIn(0f, 1f))
                    .height(2.5.dp)
                    .background(HMColors.BrandGradient),
            )
        }
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .clickable(onClick = onTap)
                .padding(horizontal = 12.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            CoverImage(
                coverProxyPath = track.coverProxyPath,
                fingerprintKey = track.uniqueKey,
                cornerRadius = 10.dp,
                modifier = Modifier.size(42.dp),
            )
            Spacer(Modifier.width(10.dp))
            Column(modifier = Modifier.weight(1f)) {
                Text(track.title, color = Color.White, fontSize = 14.sp, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(if (remoteDeviceName != null) "💻 $remoteDeviceName • ${track.artist}" else track.artist, color = if (remoteDeviceName != null) HMColors.BrandMint else HMColors.TextSecondary, fontSize = 12.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            IconButton(onClick = onToggleLike, modifier = Modifier.size(36.dp)) {
                Icon(
                    imageVector = if (isLiked) Icons.Rounded.Favorite else Icons.Rounded.FavoriteBorder,
                    contentDescription = null,
                    tint = if (isLiked) HMColors.HeartRed else Color.White.copy(alpha = 0.7f),
                    modifier = Modifier.size(20.dp),
                )
            }
            IconButton(onClick = onTogglePlay, modifier = Modifier.size(36.dp)) {
                if (isBuffering && !isPlaying) {
                    CircularProgressIndicator(
                        color = Color.White,
                        strokeWidth = 2.dp,
                        modifier = Modifier.size(18.dp),
                    )
                } else {
                    Icon(
                        imageVector = if (isPlaying) Icons.Rounded.Pause else Icons.Rounded.PlayArrow,
                        contentDescription = null,
                        tint = Color.White,
                        modifier = Modifier.size(24.dp),
                    )
                }
            }
            IconButton(onClick = onNext, modifier = Modifier.size(34.dp)) {
                Icon(Icons.Rounded.SkipNext, contentDescription = null, tint = Color.White.copy(alpha = 0.86f), modifier = Modifier.size(22.dp))
            }
        }
    }
}

private data class DockItem(val tag: Int, val title: String, val icon: ImageVector)

@Composable
fun FloatingGlassDock(
    selectedTab: Int,
    onSelect: (Int) -> Unit,
    modifier: Modifier = Modifier,
) {
    val items = remember {
        listOf(
            DockItem(0, "Главная", Icons.Rounded.Home),
            DockItem(1, "Медиатека", Icons.Rounded.LibraryMusic),
            DockItem(2, "Поиск", Icons.Rounded.Search),
        )
    }

    Row(
        modifier = modifier
            .fillMaxWidth()
            .clip(CircleShape)
            .background(Color(0xEB151620))
            .border(0.9.dp, Color.White.copy(alpha = 0.18f), CircleShape)
            .padding(5.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        items.forEach { item ->
            val selected = selectedTab == item.tag
            Row(
                modifier = Modifier
                    .then(if (selected) Modifier.weight(1f) else Modifier.width(56.dp))
                    .clip(CircleShape)
                    .then(if (selected) Modifier.background(HMColors.BrandGradient) else Modifier)
                    .clickable { onSelect(item.tag) }
                    .padding(vertical = 10.dp, horizontal = if (selected) 14.dp else 6.dp),
                horizontalArrangement = Arrangement.Center,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(
                    imageVector = item.icon,
                    contentDescription = item.title,
                    tint = if (selected) Color.White else Color.White.copy(alpha = 0.62f),
                    modifier = Modifier.size(18.dp),
                )
                if (selected) {
                    Spacer(Modifier.width(6.dp))
                    Text(
                        text = item.title,
                        color = Color.White,
                        fontSize = 13.sp,
                        fontWeight = FontWeight.Bold,
                        maxLines = 1,
                    )
                }
            }
        }
    }
}

@Composable
fun ToastBanner(message: String, modifier: Modifier = Modifier) {
    Box(
        modifier = modifier
            .clip(CircleShape)
            .background(Color(0xEC181924))
            .border(0.9.dp, Color.White.copy(alpha = 0.22f), CircleShape)
            .padding(horizontal = 16.dp, vertical = 9.dp),
    ) {
        Text(message, color = Color.White, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
    }
}
