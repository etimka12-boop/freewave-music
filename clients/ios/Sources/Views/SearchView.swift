import SwiftUI

struct SearchView: View {
    @EnvironmentObject private var apiClient: APIClient
    @EnvironmentObject private var offlineManager: OfflineManager
    @EnvironmentObject private var playerManager: AudioPlayerManager

    @State private var queryText: String = ""
    @State private var result: SearchPayload?
    @State private var isSearching: Bool = false
    @State private var shareTarget: ShareTarget?

    private let quickQueries = ["NLE Choppa", "Kizaru", "Three 6 Mafia", "Polo G", "Miyagi"]

    var body: some View {
        NavigationStack {
            ZStack {
                AuroraMeshBackground(palette: playerManager.activePalette, intensity: 0.30)
                    .equatable()

                ScrollView(showsIndicators: false) {
                    VStack(alignment: .leading, spacing: 18) {
                        Text("Поиск")
                            .font(.system(size: 28, weight: .bold, design: .rounded))
                            .foregroundStyle(.white)

                        HStack(spacing: 10) {
                            Image(systemName: "magnifyingglass")
                                .foregroundStyle(HMColors.textSecondary)
                            TextField("Артист, трек или строчка...", text: $queryText)
                                .foregroundStyle(.white)
                                .textInputAutocapitalization(.never)
                                .autocorrectionDisabled()
                                .submitLabel(.search)
                                .onSubmit {
                                    Task { await performSearch(queryText) }
                                }
                                .accessibilityIdentifier("search_field")
                            if !queryText.isEmpty {
                                Button {
                                    queryText = ""
                                    result = nil
                                } label: {
                                    Image(systemName: "xmark.circle.fill")
                                        .foregroundStyle(.white.opacity(0.5))
                                }
                            }
                        }
                        .padding(12)
                        .liquidGlass(cornerRadius: 14)

                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack(spacing: 8) {
                                ForEach(quickQueries, id: \.self) { tag in
                                    Button {
                                        queryText = tag
                                        Task { await performSearch(tag) }
                                    } label: {
                                        Text(tag)
                                            .font(.system(size: 13, weight: .semibold))
                                            .foregroundStyle(.white.opacity(0.88))
                                            .padding(.horizontal, 12)
                                            .padding(.vertical, 7)
                                            .liquidGlass(cornerRadius: 16)
                                    }
                                    .buttonStyle(.plain)
                                }
                            }
                        }

                        if isSearching {
                            HStack {
                                Spacer()
                                ProgressView().tint(.white)
                                Spacer()
                            }
                            .padding(.top, 24)
                        } else if let result {
                            if !result.artists.isEmpty {
                                artistsRow(result.artists)
                            }
                            if !result.tracks.isEmpty {
                                tracksList(result.tracks)
                            }
                        }
                    }
                    .padding(.horizontal, 18)
                    .padding(.top, 8)
                    .padding(.bottom, 150)
                }
            }
            .toolbar(.hidden, for: .navigationBar)
            .sheet(item: $shareTarget) { tgt in
                ShareSheet(target: tgt)
            }
            .task(id: queryText) {
                let trimmed = queryText.trimmingCharacters(in: .whitespacesAndNewlines)
                if trimmed.isEmpty {
                    if apiClient.isPreviewMode && result == nil {
                        await performSearch("NLE Choppa")
                    }
                    return
                }
                try? await Task.sleep(nanoseconds: 350_000_000)
                guard !Task.isCancelled else { return }
                await performSearch(trimmed)
            }
        }
    }

    private func artistsRow(_ artists: [ArtistItem]) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Исполнители")
                .font(.system(size: 18, weight: .bold, design: .rounded))
                .foregroundStyle(.white)

            ScrollView(.horizontal, showsIndicators: false) {
                LazyHStack(spacing: 14) {
                    ForEach(Array(artists.enumerated()), id: \.element.id) { idx, artist in
                        NavigationLink {
                            ArtistDetailView(artist: artist)
                        } label: {
                            VStack(spacing: 8) {
                                TrackArtworkView(
                                    pathOrName: artist.pictureProxyPath,
                                    cornerRadius: 44,
                                    isCircular: true
                                )
                                .frame(width: 86, height: 86)

                                Text(artist.name)
                                    .font(.system(size: 13, weight: .semibold))
                                    .foregroundStyle(.white)
                                    .lineLimit(1)
                            }
                            .frame(width: 90)
                        }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier(idx == 0 ? "first_artist_card" : "artist_card_\(idx)")
                    }
                }
            }
        }
    }

    private func tracksList(_ tracks: [Track]) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Треки")
                .font(.system(size: 18, weight: .bold, design: .rounded))
                .foregroundStyle(.white)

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
            .liquidGlass(cornerRadius: 20)
        }
    }

    private func performSearch(_ q: String) async {
        let clean = q.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !clean.isEmpty, (apiClient.isAuthenticated || apiClient.isPreviewMode) else { return }
        isSearching = true
        defer { isSearching = false }
        if let res = try? await apiClient.search(query: clean) {
            playerManager.syncLikedState(from: res.tracks)
            result = res
        }
    }
}

struct ArtistDetailView: View {
    let artist: ArtistItem

