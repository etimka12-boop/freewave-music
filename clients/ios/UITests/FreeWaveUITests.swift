import XCTest

final class FreeWaveUITests: XCTestCase {
    override func setUpWithError() throws {
        continueAfterFailure = true
    }

    private func capture(_ name: String) {
        let shot = XCUIScreen.main.screenshot()
        let attachment = XCTAttachment(screenshot: shot)
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
    }

    func testWalkthroughPreview() throws {
        let app = XCUIApplication()
        app.launchArguments = ["--ui-preview"]
        app.launch()

        // 1. Home screen with flagship centerpiece Wave Hero + Editorial Covers + Floating Dock
        let waveBtn = app.buttons["wave_play_button"]
        _ = waveBtn.waitForExistence(timeout: 10)
        sleep(1)
        capture("01_home")

        // 2. Open Now Playing full-screen Vinyl-Sleeve player
        let miniPlayer = app.buttons["mini_player"]
        if miniPlayer.waitForExistence(timeout: 4) {
            miniPlayer.tap()
        } else if waveBtn.exists {
            waveBtn.tap()
        }
        let closeBtn = app.buttons["now_playing_close"]
        _ = closeBtn.waitForExistence(timeout: 6)
        sleep(1)
        capture("02_now_playing")

        if closeBtn.exists {
            closeBtn.tap()
            sleep(1)
        }

        // 3. Library tab via custom Floating Glass Dock
        let libraryTab = app.buttons["dock_tab_1"]
        if libraryTab.waitForExistence(timeout: 4) {
            libraryTab.tap()
            sleep(1)
            capture("03_library")

            // 4. Inside Любимые playlist detail (2x2 mosaic + Скачать всё)
            let favCard = app.buttons["favorites_card"]
            if favCard.waitForExistence(timeout: 4) {
                favCard.tap()
                sleep(1)
                capture("04_playlist_detail")
            }
        }

        // 5. Search tab via custom Floating Glass Dock
        let searchTab = app.buttons["dock_tab_2"]
        if searchTab.waitForExistence(timeout: 4) {
            searchTab.tap()
            sleep(1)
            capture("05_search")

            // 6. Artist card detail (Atmospheric header + Russian < Назад + deduplicated hits)
            let artistCard = app.buttons["first_artist_card"]
            if artistCard.waitForExistence(timeout: 5) {
                artistCard.tap()
                sleep(1)
                capture("06_artist")
            }
        }
    }
}
