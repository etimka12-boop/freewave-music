import SwiftUI

struct ReleaseDetailView: View {
    let release: ReleaseItem?
    let trackForAlbum: Track?

    init(release: ReleaseItem) {
        self.release = release
        self.trackForAlbum = nil
    }

    init(trackForAlbum: Track) {
        self.release = nil
        self.trackForAlbum = trackForAlbum
    }

    @EnvironmentObject private var apiClient: APIClient
    @EnvironmentObject private var offlineManager: OfflineManager
    @EnvironmentObject private var playerManager: AudioPlayerManager

    @State private var detail: ReleaseDetailResponse?
    @State private var tracks: [Track] = []
    @State private var isLoading: Bool = false
    @State private var savedPlaylistId: Int = 0
    @State private var isSavingPlaylist: Bool = false
    @State private var isLikingAll: Bool = false
    @State private var selectedArtistForNav: ArtistItem? = nil
    @State private var showArtistPicker: Bool = false
    @State private var artistChoices: [String] = []
    @State private var shareTarget: ShareTarget?

    private var allTracksLiked: Bool {
        !tracks.isEmpty && tracks.allSatisfy { playerManager.isLiked($0) }
    }

    private var isSavedToLibrary: Bool {
        savedPlaylistId > 0
    }

    private var albumIdStr: String {
        detail?.albumId ?? release?.albumId ?? ""
    }

    private var resolvedTitle: String {
        if let d = detail, !d.title.isEmpty { return d.title }
        if let release { return release.title }
        if let tr = trackForAlbum { return tr.album.isEmpty ? tr.title : tr.album }
        return "Релиз"
    }

    private var resolvedArtist: String {
        detail?.artist ?? release?.artist ?? trackForAlbum?.artist ?? ""
    }

    private var resolvedCover: String {
        if let d = detail, !d.coverProxyPath.isEmpty { return d.coverProxyPath }
        return release?.coverProxyPath ?? trackForAlbum?.coverProxyPath ?? ""
    }

    private var resolvedReleaseMeta: ReleaseItem {
        ReleaseItem(
            albumId: albumIdStr,
            releaseKey: release?.releaseKey ?? "",
            artist: resolvedArtist,
            artistId: release?.artistId ?? "",
            title: resolvedTitle,
            recordType: detail?.recordType ?? release?.recordType ?? (tracks.count > 3 ? "album" : "single"),
            releaseDate: detail?.releaseDate ?? release?.releaseDate ?? "",
            trackCount: max(release?.trackCount ?? 0, tracks.count),
            coverUrl: release?.coverUrl ?? "",
            coverProxyPath: resolvedCover,
            matchReason: release?.matchReason ?? "artist"
        )
    }

    private var allDownloaded: Bool {
        offlineManager.areAllDownloaded(tracks)
    }

    private var isDownloadingThisRelease: Bool {
        let syntheticId = Int(albumIdStr) ?? 0
        return syntheticId > 0 && offlineManager.batchPlaylistId == syntheticId && offlineManager.isBatchDownloading
    }

