import SwiftUI

struct HomeView: View {
    var isVisible: Bool = true
    let onOpenSettings: () -> Void
    let onOpenNowPlaying: () -> Void

    @EnvironmentObject private var apiClient: APIClient
    @EnvironmentObject private var offlineManager: OfflineManager
    @EnvironmentObject private var playerManager: AudioPlayerManager
    @EnvironmentObject private var equalizer: EqualizerEngine

    @State private var homePayload: HomePayload?
    @State private var releases: [ReleaseItem] = []
    @State private var selectedMode: String = "balance"
    @State private var isLoading: Bool = false
    @State private var errorMessage: String?
    @State private var showDevicesSheet: Bool = false
    @State private var showInboxSheet: Bool = false
    @State private var shareTarget: ShareTarget?

    private var activeWaveModes: [WaveMode] {
        homePayload?.waveModes ?? [
            WaveMode(id: "balance", title: "Поток", subtitle: "Умный баланс вкуса", accent: "crimson"),
            WaveMode(id: "balance:drive", title: "Драйв", subtitle: "Энергия и бас", accent: "orange"),
            WaveMode(id: "balance:chill", title: "Чилл", subtitle: "Спокойный грув", accent: "teal"),
            WaveMode(id: "balance:deep", title: "Ночь", subtitle: "Глубокая атмосфера", accent: "indigo"),
            WaveMode(id: "discovery", title: "Открытия", subtitle: "Свежие находки", accent: "violet"),
        ]
    }

    var body: some View {
        NavigationStack {
            ZStack {
                AuroraMeshBackground(
                    palette: playerManager.activePalette,
                    intensity: 0.45
                )
                .equatable()

                ScrollView(showsIndicators: false) {
                    VStack(alignment: .leading, spacing: 24) {
                        headerBar
                        WaveStageHeroCard(
                            modes: activeWaveModes,
                            selectedMode: $selectedMode,
                            stats: homePayload?.stats ?? apiClient.lastStats,
                            currentTrack: playerManager.currentTrack,
                            fallbackTrack: homePayload?.recent.first ?? homePayload?.favoritesPreview.first,
                            isPlayingAny: playerManager.isPlaying,
                            isPlayingWave: playerManager.isPlaying && playerManager.activeWaveMode != nil,
                            isLoadingWave: playerManager.isStartingWave,
                            isVisible: isVisible,
                            selectedDJEffect: equalizer.djEffect,
                            onStartWave: {
                                Task {
                                    let started = await playerManager.startWave(mode: selectedMode)
                                    if started || playerManager.currentTrack != nil {
                                        onOpenNowPlaying()
                                    }
                                }
                            },
                            onSelectVibe: { modeId in
                                withAnimation(.spring(response: 0.35, dampingFraction: 0.78)) {
                                    selectedMode = modeId
                                }
                                Task {
                                    await playerManager.startWave(mode: modeId)
                                }
                            },
                            onSelectDJEffect: { mode in
                                equalizer.setDJEffect(mode)
                                let haptic = UIImpactFeedbackGenerator(style: .light)
                                haptic.impactOccurred()
                                playerManager.showToast("🎛 DJ-режим: \(mode.title)")
                            },
                            onScratchDelta: { delta, vel in
                                playerManager.handleVinylScratch(deltaAngle: delta, angularVelocity: vel)
                            },
                            onScratchEnded: {
                                playerManager.endVinylScratch()
                            }
                        )

                        if let errorMessage {
                            errorBanner(errorMessage)
                        }

                        if !releases.isEmpty {
                            newReleasesSection(releases)
                        }

                        if let recent = homePayload?.recent, !recent.isEmpty {
                            recentSection(recent)
                        }

                        if let favs = homePayload?.favoritesPreview, !favs.isEmpty {
                            favoritesSection(favs)
                        }

                        if let artists = homePayload?.topArtists, !artists.isEmpty {
                            artistsSection(artists)
                        }
                    }
                    .padding(.horizontal, 18)
                    .padding(.top, 8)
                    .padding(.bottom, 150)
                }
                .refreshable {
                    await loadHome()
                }
            }
            .toolbar(.hidden, for: .navigationBar)
            .sheet(isPresented: $showDevicesSheet) {
                ConnectDeviceSheet()
            }
            .sheet(isPresented: $showInboxSheet) {
                InboxSheet()
            }
            .sheet(item: $shareTarget) { tgt in
                ShareSheet(target: tgt)
            }
            .task {
                await playerManager.refreshConnectDevices()
            }
            .task {
                await loadHome()
            }
            .onChange(of: apiClient.libraryRevision) { _, _ in
                Task { await loadHome() }
            }
            .onChange(of: apiClient.isConnected) { _, connected in
                if connected {
                    Task {
                        await loadHome()
                        await playerManager.refreshConnectDevices()
                    }
                }
            }
        }
    }

