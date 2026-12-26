package com.freewave.music

import android.Manifest
import android.content.pm.PackageManager
import android.graphics.Color
import android.os.Build
import android.os.Bundle
import android.view.Display
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.ContextCompat
import com.freewave.music.ui.FreeWaveRoot
import com.freewave.music.ui.FreeWaveTheme

class MainActivity : ComponentActivity() {
    private val notifLauncher = registerForActivityResult(ActivityResultContracts.RequestPermission()) { }

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.dark(Color.TRANSPARENT),
            navigationBarStyle = SystemBarStyle.dark(Color.TRANSPARENT),
        )
        super.onCreate(savedInstanceState)
        enableHighRefreshRate120Hz()
        requestNotificationsIfNeeded()

        val app = application as FreeWaveApp
        setContent {
            FreeWaveTheme {
                FreeWaveRoot(
                    apiClient = app.apiClient,
                    offlineManager = app.offlineManager,
                    playerController = app.playerController,
                )
            }
        }
    }

    private fun enableHighRefreshRate120Hz() {
        runCatching {
            val disp: Display? = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                display
            } else {
                @Suppress("DEPRECATION")
                windowManager.defaultDisplay
            }
            val modes = disp?.supportedModes ?: return
            val best = modes.maxByOrNull { it.refreshRate } ?: return
            if (best.refreshRate >= 90f) {
                val lp: WindowManager.LayoutParams = window.attributes
                lp.preferredDisplayModeId = best.modeId
                window.attributes = lp
            }
        }
    }

    private fun requestNotificationsIfNeeded() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                notifLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
            }
        }
    }
}
