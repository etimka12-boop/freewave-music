package com.freewave.music.ui

import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.GraphicEq
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import kotlin.math.abs
import kotlin.math.sin

object HMColors {
    val BgBase = Color(0xFF0A0B10)
    val BgElevated = Color(0xFF15161E)
    val BrandCoral = Color(0xFFFF6B36)
    val BrandViolet = Color(0xFF9459FF)
    val BrandMint = Color(0xFF3DF0C2)
    val HeartRed = Color(0xFFFF3D6B)
    val GlassFill = Color(0x18FFFFFF)
    val GlassStroke = Color(0x26FFFFFF)
    val TextSecondary = Color(0xA8FFFFFF)

    val BrandGradient = Brush.linearGradient(listOf(BrandCoral, BrandViolet))
}

fun waveAccentColor(accent: String): Color = when (accent) {
    "crimson" -> HMColors.BrandCoral
    "orange" -> Color(0xFFFF9429)
    "teal" -> HMColors.BrandMint
    "indigo" -> Color(0xFF7361FF)
    "violet" -> HMColors.BrandViolet
    else -> HMColors.BrandCoral
}

fun waveSecondaryColor(accent: String): Color = when (accent) {
    "crimson" -> HMColors.BrandViolet
    "orange" -> Color(0xFFF53870)
    "teal" -> Color(0xFF2E8AFA)
    "indigo" -> Color(0xFF2E38B8)
    "violet" -> HMColors.BrandCoral
    else -> HMColors.BrandViolet
}

@Composable
fun FreeWaveTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = darkColorScheme(
            primary = HMColors.BrandCoral,
            secondary = HMColors.BrandViolet,
            tertiary = HMColors.BrandMint,
            background = HMColors.BgBase,
            surface = HMColors.BgElevated,
            onBackground = Color.White,
            onSurface = Color.White,
        ),
        content = content,
    )
}

@Composable
fun AuroraMeshBackground(
    primary: Color = HMColors.BrandCoral,
    secondary: Color = HMColors.BrandViolet,
    intensity: Float = 0.36f,
    modifier: Modifier = Modifier,
) {
    val animPrim by animateColorAsState(primary, animationSpec = tween(550), label = "auroraP")
    val animSec by animateColorAsState(secondary, animationSpec = tween(550), label = "auroraS")

    Box(
        modifier = modifier
            .fillMaxSize()
            .background(HMColors.BgBase)
    ) {
        Canvas(modifier = Modifier.fillMaxSize()) {
            val w = size.width
            val h = size.height
            drawCircle(
                brush = Brush.radialGradient(
                    colors = listOf(animPrim.copy(alpha = intensity), Color.Transparent),
                    center = Offset(w * 0.22f, h * 0.14f),
                    radius = w * 0.85f,
                ),
                radius = w * 0.85f,
                center = Offset(w * 0.22f, h * 0.14f),
            )
            drawCircle(
                brush = Brush.radialGradient(
                    colors = listOf(animSec.copy(alpha = intensity * 0.85f), Color.Transparent),
                    center = Offset(w * 0.85f, h * 0.56f),
                    radius = w * 0.78f,
                ),
                radius = w * 0.78f,
                center = Offset(w * 0.85f, h * 0.56f),
            )
            drawCircle(
                brush = Brush.radialGradient(
                    colors = listOf(HMColors.BrandMint.copy(alpha = intensity * 0.35f), Color.Transparent),
                    center = Offset(w * 0.35f, h * 0.88f),
                    radius = w * 0.65f,
                ),
                radius = w * 0.65f,
                center = Offset(w * 0.35f, h * 0.88f),
            )
        }
    }
}

fun Modifier.liquidGlass(cornerRadius: Dp = 20.dp): Modifier =
    this
        .clip(RoundedCornerShape(cornerRadius))
        .background(HMColors.GlassFill)
        .border(0.8.dp, HMColors.GlassStroke, RoundedCornerShape(cornerRadius))

/** 120 Hz choreographer-synced continuous rotation preserving angle across pause/resume. */
@Composable
fun rememberSpinAngle120Hz(isSpinning: Boolean, degreesPerSecond: Float = 32f): Float {
    var angle by remember { mutableFloatStateOf(0f) }
    LaunchedEffect(isSpinning, degreesPerSecond) {
        if (!isSpinning) return@LaunchedEffect
        var lastNanos = 0L
        while (true) {
            withFrameNanos { now ->
                if (lastNanos != 0L) {
                    val dt = (now - lastNanos) / 1_000_000_000f
                    angle = (angle + dt * degreesPerSecond) % 360f
                }
                lastNanos = now
            }
        }
    }
    return angle
}

