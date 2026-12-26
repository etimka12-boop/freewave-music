import SwiftUI

struct LibraryView: View {
    @EnvironmentObject private var apiClient: APIClient
    @EnvironmentObject private var offlineManager: OfflineManager
    @EnvironmentObject private var playerManager: AudioPlayerManager

    @State private var playlists: [PlaylistSummary] = []
    @State private var filterOfflineOnly: Bool = false
    @State private var showImportSheet: Bool = false

    private var favoritesPlaylist: PlaylistSummary {
        playlists.first(where: { $0.source == "favorites" })
            ?? PlaylistSummary(
                id: 0,
                title: "❤️ Любимые",
                source: "favorites",
                totalCount: apiClient.lastStats.favoritesCount,
                covers: []
            )
    }

    var body: some View {
        NavigationStack {
            ZStack {
                AuroraMeshBackground(palette: playerManager.activePalette, intensity: 0.30)
                    .equatable()

                ScrollView(showsIndicators: false) {
                    VStack(alignment: .leading, spacing: 20) {
                        HStack {
                            Text("Медиатека")
                                .font(.system(size: 28, weight: .bold, design: .rounded))
                                .foregroundStyle(.white)
                                .lineLimit(1)
                                .minimumScaleFactor(0.8)
                            Spacer()
                            if apiClient.isConnected || apiClient.isPreviewMode {
                                Button {
                                    showImportSheet = true
                                } label: {
                                    Image(systemName: "plus.circle.fill")
                                        .font(.system(size: 22, weight: .semibold))
                                        .foregroundStyle(HMColors.brandCoral)
                                }
                                .buttonStyle(.plain)
                                .accessibilityIdentifier("library_import_button")
                            }
                            Picker("Фильтр", selection: $filterOfflineOnly) {
                                Text("Все").tag(false)
                                Text("Офлайн").tag(true)
                            }
                            .pickerStyle(.segmented)
                            .frame(width: 146)
                        }

                        BatchDownloadBanner()

                        if filterOfflineOnly {
                            offlineSection
                        } else {
                            favoritesHeroCard
                            playlistsGrid
                        }
                    }
                    .padding(.horizontal, 18)
                    .padding(.top, 8)
                    .padding(.bottom, 150)
                }
                .refreshable {
                    await loadPlaylists()
                }
            }
            .toolbar(.hidden, for: .navigationBar)
            .sheet(isPresented: $showImportSheet) {
                ImportPlaylistSheet()
            }
            .task {
                await loadPlaylists()
            }
            .onChange(of: apiClient.libraryRevision) { _, _ in
                Task { await loadPlaylists() }
            }
            .onChange(of: apiClient.isConnected) { _, connected in
                if connected {
                    Task { await loadPlaylists() }
                }
            }
        }
    }

    private var displayedPlaylists: [PlaylistSummary] {
        var result = playlists.filter { $0.source != "favorites" }
        let existingIds = Set(result.map(\.id))
        for rec in offlineManager.offlinePlaylists where rec.source != "favorites" && !existingIds.contains(rec.id) {
            result.append(rec.toSummary())
        }
        return result
    }

