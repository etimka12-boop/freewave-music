package com.freewave.music.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Computer
import androidx.compose.material.icons.rounded.PhoneAndroid
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.VolumeUp
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.freewave.music.playback.PlayerController
import kotlinx.coroutines.launch
import kotlin.math.roundToInt

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ConnectDeviceSheet(
    playerController: PlayerController,
    onDismiss: () -> Unit,
) {
    val scope = rememberCoroutineScope()
    val devices by playerController.availableDevices.collectAsState()
    val activeRemote by playerController.activeRemoteDevice.collectAsState()
    val remoteVolume by playerController.remoteVolume.collectAsState()
    val loading by playerController.isLoadingDevices.collectAsState()

    LaunchedEffect(Unit) {
        playerController.refreshConnectDevices()
    }

    ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
        containerColor = Color(0xFF131520),
        contentColor = Color.White,
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .navigationBarsPadding()
                .padding(horizontal = 20.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Row(modifier = Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text("Устройства", fontSize = 20.sp, fontWeight = FontWeight.Bold, color = Color.White, modifier = Modifier.weight(1f))
                if (loading) {
                    CircularProgressIndicator(color = HMColors.BrandMint, strokeWidth = 2.dp, modifier = Modifier.size(20.dp))
                } else {
                    IconButton(onClick = { scope.launch { playerController.refreshConnectDevices() } }) {
                        Icon(Icons.Rounded.Refresh, contentDescription = "Обновить", tint = HMColors.BrandCoral)
                    }
                }
            }

            // Local phone
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(16.dp))
                    .background(Color.White.copy(alpha = 0.06f))
                    .border(
                        1.dp,
                        if (activeRemote == null) HMColors.BrandMint.copy(alpha = 0.45f) else Color.White.copy(alpha = 0.12f),
                        RoundedCornerShape(16.dp),
                    )
                    .clickable {
                        scope.launch {
                            playerController.switchToLocalDevice()
                            onDismiss()
                        }
                    }
                    .padding(14.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(
                    Icons.Rounded.PhoneAndroid,
                    contentDescription = null,
                    tint = if (activeRemote == null) HMColors.BrandMint else Color.White,
                    modifier = Modifier.size(24.dp),
                )
                Spacer(Modifier.width(12.dp))
                Column(modifier = Modifier.weight(1f)) {
                    Text("Этот телефон", fontSize = 15.sp, fontWeight = FontWeight.Bold, color = Color.White)
                    Text(
                        if (activeRemote == null) "Активное устройство" else "Вернуть звук на телефон",
                        fontSize = 12.sp,
                        color = if (activeRemote == null) HMColors.BrandMint else HMColors.TextSecondary,
                    )
                }
                if (activeRemote == null) {
                    Icon(Icons.Rounded.CheckCircle, contentDescription = null, tint = HMColors.BrandMint, modifier = Modifier.size(22.dp))
                }
            }

            Text("Компьютеры в сети", fontSize = 14.sp, fontWeight = FontWeight.SemiBold, color = HMColors.TextSecondary)

            if (devices.isEmpty()) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(16.dp))
                        .background(Color.White.copy(alpha = 0.05f))
                        .padding(18.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    Icon(Icons.Rounded.Computer, contentDescription = null, tint = Color.White.copy(alpha = 0.45f), modifier = Modifier.size(28.dp))
                    Text("Компьютер не в сети", fontSize = 14.sp, fontWeight = FontWeight.SemiBold, color = Color.White)
                    Text(
                        "Запусти FreeWave на ПК, чтобы передавать музыку прямо с телефона.",
                        fontSize = 12.sp,
                        color = HMColors.TextSecondary,
                    )
                }
            } else {
                devices.forEach { dev ->
                    val isSelected = activeRemote?.deviceId == dev.deviceId
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(16.dp))
                            .background(if (isSelected) HMColors.BrandMint.copy(alpha = 0.12f) else Color.White.copy(alpha = 0.06f))
                            .border(
                                1.dp,
                                if (isSelected) HMColors.BrandMint.copy(alpha = 0.55f) else Color.White.copy(alpha = 0.12f),
                                RoundedCornerShape(16.dp),
                            )
                            .clickable {
                                scope.launch {
                                    if (!isSelected) playerController.switchToRemoteDevice(dev)
                                    onDismiss()
                                }
                            }
                            .padding(14.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Box {
                            Icon(
                                Icons.Rounded.Computer,
                                contentDescription = null,
                                tint = if (isSelected) HMColors.BrandMint else Color.White,
                                modifier = Modifier.size(24.dp),
                            )
                            Box(
                                modifier = Modifier
                                    .size(8.dp)
                                    .align(Alignment.BottomEnd)
                                    .clip(CircleShape)
                                    .background(HMColors.BrandMint),
                            )
                        }
                        Spacer(Modifier.width(12.dp))
                        Column(modifier = Modifier.weight(1f)) {
                            Text(dev.name, fontSize = 15.sp, fontWeight = FontWeight.Bold, color = Color.White, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            val sub = dev.state.track?.takeIf { it.title.isNotBlank() }?.let {
                                "${if (dev.state.isPlaying) "Играет" else "Пауза"}: ${it.artist} — ${it.title}"
                            } ?: if (isSelected) "Подключено • готов играть" else "В сети • нажми, чтобы передать звук"
                            Text(
                                sub,
                                fontSize = 12.sp,
                                color = if (isSelected) HMColors.BrandMint else HMColors.TextSecondary,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                        }
                        if (isSelected) {
                            Icon(Icons.Rounded.CheckCircle, contentDescription = null, tint = HMColors.BrandMint, modifier = Modifier.size(22.dp))
                        }
                    }
                }
            }

            activeRemote?.let { remote ->
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(16.dp))
                        .background(Color.White.copy(alpha = 0.06f))
                        .padding(14.dp),
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Rounded.VolumeUp, contentDescription = null, tint = HMColors.BrandMint, modifier = Modifier.size(18.dp))
                        Spacer(Modifier.width(8.dp))
                        Text("Громкость на ${remote.name}", fontSize = 13.sp, fontWeight = FontWeight.SemiBold, color = Color.White, modifier = Modifier.weight(1f))
                        Text("${(remoteVolume * 100).roundToInt()}%", fontSize = 12.sp, fontWeight = FontWeight.Bold, color = HMColors.BrandMint)
                    }
                    Slider(
                        value = remoteVolume.toFloat(),
                        onValueChange = { playerController.setRemoteVolume(it.toDouble()) },
                        valueRange = 0f..1f,
                        colors = SliderDefaults.colors(
                            thumbColor = HMColors.BrandMint,
                            activeTrackColor = HMColors.BrandMint,
                            inactiveTrackColor = Color.White.copy(alpha = 0.18f),
                        ),
                    )
                }
            }

            Spacer(Modifier.height(10.dp))
        }
    }
}