@Composable
fun WaveVinylOrb(
    coverPath: String,
    fingerprintKey: String,
    accent: Color,
    secondary: Color,
    isPlaying: Boolean,
    isLoading: Boolean = false,
    sizeDp: Dp = 162.dp,
    modifier: Modifier = Modifier,
) {
    val angle = rememberSpinAngle120Hz(isSpinning = isPlaying, degreesPerSecond = 30f)

    Box(modifier = modifier.size(sizeDp + 24.dp), contentAlignment = Alignment.Center) {
        Canvas(modifier = Modifier.fillMaxSize()) {
            drawCircle(
                brush = Brush.radialGradient(
                    colors = listOf(accent.copy(alpha = 0.40f), secondary.copy(alpha = 0.16f), Color.Transparent),
                ),
            )
        }

        Box(
            modifier = Modifier
                .size(sizeDp)
                .graphicsLayer { rotationZ = angle }
                .clip(CircleShape)
                .background(
                    Brush.radialGradient(
                        listOf(Color(0xFF21212B), Color(0xFF0A0A10), Color(0xFF1C1C26), Color(0xFF0A0A10)),
                    )
                )
                .border(2.dp, Brush.sweepGradient(listOf(accent, Color.White.copy(0.45f), secondary, accent)), CircleShape),
            contentAlignment = Alignment.Center,
        ) {
            Canvas(modifier = Modifier.fillMaxSize()) {
                listOf(0.62f, 0.72f, 0.82f, 0.91f).forEach { r ->
                    drawCircle(
                        color = Color.White.copy(alpha = 0.11f),
                        radius = (this.size.minDimension / 2f) * r,
                        style = Stroke(width = 1.5f),
                    )
                }
                drawArc(
                    color = Color.White.copy(alpha = 0.22f),
                    startAngle = 18f,
                    sweepAngle = 55f,
                    useCenter = false,
                    style = Stroke(width = 5f, cap = StrokeCap.Round),
                    topLeft = Offset(this.size.width * 0.08f, this.size.height * 0.08f),
                    size = Size(this.size.width * 0.84f, this.size.height * 0.84f),
                )
            }

            CoverImage(
                coverProxyPath = coverPath,
                fingerprintKey = fingerprintKey,
                isCircle = true,
                modifier = Modifier
                    .size(sizeDp * 0.57f)
                    .border(1.5.dp, Color.White.copy(alpha = 0.45f), CircleShape),
            )
        }

        Box(
            modifier = Modifier
                .size(46.dp)
                .clip(CircleShape)
                .background(accent.copy(alpha = 0.34f))
                .background(Color(0x700A0B10))
                .border(1.1.dp, Color.White.copy(alpha = 0.55f), CircleShape),
            contentAlignment = Alignment.Center,
        ) {
            if (isLoading) {
                CircularProgressIndicator(
                    color = Color.White,
                    strokeWidth = 2.2.dp,
                    modifier = Modifier.size(20.dp),
                )
            } else {
                Icon(
                    imageVector = if (isPlaying) Icons.Rounded.GraphicEq else Icons.Rounded.PlayArrow,
                    contentDescription = null,
                    tint = Color.White,
                    modifier = Modifier.size(22.dp),
                )
            }
        }
    }
}

@Composable
fun LiveWaveformBars120Hz(
    isPlaying: Boolean,
    tint: Color = HMColors.BrandCoral,
    barCount: Int = 26,
    modifier: Modifier = Modifier,
) {
    val base = remember {
        floatArrayOf(
            0.25f, 0.48f, 0.72f, 0.40f, 0.88f, 0.60f, 0.95f, 0.50f,
            0.78f, 0.35f, 0.90f, 0.62f, 0.84f, 0.44f, 0.70f, 0.92f,
            0.52f, 0.76f, 0.38f, 0.68f, 0.45f, 0.28f, 0.82f, 0.56f,
            0.74f, 0.34f,
        )
    }
    var frameNanos by remember { mutableLongStateOf(0L) }
    LaunchedEffect(isPlaying) {
        if (!isPlaying) return@LaunchedEffect
        while (true) {
            withFrameNanos { now -> frameNanos = now }
        }
    }
    val t = frameNanos / 1_000_000_000.0
    Canvas(
        modifier = modifier
            .height(30.dp)
            .width((barCount * 7.5).dp),
    ) {
        val barW = 3.5.dp.toPx()
        val gap = (size.width - barW * barCount) / maxOf(1, barCount - 1)
        for (i in 0 until barCount) {
            val b = base[i % base.size]
            val factor = if (isPlaying) {
                (0.28f + 0.72f * abs(sin(t * 4.2 + i * 0.48)).toFloat() * b)
            } else {
                0.22f + 0.20f * b
            }
            val barH = maxOf(5.dp.toPx(), size.height * factor)
            val x = i * (barW + gap)
            val y = (size.height - barH) / 2f
            drawRoundRect(
                color = tint.copy(alpha = if (isPlaying) 0.92f else 0.38f),
                topLeft = Offset(x, y),
                size = Size(barW, barH),
                cornerRadius = CornerRadius(barW / 2f, barW / 2f),
            )
        }
    }
}