    private var favoritesHeroCard: some View {
        let favPl = favoritesPlaylist
        let isDownloadingFavs = offlineManager.batchTitle == favPl.title
        let offlineFavCount = offlineManager.offlineFavoritesCount
        let subtitleText: String = if !apiClient.isConnected && !apiClient.isPreviewMode {
            offlineFavCount > 0 ? "\(offlineFavCount) треков офлайн" : "\(favPl.totalCount) треков • Офлайн"
        } else if offlineFavCount > 0 {
            "\(max(favPl.totalCount, offlineFavCount)) треков • \(offlineFavCount) офлайн"
        } else {
            "\(favPl.totalCount) треков • Синхронно"
        }
        return HStack(spacing: 12) {
            NavigationLink {
                PlaylistDetailView(playlist: favPl, isFavoritesEndpoint: true)
            } label: {
                HStack(spacing: 16) {
                    ZStack {
                        HMColors.brandGradient
                        Image(systemName: "heart.fill")
                            .font(.system(size: 30, weight: .bold))
                            .foregroundStyle(.white)
                    }
                    .frame(width: 72, height: 72)
                    .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))

                    VStack(alignment: .leading, spacing: 4) {
                        Text("Любимые треки")
                            .font(.system(size: 17.5, weight: .bold, design: .rounded))
                            .foregroundStyle(.white)
                            .lineLimit(1)
                            .minimumScaleFactor(0.85)
                        Text(subtitleText)
                            .font(.system(size: 12.5))
                            .foregroundStyle(HMColors.textSecondary)
                            .lineLimit(1)
                            .minimumScaleFactor(0.85)
                    }
                    Spacer()
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("favorites_card")

            Button {
                if isDownloadingFavs {
                    offlineManager.cancelBatch()
                } else if !apiClient.isConnected && !apiClient.isPreviewMode {
                    playerManager.showToast("Скачивание доступно при подключении к сети")
                } else {
                    offlineManager.downloadPlaylist(
                        playlist: favPl,
                        isFavorites: true,
                        apiClient: apiClient
                    ) { count in
                        playerManager.showToast("✓ Скачано \(count) любимых треков")
                    }
                }
            } label: {
                ZStack {
                    Circle()
                        .fill(Color.white.opacity(0.10))
                        .frame(width: 40, height: 40)
                    if isDownloadingFavs {
                        ProgressView().tint(HMColors.brandCoral).scaleEffect(0.85)
                    } else {
                        Image(systemName: "arrow.down.circle.fill")
                            .font(.system(size: 22))
                            .foregroundStyle(HMColors.brandCoral)
                    }
                }
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("favorites_download_all")
        }
        .padding(14)
        .liquidGlass(cornerRadius: 22)
    }

    private var playlistsGrid: some View {
        let nonFavs = displayedPlaylists
        let columns = [GridItem(.flexible(), spacing: 14), GridItem(.flexible(), spacing: 16)]

        return VStack(alignment: .leading, spacing: 12) {
            Text("Плейлисты")
                .font(.system(size: 20, weight: .bold, design: .rounded))
                .foregroundStyle(.white)

            LazyVGrid(columns: columns, spacing: 18) {
                ForEach(nonFavs) { pl in
                    NavigationLink {
                        PlaylistDetailView(playlist: pl, isFavoritesEndpoint: false)
                    } label: {
                        StackedPlaylistCard(playlist: pl)
                    }
                    .buttonStyle(.plain)
                }
            }
        }
    }

    private var offlineSection: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Text("Скачано на iPhone")
                    .font(.system(size: 18, weight: .bold))
                    .foregroundStyle(.white)
                Spacer()
                Text(offlineManager.formattedTotalSize)
                    .font(.system(size: 13, weight: .medium))
                    .foregroundStyle(HMColors.textSecondary)
            }

            if !offlineManager.offlinePlaylists.isEmpty {
                VStack(alignment: .leading, spacing: 10) {
                    Text("Офлайн-плейлисты")
                        .font(.system(size: 15, weight: .semibold))
                        .foregroundStyle(HMColors.textSecondary)

                    ForEach(offlineManager.offlinePlaylists) { rec in
                        let savedTracks = offlineManager.tracksForOfflinePlaylist(rec)
                        NavigationLink {
                            PlaylistDetailView(
                                playlist: rec.toSummary(),
                                isFavoritesEndpoint: rec.source == "favorites",
                                offlineTracks: savedTracks
                            )
                        } label: {
                            HStack(spacing: 12) {
                                PlaylistGridCover(covers: rec.covers, source: rec.source)
                                    .frame(width: 56, height: 56)
                                VStack(alignment: .leading, spacing: 3) {
                                    Text(rec.title)
                                        .font(.system(size: 16, weight: .semibold))
                                        .foregroundStyle(.white)
                                        .lineLimit(1)
                                    Text("\(savedTracks.count) треков офлайн")
                                        .font(.system(size: 12))
                                        .foregroundStyle(HMColors.textSecondary)
                                }
                                Spacer()
                                Image(systemName: "chevron.right")
                                    .foregroundStyle(.white.opacity(0.45))
                            }
                            .padding(12)
                            .liquidGlass(cornerRadius: 18)
                        }
                        .buttonStyle(.plain)
                    }
                }
            }