    var body: some View {
        ZStack {
            AuroraMeshBackground(palette: playerManager.activePalette, intensity: 0.42)
                .equatable()

            ScrollView(showsIndicators: false) {
                VStack(spacing: 18) {
                    TrackArtworkView(
                        pathOrName: resolvedCover,
                        fingerprintKey: trackForAlbum?.uniqueKey ?? "",
                        cornerRadius: 24,
                        maxPixelSize: 600
                    )
                    .frame(width: 210, height: 210)
                    .background(
                        RoundedRectangle(cornerRadius: 24, style: .continuous)
                            .fill(Color.black.opacity(0.45))
                            .shadow(color: playerManager.activePalette.primary.opacity(0.42), radius: 22, y: 10)
                    )
                    .padding(.top, 10)

                    VStack(spacing: 6) {
                        let meta = resolvedReleaseMeta
                        if !meta.formattedReleaseDate.isEmpty || max(meta.trackCount, tracks.count) > 0 {
                            HStack(spacing: 6) {
                                Text(meta.recordTypeBadge)
                                    .font(.system(size: 11, weight: .bold, design: .rounded))
                                    .foregroundStyle(HMColors.brandMint)
                                if !meta.formattedReleaseDate.isEmpty {
                                    Text("•")
                                        .foregroundStyle(.white.opacity(0.45))
                                    Text(meta.formattedReleaseDate)
                                        .font(.system(size: 11.5, weight: .semibold, design: .rounded))
                                        .foregroundStyle(.white.opacity(0.85))
                                }
                                if max(meta.trackCount, tracks.count) > 1 {
                                    Text("• \(max(meta.trackCount, tracks.count)) треков")
                                        .font(.system(size: 11.5, weight: .medium))
                                        .foregroundStyle(HMColors.textSecondary)
                                }
                            }
                            .padding(.horizontal, 12)
                            .padding(.vertical, 5)
                            .background(Color(red: 0.08, green: 0.09, blue: 0.13).opacity(0.76), in: Capsule())
                            .overlay(Capsule().stroke(Color.white.opacity(0.16), lineWidth: 0.8))
                        }

                        Text(resolvedTitle)
                            .font(.system(size: 24, weight: .bold, design: .rounded))
                            .foregroundStyle(.white)
                            .multilineTextAlignment(.center)
                            .lineLimit(2)

                        Button {
                            openArtist()
                        } label: {
                            HStack(spacing: 4) {
                                Text(resolvedArtist)
                                    .font(.system(size: 15, weight: .medium))
                                    .foregroundStyle(HMColors.textSecondary)
                                    .lineLimit(1)
                                if !resolvedArtist.isEmpty {
                                    Image(systemName: "chevron.right")
                                        .font(.system(size: 11, weight: .semibold))
                                        .foregroundStyle(.white.opacity(0.42))
                                }
                            }
                        }
                        .buttonStyle(.plain)
                        .disabled(resolvedArtist.isEmpty)
                    }

                    VStack(spacing: 10) {
                        HStack(spacing: 10) {
                            Button {
                                if let first = tracks.first {
                                    playerManager.play(track: first, in: tracks)
                                }
                            } label: {
                                Label("Слушать", systemImage: "play.fill")
                                    .font(.system(size: 14.5, weight: .bold))
                                    .foregroundStyle(.white)
                                    .frame(maxWidth: .infinity)
                                    .padding(.vertical, 12)
                                    .background(HMColors.brandGradient, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                            }
                            .disabled(tracks.isEmpty)

                            Button {
                                toggleSaveToLibrary()
                            } label: {
                                HStack(spacing: 6) {
                                    if isSavingPlaylist {
                                        ProgressView().tint(.white).scaleEffect(0.8)
                                        Text("Сохраняю...")
                                    } else {
                                        Image(systemName: isSavedToLibrary ? "heart.fill" : "heart")
                                            .foregroundStyle(isSavedToLibrary ? HMColors.heartRed : .white)
                                        Text(isSavedToLibrary ? "В медиатеке" : "В медиатеку")
                                    }
                                }
                                .font(.system(size: 14, weight: .bold))
                                .lineLimit(1)
                                .minimumScaleFactor(0.82)
                                .foregroundStyle(isSavedToLibrary ? HMColors.heartRed : .white)
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 12)
                                .liquidGlass(cornerRadius: 14)
                            }
                            .disabled(tracks.isEmpty || isSavingPlaylist)
                            .accessibilityIdentifier("release_save_to_library")
                        }

                        HStack(spacing: 10) {
                            Button {
                                likeAllTracks()
                            } label: {
                                HStack(spacing: 6) {
                                    if isLikingAll {
                                        ProgressView().tint(HMColors.heartRed).scaleEffect(0.8)
                                        Text("Добавляю...")
                                    } else {
                                        Image(systemName: allTracksLiked ? "checkmark.circle.fill" : "heart.text.square.fill")
                                            .foregroundStyle(allTracksLiked ? HMColors.brandMint : HMColors.heartRed)
                                        Text(allTracksLiked ? "Все в Любимых" : "Лайкнуть всё")
                                    }
                                }
                                .font(.system(size: 14, weight: .bold))
                                .lineLimit(1)
                                .minimumScaleFactor(0.82)
                                .foregroundStyle(allTracksLiked ? HMColors.brandMint : .white)
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 12)
                                .liquidGlass(cornerRadius: 14)
                            }
                            .disabled(tracks.isEmpty || isLikingAll)
                            .accessibilityIdentifier("release_like_all")

                            Button {
                                guard !tracks.isEmpty else { return }
                                if isDownloadingThisRelease {
                                    offlineManager.cancelBatch()
                                } else if !allDownloaded && !apiClient.isConnected && !apiClient.isPreviewMode {
                                    playerManager.showToast("Скачивание доступно при подключении к сети")
                                } else {
                                    let summary = PlaylistSummary(
                                        id: Int(albumIdStr) ?? 0,
                                        title: "\(resolvedArtist) — \(resolvedTitle)",
                                        source: "deezer_release",
                                        totalCount: tracks.count,
                                        covers: resolvedCover.isEmpty ? [] : [resolvedCover]
                                    )
                                    offlineManager.downloadPlaylist(
                                        playlist: summary,
                                        preloadedTracks: tracks,
                                        isFavorites: false,
                                        apiClient: apiClient
                                    ) { count in
                                        playerManager.showToast("✓ Скачано треков: \(count)")
                                    }
                                }
                            } label: {
                                HStack(spacing: 6) {
                                    if isDownloadingThisRelease {
                                        ProgressView().tint(HMColors.brandCoral).scaleEffect(0.8)
                                        Text("Отмена")
                                    } else {
                                        Image(systemName: allDownloaded ? "checkmark.circle.fill" : "arrow.down.circle.fill")
                                        Text(allDownloaded ? "Офлайн" : "Скачать")
                                    }
                                }
                                .font(.system(size: 14, weight: .bold))
                                .lineLimit(1)
                                .minimumScaleFactor(0.82)
                                .foregroundStyle(allDownloaded ? HMColors.brandMint : .white)
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 12)
                                .liquidGlass(cornerRadius: 14)
                            }
                            .disabled(tracks.isEmpty)
                        }
                    }

                    if isLoading && tracks.isEmpty {
                        ProgressView().tint(.white).padding(30)
                    } else if tracks.isEmpty {
                        Text("Список треков недоступен")
                            .font(.system(size: 14))
                            .foregroundStyle(HMColors.textSecondary)
                            .padding(.vertical, 24)
                    } else {
                        LazyVStack(spacing: 2) {
                            ForEach(tracks) { track in
                                let isCur = playerManager.currentTrack?.uniqueKey == track.uniqueKey
                                TrackRowView(
                                    track: track,
                                    isCurrent: isCur,
                                    isPlaying: isCur && playerManager.isPlaying,
                                    isLiked: playerManager.isLiked(track),
                                    isDownloaded: offlineManager.isDownloaded(track.uniqueKey),
                                    isDownloading: offlineManager.isDownloading(track.uniqueKey),
                                    onTap: {
                                        playerManager.play(track: track, in: tracks)
                                    },
                                    onToggleLike: {
                                        playerManager.toggleLike(track)
                                    },
                                    onPlayNext: {
                                        playerManager.playNext(track)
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
                .padding(.horizontal, 18)
                .padding(.bottom, 150)
            }
        }
        .navigationBarTitleDisplayMode(.inline)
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
        .task {
            isLoading = true
            defer { isLoading = false }
            if let release {
                if let res = try? await apiClient.fetchReleaseDetail(albumId: release.albumId) {
                    playerManager.syncLikedState(from: res.tracks)
                    self.detail = res
                    self.tracks = res.tracks
                    self.savedPlaylistId = res.savedPlaylistId ?? 0
                }
            } else if let trackForAlbum {
                if let res = try? await apiClient.fetchTrackAlbum(track: trackForAlbum) {
                    playerManager.syncLikedState(from: res.tracks)
                    self.detail = res
                    self.tracks = res.tracks
                    self.savedPlaylistId = res.savedPlaylistId ?? 0
                }
            }
        }
    }

    private func toggleSaveToLibrary() {
        guard !tracks.isEmpty, !isSavingPlaylist else { return }
        guard apiClient.isConnected || apiClient.isPreviewMode else {
            playerManager.showToast("Нет связи с медиатекой")
            return
        }
        isSavingPlaylist = true
        let fullTitle = resolvedArtist.isEmpty ? resolvedTitle : "\(resolvedArtist) — \(resolvedTitle)"
        let targetMode = isSavedToLibrary ? "remove" : "save"
        Task {
            defer { isSavingPlaylist = false }
            do {
                let res = try await apiClient.savePlaylistToLibrary(
                    albumId: albumIdStr.isEmpty ? nil : albumIdStr,
                    title: fullTitle,
                    source: "deezer_release",
                    tracks: tracks,
                    mode: targetMode
                )
                savedPlaylistId = res.saved ? res.playlistId : 0
                let haptic = UIImpactFeedbackGenerator(style: res.saved ? .medium : .light)
                haptic.impactOccurred()
                playerManager.showToast(res.saved ? "❤️ Альбом добавлен в медиатеку" : "Альбом убран из медиатеки")
            } catch {
                playerManager.showToast("Не удалось сохранить в медиатеку")
            }
        }
    }

    private func likeAllTracks() {
        guard !tracks.isEmpty, !isLikingAll else { return }
        guard apiClient.isConnected || apiClient.isPreviewMode else {
            playerManager.showToast("Нет связи с медиатекой")
            return
        }
        isLikingAll = true
        Task {
            defer { isLikingAll = false }
            do {
                let res = try await apiClient.likeTracksBatch(tracks: tracks)
                playerManager.markTracksLiked(tracks)
                let haptic = UIImpactFeedbackGenerator(style: .medium)
                haptic.impactOccurred()
                playerManager.showToast(res.added > 0 ? "❤️ Добавлено в Любимые: +\(res.added)" : "Все треки уже в Любимых")
            } catch {
                playerManager.showToast("Не удалось добавить треки в Любимые")
            }
        }
    }

    private func openArtist() {
        let parsed = ArtistParser.parse(artist: resolvedArtist)
        if parsed.count > 1 {
            artistChoices = parsed
            showArtistPicker = true
        } else {
            let targetName = parsed.first ?? resolvedArtist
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
}
