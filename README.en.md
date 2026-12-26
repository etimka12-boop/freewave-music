<div align="center">

<img src="docs/logo.png" alt="FreeWave Logo" width="140" height="140" style="border-radius: 28px;" />

# 🎧 FreeWave v2.0

### Open-Source Self-Hosted Music Ecosystem: Telegram Bot + Native iOS, Windows (Rust) & Android Apps

**No subscriptions. No ads. Your own self-hosted personal audio library & smart music player on your own hardware.**

[![Русский](https://img.shields.io/badge/README-Русский-06B6D4?style=for-the-badge)](README.md)
[![English](https://img.shields.io/badge/README-English-8B5CF6?style=for-the-badge)](README.en.md)
[![Setup Guide](https://img.shields.io/badge/Full_Guide-SELF__HOSTING-22C55E?style=for-the-badge)](docs/SELF_HOSTING_GUIDE.en.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-3776AB?style=for-the-badge)](LICENSE)

[Ecosystem](#-what-is-included-in-freewave-v20) • [Quick Start](#-server-quick-start-2-minutes) • [Universal Clients](#-universal-clients-ios--windows--android) • [Custom Fork Builds](#-optional-fork--pre-bake-your-server-url) • [Configuration](#-configuration-env)

</div>

---

## 🚀 What is included in FreeWave v2.0?

**FreeWave** pairs a smart Telegram audio bot and fast HTTP streaming backend with three native clients — all synced over one lightweight SQLite library:

1. **🤖 Server & Telegram Bot (Python 3.12 + aiohttp + aiogram):**
   - **Original Editions & Quality Check:** Multi-source lookup with automated silence/cutout detection (`ffprobe`), album covers, and ID3/MP4 tagging (no third-party mirror domains ship preconfigured by default).
   - **My Wave, Daily Mix, New Releases & Friend Blend:** Self-learning recommendation engine with modes/vibes, automated DJ crossfade mixes, and taste compatibility matching.
   - **Playlist Import & Live Sync:** Import from Yandex Music (including in-app OAuth helper), VK, Spotify, YouTube, SoundCloud, spreadsheets (`.xlsx/.xls/.ods/.csv/.txt`), and Google Sheets.
   - **Social Sharing & Inbox:** Share tracks or full playlists directly with other users on your server or via clone codes.
   - **Private Club or Donation Support:** Invite-only via `/invite` OR open mode with hourly rate limits and optional **Telegram Stars ⭐** / crypto tips to help cover private server costs.

2. **📱 Native iOS App (`clients/ios` — SwiftUI + AVPlayer):**
   - 120Hz Liquid Glass UI, vinyl turntable player with DJ effects (Slowed+Reverb, Nightcore, Lo-Fi, 8D), offline cache for tracks/playlists, lock-screen controls, and **FreeWave Connect** handoff to PC.

3. **💻 Native Windows App (`clients/windows` — Pure Rust + egui + rodio):**
   - Zero WebView2 / Zero Electron, tiny RAM footprint, instant tray & SMTC media-key controls even while hidden, seamless audio output device auto-switching (headphones ↔ speakers), smooth crossfade, 5-band equalizer, and Connect receiver.

4. **🤖 Native Android App (`clients/android` — Kotlin + Jetpack Compose + Media3 ExoPlayer):**
   - Background Media3 playback with ❤️/👎 lock-screen actions, offline track cache, equalizer, and Connect handoff.

---

## ⚡ Server Quick Start (2 Minutes)

> Detailed walkthrough covering `@BotFather`, Docker/systemd, Caddy/Nginx HTTPS, Cloudflare Tunnel, Tailscale, and SideStore iOS installation: **[docs/SELF_HOSTING_GUIDE.en.md](docs/SELF_HOSTING_GUIDE.en.md)** *(🇷🇺 [Русский гайд](docs/SELF_HOSTING_GUIDE.md))*.

### 1. Create a Telegram Bot
- Open **[@BotFather](https://t.me/BotFather)** → `/newbot` → copy your **`BOT_TOKEN`**.
- Open **[@userinfobot](https://t.me/userinfobot)** → copy your numeric user ID (`ADMIN_IDS`).

### 2. Start the Server with Docker Compose
```bash
git clone https://github.com/etimka12-boop/freewave-music.git
cd freewave-music
cp .env.example .env
nano .env   # Fill in BOT_TOKEN, ADMIN_IDS, APP_API_ENABLED=true
docker compose up -d --build
```
*(Or run natively on Linux via `./install.sh` + `deploy/freewave.service.example`.)*

### 3. Put Port `8098` Behind HTTPS (for Mobile/WAN Clients)
- **Caddy (automatic Let's Encrypt SSL):** `deploy/Caddyfile.example`
- **Nginx + Certbot:** `deploy/nginx.conf.example`
- **No public IP?** Use **Cloudflare Tunnel** (`cloudflared` → `http://127.0.0.1:8098`) or **Tailscale** (`tailscale serve --bg 8098`).

Verify the health and public discovery endpoints:
```bash
curl -s https://music.example.com/health
# {"ok":true,"app":"FreeWave"}
curl -s https://music.example.com/api/app/public_info
# {"ok":true,"app_name":"FreeWave","bot_username":"your_bot","auth_mode":"telegram_code"}
```

---

## 📲 Universal Clients (iOS / Windows / Android)

Download the universal builds directly from **[Releases](../../releases)**:
- `FreeWave-Windows-Setup.exe` & `FreeWave-Windows-Portable.exe`
- `FreeWave-Android-Universal.apk`
- `FreeWave-iOS-Universal.ipa` *(install with [SideStore](https://docs.sidestore.io), AltStore, or Sideloadly)*

These builds ship **without any hardcoded server or personal credentials**:
1. Enter your server URL (e.g. `https://music.example.com`) and click **Connect**.
2. The client queries `/api/app/public_info` and displays a direct button to open **your** Telegram bot (`@your_bot`).
3. Grab a one-time 6-digit `/app` login code from your bot and sign in.

---

## 🛠 Optional: Fork & Pre-Bake Your Server URL

Want zero-config apps where users only enter a 6-digit Telegram code?
1. Fork this repository.
2. In **Settings → Secrets and variables → Actions**, add `FREEWAVE_API_URL` (`https://music.example.com`).
3. *(Optional for Android update continuity)* Add `ANDROID_KEYSTORE_B64`, `ANDROID_KEYSTORE_PASS`, `ANDROID_KEY_ALIAS`, `ANDROID_KEY_PASS`.
4. Trigger **Actions → FreeWave Universal Release & Checks → Run workflow** to build pre-configured `.ipa`, `.apk`, and `.exe` binaries automatically.

---

## 🆚 Why FreeWave?

| Feature | FreeWave v2.0 | Spotify / Apple Music | Navidrome / Jellyfin |
| :--- | :---: | :---: | :---: |
| **Zero subscriptions & audio-cutout guard** | ✅ | ❌ | ⚠️ Bring your own files |
| **Automatic My Wave / Daily Mix / Friend Blend** | ✅ | ✅ | ❌ |
| **Native iOS (120Hz SwiftUI), Windows (Rust) & Android** | ✅ | ✅ | ⚠️ Web / 3rd-party |
| **1-click playlist import (Spotify / YT / VK / Yandex / Sheets)** | ✅ | ❌ | ❌ |
| **Telegram Bot + Inline search + Connect handoff** | ✅ | ⚠️ Connect only | ❌ |

---

## ⚙️ Configuration (`.env`)

| Variable | Default | Description |
| :--- | :--- | :--- |
| `BOT_TOKEN` | — | **Required.** Telegram token from `@BotFather` |
| `ADMIN_IDS` | `""` | **Required.** Comma-separated Telegram numeric admin IDs |
| `APP_API_ENABLED` | `true` | Enables HTTP API on `:8098` for iOS / Windows / Android |
| `APP_API_PORT` | `8098` | HTTP API listening port |
| `APP_AUDIO_CACHE_GB` | `8.0` | Max disk cache in GB (LRU-pruned) for client audio streaming |
| `OPEN_MODE` | `false` | `false` = invite-only (`/invite`); `true` = open access |
| `USER_HOURLY_NEW_LIMIT` | `40` | Hourly limit for uncached downloads in open mode |
| `LASTFM_API_KEY` | `""` | Optional: boosts My Wave & Friend Blend genre matching |
| `PROXY_URL` | `""` | Optional: HTTP/SOCKS5 proxy for YouTube/Deezer access |
| `STORAGE_CHANNEL_ID` | `""` | Optional: private Telegram channel ID for Zero-Disk bot cache |
| `TIMEZONE` | `UTC` | Scheduler timezone (Daily Mix & New Releases) |

---

## ⚖️ Legal Notice & Disclaimer

- This software is provided **"AS IS"** under the **[MIT License](LICENSE)** strictly for personal, self-hosted, research, and educational purposes.
- **No copyrighted audio files are hosted in this repository**, and **no preconfigured third-party mirror domains ship in the public code**. Any external metadata or media endpoints are optionally configured solely by the individual server operator.
- The author does not operate public streaming instances for end users and assumes zero liability for how third parties deploy or configure the software.
- Every self-hoster is solely responsible for complying with all applicable copyright, intellectual property, and local laws (including DMCA) as well as third-party service terms.
- All third-party product names belong to their respective owners and are referenced strictly to describe playlist metadata import compatibility.

---

## 📄 License

Released under the **[MIT License](LICENSE)**. Self-host freely, customize your server and clients, and share music without corporate locks.