            if offlineManager.downloadedTracks.isEmpty {
                VStack(spacing: 10) {
                    Image(systemName: "arrow.down.circle")
                        .font(.system(size: 36))
                        .foregroundStyle(.white.opacity(0.4))
                    Text("Пока нет скачанных треков")
                        .font(.system(size: 15, weight: .semibold))
                        .foregroundStyle(.white)
                    Text("Нажми ↓ рядом с любимыми, плейлистом или треком, чтобы слушать без интернета")
                        .font(.system(size: 13))
                        .foregroundStyle(HMColors.textSecondary)
                        .multilineTextAlignment(.center)
                }
                .frame(maxWidth: .infinity)
                .padding(28)
                .liquidGlass(cornerRadius: 20)
            } else {
                VStack(alignment: .leading, spacing: 8) {
                    Text("Треки в памяти (\(offlineManager.downloadedTracks.count))")
                        .font(.system(size: 15, weight: .semibold))
                        .foregroundStyle(HMColors.textSecondary)

                    LazyVStack(spacing: 2) {
                        ForEach(offlineManager.downloadedTracks) { track in
                            let isCur = playerManager.currentTrack?.uniqueKey == track.uniqueKey
                            TrackRowView(
                                track: track,
                                isCurrent: isCur,
                                isPlaying: isCur && playerManager.isPlaying,
                                isLiked: playerManager.isLiked(track),
                                isDownloaded: true,
                                onTap: {
                                    playerManager.play(track: track, in: offlineManager.downloadedTracks)
                                },
                                onToggleLike: {
                                    playerManager.toggleLike(track)
                                },
                                onPlayNext: {
                                    playerManager.playNext(track)
                                }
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

    private func loadPlaylists() async {
        guard apiClient.isAuthenticated || apiClient.isPreviewMode else { return }
        if playlists.isEmpty, let cached = apiClient.loadCachedPlaylists() {
            playlists = cached
        }
        if let list = try? await apiClient.fetchPlaylists() {
            playlists = list
            apiClient.saveCachedPlaylists(list)
        }
    }
}

/// Layered record-stack playlist card with peeking background cards and overlaid caption scrim.
struct StackedPlaylistCard: View {
    let playlist: PlaylistSummary

    var body: some View {
        VStack(spacing: 0) {
            ZStack(alignment: .top) {
                RoundedRectangle(cornerRadius: 14, style: .continuous)
                    .fill(Color.white.opacity(0.08))
                    .frame(height: 16)
                    .padding(.horizontal, 18)
                    .offset(y: -8)

                RoundedRectangle(cornerRadius: 15, style: .continuous)
                    .fill(Color.white.opacity(0.12))
                    .frame(height: 16)
                    .padding(.horizontal, 10)
                    .offset(y: -4)

                ZStack(alignment: .bottom) {
                    PlaylistGridCover(covers: playlist.covers, source: playlist.source, cornerRadius: 18)
                        .aspectRatio(1, contentMode: .fit)

                    LinearGradient(
                        colors: [.clear, .clear, Color.black.opacity(0.65), Color.black.opacity(0.92)],
                        startPoint: .top,
                        endPoint: .bottom
                    )
                    .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))

                    VStack(alignment: .leading, spacing: 2) {
                        HStack {
                            Spacer()
                            Text(playlist.sourceBadge)
                                .font(.system(size: 10, weight: .bold, design: .rounded))
                                .foregroundStyle(.white.opacity(0.9))
                                .padding(.horizontal, 8)
                                .padding(.vertical, 3)
                                .background(Color(red: 0.08, green: 0.09, blue: 0.13).opacity(0.76), in: Capsule())
                        }
                        Spacer()
                        Text(playlist.title)
                            .font(.system(size: 15, weight: .bold, design: .rounded))
                            .foregroundStyle(.white)
                            .lineLimit(2)
                        Text("\(playlist.totalCount) треков")
                            .font(.system(size: 11, weight: .medium))
                            .foregroundStyle(.white.opacity(0.75))
                    }
                    .padding(10)
                }
            }
        }
        .padding(.top, 8)
    }
}

struct PlaylistDetailView: View {
    let playlist: PlaylistSummary
    let isFavoritesEndpoint: Bool
    var offlineTracks: [Track]? = nil

    @Environment(\.dismiss) private var dismiss
    @EnvironmentObject private var apiClient: APIClient
    @EnvironmentObject private var offlineManager: OfflineManager
    @EnvironmentObject private var playerManager: AudioPlayerManager

    @State private var tracks: [Track] = []
    @State private var isLoading: Bool = false
    @State private var isShowingOfflineFallback: Bool = false
    @State private var isLikingAll: Bool = false
    @State private var isSyncing: Bool = false
    @State private var isDeleting: Bool = false
    @State private var showDeleteConfirm: Bool = false
    @State private var shareTarget: ShareTarget?
    @State private var showSyncYandexPrompt: Bool = false
    @State private var syncYandexToken: String = ""

    private var allTracksLiked: Bool {
        !tracks.isEmpty && tracks.allSatisfy { playerManager.isLiked($0) }
    }

    private var isOfflineView: Bool {
        offlineTracks != nil || isShowingOfflineFallback || (!apiClient.isConnected && !apiClient.isPreviewMode)
    }

    private var playableTracks: [Track] {
        isOfflineView ? tracks.filter { offlineManager.isDownloaded($0.uniqueKey) } : tracks
    }

    private var isDownloadingThisPlaylist: Bool {
        offlineManager.batchPlaylistId == playlist.id && offlineManager.isBatchDownloading
    }

    private var allDownloaded: Bool {
        offlineManager.areAllDownloaded(tracks)
    }

    private var heroCovers: [String] {
        if !playlist.covers.isEmpty {
            return playlist.covers
        }
        var picked: [String] = []
        for t in tracks where !t.coverProxyPath.isEmpty {
            if !picked.contains(t.coverProxyPath) {
                picked.append(t.coverProxyPath)
            }
            if picked.count >= 4 { break }
        }
        return picked
    }

    var body: some View {
        ZStack {
            AuroraMeshBackground(palette: playerManager.activePalette, intensity: 0.34)
                .equatable()

            ScrollView(showsIndicators: false) {
                VStack(spacing: 18) {
                    PlaylistGridCover(covers: heroCovers, source: playlist.source, cornerRadius: 24)
                        .frame(width: 214, height: 214)
                        .shadow(color: .black.opacity(0.5), radius: 22, y: 10)
                        .padding(.top, 10)

                    VStack(spacing: 4) {
                        Text(playlist.title)
                            .font(.system(size: 24, weight: .bold, design: .rounded))
                            .foregroundStyle(.white)
                            .multilineTextAlignment(.center)
                        let downloadedCnt = offlineManager.downloadedCount(in: tracks)
                        let countStr = "\(tracks.isEmpty ? playlist.totalCount : tracks.count) треков"
                        Text(downloadedCnt > 0 ? "\(playlist.sourceBadge) • \(countStr) • \(downloadedCnt) офлайн" : "\(playlist.sourceBadge) • \(countStr)")
                            .font(.system(size: 13))
                            .foregroundStyle(HMColors.textSecondary)
                    }

                    HStack(spacing: 8) {
                        Button {
                            if let first = playableTracks.first {
                                playerManager.play(track: first, in: playableTracks)
                            } else if !tracks.isEmpty {
                                playerManager.showToast("Нет скачанных треков в этом плейлисте")
                            }
                        } label: {
                            Label("Слушать", systemImage: "play.fill")
                                .font(.system(size: 13, weight: .bold))
                                .lineLimit(1)
                                .minimumScaleFactor(0.78)
                                .foregroundStyle(.white)
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 12)
                                .background(HMColors.brandGradient, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                        }

                        Button {
                            let shuffled = playableTracks.shuffled()
                            if let first = shuffled.first {
                                playerManager.play(track: first, in: shuffled)
                            } else if !tracks.isEmpty {
                                playerManager.showToast("Нет скачанных треков в этом плейлисте")
                            }
                        } label: {
                            Label("Микс", systemImage: "shuffle")
                                .font(.system(size: 13, weight: .bold))
                                .lineLimit(1)
                                .minimumScaleFactor(0.78)
                                .foregroundStyle(.white)
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 12)
                                .liquidGlass(cornerRadius: 14)
                        }

                        Button {
                            if isDownloadingThisPlaylist {
                                offlineManager.cancelBatch()
                            } else if !allDownloaded && !apiClient.isConnected && !apiClient.isPreviewMode {
                                playerManager.showToast("Скачивание доступно при подключении к сети")
                            } else {
                                offlineManager.downloadPlaylist(
                                    playlist: playlist,
                                    preloadedTracks: tracks.count >= playlist.totalCount ? tracks : nil,
                                    isFavorites: isFavoritesEndpoint,
                                    apiClient: apiClient
                                ) { count in
                                    playerManager.showToast("✓ Скачано \(count) треков")
                                }
                            }
                        } label: {
                            HStack(spacing: 5) {
                                Image(systemName: allDownloaded ? "checkmark.circle.fill" : (isDownloadingThisPlaylist ? "stop.circle.fill" : "arrow.down.circle.fill"))
                                    .font(.system(size: 14, weight: .bold))
                                Text(allDownloaded ? "Офлайн" : (isDownloadingThisPlaylist ? "Стоп" : "Скачать"))
                                    .font(.system(size: 13, weight: .bold))
                                    .lineLimit(1)
                                    .minimumScaleFactor(0.78)
                            }
                            .foregroundStyle(allDownloaded ? HMColors.brandMint : .white)
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 12)
                            .liquidGlass(cornerRadius: 14)
                        }
                        .accessibilityIdentifier("playlist_download_all")
                    }

                    if !isFavoritesEndpoint && playlist.source != "favorites" && playlist.id > 0 {
                        HStack(spacing: 10) {
                            Button {
                                likeAllPlaylistTracks()
                            } label: {
                                HStack(spacing: 7) {
                                    if isLikingAll {
                                        ProgressView().tint(HMColors.heartRed).scaleEffect(0.85)
                                        Text("В Любимые...")
                                    } else {
                                        Image(systemName: allTracksLiked ? "checkmark.circle.fill" : "heart.fill")
                                            .font(.system(size: 14, weight: .bold))
                                            .foregroundStyle(allTracksLiked ? HMColors.brandMint : HMColors.heartRed)
                                        Text(allTracksLiked ? "Все в Любимых" : "Лайкнуть всё")
                                    }
                                }
                                .font(.system(size: 13.5, weight: .bold))
                                .foregroundStyle(allTracksLiked ? HMColors.brandMint : .white)
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 11)
                                .liquidGlass(cornerRadius: 14)
                            }
                            .buttonStyle(.plain)
                            .disabled(tracks.isEmpty || isLikingAll)
                            .accessibilityIdentifier("playlist_like_all")

                            if playlist.hasSourceUrl {
                                Button {
                                    syncPlaylistTracks()
                                } label: {
                                    HStack(spacing: 6) {
                                        if isSyncing {
                                            ProgressView().tint(HMColors.brandMint).scaleEffect(0.8)
                                        } else {
                                            Image(systemName: "arrow.triangle.2.circlepath")
                                                .font(.system(size: 13.5, weight: .bold))
                                                .foregroundStyle(HMColors.brandMint)
                                        }
                                        Text("Синхр.")
                                            .font(.system(size: 13.5, weight: .bold))
                                            .foregroundStyle(.white)
                                    }
                                    .padding(.horizontal, 14)
                                    .padding(.vertical, 11)
                                    .liquidGlass(cornerRadius: 14)
                                }
                                .buttonStyle(.plain)
                                .disabled(isSyncing)
                                .accessibilityIdentifier("playlist_sync_button")
                            }

                            Button {
                                shareTarget = .playlist(playlist)
                            } label: {
                                Image(systemName: "paperplane.fill")
                                    .font(.system(size: 14, weight: .bold))
                                    .foregroundStyle(HMColors.brandCoral)
                                    .padding(.horizontal, 14)
                                    .padding(.vertical, 11)
                                    .liquidGlass(cornerRadius: 14)
                            }
                            .buttonStyle(.plain)
                            .accessibilityIdentifier("playlist_share_button")
                        }
                    }

                    BatchDownloadBanner()

                    if isOfflineView && !tracks.isEmpty {
                        HStack(spacing: 8) {
                            Image(systemName: "airplane")
                                .font(.system(size: 13, weight: .semibold))
                                .foregroundStyle(.orange)
                            Text("Офлайн-режим • доступно \(offlineManager.downloadedCount(in: tracks)) скачанных треков")
                                .font(.system(size: 12.5, weight: .medium))
                                .foregroundStyle(.white.opacity(0.88))
                                .lineLimit(1)
                                .minimumScaleFactor(0.82)
                            Spacer()
                        }
                        .padding(.horizontal, 14)
                        .padding(.vertical, 10)
                        .liquidGlass(cornerRadius: 14)
                    }

                    if isLoading && tracks.isEmpty {
                        ProgressView().tint(.white).padding(30)
                    } else if tracks.isEmpty {
                        VStack(spacing: 12) {
                            Image(systemName: isOfflineView ? "wifi.slash" : "music.note.list")
                                .font(.system(size: 32))
                                .foregroundStyle(.white.opacity(0.45))
                            Text(isOfflineView ? "Треки недоступны офлайн" : "В этом плейлисте пока нет треков")
                                .font(.system(size: 15, weight: .semibold))
                                .foregroundStyle(.white)
                                .multilineTextAlignment(.center)
                            Button("Повторить") {
                                Task { await loadTracks() }
                            }
                            .font(.system(size: 13, weight: .bold))
                            .foregroundStyle(HMColors.brandCoral)
                            .padding(.horizontal, 18)
                            .padding(.vertical, 9)
                            .liquidGlass(cornerRadius: 12)
                        }
                        .frame(maxWidth: .infinity)
                        .padding(26)
                        .liquidGlass(cornerRadius: 20)
                    } else {
                        LazyVStack(spacing: 2) {
                            ForEach(tracks) { track in
                                let isSaved = offlineManager.isDownloaded(track.uniqueKey)
                                let unavailableOffline = isOfflineView && !isSaved
                                let isCur = playerManager.currentTrack?.uniqueKey == track.uniqueKey
                                TrackRowView(
                                    track: track,
                                    isCurrent: isCur,
                                    isPlaying: isCur && playerManager.isPlaying,
                                    isLiked: playerManager.isLiked(track),
                                    isDownloaded: isSaved,
                                    isDownloading: offlineManager.isDownloading(track.uniqueKey),
                                    onTap: {
                                        if unavailableOffline {
                                            playerManager.showToast("Трек не скачан для офлайн-режима")
                                        } else {
                                            let q = playableTracks
                                            playerManager.play(track: track, in: q.isEmpty ? [track] : q)
                                        }
                                    },
                                    onToggleLike: {
                                        playerManager.toggleLike(track)
                                    },
                                    onPlayNext: unavailableOffline ? nil : {
                                        playerManager.playNext(track)
                                    },
                                    onDownload: isOfflineView ? nil : {
                                        Task { await offlineManager.download(track: track, apiClient: apiClient) }
                                    },
                                    onShare: (apiClient.isConnected || apiClient.isPreviewMode) ? {
                                        shareTarget = .track(track)
                                    } : nil
                                )
                                .equatable()
                                .opacity(unavailableOffline ? 0.45 : 1.0)
                            }
                        }
                        .padding(12)
                        .liquidGlass(cornerRadius: 20)
                    }
                }
                .padding(.horizontal, 18)
                .padding(.bottom, 150)
            }
            .refreshable {
                await loadTracks()
            }
        }
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            if !isFavoritesEndpoint && playlist.source != "favorites" && playlist.id > 0 {
                ToolbarItem(placement: .topBarTrailing) {
                    Button(role: .destructive) {
                        showDeleteConfirm = true
                    } label: {
                        if isDeleting {
                            ProgressView().tint(.white).scaleEffect(0.8)
                        } else {
                            Image(systemName: "trash")
                                .foregroundStyle(.white.opacity(0.8))
                        }
                    }
                    .disabled(isDeleting)
                    .accessibilityIdentifier("playlist_delete_button")
                }
            }
        }
        .confirmationDialog("Удалить плейлист из медиатеки?", isPresented: $showDeleteConfirm, titleVisibility: .visible) {
            Button("Удалить «\(playlist.title)»", role: .destructive) {
                deleteThisPlaylist()
            }
            Button("Отмена", role: .cancel) {}
        }
        .sheet(item: $shareTarget) { tgt in
            ShareSheet(target: tgt)
        }
        .alert("Нужен OAuth-токен Яндекса", isPresented: $showSyncYandexPrompt) {
            SecureField("y0_...", text: $syncYandexToken)
            Button("Синхронизировать") {
                let tok = syncYandexToken.trimmingCharacters(in: .whitespacesAndNewlines)
                syncYandexToken = ""
                if !tok.isEmpty {
                    syncPlaylistTracks(yandexToken: tok)
                }
            }
            Button("Отмена", role: .cancel) {
                syncYandexToken = ""
            }
        } message: {
            Text("Токен нужен в памяти только для обновления закрытого плейлиста или «Мне нравится».")
        }
        .task {
            await loadTracks()
        }
        .onChange(of: apiClient.isConnected) { _, connected in
            if connected {
                Task { await loadTracks() }
            }
        }
    }

    private func likeAllPlaylistTracks() {
        guard !tracks.isEmpty, !isLikingAll else { return }
        guard apiClient.isConnected || apiClient.isPreviewMode else {
            playerManager.showToast("Нет связи с медиатекой")
            return
        }
        isLikingAll = true
        Task {
            defer { isLikingAll = false }
            do {
                let res = try await apiClient.likeAllPlaylist(playlistId: playlist.id)
                playerManager.markTracksLiked(tracks)
                let haptic = UIImpactFeedbackGenerator(style: .medium)
                haptic.impactOccurred()
                playerManager.showToast(res.added > 0 ? "❤️ Добавлено в Любимые: +\(res.added)" : "Все треки уже в Любимых")
            } catch {
                playerManager.showToast("Не удалось добавить плейлист в Любимые")
            }
        }
    }

    private func syncPlaylistTracks(yandexToken: String? = nil) {
        guard !isSyncing else { return }
        guard apiClient.isConnected || apiClient.isPreviewMode else {
            playerManager.showToast("Нет связи с медиатекой")
            return
        }
        isSyncing = true
        Task {
            defer { isSyncing = false }
            do {
                let res = try await apiClient.syncPlaylist(playlistId: playlist.id, yandexToken: yandexToken)
                if res.ok {
                    await loadTracks()
                    playerManager.showToast(res.added > 0 ? "🔄 Синхронизировано: +\(res.added) треков" : "🔄 Плейлист уже актуален")
                } else {
                    let msg = res.error ?? "Не удалось синхронизировать"
                    if msg.localizedCaseInsensitiveContains("OAuth") || msg.localizedCaseInsensitiveContains("токен") {
                        showSyncYandexPrompt = true
                    } else {
                        playerManager.showToast(msg)
                    }
                }
            } catch {
                let msg = error.localizedDescription
                if msg.localizedCaseInsensitiveContains("OAuth") || msg.localizedCaseInsensitiveContains("токен") {
                    showSyncYandexPrompt = true
                } else {
                    playerManager.showToast(msg)
                }
            }
        }
    }

    private func deleteThisPlaylist() {
        guard !isDeleting else { return }
        guard apiClient.isConnected || apiClient.isPreviewMode else {
            playerManager.showToast("Нет связи с медиатекой")
            return
        }
        isDeleting = true
        Task {
            defer { isDeleting = false }
            do {
                _ = try await apiClient.deletePlaylist(playlistId: playlist.id)
                offlineManager.removeOfflinePlaylist(id: playlist.id)
                playerManager.showToast("Плейлист удалён")
                dismiss()
            } catch {
                playerManager.showToast("Не удалось удалить плейлист")
            }
        }
    }

    private func loadTracks() async {
        if let offlineTracks {
            playerManager.syncLikedState(from: offlineTracks)
            self.tracks = offlineTracks
            self.isShowingOfflineFallback = true
            return
        }

        let offlineLocal = offlineManager.offlineTracks(for: playlist, isFavorites: isFavoritesEndpoint)
        let cached = apiClient.loadCachedPlaylistTracks(playlistId: playlist.id, isFavorites: isFavoritesEndpoint) ?? []
        var initial: [Track]
        if !cached.isEmpty {
            initial = cached
            var seen = Set(initial.map(\.uniqueKey))
            for t in offlineLocal where !seen.contains(t.uniqueKey) {
                seen.insert(t.uniqueKey)
                initial.append(t)
            }
        } else {
            initial = offlineLocal
        }

        if !initial.isEmpty {
            playerManager.syncLikedState(from: initial)
            self.tracks = initial
        }

        isLoading = tracks.isEmpty
        defer { isLoading = false }

        do {
            let fetched: [Track]
            if isFavoritesEndpoint {
                fetched = try await apiClient.fetchFavorites(limit: 200).tracks
            } else {
                fetched = try await apiClient.fetchPlaylistDetail(playlistId: playlist.id, limit: 200).tracks
            }
            playerManager.syncLikedState(from: fetched)
            self.tracks = fetched
            self.isShowingOfflineFallback = false
            apiClient.saveCachedPlaylistTracks(fetched, playlistId: playlist.id, isFavorites: isFavoritesEndpoint)
        } catch {
            self.isShowingOfflineFallback = true
            if tracks.isEmpty {
                let fallback = offlineManager.offlineTracks(for: playlist, isFavorites: isFavoritesEndpoint)
                if !fallback.isEmpty {
                    playerManager.syncLikedState(from: fallback)
                    self.tracks = fallback
                }
            }
        }
    }
}
