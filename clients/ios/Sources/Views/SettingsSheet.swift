import SwiftUI

struct SettingsSheet: View {
    @Environment(\.dismiss) private var dismiss
    @EnvironmentObject private var apiClient: APIClient
    @EnvironmentObject private var offlineManager: OfflineManager
    @EnvironmentObject private var playerManager: AudioPlayerManager
    @EnvironmentObject private var equalizer: EqualizerEngine

    @State private var showLogoutConfirm: Bool = false
    @State private var isLoggingOut: Bool = false
    @State private var optimizeSummary: String?
    @State private var showEqualizerSheet: Bool = false

    var body: some View {
        NavigationStack {
            ZStack {
                HMColors.bgBase.ignoresSafeArea()

                Form {
                    Section("Аккаунт") {
                        HStack(spacing: 12) {
                            ZStack {
                                Circle()
                                    .fill(HMColors.brandGradient)
                                    .frame(width: 42, height: 42)
                                Text(String((apiClient.userName.isEmpty ? "F" : apiClient.userName).prefix(1)).uppercased())
                                    .font(.system(size: 18, weight: .bold, design: .rounded))
                                    .foregroundStyle(.white)
                            }

                            VStack(alignment: .leading, spacing: 2) {
                                Text(apiClient.userName.isEmpty ? "Слушатель FreeWave" : apiClient.userName)
                                    .font(.system(size: 16, weight: .semibold))
                                if !apiClient.userHandle.isEmpty {
                                    Text(apiClient.userHandle)
                                        .font(.system(size: 13))
                                        .foregroundStyle(.secondary)
                                }
                            }
                        }
                        .padding(.vertical, 4)

                        Button(role: .destructive) {
                            showLogoutConfirm = true
                        } label: {
                            HStack {
                                Text(isLoggingOut ? "Выходим..." : "Выйти из аккаунта")
                                Spacer()
                                if isLoggingOut { ProgressView() }
                            }
                        }
                        .disabled(isLoggingOut)
                    }

                    Section("Воспроизведение") {
                        Picker("Плавный переход (Crossfade)", selection: $playerManager.crossfadeSeconds) {
                            Text("Выкл").tag(0.0)
                            Text("2 сек").tag(2.0)
                            Text("4 сек").tag(4.0)
                            Text("6 сек").tag(6.0)
                        }
                        .pickerStyle(.menu)

                        Text("Настройки применяются сразу, выравнивают громкость на стыке треков и сглаживают переключения.")
                            .font(.caption)
                            .foregroundStyle(.secondary)

                        Button {
                            showEqualizerSheet = true
                        } label: {
                            HStack {
                                Label("Эквалайзер", systemImage: "slider.vertical.3")
                                    .foregroundStyle(.primary)
                                Spacer()
                                Text(equalizer.isProcessingActive ? equalizer.currentPresetLabel : "Bit-Perfect")
                                    .foregroundStyle(equalizer.enabled ? HMColors.brandMint : .secondary)
                                Image(systemName: "chevron.right")
                                    .font(.caption.weight(.semibold))
                                    .foregroundStyle(.tertiary)
                            }
                        }
                    }

                    Section("Офлайн-музыка") {
                        Picker("Качество скачивания", selection: $offlineManager.qualityMode) {
                            ForEach(OfflineQualityMode.allCases) { mode in
                                Text(mode.title).tag(mode)
                            }
                        }
                        .pickerStyle(.menu)

                        Text(offlineManager.qualityMode == .original
                             ? "Максимум (по умолчанию): оригиналы 320 kbps MP3 / 256k AAC без пережатия."
                             : offlineManager.qualityMode.shortHint)
                            .font(.caption)
                            .foregroundStyle(offlineManager.qualityMode == .original ? HMColors.brandMint : .secondary)

                        HStack {
                            Text("Скачано треков")
                            Spacer()
                            Text("\(offlineManager.downloadedTracks.count)")
                                .foregroundStyle(.secondary)
                        }
                        HStack {
                            Text("Занято памяти")
                            Spacer()
                            Text(offlineManager.formattedTotalSize)
                                .foregroundStyle(.secondary)
                        }

                        if !offlineManager.downloadedTracks.isEmpty && offlineManager.qualityMode != .original {
                            Button {
                                Task {
                                    optimizeSummary = nil
                                    let res = await offlineManager.optimizeExistingDownloads()
                                    if res.converted > 0 {
                                        let mb = ByteCountFormatter.string(fromByteCount: res.savedBytes, countStyle: .file)
                                        optimizeSummary = "Сжато треков: \(res.converted), освобождено \(mb)"
                                    } else {
                                        optimizeSummary = "Все скачанные треки уже оптимизированы"
                                    }
                                }
                            } label: {
                                HStack {
                                    Text(offlineManager.isOptimizingStorage ? (offlineManager.optimizeStatusText ?? "Сжатие...") : "Оптимизировать скачанные")
                                    Spacer()
                                    if offlineManager.isOptimizingStorage {
                                        ProgressView()
                                    }
                                }
                            }
                            .disabled(offlineManager.isOptimizingStorage)
                        }

                        if let optimizeSummary {
                            Text(optimizeSummary)
                                .font(.caption)
                                .foregroundStyle(HMColors.brandMint)
                        }

                        if !offlineManager.downloadedTracks.isEmpty {
                            Button("Очистить кэш треков", role: .destructive) {
                                offlineManager.clearAll()
                                optimizeSummary = nil
                            }
                        }
                    }

                    Section("О приложении") {
                        HStack {
                            Text("FreeWave")
                            Spacer()
                            let ver = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "2.0.0"
                            let build = Bundle.main.infoDictionary?["CFBundleVersion"] as? String ?? "1"
                            Text("v\(ver) (\(build))")
                                .foregroundStyle(.secondary)
                        }
                    }
                }
                .scrollContentBackground(.hidden)
            }
            .navigationTitle("Профиль")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Готово") { dismiss() }
                        .foregroundStyle(HMColors.brandCoral)
                }
            }
            .alert("Выйти из аккаунта?", isPresented: $showLogoutConfirm) {
                Button("Выйти", role: .destructive) {
                    Task {
                        isLoggingOut = true
                        await apiClient.logout()
                        isLoggingOut = false
                        dismiss()
                    }
                }
                Button("Отмена", role: .cancel) {}
            } message: {
                Text("Для повторного входа понадобится новый код из Telegram-бота.")
            }
            .sheet(isPresented: $showEqualizerSheet) {
                EqualizerSheet()
            }
            .task {
                await apiClient.refreshProfile()
            }
        }
    }
}
