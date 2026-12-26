package com.freewave.music.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.freewave.music.playback.EqualizerCatalog
import com.freewave.music.playback.EqualizerEngine
import java.util.Locale
import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.ln

@Composable
fun EqualizerSheet(
    equalizer: EqualizerEngine,
    onClose: () -> Unit,
) {
    val eq by equalizer.state.collectAsState()

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(HMColors.BgBase)
            .statusBarsPadding()
            .navigationBarsPadding()
            .padding(horizontal = 18.dp, vertical = 14.dp),
    ) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            // Header
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text("Эквалайзер", color = Color.White, fontSize = 24.sp, fontWeight = FontWeight.Bold)
                    Text(
                        text = if (eq.enabled) "Пресет: ${EqualizerCatalog.presetLabel(eq.presetId)}" else "Выключен",
                        color = if (eq.enabled) HMColors.BrandMint else HMColors.TextSecondary,
                        fontSize = 13.sp,
                    )
                }
                IconButton(
                    onClick = { equalizer.reset() },
                    modifier = Modifier.size(38.dp).clip(CircleShape).background(HMColors.GlassFill),
                ) {
                    Icon(Icons.Rounded.Refresh, contentDescription = "Сброс", tint = Color.White, modifier = Modifier.size(19.dp))
                }
                Spacer(Modifier.width(8.dp))
                IconButton(
                    onClick = onClose,
                    modifier = Modifier.size(38.dp).clip(CircleShape).background(HMColors.GlassFill),
                ) {
                    Icon(Icons.Rounded.Close, contentDescription = "Закрыть", tint = Color.White)
                }
            }

            // Master switch card
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .liquidGlass(18.dp)
                    .padding(horizontal = 16.dp, vertical = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Column {
                    Text("Активный эквалайзер", color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                    Text("5-полосный фильтр + мягкий лимитер", color = HMColors.TextSecondary, fontSize = 12.sp)
                }
                Switch(
                    checked = eq.enabled,
                    onCheckedChange = { equalizer.setEnabled(it) },
                    colors = SwitchDefaults.colors(
                        checkedThumbColor = Color.Black,
                        checkedTrackColor = HMColors.BrandMint,
                        uncheckedThumbColor = Color.White,
                        uncheckedTrackColor = Color.White.copy(alpha = 0.16f),
                    ),
                )
            }

            // Live Frequency Response Curve
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(106.dp)
                    .liquidGlass(20.dp)
                    .padding(horizontal = 12.dp, vertical = 10.dp),
            ) {
                val displayBands = if (eq.enabled) eq.bands else List(EqualizerCatalog.BAND_COUNT) { 0f }
                Canvas(modifier = Modifier.fillMaxSize()) {
                    val midY = size.height / 2f
                    // Zero dB line
                    drawLine(
                        color = Color.White.copy(alpha = 0.16f),
                        start = Offset(0f, midY),
                        end = Offset(size.width, midY),
                        strokeWidth = 1.5f,
                    )

                    val fMin = ln(32.0)
                    val fMax = ln(18000.0)
                    val samples = 64
                    val path = Path()
                    for (s in 0 until samples) {
                        val t = s.toDouble() / (samples - 1)
                        val freq = exp(fMin + t * (fMax - fMin))
                        val db = equalizer.frequencyResponseDb(displayBands, freq)
                        val x = (t * size.width).toFloat()
                        val norm = (db / EqualizerCatalog.MAX_DB).coerceIn(-1f, 1f)
                        val y = midY - norm * (size.height * 0.42f)
                        if (s == 0) path.moveTo(x, y) else path.lineTo(x, y)
                    }
                    val curveColor = if (eq.enabled) HMColors.BrandMint else Color.White.copy(alpha = 0.35f)
                    drawPath(
                        path = path,
                        color = curveColor,
                        style = Stroke(width = 5f, cap = StrokeCap.Round),
                    )

                    for (i in 0 until EqualizerCatalog.BAND_COUNT) {
                        val freq = EqualizerCatalog.FREQS[i]
                        val t = ((ln(freq) - fMin) / (fMax - fMin)).coerceIn(0.0, 1.0)
                        val db = equalizer.frequencyResponseDb(displayBands, freq)
                        val x = (t * size.width).toFloat()
                        val y = midY - (db / EqualizerCatalog.MAX_DB).coerceIn(-1f, 1f) * (size.height * 0.42f)
                        drawCircle(
                            color = if (eq.enabled && abs(eq.bands[i]) > 0.05f) HMColors.BrandCoral else curveColor,
                            radius = 8f,
                            center = Offset(x, y),
                        )
                    }
                }
            }

            // Preset chips
            LazyRow(
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                contentPadding = PaddingValues(horizontal = 2.dp),
            ) {
                items(EqualizerCatalog.PRESETS) { preset ->
                    val selected = eq.enabled && eq.presetId == preset.id
                    Box(
                        modifier = Modifier
                            .clip(RoundedCornerShape(12.dp))
                            .background(if (selected) HMColors.BrandCoral else Color.White.copy(alpha = 0.08f))
                            .border(
                                width = 1.dp,
                                color = if (selected) HMColors.BrandCoral else Color.White.copy(alpha = 0.12f),
                                shape = RoundedCornerShape(12.dp),
                            )
                            .clickable { equalizer.applyPreset(preset.id) }
                            .padding(horizontal = 14.dp, vertical = 9.dp),
                    ) {
                        Text(
                            text = preset.label,
                            color = Color.White,
                            fontSize = 13.sp,
                            fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium,
                        )
                    }
                }
            }

            // 5 Band Sliders
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .liquidGlass(20.dp)
                    .padding(horizontal = 14.dp, vertical = 12.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                for (i in 0 until EqualizerCatalog.BAND_COUNT) {
                    val gain = eq.bands.getOrElse(i) { 0f }
                    val sign = if (gain > 0.05f) "+" else ""
                    val dbText = String.format(Locale.US, "%s%.1f", sign, gain)
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(
                            text = EqualizerCatalog.LABELS[i],
                            color = Color.White,
                            fontSize = 13.sp,
                            fontWeight = FontWeight.SemiBold,
                            modifier = Modifier.width(60.dp),
                        )
                        Slider(
                            value = gain,
                            onValueChange = { equalizer.setBand(i, it) },
                            valueRange = EqualizerCatalog.MIN_DB..EqualizerCatalog.MAX_DB,
                            modifier = Modifier.weight(1f),
                            colors = SliderDefaults.colors(
                                thumbColor = if (eq.enabled) HMColors.BrandMint else Color.White.copy(alpha = 0.6f),
                                activeTrackColor = if (eq.enabled) HMColors.BrandCoral else Color.White.copy(alpha = 0.35f),
                                inactiveTrackColor = Color.White.copy(alpha = 0.14f),
                            ),
                        )
                        Text(
                            text = "$dbText дБ",
                            color = if (eq.enabled && abs(gain) > 0.05f) HMColors.BrandMint else HMColors.TextSecondary,
                            fontSize = 12.sp,
                            fontFamily = FontFamily.Monospace,
                            fontWeight = FontWeight.SemiBold,
                            textAlign = TextAlign.End,
                            modifier = Modifier.width(62.dp),
                        )
                    }
                }
            }

            Text(
                text = "Автоматический запас по громкости и мягкий лимитер защищают от хрипов при усилении басов.",
                color = HMColors.TextSecondary,
                fontSize = 12.sp,
                modifier = Modifier.padding(horizontal = 4.dp),
            )
        }
    }
}
