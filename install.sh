#!/usr/bin/env bash
# FreeWave Telegram Bot — 1-Command Installer (Linux / VPS / Raspberry Pi / macOS)
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"

echo "============================================================"
echo "  FreeWave — Self-Hosted Telegram Music Bot Installer"
echo "============================================================"

# 1. Check Python >= 3.12
PYTHON_BIN=""
for candidate in python3.13 python3.12 python3; do
    if command -v "$candidate" >/dev/null 2>&1; then
        if "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
            PYTHON_BIN="$candidate"
            break
        fi
    fi
done

if [[ -z "$PYTHON_BIN" ]]; then
    echo "[ERROR] Python 3.12+ is required. Install it first (e.g. apt install python3 python3-venv) or use Docker Compose."
    exit 1
fi
echo "[OK] Python: $($PYTHON_BIN --version)"

# 2. Check ffmpeg
if ! command -v ffmpeg >/dev/null 2>&1; then
    echo "[WARN] ffmpeg not found in PATH."
    echo "       Install it before running the bot: sudo apt update && sudo apt install -y ffmpeg"
else
    echo "[OK] ffmpeg: $(ffmpeg -version | head -n 1)"
fi

if ! command -v node >/dev/null 2>&1; then
    echo "[INFO] Optional: install 'nodejs' for the best yt-dlp YouTube compatibility."
fi

# 3. Create virtual environment & install dependencies
if [[ ! -d ".venv" ]]; then
    echo "[..] Creating virtualenv (.venv)..."
    "$PYTHON_BIN" -m venv .venv
fi

echo "[..] Installing Python dependencies..."
.venv/bin/pip install --upgrade pip >/dev/null
.venv/bin/pip install -r requirements.txt

# 4. Interactive .env setup if missing
if [[ ! -f ".env" ]]; then
    cp .env.example .env
    echo ""
    echo "--- Quick Configuration (.env) ---"
    read -r -p "Telegram BOT_TOKEN (from @BotFather): " INPUT_TOKEN
    read -r -p "Your Telegram numeric ADMIN_ID (from @userinfobot): " INPUT_ADMIN
    read -r -p "Access mode — open to everyone? [y/N] (default: private invite-only): " INPUT_OPEN
    read -r -p "Enable Native App HTTP API for iOS/Windows/Android on port 8098? [Y/n]: " INPUT_API
    read -r -p "Audio disk cache limit in GB [8.0]: " INPUT_CACHE_GB
    read -r -p "Timezone (e.g. Europe/Moscow, UTC) [UTC]: " INPUT_TZ
    read -r -p "Optional proxy URL (leave empty if not needed): " INPUT_PROXY

    OPEN_VAL="false"
    if [[ "${INPUT_OPEN,,}" == "y" || "${INPUT_OPEN,,}" == "yes" ]]; then
        OPEN_VAL="true"
    fi
    API_VAL="true"
    if [[ "${INPUT_API,,}" == "n" || "${INPUT_API,,}" == "no" ]]; then
        API_VAL="false"
    fi
    CACHE_VAL="${INPUT_CACHE_GB:-8.0}"
    TZ_VAL="${INPUT_TZ:-UTC}"

    "$PYTHON_BIN" - "$INPUT_TOKEN" "$INPUT_ADMIN" "$OPEN_VAL" "$API_VAL" "$CACHE_VAL" "$TZ_VAL" "$INPUT_PROXY" <<'PY'
import pathlib, sys

token, admin, open_mode, api_enabled, cache_gb, tz, proxy = sys.argv[1:8]
p = pathlib.Path(".env")
lines = []
repl = {
    "BOT_TOKEN": token.strip() or "1234567890:REPLACE_WITH_YOUR_BOT_TOKEN",
    "ADMIN_IDS": admin.strip(),
    "OPEN_MODE": open_mode,
    "APP_API_ENABLED": api_enabled,
    "APP_AUDIO_CACHE_GB": cache_gb.strip() or "8.0",
    "TIMEZONE": tz.strip() or "UTC",
    "PROXY_URL": proxy.strip(),
}
for line in p.read_text(encoding="utf-8").splitlines():
    if "=" in line and not line.lstrip().startswith("#"):
        k = line.split("=", 1)[0].strip()
        if k in repl:
            lines.append(f"{k}={repl[k]}")
            continue
    lines.append(line)
p.write_text("\n".join(lines) + "\n", encoding="utf-8")
PY
    echo "[OK] Saved .env"
else
    echo "[OK] Existing .env found — keeping your configuration."
fi

mkdir -p data

echo ""
echo "============================================================"
echo "  Installation complete!"
echo "============================================================"
echo "Run manually:"
echo "  $APP_DIR/.venv/bin/python $APP_DIR/run.py"
echo ""
echo "Run as a systemd background service:"
echo "  See deploy/freewave.service.example"
echo ""
echo "First steps inside Telegram:"
echo "  1. Send /start to your bot"
echo "  2. Open /admin to generate /invite links, toggle /mode, or bind a /set_storage channel"
echo "  3. Send /brand to automatically apply RU/EN descriptions & get your bot avatar"
echo "  4. (Optional) Enable Inline Mode in @BotFather (/setinline)"
