import SwiftUI

struct NowPlayingView: View {
    let onClose: () -> Void

    @EnvironmentObject private var apiClient: APIClient
    @EnvironmentObject private var offlineManager: OfflineManager
    @EnvironmentObject private var playerManager: AudioPlayerManager
    @EnvironmentObject private var equalizer: EqualizerEngine

    @State private var showQueue: Bool = false
    @State private var selectedArtistForNav: ArtistItem? = nil
    @State private var showArtistPicker: Bool = false
    @State private var artistChoices: [String] = []
    @State private var showDevicesSheet: Bool = false
    @State private var showEqualizerSheet: Bool = false
    @State private var shareTarget: ShareTarget?

    private var track: Track? { playerManager.currentTrack }

    var body: some View {
        NavigationStack {
            ZStack {
                AuroraMeshBackground(palette: playerManager.activePalette, intensity: 0.78)
                    .equatable()

                if let track {
                    let isLiked = playerManager.isLiked(track)

                    VStack(spacing: 16) {
                        // Top header
                        HStack {
                            Button(action: onClose) {
                                Image(systemName: "chevron.down")
                                    .font(.system(size: 18, weight: .bold))
                                    .foregroundStyle(.white.opacity(0.88))
                                    .frame(width: 40, height: 40)
                                    .background(.ultraThinMaterial, in: Circle())
                            }
                            .accessibilityIdentifier("now_playing_close")

                            Spacer()

                            if let remote = playerManager.activeRemoteDevice {
                                Button {
                                    showDevicesSheet = true
                                } label: {
                                    HStack(spacing: 6) {
                                        Image(systemName: "desktopcomputer")
                                            .font(.system(size: 12, weight: .bold))
                                        Text(remote.name)
                                            .font(.system(size: 12, weight: .bold, design: .rounded))
                                            .lineLimit(1)
                                    }
                                    .foregroundStyle(HMColors.brandMint)
                                    .padding(.horizontal, 12)
                                    .padding(.vertical, 7)
                                    .background(HMColors.brandMint.opacity(0.16), in: Capsule())
                                    .overlay(Capsule().stroke(HMColors.brandMint.opacity(0.45), lineWidth: 1))
                                }
                                .buttonStyle(.plain)
                            } else {
                                QualityBadgePill(text: track.qualityLabel, uncensored: track.isUncensored)
                            }

                            Spacer()

                            HStack(spacing: 6) {
                                Button {
                                    shareTarget = .track(track)
                                } label: {
                                    Image(systemName: "paperplane")
                                        .font(.system(size: 14, weight: .semibold))
                                        .foregroundStyle(.white.opacity(0.9))
                                        .frame(width: 36, height: 36)
                                        .background(.ultraThinMaterial, in: Circle())
                                }
                                .accessibilityIdentifier("now_playing_share")

                                Button {
                                    showEqualizerSheet = true
                                } label: {
                                    Image(systemName: "slider.vertical.3")
                                        .font(.system(size: 15, weight: .semibold))
                                        .foregroundStyle(equalizer.enabled ? HMColors.brandMint : .white.opacity(0.9))
                                        .frame(width: 36, height: 36)
                                        .background(.ultraThinMaterial, in: Circle())
                                }
                                .accessibilityIdentifier("now_playing_equalizer")

                                Button {
                                    showDevicesSheet = true
                                } label: {
                                    Image(systemName: playerManager.activeRemoteDevice != nil ? "desktopcomputer" : "hifispeaker.2")
                                        .font(.system(size: 15, weight: .semibold))
                                        .foregroundStyle(playerManager.activeRemoteDevice != nil ? HMColors.brandMint : .white.opacity(0.9))
                                        .frame(width: 36, height: 36)
                                        .background(.ultraThinMaterial, in: Circle())
                                }
                                .accessibilityIdentifier("now_playing_devices")

                                Button {
                                    withAnimation(.spring(response: 0.35, dampingFraction: 0.85)) {
                                        showQueue.toggle()
                                    }
                                } label: {
                                    Image(systemName: showQueue ? "music.note" : "list.bullet")
                                        .font(.system(size: 15, weight: .semibold))
                                        .foregroundStyle(.white.opacity(0.9))
                                        .frame(width: 36, height: 36)
                                        .background(.ultraThinMaterial, in: Circle())
                                }
                            }
                        }
                        .padding(.top, 8)

                        if showQueue {
                            queueListView
                        } else {
                            Spacer(minLength: 2)

                            // Signature Spinning Vinyl + Glossy Sleeve Hero
                            VinylSleeveArtwork(
                                coverPath: track.coverProxyPath,
                                fingerprintKey: track.uniqueKey,
                                isPlaying: playerManager.isPlaying,
                                palette: playerManager.activePalette,
                                onImageLoaded: { img in
                                    playerManager.updatePalette(from: img)
                                }
                            )

                            // Signature 120 Hz live spectrum bar under artwork
                            LiveWaveformBars(
                                isPlaying: playerManager.isPlaying,
                                tint: playerManager.activePalette.accent,
                                barCount: 26
                            )
                            .padding(.top, 2)

                            if equalizer.djEffect != .normal {
                                Button {
                                    equalizer.setDJEffect(.normal)
                                    playerManager.showToast("🎛 DJ-режим сброшен: Оригинал")
                                } label: {
                                    HStack(spacing: 5) {
                                        Image(systemName: equalizer.djEffect.icon)
                                            .font(.system(size: 11, weight: .bold))
                                        Text("\(equalizer.djEffect.title) • сбросить")
                                            .font(.system(size: 11.5, weight: .bold, design: .rounded))
                                    }
                                    .foregroundStyle(HMColors.brandMint)
                                    .padding(.horizontal, 12)
                                    .padding(.vertical, 5)
                                    .background(HMColors.brandMint.opacity(0.16), in: Capsule())
                                }
                                .buttonStyle(.plain)
                            }

                            Spacer(minLength: 2)

                            // Title + Tappable Artist + 1-Tap Download & Heart
                            HStack(alignment: .center, spacing: 12) {
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(track.title)
                                        .font(.system(size: 20, weight: .bold, design: .rounded))
                                        .foregroundStyle(.white)
                                        .lineLimit(1)
                                        .minimumScaleFactor(0.82)

                                    Button {
                                        openArtist(for: track)
                                    } label: {
                                        HStack(spacing: 4) {
                                            Text(track.artist)
                                                .font(.system(size: 15, weight: .medium))
                                                .foregroundStyle(.white.opacity(0.76))
                                                .lineLimit(1)
                                                .minimumScaleFactor(0.85)
                                            Image(systemName: "chevron.right")
                                                .font(.system(size: 11, weight: .semibold))
                                                .foregroundStyle(.white.opacity(0.45))
                                        }
                                    }
                                    .buttonStyle(.plain)
                                }
                                Spacer()

                                let isSaved = offlineManager.isDownloaded(track.uniqueKey)
                                let isSaving = offlineManager.isDownloading(track.uniqueKey)
                                Button {
                                    Task {
                                        if isSaved {
                                            offlineManager.remove(fingerprint: track.uniqueKey)
                                            playerManager.showToast("Удалено из офлайна")
                                        } else {
                                            let ok = await offlineManager.download(track: track, apiClient: apiClient)
                                            if ok {
                                                playerManager.showToast("✓ Скачано на iPhone")
                                            }
                                        }
                                    }
                                } label: {
                                    Group {
                                        if isSaving {
                                            ProgressView().tint(.white)
                                        } else {
                                            Image(systemName: isSaved ? "arrow.down.circle.fill" : "arrow.down.circle")
                                                .font(.system(size: 22, weight: .semibold))
                                                .foregroundStyle(isSaved ? HMColors.brandMint : .white.opacity(0.75))
                                        }
                                    }
                                    .frame(width: 38, height: 38)
                                }

                                Button {
                                    playerManager.toggleLike(track)
                                } label: {
                                    Image(systemName: isLiked ? "heart.fill" : "heart")
                                        .font(.system(size: 26, weight: .bold))
                                        .foregroundStyle(isLiked ? HMColors.heartRed : .white.opacity(0.82))
                                        .scaleEffect(isLiked ? 1.14 : 1.0)
                                        .shadow(color: isLiked ? HMColors.heartRed.opacity(0.65) : .clear, radius: 10)
                                        .animation(.spring(response: 0.28, dampingFraction: 0.52), value: isLiked)
                                        .frame(width: 40, height: 40)
                                }
                                .accessibilityIdentifier("now_playing_like")
                            }

                            // Quick Artist & Album jump pills
                            HStack(spacing: 10) {
                                Button {
                                    openArtist(for: track)
                                } label: {
                                    HStack(spacing: 6) {
                                        Image(systemName: "music.mic")
                                            .font(.system(size: 11.5, weight: .semibold))
                                            .foregroundStyle(HMColors.brandCoral)
                                        Text("К артисту")
                                            .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                                            .lineLimit(1)
                                    }
                                    .foregroundStyle(.white.opacity(0.92))
                                    .padding(.horizontal, 12)
                                    .padding(.vertical, 8)
                                    .frame(maxWidth: .infinity)
                                    .liquidGlass(cornerRadius: 12)
                                }
                                .buttonStyle(.plain)
                                .accessibilityIdentifier("now_playing_artist_btn")

                                NavigationLink {
                                    ReleaseDetailView(trackForAlbum: track)
                                } label: {
                                    HStack(spacing: 6) {
                                        Image(systemName: "opticaldisc")
                                            .font(.system(size: 11.5, weight: .semibold))
                                            .foregroundStyle(HMColors.brandMint)
                                        Text(track.album.isEmpty ? "К альбому" : track.album)
                                            .font(.system(size: 12.5, weight: .semibold, design: .rounded))
                                            .lineLimit(1)
                                    }
                                    .foregroundStyle(.white.opacity(0.92))
                                    .padding(.horizontal, 12)
                                    .padding(.vertical, 8)
                                    .frame(maxWidth: .infinity)
                                    .liquidGlass(cornerRadius: 12)
                                }
                                .buttonStyle(.plain)
                                .accessibilityIdentifier("now_playing_album_btn")
                            }

                            // Decoupled Interactive Scrubbing Slider (only this view updates on 0.15s ticks)
                            NowPlayingScrubberView()

                            // Primary Transport Controls + Dislike/Wave
                            HStack(spacing: 34) {
                                Button {
                                    Task {
                                        await playerManager.dislikeAndSkip(track)
                                    }
                                } label: {
                                    Image(systemName: "hand.thumbsdown.fill")
                                        .font(.system(size: 20))
                                        .foregroundStyle(.white.opacity(0.68))
                                }

                                Button {
                                    Task { await playerManager.previousTrack() }
                                } label: {
                                    Image(systemName: "backward.fill")
                                        .font(.system(size: 28))
                                        .foregroundStyle(.white)
                                }

                                Button {
                                    playerManager.togglePlayPause()
                                } label: {
                                    ZStack {
                                        Circle()
                                            .fill(HMColors.brandGradient)
                                            .frame(width: 72, height: 72)
                                            .shadow(color: HMColors.brandCoral.opacity(0.45), radius: 18, y: 6)
                                        if playerManager.isBuffering && !playerManager.isPlaying {
                                            ProgressView().tint(.white)
                                        } else {
                                            Image(systemName: playerManager.isPlaying ? "pause.fill" : "play.fill")
                                                .font(.system(size: 28, weight: .bold))
                                                .foregroundStyle(.white)
                                                .offset(x: playerManager.isPlaying ? 0 : 2)
                                        }
                                    }
                                }

                                Button {
                                    Task { await playerManager.nextTrack() }
                                } label: {
                                    Image(systemName: "forward.fill")
                                        .font(.system(size: 28))
                                        .foregroundStyle(.white)
                                }

                                Button {
                                    Task {
                                        let ok = await playerManager.startWave(
                                            mode: "seed",
                                            seedArtist: track.artist,
                                            seedTitle: track.title
                                        )
                                        if ok {
                                            playerManager.showToast("🌊 Запустил волну по треку")
                                        }
                                    }
                                } label: {
                                    Image(systemName: "waveform.path.ecg")
                                        .font(.system(size: 20, weight: .semibold))
                                        .foregroundStyle(playerManager.activePalette.accent)
                                }
                            }
                            .padding(.bottom, 14)
                        }
                    }
                    .padding(.horizontal, 22)
                } else {
                    VStack(spacing: 16) {
                        HStack {
                            Button(action: onClose) {
                                Image(systemName: "chevron.down")
                                    .font(.system(size: 18, weight: .bold))
                                    .foregroundStyle(.white.opacity(0.88))
                                    .frame(width: 40, height: 40)
                                    .background(.ultraThinMaterial, in: Circle())
                            }
                            .accessibilityIdentifier("now_playing_close")
                            Spacer()
                            Button {
                                showDevicesSheet = true
                            } label: {
                                Image(systemName: playerManager.activeRemoteDevice != nil ? "desktopcomputer" : "hifispeaker.2")
                                    .font(.system(size: 16, weight: .semibold))
                                    .foregroundStyle(playerManager.activeRemoteDevice != nil ? HMColors.brandMint : .white.opacity(0.9))
                                    .frame(width: 40, height: 40)
                                    .background(.ultraThinMaterial, in: Circle())
                            }
                        }
                        .padding(.top, 8)

                        Spacer()
                        Text("Ничего не играет")
                            .font(.system(size: 16, weight: .semibold, design: .rounded))
                            .foregroundStyle(.white.opacity(0.7))
                        Spacer()
                    }
                    .padding(.horizontal, 22)
                }
            }
            .toolbar(.hidden, for: .navigationBar)
            .sheet(isPresented: $showDevicesSheet) {
                ConnectDeviceSheet()
            }
            .sheet(isPresented: $showEqualizerSheet) {
                EqualizerSheet()
            }
            .sheet(item: $shareTarget) { tgt in
                ShareSheet(target: tgt)
            }
            .navigationDestination(item: $selectedArtistForNav) { artist in
                ArtistDetailView(artist: artist)
            }
            .confirmationDialog("Выберите артиста", isPresented: $showArtistPicker, titleVisibility: .visible) {
                ForEach(artistChoices, id: \.self) { name in
                    Button(name) {
                        selectedArtistForNav = ArtistItem(
                            artistId: "0",
                            name: name,
                            nbFan: 0,
                            pictureUrl: "",
                            pictureProxyPath: ""
                        )
                    }
                }
                Button("Отмена", role: .cancel) {}
            }
        }
        .overlay(alignment: .top) {
            if let toast = playerManager.toastMessage {
                ToastBannerView(message: toast)
                    .padding(.top, 56)
                    .transition(.move(edge: .top).combined(with: .opacity))
                    .zIndex(50)
            }
        }
    }

    private func openArtist(for track: Track) {
        let parsed = track.parsedArtists
        if parsed.count > 1 {
            artistChoices = parsed
            showArtistPicker = true
        } else {
            let targetName = parsed.first ?? track.artist
            guard !targetName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
            selectedArtistForNav = ArtistItem(
                artistId: "0",
                name: targetName,
                nbFan: 0,
                pictureUrl: "",
                pictureProxyPath: ""
            )
        }
    }

    private var queueListView: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Очередь воспроизведения")
                .font(.system(size: 20, weight: .bold, design: .rounded))
                .foregroundStyle(.white)

            ScrollView(showsIndicators: false) {
                LazyVStack(spacing: 4) {
                    ForEach(playerManager.queue) { item in
                        let isCur = item.uniqueKey == playerManager.currentTrack?.uniqueKey
                        TrackRowView(
                            track: item,
                            isCurrent: isCur,
                            isPlaying: isCur && playerManager.isPlaying,
                            isLiked: playerManager.isLiked(item),
                            isDownloaded: offlineManager.isDownloaded(item.uniqueKey),
                            isDownloading: offlineManager.isDownloading(item.uniqueKey),
                            onTap: {
                                playerManager.play(track: item, in: playerManager.queue, waveMode: playerManager.activeWaveMode)
                            },
                            onToggleLike: {
                                playerManager.toggleLike(item)
                            },
                            onPlayNext: isCur ? nil : {
                                playerManager.playNext(item)
                            },
                            onShare: (apiClient.isConnected || apiClient.isPreviewMode) ? {
                                shareTarget = .track(item)
                            } : nil
                        )
                        .equatable()
                    }
                }
                .padding(12)
                .liquidGlass(cornerRadius: 20)
            }
        }
    }
}

private struct NowPlayingScrubberView: View {
    @EnvironmentObject private var playerManager: AudioPlayerManager
    @EnvironmentObject private var progressStore: PlaybackProgressStore

    @State private var isSeeking: Bool = false
    @State private var seekValue: Double = 0

    var body: some View {
        let shownTime = isSeeking ? seekValue : progressStore.currentTime
        let total = max(1, progressStore.duration)
        VStack(spacing: 6) {
            Slider(
                value: Binding(
                    get: { min(shownTime, total) },
                    set: { val in
                        isSeeking = true
                        seekValue = val
                    }
                ),
                in: 0...total,
                onEditingChanged: { editing in
                    if !editing {
                        playerManager.seek(to: seekValue)
                        isSeeking = false
                    }
                }
            )
            .tint(HMColors.brandCoral)

            HStack {
                Text(formatTime(shownTime))
                Spacer()
                Text("-" + formatTime(max(0, total - shownTime)))
            }
            .font(.system(size: 11, weight: .semibold, design: .monospaced))
            .foregroundStyle(.white.opacity(0.65))
        }
    }

    private func formatTime(_ secs: Double) -> String {
        let total = max(0, Int(secs.rounded()))
        return String(format: "%d:%02d", total / 60, total % 60)
    }
}
