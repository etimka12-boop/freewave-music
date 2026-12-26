package com.freewave.music.ui

import android.net.Uri
import android.provider.OpenableColumns
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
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
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Send
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Favorite
import androidx.compose.material.icons.rounded.Inbox
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.PlaylistAdd
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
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
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.freewave.music.data.ApiClient
import com.freewave.music.data.PlaylistSummary
import com.freewave.music.data.ShareableUser
import com.freewave.music.data.SharedInboxItem
import com.freewave.music.data.Track
import com.freewave.music.playback.PlayerController
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream

sealed interface AndroidShareTarget {
    data class TrackTarget(val track: Track) : AndroidShareTarget
    data class PlaylistTarget(val playlist: PlaylistSummary) : AndroidShareTarget
}

@Composable
private fun hmFieldColors() = OutlinedTextFieldDefaults.colors(
    focusedTextColor = Color.White,
    unfocusedTextColor = Color.White,
    focusedBorderColor = HMColors.BrandCoral,
    unfocusedBorderColor = Color.White.copy(alpha = 0.22f),
    focusedContainerColor = Color.White.copy(alpha = 0.06f),
    unfocusedContainerColor = Color.White.copy(alpha = 0.04f),
    focusedLabelColor = HMColors.BrandCoral,
    unfocusedLabelColor = HMColors.TextSecondary,
    cursorColor = HMColors.BrandCoral,
)

