import CryptoKit
import ImageIO
import SwiftUI
import UIKit

@MainActor
final class ArtworkCache {
    static let shared = ArtworkCache()

    private let mem: NSCache<NSString, UIImage> = {
        let c = NSCache<NSString, UIImage>()
        c.totalCostLimit = 40 * 1024 * 1024
        return c
    }()

    private let session: URLSession = {
        let cfg = URLSessionConfiguration.default
        cfg.urlCache = URLCache(memoryCapacity: 24 * 1024 * 1024, diskCapacity: 100 * 1024 * 1024)
        cfg.requestCachePolicy = .useProtocolCachePolicy
        cfg.httpMaximumConnectionsPerHost = 12
        cfg.waitsForConnectivity = false
        cfg.timeoutIntervalForRequest = 15
        return URLSession(configuration: cfg)
    }()

    private let diskDir: URL? = {
        guard let base = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first else {
            return nil
        }
        let dir = base.appendingPathComponent("HMArtwork", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }()

    private var inFlight: [String: Task<UIImage?, Never>] = [:]
    private let maxDiskBytes: Int = 80 * 1024 * 1024
    private var writesSincePrune: Int = 0

    private nonisolated static func decodeDownsampled(data: Data, maxPixelSize: Int) -> UIImage? {
        let targetPx = max(64, maxPixelSize)
        if let src = CGImageSourceCreateWithData(data as CFData, [kCGImageSourceShouldCache: false] as CFDictionary) {
            let opts: [CFString: Any] = [
                kCGImageSourceCreateThumbnailFromImageAlways: true,
                kCGImageSourceShouldCacheImmediately: true,
                kCGImageSourceCreateThumbnailWithTransform: true,
                kCGImageSourceThumbnailMaxPixelSize: targetPx
            ]
            if let cg = CGImageSourceCreateThumbnailAtIndex(src, 0, opts as CFDictionary) {
                return UIImage(cgImage: cg)
            }
        }
        return UIImage(data: data)?.preparingForDisplay()
    }

    private nonisolated static func decodeDownsampled(url: URL, maxPixelSize: Int) -> UIImage? {
        let targetPx = max(64, maxPixelSize)
        if let src = CGImageSourceCreateWithURL(url as CFURL, [kCGImageSourceShouldCache: false] as CFDictionary) {
            let opts: [CFString: Any] = [
                kCGImageSourceCreateThumbnailFromImageAlways: true,
                kCGImageSourceShouldCacheImmediately: true,
                kCGImageSourceCreateThumbnailWithTransform: true,
                kCGImageSourceThumbnailMaxPixelSize: targetPx
            ]
            if let cg = CGImageSourceCreateThumbnailAtIndex(src, 0, opts as CFDictionary) {
                return UIImage(cgImage: cg)
            }
        }
        return UIImage(contentsOfFile: url.path)?.preparingForDisplay()
    }

    private static func diskKey(for key: String) -> String {
        let digest = SHA256.hash(data: Data(key.utf8))
        return digest.map { String(format: "%02x", $0) }.joined()
    }

    private func diskFileURL(for key: String) -> URL? {
        diskDir?.appendingPathComponent(Self.diskKey(for: key) + ".jpg")
    }

    func image(for key: String) -> UIImage? {
        mem.object(forKey: key as NSString)
    }

    func set(_ img: UIImage, for key: String) {
        let cost = Int(img.size.width * img.size.height * img.scale * img.scale * 4)
        mem.setObject(img, forKey: key as NSString, cost: max(1, cost))
    }

    func loadRemote(key: String, url: URL, maxPixelSize: Int = 220) async -> UIImage? {
        let memKey = "\(key)@\(maxPixelSize)"
        if let hit = mem.object(forKey: memKey as NSString) {
            return hit
        }
        if let diskURL = diskFileURL(for: key), FileManager.default.fileExists(atPath: diskURL.path) {
            let decodedDisk: UIImage? = await Task.detached(priority: .userInitiated) {
                Self.decodeDownsampled(url: diskURL, maxPixelSize: maxPixelSize)
            }.value
            if let decodedDisk {
                set(decodedDisk, for: memKey)
                return decodedDisk
            }
        }
        if let existing = inFlight[memKey] {
            return await existing.value
        }

        let diskTarget = diskFileURL(for: key)
        let urlSess = session
        let task = Task<UIImage?, Never> {
            do {
                let (data, resp) = try await urlSess.data(from: url)
                if let http = resp as? HTTPURLResponse, !(200...299).contains(http.statusCode) {
                    return nil
                }
                guard !data.isEmpty else { return nil }
                let prepared: UIImage? = await Task.detached(priority: .userInitiated) {
                    if let diskTarget {
                        try? data.write(to: diskTarget, options: .atomic)
                    }
                    return Self.decodeDownsampled(data: data, maxPixelSize: maxPixelSize)
                }.value
                return prepared
            } catch {
                return nil
            }
        }
        inFlight[memKey] = task
        let img = await task.value
        inFlight.removeValue(forKey: memKey)
        if let img {
            set(img, for: memKey)
            writesSincePrune += 1
            if writesSincePrune >= 30 {
                writesSincePrune = 0
                pruneDiskIfNeeded()
            }
        }
        return img
    }

    func loadLocalFile(key: String, path: String, maxPixelSize: Int = 220) async -> UIImage? {
        let memKey = "\(key)@\(maxPixelSize)"
        if let hit = mem.object(forKey: memKey as NSString) {
            return hit
        }
        let img: UIImage? = await Task.detached(priority: .userInitiated) {
            Self.decodeDownsampled(url: URL(fileURLWithPath: path), maxPixelSize: maxPixelSize)
        }.value
        if let img {
            set(img, for: memKey)
        }
        return img
    }

    private func pruneDiskIfNeeded() {
        guard let diskDir else { return }
        let limit = maxDiskBytes
        Task.detached(priority: .utility) {
            let fm = FileManager.default
            guard let urls = try? fm.contentsOfDirectory(
                at: diskDir,
                includingPropertiesForKeys: [.fileSizeKey, .contentModificationDateKey],
                options: .skipsHiddenFiles
            ) else { return }
            var entries: [(URL, Int, Date)] = []
            var total = 0
            for u in urls {
                let vals = try? u.resourceValues(forKeys: [.fileSizeKey, .contentModificationDateKey])
                let sz = vals?.fileSize ?? 0
                let dt = vals?.contentModificationDate ?? .distantPast
                total += sz
                entries.append((u, sz, dt))
            }
            guard total > limit else { return }
            for item in entries.sorted(by: { $0.2 < $1.2 }) {
                if total <= Int(Double(limit) * 0.8) { break }
                try? fm.removeItem(at: item.0)
                total -= item.1
            }
        }
    }
}

/// Loads artwork from offline cache, PreviewCovers bundle resources, or authenticated server proxy.
struct TrackArtworkView: View {
    let pathOrName: String
    var fingerprintKey: String = ""
    var cornerRadius: CGFloat = 12
    var isCircular: Bool = false
    var maxPixelSize: Int = 220
    var onImageLoaded: ((UIImage) -> Void)? = nil