    private var headerBar: some View {
        HStack(alignment: .center, spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 8) {
                    Circle()
                        .fill(apiClient.isConnected ? HMColors.brandMint : Color.orange)
                        .frame(width: 8, height: 8)
                        .shadow(color: (apiClient.isConnected ? HMColors.brandMint : Color.orange).opacity(0.65), radius: 5)
                    Text(apiClient.isConnected ? "Моя музыка" : "Офлайн-режим")
                        .font(.system(size: 21, weight: .bold, design: .rounded))
                        .foregroundStyle(.white)
                        .lineLimit(1)
                        .minimumScaleFactor(0.85)
                }
                let stats = homePayload?.stats ?? apiClient.lastStats
                if apiClient.isConnected && stats.favoritesCount > 0 {
                    Text("\(stats.favoritesCount) любимых • \(stats.cachedTracks) в кэше")
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(HMColors.textSecondary)
                        .lineLimit(1)
                }
            }

            Spacer(minLength: 8)

            if apiClient.isConnected {
                Button {
                    showDevicesSheet = true
                } label: {
                    ZStack(alignment: .topTrailing) {
                        Image(systemName: playerManager.activeRemoteDevice != nil ? "desktopcomputer" : "hifispeaker.2")
                            .font(.system(size: 16, weight: .semibold))
                            .foregroundStyle(playerManager.activeRemoteDevice != nil ? HMColors.brandMint : .white)
                            .frame(width: 38, height: 38)
                            .background(.ultraThinMaterial, in: Circle())
                            .overlay(
                                Circle().stroke(
                                    playerManager.activeRemoteDevice != nil ? HMColors.brandMint.opacity(0.55) : HMColors.glassStroke,
                                    lineWidth: 0.9
                                )
                            )
                        if !playerManager.availableDevices.isEmpty {
                            Circle()
                                .fill(HMColors.brandMint)
                                .frame(width: 9, height: 9)
                                .overlay(Circle().stroke(Color.black, lineWidth: 1.2))
                                .offset(x: 1, y: -1)
                        }
                    }
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("home_devices_button")
            }

            if apiClient.isConnected || apiClient.isPreviewMode {
                Button {
                    showInboxSheet = true
                } label: {
                    let unseen = apiClient.lastStats.inboxUnseen
                    ZStack(alignment: .topTrailing) {
                        Image(systemName: "tray.and.arrow.down.fill")
                            .font(.system(size: 16, weight: .semibold))
                            .foregroundStyle(unseen > 0 ? HMColors.brandCoral : .white)
                            .frame(width: 38, height: 38)
                            .background(.ultraThinMaterial, in: Circle())
                            .overlay(
                                Circle().stroke(
                                    unseen > 0 ? HMColors.brandCoral.opacity(0.6) : HMColors.glassStroke,
                                    lineWidth: 0.9
                                )
                            )
                        if unseen > 0 {
                            Text("\(min(unseen, 9))")
                                .font(.system(size: 9.5, weight: .heavy, design: .rounded))
                                .foregroundStyle(.white)
                                .frame(width: 16, height: 16)
                                .background(HMColors.brandCoral, in: Circle())
                                .offset(x: 3, y: -3)
                        }
                    }
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("home_inbox_button")
            }

            Button(action: onOpenSettings) {
                Image(systemName: "person.crop.circle")
                    .font(.system(size: 18, weight: .semibold))
                    .foregroundStyle(.white)
                    .frame(width: 38, height: 38)
                    .background(.ultraThinMaterial, in: Circle())
                    .overlay(Circle().stroke(HMColors.glassStroke, lineWidth: 0.8))
            }
            .accessibilityIdentifier("settings_button")
        }
    }

