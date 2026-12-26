import SwiftUI
import UIKit

enum ShareTarget: Identifiable {
    case track(Track)
    case playlist(PlaylistSummary)

    var id: String {
        switch self {
        case .track(let t): return "t:\(t.uniqueKey)"
        case .playlist(let p): return "p:\(p.id)"
        }
    }
}

struct ShareSheet: View {
    let target: ShareTarget

    @Environment(\.dismiss) private var dismiss
    @EnvironmentObject private var apiClient: APIClient
    @EnvironmentObject private var playerManager: AudioPlayerManager

    @State private var users: [ShareableUser] = []
    @State private var isLoading: Bool = true
    @State private var searchText: String = ""
    @State private var noteText: String = ""
    @State private var sendingToUserId: Int?
    @State private var shareCode: String = ""
    @State private var errorText: String?

    private var filteredUsers: [ShareableUser] {
        let q = searchText.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !q.isEmpty else { return users }
        return users.filter {
            $0.displayName.lowercased().contains(q) || $0.username.lowercased().contains(q)
        }
    }

    var body: some View {
        NavigationStack {
            ZStack {
                AuroraMeshBackground(palette: playerManager.activePalette, intensity: 0.35)

                VStack(spacing: 14) {
                    targetHeader
                        .padding(.horizontal, 18)

                    if case .playlist(let pl) = target, !shareCode.isEmpty || pl.id > 0 {
                        HStack(spacing: 10) {
                            Image(systemName: "link.badge.plus")
                                .foregroundStyle(HMColors.brandMint)
                            VStack(alignment: .leading, spacing: 2) {
                                Text("Код плейлиста")
                                    .font(.system(size: 11.5))
                                    .foregroundStyle(HMColors.textSecondary)
                                Text(shareCode.isEmpty ? "Генерирую..." : shareCode)
                                    .font(.system(size: 15, weight: .bold, design: .monospaced))
                                    .foregroundStyle(.white)
                            }
                            Spacer()
                            if !shareCode.isEmpty {
                                Button("Копировать") {
                                    UIPasteboard.general.string = shareCode
                                    playerManager.showToast("📋 Код \(shareCode) скопирован")
                                }
                                .font(.system(size: 12.5, weight: .bold))
                                .padding(.horizontal, 12)
                                .padding(.vertical, 7)
                                .background(HMColors.brandMint.opacity(0.18), in: Capsule())
                                .foregroundStyle(HMColors.brandMint)
                            }
                        }
                        .padding(12)
                        .liquidGlass(cornerRadius: 16)
                        .padding(.horizontal, 18)
                    }

                    TextField("Короткая записка другу (необязательно)", text: $noteText)
                        .padding(12)
                        .background(Color.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                        .foregroundStyle(.white)
                        .padding(.horizontal, 18)

                    TextField("Поиск друга по имени или нику", text: $searchText)
                        .padding(11)
                        .background(Color.white.opacity(0.06), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                        .foregroundStyle(.white)
                        .padding(.horizontal, 18)

                    if let errorText {
                        Text(errorText)
                            .font(.system(size: 13))
                            .foregroundStyle(HMColors.heartRed)
                            .padding(.horizontal, 18)
                    }

                    if isLoading {
                        Spacer()
                        ProgressView().tint(.white)
                        Spacer()
                    } else if filteredUsers.isEmpty {
                        Spacer()
                        Text(users.isEmpty ? "Пока нет других слушателей на сервере" : "Никого не найдено")
                            .font(.system(size: 14))
                            .foregroundStyle(HMColors.textSecondary)
                        Spacer()
                    } else {
                        ScrollView(showsIndicators: false) {
                            LazyVStack(spacing: 8) {
                                ForEach(filteredUsers) { user in
                                    Button {
                                        send(to: user)
                                    } label: {
                                        HStack(spacing: 12) {
                                            Circle()
                                                .fill(HMColors.brandGradient)
                                                .frame(width: 40, height: 40)
                                                .overlay(
                                                    Text(String(user.displayName.prefix(1)).uppercased())
                                                        .font(.system(size: 16, weight: .bold))
                                                        .foregroundStyle(.white)
                                                )
                                            VStack(alignment: .leading, spacing: 2) {
                                                Text(user.displayName)
                                                    .font(.system(size: 15, weight: .semibold))
                                                    .foregroundStyle(.white)
                                                if !user.username.isEmpty {
                                                    Text("@\(user.username)")
                                                        .font(.system(size: 12))
                                                        .foregroundStyle(HMColors.textSecondary)
                                                }
                                            }
                                            Spacer()
                                            if sendingToUserId == user.userId {
                                                ProgressView().tint(.white)
                                            } else {
                                                Image(systemName: "paperplane.fill")
                                                    .foregroundStyle(HMColors.brandCoral)
                                            }
                                        }
                                        .padding(12)
                                        .liquidGlass(cornerRadius: 16)
                                    }
                                    .buttonStyle(.plain)
                                    .disabled(sendingToUserId != nil)
                                }
                            }
                            .padding(.horizontal, 18)
                            .padding(.bottom, 24)
                        }
                    }
                }
                .padding(.top, 10)
            }
            .navigationTitle("Поделиться")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Готово") { dismiss() }
                        .foregroundStyle(HMColors.brandCoral)
                }
            }
            .task {
                await loadData()
            }
        }
    }