@Composable
fun ImportPlaylistDialog(
    apiClient: ApiClient,
    playerController: PlayerController,
    onDismiss: () -> Unit,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var tab by remember { mutableIntStateOf(0) } // 0: link/code, 1: yandex oauth, 2: file/text
    var urlOrCode by remember { mutableStateOf("") }
    var customTitle by remember { mutableStateOf("") }
    var yandexToken by remember { mutableStateOf("") }
    var yandexLikes by remember { mutableStateOf(true) }
    var yandexPrivateUrl by remember { mutableStateOf("") }
    var rawText by remember { mutableStateOf("") }
    var fileName by remember { mutableStateOf("") }
    var fileBytes by remember { mutableStateOf<ByteArray?>(null) }
    var isBusy by remember { mutableStateOf(false) }
    var errorMsg by remember { mutableStateOf<String?>(null) }

    val filePicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri: Uri? ->
        if (uri == null) return@rememberLauncherForActivityResult
        scope.launch {
            var tooBig = false
            val loaded = withContext(Dispatchers.IO) {
                var resolvedName = "import.txt"
                context.contentResolver.query(uri, null, null, null, null)?.use { c ->
                    val idx = c.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                    if (idx >= 0 && c.moveToFirst()) {
                        resolvedName = c.getString(idx) ?: resolvedName
                    }
                }
                val maxBytes = 16 * 1024 * 1024
                context.contentResolver.openInputStream(uri)?.use { ins ->
                    val out = ByteArrayOutputStream()
                    val buf = ByteArray(32768)
                    var total = 0
                    while (true) {
                        val n = ins.read(buf)
                        if (n <= 0) break
                        total += n
                        if (total > maxBytes) {
                            tooBig = true
                            return@use null
                        }
                        out.write(buf, 0, n)
                    }
                    resolvedName to out.toByteArray()
                }
            }
            if (tooBig) {
                errorMsg = "Файл слишком большой (максимум 16 МБ)"
            } else if (loaded != null) {
                fileName = loaded.first
                fileBytes = loaded.second
                errorMsg = null
            } else {
                errorMsg = "Не удалось прочитать выбранный файл"
            }
        }
    }

    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Box(modifier = Modifier.fillMaxSize().background(HMColors.BgBase).statusBarsPadding().imePadding().padding(18.dp)) {
            Column(
                modifier = Modifier.fillMaxSize().verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(16.dp),
            ) {
                Row(modifier = Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Text("Импорт плейлиста", color = Color.White, fontSize = 22.sp, fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
                    IconButton(onClick = onDismiss, modifier = Modifier.size(38.dp).clip(CircleShape).background(HMColors.GlassFill)) {
                        Icon(Icons.Rounded.Close, contentDescription = "Закрыть", tint = Color.White)
                    }
                }

                Row(
                    modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp)).background(Color.White.copy(alpha = 0.08f)).padding(4.dp),
                    horizontalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    listOf("Ссылка / Код", "Яндекс OAuth", "Файл / Текст").forEachIndexed { idx, lbl ->
                        val sel = tab == idx
                        Box(
                            modifier = Modifier
                                .weight(1f)
                                .clip(RoundedCornerShape(10.dp))
                                .background(if (sel) HMColors.BrandCoral else Color.Transparent)
                                .clickable { tab = idx; errorMsg = null }
                                .padding(vertical = 10.dp),
                            contentAlignment = Alignment.Center,
                        ) {
                            Text(lbl, color = if (sel) Color.White else HMColors.TextSecondary, fontSize = 12.sp, fontWeight = FontWeight.Bold)
                        }
                    }
                }

                Column(modifier = Modifier.fillMaxWidth().liquidGlass(20.dp).padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    when (tab) {
                        0 -> {
                            Text(
                                "Ссылка (Яндекс, VK, Spotify, YouTube, SoundCloud, Google Таблицы) или код плейлиста от друга",
                                color = HMColors.TextSecondary,
                                fontSize = 13.sp,
                            )
                            OutlinedTextField(
                                value = urlOrCode,
                                onValueChange = { urlOrCode = it },
                                label = { Text("Ссылка или код") },
                                singleLine = true,
                                colors = hmFieldColors(),
                                modifier = Modifier.fillMaxWidth(),
                            )
                            OutlinedTextField(
                                value = customTitle,
                                onValueChange = { customTitle = it },
                                label = { Text("Своё название (необязательно)") },
                                singleLine = true,
                                colors = hmFieldColors(),
                                modifier = Modifier.fillMaxWidth(),
                            )
                        }
                        1 -> {
                            Row(
                                modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(HMColors.BrandMint.copy(alpha = 0.14f)).padding(10.dp),
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Icon(Icons.Rounded.Lock, contentDescription = null, tint = HMColors.BrandMint, modifier = Modifier.size(18.dp))
                                Text(
                                    "Токен уходит по HTTPS только в память на момент парсинга и нигде не сохраняется.",
                                    color = Color.White.copy(alpha = 0.88f),
                                    fontSize = 12.sp,
                                )
                            }
                            OutlinedTextField(
                                value = yandexToken,
                                onValueChange = { yandexToken = it },
                                label = { Text("OAuth-токен Яндекс Музыки (y0_...)") },
                                singleLine = true,
                                visualTransformation = PasswordVisualTransformation(),
                                colors = hmFieldColors(),
                                modifier = Modifier.fillMaxWidth(),
                            )
                            Row(modifier = Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                                Text("Загрузить «Мне нравится»", color = Color.White, fontSize = 14.sp, modifier = Modifier.weight(1f))
                                Switch(
                                    checked = yandexLikes,
                                    onCheckedChange = { yandexLikes = it },
                                    colors = SwitchDefaults.colors(checkedThumbColor = Color.White, checkedTrackColor = HMColors.BrandCoral),
                                )
                            }
                            if (!yandexLikes) {
                                OutlinedTextField(
                                    value = yandexPrivateUrl,
                                    onValueChange = { yandexPrivateUrl = it },
                                    label = { Text("Ссылка на закрытый плейлист") },
                                    singleLine = true,
                                    colors = hmFieldColors(),
                                    modifier = Modifier.fillMaxWidth(),
                                )
                            }
                        }
                        else -> {
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .clip(RoundedCornerShape(14.dp))
                                    .background(Color.White.copy(alpha = 0.08f))
                                    .clickable { filePicker.launch(arrayOf("*/*")) }
                                    .padding(14.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(10.dp),
                            ) {
                                Icon(Icons.Rounded.Description, contentDescription = null, tint = HMColors.BrandCoral)
                                Column(modifier = Modifier.weight(1f)) {
                                    Text(
                                        text = fileName.ifBlank { "Выбрать файл (.txt, .csv, .xlsx, .xls, .ods, .m3u)" },
                                        color = Color.White,
                                        fontSize = 13.5.sp,
                                        fontWeight = FontWeight.SemiBold,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis,
                                    )
                                    fileBytes?.let { b ->
                                        Text("${(b.size / 1024).coerceAtLeast(1)} КБ", color = HMColors.BrandMint, fontSize = 12.sp)
                                    }
                                }
                                if (fileBytes != null) {
                                    TextButton(onClick = { fileName = ""; fileBytes = null }) {
                                        Text("Сброс", color = HMColors.HeartRed)
                                    }
                                }
                            }
                            OutlinedTextField(
                                value = rawText,
                                onValueChange = { rawText = it },
                                label = { Text("Или список строками (Артист - Название)") },
                                minLines = 4,
                                maxLines = 8,
                                colors = hmFieldColors(),
                                modifier = Modifier.fillMaxWidth(),
                            )
                            OutlinedTextField(
                                value = customTitle,
                                onValueChange = { customTitle = it },
                                label = { Text("Название плейлиста (необязательно)") },
                                singleLine = true,
                                colors = hmFieldColors(),
                                modifier = Modifier.fillMaxWidth(),
                            )
                        }
                    }
                }

                errorMsg?.let { err ->
                    Text(
                        text = err,
                        color = HMColors.HeartRed,
                        fontSize = 13.sp,
                        modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(HMColors.HeartRed.copy(alpha = 0.14f)).padding(12.dp),
                    )
                }

                Button(
                    onClick = {
                        if (isBusy) return@Button
                        errorMsg = null
                        val tOpt = customTitle.trim().takeIf { it.isNotEmpty() }
                        scope.launch {
                            isBusy = true
                            try {
                                val res = when (tab) {
                                    0 -> {
                                        val clean = urlOrCode.trim()
                                        if (clean.isEmpty()) {
                                            errorMsg = "Вставь ссылку или код плейлиста"
                                            return@launch
                                        }
                                        apiClient.importPlaylist(url = clean, title = tOpt)
                                    }
                                    1 -> {
                                        val tok = yandexToken.trim()
                                        if (tok.isEmpty()) {
                                            errorMsg = "Вставь OAuth-токен Яндекс Музыки"
                                            return@launch
                                        }
                                        val u = if (yandexLikes) null else yandexPrivateUrl.trim().takeIf { it.isNotEmpty() }
                                        if (!yandexLikes && u == null) {
                                            errorMsg = "Укажи ссылку или включи «Мне нравится»"
                                            return@launch
                                        }
                                        apiClient.importPlaylist(url = u, yandexToken = tok, yandexLikes = yandexLikes, title = tOpt)
                                    }
                                    else -> {
                                        val fb = fileBytes
                                        if (fb != null && fileName.isNotBlank()) {
                                            apiClient.importPlaylist(title = tOpt, filename = fileName, fileBytes = fb)
                                        } else {
                                            val txt = rawText.trim()
                                            if (txt.isEmpty()) {
                                                errorMsg = "Выбери файл или вставь список треков"
                                                return@launch
                                            }
                                            apiClient.importPlaylist(title = tOpt, text = txt)
                                        }
                                    }
                                }
                                if (res.ok) {
                                    playerController.showToast("✓ Импортировано треков: ${res.importedCount}")
                                    onDismiss()
                                } else {
                                    errorMsg = res.error ?: "Не удалось импортировать плейлист"
                                }
                            } catch (e: Exception) {
                                errorMsg = e.message ?: "Ошибка импорта"
                            } finally {
                                isBusy = false
                            }
                        }
                    },
                    enabled = !isBusy,
                    colors = ButtonDefaults.buttonColors(containerColor = Color.Transparent),
                    modifier = Modifier.fillMaxWidth().height(50.dp).clip(RoundedCornerShape(16.dp)).background(HMColors.BrandGradient),
                ) {
                    if (isBusy) {
                        CircularProgressIndicator(color = Color.White, strokeWidth = 2.dp, modifier = Modifier.size(20.dp))
                    } else {
                        Text("Добавить в медиатеку", color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.Bold)
                    }
                }
            }
        }
    }
}

