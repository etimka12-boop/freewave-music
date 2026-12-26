import SwiftUI

@main
struct FreeWaveApp: App {
    @Environment(\.scenePhase) private var scenePhase
    @StateObject private var apiClient = APIClient()
    @StateObject private var offlineManager = OfflineManager()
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
                    if apiClient.isPreviewMode,
                       playerManager.currentTrack == nil,
                       let pd = apiClient.previewData,
                       let first = pd.recent.first ?? pd.favorites.first {
                        playerManager.play(track: first, in: pd.recent + pd.favorites, waveMode: "balance")
                    }
                }
                .onChange(of: scenePhase) { _, phase in
                    if phase == .active {
                        Task {
                            await apiClient.checkConnectionAndRecover()
                        }
                    }
                }
        }
    }
}
