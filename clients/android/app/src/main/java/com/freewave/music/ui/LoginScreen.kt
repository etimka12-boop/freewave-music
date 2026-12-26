package com.freewave.music.ui

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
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
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Send
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.GraphicEq
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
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
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.freewave.music.data.ApiClient
import kotlinx.coroutines.launch

@Composable
fun LoginScreen(apiClient: ApiClient) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()

    val savedServerUrl by apiClient.serverUrl.collectAsState()
    val serverAppName by apiClient.serverAppName.collectAsState()
    val botUsername by apiClient.serverBotUsername.collectAsState()

    var serverInput by remember { mutableStateOf(savedServerUrl) }
    var isCheckingServer by remember { mutableStateOf(false) }
    var serverError by remember { mutableStateOf<String?>(null) }

    var code by remember { mutableStateOf("") }
    var isBusy by remember { mutableStateOf(false) }
    var errorMsg by remember { mutableStateOf<String?>(null) }

    LaunchedEffect(Unit) {
        if (serverInput.isBlank() && savedServerUrl.isNotBlank()) {
            serverInput = savedServerUrl
        }
        if (savedServerUrl.isNotBlank()) {
            runCatching { apiClient.fetchPublicInfo(savedServerUrl) }
        }
    }

    fun checkServer() {
        val raw = serverInput.trim()
        if (raw.isEmpty() || isCheckingServer) return
        scope.launch {
            isCheckingServer = true
            serverError = null
            try {
                apiClient.fetchPublicInfo(raw)
                serverInput = apiClient.serverUrl.value
            } catch (e: Exception) {
                serverError = e.message ?: "Сервер не отвечает"
            } finally {
                isCheckingServer = false
            }
        }
    }

    fun submitCode() {
        val rawSrv = serverInput.trim()
        if (rawSrv.isNotEmpty() && apiClient.normalizeServerUrl(rawSrv) != apiClient.serverUrl.value) {
            apiClient.setServerUrl(rawSrv)
        }
        val clean = code.filter { it.isDigit() }
        if (clean.length != 6 || apiClient.serverUrl.value.isBlank() || isBusy) return
        scope.launch {
            isBusy = true
            errorMsg = null
            try {
                apiClient.exchangeLoginCode(clean)
            } catch (e: Exception) {
                errorMsg = e.message ?: "Нет связи с медиатекой"
            } finally {
                isBusy = false
            }
        }
    }

    Box(modifier = Modifier.fillMaxSize()) {
        AuroraMeshBackground(intensity = 0.45f)

        Column(
            modifier = Modifier
                .fillMaxSize()
                .statusBarsPadding()
                .navigationBarsPadding()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 24.dp, vertical = 24.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.Center,
        ) {
            Box(
                modifier = Modifier
                    .size(80.dp)
                    .clip(RoundedCornerShape(24.dp))
                    .background(HMColors.BrandGradient)
                    .border(1.dp, Color.White.copy(alpha = 0.35f), RoundedCornerShape(24.dp)),
                contentAlignment = Alignment.Center,
            ) {
                Icon(Icons.Rounded.GraphicEq, contentDescription = null, tint = Color.White, modifier = Modifier.size(42.dp))
            }

            Spacer(Modifier.height(16.dp))

            Text("FreeWave", color = Color.White, fontSize = 28.sp, fontWeight = FontWeight.Bold)
            Spacer(Modifier.height(6.dp))
            Text(
                "Твоя личная медиатека, плейлисты и Моя Волна с собственного сервера.",
                color = HMColors.TextSecondary,
                fontSize = 13.5.sp,
                textAlign = TextAlign.Center,
            )

            Spacer(Modifier.height(22.dp))

            // Server URL card
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .liquidGlass(22.dp)
                    .padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Text("Адрес твоего сервера FreeWave", color = HMColors.TextSecondary, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    OutlinedTextField(
                        value = serverInput,
                        onValueChange = {
                            serverInput = it
                            serverError = null
                        },
                        placeholder = {
                            Text("https://music.example.com", color = Color.White.copy(alpha = 0.3f), fontSize = 13.sp)
                        },
                        singleLine = true,
                        textStyle = TextStyle(color = Color.White, fontSize = 14.sp),
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Go),
                        keyboardActions = KeyboardActions(onGo = { checkServer() }),
                        colors = OutlinedTextFieldDefaults.colors(
                            focusedBorderColor = HMColors.BrandViolet,
                            unfocusedBorderColor = Color.White.copy(alpha = 0.18f),
                            cursorColor = HMColors.BrandViolet,
                        ),
                        shape = RoundedCornerShape(12.dp),
                        modifier = Modifier.weight(1f),
                    )

                    Button(
                        onClick = { checkServer() },
                        enabled = serverInput.isNotBlank() && !isCheckingServer,
                        colors = ButtonDefaults.buttonColors(
                            containerColor = HMColors.BrandViolet,
                            disabledContainerColor = Color.White.copy(alpha = 0.12f),
                        ),
                        shape = RoundedCornerShape(12.dp),
                        modifier = Modifier.height(52.dp),
                    ) {
                        if (isCheckingServer) {
                            CircularProgressIndicator(color = Color.White, strokeWidth = 2.dp, modifier = Modifier.size(18.dp))
                        } else {
                            Text("Подкл.", color = Color.White, fontSize = 13.sp, fontWeight = FontWeight.Bold)
                        }
                    }
                }

                if (savedServerUrl.isNotBlank() && serverError == null && serverAppName.isNotBlank()) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        Icon(Icons.Rounded.CheckCircle, contentDescription = null, tint = Color(0xFF4ADE80), modifier = Modifier.size(16.dp))
                        val badge = if (botUsername.isBlank()) {
                            "Подключено: $serverAppName"
                        } else {
                            "Подключено: $serverAppName (@$botUsername)"
                        }
                        Text(badge, color = Color(0xFF4ADE80), fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
                    }
                } else if (serverError != null) {
                    Text(serverError!!, color = Color(0xFFFF6B6B), fontSize = 12.sp)
                }
            }

            Spacer(Modifier.height(16.dp))

            if (botUsername.isNotBlank()) {
                Button(
                    onClick = {
                        runCatching {
                            ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("https://t.me/$botUsername?start=app_login")))
                        }
                    },
                    colors = ButtonDefaults.buttonColors(containerColor = Color.Transparent),
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(52.dp)
                        .clip(RoundedCornerShape(16.dp))
                        .background(HMColors.BrandGradient),
                ) {
                    Icon(Icons.AutoMirrored.Rounded.Send, contentDescription = null, tint = Color.White, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(8.dp))
                    Text("Получить код в @$botUsername", color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.Bold)
                }
            } else {
                Text(
                    "Подключи сервер выше или отправь /app своему Telegram-боту FreeWave, чтобы получить 6-значный код.",
                    color = HMColors.TextSecondary,
                    fontSize = 12.5.sp,
                    textAlign = TextAlign.Center,
                )
            }

            Spacer(Modifier.height(16.dp))

            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .liquidGlass(22.dp)
                    .padding(18.dp),
                verticalArrangement = Arrangement.spacedBy(14.dp),
            ) {
                Text("Код входа из бота", color = HMColors.TextSecondary, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)

                OutlinedTextField(
                    value = code,
                    onValueChange = { raw ->
                        val digits = raw.filter { it.isDigit() }.take(6)
                        code = digits
                        if (digits.length == 6 && serverInput.isNotBlank()) submitCode()
                    },
                    placeholder = {
                        Text("000000", color = Color.White.copy(alpha = 0.25f), modifier = Modifier.fillMaxWidth(), textAlign = TextAlign.Center)
                    },
                    singleLine = true,
                    textStyle = TextStyle(
                        color = Color.White,
                        fontSize = 26.sp,
                        fontWeight = FontWeight.Bold,
                        letterSpacing = 6.sp,
                        textAlign = TextAlign.Center,
                    ),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number, imeAction = ImeAction.Done),
                    keyboardActions = KeyboardActions(onDone = { submitCode() }),
                    colors = OutlinedTextFieldDefaults.colors(
                        focusedBorderColor = HMColors.BrandCoral,
                        unfocusedBorderColor = Color.White.copy(alpha = 0.18f),
                        cursorColor = HMColors.BrandCoral,
                    ),
                    shape = RoundedCornerShape(14.dp),
                    modifier = Modifier.fillMaxWidth(),
                )

                if (errorMsg != null) {
                    Text(errorMsg!!, color = Color(0xFFFF6B6B), fontSize = 13.sp, textAlign = TextAlign.Center, modifier = Modifier.fillMaxWidth())
                }

                Button(
                    onClick = { submitCode() },
                    enabled = code.length == 6 && serverInput.isNotBlank() && !isBusy,
                    colors = ButtonDefaults.buttonColors(
                        containerColor = HMColors.BrandCoral,
                        disabledContainerColor = Color.White.copy(alpha = 0.12f),
                    ),
                    shape = RoundedCornerShape(14.dp),
                    modifier = Modifier.fillMaxWidth().height(48.dp),
                ) {
                    if (isBusy) {
                        CircularProgressIndicator(color = Color.White, strokeWidth = 2.dp, modifier = Modifier.size(20.dp))
                    } else {
                        Text("Войти", color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.Bold)
                    }
                }
            }
        }
    }
}