    @State private var uiImage: UIImage?

    private func cachedSyncImage() -> UIImage? {
        if !fingerprintKey.isEmpty,
           let cachedOffline = ArtworkCache.shared.image(for: "offline|\(fingerprintKey)@\(maxPixelSize)") {
            return cachedOffline
        }
        if !pathOrName.isEmpty,
           let cachedRemote = ArtworkCache.shared.image(for: "\(pathOrName)@\(maxPixelSize)") {
            return cachedRemote
        }
        return nil
    }

    var body: some View {
        let activeImage = uiImage ?? cachedSyncImage()
        ZStack {
            if let activeImage {
                Image(uiImage: activeImage)
                    .resizable()
                    .scaledToFill()
            } else {
                LinearGradient(
                    colors: [
                        Color(red: 0.16, green: 0.15, blue: 0.22),
                        Color(red: 0.09, green: 0.09, blue: 0.13)
                    ],
                    startPoint: .topLeading,
                    endPoint: .bottomTrailing
                )
                Image(systemName: isCircular ? "music.mic" : "music.note")
                    .font(.system(size: 20, weight: .semibold))
                    .foregroundStyle(.white.opacity(0.35))
            }
        }
        .clipShape(isCircular ? AnyShape(Circle()) : AnyShape(RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)))
        .overlay(
            Group {
                if isCircular {
                    Circle().stroke(Color.white.opacity(0.16), lineWidth: 0.8)
                } else {
                    RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                        .stroke(Color.white.opacity(0.14), lineWidth: 0.8)
                }
            }
        )
        .task(id: "\(pathOrName)|\(fingerprintKey)|\(maxPixelSize)") {
            await loadArtwork()
        }
    }

