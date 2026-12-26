<div align="center">

<img src="docs/logo.png" alt="FreeWave Logo" width="140" height="140" style="border-radius: 28px;" />

# 🎧 FreeWave v2.0

### Полноценная Self-Hosted музыкальная экосистема: Telegram-бот + нативные приложения для iOS, Windows (Rust) и Android

**Без подписок. Без рекламы. Личная self-hosted аудиотека и умный музыкальный плеер на собственном сервере.**

[![Русский](https://img.shields.io/badge/README-Русский-06B6D4?style=for-the-badge)](README.md)
[![English](https://img.shields.io/badge/README-English-8B5CF6?style=for-the-badge)](README.en.md)
[![Гайд по установке](https://img.shields.io/badge/Полный_гайд-SELF__HOSTING-22C55E?style=for-the-badge)](docs/SELF_HOSTING_GUIDE.md)
[![Скачать клиенты](https://img.shields.io/badge/Релизы-Releases_v2.0.0-F97316?style=for-the-badge)](../../releases/tag/v2.0.0)
[![License: MIT](https://img.shields.io/badge/License-MIT-3776AB?style=for-the-badge)](LICENSE)

[Что внутри](#-что-входит-в-freewave-v20) • [Пошаговый запуск сервера](#-пошаговый-запуск-своего-сервера) • [Настройка HTTPS](#-шаг-3-безопасный-https-для-телефона-порт-8098) • [Установка приложений](#-шаг-4-установка-и-подключение-универсальных-приложений) • [Свой форк без ввода адреса](#-шаг-5-опционально-своя-сборка-через-форк-без-ввода-адреса) • [Параметры и команды](#-параметры-env-и-команды)

</div>

---

## 🚀 Что входит в FreeWave v2.0

**FreeWave** объединяет умный Telegram-бот, быстрый HTTP-сервер стриминга и три нативных плеера, синхронизированных через единую базу SQLite (никаких тяжёлых СУБД и сторонних облаков):

1. **🤖 Сервер и Telegram-бот (`bot/`, Python 3.12 + aiohttp + aiogram):**
   - **Оригинальные версии и контроль качества:** каскад пользовательских или публичных метаданных и источников, детектор тишины/обрезанных склеек (`ffprobe`), обложки и метатеги ID3/MP4.
   - **Моя волна (My Wave):** самообучающийся подбор (режимы и вайбы *Авто / Кач / Чилл / Андер*), предзагрузка следующего трека без пауз, плюс готовый DJ-микс с плавными переходами.
   - **Микс дня, Радар новых релизов и Friend Blend:** утренние подборки, пятничные новинки любимых артистов и подсчёт совместимости вкусов с друзьями.
   - **Импорт и синхронизация плейлистов:** Яндекс Музыка (в т.ч. приватный «Мне нравится» по токену прямо в приложении), VK, Spotify, YouTube, SoundCloud, таблицы `.xlsx/.xls/.ods/.csv/.m3u/.txt` и Google Таблицы.
   - **Обмен с друзьями:** отправка треков и целых плейлистов прямо во входящие внутри приложения или по коду клонирования.
   - **Гибкий доступ:** закрытый клуб по одноразовым инвайтам `/invite` **или** открытый режим с часовым лимитом и опциональной поддержкой сервера через **Telegram Stars ⭐** и крипто-кошельки.

2. **📱 Нативный iOS-клиент (`clients/ios` — SwiftUI + AVPlayer):**
   - Плеер в стиле Liquid Glass с 120 Гц анимациями, винилом и DJ-эффектами (*Slowed+Reverb, Nightcore, Lo-Fi, 8D*).
   - Карточки артистов и альбомов, загрузка треков и целых плейлистов в офлайн-кэш, управление с экрана блокировки и **FreeWave Connect** (переброс воспроизведения на ПК).

3. **💻 Нативный Windows-клиент (`clients/windows` — чистый Rust + egui + rodio):**
   - **0% WebView2 / Electron**, мгновенный запуск, минимум памяти, сворачивание в трей и рабочие медиа-клавиши Windows (SMTC) даже при скрытом окне.
   - Автоматическое переключение звука при смене наушников/колонок на лету, 5-полосный эквалайзер, плавный кроссфейд и приём музыки с телефона.

4. **🤖 Нативный Android-клиент (`clients/android` — Kotlin + Jetpack Compose + Media3 ExoPlayer):**
   - Фоновый Media3-плеер с кнопками ❤️ / 👎 на экране блокировки, офлайн-загрузкой, эквалайзером, импортом плейлистов и отправкой треков на Windows.

---

## 🛠 Пошаговый запуск своего сервера

> Подробнейший разбор всех нюансов, резервного копирования и частых ошибок — в **[docs/SELF_HOSTING_GUIDE.md](docs/SELF_HOSTING_GUIDE.md)** *(🇬🇧 English version: [README.en.md](README.en.md) • [SELF_HOSTING_GUIDE.en.md](docs/SELF_HOSTING_GUIDE.en.md))*.

### Шаг 1. Создаём бота в Telegram и узнаём свой ID

1. Открой **[@BotFather](https://t.me/BotFather)** → отправь `/newbot` → придумай имя и юзернейм (с окончанием на `bot`) → скопируй токен **`BOT_TOKEN`**.
2. *(Рекомендуется)* В `@BotFather` отправь `/setinline`, выбери своего бота и включи Inline-поиск — тогда треки можно скидывать в любой чат через `@твой_бот запрос`.
3. Напиши **[@userinfobot](https://t.me/userinfobot)** и скопируй свой числовой Telegram ID — он пойдёт в `ADMIN_IDS`.

---

### Шаг 2. Запускаем сервер (Docker или нативно в Linux)

#### Вариант А — Docker Compose (рекомендуется для VPS, домашнего сервера, NAS)

```bash
git clone https://github.com/etimka12-boop/freewave-music.git
cd freewave-music
cp .env.example .env
nano .env
```

Минимальный рабочий конфиг `.env`:

```env
BOT_TOKEN=1234567890:ТВОЙ_ТОКЕН_ОТ_BOTFATHER
ADMIN_IDS=123456789
TIMEZONE=Europe/Moscow
OPEN_MODE=false

# HTTP API для приложений iOS / Windows / Android
APP_API_ENABLED=true
APP_API_HOST=0.0.0.0
APP_API_PORT=8098
APP_AUDIO_CACHE_GB=8.0
```

Запуск и просмотр логов:

```bash
docker compose up -d --build
docker compose logs -f
```

#### Вариант Б — Нативно на Linux (Ubuntu / Debian / Raspberry Pi) через systemd

```bash
sudo apt update && sudo apt install -y python3 python3-venv ffmpeg nodejs git
git clone https://github.com/etimka12-boop/freewave-music.git /opt/freewave
cd /opt/freewave
chmod +x install.sh
./install.sh
```

Скрипт сам создаст `.venv`, поставит зависимости и задаст вопросы для `.env`. Для фонового автозапуска подключи systemd-юнит:

```bash
sudo cp deploy/freewave.service.example /etc/systemd/system/freewave.service
sudo nano /etc/systemd/system/freewave.service   # Замени YOUR_USER на своего пользователя Linux
sudo systemctl daemon-reload
sudo systemctl enable --now freewave.service
```

Локальная проверка сервера (порт `8098`):

```bash
curl -s http://127.0.0.1:8098/health
# Ответ: {"ok":true,"app":"FreeWave"}

curl -s http://127.0.0.1:8098/api/app/public_info
# Ответ: {"ok":true,"app_name":"FreeWave","bot_username":"твой_бот","auth_mode":"telegram_code"}
```

После запуска открой своего бота в Telegram:
- Нажми **`/start`** (твой ID автоматически станет админом).
- Отправь **`/brand`** (бот сам настроит RU/EN-описания, меню команд и выдаст готовую аватарку 1024×1024 для `@BotFather`).
- *(По желанию)* Создай приватный Telegram-канал, добавь бота админом и введи **`/set_storage`** для экономии места при скачивании через Telegram.

---

## 🔒 Шаг 3. Безопасный HTTPS для телефона (порт 8098)

Дома и на ПК в локальной сети можно подключаться напрямую по `http://192.168.X.X:8098`, но для iOS/Android через мобильный интернет обязательно оберни порт `8098` в HTTPS:

- **Способ 1 — Caddy (проще всего, SSL-сертификат сам):**
  Направь A-запись своего домена (например `music.example.com`) на белый IP сервера, открой порты `80` и `443` и выполни:
  ```bash
  sudo apt install -y caddy
  sudo cp deploy/Caddyfile.example /etc/caddy/Caddyfile
  sudo nano /etc/caddy/Caddyfile   # Подставь свой домен вместо music.example.com
  sudo systemctl reload caddy
  ```
- **Способ 2 — Nginx + Certbot:** готовый конфиг с отключённой буферизацией для быстрой перемотки аудио лежит в `deploy/nginx.conf.example`.
- **Способ 3 — Если нет белого IP:** подними **Cloudflare Tunnel** на `http://127.0.0.1:8098` или **Tailscale** (`tailscale serve --bg 8098` сразу даст готовый `https://...ts.net`).

---

## 📲 Шаг 4. Установка и подключение универсальных приложений

Готовые универсальные файлы без привязки к чьему-либо серверу лежат в **[Releases](../../releases/tag/v2.0.0)**:

| Платформа | Файлы в релизе | Как поставить |
| :--- | :--- | :--- |
| **Windows** | `FreeWave-Windows-Setup.exe`<br>`FreeWave-Windows-Portable.exe` | Запусти установщик или портативный `.exe` напрямую (без WebView2 и лишних зависимостей) |
| **Android** | `FreeWave-Android-Universal.apk` | Скачай APK на смартфон и разреши установку |
| **iPhone / iOS** | `FreeWave-iOS-Universal.ipa` | Поставь через **[SideStore](https://docs.sidestore.io)** (автопродление без ПК по Wi-Fi), **AltStore** или **Sideloadly** |

**Вход за 3 шага (одинаково на всех устройствах):**
1. На экране входа введи адрес своего сервера (`https://music.example.com` или локальный `http://192.168.x.x:8098`) и нажми **«Подключить»**.
2. Приложение само проверит `/api/app/public_info` и покажет зелёный статус с юзернеймом именно **твоего** бота.
3. Нажми кнопку **«Получить код в @твой_бот»** (или напиши боту `/app`), введи одноразовый 6-значный код → готово!

---

## 🧩 Шаг 5. Опционально: своя сборка через форк (без ввода адреса)

Если хочешь раздавать приложения семье или друзьям так, чтобы они **вообще не видели поле адреса сервера**, а сразу жали «Получить код»:

1. Сделай **Fork** этого репозитория к себе на GitHub.
2. В настройках форка **Settings → Secrets and variables → Actions** добавь секрет:
   - `FREEWAVE_API_URL` = `https://твой-домен.com` *(без `/` в конце)*
3. *(Опционально для Android, чтобы следующие версии ставились поверх старой без переустановки)*: добавь `ANDROID_KEYSTORE_B64`, `ANDROID_KEYSTORE_PASS`, `ANDROID_KEY_ALIAS`, `ANDROID_KEY_PASS`.
4. Открой вкладку **Actions → FreeWave Universal Release & Checks → Run workflow** (или запушь свой тег `v2.0.1`) — GitHub Actions автоматически соберёт тебе `.exe`, `.apk` и `.ipa` с уже вшитым адресом сервера!

---

## ⚙️ Параметры `.env` и команды

| Переменная | По умолчанию | Описание |
| :--- | :--- | :--- |
| `BOT_TOKEN` | — | **Обязательно.** Токен от `@BotFather` |
| `ADMIN_IDS` | `""` | **Обязательно.** Telegram ID админов через запятую |
| `APP_API_ENABLED` | `true` | Включает HTTP API `:8098` для iOS / Windows / Android |
| `APP_API_PORT` | `8098` | Порт HTTP API |
| `APP_AUDIO_CACHE_GB` | `8.0` | Лимит кэша аудио на диске для клиентов (LRU-очистка) |
| `OPEN_MODE` | `false` | `false` = только по `/invite`; `true` = открытый доступ |
| `USER_HOURLY_NEW_LIMIT` | `40` | Лимит новых загрузок в час в открытом режиме (кэш без лимита) |
| `LASTFM_API_KEY` | `""` | Опционально: улучшает рекомендации Моей волны |
| `PROXY_URL` | `""` | Опционально: HTTP/SOCKS5 прокси для YouTube / Deezer |
| `STORAGE_CHANNEL_ID` | `""` | Опционально: ID приватного Telegram-канала под Zero-Disk кэш |
| `TIMEZONE` | `UTC` | Часовой пояс (`Europe/Moscow`, `UTC` и др.) |

<details>
<summary><b>📋 Все основные команды Telegram-бота</b></summary>

- **Пользователям:** `/start`, `/app` (код входа в приложение и `/app logout` для сброса сессий), `/wave`, `/mix`, `/releases`, `/playlists`, `/blend`, `/taste`, `/donate`, `/lang`, `/help`
- **Админу:** `/admin`, `/invite [лимит] [дней] [заметка]`, `/invites`, `/mode`, `/users`, `/ban <id>`, `/unban <id>`, `/set_storage`, `/brand`, `/set_wallets`

</details>

---

## ⚖️ Правовая информация и отказ от ответственности

- Данное программное обеспечение предоставляется по лицензии **[MIT](LICENSE)** на условиях **«КАК ЕСТЬ» (AS IS)** исключительно для личного, некоммерческого, исследовательского и образовательного использования.
- **В репозитории нет ни одного аудиофайла**, защищённого авторским правом, и **не зашиты сторонние пиратские зеркала или закрытые базы треков** — все внешние источники владелец сервера настраивает и подключает самостоятельно на свой страх и риск.
- Автор проекта не размещает публичных серверов для пользователей, не распространяет медиаконтент и не несёт ответственности за то, каким образом третьи лица используют код или настраивают источники на своих серверах.
- Любой пользователь, разворачивающий собственный экземпляр, единолично отвечает за соблюдение применимого законодательства об авторских и смежных правах (включая ГК РФ, DMCA и условия использования сторонних платформ).
- Все упомянутые названия сторонних сервисов принадлежат их правообладателям и указаны исключительно для описания совместимости импорта списков треков и метаданных.

---

## 📄 Лицензия

Проект открыт под свободной лицензией **[MIT](LICENSE)** для личного и образовательного self-hosting использования.