    private func newReleasesSection(_ items: [ReleaseItem]) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .firstTextBaseline) {
                Text("Новые релизы")
                    .font(.system(size: 20, weight: .bold, design: .rounded))
                    .foregroundStyle(.white)
                Spacer()
                Text("Ежедневно")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(HMColors.textSecondary)
            }

            ScrollView(.horizontal, showsIndicators: false) {
                LazyHStack(spacing: 14) {
                    ForEach(items) { rel in
                        NavigationLink {
                            ReleaseDetailView(release: rel)
                        } label: {
                            NewReleaseCard(release: rel)
                        }
                        .buttonStyle(.plain)
                    }
                }
            }
        }
    }

    private func errorBanner(_ msg: String) -> some View {
        HStack(spacing: 10) {
            Image(systemName: "wifi.exclamationmark")
                .foregroundStyle(.orange)
            Text(msg.isEmpty ? "Нет связи с медиатекой" : msg)
                .font(.system(size: 13))
                .foregroundStyle(.white.opacity(0.88))
            Spacer()
            Button("Повторить") {
                Task { await loadHome() }
            }
            .font(.system(size: 12, weight: .semibold))
            .foregroundStyle(HMColors.brandCoral)
        }
        .padding(12)
        .liquidGlass(cornerRadius: 16)
    }

    private func recentSection(_ tracks: [Track]) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Недавно слушал")
                .font(.system(size: 20, weight: .bold, design: .rounded))
                .foregroundStyle(.white)

            ScrollView(.horizontal, showsIndicators: false) {
                LazyHStack(spacing: 14) {
                    ForEach(tracks) { track in
                        EditorialCoverCard(
                            track: track,
                            isCurrent: playerManager.currentTrack?.uniqueKey == track.uniqueKey,
                            isLiked: playerManager.isLiked(track),
                            isDownloaded: offlineManager.isDownloaded(track.uniqueKey),
                            onTap: {
                                if !apiClient.isConnected && !apiClient.isPreviewMode {
                                    if offlineManager.isDownloaded(track.uniqueKey) {
                                        let dl = tracks.filter { offlineManager.isDownloaded($0.uniqueKey) }
                                        playerManager.play(track: track, in: dl.isEmpty ? [track] : dl)
                                    } else {
                                        playerManager.showToast("Трек не скачан для офлайн-режима")
                                    }
                                } else {
                                    playerManager.play(track: track, in: tracks)
                                }
                            },
                            onPlayNext: {
                                if !apiClient.isConnected && !apiClient.isPreviewMode && !offlineManager.isDownloaded(track.uniqueKey) {
                                    playerManager.showToast("Трек не скачан для офлайн-режима")
                                } else {
                                    playerManager.playNext(track)
                                }
                            },
                            onToggleLike: {
                                playerManager.toggleLike(track)
                            },
                            onDownload: (apiClient.isConnected || apiClient.isPreviewMode) ? {
                                Task { await offlineManager.download(track: track, apiClient: apiClient) }
                            } : nil,
                            onShare: (apiClient.isConnected || apiClient.isPreviewMode) ? {
                                shareTarget = .track(track)
                            } : nil
                        )
                    }
                }
            }
        }
    }

    private func favoritesSection(_ tracks: [Track]) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("Любимые треки")
                    .font(.system(size: 20, weight: .bold, design: .rounded))
                    .foregroundStyle(.white)
                Spacer()
                Text("Сначала новые")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(HMColors.textSecondary)
            }

            LazyVStack(spacing: 2) {
                ForEach(tracks.prefix(6)) { track in
                    let isCur = playerManager.currentTrack?.uniqueKey == track.uniqueKey
                    TrackRowView(
                        track: track,
                        isCurrent: isCur,
                        isPlaying: isCur && playerManager.isPlaying,
                        isLiked: playerManager.isLiked(track),
                        isDownloaded: offlineManager.isDownloaded(track.uniqueKey),
                        isDownloading: offlineManager.isDownloading(track.uniqueKey),
                        onTap: {
                            if !apiClient.isConnected && !apiClient.isPreviewMode {
                                if offlineManager.isDownloaded(track.uniqueKey) {
                                    let dl = tracks.filter { offlineManager.isDownloaded($0.uniqueKey) }
                                    playerManager.play(track: track, in: dl.isEmpty ? [track] : dl)
                                } else {
                                    playerManager.showToast("Трек не скачан для офлайн-режима")
                                }
                            } else {
                                playerManager.play(track: track, in: tracks)
                            }
                        },
                        onToggleLike: {
                            playerManager.toggleLike(track)
                        },
                        onPlayNext: {
                            if !apiClient.isConnected && !apiClient.isPreviewMode && !offlineManager.isDownloaded(track.uniqueKey) {
                                playerManager.showToast("Трек не скачан для офлайн-режима")
                            } else {
                                playerManager.playNext(track)
                            }
                        },
                        onDownload: {
                            Task { await offlineManager.download(track: track, apiClient: apiClient) }
                        },
                        onShare: (apiClient.isConnected || apiClient.isPreviewMode) ? {
                            shareTarget = .track(track)
                        } : nil
                    )
                    .equatable()
                }
            }
            .padding(12)
            .liquidGlass(cornerRadius: 22)
        }
    }

    private func artistsSection(_ artists: [ArtistItem]) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Твои артисты")
                .font(.system(size: 20, weight: .bold, design: .rounded))
                .foregroundStyle(.white)

            ScrollView(.horizontal, showsIndicators: false) {
                LazyHStack(spacing: 14) {
                    ForEach(artists) { artist in
                        NavigationLink {
                            ArtistDetailView(artist: artist)
                        } label: {
                            VStack(spacing: 8) {
                                TrackArtworkView(
                                    pathOrName: artist.pictureProxyPath,
                                    cornerRadius: 48,
                                    isCircular: true
                                )
                                .frame(width: 92, height: 92)

                                Text(artist.name)
                                    .font(.system(size: 13, weight: .semibold))
                                    .foregroundStyle(.white)
                                    .lineLimit(1)
                            }
                            .frame(width: 96)
                        }
                        .buttonStyle(.plain)
                    }
                }
            }
        }
    }

    private func loadHome() async {
        guard apiClient.isAuthenticated || apiClient.isPreviewMode else { return }
        if homePayload == nil, let cached = apiClient.loadCachedHome() {
            playerManager.syncLikedState(from: cached.recent + cached.favoritesPreview)
            self.homePayload = cached
            if let cachedRels = cached.newReleases, !cachedRels.isEmpty {
                self.releases = cachedRels
            }
        }
        isLoading = homePayload == nil
        defer { isLoading = false }
        do {
            let payload = try await apiClient.fetchHome()
            playerManager.syncLikedState(from: payload.recent + payload.favoritesPreview)
            self.homePayload = payload
            if let nr = payload.newReleases, !nr.isEmpty {
                self.releases = nr
            } else {
                Task {
                    if let relResp = try? await apiClient.fetchReleases() {
                        self.releases = relResp.releases
                    }
                }
            }
            self.errorMessage = nil
            apiClient.saveCachedHome(payload)
            Task {
                await apiClient.prefetchTracks(Array(payload.recent.prefix(2)))
            }
        } catch {
            if homePayload == nil {
                self.errorMessage = error.localizedDescription
            }
        }
    }
}

