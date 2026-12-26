import SwiftUI

struct RootTabView: View {
    @EnvironmentObject private var apiClient: APIClient
    @EnvironmentObject private var playerManager: AudioPlayerManager

    @State private var selectedTab: Int = 0
    @State private var visitedTabs: Set<Int> = [0]
    @State private var showNowPlaying: Bool = false
    @State private var showSettings: Bool = false

    var body: some View {
        Group {
            if apiClient.isAuthenticated || apiClient.isPreviewMode {
                mainTabsBody
            } else {
                LoginView()
            }
        }
    }

    private var mainTabsBody: some View {
        ZStack(alignment: .bottom) {
            ZStack {
                HomeView(
                    isVisible: selectedTab == 0 && !showNowPlaying,
                    onOpenSettings: { showSettings = true },
                    onOpenNowPlaying: { showNowPlaying = true }
                )
                .opacity(selectedTab == 0 ? 1 : 0)
                .allowsHitTesting(selectedTab == 0)
                .accessibilityHidden(selectedTab != 0)
                .zIndex(selectedTab == 0 ? 1 : 0)

                if visitedTabs.contains(1) {
                    LibraryView()
                        .opacity(selectedTab == 1 ? 1 : 0)
                        .allowsHitTesting(selectedTab == 1)
                        .accessibilityHidden(selectedTab != 1)
                        .zIndex(selectedTab == 1 ? 1 : 0)
                }

                if visitedTabs.contains(2) {
                    SearchView()
                        .opacity(selectedTab == 2 ? 1 : 0)
                        .allowsHitTesting(selectedTab == 2)
                        .accessibilityHidden(selectedTab != 2)
                        .zIndex(selectedTab == 2 ? 1 : 0)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .onChange(of: selectedTab) { _, tab in
                visitedTabs.insert(tab)
            }

            VStack(spacing: 10) {
                if let track = playerManager.currentTrack {
                    MiniPlayerCapsule(
                        track: track,
                        isPlaying: playerManager.isPlaying,
                        isBuffering: playerManager.isBuffering,
                        isLiked: playerManager.isLiked(track),
                        remoteDeviceName: playerManager.activeRemoteDevice?.name,
                        onTap: { showNowPlaying = true },
                        onToggleLike: { playerManager.toggleLike(track) },
                        onTogglePlay: { playerManager.togglePlayPause() },
                        onNext: { Task { await playerManager.nextTrack() } }
                    )
                    .padding(.horizontal, 16)
                    .transition(.move(edge: .bottom).combined(with: .opacity))
                }

                FloatingGlassDock(selectedTab: $selectedTab)
                    .padding(.horizontal, 20)
            }
            .padding(.bottom, 6)
        }
        .overlay(alignment: .top) {
            if let toast = playerManager.toastMessage {
                ToastBannerView(message: toast)
                    .padding(.top, 10)
                    .transition(.move(edge: .top).combined(with: .opacity))
                    .zIndex(50)
            }
        }
        .fullScreenCover(isPresented: $showNowPlaying) {
            NowPlayingView(onClose: { showNowPlaying = false })
        }
        .sheet(isPresented: $showSettings) {
            SettingsSheet()
        }
    }
}

/// Custom floating liquid-glass pill dock replacing stock iOS tab bar.
struct FloatingGlassDock: View {
    @Binding var selectedTab: Int

    private let items: [(tag: Int, title: String, icon: String)] = [
        (0, "Главная", "house.fill"),
        (1, "Медиатека", "square.stack.fill"),
        (2, "Поиск", "magnifyingglass"),
    ]

    var body: some View {
        HStack(spacing: 6) {
            ForEach(items, id: \.tag) { item in
                let isSelected = selectedTab == item.tag
                Button {
                    withAnimation(.spring(response: 0.28, dampingFraction: 0.82)) {
                        selectedTab = item.tag
                    }
                } label: {
                    HStack(spacing: 6) {
                        Image(systemName: item.icon)
                            .font(.system(size: 16, weight: .bold))
                        if isSelected {
                            Text(item.title)
                                .font(.system(size: 13, weight: .bold, design: .rounded))
                                .lineLimit(1)
                                .fixedSize(horizontal: true, vertical: false)
                        }
                    }
                    .foregroundStyle(isSelected ? .white : .white.opacity(0.62))
                    .frame(maxWidth: isSelected ? .infinity : 56)
                    .padding(.vertical, 10)
                    .padding(.horizontal, isSelected ? 14 : 6)
                    .background {
                        if isSelected {
                            Capsule().fill(HMColors.brandGradient)
                        }
                    }
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("dock_tab_\(item.tag)")
            }
        }
        .padding(5)
        .background(
            Capsule()
                .fill(.ultraThinMaterial)
                .shadow(color: .black.opacity(0.38), radius: 14, y: 6)
        )
        .overlay(
            Capsule().stroke(Color.white.opacity(0.18), lineWidth: 0.9)
        )
    }
}

private struct MiniPlayerProgressBar: View {
    @EnvironmentObject private var progressStore: PlaybackProgressStore

    var body: some View {
        let ratio = progressStore.duration > 0
            ? min(1, max(0, progressStore.currentTime / progressStore.duration))
            : 0
        ZStack(alignment: .leading) {
            Rectangle().fill(Color.white.opacity(0.08))
            Rectangle()
                .fill(HMColors.brandGradient)
                .scaleEffect(x: max(0.0001, ratio), y: 1, anchor: .leading)
                .animation(.linear(duration: 0.25), value: ratio)
        }
        .frame(height: 2.5)
    }
}

struct MiniPlayerCapsule: View {
    let track: Track
    let isPlaying: Bool
    let isBuffering: Bool
    let isLiked: Bool
    var remoteDeviceName: String? = nil
    let onTap: () -> Void
    let onToggleLike: () -> Void
    let onTogglePlay: () -> Void
    let onNext: () -> Void

    var body: some View {
        VStack(spacing: 0) {
            MiniPlayerProgressBar()

            HStack(spacing: 10) {
                Button(action: onTap) {
                    HStack(spacing: 10) {
                        TrackArtworkView(
                            pathOrName: track.coverProxyPath,
                            fingerprintKey: track.uniqueKey,
                            cornerRadius: 10
                        )
                        .frame(width: 42, height: 42)

                        VStack(alignment: .leading, spacing: 2) {
                            Text(track.title)
                                .font(.system(size: 14, weight: .semibold))
                                .foregroundStyle(.white)
                                .lineLimit(1)
                            HStack(spacing: 5) {
                                if let remoteDeviceName {
                                    HStack(spacing: 3) {
                                        Image(systemName: "desktopcomputer")
                                            .font(.system(size: 9.5, weight: .bold))
                                        Text(remoteDeviceName)
                                            .font(.system(size: 10.5, weight: .bold))
                                    }
                                    .foregroundStyle(HMColors.brandMint)
                                    .lineLimit(1)
                                    Text("•")
                                        .font(.system(size: 10))
                                        .foregroundStyle(HMColors.textSecondary)
                                }
                                Text(track.artist)
                                    .font(.system(size: 12))
                                    .foregroundStyle(HMColors.textSecondary)
                                    .lineLimit(1)
                            }
                        }

                        Spacer(minLength: 4)
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("mini_player")

                Button(action: onToggleLike) {
                    Image(systemName: isLiked ? "heart.fill" : "heart")
                        .font(.system(size: 18, weight: .bold))
                        .foregroundStyle(isLiked ? HMColors.heartRed : .white.opacity(0.65))
                        .scaleEffect(isLiked ? 1.12 : 1.0)
                        .animation(.spring(response: 0.28, dampingFraction: 0.55), value: isLiked)
                        .frame(width: 32, height: 34)
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("mini_player_like")

                Button(action: onTogglePlay) {
                    Group {
                        if isBuffering && !isPlaying {
                            ProgressView().tint(.white).scaleEffect(0.8)
                        } else {
                            Image(systemName: isPlaying ? "pause.fill" : "play.fill")
                                .font(.system(size: 18, weight: .bold))
                                .foregroundStyle(.white)
                        }
                    }
                    .frame(width: 32, height: 34)
                }
                .buttonStyle(.plain)

                Button(action: onNext) {
                    Image(systemName: "forward.fill")
                        .font(.system(size: 16, weight: .semibold))
                        .foregroundStyle(.white.opacity(0.85))
                        .frame(width: 30, height: 34)
                }
                .buttonStyle(.plain)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
        }
        .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
        .background(
            RoundedRectangle(cornerRadius: 18, style: .continuous)
                .fill(.ultraThinMaterial)
                .shadow(color: .black.opacity(0.36), radius: 12, y: 5)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 18, style: .continuous)
                .stroke(Color.white.opacity(0.18), lineWidth: 0.8)
        )
    }
}
