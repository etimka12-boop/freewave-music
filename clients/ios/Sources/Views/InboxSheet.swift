import SwiftUI

struct InboxSheet: View {
    @Environment(\.dismiss) private var dismiss
    @EnvironmentObject private var apiClient: APIClient
    @EnvironmentObject private var playerManager: AudioPlayerManager

    @State private var items: [SharedInboxItem] = []
    @State private var isLoading: Bool = true
    @State private var busyId: Int?
    @State private var acceptedIds: Set<Int> = []
    @State private var errorText: String?

    var body: some View {
        NavigationStack {
            ZStack {
                AuroraMeshBackground(palette: playerManager.activePalette, intensity: 0.35)
                    .equatable()

                if isLoading && items.isEmpty {
                    ProgressView().tint(.white)
                } else if items.isEmpty {
                    VStack(spacing: 12) {
                        Image(systemName: "tray")
                            .font(.system(size: 40))
                            .foregroundStyle(.white.opacity(0.45))
                        Text("Входящих пока нет")
                            .font(.system(size: 16, weight: .bold))
                            .foregroundStyle(.white)
                        Text("Когда кто-то из друзей поделится треком или плейлистом, он появится прямо здесь.")
                            .font(.system(size: 13))
                            .foregroundStyle(HMColors.textSecondary)
                            .multilineTextAlignment(.center)
                            .padding(.horizontal, 32)
                    }
                } else {
                    ScrollView(showsIndicators: false) {
                        LazyVStack(spacing: 12) {
                            if let errorText {
                                Text(errorText)
                                    .font(.system(size: 13))
                                    .foregroundStyle(HMColors.heartRed)
                            }
                            ForEach(items) { item in
                                inboxCard(item)
                            }
                        }
                        .padding(18)
                    }
                    .refreshable {
                        await loadInbox()
                    }
                }
            }
            .navigationTitle("От друзей")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Готово") { dismiss() }
                        .foregroundStyle(HMColors.brandCoral)
                }
            }
            .task {
                await loadInbox()
                try? await apiClient.markInboxSeen()
            }
        }
    }

    private func inboxCard(_ item: SharedInboxItem) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Label(item.senderName, systemImage: "person.circle.fill")
                    .font(.system(size: 12.5, weight: .bold))
                    .foregroundStyle(HMColors.brandMint)
                Spacer()
                Text(item.kind == "playlist" ? "Плейлист" : "Трек")
                    .font(.system(size: 11, weight: .bold))
                    .foregroundStyle(.white.opacity(0.75))
                    .padding(.horizontal, 8)
                    .padding(.vertical, 3)
                    .background(Color.white.opacity(0.10), in: Capsule())
            }

            HStack(spacing: 12) {
                if let t = item.track {
                    TrackArtworkView(pathOrName: t.coverProxyPath, fingerprintKey: t.uniqueKey, cornerRadius: 10)
                        .frame(width: 50, height: 50)
                } else if let pl = item.playlist {
                    PlaylistGridCover(covers: pl.covers, source: pl.source, cornerRadius: 10)
                        .frame(width: 50, height: 50)
                }
                VStack(alignment: .leading, spacing: 3) {
                    Text(item.title)
                        .font(.system(size: 15, weight: .bold))
                        .foregroundStyle(.white)
                        .lineLimit(1)
                    Text(item.subtitle)
                        .font(.system(size: 13))
                        .foregroundStyle(HMColors.textSecondary)
                        .lineLimit(1)
                    if !item.note.isEmpty {
                        Text("«\(item.note)»")
                            .font(.system(size: 12.5, weight: .medium))
                            .foregroundStyle(.white.opacity(0.88))
                            .lineLimit(2)
                    }
                }
                Spacer()
            }

            HStack(spacing: 8) {
                if let t = item.track {
                    Button {
                        playerManager.play(track: t, in: [t])
                    } label: {
                        Label("Слушать", systemImage: "play.fill")
                            .font(.system(size: 12.5, weight: .bold))
                            .foregroundStyle(.white)
                            .padding(.horizontal, 12)
                            .padding(.vertical, 8)
                            .background(HMColors.brandGradient, in: Capsule())
                    }
                    .buttonStyle(.plain)

                    Button {
                        playerManager.playNext(t)
                    } label: {
                        Label("Далее", systemImage: "text.line.first.and.arrowtriangle.forward")
                            .font(.system(size: 12.5, weight: .bold))
                            .foregroundStyle(.white)
                            .padding(.horizontal, 11)
                            .padding(.vertical, 8)
                            .background(Color.white.opacity(0.14), in: Capsule())
                    }
                    .buttonStyle(.plain)
                }

                let alreadyAccepted = acceptedIds.contains(item.id)
                Button {
                    accept(item)
                } label: {
                    HStack(spacing: 5) {
                        if busyId == item.id {
                            ProgressView().tint(.white).scaleEffect(0.75)
                        } else {
                            Image(systemName: alreadyAccepted ? "checkmark.circle.fill" : (item.kind == "playlist" ? "plus.rectangle.on.folder" : "heart.fill"))
                                .foregroundStyle(alreadyAccepted ? HMColors.brandMint : .white)
                        }
                        Text(alreadyAccepted ? "Добавлено" : (item.kind == "playlist" ? "Добавить к себе" : "В Любимые"))
                            .font(.system(size: 12.5, weight: .bold))
                    }
                    .foregroundStyle(alreadyAccepted ? HMColors.brandMint : .white)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 8)
                    .background(Color.white.opacity(0.14), in: Capsule())
                }
                .buttonStyle(.plain)
                .disabled(busyId != nil || alreadyAccepted)

                Spacer()

                Button(role: .destructive) {
                    remove(item)
                } label: {
                    Image(systemName: "trash")
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundStyle(.white.opacity(0.65))
                        .padding(8)
                }
                .buttonStyle(.plain)
                .disabled(busyId != nil)
            }
        }
        .padding(14)
        .liquidGlass(cornerRadius: 18)
        .contextMenu {
            if let t = item.track {
                Button {
                    playerManager.playNext(t)
                } label: {
                    Label("Играть далее", systemImage: "text.line.first.and.arrowtriangle.forward")
                }
            }
        }
    }

    private func loadInbox() async {
        isLoading = true
        defer { isLoading = false }
        do {
            let res = try await apiClient.fetchInbox()
            items = res.items
            errorText = nil
        } catch {
            errorText = "Не удалось загрузить входящие"
        }
    }

    private func accept(_ item: SharedInboxItem) {
        busyId = item.id
        Task {
            defer { busyId = nil }
            do {
                let res = try await apiClient.acceptInboxItem(id: item.id)
                if res.ok {
                    acceptedIds.insert(item.id)
                    if let t = item.track {
                        playerManager.markTracksLiked([t])
                    }
                    playerManager.showToast(item.kind == "playlist" ? "✓ Плейлист добавлен в медиатеку" : "❤️ Трек добавлен в Любимые")
                } else {
                    errorText = res.error ?? "Не удалось сохранить"
                }
            } catch {
                errorText = "Ошибка сохранения"
            }
        }
    }

    private func remove(_ item: SharedInboxItem) {
        busyId = item.id
        Task {
            defer { busyId = nil }
            try? await apiClient.deleteInboxItem(id: item.id)
            items.removeAll { $0.id == item.id }
        }
    }
}