/// Square release cover card with Russian album/single type tag and release date pill.
struct NewReleaseCard: View {
    let release: ReleaseItem

    var body: some View {
        VStack(alignment: .leading, spacing: 7) {
            ZStack(alignment: .topLeading) {
                TrackArtworkView(
                    pathOrName: release.coverProxyPath,
                    cornerRadius: 18,
                    maxPixelSize: 400
                )
                .frame(width: 154, height: 154)

                LinearGradient(
                    colors: [Color.black.opacity(0.45), .clear, Color.black.opacity(0.32)],
                    startPoint: .top,
                    endPoint: .bottom
                )
                .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))

                HStack(spacing: 4) {
                    Text(release.recordTypeBadge)
                        .font(.system(size: 9.5, weight: .bold, design: .rounded))
                        .foregroundStyle(.white)
                        .padding(.horizontal, 7)
                        .padding(.vertical, 3)
                        .background(Color(red: 0.08, green: 0.09, blue: 0.13).opacity(0.76), in: Capsule())

                    Spacer(minLength: 2)

                    Text(release.formattedReleaseDate)
                        .font(.system(size: 9.5, weight: .semibold, design: .rounded))
                        .foregroundStyle(HMColors.brandMint)
                        .padding(.horizontal, 7)
                        .padding(.vertical, 3)
                        .background(Color.black.opacity(0.55), in: Capsule())
                }
                .padding(8)
            }
            .frame(width: 154, height: 154)
            .overlay(
                RoundedRectangle(cornerRadius: 18, style: .continuous)
                    .stroke(Color.white.opacity(0.16), lineWidth: 0.9)
            )

