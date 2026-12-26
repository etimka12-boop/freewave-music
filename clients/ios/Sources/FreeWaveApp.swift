import SwiftUI
import UIKit

final class FreeWaveAppDelegate: NSObject, UIApplicationDelegate {
    func application(
        _ application: UIApplication,
        handleEventsForBackgroundURLSession identifier: String,
        completionHandler: @escaping () -> Void
    ) {
        OfflineManager.shared.handleBackgroundSessionEvents(
            identifier: identifier,
            completionHandler: completionHandler
        )
    }
}

@main
struct FreeWaveApp: App {
    @UIApplicationDelegateAdaptor(FreeWaveAppDelegate.self) private var appDelegate
    @Environment(\.scenePhase) private var scenePhase
    @StateObject private var apiClient = APIClient()
    @StateObject private var offlineManager = OfflineManager.shared
    @StateObject private var playerManager = AudioPlayerManager()

    var body: some Scene {
        WindowGroup {
            RootTabView()
                .environmentObject(apiClient)
                .environmentObject(offlineManager)
                .environmentObject(playerManager)
                .environmentObject(playerManager.progressStore)
                .environmentObject(playerManager.equalizer)
                .preferredColorScheme(.dark)
                .onAppear {
                    playerManager.bind(apiClient: apiClient, offlineManager: offlineManager)
                    offlineManager.resumePendingIfNeeded()
                    if apiClient.isPreviewMode,
                       playerManager.currentTrack == nil,
                       let pd = apiClient.previewData,
                       let first = pd.recent.first ?? pd.favorites.first {
                        playerManager.play(track: first, in: pd.recent + pd.favorites, waveMode: "balance")
                    }
                }
                .onChange(of: scenePhase) { _, phase in
                    if phase == .active {
                        offlineManager.resumePendingIfNeeded()
                        Task {
                            await apiClient.checkConnectionAndRecover()
                        }
                    }
                }
        }
    }
}