    @EnvironmentObject private var apiClient: APIClient
    @EnvironmentObject private var offlineManager: OfflineManager
    @EnvironmentObject private var playerManager: AudioPlayerManager

    @State private var resolvedArtist: ArtistItem?
    @State private var tracks: [Track] = []
    @State private var isLoading: Bool = false
    @State private var loadError: String? = nil
    @State private var reloadToken: Int = 0
    @State private var shareTarget: ShareTarget?

    private var shownArtist: ArtistItem { resolvedArtist ?? artist }

    var body: some View {
        ZStack {
            AuroraMeshBackground(palette: playerManager.activePalette, intensity: 0.40)
                .equatable()

            ScrollView(showsIndicators: false) {
                VStack(spacing: 18) {
                    // Fast zero-blur atmospheric artist header halo (120 Hz friendly)
                    ZStack(alignment: .bottom) {
                        RadialGradient(
                            colors: [
                                playerManager.activePalette.primary.opacity(0.46),
                                playerManager.activePalette.accent.opacity(0.22),
                                .clear,
                            ],
                            center: .center,
                            startRadius: 16,
                            endRadius: 155
                        )
                        .frame(height: 210)
                        .allowsHitTesting(false)

                        VStack(spacing: 12) {
                            TrackArtworkView(
                                pathOrName: shownArtist.pictureProxyPath,
                                cornerRadius: 90,
                                isCircular: true,
                                maxPixelSize: 480
                            )
                            .frame(width: 164, height: 164)
                            .overlay(
                                Circle()
                                    .stroke(HMColors.brandGradient, lineWidth: 2.5)
                            )
                            .background(
                                Circle()
                                    .fill(Color.black.opacity(0.45))
                                    .shadow(color: HMColors.brandCoral.opacity(0.28), radius: 18, y: 8)
                            )

                            VStack(spacing: 4) {
                                Text(shownArtist.name)
                                    .font(.system(size: 28, weight: .bold, design: .rounded))
                                    .foregroundStyle(.white)
                                    .multilineTextAlignment(.center)
                                if shownArtist.nbFan > 0 {
                                    Text("\(shownArtist.nbFan.formatted()) слушателей")
                                        .font(.system(size: 13))
                                        .foregroundStyle(HMColors.textSecondary)
                                }
                            }
                        }
                        .padding(.top, 10)
                    }

                    HStack(spacing: 12) {
                        Button {
                            if let first = tracks.first {
                                playerManager.play(track: first, in: tracks)
                            }
                        } label: {
                            Label("Топ треки", systemImage: "play.fill")
                                .font(.system(size: 15, weight: .bold))
                                .foregroundStyle(.white)
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 12)
                                .background(HMColors.brandGradient, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                        }

                        Button {
                            Task {
                                await playerManager.startWave(
                                    mode: "seed",
                                    seedArtist: shownArtist.name,
                                    seedTitle: tracks.first?.title ?? ""
                                )
                            }
                        } label: {
                            Label("Волна артиста", systemImage: "waveform.path.ecg")
                                .font(.system(size: 15, weight: .bold))
                                .foregroundStyle(.white)
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 12)
                                .liquidGlass(cornerRadius: 14)
                        }
                    }

                    if isLoading && tracks.isEmpty {
                        ProgressView().tint(.white).padding(30)
                    } else if let err = loadError, tracks.isEmpty {
                        VStack(spacing: 12) {
                            Text(err)
                                .font(.system(size: 14, weight: .medium))
                                .foregroundStyle(HMColors.textSecondary)
                                .multilineTextAlignment(.center)
                            Button {
                                reloadToken += 1
                            } label: {
                                Text("Повторить")
                                    .font(.system(size: 14, weight: .bold))
                                    .foregroundStyle(.white)
                                    .padding(.horizontal, 18)
                                    .padding(.vertical, 9)
                                    .background(HMColors.brandGradient, in: Capsule())
                            }
                        }
                        .frame(maxWidth: .infinity)
                        .padding(24)
                        .liquidGlass(cornerRadius: 20)
                    } else if tracks.isEmpty {
                        Text("Треки артиста не найдены")
                            .font(.system(size: 14))
                            .foregroundStyle(HMColors.textSecondary)
                            .frame(maxWidth: .infinity)
                            .padding(24)
                            .liquidGlass(cornerRadius: 20)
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
                        .liquidGlass(cornerRadius: 20)
                    }
                }
                .padding(.horizontal, 16)
                .padding(.bottom, 150)
            }
        }
        .navigationBarTitleDisplayMode(.inline)
        .sheet(item: $shareTarget) { tgt in
            ShareSheet(target: tgt)
        }
        .task(id: "\(artist.artistId)|\(artist.name)|\(reloadToken)") {
            isLoading = true
            loadError = nil
            defer { isLoading = false }
            do {
                let res = try await apiClient.fetchArtistDetail(artistId: artist.artistId, name: artist.name)
                playerManager.syncLikedState(from: res.tracks)
                resolvedArtist = res.artist
                tracks = res.tracks
            } catch {
                if tracks.isEmpty {
                    loadError = "Не удалось загрузить карточку артиста"
                }
            }
        }
    }
}
