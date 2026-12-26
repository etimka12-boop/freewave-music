# 🎧 FreeWave — Complete Self-Hosting & Native Apps Guide

This guide walks you through deploying **your own completely autonomous FreeWave music server** (Telegram bot + HTTP API for native **iOS**, **Windows**, and **Android** apps) in 10–15 minutes — zero programming required.

> **🇷🇺 Русская версия инструкции:** [docs/SELF_HOSTING_GUIDE.md](SELF_HOSTING_GUIDE.md)

---

## Table of Contents
1. [Prerequisites](#1-prerequisites)
2. [Step 1. Create Your Telegram Bot](#2-step-1-create-your-telegram-bot)
3. [Step 2. Start the Server (Docker or Linux systemd)](#3-step-2-start-the-server-docker-or-linux-systemd)
4. [Step 3. Expose Port 8098 Over HTTPS](#4-step-3-expose-port-8098-over-https)
5. [Step 4. Install & Connect the Native Apps (Windows / Android / iOS)](#5-step-4-install--connect-the-native-apps-windows--android--ios)
6. [Optional: Pre-Bake Your Server URL via GitHub Fork](#6-optional-pre-bake-your-server-url-via-github-fork)
7. [Bot Administration, Invites & Storage](#7-bot-administration-invites--storage)
8. [Troubleshooting & FAQ](#8-troubleshooting--faq)

---

## 1. Prerequisites

- Any **VPS / home server / mini-PC / Raspberry Pi** running Linux (**1 vCPU, 1 GB RAM, 10+ GB disk**; 15–20 GB recommended if many users stream via native apps).
- **A domain name** pointing to your server (free DDNS like DuckDNS or Cloudflare works great for HTTPS on iOS/Android), **or** Cloudflare Tunnel / Tailscale.
- **Docker + Docker Compose** (easiest) or **Python 3.12+**, `ffmpeg`, and `nodejs`.

---

## 2. Step 1. Create Your Telegram Bot

1. Open **[@BotFather](https://t.me/BotFather)** in Telegram → send `/newbot`.
2. Choose a display name (e.g. `My Music`) and a username ending in `bot` (e.g. `my_freewave_bot`).
3. Copy the **`BOT_TOKEN`** (`123456789:AAF...`).
4. *(Recommended)* Send `/setinline` to `@BotFather`, pick your bot, and enable Inline mode so you can search and share tracks in any chat via `@your_bot query`.
5. Get your numeric Telegram user ID from **[@userinfobot](https://t.me/userinfobot)** — you will put this into `ADMIN_IDS`.

---

## 3. Step 2. Start the Server (Docker or Linux systemd)

### Option A — Docker Compose (Recommended)

```bash
git clone https://github.com/etimka12-boop/freewave-music.git
cd freewave-music
cp .env.example .env
nano .env
```

Edit the key values in `.env`:

```env
BOT_TOKEN=YOUR_BOTFATHER_TOKEN
ADMIN_IDS=YOUR_NUMERIC_TELEGRAM_ID
TIMEZONE=UTC
OPEN_MODE=false

# Native App HTTP API for iOS / Windows / Android
APP_API_ENABLED=true
APP_API_HOST=0.0.0.0
APP_API_PORT=8098
APP_AUDIO_CACHE_GB=8.0
```

> **Useful `.env` options:**
> - `OPEN_MODE=false` — private invite-only server for you, family, and friends (`/invite`). Set `OPEN_MODE=true` to allow anyone to join (protected by `USER_HOURLY_NEW_LIMIT=40` uncached downloads/hour + Telegram Stars `/donate`).
> - `LASTFM_API_KEY` *(optional)* — free key from [Last.fm](https://www.last.fm/api/account/create) that significantly improves My Wave & Friend Blend genre matching.
> - `PROXY_URL` *(optional)* — HTTP/SOCKS5 proxy if YouTube/Deezer/Telegram are blocked on your VPS (e.g. `socks5://127.0.0.1:1080`). If your proxy runs on the Docker host, uncomment `network_mode: host` in `docker-compose.yml`.

Start the container:

```bash
docker compose up -d --build
docker compose logs -f
```

Verify both endpoints locally on the server:

```bash
curl -s http://127.0.0.1:8098/health
# {"ok":true,"app":"FreeWave"}

curl -s http://127.0.0.1:8098/api/app/public_info
# {"ok":true,"app_name":"FreeWave","bot_username":"your_bot","auth_mode":"telegram_code"}
```

---

### Option B — Native Linux + systemd (No Docker)

```bash
sudo apt update && sudo apt install -y python3 python3-venv ffmpeg nodejs git
git clone https://github.com/etimka12-boop/freewave-music.git /opt/freewave
cd /opt/freewave
chmod +x install.sh
./install.sh
```

`install.sh` creates `.venv`, installs dependencies, and generates `.env` interactively. Then enable the systemd service:

```bash
sudo cp deploy/freewave.service.example /etc/systemd/system/freewave.service
sudo nano /etc/systemd/system/freewave.service   # Replace YOUR_USER with your Linux user
sudo systemctl daemon-reload
sudo systemctl enable --now freewave.service
sudo journalctl -u freewave.service -f
```

---

## 4. Step 3. Expose Port `8098` Over HTTPS

For mobile networks and secure token transport, **always** put port `8098` behind TLS/HTTPS. Three easy options:

### Option 1: Caddy (Automatic Let's Encrypt SSL)
1. Point an `A` DNS record (e.g. `music.example.com`) to your server's public IP and allow ports `80` and `443` in your firewall (you do **not** need to expose `8098` publicly).
2. Install and configure Caddy:

```bash
sudo apt install -y caddy
sudo cp deploy/Caddyfile.example /etc/caddy/Caddyfile
sudo nano /etc/caddy/Caddyfile   # Replace music.example.com with your domain
sudo systemctl reload caddy
```

Check from outside: `https://music.example.com/health` and `https://music.example.com/api/app/public_info`.

### Option 2: Nginx + Certbot
```bash
sudo cp deploy/nginx.conf.example /etc/nginx/sites-available/freewave.conf
sudo nano /etc/nginx/sites-available/freewave.conf
sudo ln -s /etc/nginx/sites-available/freewave.conf /etc/nginx/sites-enabled/
sudo certbot --nginx -d music.example.com
sudo systemctl reload nginx
```
*(The template disables proxy buffering so HTTP `Range` seeking works instantaneously.)*

### Option 3: No Public IP (Cloudflare Tunnel or Tailscale)
- **Cloudflare Tunnel (`cloudflared`):** route `https://music.example.com` → `http://127.0.0.1:8098` with zero open router ports.
- **Tailscale:** install Tailscale on your server and devices, then connect using `http://<tailscale-ip>:8098` or `tailscale serve --bg 8098` for automatic HTTPS.

---

## 5. Step 4. Install & Connect the Native Apps (Windows / Android / iOS)

Download the universal builds from **[GitHub Releases](../../releases)** (no server URL or credentials are hardcoded inside):

### 💻 Windows (`FreeWave-Windows-Setup.exe` / `FreeWave-Windows-Portable.exe`)
1. Run the installer (or launch the portable `.exe` directly).
2. Enter your server URL (e.g. `https://music.example.com` or `http://192.168.x.x:8098`) and click **Connect**.
3. Once you see `FreeWave (@your_bot)`, click the bot button (or send `/app` to your bot in Telegram) and enter the 6-digit login code.
4. Includes native SMTC media keys & instant tray control (even while hidden in the system tray), automatic audio output device switching (headphones ↔ speakers), 5-band EQ, smooth crossfade, playlist import/sync, and FreeWave Connect.

### 🤖 Android (`FreeWave-Android-Universal.apk`)
1. Download and install `FreeWave-Android-Universal.apk` on your device.
2. Enter your server URL → connect → get a 6-digit `/app` code from your Telegram bot → sign in.
3. Features Media3 ExoPlayer background playback with lock-screen ❤️/👎 actions, offline cache, equalizer, playlist import/sync, friend inbox, and Connect handoff to Windows.

### 📱 iPhone / iOS (`FreeWave-iOS-Universal.ipa`)
Apple allows installing unsigned open-source `.ipa` files using your own free Apple ID:

- **SideStore (recommended — auto-refreshes over Wi-Fi without a PC):**
  1. Set up [SideStore](https://docs.sidestore.io) once from a PC/Mac.
  2. Download `FreeWave-iOS-Universal.ipa` into the iOS **Files** app.
  3. Open SideStore → `+` → select the `.ipa` → sign with your Apple ID.
  4. Enable trust under **Settings → General → VPN & Device Management**.
- **Sideloadly / AltStore (quick USB install):**
  1. Enable *Developer Mode* on iOS (*Settings → Privacy & Security*).
  2. Drag `FreeWave-iOS-Universal.ipa` into Sideloadly, enter your Apple ID, and click **Start**.
  3. Launch FreeWave, enter your server URL (`https://music.example.com`), and log in with your `/app` code.

---

## 6. Optional: Pre-Bake Your Server URL via GitHub Fork

Want friends or family to skip typing the server URL?
1. **Fork** this repository.
2. Open **Settings → Secrets and variables → Actions** in your fork and add `FREEWAVE_API_URL` = `https://music.example.com` (no trailing slash).
3. *(Optional for Android update continuity)* Add `ANDROID_KEYSTORE_B64`, `ANDROID_KEYSTORE_PASS`, `ANDROID_KEY_ALIAS`, `ANDROID_KEY_PASS`.
4. Run **Actions → FreeWave Universal Release & Checks → Run workflow** — GitHub Actions builds pre-configured `.exe`, `.apk`, and `.ipa` binaries automatically.

---

## 7. Bot Administration, Invites & Storage

Message your bot in Telegram after startup:
1. **`/start`** — automatically grants admin privileges to IDs listed in `ADMIN_IDS`.
2. **`/brand`** — sets RU/EN bot descriptions, command menus, and generates a 1024×1024 neon avatar you can upload via `@BotFather → /setuserpic`.
3. **`/set_storage`** *(optional)* — link a private Telegram channel (add your bot as admin first) for Zero-Disk Telegram file ID caching.
4. **`/invite 5 30 Friends`** — create an invite link valid for 5 users / 30 days.
5. **`/app`** — issue a 6-digit login code (valid for 5 minutes); `/app logout` revokes all active app sessions.

---

## 8. Troubleshooting & FAQ

- **`/health` works locally, but the mobile app cannot connect:**
  Make sure your reverse proxy (Caddy/Nginx/Cloudflare) forwards to `127.0.0.1:8098` over HTTPS, and check `APP_API_ENABLED=true` in `.env`.
- **Tracks fail to download or YouTube returns errors:**
  Check that `nodejs` and an up-to-date `yt-dlp` are installed (`docker compose build --no-cache` updates them automatically). If YouTube/Deezer are geo-blocked on your VPS, set `PROXY_URL`.
- **Can strangers abuse my `:8098` HTTP API?**
  No. With `OPEN_MODE=false`, only invited users can obtain a `/app` code, and brute-force attempts trigger automatic IP lockouts (`429`). `/api/app/public_info` only exposes the app name and `@bot_username`.
- **How is disk cache bounded?**
  Client-streamed audio inside `$DATA_DIR/app_cache` is automatically LRU-pruned at `APP_AUDIO_CACHE_GB` (default `8.0` GB).

---

## 9. Legal Notice & Disclaimer

- Provided "AS IS" under the MIT License strictly for personal, research, and educational self-hosting.
- No copyrighted audio files or preconfigured third-party mirror domains are distributed in this repository; server operators are solely responsible for any sources they configure and for complying with applicable copyright laws.