    private func loadArtwork() async {
        // 1. Offline cover on device (off-main-thread decode + zero @EnvironmentObject churn)
        if !fingerprintKey.isEmpty,
           let offlineURL = OfflineManager.cachedLocalCoverURL(for: fingerprintKey) {
            if let img = await ArtworkCache.shared.loadLocalFile(
                key: "offline|\(fingerprintKey)",
                path: offlineURL.path,
                maxPixelSize: maxPixelSize
            ) {
                if self.uiImage !== img { self.uiImage = img }
                onImageLoaded?(img)
                return
            }
        }

        guard !pathOrName.isEmpty else {
            self.uiImage = nil
            return
        }
        if let cached = ArtworkCache.shared.image(for: "\(pathOrName)@\(maxPixelSize)") {
            if self.uiImage !== cached { self.uiImage = cached }
            onImageLoaded?(cached)
            return
        }

        // 2. Preview bundle cover (e.g. "cov_00.jpg")
        if !pathOrName.contains("/") {
            let bundlePath = Bundle.main.path(forResource: pathOrName, ofType: nil, inDirectory: "PreviewCovers")
                ?? Bundle.main.path(forResource: pathOrName, ofType: nil)
            if let p = bundlePath,
               let img = await ArtworkCache.shared.loadLocalFile(
                   key: pathOrName,
                   path: p,
                   maxPixelSize: maxPixelSize
               ) {
                if self.uiImage !== img { self.uiImage = img }
                onImageLoaded?(img)
                return
            }
        }

        // Clear stale image before fetching new remote cover
        self.uiImage = nil

        // 3. Remote server cover proxy (memory LRU + persistent disk cache + request coalescing)
        guard let url = APIClient.shared?.authenticatedURL(for: pathOrName) else { return }
        if let img = await ArtworkCache.shared.loadRemote(key: pathOrName, url: url, maxPixelSize: maxPixelSize) {
            self.uiImage = img
            onImageLoaded?(img)
        }
    }
}

struct AnyShape: Shape, @unchecked Sendable {
    private let builder: (CGRect) -> Path
    init<S: Shape>(_ shape: S) {
        builder = { rect in shape.path(in: rect) }
    }
    func path(in rect: CGRect) -> Path {
        builder(rect)
    }
}

struct TrackRowView: View, Equatable {
    let track: Track
    let isCurrent: Bool
    let isPlaying: Bool
    let isLiked: Bool
    let isDownloaded: Bool
    var isDownloading: Bool = false
    let onTap: () -> Void
    let onToggleLike: () -> Void
    var onPlayNext: (() -> Void)? = nil
    var onDownload: (() -> Void)? = nil
    var onShare: (() -> Void)? = nil

