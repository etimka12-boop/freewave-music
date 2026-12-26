package com.freewave.music.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Person
import androidx.compose.material.icons.rounded.Tune
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.freewave.music.data.ApiClient
import com.freewave.music.data.OfflineManager
import com.freewave.music.playback.EqualizerCatalog
import com.freewave.music.playback.PlayerController
import kotlinx.coroutines.launch

@Composable
fun SettingsSheet(
    apiClient: ApiClient,
    offlineManager: OfflineManager,
    playerController: PlayerController,
    onClose: () -> Unit,
) {
    val scope = rememberCoroutineScope()
    val userName by apiClient.userName.collectAsState()
    val userHandle by apiClient.userHandle.collectAsState()
    val crossfade by playerController.crossfadeSeconds.collectAsState()
    val downloaded by offlineManager.downloadedTracks.collectAsState()
    val totalBytes by offlineManager.totalBytes.collectAsState()
    val eqState by playerController.equalizer.state.collectAsState()

    var showLogoutConfirm by remember { mutableStateOf(false) }
    var showEqualizer by remember { mutableStateOf(false) }

    Box(modifier = Modifier.fillMaxSize().background(HMColors.BgBase).statusBarsPadding().padding(18.dp)) {
        Column(
            modifier = Modifier.fillMaxSize().verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(18.dp),
        ) {
            Row(modifier = Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text("Профиль", color = Color.White, fontSize = 24.sp, fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
                IconButton(onClick = onClose, modifier = Modifier.size(38.dp).clip(CircleShape).background(HMColors.GlassFill)) {
                    Icon(Icons.Rounded.Close, contentDescription = "Закрыть", tint = Color.White)
                }
            }

            Column(modifier = Modifier.fillMaxWidth().liquidGlass(20.dp).padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    Box(modifier = Modifier.size(48.dp).clip(CircleShape).background(HMColors.BrandGradient), contentAlignment = Alignment.Center) {
                        Icon(Icons.Rounded.Person, contentDescription = null, tint = Color.White)
                    }
                    Column {
                        Text(userName.ifBlank { "Слушатель" }, color = Color.White, fontSize = 16.sp, fontWeight = FontWeight.Bold)
                        if (userHandle.isNotBlank()) Text(userHandle, color = HMColors.TextSecondary, fontSize = 13.sp)
                    }
                }
                Button(
                    onClick = { showLogoutConfirm = true },
                    colors = ButtonDefaults.buttonColors(containerColor = Color(0x30FF4D4D)),
                    shape = RoundedCornerShape(12.dp),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Text("Выйти из аккаунта", color = Color(0xFFFF6B6B), fontWeight = FontWeight.Bold)
                }
            }

            Column(modifier = Modifier.fillMaxWidth().liquidGlass(20.dp).padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text("Плавный переход (Crossfade)", color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.Bold)
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    listOf(0.0 to "Выкл", 2.0 to "2 сек", 4.0 to "4 сек", 6.0 to "6 сек").forEach { (sec, label) ->
                        val sel = kotlin.math.abs(crossfade - sec) < 0.1
                        Box(
                            modifier = Modifier
                                .weight(1f)
                                .clip(RoundedCornerShape(10.dp))
                                .background(if (sel) HMColors.BrandCoral else Color.White.copy(alpha = 0.08f))
                                .clickable { playerController.setCrossfadeSeconds(sec) }
                                .padding(vertical = 10.dp),
                            contentAlignment = Alignment.Center,
                        ) {
                            Text(label, color = Color.White, fontSize = 12.sp, fontWeight = FontWeight.Bold)
                        }
                    }
                }
            }

            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .liquidGlass(20.dp)
                    .clickable { showEqualizer = true }
                    .padding(16.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Box(
                    modifier = Modifier.size(40.dp).clip(CircleShape).background(if (eqState.enabled) HMColors.BrandMint.copy(alpha = 0.18f) else Color.White.copy(alpha = 0.08f)),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(
                        Icons.Rounded.Tune,
                        contentDescription = null,
                        tint = if (eqState.enabled) HMColors.BrandMint else Color.White,
                        modifier = Modifier.size(20.dp),
                    )
                }
                Column(modifier = Modifier.weight(1f)) {
                    Text("Эквалайзер", color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.Bold)
                    Text(
                        text = if (eqState.enabled) "Вкл • ${EqualizerCatalog.presetLabel(eqState.presetId)}" else "Выключен • 5 полос + пресеты",
                        color = if (eqState.enabled) HMColors.BrandMint else HMColors.TextSecondary,
                        fontSize = 12.5.sp,
                    )
                }
                Box(
                    modifier = Modifier
                        .clip(RoundedCornerShape(10.dp))
                        .background(Color.White.copy(alpha = 0.09f))
                        .padding(horizontal = 12.dp, vertical = 7.dp),
                ) {
                    Text("Открыть", color = Color.White, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
                }
            }

            Column(modifier = Modifier.fillMaxWidth().liquidGlass(20.dp).padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text("Офлайн-музыка", color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.Bold)
                Text(
                    "Загрузки всегда сохраняются в максимальном качестве без пережатия (320k MP3 / 256k AAC).",
                    color = HMColors.BrandMint,
                    fontSize = 12.sp,
                )
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                    Text("Скачано треков", color = HMColors.TextSecondary, fontSize = 14.sp)
                    Text("${downloaded.size}", color = Color.White, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
                }
                val sizeStr = remember(totalBytes) { offlineManager.formattedSize() }
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                    Text("Занято памяти", color = HMColors.TextSecondary, fontSize = 14.sp)
                    Text(sizeStr, color = Color.White, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
                }
                if (downloaded.isNotEmpty()) {
                    Button(
                        onClick = { offlineManager.clearAll() },
                        colors = ButtonDefaults.buttonColors(containerColor = Color(0x30FF4D4D)),
                        shape = RoundedCornerShape(12.dp),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text("Очистить кэш треков", color = Color(0xFFFF6B6B), fontWeight = FontWeight.Bold)
                    }
                }
            }

            Row(modifier = Modifier.fillMaxWidth().liquidGlass(16.dp).padding(16.dp), horizontalArrangement = Arrangement.SpaceBetween) {
                Text("FreeWave Android", color = Color.White, fontSize = 14.sp)
                Text("v2.0.0", color = HMColors.TextSecondary, fontSize = 14.sp)
            }
        }
    }

    if (showEqualizer) {
        EqualizerSheet(
            equalizer = playerController.equalizer,
            onClose = { showEqualizer = false },
        )
    }

    if (showLogoutConfirm) {
        AlertDialog(
            onDismissRequest = { showLogoutConfirm = false },
            title = { Text("Выйти на этом устройстве?") },
            text = { Text("Для следующего входа понадобится новый код в Telegram.") },
            confirmButton = {
                TextButton(onClick = {
                    showLogoutConfirm = false
                    scope.launch {
                        apiClient.logout()
                        onClose()
                    }
                }) {
                    Text("Выйти", color = Color(0xFFFF6B6B))
                }
            },
            dismissButton = {
                TextButton(onClick = { showLogoutConfirm = false }) { Text("Отмена") }
            },
        )
    }
}
