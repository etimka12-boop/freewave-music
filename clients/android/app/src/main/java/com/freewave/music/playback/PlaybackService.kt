package com.freewave.music.playback

import android.app.PendingIntent
import android.content.Intent
import android.os.Bundle
import androidx.annotation.OptIn
import androidx.media3.common.ForwardingPlayer
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.session.CommandButton
import androidx.media3.session.MediaSession
import androidx.media3.session.MediaSessionService
import androidx.media3.session.SessionCommand
import androidx.media3.session.SessionResult
import com.google.common.util.concurrent.Futures
import com.google.common.util.concurrent.ListenableFuture
import com.freewave.music.FreeWaveApp
import com.freewave.music.MainActivity
import com.freewave.music.R

private const val ACTION_LIKE = "com.freewave.music.ACTION_LIKE"
private const val ACTION_DISLIKE_SKIP = "com.freewave.music.ACTION_DISLIKE_SKIP"

@OptIn(UnstableApi::class)
class PlaybackService : MediaSessionService() {
    private var mediaSession: MediaSession? = null

    override fun onCreate() {
        super.onCreate()
        val app = application as FreeWaveApp
        val controller = app.playerController

        val launchIntent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val sessionActivity = PendingIntent.getActivity(
            this,
            0,
            launchIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        val callback = object : MediaSession.Callback {
            override fun onConnect(
                session: MediaSession,
                controllerInfo: MediaSession.ControllerInfo,
            ): MediaSession.ConnectionResult {
                val sessionCommands = MediaSession.ConnectionResult.DEFAULT_SESSION_COMMANDS.buildUpon()
                    .add(SessionCommand(ACTION_LIKE, Bundle.EMPTY))
                    .add(SessionCommand(ACTION_DISLIKE_SKIP, Bundle.EMPTY))
                    .build()
                return MediaSession.ConnectionResult.AcceptedResultBuilder(session)
                    .setAvailableSessionCommands(sessionCommands)
                    .build()
            }

            override fun onCustomCommand(
                session: MediaSession,
                controllerInfo: MediaSession.ControllerInfo,
                customCommand: SessionCommand,
                args: Bundle,
            ): ListenableFuture<SessionResult> {
                val cur = controller.currentTrack.value
                when (customCommand.customAction) {
                    ACTION_LIKE -> if (cur != null) {
                        controller.toggleLike(cur)
                        session.setCustomLayout(buildCustomLayout(controller))
                    }
                    ACTION_DISLIKE_SKIP -> if (cur != null) {
                        controller.dislikeAndSkip(cur)
                        session.setCustomLayout(buildCustomLayout(controller))
                    }
                }
                return Futures.immediateFuture(SessionResult(SessionResult.RESULT_SUCCESS))
            }
        }

        val wrapped = wrapForSession(controller.activeExoPlayer(), controller)
        val session = MediaSession.Builder(this, wrapped)
            .setSessionActivity(sessionActivity)
            .setCallback(callback)
            .build()
        mediaSession = session
        session.setCustomLayout(buildCustomLayout(controller))

        controller.onActivePlayerChanged = { newExo ->
            session.player = wrapForSession(newExo, controller)
        }
        controller.onMetadataStateChanged = {
            session.setCustomLayout(buildCustomLayout(controller))
        }
    }

    private fun buildCustomLayout(controller: PlayerController): List<CommandButton> {
        val liked = controller.currentTrack.value?.let { controller.isLiked(it) } ?: false
        val likeBtn = CommandButton.Builder()
            .setDisplayName(if (liked) "Убрать лайк" else "Нравится")
            .setIconResId(if (liked) R.drawable.ic_notif_heart_filled else R.drawable.ic_notif_heart_outline)
            .setSessionCommand(SessionCommand(ACTION_LIKE, Bundle.EMPTY))
            .build()
        val dislikeBtn = CommandButton.Builder()
            .setDisplayName("Дизлайк и дальше")
            .setIconResId(R.drawable.ic_notif_thumb_down)
            .setSessionCommand(SessionCommand(ACTION_DISLIKE_SKIP, Bundle.EMPTY))
            .build()
        return listOf(likeBtn, dislikeBtn)
    }

    private fun wrapForSession(exo: Player, controller: PlayerController): Player =
        object : ForwardingPlayer(exo) {
            override fun getAvailableCommands(): Player.Commands =
                super.getAvailableCommands().buildUpon()
                    .add(Player.COMMAND_SEEK_TO_NEXT)
                    .add(Player.COMMAND_SEEK_TO_NEXT_MEDIA_ITEM)
                    .add(Player.COMMAND_SEEK_TO_PREVIOUS)
                    .add(Player.COMMAND_SEEK_TO_PREVIOUS_MEDIA_ITEM)
                    .build()

            override fun hasNextMediaItem(): Boolean = controller.queue.value.isNotEmpty()
            override fun hasPreviousMediaItem(): Boolean = controller.queue.value.isNotEmpty()
            override fun isCommandAvailable(command: Int): Boolean = when (command) {
                Player.COMMAND_SEEK_TO_NEXT,
                Player.COMMAND_SEEK_TO_NEXT_MEDIA_ITEM,
                Player.COMMAND_SEEK_TO_PREVIOUS,
                Player.COMMAND_SEEK_TO_PREVIOUS_MEDIA_ITEM -> controller.queue.value.isNotEmpty()
                else -> super.isCommandAvailable(command)
            }

            override fun play() = controller.resume()
            override fun pause() = controller.pause()
            override fun seekToNext() = controller.nextTrackAsync()
            override fun seekToNextMediaItem() = controller.nextTrackAsync()
            override fun seekToPrevious() = controller.previousTrackAsync()
            override fun seekToPreviousMediaItem() = controller.previousTrackAsync()
        }

    override fun onGetSession(controllerInfo: MediaSession.ControllerInfo): MediaSession? = mediaSession

    override fun onTaskRemoved(rootIntent: Intent?) {
        val player = mediaSession?.player
        if (player == null || !player.playWhenReady || player.mediaItemCount == 0) {
            stopSelf()
        }
    }

    override fun onDestroy() {
        val app = application as? FreeWaveApp
        app?.playerController?.onActivePlayerChanged = null
        app?.playerController?.onMetadataStateChanged = null
        mediaSession?.run {
            release()
            mediaSession = null
        }
        super.onDestroy()
    }
}
