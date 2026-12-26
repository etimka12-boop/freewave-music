import SwiftUI

struct LoginView: View {
    @EnvironmentObject private var apiClient: APIClient
    @Environment(\.openURL) private var openURL

    @State private var serverInput: String = ""
    @State private var isCheckingServer: Bool = false
    @State private var serverError: String = ""

    @State private var code: String = ""
    @State private var isLoading: Bool = false
    @State private var errorText: String = ""
    @FocusState private var isCodeFocused: Bool

    private var cleanCode: String {
        String(code.filter(\.isNumber).prefix(6))
    }

    private var telegramBotURL: URL? {
        let uname = apiClient.serverBotUsername.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !uname.isEmpty else { return nil }
        return URL(string: "https://t.me/\(uname)?start=app_login")
    }

    var body: some View {
        ZStack {
            AuroraMeshBackground(
                palette: ArtworkPalette(
                    primary: HMColors.brandCoral,
                    secondary: HMColors.brandViolet,
                    accent: HMColors.brandMint
                ),
                intensity: 0.55
            )

            ScrollView(showsIndicators: false) {
                VStack(spacing: 22) {
                    Spacer(minLength: 28)

                    ZStack {
                        Circle()
                            .fill(HMColors.brandGradient.opacity(0.24))
                            .frame(width: 116, height: 116)
                            .blur(radius: 18)

                        Circle()
                            .fill(.ultraThinMaterial)
                            .frame(width: 88, height: 88)
                            .overlay(
                                Circle().stroke(HMColors.glassStroke, lineWidth: 1.2)
                            )

                        Image(systemName: "waveform.circle.fill")
                            .font(.system(size: 48, weight: .bold))
                            .foregroundStyle(HMColors.brandGradient)
                    }

                    VStack(spacing: 8) {
                        Text("FreeWave")
                            .font(.system(size: 34, weight: .bold, design: .rounded))
                            .foregroundStyle(.white)

                        Text("Твоя личная медиатека, плейлисты и Моя Волна с собственного сервера.")
                            .font(.system(size: 14.5, weight: .medium))
                            .foregroundStyle(HMColors.textSecondary)
                            .multilineTextAlignment(.center)
                            .padding(.horizontal, 16)
                    }

                    // Server configuration card
                    VStack(alignment: .leading, spacing: 10) {
                        Text("Адрес твоего сервера FreeWave")
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(HMColors.textSecondary)

                        HStack(spacing: 8) {
                            TextField("https://music.example.com", text: $serverInput)
                                .keyboardType(.URL)
                                .textInputAutocapitalization(.never)
                                .autocorrectionDisabled()
                                .font(.system(size: 14, weight: .medium))
                                .foregroundStyle(.white)
                                .padding(.horizontal, 12)
                                .padding(.vertical, 11)
                                .background(.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                                .overlay(
                                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                                        .stroke(.white.opacity(0.16), lineWidth: 1)
                                )

                            Button {
                                Task { await verifyServer() }
                            } label: {
                                Group {
                                    if isCheckingServer {
                                        ProgressView().tint(.white)
                                    } else {
                                        Text("Подключить")
                                            .font(.system(size: 13, weight: .bold))
                                    }
                                }
                                .foregroundStyle(.white)
                                .padding(.horizontal, 14)
                                .padding(.vertical, 11)
                                .background(HMColors.brandViolet.opacity(0.85), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                            }
                            .buttonStyle(.plain)
                            .disabled(isCheckingServer || serverInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                        }

                        if !apiClient.serverURL.isEmpty && serverError.isEmpty && !apiClient.serverAppName.isEmpty {
                            HStack(spacing: 6) {
                                Image(systemName: "checkmark.seal.fill")
                                    .foregroundStyle(HMColors.brandMint)
                                Text(
                                    apiClient.serverBotUsername.isEmpty
                                    ? "Подключено: \(apiClient.serverAppName)"
                                    : "Подключено: \(apiClient.serverAppName) (@\(apiClient.serverBotUsername))"
                                )
                                .font(.system(size: 12.5, weight: .semibold))
                                .foregroundStyle(HMColors.brandMint)
                            }
                        } else if !serverError.isEmpty {
                            Text(serverError)
                                .font(.system(size: 12.5, weight: .medium))
                                .foregroundStyle(Color(red: 1.0, green: 0.45, blue: 0.45))
                        }
                    }
                    .padding(18)
                    .liquidGlass(cornerRadius: 22)
                    .padding(.horizontal, 18)

                    // Telegram 6-digit auth card
                    VStack(spacing: 16) {
                        if let botURL = telegramBotURL {
                            Button {
                                openURL(botURL)
                            } label: {
                                HStack(spacing: 10) {
                                    Image(systemName: "paperplane.fill")
                                        .font(.system(size: 16, weight: .semibold))
                                    Text("Получить код в @\(apiClient.serverBotUsername)")
                                        .font(.system(size: 15.5, weight: .bold, design: .rounded))
                                }
                                .foregroundStyle(.white)
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 15)
                                .background(HMColors.brandGradient, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
                                .shadow(color: HMColors.brandCoral.opacity(0.35), radius: 14, y: 6)
                            }
                            .buttonStyle(.plain)
                        } else {
                            Text("Подключи сервер выше или отправь /app своему Telegram-боту FreeWave, чтобы получить 6-значный код.")
                                .font(.system(size: 13, weight: .medium))
                                .foregroundStyle(HMColors.textSecondary)
                                .multilineTextAlignment(.center)
                                .padding(.vertical, 6)
                        }

                        VStack(alignment: .leading, spacing: 8) {
                            Text("Введи 6 цифр от бота")
                                .font(.system(size: 13, weight: .semibold))
                                .foregroundStyle(HMColors.textSecondary)

                            TextField("000000", text: $code)
                                .keyboardType(.numberPad)
                                .textContentType(.oneTimeCode)
                                .multilineTextAlignment(.center)
                                .font(.system(size: 28, weight: .bold, design: .monospaced))
                                .foregroundStyle(.white)
                                .padding(.vertical, 12)
                                .background(.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                                .overlay(
                                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                                        .stroke(.white.opacity(0.16), lineWidth: 1)
                                )
                                .focused($isCodeFocused)
                                .onChange(of: code) { _, newValue in
                                    let filtered = String(newValue.filter(\.isNumber).prefix(6))
                                    if filtered != newValue {
                                        code = filtered
                                    }
                                    errorText = ""
                                }
                        }

                        if !errorText.isEmpty {
                            Text(errorText)
                                .font(.system(size: 13, weight: .medium))
                                .foregroundStyle(Color(red: 1.0, green: 0.45, blue: 0.45))
                                .multilineTextAlignment(.center)
                        }

                        Button {
                            Task { await submitCode() }
                        } label: {
                            HStack(spacing: 8) {
                                if isLoading {
                                    ProgressView().tint(.white)
                                }
                                Text(isLoading ? "Входим..." : "Войти")
                                    .font(.system(size: 16, weight: .bold, design: .rounded))
                            }
                            .foregroundStyle(.white)
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 14)
                            .background(
                                (cleanCode.count == 6 && !apiClient.serverURL.isEmpty)
                                ? AnyShapeStyle(Color.white.opacity(0.20))
                                : AnyShapeStyle(Color.white.opacity(0.08)),
                                in: RoundedRectangle(cornerRadius: 14, style: .continuous)
                            )
                        }
                        .buttonStyle(.plain)
                        .disabled(cleanCode.count != 6 || apiClient.serverURL.isEmpty || isLoading)
                    }
                    .padding(20)
                    .liquidGlass(cornerRadius: 24)
                    .padding(.horizontal, 18)

                    Text("Код одноразовый и действует 5 минут")
                        .font(.system(size: 12))
                        .foregroundStyle(HMColors.textSecondary.opacity(0.8))

                    Spacer(minLength: 40)
                }
            }
            .onTapGesture {
                isCodeFocused = false
            }
        }
        .task {
            if serverInput.isEmpty && !apiClient.serverURL.isEmpty {
                serverInput = apiClient.serverURL
                _ = try? await apiClient.fetchPublicInfo(for: serverInput)
            }
        }
    }

    private func verifyServer() async {
        isCodeFocused = false
        serverError = ""
        isCheckingServer = true
        defer { isCheckingServer = false }
        do {
            _ = try await apiClient.fetchPublicInfo(for: serverInput)
            serverInput = apiClient.serverURL
        } catch {
            serverError = error.localizedDescription
        }
    }

    private func submitCode() async {
        let trimmedServer = serverInput.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedServer.isEmpty && APIClient.normalizeServerURL(trimmedServer) != apiClient.serverURL {
            _ = apiClient.setServerURL(trimmedServer)
        }
        let digits = cleanCode
        guard digits.count == 6 else { return }
        isCodeFocused = false
        isLoading = true
        defer { isLoading = false }
        do {
            try await apiClient.exchangeLoginCode(digits)
        } catch {
            errorText = error.localizedDescription
        }
    }
}
