package com.freewave.music

import android.app.Application
import coil.ImageLoader
import coil.ImageLoaderFactory
import coil.disk.DiskCache
import coil.memory.MemoryCache
import com.freewave.music.data.ApiClient
import com.freewave.music.data.OfflineManager
import com.freewave.music.playback.PlayerController
import okhttp3.OkHttpClient
import java.io.File

class FreeWaveApp : Application(), ImageLoaderFactory {
    lateinit var apiClient: ApiClient
        private set
    lateinit var offlineManager: OfflineManager
        private set
    lateinit var playerController: PlayerController
        private set

    override fun onCreate() {
        super.onCreate()
        apiClient = ApiClient(this)
        offlineManager = OfflineManager(this, apiClient)
        playerController = PlayerController(this, apiClient, offlineManager)
    }

    override fun newImageLoader(): ImageLoader {
        val imgClient: OkHttpClient = apiClient.httpClient.newBuilder()
            .addInterceptor { chain ->
                val req = chain.request()
                val tok = apiClient.sessionToken
                val next = if (tok.isNotBlank() && req.header("Authorization") == null) {
                    req.newBuilder().header("Authorization", "Bearer $tok").build()
                } else {
                    req
                }
                chain.proceed(next)
            }
            .build()

        return ImageLoader.Builder(this)
            .okHttpClient(imgClient)
            .memoryCache {
                MemoryCache.Builder(this)
                    .maxSizePercent(0.20)
                    .build()
            }
            .diskCache {
                DiskCache.Builder()
                    .directory(File(cacheDir, "coil_covers"))
                    .maxSizeBytes(120L * 1024L * 1024L)
                    .build()
            }
            .crossfade(100)
            .build()
    }
}