            VStack(alignment: .leading, spacing: 2) {
                Text(release.title)
                    .font(.system(size: 13.5, weight: .bold, design: .rounded))
                    .foregroundStyle(.white)
                    .lineLimit(1)
                Text(release.artist)
                    .font(.system(size: 11.5, weight: .medium))
                    .foregroundStyle(HMColors.textSecondary)
                    .lineLimit(1)
            }
            .frame(width: 154, alignment: .leading)
        }
    }
}

/// Editorial cinematic cover card for Recent section (full-bleed artwork + dark scrim + embedded title/play pill).
struct EditorialCoverCard: View {
    let track: Track
    var isCurrent: Bool = false
    var isLiked: Bool = false
    var isDownloaded: Bool = false
    let onTap: () -> Void
    var onPlayNext: (() -> Void)? = nil
    var onToggleLike: (() -> Void)? = nil
    var onDownload: (() -> Void)? = nil
    var onShare: (() -> Void)? = nil

    var body: some View {
        ZStack(alignment: .topTrailing) {
            Button(action: onTap) {
                ZStack(alignment: .bottom) {
                    TrackArtworkView(
                        pathOrName: track.coverProxyPath,
                        fingerprintKey: track.uniqueKey,
                        cornerRadius: 22,
                        maxPixelSize: 450
                    )
                    .frame(width: 168, height: 196)

                    LinearGradient(
                        colors: [.clear, .clear, Color.black.opacity(0.62), Color.black.opacity(0.92)],
                        startPoint: .top,
                        endPoint: .bottom
                    )
                    .clipShape(RoundedRectangle(cornerRadius: 22, style: .continuous))

                    VStack {
                        HStack {
                            Text(track.bitrateKbps > 0 ? "\(track.bitrateKbps)k" : "320k")
                                .font(.system(size: 10, weight: .bold, design: .rounded))
                                .foregroundStyle(.white.opacity(0.92))
                                .padding(.horizontal, 8)
                                .padding(.vertical, 3)
                                .background(Color(red: 0.08, green: 0.09, blue: 0.13).opacity(0.80), in: Capsule())
                            Spacer()
                        }
                        Spacer()
                        HStack(alignment: .bottom, spacing: 8) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(track.title)
                                    .font(.system(size: 14, weight: .bold, design: .rounded))
                                    .foregroundStyle(.white)
                                    .lineLimit(1)
                                Text(track.artist)
                                    .font(.system(size: 11, weight: .medium))
                                    .foregroundStyle(.white.opacity(0.75))
                                    .lineLimit(1)
                            }
                            Spacer(minLength: 2)
                            Image(systemName: "play.fill")
                                .font(.system(size: 11, weight: .bold))
                                .foregroundStyle(.white)
                                .frame(width: 28, height: 28)
                                .background(HMColors.brandGradient, in: Circle())
                        }
                    }
                    .padding(12)
                }
                .frame(width: 168, height: 196)
                .overlay(
                    RoundedRectangle(cornerRadius: 22, style: .continuous)
                        .stroke(Color.white.opacity(0.16), lineWidth: 0.9)
                )
            }
            .buttonStyle(.plain)

