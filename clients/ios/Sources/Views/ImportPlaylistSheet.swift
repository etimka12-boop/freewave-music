import SwiftUI
import UniformTypeIdentifiers

struct ImportPlaylistSheet: View {
    @Environment(\.dismiss) private var dismiss
    @EnvironmentObject private var apiClient: APIClient
    @EnvironmentObject private var playerManager: AudioPlayerManager

    enum Tab: String, CaseIterable, Identifiable {
        case linkCode = "Ссылка / Код"
        case yandex = "Яндекс OAuth"
        case fileText = "Файл / Текст"
        var id: String { rawValue }
    }

    @State private var tab: Tab = .linkCode
    @State private var urlOrCode: String = ""
    @State private var customTitle: String = ""

    @State private var yandexToken: String = ""
    @State private var yandexLikes: Bool = true
    @State private var yandexPrivateUrl: String = ""
    @State private var showYandexHelp: Bool = false

    @State private var rawText: String = ""
    @State private var selectedFileName: String = ""
    @State private var selectedFileData: Data?
    @State private var showFileImporter: Bool = false

    @State private var isSubmitting: Bool = false
    @State private var errorText: String?

    private let allowedFileTypes: [UTType] = {
        var list: [UTType] = [.plainText, .commaSeparatedText, .data]
        for ext in ["csv", "tsv", "m3u", "m3u8", "xlsx", "xls", "ods"] {
            if let t = UTType(filenameExtension: ext) {
                list.append(t)
            }
        }
        return list
    }()

