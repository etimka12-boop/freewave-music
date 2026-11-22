# Contributing to FreeWave

Contributions, bug reports, new music parsers/providers, and translations are always welcome!

## Development Setup

```bash
git clone https://github.com/etimka12-boop/freewave-music.git
cd freewave-music
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Fill BOT_TOKEN and ADMIN_IDS in .env
python run.py
```

## Guidelines

1. **Never commit secrets** (`.env`, bot tokens, personal Telegram IDs, `wallets.txt`, or SQLite files).
2. Keep the codebase clean, typed, and `ruff`-compatible (`line-length = 120`, Python 3.12+).
3. Verify syntax before opening a Pull Request:
   ```bash
   python3 -m py_compile run.py $(find bot -name '*.py')
   ```
4. Update both `README.md` (EN) and `README.ru.md` (RU) if you add user-facing features or `.env` options.