            if let onPlayNext, !isCurrent {
                Button(action: onPlayNext) {
                    Image(systemName: "text.line.first.and.arrowtriangle.forward")
                        .font(.system(size: 11.5, weight: .bold))
                        .foregroundStyle(.white.opacity(0.94))
                        .frame(width: 28, height: 28)
                        .background(Color(red: 0.08, green: 0.09, blue: 0.13).opacity(0.82), in: Circle())
                        .overlay(Circle().stroke(Color.white.opacity(0.22), lineWidth: 0.8))
                }
                .buttonStyle(.plain)
                .padding(9)
                .accessibilityLabel("Играть далее")
            }
        }
        .contextMenu {
            if let onPlayNext {
                Button {
                    onPlayNext()
                } label: {
                    Label("Играть далее", systemImage: "text.line.first.and.arrowtriangle.forward")
                }
            }
            if let onShare {
                Button {
                    onShare()
                } label: {
                    Label("Поделиться с другом", systemImage: "paperplane")
                }
            }
            if let onToggleLike {
                Button {
                    onToggleLike()
                } label: {
                    Label(isLiked ? "Убрать из Любимых" : "В Любимые", systemImage: isLiked ? "heart.slash" : "heart")
                }
            }
            if let onDownload, !isDownloaded {
                Button {
                    onDownload()
                } label: {
                    Label("Скачать офлайн", systemImage: "arrow.down.circle")
                }
            }
        }
    }
}

/// Flagship centerpiece "Моя Волна" hero card with animated liquid plasma glow and vinyl cover disc.
struct WaveStageHeroCard: View {
    let modes: [WaveMode]
    @Binding var selectedMode: String
    let stats: LibraryStats
    let currentTrack: Track?
    let fallbackTrack: Track?
    let isPlayingAny: Bool
    let isPlayingWave: Bool
    var isLoadingWave: Bool = false
    var isVisible: Bool = true
    var selectedDJEffect: DJEffectMode = .normal
    let onStartWave: () -> Void
    let onSelectVibe: (String) -> Void
    var onSelectDJEffect: ((DJEffectMode) -> Void)? = nil
    var onScratchDelta: ((Double, Double) -> Void)? = nil
    var onScratchEnded: (() -> Void)? = nil

    @State private var manualAngle: Double = 0
    @State private var isDraggingVinyl: Bool = false
    @State private var lastTouchAngle: Double?
    @State private var lastTouchTime: Date = Date()

    private var currentMode: WaveMode {
        modes.first(where: { $0.id == selectedMode }) ?? modes[0]
    }

    private var displayTrack: Track? {
        currentTrack ?? fallbackTrack
    }

    private var accent: Color { waveAccentColor(currentMode.accent) }
    private var secondary: Color { waveSecondaryColor(currentMode.accent) }