    static func == (lhs: TrackRowView, rhs: TrackRowView) -> Bool {
        lhs.track.uniqueKey == rhs.track.uniqueKey
            && lhs.isCurrent == rhs.isCurrent
            && lhs.isPlaying == rhs.isPlaying
            && lhs.isLiked == rhs.isLiked
            && lhs.isDownloaded == rhs.isDownloaded
            && lhs.isDownloading == rhs.isDownloading
            && (lhs.onPlayNext != nil) == (rhs.onPlayNext != nil)
            && (lhs.onDownload != nil) == (rhs.onDownload != nil)
            && (lhs.onShare != nil) == (rhs.onShare != nil)
    }

    var body: some View {
        HStack(spacing: 12) {
            Button(action: onTap) {
                HStack(spacing: 12) {
                    ZStack {
                        TrackArtworkView(
                            pathOrName: track.coverProxyPath,
                            fingerprintKey: track.uniqueKey,
                            cornerRadius: 10
                        )
                        .frame(width: 52, height: 52)

                        if isCurrent {
                            RoundedRectangle(cornerRadius: 10, style: .continuous)
                                .fill(Color.black.opacity(0.48))
                                .frame(width: 52, height: 52)
                            Image(systemName: isPlaying ? "waveform" : "pause.fill")
                                .font(.system(size: 16, weight: .bold))
                                .foregroundStyle(HMColors.brandCoral)
                                .symbolEffect(.variableColor.iterative, isActive: isPlaying)
                        }
                    }

                    VStack(alignment: .leading, spacing: 3) {
                        Text(track.title)
                            .font(.system(size: 15, weight: .semibold))
                            .foregroundStyle(isCurrent ? HMColors.brandCoral : .white)
                            .lineLimit(1)

                        HStack(spacing: 6) {
                            if isDownloaded {
                                Image(systemName: "arrow.down.circle.fill")
                                    .font(.system(size: 11))
                                    .foregroundStyle(HMColors.brandMint)
                            }
                            Text(track.artist)
                                .font(.system(size: 13))
                                .foregroundStyle(HMColors.textSecondary)
                                .lineLimit(1)
                        }
                    }

                    Spacer(minLength: 6)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)

            HStack(spacing: 10) {
                if let onPlayNext, !isCurrent {
                    Button(action: onPlayNext) {
                        Image(systemName: "text.line.first.and.arrowtriangle.forward")
                            .font(.system(size: 16, weight: .semibold))
                            .foregroundStyle(.white.opacity(0.68))
                            .frame(width: 28, height: 32)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Играть далее")
                }

                if isDownloading {
                    ProgressView()
                        .tint(.white)
                        .scaleEffect(0.75)
                        .frame(width: 22, height: 22)
                } else if let onDownload, !isDownloaded {
                    Button(action: onDownload) {
                        Image(systemName: "arrow.down.circle")
                            .font(.system(size: 18))
                            .foregroundStyle(.white.opacity(0.55))
                    }
                    .buttonStyle(.plain)
                }

                Button(action: onToggleLike) {
                    Image(systemName: isLiked ? "heart.fill" : "heart")
                        .font(.system(size: 18, weight: .semibold))
                        .foregroundStyle(isLiked ? HMColors.heartRed : .white.opacity(0.48))
                        .scaleEffect(isLiked ? 1.08 : 1.0)
                        .animation(.spring(response: 0.28, dampingFraction: 0.55), value: isLiked)
                }
                .buttonStyle(.plain)
            }
        }
        .padding(.vertical, 6)
        .contextMenu {
            if let onPlayNext {
                Button {
                    onPlayNext()
                } label: {
                    Label("Играть далее", systemImage: "text.line.first.and.arrowtriangle.forward")
                }
            }
            if let onShare {
                Button {
                    onShare()
                } label: {
                    Label("Поделиться с другом", systemImage: "paperplane")
                }
            }
            Button {
                onToggleLike()
            } label: {
                Label(isLiked ? "Убрать из Любимых" : "В Любимые", systemImage: isLiked ? "heart.slash" : "heart")
            }
            if let onDownload, !isDownloaded {
                Button {
                    onDownload()
                } label: {
                    Label("Скачать офлайн", systemImage: "arrow.down.circle")
                }
            }
        }
    }
}

struct PlaylistGridCover: View {
    let covers: [String]
    let source: String
    var cornerRadius: CGFloat = 18

    var body: some View {
        ZStack(alignment: .bottomTrailing) {
            Group {
                if source == "favorites" && covers.isEmpty {
                    ZStack {
                        HMColors.brandGradient
                        Image(systemName: "heart.fill")
                            .font(.system(size: 36, weight: .bold))
                            .foregroundStyle(.white)
                    }
                } else if covers.count >= 4 {
                    VStack(spacing: 1.5) {
                        HStack(spacing: 1.5) {
                            TrackArtworkView(pathOrName: covers[0], cornerRadius: 0)
                            TrackArtworkView(pathOrName: covers[1], cornerRadius: 0)
                        }
                        HStack(spacing: 1.5) {
                            TrackArtworkView(pathOrName: covers[2], cornerRadius: 0)
                            TrackArtworkView(pathOrName: covers[3], cornerRadius: 0)
                        }
                    }
                } else if let first = covers.first {
                    TrackArtworkView(pathOrName: first, cornerRadius: cornerRadius)
                } else {
                    ZStack {
                        LinearGradient(
                            colors: [Color(red: 0.22, green: 0.20, blue: 0.32), Color(red: 0.10, green: 0.10, blue: 0.15)],
                            startPoint: .topLeading,
                            endPoint: .bottomTrailing
                        )
                        Image(systemName: "music.note.list")
                            .font(.system(size: 28, weight: .semibold))
                            .foregroundStyle(.white.opacity(0.55))
                    }
                }
            }

            if source == "favorites" && !covers.isEmpty {
                Image(systemName: "heart.fill")
                    .font(.system(size: 14, weight: .bold))
                    .foregroundStyle(HMColors.heartRed)
                    .padding(8)
                    .background(Color(red: 0.08, green: 0.09, blue: 0.13).opacity(0.78), in: Circle())
                    .overlay(Circle().stroke(Color.white.opacity(0.25), lineWidth: 0.8))
                    .padding(10)
            }
        }
        .clipShape(RoundedRectangle(cornerRadius: cornerRadius, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                .stroke(Color.white.opacity(0.16), lineWidth: 0.8)
        )
    }
}

struct BatchDownloadBanner: View {
    @EnvironmentObject private var offlineManager: OfflineManager

    var body: some View {
        if let title = offlineManager.batchTitle {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Image(systemName: "arrow.down.circle.fill")
                        .foregroundStyle(HMColors.brandCoral)
                    Text("Скачиваю: \(title)")
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundStyle(.white)
                        .lineLimit(1)
                    Spacer()
                    Text("\(offlineManager.batchCompleted)/\(offlineManager.batchTotal)")
                        .font(.system(size: 12, weight: .bold, design: .monospaced))
                        .foregroundStyle(.white.opacity(0.85))
                    Button {
                        offlineManager.cancelBatch()
                    } label: {
                        Image(systemName: "xmark.circle.fill")
                            .foregroundStyle(.white.opacity(0.55))
                    }
                    .buttonStyle(.plain)
                }

                ProgressView(
                    value: Double(offlineManager.batchCompleted),
                    total: Double(max(1, offlineManager.batchTotal))
                )
                .tint(HMColors.brandCoral)

                if !offlineManager.batchCurrentTrackName.isEmpty {
                    Text(offlineManager.batchCurrentTrackName)
                        .font(.system(size: 11))
                        .foregroundStyle(HMColors.textSecondary)
                        .lineLimit(1)
                }
            }
            .padding(14)
            .liquidGlass(cornerRadius: 18)
        }
    }
}
