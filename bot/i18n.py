"""Bilingual UI strings, styling, and Telegram bot profile copy (RU / EN)."""

from __future__ import annotations

from typing import Any

# --- Bot profile branding (applied via Telegram Bot API on startup) ---

BRAND_NAME: dict[str, str] = {
    "default": "FreeWave",
    "ru": "FreeWave — Моя музыка",
    "en": "FreeWave — Personal Audio",
}

BRAND_SHORT_DESC: dict[str, str] = {
    "default": "Personal self-hosted audio library & smart self-learning My Wave in Telegram: playlist import, Daily Mix & New Releases.",
    "ru": "Личная аудиотека, оригинальные версии треков и умная Моя волна в Telegram: импорт плейлистов, Микс дня и Новые релизы.",
    "en": "Personal self-hosted audio library & smart self-learning My Wave in Telegram: playlist import, Daily Mix & New Releases.",
}

BRAND_DESCRIPTION: dict[str, str] = {
    "default": (
        "🎧 FreeWave — self-hosted personal audio & smart taste engine in Telegram.\n\n"
        "1. Import a playlist (Yandex, VK, Spotify, YouTube, SoundCloud or .txt) or like a few tracks to build your taste.\n"
        "2. Our self-learning engine powers My Wave (10 tracks), Daily Mix, New Releases & Friend Blend.\n"
        "3. Rate via buttons or ❤️/🔥/👎 reactions — disliked artists & genres are filtered automatically.\n"
        "💡 iOS/Android: tap the two arrows in the top player for top-to-bottom order.\n\n"
        "Enjoy your personal music library 🎶"
    ),
    "ru": (
        "🎧 FreeWave — личная аудиотека и умный подбор музыки в Telegram.\n\n"
        "1. Пришли плейлист (Яндекс, VK, Spotify, YouTube, SoundCloud или .txt) или лайкни пару треков — бот соберёт профиль вкуса.\n"
        "2. Самообучающийся алгоритм формирует Мою волну (10 треков), Микс дня, Новые релизы и Blend с друзьями.\n"
        "3. Ставь ❤️/🔥 или 👎 кнопками и реакциями — лишние жанры отсекаются сами.\n"
        "💡 iOS/Android: для порядка сверху вниз нажми две стрелочки в плеере.\n\n"
        "Слушай любимую музыку с удовольствием 🎶"
    ),
    "en": (
        "🎧 FreeWave — self-hosted personal audio & smart taste engine in Telegram.\n\n"
        "1. Import a playlist (Yandex, VK, Spotify, YouTube, SoundCloud or .txt) or like a few tracks to build your taste.\n"
        "2. Our self-learning engine powers My Wave (10 tracks), Daily Mix, New Releases & Friend Blend.\n"
        "3. Rate via buttons or ❤️/🔥/👎 reactions — disliked artists & genres are filtered automatically.\n"
        "💡 iOS/Android: tap the two arrows in the top player for top-to-bottom order.\n\n"
        "Enjoy your personal music library 🎶"
    ),
}

BRAND_COMMANDS: dict[str, list[tuple[str, str]]] = {
    "ru": [
        ("start", "Главное меню"),
        ("search", "Поиск треков и артистов"),
        ("wave", "Моя волна (10 треков)"),
        ("mix", "Микс дня (10 треков)"),
        ("releases", "Новые релизы моих артистов"),
        ("playlists", "Мои импортированные плейлисты"),
        ("app", "Код входа для приложения FreeWave"),
        ("blend", "Совместимость вкусов с другом (Blend)"),
        ("taste", "Мой вкус и подписки"),
        ("donate", "Поддержать проект (Stars / Крипто)"),
        ("lang", "Сменить язык (RU / EN)"),
        ("help", "Как пользоваться ботом"),
    ],
    "en": [
        ("start", "Main menu"),
        ("search", "Search tracks & artists"),
        ("wave", "My Wave (10 tracks)"),
        ("mix", "Daily Mix (10 tracks)"),
        ("releases", "New releases from your artists"),
        ("playlists", "My imported playlists"),
        ("app", "FreeWave app login code"),
        ("blend", "Taste match & shared Blend mix"),
        ("taste", "My taste profile & alerts"),
        ("donate", "Support the project (Stars / Crypto)"),
        ("lang", "Switch language (RU / EN)"),
        ("help", "How to use"),
    ],
}

# --- Main keyboard labels ---

BTN_SEARCH = {"ru": "🔎 Поиск", "en": "🔎 Search"}
BTN_WAVE = {"ru": "🌊 Моя волна", "en": "🌊 My Wave"}
BTN_MIX = {"ru": "✨ Микс дня", "en": "✨ Daily Mix"}
BTN_RELEASES = {"ru": "🆕 Новые релизы", "en": "🆕 New Releases"}
BTN_PLAYLISTS = {"ru": "📂 Плейлисты", "en": "📂 Playlists"}
BTN_TASTE = {"ru": "🎛 Мой вкус", "en": "🎛 My Taste"}
BTN_APP = {"ru": "📱 Код для приложения", "en": "📱 App Login Code"}
BTN_DONATE = {"ru": "💝 Поддержать", "en": "💝 Support"}
BTN_HELP = {"ru": "ℹ️ Помощь", "en": "ℹ️ Help"}

ALL_MENU_LABELS = {
    "search": set(BTN_SEARCH.values()),
    "wave": set(BTN_WAVE.values()),
    "mix": set(BTN_MIX.values()),
    "releases": set(BTN_RELEASES.values()),
    "playlists": set(BTN_PLAYLISTS.values()),
    "taste": set(BTN_TASTE.values()),
    "app": set(BTN_APP.values()),
    "donate": set(BTN_DONATE.values()),
    "help": set(BTN_HELP.values()),
}

# --- Localized strings ---