    var body: some View {
        VStack(spacing: 14) {
            HStack(spacing: 8) {
                HStack(spacing: 5) {
                    Image(systemName: "sparkles")
                        .font(.system(size: 10, weight: .bold))
                    Text("ПОТОК")
                        .font(.system(size: 10, weight: .heavy, design: .rounded))
                        .tracking(0.6)
                }
                .foregroundStyle(accent)
                .padding(.horizontal, 9)
                .padding(.vertical, 5)
                .background(accent.opacity(0.16), in: Capsule())
                .overlay(Capsule().stroke(accent.opacity(0.45), lineWidth: 0.8))
                .lineLimit(1)

                Spacer(minLength: 4)

                Text("\(stats.favoritesCount) ❤️ • \(stats.cachedTracks)")
                    .font(.system(size: 10.5, weight: .semibold, design: .rounded))
                    .foregroundStyle(.white.opacity(0.76))
                    .lineLimit(1)
                    .minimumScaleFactor(0.82)
                    .padding(.horizontal, 9)
                    .padding(.vertical, 5)
                    .background(Color.white.opacity(0.08), in: Capsule())
            }

            Button(action: onStartWave) {
                WaveVinylOrb(
                    coverPath: displayTrack?.coverProxyPath ?? "",
                    fingerprintKey: displayTrack?.uniqueKey ?? "",
                    accent: accent,
                    secondary: secondary,
                    accentKey: currentMode.accent,
                    isPlaying: isPlayingAny || isPlayingWave,
                    isLoading: isLoadingWave,
                    isVisible: isVisible,
                    size: 162,
                    spinSpeed: 30 * Double(selectedDJEffect.rate),
                    manualAngleRadians: manualAngle,
                    isManualDragging: isDraggingVinyl
                )
                .frame(width: 204, height: 180)
            }
            .buttonStyle(.plain)
            .simultaneousGesture(
                LongPressGesture(minimumDuration: 0.14)
                    .sequenced(before: DragGesture(minimumDistance: 0, coordinateSpace: .local))
                    .onChanged { value in
                        switch value {
                        case .second(true, let dragOpt):
                            if !isDraggingVinyl {
                                isDraggingVinyl = true
                                let haptic = UIImpactFeedbackGenerator(style: .medium)
                                haptic.impactOccurred()
                            }
                            guard let drag = dragOpt else { return }
                            let cx: CGFloat = 102
                            let cy: CGFloat = 90
                            let angle = atan2(Double(drag.location.y - cy), Double(drag.location.x - cx))
                            let now = Date()
                            if let prev = lastTouchAngle {
                                var delta = angle - prev
                                if delta > Double.pi { delta -= 2 * Double.pi }
                                if delta < -Double.pi { delta += 2 * Double.pi }
                                let dt = max(0.008, now.timeIntervalSince(lastTouchTime))
                                manualAngle += delta
                                lastTouchAngle = angle
                                lastTouchTime = now
                                onScratchDelta?(delta, delta / dt)
                            } else {
                                lastTouchAngle = angle
                                lastTouchTime = now
                            }
                        default:
                            break
                        }
                    }
                    .onEnded { _ in
                        if isDraggingVinyl {
                            isDraggingVinyl = false
                            lastTouchAngle = nil
                            onScratchEnded?()
                        }
                    }
            )
            .accessibilityIdentifier("wave_play_button")

            VStack(spacing: 4) {
                Text("Моя Волна")
                    .font(.system(size: 23, weight: .bold, design: .rounded))
                    .foregroundStyle(.white)
                    .lineLimit(1)
                    .minimumScaleFactor(0.85)

                if isDraggingVinyl {
                    Text("🎛 DJ-скретч — крути диск!")
                        .font(.system(size: 13, weight: .bold))
                        .foregroundStyle(HMColors.brandMint)
                        .lineLimit(1)
                        .padding(.horizontal, 8)
                } else if isLoadingWave {
                    Text("Подбираю поток...")
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(.white.opacity(0.76))
                        .lineLimit(1)
                        .minimumScaleFactor(0.82)
                        .padding(.horizontal, 8)
                } else if let tr = currentTrack {
                    Text("\(tr.title) • \(tr.artist)")
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(.white.opacity(0.76))
                        .lineLimit(1)
                        .minimumScaleFactor(0.82)
                        .padding(.horizontal, 8)
                } else {
                    Text(currentMode.subtitle)
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(.white.opacity(0.74))
                        .lineLimit(1)
                        .minimumScaleFactor(0.82)
                        .padding(.horizontal, 8)
                }
            }

            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 7) {
                    ForEach(modes) { mode in
                        let isSelected = mode.id == selectedMode
                        let c = waveAccentColor(mode.accent)
                        Button {
                            onSelectVibe(mode.id)
                        } label: {
                            HStack(spacing: 5) {
                                Image(systemName: waveModeSymbol(mode.id))
                                    .font(.system(size: 11, weight: .bold))
                                    .foregroundStyle(isSelected ? .white : c)
                                Text(mode.title)
                                    .font(.system(size: 12, weight: .semibold))
                                    .lineLimit(1)
                            }
                            .foregroundStyle(isSelected ? .white : .white.opacity(0.82))
                            .padding(.horizontal, 12)
                            .padding(.vertical, 8)
                            .background(
                                Capsule().fill(isSelected ? c.opacity(0.42) : Color.white.opacity(0.08))
                            )
                            .overlay(
                                Capsule().stroke(isSelected ? c.opacity(0.92) : Color.white.opacity(0.14), lineWidth: 1)
                            )
                        }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier("vibe_\(mode.id)")
                    }
                }
                .padding(.horizontal, 2)
            }

