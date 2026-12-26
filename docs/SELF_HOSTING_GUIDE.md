# 🎧 FreeWave — Полная инструкция по установке своего сервера и приложений

Этот гайд позволит развернуть **свой полностью автономный музыкальный сервер FreeWave** (Telegram-бот + HTTP API для нативных приложений **iOS**, **Windows** и **Android**) за 10–15 минут без программирования.

> 🇬🇧 **English version:** [docs/SELF_HOSTING_GUIDE.en.md](SELF_HOSTING_GUIDE.en.md) • **Главная на русском:** [README.md](../README.md)

---

## Содержание
1. [Что понадобится перед стартом](#1-что-понадобится-перед-стартом)
2. [Шаг 1. Создаём бота в Telegram](#2-шаг-1-создаём-бота-в-telegram)
3. [Шаг 2. Запускаем сервер (Docker или Linux)](#3-шаг-2-запускаем-сервер-docker-или-linux)
4. [Шаг 3. Делаем безопасный HTTPS для приложений (порт 8098)](#4-шаг-3-делаем-безопасный-https-для-приложений-порт-8098)
5. [Шаг 4. Ставим и подключаем универсальные приложения](#5-шаг-4-ставим-и-подключаем-универсальные-приложения)
6. [Опционально: своя сборка через GitHub без ввода адреса сервера](#6-опционально-своя-сборка-через-github-без-ввода-адреса-сервера)
7. [Настройка Telegram-бота, инвайтов и кэша](#7-настройка-telegram-бота-инвайтов-и-кэша)
8. [Безопасность и частые вопросы (FAQ)](#8-безопасность-и-частые-вопросы-faq)

---

## 1. Что понадобится перед стартом

- Любой **VPS / домашний сервер / mini-PC / Raspberry Pi** на Linux (достаточно **1 vCPU, 1 GB RAM, 10+ GB диска**; при активном кэше треков для приложений — 15–20 GB).
- **Домен** (подойдёт даже бесплатный DDNS вроде DuckDNS / Cloudflare, чтобы получить HTTPS для iPhone/Android), **либо** Cloudflare Tunnel / Tailscale.
- Установленные **Docker + Docker Compose** (самый простой способ) или **Python 3.12+**, `ffmpeg` и `nodejs`.

---

## 2. Шаг 1. Создаём бота в Telegram

1. Открой **[@BotFather](https://t.me/BotFather)** → отправь `/newbot`.
2. Задай имя (например `My Music`) и юзернейм, заканчивающийся на `bot` (например `my_freewave_bot`).
3. Скопируй выданный **`BOT_TOKEN`** (вида `123456789:AAF...`).
4. *(Рекомендуется)* В `@BotFather` отправь `/setinline`, выбери своего бота и включи Inline-режим (чтобы скидывать треки в любой чат через `@твой_бот запрос`).
5. Узнай свой цифровой Telegram ID через **[@userinfobot](https://t.me/userinfobot)** — он нужен для `ADMIN_IDS`.

---

## 3. Шаг 2. Запускаем сервер (Docker или Linux)

### Вариант А — Docker Compose (рекомендуется)

```bash
git clone https://github.com/etimka12-boop/freewave-music.git
cd freewave-music
cp .env.example .env
nano .env
```

Заполни обязательные и важные поля в `.env`:

```env
BOT_TOKEN=ТВОЙ_ТОКЕН_ОТ_BOTFATHER
ADMIN_IDS=ТВОЙ_NUMERIC_ID
TIMEZONE=Europe/Moscow
OPEN_MODE=false

# Включаем HTTP API для приложений iOS / Windows / Android
APP_API_ENABLED=true
APP_API_HOST=0.0.0.0
APP_API_PORT=8098
APP_AUDIO_CACHE_GB=8.0
```

> **Полезно знать про `.env`:**
> - `OPEN_MODE=false` — закрытый клуб только для тебя и тех, кому ты дашь ссылку `/invite`. Если поставить `true`, заходить смогут все (работает лимит `USER_HOURLY_NEW_LIMIT=40` новых треков/час + донаты звёздами).
> - `LASTFM_API_KEY` *(опционально)* — бесплатный ключ [Last.fm](https://www.last.fm/api/account/create), сильно улучшает рекомендации «Моей волны».
> - `PROXY_URL` *(опционально)* — нужен только если на сервере заблокирован YouTube / Telegram / Deezer (например `http://127.0.0.1:8080` или `socks5://127.0.0.1:1080`). При включённом `PROXY_URL` на хосте в Docker добавь `network_mode: host` в `docker-compose.yml`.

Запуск сервера:

```bash
docker compose up -d --build
docker compose logs -f
```

По умолчанию `docker-compose.yml` пробрасывает API только на локалхост сервера (`127.0.0.1:8098`), чтобы сверху встал HTTPS-прокси.

---

### Вариант Б — Нативно в Linux + systemd (без Docker)

```bash
sudo apt update && sudo apt install -y python3 python3-venv ffmpeg nodejs git
git clone https://github.com/etimka12-boop/freewave-music.git /opt/freewave
cd /opt/freewave
chmod +x install.sh
./install.sh
```

Скрипт создаст `.venv`, установит библиотеки и спросит параметры для `.env`.
Чтобы бот работал 24/7 в фоне, подключи systemd-сервис:

```bash
sudo cp deploy/freewave.service.example /etc/systemd/system/freewave.service
sudo nano /etc/systemd/system/freewave.service   # Замени YOUR_USER на своего пользователя Linux
sudo systemctl daemon-reload
sudo systemctl enable --now freewave.service
sudo journalctl -u freewave.service -f
```

Проверка, что HTTP API поднялся:

```bash
curl -s http://127.0.0.1:8098/health
# Должно вернуть: {"ok":true,"app":"FreeWave"}

curl -s http://127.0.0.1:8098/api/app/public_info
# Должно вернуть: {"ok":true,"app_name":"FreeWave","bot_username":"твой_бот","auth_mode":"telegram_code"}
```

---

## 4. Шаг 3. Делаем безопасный HTTPS для приложений (порт 8098)

Для работы iOS/Android из мобильного интернета и защиты токенов **всегда** оборачивай `:8098` в HTTPS. Есть 3 простых способа:

### Способ 1: Caddy (самый простой, SSL сертификат сам)

1. Направь A-запись домена (например `music.example.com`) на белый IP сервера и открой порты `80` и `443` в фаерволе (порт `8098` снаружи открывать **не нужно**).
2. Поставь Caddy:

```bash
sudo apt install -y caddy
sudo cp deploy/Caddyfile.example /etc/caddy/Caddyfile
sudo nano /etc/caddy/Caddyfile   # Замени music.example.com на свой домен
sudo systemctl reload caddy
```

Проверь с любого устройства: `https://music.example.com/api/app/public_info`.

### Способ 2: Nginx + Certbot

Если на сервере уже стоит Nginx:

```bash
sudo cp deploy/nginx.conf.example /etc/nginx/sites-available/freewave.conf
sudo nano /etc/nginx/sites-available/freewave.conf
sudo ln -s /etc/nginx/sites-available/freewave.conf /etc/nginx/sites-enabled/
sudo certbot --nginx -d music.example.com
sudo systemctl reload nginx
```

> Внутри `nginx.conf.example` уже отключена буферизация (`proxy_buffering off`), чтобы мгновенно работала перемотка аудио по `Range`-запросам.

### Способ 3: Без белого IP (Cloudflare Tunnel или Tailscale)

- **Cloudflare Tunnel (`cloudflared`):** пробрасывает `http://127.0.0.1:8098` на твой домен в Cloudflare с готовым HTTPS, вообще без открытых портов на роутере.
- **Tailscale:** подними Tailscale на сервере и телефонах/ПК, и вводи в приложении `http://<tailscale-ip>:8098` (или включи `tailscale serve --bg 8098` для готового `https://...ts.net`).

---

## 5. Шаг 4. Ставим и подключаем универсальные приложения

Готовые универсальные сборки лежат в разделе **[Releases](../../releases)** этого репозитория. В них **нет чужих серверов или ботов** — при первом запуске ты просто указываешь адрес своего сервера.

### 💻 Windows (`FreeWave-Windows-Setup.exe` / `FreeWave-Windows-Portable.exe`)
1. Скачай установщик `FreeWave-Windows-Setup.exe` (или портативный `.exe` — работает вообще без установки).
2. Запусти приложение, в поле адреса введи `https://music.example.com` (или `http://192.168.x.x:8098` для домашней сети) и нажми **«Подключить»**.
3. Когда появится зелёный статус `Подключено: FreeWave (@твой_бот)` — нажми кнопку **«Получить код в @твой_бот»** (или напиши `/app` боту вручную).
4. Введи 6-значный код → готово! Есть системные медиа-кнопки Windows (SMTC) и мгновенный выход/управление из трея (даже когда окно свернуто), авто-переключение аудиовыхода (наушники ↔ колонки), эквалайзер, импорт плейлистов и приём музыки с телефона (Connect).

### 🤖 Android (`FreeWave-Android-Universal.apk`)
1. Скачай `FreeWave-Android-Universal.apk` на телефон и разреши установку APK.
2. Введи адрес своего сервера → **«Подкл.»** → получи 6-значный код в своём боте → войди.
3. Поддерживает кэширование треков в офлайн, эквалайзер, Media3 плеер с кнопками ❤️/👎 на экране блокировки и отправку воспроизведения на Windows-плеер.

### 📱 iPhone / iOS (`FreeWave-iOS-Universal.ipa`)

Так как Apple разрешает ставить свои приложения без App Store через бесплатный Apple ID (переподпись раз в 7 дней) или **SideStore** (автопродление по Wi-Fi без компа), установка выглядит так:

**Вариант 1 — SideStore (рекомендуется, продлевается сам прямо с айфона):**
1. Один раз поставь **SideStore** по их [официальной инструкции](https://docs.sidestore.io) с ПК (iTunes/Apple Devices + JitterbugPair + StosVPN/WireGuard).
2. Скачай `FreeWave-iOS-Universal.ipa` на iPhone в «Файлы».
3. Открой SideStore → `+` → выбери `.ipa` → подпиши своим Apple ID.
4. Зайди в **Настройки → Основные → VPN и управление устройством** и нажми «Доверять» для своего Apple ID.

**Вариант 2 — Sideloadly / AltStore (быстрый тест через кабель):**
1. Подключи iPhone к ПК/Mac по USB (включи *Режим разработчика* в *Настройки → Конфиденциальность и безопасность* на iOS 16+).
2. Открой Sideloadly → перетащи `FreeWave-iOS-Universal.ipa` → введи Apple ID → **Start**.
3. После установки введи свой адрес `https://music.example.com` → нажми **«Подключить»** → возьми 6-значный код у своего бота → входи.

---

## 6. Опционально: своя сборка через GitHub без ввода адреса сервера

Хочешь раздать приложения друзьям или семье, чтобы они **даже не видели поле адреса сервера**, а сразу жмякали одну кнопку входа?

1. Сделай **Fork** этого репозитория к себе в GitHub.
2. Зайди в **Settings → Secrets and variables → Actions** своего форка и добавь секрет:
   - `FREEWAVE_API_URL` = `https://music.example.com` *(без слэша в конце)*
3. *(Опционально для Android, чтобы обновления ставились поверх старого APK с тем же ключом)*: добавь секреты `ANDROID_KEYSTORE_B64`, `ANDROID_KEYSTORE_PASS`, `ANDROID_KEY_ALIAS`, `ANDROID_KEY_PASS`. Если их не указывать, CI сам сгенерирует ключ для сборки.
4. Зайди во вкладку **Actions → FreeWave Universal Release & Checks → Run workflow** (или создай тег `git tag v2.0.1 && git push origin v2.0.1`) — через ~10 минут в артефактах/релизах появятся персональные `.ipa`, `.apk` и `.exe`, в которые уже вшит твой сервер!

---

## 7. Настройка Telegram-бота, инвайтов и кэша

После первого запуска напиши своему боту в Telegram:
1. **`/start`** — твой аккаунт (`ADMIN_IDS`) сразу получит права администратора.
2. **`/brand`** — бот сам пропишет описания RU/EN, меню команд и выдаст готовый неоновый аватар 1024×1024 (перешли его в `@BotFather → /setuserpic`).
3. **`/set_storage`** *(по желанию, для экономии места при работе через Telegram)* — создай приватный канал, добавь туда бота админом и выполни команду.
4. **`/invite 5 30 Друзья`** — создаст инвайт-ссылку на 5 человек / 30 дней.
5. **`/app`** — выдаёт одноразовый 6-значный код (действует 5 минут) для входа с iPhone, Windows или Android. Команда `/app logout` мгновенно разлогинит все устройства.

---

## 8. Безопасность и частые вопросы (FAQ)

- **Могут ли посторонние попасть на мой HTTP API `:8098`?**  
  Нет: при `OPEN_MODE=false` 6-значный код `/app` могут получить только приглашённые пользователи. Подбор кода и токенов защищён встроенным rate-limiter (автоматическая блокировка IP на 15–30 минут после серии неверных попыток). Единственные открытые эндпоинты — `/health` и `/api/app/public_info` (отдаёт только название `FreeWave` и `@username` бота).
- **Приложение на телефоне не подключается, хотя на сервере всё запущено:**  
  Проверь, что в `.env` стоит `APP_API_ENABLED=true`, порт `8098` проксируется через Caddy/Nginx/Cloudflare с HTTPS, а `curl -s https://music.example.com/health` возвращает `{"ok":true,"app":"FreeWave"}`.
- **Почему iOS требует HTTPS?**  
  Мобильные сети и фоновый загрузчик iOS намного надёжнее работают по HTTPS (TLS) через домен. Для локальной сети `http://192.168.x.x:8098` или Tailscale приложение также разрешает HTTP.
- **Сколько места на диске занимает аудио-кэш?**  
  Кэш для мобильных/десктопных клиентов автоматически очищается по принципу LRU (удаляются самые старые невостребованные треки) по лимиту `APP_AUDIO_CACHE_GB` (по умолчанию `8.0` GB).
- **Музыка не ищется / блокируется провайдером на сервере?**  
  Проверь, что установлен `nodejs` и свежий `yt-dlp`, а если внешние метаданные/источники недоступны на VPS — добавь HTTP/SOCKS5 прокси в `PROXY_URL` в `.env`.

---

## 9. Правовая информация и отказ от ответственности

- Код предоставляется по лицензии **MIT** исключительно «как есть» для личного, некоммерческого и образовательного использования.
- В публичном репозитории не хранятся аудиофайлы и не зашиты сторонние зеркала — владелец сервера настраивает источники самостоятельно и единолично отвечает за соблюдение законодательства об авторских правах.