@Composable
fun ShareDialog(
    target: AndroidShareTarget,
    apiClient: ApiClient,
    playerController: PlayerController,
    onDismiss: () -> Unit,
) {
    val scope = rememberCoroutineScope()
    val clipboard = LocalClipboardManager.current
    var users by remember { mutableStateOf<List<ShareableUser>>(emptyList()) }
    var isLoading by remember { mutableStateOf(true) }
    var note by remember { mutableStateOf("") }
    var query by remember { mutableStateOf("") }
    var shareCode by remember { mutableStateOf(if (target is AndroidShareTarget.PlaylistTarget) target.playlist.shareCode else "") }
    var busyUserId by remember { mutableStateOf<Int?>(null) }
    var errorMsg by remember { mutableStateOf<String?>(null) }

    LaunchedEffect(target) {
        isLoading = true
        if (target is AndroidShareTarget.PlaylistTarget && shareCode.isBlank() && target.playlist.id > 0) {
            runCatching { apiClient.ensureShareCode(target.playlist.id) }.getOrNull()?.let { shareCode = it }
        }
        runCatching { apiClient.fetchShareUsers() }
            .onSuccess { users = it }
            .onFailure { errorMsg = "Не удалось загрузить друзей" }
        isLoading = false
    }

    val filtered = remember(users, query) {
        val q = query.trim().lowercase()
        if (q.isEmpty()) users else users.filter { it.displayName.lowercase().contains(q) || it.username.lowercase().contains(q) }
    }

    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Box(modifier = Modifier.fillMaxSize().background(HMColors.BgBase).statusBarsPadding().imePadding().padding(18.dp)) {
            Column(modifier = Modifier.fillMaxSize(), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Row(modifier = Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Text("Поделиться", color = Color.White, fontSize = 22.sp, fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
                    IconButton(onClick = onDismiss, modifier = Modifier.size(38.dp).clip(CircleShape).background(HMColors.GlassFill)) {
                        Icon(Icons.Rounded.Close, contentDescription = "Закрыть", tint = Color.White)
                    }
                }

                when (target) {
                    is AndroidShareTarget.TrackTarget -> {
                        Row(
                            modifier = Modifier.fillMaxWidth().liquidGlass(16.dp).padding(12.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(12.dp),
                        ) {
                            CoverImage(target.track.coverProxyPath, target.track.uniqueKey, 10.dp, modifier = Modifier.size(48.dp))
                            Column(modifier = Modifier.weight(1f)) {
                                Text(target.track.title, color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.Bold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                Text(target.track.artist, color = HMColors.TextSecondary, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            }
                        }
                    }
                    is AndroidShareTarget.PlaylistTarget -> {
                        Row(
                            modifier = Modifier.fillMaxWidth().liquidGlass(16.dp).padding(12.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(12.dp),
                        ) {
                            PlaylistGridCover(target.playlist.covers, target.playlist.source, 10.dp, Modifier.size(48.dp))
                            Column(modifier = Modifier.weight(1f)) {
                                Text(target.playlist.title, color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.Bold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                Text("${target.playlist.totalCount} треков", color = HMColors.TextSecondary, fontSize = 13.sp)
                            }
                        }
                        if (shareCode.isNotBlank()) {
                            Row(
                                modifier = Modifier.fillMaxWidth().liquidGlass(14.dp).padding(horizontal = 12.dp, vertical = 10.dp),
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Column(modifier = Modifier.weight(1f)) {
                                    Text("Код плейлиста", color = HMColors.TextSecondary, fontSize = 11.sp)
                                    Text(shareCode, color = HMColors.BrandMint, fontSize = 15.sp, fontWeight = FontWeight.Bold, fontFamily = FontFamily.Monospace)
                                }
                                IconButton(onClick = {
                                    clipboard.setText(AnnotatedString(shareCode))
                                    playerController.showToast("📋 Код $shareCode скопирован")
                                }) {
                                    Icon(Icons.Rounded.ContentCopy, contentDescription = "Копировать", tint = HMColors.BrandMint)
                                }
                            }
                        }
                    }
                }

                OutlinedTextField(
                    value = note,
                    onValueChange = { note = it },
                    label = { Text("Короткая записка (необязательно)") },
                    singleLine = true,
                    colors = hmFieldColors(),
                    modifier = Modifier.fillMaxWidth(),
                )
                OutlinedTextField(
                    value = query,
                    onValueChange = { query = it },
                    label = { Text("Поиск друга") },
                    singleLine = true,
                    colors = hmFieldColors(),
                    modifier = Modifier.fillMaxWidth(),
                )

                errorMsg?.let { Text(it, color = HMColors.HeartRed, fontSize = 13.sp) }

                if (isLoading) {
                    Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                        CircularProgressIndicator(color = Color.White)
                    }
                } else {
                    LazyColumn(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        items(filtered, key = { it.userId }) { u ->
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .liquidGlass(16.dp)
                                    .clickable(enabled = busyUserId == null) {
                                        scope.launch {
                                            busyUserId = u.userId
                                            runCatching {
                                                when (target) {
                                                    is AndroidShareTarget.TrackTarget -> apiClient.shareTrack(target.track, u.userId, note.trim())
                                                    is AndroidShareTarget.PlaylistTarget -> apiClient.sharePlaylist(target.playlist.id, u.userId, note.trim())
                                                }
                                            }.onSuccess {
                                                playerController.showToast("✉️ Отправлено: ${u.displayName}")
                                                onDismiss()
                                            }.onFailure {
                                                errorMsg = it.message ?: "Ошибка отправки"
                                            }
                                            busyUserId = null
                                        }
                                    }
                                    .padding(12.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(12.dp),
                            ) {
                                Box(
                                    modifier = Modifier.size(40.dp).clip(CircleShape).background(HMColors.BrandGradient),
                                    contentAlignment = Alignment.Center,
                                ) {
                                    Text(u.displayName.take(1).uppercase(), color = Color.White, fontWeight = FontWeight.Bold)
                                }
                                Column(modifier = Modifier.weight(1f)) {
                                    Text(u.displayName, color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                                    if (u.username.isNotBlank()) Text("@${u.username}", color = HMColors.TextSecondary, fontSize = 12.sp)
                                }
                                if (busyUserId == u.userId) {
                                    CircularProgressIndicator(color = Color.White, strokeWidth = 2.dp, modifier = Modifier.size(20.dp))
                                } else {
                                    Icon(Icons.AutoMirrored.Rounded.Send, contentDescription = null, tint = HMColors.BrandCoral)
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
fun InboxDialog(
    apiClient: ApiClient,
    playerController: PlayerController,
    onDismiss: () -> Unit,
) {
    val scope = rememberCoroutineScope()
    var items by remember { mutableStateOf<List<SharedInboxItem>>(emptyList()) }
    var isLoading by remember { mutableStateOf(true) }
    var busyId by remember { mutableStateOf<Int?>(null) }
    var acceptedIds by remember { mutableStateOf<Set<Int>>(emptySet()) }

    LaunchedEffect(Unit) {
        isLoading = true
        runCatching { apiClient.fetchInbox() }.onSuccess {
            items = it.items
            apiClient.markInboxSeen()
        }
        isLoading = false
    }

    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Box(modifier = Modifier.fillMaxSize().background(HMColors.BgBase).statusBarsPadding().padding(18.dp)) {
            Column(modifier = Modifier.fillMaxSize(), verticalArrangement = Arrangement.spacedBy(14.dp)) {
                Row(modifier = Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Text("Входящие от друзей", color = Color.White, fontSize = 22.sp, fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
                    IconButton(onClick = onDismiss, modifier = Modifier.size(38.dp).clip(CircleShape).background(HMColors.GlassFill)) {
                        Icon(Icons.Rounded.Close, contentDescription = "Закрыть", tint = Color.White)
                    }
                }

                if (isLoading && items.isEmpty()) {
                    Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                        CircularProgressIndicator(color = Color.White)
                    }
                } else if (items.isEmpty()) {
                    Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                        Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(10.dp)) {
                            Icon(Icons.Rounded.Inbox, contentDescription = null, tint = Color.White.copy(alpha = 0.45f), modifier = Modifier.size(44.dp))
                            Text("Входящих пока нет", color = Color.White, fontSize = 16.sp, fontWeight = FontWeight.Bold)
                            Text("Треки и плейлисты от друзей появятся прямо здесь", color = HMColors.TextSecondary, fontSize = 13.sp)
                        }
                    }
                } else {
                    LazyColumn(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        items(items, key = { it.id }) { item ->
                            Column(modifier = Modifier.fillMaxWidth().liquidGlass(18.dp).padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    Text(item.senderName, color = HMColors.BrandMint, fontSize = 13.sp, fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
                                    Text(
                                        text = if (item.kind == "playlist") "Плейлист" else "Трек",
                                        color = Color.White.copy(alpha = 0.78f),
                                        fontSize = 11.sp,
                                        modifier = Modifier.clip(CircleShape).background(Color.White.copy(alpha = 0.1f)).padding(horizontal = 8.dp, vertical = 3.dp),
                                    )
                                }
                                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                                    if (item.track != null) {
                                        CoverImage(item.track.coverProxyPath, item.track.uniqueKey, 10.dp, modifier = Modifier.size(50.dp))
                                    } else if (item.playlist != null) {
                                        PlaylistGridCover(item.playlist.covers, item.playlist.source, 10.dp, Modifier.size(50.dp))
                                    }
                                    Column(modifier = Modifier.weight(1f)) {
                                        Text(item.title, color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.Bold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                        Text(item.subtitle, color = HMColors.TextSecondary, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                        if (item.note.isNotBlank()) {
                                            Text("«${item.note}»", color = Color.White.copy(alpha = 0.88f), fontSize = 12.sp, maxLines = 2)
                                        }
                                    }
                                }
                                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    if (item.track != null) {
                                        Button(
                                            onClick = { playerController.play(item.track, inList = listOf(item.track)) },
                                            colors = ButtonDefaults.buttonColors(containerColor = Color.Transparent),
                                            modifier = Modifier.clip(CircleShape).background(HMColors.BrandGradient),
                                        ) {
                                            Icon(Icons.Rounded.PlayArrow, contentDescription = null, tint = Color.White, modifier = Modifier.size(16.dp))
                                            Spacer(Modifier.width(4.dp))
                                            Text("Слушать", color = Color.White, fontSize = 12.sp, fontWeight = FontWeight.Bold)
                                        }
                                    }
                                    val alreadyAccepted = acceptedIds.contains(item.id)
                                    Button(
                                        onClick = {
                                            scope.launch {
                                                busyId = item.id
                                                runCatching { apiClient.acceptInboxItem(item.id) }.onSuccess {
                                                    acceptedIds = acceptedIds + item.id
                                                    item.track?.let { tr -> playerController.markTracksLiked(listOf(tr)) }
                                                    playerController.showToast(if (item.kind == "playlist") "✓ Плейлист добавлен в медиатеку" else "❤️ Трек добавлен в Любимые")
                                                }
                                                busyId = null
                                            }
                                        },
                                        enabled = busyId == null && !alreadyAccepted,
                                        colors = ButtonDefaults.buttonColors(containerColor = Color.White.copy(alpha = 0.14f)),
                                        shape = CircleShape,
                                    ) {
                                        Icon(
                                            imageVector = if (item.kind == "playlist") Icons.Rounded.PlaylistAdd else Icons.Rounded.Favorite,
                                            contentDescription = null,
                                            tint = if (alreadyAccepted) HMColors.BrandMint else Color.White,
                                            modifier = Modifier.size(16.dp),
                                        )
                                        Spacer(Modifier.width(4.dp))
                                        Text(
                                            if (alreadyAccepted) "Добавлено" else if (item.kind == "playlist") "К себе" else "В Любимые",
                                            color = if (alreadyAccepted) HMColors.BrandMint else Color.White,
                                            fontSize = 12.sp,
                                            fontWeight = FontWeight.Bold,
                                        )
                                    }
                                    Spacer(Modifier.weight(1f))
                                    IconButton(
                                        enabled = busyId == null,
                                        onClick = {
                                            scope.launch {
                                                busyId = item.id
                                                runCatching { apiClient.deleteInboxItem(item.id) }
                                                items = items.filterNot { it.id == item.id }
                                                busyId = null
                                            }
                                        },
                                    ) {
                                        Icon(Icons.Rounded.Delete, contentDescription = "Удалить", tint = HMColors.TextSecondary)
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