            if let onSelectDJEffect {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 6) {
                        HStack(spacing: 4) {
                            Image(systemName: "record.circle")
                                .font(.system(size: 10, weight: .bold))
                            Text("DJ")
                                .font(.system(size: 10, weight: .heavy, design: .rounded))
                        }
                        .foregroundStyle(.white.opacity(0.55))
                        .padding(.trailing, 2)

                        ForEach(DJEffectMode.allCases) { eff in
                            let active = eff == selectedDJEffect
                            Button {
                                onSelectDJEffect(eff)
                            } label: {
                                HStack(spacing: 4) {
                                    Image(systemName: eff.icon)
                                        .font(.system(size: 10, weight: .bold))
                                    Text(eff.shortTitle)
                                        .font(.system(size: 11, weight: .semibold, design: .rounded))
                                }
                                .foregroundStyle(active ? .white : .white.opacity(0.76))
                                .padding(.horizontal, 10)
                                .padding(.vertical, 6)
                                .background(
                                    Capsule().fill(active ? HMColors.brandMint.opacity(0.32) : Color.white.opacity(0.06))
                                )
                                .overlay(
                                    Capsule().stroke(active ? HMColors.brandMint.opacity(0.8) : Color.white.opacity(0.12), lineWidth: 0.9)
                                )
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    .padding(.horizontal, 2)
                }
            }
        }
        .padding(16)
        .background {
            ZStack {
                LinearGradient(
                    colors: [
                        Color(red: 0.08, green: 0.07, blue: 0.13),
                        Color(red: 0.05, green: 0.05, blue: 0.08)
                    ],
                    startPoint: .top,
                    endPoint: .bottom
                )

                Circle()
                    .fill(
                        RadialGradient(
                            colors: [accent.opacity(0.32), accent.opacity(0.10), .clear],
                            center: .center,
                            startRadius: 8,
                            endRadius: 155
                        )
                    )
                    .frame(width: 310, height: 310)
                    .offset(x: -45, y: -45)

                Circle()
                    .fill(
                        RadialGradient(
                            colors: [secondary.opacity(0.34), secondary.opacity(0.10), .clear],
                            center: .center,
                            startRadius: 8,
                            endRadius: 145
                        )
                    )
                    .frame(width: 290, height: 290)
                    .offset(x: 55, y: 35)
            }
            .drawingGroup(opaque: true)
            .allowsHitTesting(false)
        }
        .clipShape(RoundedRectangle(cornerRadius: 28, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 28, style: .continuous)
                .stroke(
                    LinearGradient(
                        colors: [accent.opacity(0.55), Color.white.opacity(0.16), secondary.opacity(0.45)],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    ),
                    lineWidth: 1.1
                )
        )
        .animation(.easeInOut(duration: 0.35), value: selectedMode)
    }
}
