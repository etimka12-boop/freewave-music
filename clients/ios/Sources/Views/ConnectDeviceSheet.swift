import SwiftUI

struct ConnectDeviceSheet: View {
    @Environment(\.dismiss) private var dismiss
    @EnvironmentObject private var playerManager: AudioPlayerManager

    var body: some View {
        NavigationStack {
            ZStack {
                Color(red: 0.04, green: 0.045, blue: 0.065).ignoresSafeArea()
                AuroraMeshBackground(palette: playerManager.activePalette, intensity: 0.40)

                ScrollView(showsIndicators: false) {
                    VStack(alignment: .leading, spacing: 18) {
                        Text("Выберите, где будет играть музыка")
                            .font(.system(size: 13.5, weight: .medium))
                            .foregroundStyle(HMColors.textSecondary)

                        // This iPhone
                        Button {
                            Task {
                                await playerManager.switchToLocalDevice()
                                dismiss()
                            }
                        } label: {
                            HStack(spacing: 14) {
                                Image(systemName: "iphone")
                                    .font(.system(size: 22, weight: .semibold))
                                    .foregroundStyle(playerManager.activeRemoteDevice == nil ? HMColors.brandMint : .white.opacity(0.85))
                                    .frame(width: 44, height: 44)
                                    .background(Color.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 12, style: .continuous))

                                VStack(alignment: .leading, spacing: 3) {
                                    Text("Этот iPhone")
                                        .font(.system(size: 16, weight: .bold, design: .rounded))
                                        .foregroundStyle(.white)
                                    Text(playerManager.activeRemoteDevice == nil ? "Активное устройство" : "Вернуть звук на телефон")
                                        .font(.system(size: 12.5))
                                        .foregroundStyle(playerManager.activeRemoteDevice == nil ? HMColors.brandMint : HMColors.textSecondary)
                                }

                                Spacer()

                                if playerManager.activeRemoteDevice == nil {
                                    Image(systemName: "checkmark.circle.fill")
                                        .font(.system(size: 22))
                                        .foregroundStyle(HMColors.brandMint)
                                }
                            }
                            .padding(14)
                            .liquidGlass(cornerRadius: 18)
                        }
                        .buttonStyle(.plain)

                        // Online PCs section
                        HStack {
                            Text("Компьютеры в сети")
                                .font(.system(size: 15, weight: .bold, design: .rounded))
                                .foregroundStyle(.white)
                            Spacer()
                            Button {
                                Task { await playerManager.refreshConnectDevices() }
                            } label: {
                                if playerManager.isLoadingDevices {
                                    ProgressView().tint(.white).scaleEffect(0.75)
                                } else {
                                    Label("Обновить", systemImage: "arrow.clockwise")
                                        .font(.system(size: 12.5, weight: .semibold))
                                        .foregroundStyle(HMColors.brandCoral)
                                }
                            }
                            .buttonStyle(.plain)
                        }
                        .padding(.top, 4)

                        if playerManager.availableDevices.isEmpty {
                            VStack(spacing: 10) {
                                Image(systemName: "desktopcomputer.trianglebadge.exclamationmark")
                                    .font(.system(size: 30))
                                    .foregroundStyle(.white.opacity(0.45))
                                Text("Компьютер не в сети")
                                    .font(.system(size: 15, weight: .semibold, design: .rounded))
                                    .foregroundStyle(.white.opacity(0.88))
                                Text("Запусти FreeWave на ПК — он сразу появится здесь для передачи музыки.")
                                    .font(.system(size: 12.5))
                                    .foregroundStyle(HMColors.textSecondary)
                                    .multilineTextAlignment(.center)
                            }
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 26)
                            .padding(.horizontal, 18)
                            .liquidGlass(cornerRadius: 18)
                        } else {
                            ForEach(playerManager.availableDevices) { device in
                                let isSelected = playerManager.activeRemoteDevice?.deviceId == device.deviceId
                                Button {
                                    Task {
                                        if !isSelected {
                                            await playerManager.switchToRemoteDevice(device)
                                        }
                                        dismiss()
                                    }
                                } label: {
                                    HStack(spacing: 14) {
                                        ZStack(alignment: .bottomTrailing) {
                                            Image(systemName: "desktopcomputer")
                                                .font(.system(size: 21, weight: .semibold))
                                                .foregroundStyle(isSelected ? HMColors.brandMint : .white.opacity(0.9))
                                                .frame(width: 44, height: 44)
                                                .background(
                                                    (isSelected ? HMColors.brandMint.opacity(0.18) : Color.white.opacity(0.08)),
                                                    in: RoundedRectangle(cornerRadius: 12, style: .continuous)
                                                )
                                            Circle()
                                                .fill(HMColors.brandMint)
                                                .frame(width: 10, height: 10)
                                                .overlay(Circle().stroke(Color.black, lineWidth: 1.5))
                                                .offset(x: 2, y: 2)
                                        }

                                        VStack(alignment: .leading, spacing: 3) {
                                            Text(device.name)
                                                .font(.system(size: 16, weight: .bold, design: .rounded))
                                                .foregroundStyle(.white)
                                                .lineLimit(1)
                                            if let tr = device.state.track, !tr.title.isEmpty {
                                                Text("\(device.state.isPlaying ? "Играет" : "Пауза"): \(tr.artist) — \(tr.title)")
                                                    .font(.system(size: 12))
                                                    .foregroundStyle(isSelected ? HMColors.brandMint : HMColors.textSecondary)
                                                    .lineLimit(1)
                                            } else {
                                                Text(isSelected ? "Подключено • готов играть" : "В сети • нажми, чтобы передать звук")
                                                    .font(.system(size: 12.5))
                                                    .foregroundStyle(isSelected ? HMColors.brandMint : HMColors.textSecondary)
                                                    .lineLimit(1)
                                            }
                                        }

                                        Spacer()

                                        if isSelected {
                                            Image(systemName: "checkmark.circle.fill")
                                                .font(.system(size: 22))
                                                .foregroundStyle(HMColors.brandMint)
                                        } else {
                                            Image(systemName: "arrow.up.right.circle")
                                                .font(.system(size: 20))
                                                .foregroundStyle(.white.opacity(0.55))
                                        }
                                    }
                                    .padding(14)
                                    .liquidGlass(cornerRadius: 18)
                                }
                                .buttonStyle(.plain)
                            }
                        }

                        if let remote = playerManager.activeRemoteDevice {
                            VStack(alignment: .leading, spacing: 10) {
                                HStack {
                                    Label("Громкость на \(remote.name)", systemImage: "speaker.wave.2.fill")
                                        .font(.system(size: 14, weight: .semibold, design: .rounded))
                                        .foregroundStyle(.white)
                                    Spacer()
                                    Text("\(Int((playerManager.remoteVolume * 100).rounded()))%")
                                        .font(.system(size: 13, weight: .bold, design: .monospaced))
                                        .foregroundStyle(HMColors.brandMint)
                                }
                                Slider(
                                    value: Binding(
                                        get: { playerManager.remoteVolume },
                                        set: { playerManager.setRemoteVolume($0) }
                                    ),
                                    in: 0...1
                                )
                                .tint(HMColors.brandMint)
                            }
                            .padding(16)
                            .liquidGlass(cornerRadius: 18)
                            .padding(.top, 4)
                        }
                    }
                    .padding(20)
                }
            }
            .navigationTitle("Устройства")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Готово") { dismiss() }
                        .foregroundStyle(.white)
                }
            }
            .task {
                await playerManager.refreshConnectDevices()
            }
        }
        .presentationDetents([.medium, .large])
        .presentationDragIndicator(.visible)
    }
}