    @ViewBuilder
    private var targetHeader: some View {
        HStack(spacing: 12) {
            switch target {
            case .track(let t):
                TrackArtworkView(pathOrName: t.coverProxyPath, fingerprintKey: t.uniqueKey, cornerRadius: 10)
                    .frame(width: 48, height: 48)
                VStack(alignment: .leading, spacing: 2) {
                    Text(t.title)
                        .font(.system(size: 15, weight: .bold))
                        .foregroundStyle(.white)
                        .lineLimit(1)
                    Text(t.artist)
                        .font(.system(size: 13))
                        .foregroundStyle(HMColors.textSecondary)
                        .lineLimit(1)
                }
            case .playlist(let pl):
                PlaylistGridCover(covers: pl.covers, source: pl.source, cornerRadius: 10)
                    .frame(width: 48, height: 48)
                VStack(alignment: .leading, spacing: 2) {
                    Text(pl.title)
                        .font(.system(size: 15, weight: .bold))
                        .foregroundStyle(.white)
                        .lineLimit(1)
                    Text("\(pl.totalCount) треков")
                        .font(.system(size: 13))
                        .foregroundStyle(HMColors.textSecondary)
                }
            }
            Spacer()
        }
        .padding(12)
        .liquidGlass(cornerRadius: 16)
    }

    private func loadData() async {
        isLoading = true
        defer { isLoading = false }
        if case .playlist(let pl) = target {
            if !pl.shareCode.isEmpty {
                shareCode = pl.shareCode
            } else if pl.id > 0, let code = try? await apiClient.ensureShareCode(playlistId: pl.id) {
                shareCode = code
            }
        }
        do {
            users = try await apiClient.fetchShareUsers()
        } catch {
            errorText = "Не удалось загрузить список друзей"
        }
    }

    private func send(to user: ShareableUser) {
        sendingToUserId = user.userId
        errorText = nil
        let note = noteText.trimmingCharacters(in: .whitespacesAndNewlines)
        Task {
            defer { sendingToUserId = nil }
            do {
                switch target {
                case .track(let track):
                    try await apiClient.shareTrack(track, to: user.userId, note: note)
                case .playlist(let pl):
                    let code = try await apiClient.sharePlaylist(playlistId: pl.id, to: user.userId, note: note)
                    if !code.isEmpty { shareCode = code }
                }
                let haptic = UINotificationFeedbackGenerator()
                haptic.notificationOccurred(.success)
                playerManager.showToast("✉️ Отправлено: \(user.displayName)")
                dismiss()
            } catch {
                errorText = "Ошибка отправки: \(error.localizedDescription)"
            }
        }
    }
}
