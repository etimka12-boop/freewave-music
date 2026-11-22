<div align="center">

<img src="docs/logo.png" alt="FreeWave Logo" width="140" height="140" style="border-radius: 28px;" />

# 🎧 FreeWave

### Free, Open-Source, Self-Hosted Alternative to Spotify, Yandex Music & Apple Music — Right Inside Telegram

**No subscriptions. No censorship. No region locks. No ads. No corporate algorithms.**  
Host it in 2 minutes for yourself, your family & close friends for **$0/month** — or run a public community instance and monetize it with built-in **Telegram Stars ⭐** and crypto donations.

[![English](https://img.shields.io/badge/README-English-8B5CF6?style=for-the-badge)](README.md)
[![Русский](https://img.shields.io/badge/README-Русский-06B6D4?style=for-the-badge)](README.ru.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-22C55E?style=for-the-badge)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12+-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Docker Ready](https://img.shields.io/badge/Docker-Compose%20Ready-2496ED?style=for-the-badge&logo=docker&logoColor=white)](docker-compose.yml)

[Why FreeWave?](#-why-freewave) • [Comparison](#-freewave-vs-spotify--yandex-music--apple-music) • [Features](#-key-features) • [Quick Start](#-quick-start-2-minutes) • [Hosting & Monetization](#-hosting-modes-free-family-server-or-monetized-bot) • [FAQ](#-faq) • [Support](#-support-the-project)

</div>

---

## 🔥 Why FreeWave?

Big streaming corporations keep raising subscription prices while giving you **less**:
- Tracks silently disappear due to licensing disputes and regional sanctions.
- Albums get replaced with **censored / muted edits** overnight without asking you.
- Free tiers drown you in unskippable ads and lock basic features behind paywalls.
- Your listening history is harvested, locked inside a proprietary app, and sold to advertisers.

**FreeWave** turns Telegram — the app you already have on **iOS, Android, CarPlay, Windows, macOS, and Linux** — into your own private, uncensored music streaming platform powered by a self-learning recommendation engine (**My Wave**, **Daily Mix**, **New Releases Radar**, and **Friend Blend**).

You control the server. You control the invite list. You store **0 GB of MP3s on disk** thanks to Telegram's native audio cache.

---

## 📊 FreeWave vs Spotify / Yandex Music / Apple Music

| Feature | 🎧 **FreeWave (Self-Hosted)** | Spotify | Yandex Music | Apple Music / VK |
| :--- | :---: | :---: | :---: | :---: |
| **Monthly subscription** | **$0 (Forever)** | Paid | Paid | Paid |
| **Ads & paywalls** | **Zero** | Ads on free tier | Paywalled | Ads / Paywalled |
| **Uncensored original audio** | ✅ Automatic detection & fallback | ❌ Region-locked | ❌ Heavy censorship | ❌ Censored / geo-blocked |
| **Smart "My Wave" / Endless Radio** | ✅ Self-learning (3 modes + track seed) | ✅ | ✅ | ⚠️ Basic |
| **Daily Mix & New Releases Radar** | ✅ Automated (09:00 & Fridays) | ✅ | ✅ | ⚠️ Limited |
| **Friend Taste Match (Blend)** | ✅ Compatibility % + shared mix | ✅ | ❌ | ❌ |
| **1-Tap Playlist Import** | ✅ Yandex, Spotify, VK, YouTube, `.txt`/`.csv` | ❌ Locked-in | ❌ Locked-in | ❌ Locked-in |
| **Offline Playback & CarPlay** | ✅ Native Telegram player & cache | Paid only | Paid only | Paid only |
| **Inline sharing in any chat** | ✅ `@yourbot <query>` | Link only | Link only | Link only |
| **Private server / Zero tracking** | ✅ 100% yours (SQLite WAL) | ❌ | ❌ | ❌ |
| **Monetize your own instance** | ✅ Built-in Telegram Stars ⭐ + Crypto | ❌ | ❌ | ❌ |

---

## ✨ Key Features

### 🧠 Self-Learning Taste Engine (Spotify & Yandex "My Wave" Replacement)
- **Unified Taste Profile (`/taste`):** Every imported playlist, ❤️ like, 🔥 reaction, 👎 dislike, and play builds your private taste graph (enriched via Deezer, Last.fm tags, and YouTube Music radio).
- **🌊 My Wave (`/wave`):** Streams batches of 10 tailored tracks with 3 live modes — **Balanced**, **Discovery**, and **Familiar** — plus **"Wave from this track"** (`🌊` button under any song). Rate tracks with inline buttons **or native Telegram emoji reactions (❤️ / 🔥 / 👎)** and the next batch adapts instantly, automatically filtering out disliked artists and genres.
- **✨ Daily Mix (`/mix`):** Personalized 10-track mix delivered automatically every morning at `09:00` (configurable timezone).
- **🆕 New Releases Radar (`/releases`):** Tracks your favorite artists via Deezer and notifies you every Friday at `12:00` with 1-tap download buttons.
- **🤝 Friend Blend (`/blend`):** Send a Blend link to a friend — FreeWave computes your taste compatibility percentage (shared artists + genre vibe) and builds a shared 10-track Blend playlist for both of you.

### 🔓 Uncensored Audio Resolution Pipeline
- **Multi-Source Fallback:** Searches direct pre-censorship MP3 mirrors, SoundCloud, uncensored YouTube reuploads, and YouTube / YT Music via `yt-dlp`.
- **Smart Censorship Filter:** Scores candidates using upload-date cutoffs, title/tag heuristics, and an **`ffprobe` mid-track silence-cutout detector** that catches muted/censored edits.
- **iOS, Android & CarPlay Ready:** Automatically guarantees native MP3 / M4A (AAC) container compatibility and embeds crisp album cover art + ID3/MP4 tags (`mutagen` + `Pillow`).

### 📂 Effortless Playlist Migration & Sharing
- **Import from Anywhere:** Just paste a link to a **Yandex Music**, **Spotify**, **VK Music**, or **YouTube** playlist/album/track — or send a `.txt` / `.csv` file (`Artist - Title` per line).
- **Live Sync & Search:** Pull newly added tracks from your external playlists in one tap (`🔄 Sync`), search inside large playlists, download in parallel batches (`+10` / `+25`), export to your own Telegram channel (`📢`), or generate a shareable clone link (`🔗`) for friends.
- **Inline Mode Everywhere:** Type `@yourbot <song or artist>` in any Telegram chat to send cached audio natively or drop a 1-tap download card.

### ⚡ Lightweight, Zero-Disk & Hardware-Safe
- **Zero-Disk Telegram Storage Channel (`/set_storage`):** Bind any private Telegram channel as your bot's cache. Cached tracks are served instantly via `copyMessage` / `file_id` — **0 GB of music stays on your server disk** (temporary files are wiped immediately after upload).
- **Runs on Anything:** Comfortable on a **$3/mo VPS, Raspberry Pi, old mini-PC, or home NAS** (`< 512 MB RAM`).
- **Built-in Hardware Guard:** Monitors CPU temperature (`/sys/class/thermal`), available RAM (`/proc/meminfo`), and enforces a priority semaphore so interactive searches always preempt background playlist imports.
- **Bilingual RU / EN UI & Auto-Branding:** Auto-detects user language, supports `/lang` switching, and includes `/brand` to apply localized bot descriptions, commands, and a procedurally generated 1024×1024 neon soundwave avatar!

---

## 🚀 Quick Start (2 Minutes)

### Prerequisites
1. Create a bot in Telegram via **[@BotFather](https://t.me/BotFather)** (`/newbot`) and copy the **`BOT_TOKEN`**.
   - *(Optional, recommended)* Enable Inline Mode in `@BotFather` → `/setinline`.
2. Get your numeric Telegram User ID via **[@userinfobot](https://t.me/userinfobot)** (for `ADMIN_IDS`).
3. *(Optional)* Grab a free **[Last.fm API key](https://www.last.fm/api/account/create)** for richer genre/vibe matching in My Wave & Blend.

---

### Option 1: Docker Compose (Recommended — Any OS / VPS / NAS)

```bash
git clone https://github.com/etimka12-boop/freewave-music.git
cd freewave-music
cp .env.example .env
nano .env   # Fill in BOT_TOKEN and ADMIN_IDS
docker compose up -d --build
```

Check logs:
```bash
docker compose logs -f
```

> **Using a proxy on the host machine?** Set `PROXY_URL=http://127.0.0.1:8080` in `.env` and uncomment `network_mode: host` in `docker-compose.yml`.

---

### Option 2: 1-Command Native Installer (Linux / VPS / Raspberry Pi)

Requires **Python 3.12+** and **`ffmpeg`** (`sudo apt update && sudo apt install -y python3 python3-venv ffmpeg nodejs`).

```bash
git clone https://github.com/etimka12-boop/freewave-music.git
cd freewave-music
chmod +x install.sh
./install.sh
```

The installer sets up `.venv`, installs dependencies, and walks you through creating `.env`.

**Run in the background with systemd:**
```bash
sudo cp deploy/freewave.service.example /etc/systemd/system/freewave.service
sudo nano /etc/systemd/system/freewave.service   # Set your User and path
sudo systemctl daemon-reload
sudo systemctl enable --now freewave.service
```

---

### Option 3: Manual Run (Linux / macOS / Windows)

```bash
git clone https://github.com/etimka12-boop/freewave-music.git
cd freewave-music
python3.12 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # Edit BOT_TOKEN & ADMIN_IDS
python run.py
```

---

### First-Launch Checklist (Inside Telegram)

1. Open your bot and press **`/start`** — you are automatically registered as Admin.
2. Run **`/brand`** — automatically configures RU/EN descriptions & command menus via Bot API and sends you a crisp 1024×1024 avatar PNG to forward to `@BotFather → /setuserpic`.
3. *(Recommended)* Create a **private Telegram channel**, add your bot as Admin (post/delete messages), and run **`/set_storage`** to enable Zero-Disk shared caching.
4. Open **`/admin`** to manage access mode, create invite links, or view server health & stats.

---

## 💰 Hosting Modes: Free Family Server OR Monetized Bot

FreeWave is released under the permissive **MIT License** — use it privately for free, share it with your community, or build a monetized Telegram service on top of it:

### 🔒 Mode A: Private Server for Yourself, Family & Close Friends (`OPEN_MODE=false`)
- Only you and people with your invite links can access the bot.
- Generate controlled invites right in Telegram:
  - `/invite 1 7 Mom` — single-use invite valid for 7 days
  - `/invite 15 30 Friends` — 15 activations valid for 30 days
- View active invites (`/invites`), revoke any link, or ban/unban users (`/users`, `/ban <id>`).

### 🌍 Mode B: Public Community & Built-In Monetization (`OPEN_MODE=true`)
- Open access for anyone, protected by a configurable hourly quota for **new (uncached)** tracks (`USER_HOURLY_NEW_LIMIT=20`; cached tracks stay instant & unlimited).
- **Built-in Telegram Stars (`XTR`) Supporter Tier:** Users tap **`💝 Support` (`/donate`)** and pay with Telegram Stars (25 / 50 / 100 / 250 / 500 ⭐) natively inside Telegram — no Stripe, no PayPal, no third-party payment gateway! Payment automatically grants **30 days of unlimited new downloads** and notifies admins.
- **Your Own Crypto Wallets:** Run `/set_wallets` inside Telegram to display your own tap-to-copy crypto addresses in `/donate`:
  ```text
  /set_wallets
  TON: UQ...
  USDT (TRC-20): T...
  BTC: bc1...
  ```
- Toggle between Private and Public modes live anytime with `/mode`.

---

## ⚙️ Configuration Reference (`.env`)

| Variable | Required | Default | Description |
| :--- | :---: | :--- | :--- |
| `BOT_TOKEN` | **Yes** | — | Telegram bot token from `@BotFather` |
| `ADMIN_IDS` | **Yes** | `""` | Comma-separated numeric Telegram IDs of admins |
| `LASTFM_API_KEY` | No | `""` | Free Last.fm API key (improves My Wave, Daily Mix & Blend tags) |
| `PROXY_URL` | No | `""` | Optional HTTP/SOCKS5 proxy (`http://host:port` or `socks5://host:port`) |
| `DATA_DIR` | No | `./data` | SQLite database, daily backups, temp transcode dir & assets |
| `FFMPEG_BIN` | No | `ffmpeg` | Path to `ffmpeg` executable |
| `TIMEZONE` | No | `UTC` | IANA timezone for `09:00` Daily Mix & Fri `12:00` New Releases |
| `OPEN_MODE` | No | `false` | `false` = invite-only; `true` = open public access |
| `USER_HOURLY_NEW_LIMIT` | No | `20` | Hourly uncached download limit per user (lifted for 30d Stars supporters) |
| `STORAGE_CHANNEL_ID` | No | `""` | Private channel ID (`-100...`) for Zero-Disk `copyMessage` cache |
| `LOG_LEVEL` | No | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |

<details>
<summary><b>📋 Full Bot Commands List (Users & Admins)</b></summary>

**User Commands:**
- `/start` — Main menu / activate invite, Blend, or shared playlist link
- `/search <query>` — Search tracks & artists (or simply type any track name)
- `/wave` — Launch My Wave (10-track adaptive batches)
- `/mix` — Generate Daily Mix on demand
- `/releases` — Check new releases from your top artists (last 14 days)
- `/playlists` — Manage, sync, search, export, and share imported playlists
- `/blend` — Create a Friend Blend taste compatibility link
- `/taste` — View your taste profile & toggle scheduled digests
- `/donate` — Support the instance owner (Telegram Stars ⭐ & crypto wallets)
- `/lang` — Switch interface language (`RU` / `EN`)
- `/help` — Quick usage guide

**Admin Commands:**
- `/admin` (`/stats`) — Live dashboard (users, cache hits, CPU temp, free RAM, queue)
- `/invite [limit] [days] [note]` — Create an invite deep-link
- `/invites` — List & revoke active invites
- `/mode` — Toggle Invite-Only ↔ Public Open mode
- `/users` / `/ban <id>` / `/unban <id>` — Manage users
- `/set_storage` — Bind private Telegram channel for Zero-Disk cache
- `/set_wallets` — Configure public crypto donation addresses in `/donate`
- `/brand` — Apply bilingual RU/EN Bot API profile & generate avatar

</details>

---

## ❓ FAQ

<details>
<summary><b>Can FreeWave completely replace Spotify, Yandex Music, or VK Music?</b></summary>

For everyday listening — **yes**. You migrate your playlists in seconds, get a genuinely adaptive **My Wave**, automated **Daily Mix** and **New Releases**, **Friend Blend**, inline sharing, and native offline playback in Telegram on iOS, Android, CarPlay, and Desktop — with **zero monthly fees, zero ads, and uncensored audio**.
</details>

<details>
<summary><b>How much disk space and server power does it need?</b></summary>

Almost none. With a private **Storage Channel** (`/set_storage`), Telegram hosts all cached audio files and your server stores only a tiny SQLite database (a few megabytes). A **512 MB RAM VPS ($2–3/month)**, Raspberry Pi, or spare mini-PC handles personal and family use effortlessly.
</details>

<details>
<summary><b>Do I need a VPN or proxy to run it?</b></summary>

If your server has direct access to Telegram, YouTube, and Deezer, leave `PROXY_URL` empty — it works out of the box. If you host from a restricted region (e.g., Russia or behind strict ISP filtering), simply point `PROXY_URL` to any local or remote HTTP/SOCKS5 proxy.
</details>

<details>
<summary><b>How do I listen to tracks in top-to-bottom order on iOS / Android?</b></summary>

Telegram plays chat audio bottom-to-top by default. Tap the **two arrows (`⇅`) icon** in Telegram's top audio player bar once to flip playback to top-to-bottom order for continuous playlists and My Wave batches.
</details>

<details>
<summary><b>Can I legally fork, rebrand, and monetize my own bot instance?</b></summary>

Yes! The source code is licensed under the **MIT License**. You are free to host it privately, rebrand it, customize the Telegram Stars tiers, or connect your own wallets. You are responsible for complying with local laws and third-party terms of service in your jurisdiction.
</details>

---

## 💝 Support the Project

FreeWave is **100% free and open source**, built out of frustration with greedy streaming subscriptions and audio censorship.  
If this project saves you money or brings back the joy of owning your music experience, consider supporting ongoing development:

- ⭐ **Star this repository** on GitHub — it helps more people escape subscription lock-in!
- 📢 **Share it** with friends who are tired of Spotify / Yandex Music paywalls and censored catalogs.
- 🪙 **Crypto Donations** *(copy any address below)*:

| Network / Asset | Address |
| :--- | :--- |
| **USDT (TRC-20 / TRON)** | `TXZYe4XGE3GHEN7CozZPXg2iBXMSCRxrqc` |
| **USDT / ETH / BNB (BEP-20 / ERC-20 / EVM)** | `0x96B42CB92d690c1E8e16a6CbF706566BF45BE72F` |
| **Bitcoin (BTC)** | `bc1q8rxl52h8ajak77srnn622x03p5kvwccxj28n4x` |
| **Litecoin (LTC)** | `ltc1qyn7z0tqahvnw3yrmn07zye3mfh46rxmkycu2tf` |

---

## 📜 Disclaimer & License

FreeWave is a self-hosted software framework provided under the [MIT License](LICENSE) for personal, educational, and archival use. The project itself does not host, store, or distribute any copyrighted audio files. Each instance operator is solely responsible for their deployment and compliance with applicable laws.