STRINGS: dict[str, dict[str, str]] = {
    "ru": {
        "access_denied": (
            "🔒 <b>Доступ по приглашению</b>\n\n"
            "Этот бот работает в закрытом режиме.\n"
            "Перейди по пригласительной ссылке от владельца, чтобы активировать доступ."
        ),
        "banned": "⛔ Доступ к боту для этого аккаунта ограничен.",
        "invite_invalid": "❌ Ссылка-приглашение недействительна, просрочена или исчерпан лимит активаций.",
        "invite_activated": "✅ <b>Приглашение принято!</b> Добро пожаловать в FreeWave.",
        "welcome": (
            "🎧 <b>FreeWave</b> — твоя личная self-hosted аудиотека в Telegram.\n\n"
            "🚀 <b>С чего начать:</b>\n"
            "Пришли ссылку на свой плейлист (<b>Яндекс Музыка, VK, Spotify, YouTube, SoundCloud</b>) или <code>.txt</code>-файл — "
            "либо просто напиши в чат пару любимых треков и лайкни их ❤️.\n\n"
            "🧠 <b>Умный самообучающийся подбор по вкусу:</b>\n"
            "Все твои плейлисты, лайки и дизлайки объединяются в <b>единый вкусовой профиль</b>. На его основе алгоритм формирует:\n"
            "• <b>🌊 Моя волна</b> — по 10 треков под настроение (режимы: Баланс, Открытия, Знакомое и волна от любого трека)\n"
            "• <b>✨ Микс дня</b> и <b>🆕 Новые релизы</b> — персональные подборки и свежие дропы любимых артистов\n"
            "• <b>🤝 Blend</b> — совместимость вкусов и общий плейлист с другом\n\n"
            "❤️ <b>Как обучать Волну:</b>\n"
            "Оценивай треки кнопками под аудио или просто нативными <b>реакциями Telegram</b> (<code>❤️ / 🔥 / 👍</code> — лайк, <code>👎</code> — дизлайк) — "
            "работает и здесь, и в твоём приватном канале-плейлисте. Нелюбимые артисты, похожие на них стили и клиповый мусор отсекаются автоматически, а с каждой десяткой попадания всё точнее.\n\n"
            "🔓 <b>Поиск оригиналов:</b> напиши <code>Артист — Название</code> — подберу полную оригинальную версию трека.\n"
            "🔀 <b>iOS и Android:</b> чтобы треки играли по порядку <b>сверху вниз</b> (а не наоборот), открой плеер вверху экрана и нажми на две стрелочки («Обратный порядок»).\n\n"
            "<i>Делитесь проектом с друзьями и слушайте качественную музыку 🎶</i>"
        ),
        "help": (
            "ℹ️ <b>Как пользоваться FreeWave</b>\n\n"
            "1️⃣ <b>Добавь свой плейлист (база вкуса):</b>\n"
            "   • отправь ссылку на плейлист, альбом или трек <b>Яндекс / VK Музыки</b> / <b>Spotify</b> / <b>YouTube</b> / <b>SoundCloud</b>;\n"
            "   • либо пришли <code>.txt</code> / <code>.csv</code> файл (по одному треку на строку: <code>Артист - Название</code>).\n"
            "   Все импортированные плейлисты сразу формируют твой <b>вкусовой профиль</b> для Моей волны, Микса дня, Новых релизов и Blend.\n"
            "2️⃣ <b>Поиск оригиналов:</b> просто напиши <code>Исполнитель — Название</code> в чат — бот подберёт полную оригинальную версию.\n"
            "3️⃣ <b>Умный подбор и обучение Волны (кнопки и реакции Telegram):</b>\n"
            "   • <code>❤️</code> или реакция <code>❤️ / 🔥 / 👍</code> — в «❤️ Любимые» и мгновенная подстройка следующей десятки под настроение;\n"
            "   • <code>👎</code> или реакция <code>👎</code> — скрывает трек, банит незнакомого артиста и понижает похожие на него жанры/соседей;\n"
            "   • <code>🌊</code> — запустить волну прямо по этому треку;\n"
            "   • <code>🔄</code> — скачать другую версию (если попалась цензурная/неточная).\n"
            "   <i>Чем чаще ставишь ❤️ и 👎, тем точнее алгоритм калибрует источники и стили под тебя.</i>\n"
            "4️⃣ <b>Выгрузка в свой приватный канал:</b> создай приватный канал, добавь бота админом и нажми «В канал» в 📂 Плейлисты — получишь офлайн-плейлист с фоном и CarPlay (реакции ❤️/👎 там тоже обучают твой вкус!).\n"
            "5️⃣ <b>Порядок треков (iOS и Android):</b> по умолчанию плеер Telegram проигрывает аудио в чате снизу вверх. Чтобы треки шли корректно <b>сверху вниз</b>, нажми на плеер вверху экрана и тыкни на значок <b>двух стрелочек</b> (⇄ / ⇅ — «Обратный порядок»).\n\n"
            "<i>Делитесь проектом с друзьями и слушайте качественную музыку 🎶</i>\n"
            "Сменить язык: /lang"
        ),
        "lang_prompt": "🌐 Выбери язык интерфейса / Choose interface language:",
        "lang_set": "✅ Язык переключён на <b>Русский</b>.",
        "quota_exceeded": "⏳ Достигнут часовой лимит новых загрузок ({limit}/ч). Треки из общего кэша по-прежнему доступны мгновенно — попробуй чуть позже.",
        "searching": "🔍 Ищу «{query}»…",
        "search_prompt": (
            "🔎 <b>Поиск треков и артистов</b>\n\n"
            "Напиши в чат <b>исполнителя</b> (например: <code>NLE Choppa</code>, <code>Скриптонит</code>) — покажу его топ треков, "
            "либо <b>исполнителя и название</b> (например: <code>Кино Группа крови</code>), или используй <code>/search запрос</code>.\n\n"
            "💡 <i>Ищу сразу по метаданным и подключённым источникам.</i>"
        ),
        "search_empty": "😕 По запросу «{query}» ничего не нашёл. Попробуй уточнить исполнителя или название.",
        "search_header": "🔎 <b>Результаты по запросу:</b> <code>{query}</code>\nВыбери нужный трек:",
        "artist_top_header": "🎤 <b>{artist}</b> — топ треков ({total} шт. • стр. {page}/{pages})\n<i>Выбери трек, скачай пятёрку сразу или запусти волну по артисту:</i>",
        "btn_artist_top": "🎤 Топ треков: {artist}",
        "btn_artist_dl5": "⬇️ Скачать {count} шт.",
        "btn_artist_wave": "🌊 Волна по артисту",
        "btn_back_track_search": "🔎 Обычный поиск треков",
        "artist_dl_start": "⚡ Загружаю {count} треков <b>{artist}</b>…",
        "artist_dl_done": "✅ Готово: загружено <b>{sent}</b> из {count} треков <b>{artist}</b>.",
        "downloading": "⬇️ Подбираю оригинальную версию: <b>{artist} — {title}</b>…",
        "download_failed": "⚠️ Не удалось скачать <b>{artist} — {title}</b> ({reason}).",
        "alt_searching": "🔄 Ищу альтернативную версию для <b>{artist} — {title}</b>…",
        "alt_none": "😕 Других подходящих версий для <b>{artist} — {title}</b> не нашлось.",
        "liked": "❤️ Добавлено в твой вкус",
        "unliked": "🤍 Убрано из любимых",
        "disliked": "👎 Учтено — больше не предложу",
        "caption_track": "{uncensored_badge}<b>{artist}</b> — {title}\n<code>{meta}</code>",
        "badge_uncensored": "🔓 ",
        "badge_standard": "🎵 ",
        "import_parsing": "📥 Разбираю источник…",
        "import_empty": "😕 Не удалось извлечь треки. Проверь, что плейлист публичный, или пришли .txt со строками вида <code>Артист - Название</code>.",
        "import_error": "⚠️ Ошибка импорта: {error}",
        "import_ready": (
            "📂 <b>Импорт готов: {title}</b>\n"
            "Найдено треков: <b>{count}</b>\n\n"
            "Треки добавлены в твой вкусовой профиль (для Моей волны и Новых релизов). "
            "Забирай порциями по 10 шт. прямо сюда или выгрузи в свой канал-плейлист."
        ),
        "import_batch_start": "⬇️ Загружаю треки {start}–{end} из {total}…",
        "import_batch_done": "✅ Готово: отправлено <b>{sent}</b>, пропущено/не найдено: <b>{failed}</b> ({offset}/{total}).",
        "import_all_done": "🎉 Все треки плейлиста <b>{title}</b> уже выданы!",
        "playlists_empty": (
            "📂 У тебя пока нет импортированных плейлистов.\n"
            "Пришли ссылку на <b>Яндекс Музыку</b>, <b>VK</b>, <b>Spotify</b>, <b>YouTube</b>, <b>SoundCloud</b> или <code>.txt</code> файл — "
            "или нажми кнопку ниже, чтобы посмотреть инструкцию."
        ),
        "playlists_header": (
            "📂 <b>Твои плейлисты</b> (<b>{count}</b> • всего <b>{tracks}</b> треков)\n"
            "<i>Рекомендации («Моя волна», «Микс дня», «Новые релизы») учитывают все твои плейлисты и лайки вместе.</i>"
        ),
        "btn_import_other": "📥 Спарсить с другой площадки",
        "import_other_guide": (
            "📥 <b>Импорт музыки с других площадок</b>\n\n"
            "Просто отправь сюда ссылку или файл — бот автоматически распознает источник и подберёт треки:\n\n"
            "🟡 <b>Яндекс Музыка</b> — плейлисты, «Мне нравится», альбомы и треки (открытые ссылки)\n"
            "🔵 <b>VK Музыка</b> — публичные плейлисты, альбомы и открытые аудио\n"
            "🟢 <b>Spotify</b> — плейлисты, альбомы, треки и короткие <code>spotify.link</code>\n"
            "🔴 <b>YouTube / YT Music</b> — плейлисты, альбомы и отдельные видео\n"
            "🟠 <b>SoundCloud</b> — плейлисты, альбомы, лайки, треки профилей и <code>on.soundcloud.com</code>\n"
            "📊 <b>Таблицы и файлы (.xlsx, .xls, .ods, .csv, .tsv, .txt) и Google Таблицы</b> — колонки Артист + Трек или строки <code>Артист - Название</code>\n\n"
            "🧠 <b>Как работают рекомендации:</b>\n"
            "Все загруженные тобой плейлисты с разных площадок объединяются в <b>единый вкусовой профиль</b>. "
            "На основе общего количества твоих треков и реакций (❤️ / 👎) система рекомендаций "
            "(Last.fm + Deezer + YouTube Music) подбирает «Мою волну», «Микс дня», «Новые релизы» и Blend с друзьями."
        ),
        "channel_link_prompt": (
            "📢 <b>Выгрузка в свой канал-плейлист</b>\n\n"
            "1. Создай приватный Telegram-канал.\n"
            "2. Добавь <code>@{bot_username}</code> в администраторы канала (право публикации сообщений).\n"
            "3. Перешли сюда <b>любой пост</b> из этого канала (или пришли его ID вида <code>-100...</code>)."
        ),
        "channel_linked": "✅ Канал привязан! Запускаю аккуратную выгрузку плейлиста <b>{title}</b> ({remaining} треков) в канал…",
        "channel_error": "❌ Не могу писать в этот канал. Убедись, что бот добавлен туда администратором с правом публикации.",
        "wave_building": "🌊 Настраиваю <b>Мою волну</b> ({mode})…",
        "wave_empty": (
            "🌊 Чтобы запустить <b>Мою волну</b>, мне нужно узнать твой вкус.\n\n"
            "Импортируй плейлист из Яндекс Музыки / <code>.txt</code> или найди и лайкни ❤️ пару любимых треков!"
        ),
        "wave_panel": "🌊 <b>Моя волна</b> • режим: <i>{mode}</i>\nТреки выше уже готовы к прослушиванию подряд. Оценивай ❤️ / 👎 (кнопками или реакциями) — следующая десятка подстроится под тебя.",
        "wave_controls_ready": "🌊 <b>Готово!</b> Оценивай треки ❤️ / 👎 или переключай режим и вайб:",
        "wave_panel_v2": (
            "🌊 <b>Моя волна</b> • {mode} • {vibe}\n"
            "🏷 <b>Стили:</b> <i>{tags}</i>\n\n"
            "Треки выше готовы к прослушиванию подряд. Оценивай ❤️ / 👎 — волна подстроится под твой стиль."
        ),
        "wave_mode_balance": "Баланс",
        "wave_mode_discovery": "Открытия",
        "wave_mode_familiar": "Знакомое",
        "wave_mode_seed": "По треку: {seed}",
        "wave_vibe_auto": "🎯 Авто",
        "wave_vibe_drive": "🔥 Кач",
        "wave_vibe_chill": "🌙 Чилл",
        "wave_vibe_deep": "🌑 Андер",
        "btn_dj_mix": "🎛 DJ-микс (плавные переходы)",
        "dj_mix_building": "🎛 Свожу до 5 треков с плавными переходами (4 сек)… Подожди ~20–30 сек.",
        "dj_mix_failed": "😕 Не удалось собрать DJ-микс на этот раз. Попробуй обновить волну!",
        "dj_mix_caption": "🎛 <b>DJ-микс Моей волны</b> • плавные переходы\n\n{chapters}",
        "mix_building": "✨ Собираю твой <b>Микс дня</b> (10 треков)…",
        "mix_header": "✨ <b>Микс дня</b>{subtitle}\n<i>Подобран по твоим лайкам, прослушиваниям и стилям.</i>",
        "releases_checking": "🆕 Ищу свежие релизы твоих артистов и близких по стилю…",
        "releases_empty_profile": "🆕 Пока не знаю твоих артистов. Импортируй плейлист или лайкни ❤️ несколько треков — и я начну отслеживать новинки.",
        "releases_none": "🆕 За последние 14 дней у твоих артистов и близких по стилю новых релизов не выходило.",
        "releases_header": "🆕 <b>Новые релизы твоих артистов</b> (за 14 дней):",
        "rel_reason_artist": "🎤 Твой артист",
        "rel_reason_style": "✨ По твоему стилю",
        "rel_card_caption": "🆕 <b>{artist} — {title}</b>\n{reason} • <i>{rtype}</i> • <code>{date}</code>{count_part}",
        "rel_btn_dl": "⬇️ Скачать релиз",
        "rel_btn_wave": "🌊 Волна в этом стиле",
        "rel_btn_mute": "🚫 Не этот артист",
        "rel_muted_ok": "🚫 Релизы «{artist}» скрыты из новинок.",
        "rel_expired": "ℹ️ Лента релизов обновилась — нажми 🆕 Новые релизы ещё раз.",
        "album_card_caption": "💿 <b>{label}</b>\nЗагружаю и отправляю треки…",
        "taste_card": (
            "🎛 <b>Твой музыкальный профиль</b>\n\n"
            "❤️ Любимых треков: <b>{likes}</b>\n"
            "📂 Импортировано: <b>{imports}</b>\n"
            "👎 Скрыто: <b>{dislikes}</b>\n"
            "🎤 Топ артисты: {artists}\n"
            "🏷 Теги вкуса: {tags}\n\n"
            "<b>Авто-подборки:</b>\n"
            "• Микс дня (09:00): <b>{mix_sub}</b>\n"
            "• Радар новинок (пятница 12:00): <b>{rel_sub}</b>"
        ),
        "on": "Вкл",
        "off": "Выкл",
        "none_yet": "пока мало данных",
        "btn_more_wave": "▶️ Ещё 10 треков",
        "btn_mode_balance": "⚖️ Баланс",
        "btn_mode_discovery": "🧭 Открытия",
        "btn_mode_familiar": "🏠 Знакомое",
        "btn_next_10": "▶️ +10 ({next_from}–{next_to})",
        "btn_next_25": "⏩ +25 ({next_from}–{next_to})",
        "btn_reset_pl": "⏮ К 1-му треку",
        "pl_reset_done": "⏮ Переместил к 1-му треку!",
        "btn_stop_batch": "⏹ Остановить",
        "btn_find_in_pl": "🔎 Найти в плейлисте",
        "btn_sync_pl": "🔄 Подгрузить новые",
        "btn_back_playlists": "◀️ К плейлистам",
        "btn_back_playlist": "◀️ Назад к плейлисту",
        "btn_to_channel": "📢 В мой канал",
        "btn_share_playlist": "🔗 Поделиться",
        "btn_clone_playlist": "📥 Сохранить плейлист себе",
        "btn_del_playlist": "🗑 Удалить",
        "btn_dl_new_tracks": "⬇️ Скачать новые ({count} шт.)",
        "btn_dl_found_tracks": "⬇️ Скачать найденные ({count} шт.)",
        "pl_find_prompt": (
            "🔎 <b>Поиск внутри «{title}»</b> ({total} треков)\n\n"
            "Напиши имя артиста или часть названия трека:"
        ),
        "pl_find_empty": "😕 В плейлисте <b>«{title}»</b> ничего не нашлось по запросу <code>{query}</code>.",
        "pl_find_results": "🔎 <b>Найдено в «{title}»</b> по запросу <code>{query}</code> (выбери трек):",
        "pl_syncing": "🔄 Проверяю обновления в <b>«{title}»</b>…",
        "pl_sync_none": "✅ В плейлисте <b>«{title}»</b> новых треков пока нет (всего {total}).",
        "pl_sync_found": (
            "🆕 <b>Найдено новых треков в «{title}»: {count}</b>\n\n"
            "{preview}\n\n"
            "Они уже добавлены в плейлист и твой вкус. Нажми кнопку ниже, чтобы сразу скачать их!"
        ),
        "pl_sync_no_url": "ℹ️ У этого плейлиста нет внешней ссылки (он загружен из текста/файла).",
        "batch_stopped": "⏹ Загрузка остановлена: отправлено <b>{sent}</b>, ошибок: <b>{failed}</b> ({offset}/{total}).",
        "batch_progress": "⚡ Параллельно загружаю {start}–{end} из {total}… (готово: {done}/{count})",
        "share_card": (
            "🔗 <b>Ссылка на плейлист «{title}»</b> ({count} треков)\n\n"
            "Отправь её другу — он сможет просмотреть треклист и в один клик сохранить копию себе:\n"
            "<code>{link}</code>"
        ),
        "share_not_found": "😕 Этот расшаренный плейлист не найден или был удалён.",
        "share_preview": (
            "🎧 <b>Плейлист от {author}: «{title}»</b>\n"
            "Треков: <b>{count}</b>\n\n"
            "{preview}\n\n"
            "Нажми кнопку ниже, чтобы сохранить копию себе в 📂 Плейлисты и добавить в свой вкус."
        ),
        "share_cloned": "✅ Плейлист <b>«{title}»</b> ({count} треков) сохранён у тебя и добавлен в твой вкусовой профиль!",
        "audio_memorized": "❤️ Запомнил <b>{artist} — {title}</b> в твоём вкусе! Моя волна учтёт этот трек.",
        "btn_toggle_mix": "✨ Микс дня: {state}",
        "btn_toggle_rel": "🆕 Новые релизы: {state}",
        "btn_switch_lang": "🌐 Язык: Русский",
        "btn_get_release": "🎧 {artist} — {title} ({date})",
        "favorites_pl_title": "❤️ Любимые",
        "add_to_pl_prompt": "➕ <b>Куда добавить «{artist} — {title}»?</b>",
        "added_to_pl": "✅ Добавлено в «{pl}»",
        "already_in_pl": "ℹ️ Уже есть в «{pl}»",
        "btn_new_pl_fav": "➕ В «❤️ Любимые»",
        "btn_blend": "🤝 Совместимость (Blend)",
        "blend_invite_card": (
            "🤝 <b>Совместимость вкусов (Blend)</b>\n\n"
            "Отправь эту ссылку другу — бот сравнит ваши музыкальные вкусы по артистам и тегам Last.fm, "
            "покажет % совпадения и соберёт <b>общий микс из 10 треков</b> для вас двоих:\n\n"
            "<code>{link}</code>"
        ),
        "blend_not_found": "😕 Ссылка совместимости недействительна.",
        "blend_self": "😄 Это твоя собственная ссылка! Перешли её другу, чтобы сравнить вкусы.",
        "blend_need_taste": "🎛 Чтобы посчитать совместимость, у обоих друзей должны быть импортированные треки или лайки ❤️.",
        "blend_building": "🤝 Считаю вашу музыкальную совместимость и собираю общий микс…",
        "blend_card": (
            "🤝 <b>Музыкальная совместимость: {a} × {b}</b>\n\n"
            "<code>{bar}</code> <b>{pct}%</b> — <i>{verdict}</i>\n\n"
            "🎤 <b>Общие артисты:</b> {artists}\n"
            "🏷 <b>Общий вайб:</b> {tags}\n\n"
            "Собрал для вас общий Blend-плейлист из <b>{count}</b> треков:"
        ),
        "blend_friend_notify": (
            "🤝 <b>{friend}</b> сравнил(а) музыкальный вкус с тобой!\n"
            "Совместимость: <b>{pct}%</b> (<i>{verdict}</i>) • Общий микс на {count} треков уже готов:"
        ),
        "btn_play_blend": "🎧 Слушать общий микс ({count} треков)",
        "inline_dl_btn": "🎧 Открыть / скачать в FreeWave",
        "inline_card_text": "🎵 <b>{artist}</b> — {title}\n<i>Нажми кнопку ниже, чтобы открыть трек в FreeWave.</i>",
        "donate_intro": (
            "💝 <b>Поддержать FreeWave</b>\n\n"
            "Бот работает бесплатно на личном сервере без рекламы. Любая поддержка помогает оплачивать прокси, канал и развитие.\n\n"
            "✨ <b>Бонус за поддержку ⭐ Stars:</b> на 30 дней снимается часовой лимит новых загрузок!\n\n"
            "Выбери сумму в <b>Telegram Stars ⭐</b> или открой крипто-кошельки:"
        ),
        "donate_invoice_title": "Поддержка FreeWave ({stars} ⭐)",
        "donate_invoice_desc": "Добровольная поддержка сервера FreeWave + снятие лимита новых загрузок на 30 дней.",
        "donate_thanks": (
            "🙏 <b>Огромное спасибо за поддержку ({stars} ⭐)!</b>\n\n"
            "Для твоего аккаунта на <b>30 дней</b> снят часовой лимит новых загрузок. Приятного прослушивания! 🎧"
        ),
        "donate_wallets_btn": "🪙 Крипто-кошельки",
        "donate_back_btn": "◀️ Назад к Stars",
        "donate_wallets_empty": "🪙 Кошельки пока не добавлены администратором. Можно поддержать через <b>Telegram Stars ⭐</b>.",
        "donate_wallets_header": "🪙 <b>Крипто-кошельки для поддержки FreeWave</b>\n<i>Нажми на адрес, чтобы скопировать:</i>\n\n{body}",
    },
    "en": {
        "access_denied": (
            "🔒 <b>Invite-Only Access</b>\n\n"
            "This bot is currently private.\n"
            "Please open an invite link from the owner to activate access."
        ),
        "banned": "⛔ Access for this account has been restricted.",
        "invite_invalid": "❌ This invite link is invalid, expired, or has reached its activation limit.",
        "invite_activated": "✅ <b>Invite accepted!</b> Welcome to FreeWave.",
        "welcome": (
            "🎧 <b>FreeWave</b> — your personal self-hosted audio library inside Telegram.\n\n"
            "🚀 <b>How to start:</b>\n"
            "Send a playlist link (<b>Yandex Music, VK, Spotify, YouTube, SoundCloud</b>) or a <code>.txt</code> file — "
            "or simply search for a couple of favorite tracks and tap ❤️.\n\n"
            "🧠 <b>Smart self-learning taste engine:</b>\n"
            "All your playlists, likes, and dislikes merge into one <b>unified taste profile</b>. From it, the bot builds:\n"
            "• <b>🌊 My Wave</b> — 10 adaptive tracks per tap (Balanced, Discovery, Familiar &amp; track-seed modes)\n"
            "• <b>✨ Daily Mix</b> &amp; <b>🆕 New Releases</b> — personalized drops &amp; fresh releases from your artists\n"
            "• <b>🤝 Blend</b> — taste match &amp; shared mix with a friend\n\n"
            "❤️ <b>Train Your Wave:</b>\n"
            "Rate tracks with inline buttons or native <b>Telegram reactions</b> (<code>❤️ / 🔥 / 👍</code> like, <code>👎</code> dislike) — "
            "works both here and in your private playlist channel. Disliked artists, adjacent genres, and clip junk get filtered out automatically, so every next batch fits you better.\n\n"
            "🔓 <b>Original editions:</b> type <code>Artist — Title</code> to fetch the clean original version.\n"
            "🔀 <b>iOS &amp; Android:</b> to play tracks <b>top-to-bottom</b> (instead of reverse), open the top player bar and tap the two arrows icon («Reverse order»).\n\n"
            "<i>Share this project with friends and enjoy great music 🎶</i>"
        ),
        "help": (
            "ℹ️ <b>How to use FreeWave</b>\n\n"
            "1️⃣ <b>Import your playlist (builds your taste):</b>\n"
            "   • paste a <b>Yandex Music</b> / <b>VK</b> / <b>Spotify</b> / <b>YouTube</b> / <b>SoundCloud</b> playlist, album, or track link;\n"
            "   • or upload a <code>.txt</code> / <code>.csv</code> file (one <code>Artist - Title</code> per line).\n"
            "   All imported playlists feed your <b>unified taste profile</b> for My Wave, Daily Mix, New Releases &amp; Blend.\n"
            "2️⃣ <b>Track search:</b> type <code>Artist — Title</code> right in chat to fetch the original track.\n"
            "3️⃣ <b>Smart self-learning recommendations (buttons &amp; Telegram reactions):</b>\n"
            "   • <code>❤️</code> or react <code>❤️ / 🔥 / 👍</code> — saves to «❤️ Favorites» &amp; steers the next 10-track batch to your mood;\n"
            "   • <code>👎</code> or react <code>👎</code> — hides the track, blocks unknown artists &amp; downranks similar clusters/genres;\n"
            "   • <code>🌊</code> — launch a wave seeded from this track;\n"
            "   • <code>🔄</code> — fetch an alternative version (if edited/mismatched).\n"
            "   <i>Every ❤️ and 👎 continuously calibrates sources and styles specifically to you.</i>\n"
            "4️⃣ <b>Export to your private channel:</b> create a private channel, add the bot as admin, and tap «Export to channel» in 📂 Playlists for offline/background/CarPlay listening (❤️/👎 reactions there train your taste too!).\n"
            "5️⃣ <b>Playback order (iOS &amp; Android):</b> Telegram's player defaults to bottom-to-top order in chats. For normal <b>top-to-bottom</b> playback, open the player bar at the top and tap the <b>two arrows</b> icon (⇄ / ⇅ — «Reverse order»).\n\n"
            "<i>Share this project with friends and enjoy great music 🎶</i>\n"
            "Switch language: /lang"
        ),
        "lang_prompt": "🌐 Choose interface language / Выбери язык интерфейса:",
        "lang_set": "✅ Language switched to <b>English</b>.",
        "quota_exceeded": "⏳ Hourly limit for new downloads reached ({limit}/h). Cached tracks remain instant — try again shortly.",
        "searching": "🔍 Searching «{query}»…",
        "search_prompt": (
            "🔎 <b>Track & Artist Search</b>\n\n"
            "Type an <b>artist name</b> (e.g. <code>NLE Choppa</code>) to get their top tracks, "
            "or <b>artist and track</b> (e.g. <code>The Weeknd Blinding Lights</code>), or use <code>/search query</code>.\n\n"
            "💡 <i>Searches across catalog metadata and configured sources in parallel.</i>"
        ),
        "search_empty": "😕 Nothing found for «{query}». Try refining artist or title.",
        "search_header": "🔎 <b>Search results for:</b> <code>{query}</code>\nPick a track:",
        "artist_top_header": "🎤 <b>{artist}</b> — Top Tracks ({total} tracks • page {page}/{pages})\n<i>Pick a track, download 5 at once, or launch an Artist Wave:</i>",
        "btn_artist_top": "🎤 Top tracks: {artist}",
        "btn_artist_dl5": "⬇️ Download {count}",
        "btn_artist_wave": "🌊 Artist Wave",
        "btn_back_track_search": "🔎 Track search results",
        "artist_dl_start": "⚡ Downloading {count} tracks by <b>{artist}</b>…",
        "artist_dl_done": "✅ Done: downloaded <b>{sent}</b> of {count} tracks by <b>{artist}</b>.",
        "downloading": "⬇️ Fetching original audio: <b>{artist} — {title}</b>…",
        "download_failed": "⚠️ Could not download <b>{artist} — {title}</b> ({reason}).",
        "alt_searching": "🔄 Looking for an alternative version of <b>{artist} — {title}</b>…",
        "alt_none": "😕 No other suitable versions found for <b>{artist} — {title}</b>.",
        "liked": "❤️ Added to your taste profile",
        "unliked": "🤍 Removed from favorites",
        "disliked": "👎 Noted — won't recommend again",
        "caption_track": "{uncensored_badge}<b>{artist}</b> — {title}\n<code>{meta}</code>",
        "badge_uncensored": "🔓 ",
        "badge_standard": "🎵 ",
        "import_parsing": "📥 Parsing source…",
        "import_empty": "😕 No tracks found. Ensure the playlist is public, or upload a .txt with <code>Artist - Title</code> lines.",
        "import_error": "⚠️ Import error: {error}",
        "import_ready": (
            "📂 <b>Import ready: {title}</b>\n"
            "Tracks parsed: <b>{count}</b>\n\n"
            "Added to your taste profile (for My Wave & New Releases). "
            "Receive them in batches of 10 here or export into your personal playlist channel."
        ),
        "import_batch_start": "⬇️ Fetching tracks {start}–{end} of {total}…",
        "import_batch_done": "✅ Batch done: delivered <b>{sent}</b>, skipped/failed: <b>{failed}</b> ({offset}/{total}).",
        "import_all_done": "🎉 All tracks from <b>{title}</b> have been delivered!",
        "playlists_empty": (
            "📂 You have no imported playlists yet.\n"
            "Send a link from <b>Yandex Music</b>, <b>VK</b>, <b>Spotify</b>, <b>YouTube</b>, <b>SoundCloud</b>, or a <code>.txt</code> file — "
            "or tap below to view supported sources."
        ),
        "playlists_header": (
            "📂 <b>Your Playlists</b> (<b>{count}</b> • <b>{tracks}</b> tracks total)\n"
            "<i>Recommendations (My Wave, Daily Mix, New Releases) combine all your playlists and likes together.</i>"
        ),
        "btn_import_other": "📥 Import from another platform",
        "import_other_guide": (
            "📥 <b>Import Music from Any Platform</b>\n\n"
            "Just paste a link or upload a file right into this chat — the bot detects the platform and resolves tracks:\n\n"
            "🟡 <b>Yandex Music</b> — public playlists, Likes, albums & tracks\n"
            "🔵 <b>VK Music</b> — public playlists, albums & open user audio\n"
            "🟢 <b>Spotify</b> — playlists, albums, tracks & <code>spotify.link</code>\n"
            "🔴 <b>YouTube / YT Music</b> — playlists, albums & videos\n"
            "🟠 <b>SoundCloud</b> — sets, albums, user likes/tracks & <code>on.soundcloud.com</code>\n"
            "📊 <b>Spreadsheets & files (.xlsx, .xls, .ods, .csv, .tsv, .txt) or Google Sheets</b> — Artist/Title columns or <code>Artist - Title</code> lines\n\n"
            "🧠 <b>How recommendations work:</b>\n"
            "Every playlist you import across all platforms merges into one <b>unified taste profile</b>. "
            "Using your combined library and ❤️ / 👎 signals, our recommendation engine "
            "(Last.fm + Deezer + YouTube Music) powers My Wave, Daily Mix, New Releases & Friend Blend."
        ),
        "channel_link_prompt": (
            "📢 <b>Export to your playlist channel</b>\n\n"
            "1. Create a private Telegram channel.\n"
            "2. Add <code>@{bot_username}</code> as an admin (post messages permission).\n"
            "3. Forward <b>any post</b> from that channel here (or send its ID like <code>-100...</code>)."
        ),
        "channel_linked": "✅ Channel linked! Exporting <b>{title}</b> ({remaining} tracks) cleanly to your channel…",
        "channel_error": "❌ Cannot post to that channel. Make sure the bot is an admin with post permission.",
        "wave_building": "🌊 Tuning <b>My Wave</b> ({mode})…",
        "wave_empty": (
            "🌊 To launch <b>My Wave</b>, I need a seed of your taste.\n\n"
            "Import a Yandex Music / <code>.txt</code> playlist or search & like ❤️ a couple of favorite tracks!"
        ),
        "wave_panel": "🌊 <b>My Wave</b> • mode: <i>{mode}</i>\nPlay the batch above continuously. Rate ❤️ / 👎 (buttons or reactions) — the next 10 tracks adapt instantly.",
        "wave_controls_ready": "🌊 <b>Ready!</b> Rate tracks ❤️ / 👎 or switch mode & vibe:",
        "wave_panel_v2": (
            "🌊 <b>My Wave</b> • {mode} • {vibe}\n"
            "🏷 <b>Styles:</b> <i>{tags}</i>\n\n"
            "Tracks above are queued cleanly. Rate ❤️ / 👎 to steer your style flow."
        ),
        "wave_mode_balance": "Balanced",
        "wave_mode_discovery": "Discovery",
        "wave_mode_familiar": "Familiar",
        "wave_mode_seed": "Seed: {seed}",
        "wave_vibe_auto": "🎯 Auto",
        "wave_vibe_drive": "🔥 Drive",
        "wave_vibe_chill": "🌙 Chill",
        "wave_vibe_deep": "🌑 Deep",
        "btn_dj_mix": "🎛 DJ Mix (Crossfade)",
        "dj_mix_building": "🎛 Mixing up to 5 tracks with smooth 4s crossfades… (~20–30s)",
        "dj_mix_failed": "😕 Couldn't stitch a DJ Mix right now. Try the next batch!",
        "dj_mix_caption": "🎛 <b>My Wave DJ Mix</b> • smooth transitions\n\n{chapters}",
        "mix_building": "✨ Crafting your <b>Daily Mix</b> (10 tracks)…",
        "mix_header": "✨ <b>Daily Mix</b>{subtitle}\n<i>Curated from your likes, listens, and musical styles.</i>",
        "releases_checking": "🆕 Checking fresh releases for your artists & style neighbors…",
        "releases_empty_profile": "🆕 No artists in your profile yet. Import a playlist or like ❤️ a few tracks first.",
        "releases_none": "🆕 No new releases from your artists or style neighbors over the last 14 days.",
        "releases_header": "🆕 <b>New releases from your artists</b> (last 14 days):",
        "rel_reason_artist": "🎤 Your artist",
        "rel_reason_style": "✨ By your style",
        "rel_card_caption": "🆕 <b>{artist} — {title}</b>\n{reason} • <i>{rtype}</i> • <code>{date}</code>{count_part}",
        "rel_btn_dl": "⬇️ Download release",
        "rel_btn_wave": "🌊 Wave in this style",
        "rel_btn_mute": "🚫 Hide artist",
        "rel_muted_ok": "🚫 Releases from {artist} are now hidden.",
        "rel_expired": "ℹ️ Release feed expired — tap 🆕 New Releases again.",
        "album_card_caption": "💿 <b>{label}</b>\nFetching & sending tracks…",
        "taste_card": (
            "🎛 <b>Your Music Profile</b>\n\n"
            "❤️ Liked tracks: <b>{likes}</b>\n"
            "📂 Imported tracks: <b>{imports}</b>\n"
            "👎 Disliked: <b>{dislikes}</b>\n"
            "🎤 Top artists: {artists}\n"
            "🏷 Taste tags: {tags}\n\n"
            "<b>Scheduled digests:</b>\n"
            "• Daily Mix (09:00): <b>{mix_sub}</b>\n"
            "• New Releases radar (Fri 12:00): <b>{rel_sub}</b>"
        ),
        "on": "On",
        "off": "Off",
        "none_yet": "not enough data yet",
        "btn_more_wave": "▶️ Next 10 tracks",
        "btn_mode_balance": "⚖️ Balanced",
        "btn_mode_discovery": "🧭 Discovery",
        "btn_mode_familiar": "🏠 Familiar",
        "btn_next_10": "▶️ +10 ({next_from}–{next_to})",
        "btn_next_25": "⏩ +25 ({next_from}–{next_to})",
        "btn_reset_pl": "⏮ Back to 1st track",
        "pl_reset_done": "⏮ Moved back to track #1!",
        "btn_stop_batch": "⏹ Stop",
        "btn_find_in_pl": "🔎 Search in playlist",
        "btn_sync_pl": "🔄 Sync new tracks",
        "btn_back_playlists": "◀️ All playlists",
        "btn_back_playlist": "◀️ Back to playlist",
        "btn_to_channel": "📢 To my channel",
        "btn_share_playlist": "🔗 Share",
        "btn_clone_playlist": "📥 Save playlist to my library",
        "btn_del_playlist": "🗑 Delete",
        "btn_dl_new_tracks": "⬇️ Download new ({count})",
        "btn_dl_found_tracks": "⬇️ Download found ({count})",
        "pl_find_prompt": (
            "🔎 <b>Search inside «{title}»</b> ({total} tracks)\n\n"
            "Type an artist or part of a track name:"
        ),
        "pl_find_empty": "😕 Nothing found in <b>«{title}»</b> for <code>{query}</code>.",
        "pl_find_results": "🔎 <b>Matches in «{title}»</b> for <code>{query}</code> (tap to download):",
        "pl_syncing": "🔄 Checking updates for <b>«{title}»</b>…",
        "pl_sync_none": "✅ No new tracks in <b>«{title}»</b> yet (total: {total}).",
        "pl_sync_found": (
            "🆕 <b>Found {count} new track(s) in «{title}»</b>\n\n"
            "{preview}\n\n"
            "Added to your playlist & taste profile. Tap below to download them right away!"
        ),
        "pl_sync_no_url": "ℹ️ This playlist has no external URL (imported from text/file).",
        "batch_stopped": "⏹ Batch stopped: sent <b>{sent}</b>, failed: <b>{failed}</b> ({offset}/{total}).",
        "batch_progress": "⚡ Downloading {start}–{end} of {total} in parallel… (done: {done}/{count})",
        "share_card": (
            "🔗 <b>Share link for «{title}»</b> ({count} tracks)\n\n"
            "Send this link to a friend so they can preview and clone it in one tap:\n"
            "<code>{link}</code>"
        ),
        "share_not_found": "😕 Shared playlist not found or has been deleted.",
        "share_preview": (
            "🎧 <b>Playlist from {author}: «{title}»</b>\n"
            "Tracks: <b>{count}</b>\n\n"
            "{preview}\n\n"
            "Tap below to save your own copy to 📂 Playlists and seed your taste profile."
        ),
        "share_cloned": "✅ Playlist <b>«{title}»</b> ({count} tracks) saved to your library & taste profile!",
        "audio_memorized": "❤️ Saved <b>{artist} — {title}</b> to your taste profile! My Wave will pick similar tracks.",
        "btn_toggle_mix": "✨ Daily Mix: {state}",
        "btn_toggle_rel": "🆕 New Releases: {state}",
        "btn_switch_lang": "🌐 Language: English",
        "btn_get_release": "🎧 {artist} — {title} ({date})",
        "favorites_pl_title": "❤️ Favorites",
        "add_to_pl_prompt": "➕ <b>Add «{artist} — {title}» to playlist:</b>",
        "added_to_pl": "✅ Added to «{pl}»",
        "already_in_pl": "ℹ️ Already in «{pl}»",
        "btn_new_pl_fav": "➕ To «❤️ Favorites»",
        "btn_blend": "🤝 Taste Match (Blend)",
        "blend_invite_card": (
            "🤝 <b>Music Taste Match (Blend)</b>\n\n"
            "Send this link to a friend — the bot will calculate your taste compatibility "
            "(artists + Last.fm tags) and build a <b>10-track shared Blend mix</b> for both of you:\n\n"
            "<code>{link}</code>"
        ),
        "blend_not_found": "😕 This Blend link is invalid.",
        "blend_self": "😄 That's your own link! Share it with a friend to compare tastes.",
        "blend_need_taste": "🎛 Both users need at least a few likes ❤️ or imported tracks to create a Blend.",
        "blend_building": "🤝 Calculating your music compatibility & crafting a shared Blend mix…",
        "blend_card": (
            "🤝 <b>Music Blend: {a} × {b}</b>\n\n"
            "<code>{bar}</code> <b>{pct}%</b> — <i>{verdict}</i>\n\n"
            "🎤 <b>Shared artists:</b> {artists}\n"
            "🏷 <b>Shared vibe:</b> {tags}\n\n"
            "Crafted a shared Blend playlist of <b>{count}</b> tracks:"
        ),
        "blend_friend_notify": (
            "🤝 <b>{friend}</b> matched tastes with you!\n"
            "Compatibility: <b>{pct}%</b> (<i>{verdict}</i>) • Your {count}-track Blend mix is ready:"
        ),
        "btn_play_blend": "🎧 Play shared mix ({count} tracks)",
        "inline_dl_btn": "🎧 Open / Download in FreeWave",
        "inline_card_text": "🎵 <b>{artist}</b> — {title}\n<i>Tap below to open this track in FreeWave.</i>",
        "donate_intro": (
            "💝 <b>Support FreeWave</b>\n\n"
            "This bot runs ad-free on a personal server. Any donation helps cover proxy bandwidth and upgrades.\n\n"
            "✨ <b>Supporter perk (⭐ Stars):</b> removes the hourly new-download limit for 30 days!\n\n"
            "Choose an amount in <b>Telegram Stars ⭐</b> or view crypto wallets:"
        ),
        "donate_invoice_title": "Support FreeWave ({stars} ⭐)",
        "donate_invoice_desc": "Voluntary server support + unlimited new downloads for 30 days.",
        "donate_thanks": (
            "🙏 <b>Thank you so much for your support ({stars} ⭐)!</b>\n\n"
            "Your hourly download limit has been lifted for <b>30 days</b>. Enjoy the music! 🎧"
        ),
        "donate_wallets_btn": "🪙 Crypto Wallets",
        "donate_back_btn": "◀️ Back to Stars",
        "donate_wallets_empty": "🪙 Crypto wallets are not configured yet. You can support with <b>Telegram Stars ⭐</b>.",
        "donate_wallets_header": "🪙 <b>Crypto Wallets to Support FreeWave</b>\n<i>Tap any address to copy:</i>\n\n{body}",
    },
}


def detect_lang(code: str | None) -> str:
    if code and code.lower().startswith("en"):
        return "en"
    return "ru"


def t(lang: str, key: str, **kwargs: Any) -> str:
    bucket = STRINGS.get(lang, STRINGS["ru"])
    text = bucket.get(key, STRINGS["ru"].get(key, key))
    return text.format(**kwargs) if kwargs else text