    var body: some View {
        NavigationStack {
            ZStack {
                AuroraMeshBackground(palette: playerManager.activePalette, intensity: 0.35)

                ScrollView(showsIndicators: false) {
                    VStack(alignment: .leading, spacing: 18) {
                        Picker("Способ", selection: $tab) {
                            ForEach(Tab.allCases) { t in
                                Text(t.rawValue).tag(t)
                            }
                        }
                        .pickerStyle(.segmented)

                        if tab == .linkCode {
                            linkCodeSection
                        } else if tab == .yandex {
                            yandexSection
                        } else {
                            fileTextSection
                        }

                        if let errorText {
                            Text(errorText)
                                .font(.system(size: 13, weight: .medium))
                                .foregroundStyle(HMColors.heartRed)
                                .padding(12)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .background(HMColors.heartRed.opacity(0.14), in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                        }

                        Button {
                            submit()
                        } label: {
                            HStack(spacing: 8) {
                                if isSubmitting {
                                    ProgressView().tint(.white)
                                } else {
                                    Image(systemName: "arrow.down.doc.fill")
                                }
                                Text(isSubmitting ? "Импортирую..." : "Добавить в медиатеку")
                                    .font(.system(size: 16, weight: .bold))
                            }
                            .foregroundStyle(.white)
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 14)
                            .background(HMColors.brandGradient, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
                        }
                        .buttonStyle(.plain)
                        .disabled(isSubmitting)
                    }
                    .padding(18)
                }
            }
            .navigationTitle("Импорт плейлиста")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button("Закрыть") { dismiss() }
                        .foregroundStyle(.white.opacity(0.8))
                }
            }
            .fileImporter(
                isPresented: $showFileImporter,
                allowedContentTypes: allowedFileTypes,
                allowsMultipleSelection: false
            ) { result in
                switch result {
                case .success(let urls):
                    guard let u = urls.first else { return }
                    let secured = u.startAccessingSecurityScopedResource()
                    defer { if secured { u.stopAccessingSecurityScopedResource() } }
                    if let data = try? Data(contentsOf: u) {
                        selectedFileName = u.lastPathComponent
                        selectedFileData = data
                        errorText = nil
                    } else {
                        errorText = "Не удалось прочитать выбранный файл"
                    }
                case .failure(let err):
                    errorText = err.localizedDescription
                }
            }
        }
    }

    private var linkCodeSection: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Ссылка (Яндекс, VK, Spotify, YouTube, SoundCloud, Google Таблицы) или код плейлиста от друга")
                .font(.system(size: 13))
                .foregroundStyle(HMColors.textSecondary)

            TextField("https://... или код (например X7K9P2M4QA)", text: $urlOrCode)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .padding(13)
                .background(Color.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                .foregroundStyle(.white)

            TextField("Своё название (необязательно)", text: $customTitle)
                .padding(13)
                .background(Color.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                .foregroundStyle(.white)
        }
        .padding(16)
        .liquidGlass(cornerRadius: 20)
    }

    private var yandexSection: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 8) {
                Image(systemName: "lock.shield.fill")
                    .foregroundStyle(HMColors.brandMint)
                Text("Токен уходит по HTTPS только в память на момент чтения списка и нигде не сохраняется.")
                    .font(.system(size: 12.5, weight: .medium))
                    .foregroundStyle(.white.opacity(0.85))
            }
            .padding(10)
            .background(HMColors.brandMint.opacity(0.12), in: RoundedRectangle(cornerRadius: 12, style: .continuous))

            SecureField("Локальный OAuth-токен Яндекс Музыки (y0_...)", text: $yandexToken)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .padding(13)
                .background(Color.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                .foregroundStyle(.white)

            Toggle("Загрузить мой раздел «Мне нравится»", isOn: $yandexLikes)
                .tint(HMColors.brandCoral)
                .foregroundStyle(.white)

            if !yandexLikes {
                TextField("Ссылка на закрытый плейлист Яндекса", text: $yandexPrivateUrl)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .padding(13)
                    .background(Color.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                    .foregroundStyle(.white)
            }

            Button {
                withAnimation { showYandexHelp.toggle() }
            } label: {
                Label(showYandexHelp ? "Скрыть подсказку" : "Где взять токен Яндекса?", systemImage: "questionmark.circle")
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(HMColors.brandCoral)
            }
            .buttonStyle(.plain)

            if showYandexHelp {
                Text("Открой в браузере music.yandex.ru, зайди в свой аккаунт, затем открой OAuth-окно Яндекс Музыки (client_id 23cabbbdc6cd418abb4b39c32c41195d) и скопируй access_token из адресной строки (начинается с y0_).")
                    .font(.system(size: 12))
                    .foregroundStyle(HMColors.textSecondary)
            }
        }
        .padding(16)
        .liquidGlass(cornerRadius: 20)
    }

    private var fileTextSection: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 10) {
                Button {
                    showFileImporter = true
                } label: {
                    HStack {
                        Image(systemName: "doc.badge.plus")
                            .font(.system(size: 18, weight: .semibold))
                            .foregroundStyle(HMColors.brandCoral)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(selectedFileName.isEmpty ? "Выбрать файл (.txt, .csv, .xlsx, .xls, .ods, .m3u)" : selectedFileName)
                                .font(.system(size: 14, weight: .semibold))
                                .foregroundStyle(.white)
                                .lineLimit(1)
                            if let data = selectedFileData {
                                Text(ByteCountFormatter.string(fromByteCount: Int64(data.count), countStyle: .file))
                                    .font(.system(size: 12))
                                    .foregroundStyle(HMColors.brandMint)
                            }
                        }
                        Spacer()
                    }
                }
                .buttonStyle(.plain)

                if selectedFileData != nil {
                    Button("Сброс") {
                        selectedFileName = ""
                        selectedFileData = nil
                    }
                    .font(.system(size: 12, weight: .bold))
                    .foregroundStyle(HMColors.heartRed)
                }
            }
            .padding(13)
            .background(Color.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 14, style: .continuous))

            Text("Или вставь список треков текстом («Исполнитель - Название» по строкам):")
                .font(.system(size: 12.5))
                .foregroundStyle(HMColors.textSecondary)

            TextEditor(text: $rawText)
                .scrollContentBackground(.hidden)
                .frame(minHeight: 110)
                .padding(10)
                .background(Color.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                .foregroundStyle(.white)

            TextField("Название плейлиста (необязательно)", text: $customTitle)
                .padding(13)
                .background(Color.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                .foregroundStyle(.white)
        }
        .padding(16)
        .liquidGlass(cornerRadius: 20)
    }

    private func submit() {
        errorText = nil
        let titleOpt = customTitle.trimmingCharacters(in: .whitespacesAndNewlines)
        isSubmitting = true
        Task {
            defer { isSubmitting = false }
            do {
                let res: ImportPlaylistResponse
                switch tab {
                case .linkCode:
                    let clean = urlOrCode.trimmingCharacters(in: .whitespacesAndNewlines)
                    guard !clean.isEmpty else {
                        errorText = "Вставь ссылку или код плейлиста"
                        return
                    }
                    res = try await apiClient.importPlaylist(
                        url: clean,
                        title: titleOpt.isEmpty ? nil : titleOpt
                    )
                case .yandex:
                    let tok = yandexToken.trimmingCharacters(in: .whitespacesAndNewlines)
                    guard !tok.isEmpty else {
                        errorText = "Вставь OAuth-токен Яндекс Музыки"
                        return
                    }
                    let u = yandexLikes ? nil : yandexPrivateUrl.trimmingCharacters(in: .whitespacesAndNewlines)
                    if !yandexLikes && (u ?? "").isEmpty {
                        errorText = "Укажи ссылку на плейлист или включи «Мне нравится»"
                        return
                    }
                    res = try await apiClient.importPlaylist(
                        url: u,
                        yandexToken: tok,
                        yandexLikes: yandexLikes,
                        title: titleOpt.isEmpty ? nil : titleOpt
                    )
                case .fileText:
                    if let fdata = selectedFileData, !selectedFileName.isEmpty {
                        res = try await apiClient.importPlaylist(
                            title: titleOpt.isEmpty ? nil : titleOpt,
                            filename: selectedFileName,
                            fileData: fdata
                        )
                    } else {
                        let txt = rawText.trimmingCharacters(in: .whitespacesAndNewlines)
                        guard !txt.isEmpty else {
                            errorText = "Выбери файл или вставь список треков"
                            return
                        }
                        res = try await apiClient.importPlaylist(
                            title: titleOpt.isEmpty ? nil : titleOpt,
                            text: txt
                        )
                    }
                }
                if res.ok {
                    playerManager.showToast("✓ Импортировано треков: \(res.importedCount)")
                    dismiss()
                } else {
                    errorText = res.error ?? "Не удалось импортировать плейлист"
                }
            } catch {
                errorText = error.localizedDescription
            }
        }
    }
}
