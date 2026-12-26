"""Spotify/Apple-Music-inspired dark-glass visual card renderers (pure RAM + bounded LRU cover cache)."""

from __future__ import annotations

import asyncio
import colorsys
import io
import logging
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from bot.net import http_hub, request_with_retry

log = logging.getLogger(__name__)

_FONT_CANDIDATES: dict[str, tuple[str, ...]] = {
    "black": (
        "/usr/share/fonts/opentype/inter/Inter-ExtraBold.otf",
        "/usr/share/fonts/opentype/inter/Inter-Bold.otf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ),
    "bold": (
        "/usr/share/fonts/opentype/inter/Inter-Bold.otf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ),
    "semi": (
        "/usr/share/fonts/opentype/inter/InterDisplay-SemiBold.otf",
        "/usr/share/fonts/opentype/inter/Inter-Bold.otf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ),
    "reg": (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ),
    "mono": (
        "/usr/share/fonts/truetype/jetbrains-mono/JetBrainsMono-SemiBold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    ),
}

_COVER_CACHE_MAX = 48
_cover_lru: OrderedDict[str, bytes] = OrderedDict()

_VIBE_PALETTES: dict[str, tuple[tuple[int, int, int], tuple[int, int, int]]] = {
    "": ((139, 92, 246), (34, 211, 238)),        # Violet -> Cyan
    "drive": ((249, 115, 22), (236, 72, 153)),  # Flame Orange -> Magenta
    "chill": ((56, 189, 248), (129, 140, 248)), # Sky Cyan -> Indigo
    "deep": ((168, 85, 247), (16, 185, 129)),   # Deep Violet -> Emerald
}


@lru_cache(maxsize=64)
def _font(weight: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path_str in _FONT_CANDIDATES.get(weight, _FONT_CANDIDATES["bold"]):
        p = Path(path_str)
        if p.exists():
            try:
                return ImageFont.truetype(str(p), size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def get_cached_cover_bytes(url: str) -> bytes | None:
    """Return cached 600px JPEG cover bytes from RAM LRU cache if present (0ms)."""
    u = (url or "").strip()
    if u and u in _cover_lru:
        _cover_lru.move_to_end(u)
        return _cover_lru[u]
    return None


async def fetch_cover_bytes(url: str) -> bytes | None:
    """Download cover image bytes into bounded 48-entry LRU cache (fast-fail timeouts)."""
    u = (url or "").strip()
    if not u or not u.startswith("http"):
        return None
    cached = get_cached_cover_bytes(u)
    if cached is not None:
        return cached
    order = ((http_hub.direct, 3.5), (http_hub.proxied, 3.5)) if http_hub.is_direct_cover_url(u) else ((http_hub.proxied, 3.5), (http_hub.direct, 2.5))
    for client, tout in order:
        try:
            r = await request_with_retry(client, "GET", u, retries=0, timeout=tout)
            if r.status_code == 200 and r.content and len(r.content) > 500:
                img = Image.open(io.BytesIO(r.content)).convert("RGB")
                img.thumbnail((600, 600), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=88)
                raw = buf.getvalue()
                _cover_lru[u] = raw
                if len(_cover_lru) > _COVER_CACHE_MAX:
                    _cover_lru.popitem(last=False)
                return raw
        except Exception:
            continue
    return None


async def fetch_covers_bulk(urls: list[str], *, limit: int = 4) -> list[Image.Image]:
    """Fetch up to `limit` unique covers in parallel cleanly."""
    clean_urls: list[str] = []
    seen: set[str] = set()
    for u in urls:
        us = (u or "").strip()
        if us and us not in seen:
            seen.add(us)
            clean_urls.append(us)
        if len(clean_urls) >= limit:
            break
    if not clean_urls:
        return []
    raw_list = await asyncio.gather(*(fetch_cover_bytes(u) for u in clean_urls), return_exceptions=True)
    imgs: list[Image.Image] = []
    for raw in raw_list:
        if isinstance(raw, bytes):
            try:
                imgs.append(Image.open(io.BytesIO(raw)).convert("RGB"))
            except Exception:
                continue
    return imgs


def _dominant_accent(img: Image.Image | None, fallback: tuple[int, int, int] = (139, 92, 246)) -> tuple[int, int, int]:
    if img is None:
        return fallback
    small = img.resize((24, 24), Image.Resampling.BILINEAR)
    best_score = -1.0
    best_rgb = fallback
    for r, g, b in small.getdata():
        h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
        if v < 0.25 or s < 0.22:
            continue
        score = s * (0.6 + 0.4 * v)
        if score > best_score:
            best_score = score
            nr, ng, nb = colorsys.hsv_to_rgb(h, max(0.55, min(0.90, s)), max(0.68, min(0.95, v)))
            best_rgb = (int(nr * 255), int(ng * 255), int(nb * 255))
    return best_rgb


def _rounded_cover(img: Image.Image, size: int, radius: int) -> Image.Image:
    sq = img.copy()
    w, h = sq.size
    side = min(w, h)
    left = (w - side) // 2
    top = (h - side) // 2
    sq = sq.crop((left, top, left + side, top + side)).resize((size, size), Image.Resampling.LANCZOS).convert("RGBA")
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size, size), radius=radius, fill=255)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(sq, (0, 0), mask)
    return out


def _mosaic_2x2(covers: list[Image.Image], size: int, radius: int, accent: tuple[int, int, int]) -> Image.Image:
    """Create sleek 2x2 rounded album art mosaic (or single hero cover / vector placeholder)."""
    if len(covers) == 1:
        return _rounded_cover(covers[0], size, radius)
    tile = (size - 10) // 2
    canvas = Image.new("RGB", (size, size), (16, 20, 32))
    coords = [(0, 0), (tile + 10, 0), (0, tile + 10), (tile + 10, tile + 10)]
    if covers:
        for i, (cx, cy) in enumerate(coords):
            src = covers[i % len(covers)]
            part = _rounded_cover(src, tile, max(10, radius // 2))
            canvas.paste(part, (cx, cy), part)
    else:
        draw = ImageDraw.Draw(canvas, "RGBA")
        for idx, (cx, cy) in enumerate(coords):
            c_mix = (
                max(22, min(220, accent[0] // (1 + idx % 2) + 18)),
                max(26, min(220, accent[1] // (1 + (idx + 1) % 2) + 22)),
                max(42, min(230, accent[2] + 15)),
                235,
            )
            draw.rounded_rectangle((cx, cy, cx + tile, cy + tile), radius=16, fill=c_mix)
            # Minimalist vinyl circle motif
            mid_x, mid_y = cx + tile // 2, cy + tile // 2
            draw.ellipse((mid_x - 28, mid_y - 28, mid_x + 28, mid_y + 28), outline=(255, 255, 255, 70), width=3)
            draw.ellipse((mid_x - 8, mid_y - 8, mid_x + 8, mid_y + 8), fill=(255, 255, 255, 110))

    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size, size), radius=radius, fill=255)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(canvas, (0, 0), mask)
    return out


def _dark_glass_canvas(
    width: int,
    height: int,
    covers: list[Image.Image],
    c1: tuple[int, int, int],
    c2: tuple[int, int, int],
) -> Image.Image:
    """Render deep obsidian backdrop with blurred cover ambient aura + subtle sheen."""
    base = Image.new("RGBA", (width, height), (9, 12, 20, 255))
    if covers:
        bg_cover = covers[0].resize((width, height), Image.Resampling.BILINEAR)
        bg_cover = ImageEnhance.Color(bg_cover).enhance(1.35)
        bg_cover = ImageEnhance.Brightness(bg_cover).enhance(0.42)
        bg_cover = bg_cover.filter(ImageFilter.GaussianBlur(radius=48)).convert("RGBA")
        base = Image.alpha_composite(base, bg_cover)

    glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for r in range(380, 40, -20):
        a = int(34 * (1 - r / 390) ** 1.5)
        gd.ellipse((int(width * 0.16) - r, int(height * 0.25) - r, int(width * 0.16) + r, int(height * 0.25) + r), fill=(*c1, a))
        gd.ellipse((int(width * 0.85) - r, int(height * 0.80) - r, int(width * 0.85) + r, int(height * 0.80) + r), fill=(*c2, a))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=36))
    base = Image.alpha_composite(base, glow)

    # Dark translucent glass scrim for razor-sharp typography legibility
    scrim = Image.new("RGBA", (width, height), (8, 11, 19, 165))
    base = Image.alpha_composite(base, scrim)

    # Frosted main card panel
    panel = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    pd = ImageDraw.Draw(panel)
    pd.rounded_rectangle(
        (28, 28, width - 28, height - 28),
        radius=30,
        fill=(15, 20, 34, 195),
        outline=(255, 255, 255, 34),
        width=2,
    )
    return Image.alpha_composite(base, panel).convert("RGB")


def _fit_text(draw: ImageDraw.ImageDraw, text: str, font: Any, max_width: int) -> str:
    txt = " ".join(str(text or "").split())
    if not txt:
        return ""
    if draw.textlength(txt, font=font) <= max_width:
        return txt
    while len(txt) > 2 and draw.textlength(txt + "...", font=font) > max_width:
        txt = txt[:-1]
    return txt.rstrip() + "..."


def _draw_pill(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    label: str,
    *,
    fill: tuple[int, int, int, int],
    outline: tuple[int, int, int, int],
    text_color: tuple[int, int, int, int] = (241, 245, 249, 255),
    font_weight: str = "bold",
    font_size: int = 19,
    pad_x: int = 16,
    height: int = 34,
) -> int:
    fnt = _font(font_weight, font_size)
    tw = int(draw.textlength(label, font=fnt))
    w = tw + pad_x * 2
    draw.rounded_rectangle((x, y, x + w, y + height), radius=height // 2, fill=fill, outline=outline, width=1)
    draw.text((x + pad_x, y + (height - font_size) // 2 - 2), label, font=fnt, fill=text_color)
    return x + w + 10


def _to_jpeg(img: Image.Image, quality: int = 91) -> bytes:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue()


def _draw_wave_bars(draw: ImageDraw.ImageDraw, x: int, y: int, c1: tuple[int, int, int], c2: tuple[int, int, int]) -> None:
    heights = [14, 24, 34, 22, 30, 18, 26]
    for i, h in enumerate(heights):
        t = i / max(1, len(heights) - 1)
        col = tuple(int(c1[k] + (c2[k] - c1[k]) * t) for k in range(3)) + (235,)
        bx = x + i * 10
        draw.rounded_rectangle((bx, y + 34 - h, bx + 5, y + 34), radius=2, fill=col)


def render_wave_card(
    picks: list[dict[str, Any]],
    *,
    mode_label: str,
    vibe: str,
    vibe_label: str,
    style_tags: list[str],
    covers: list[Image.Image],
    lang: str = "ru",
) -> bytes:
    """Render 1080x640 dark-glass 'My Wave' visual card."""
    w, h = 1080, 640
    c1, c2 = _VIBE_PALETTES.get(vibe, _VIBE_PALETTES[""])
    if covers:
        c1 = _dominant_accent(covers[0], c1)
    canvas = _dark_glass_canvas(w, h, covers, c1, c2)

    # Left album mosaic + soft shadow
    mosaic = _mosaic_2x2(covers, 356, 26, c1)
    canvas.paste(mosaic, (64, 144), mosaic)

    draw = ImageDraw.Draw(canvas, "RGBA")
    # Top badges
    nx = _draw_pill(
        draw,
        64,
        62,
        "MY WAVE" if lang == "en" else "МОЯ ВОЛНА",
        fill=(*c1, 225),
        outline=(255, 255, 255, 95),
        font_size=19,
        height=38,
    )
    nx = _draw_pill(
        draw,
        nx,
        62,
        f"{mode_label} / {vibe_label}".upper(),
        fill=(255, 255, 255, 28),
        outline=(255, 255, 255, 65),
        font_size=18,
        height=38,
    )
    _draw_wave_bars(draw, w - 134, 62, c1, c2)

    # Right column: Heading + Style DNA pills + Tracklist preview
    rx = 462
    max_tw = w - rx - 64
    headline = "Selected by your sound" if lang == "en" else "Волна настроена по стилю"
    draw.text((rx, 140), headline, font=_font("black", 36), fill=(248, 250, 252, 255))

    # Style chips row
    tx = rx
    for tg in (style_tags or ["style radio", "discovery"])[:4]:
        chip = f"#{tg}"
        est_w = int(draw.textlength(chip, font=_font("semi", 17))) + 32
        if tx + est_w > w - 60:
            break
        tx = _draw_pill(
            draw,
            tx,
            196,
            chip,
            fill=(*c2, 42),
            outline=(*c2, 130),
            text_color=(224, 242, 254, 255),
            font_weight="semi",
            font_size=17,
            pad_x=14,
            height=30,
        )

    # Track rows (top 5 of batch)
    ry = 252
    for idx, p in enumerate(picks[:5], start=1):
        draw.rounded_rectangle(
            (rx, ry, w - 62, ry + 56),
            radius=14,
            fill=(255, 255, 255, 18 if idx % 2 else 11),
            outline=(255, 255, 255, 28),
            width=1,
        )
        draw.text((rx + 16, ry + 15), f"{idx:02d}", font=_font("mono", 20), fill=(*c2, 240))
        title_str = _fit_text(draw, f"{p.get('artist', '')} — {p.get('title', '')}", _font("bold", 20), max_tw - 85)
        draw.text((rx + 60, ry + 14), title_str, font=_font("bold", 20), fill=(241, 245, 249, 255))
        ry += 64

    more_n = max(0, len(picks) - 5)
    if lang == "en":
        more_part = f"+ {more_n} more tracks below  •  " if more_n > 0 else ""
        footer = f"{more_part}Rate tracks to steer the flow"
    else:
        more_part = f"+ ещё {more_n} треков ниже  •  " if more_n > 0 else ""
        footer = f"{more_part}Оценивай ❤️ / 👎 для точной подстройки"
    draw.text((rx, 578), footer.replace("❤️ / 👎 ", ""), font=_font("semi", 17), fill=(148, 163, 184, 230))
    return _to_jpeg(canvas)


def render_mix_card(
    picks: list[dict[str, Any]],
    *,
    style_tags: list[str],
    covers: list[Image.Image],
    lang: str = "ru",
) -> bytes:
    """Render 1080x640 dark-glass 'Daily Mix' visual card."""
    w, h = 1080, 640
    c1, c2 = (245, 158, 11), (139, 92, 246)
    if covers:
        c1 = _dominant_accent(covers[0], c1)
    canvas = _dark_glass_canvas(w, h, covers, c1, c2)
    mosaic = _mosaic_2x2(covers, 356, 26, c1)
    canvas.paste(mosaic, (64, 144), mosaic)

    draw = ImageDraw.Draw(canvas, "RGBA")
    nx = _draw_pill(
        draw,
        64,
        62,
        "DAILY MIX" if lang == "en" else "МИКС ДНЯ",
        fill=(*c1, 225),
        outline=(255, 255, 255, 95),
        font_size=19,
        height=38,
    )
    _draw_pill(
        draw,
        nx,
        62,
        f"{len(picks)} TRACKS" if lang == "en" else f"{len(picks)} ТРЕКОВ",
        fill=(255, 255, 255, 28),
        outline=(255, 255, 255, 65),
        font_size=18,
        height=38,
    )
    _draw_wave_bars(draw, w - 134, 62, c1, c2)

    rx = 462
    max_tw = w - rx - 64
    headline = "Your daily sound edit" if lang == "en" else "Персональный микс дня"
    draw.text((rx, 140), headline, font=_font("black", 36), fill=(248, 250, 252, 255))

    tx = rx
    for tg in (style_tags or ["mix", "style"])[:4]:
        chip = f"#{tg}"
        if tx + int(draw.textlength(chip, font=_font("semi", 17))) + 32 > w - 60:
            break
        tx = _draw_pill(
            draw,
            tx,
            196,
            chip,
            fill=(*c2, 42),
            outline=(*c2, 130),
            text_color=(224, 242, 254, 255),
            font_weight="semi",
            font_size=17,
            pad_x=14,
            height=30,
        )

    ry = 252
    for idx, p in enumerate(picks[:5], start=1):
        draw.rounded_rectangle(
            (rx, ry, w - 62, ry + 56),
            radius=14,
            fill=(255, 255, 255, 18 if idx % 2 else 11),
            outline=(255, 255, 255, 28),
            width=1,
        )
        draw.text((rx + 16, ry + 15), f"{idx:02d}", font=_font("mono", 20), fill=(*c1, 235))
        title_str = _fit_text(draw, f"{p.get('artist', '')} — {p.get('title', '')}", _font("bold", 20), max_tw - 85)
        draw.text((rx + 60, ry + 14), title_str, font=_font("bold", 20), fill=(241, 245, 249, 255))
        ry += 64

    return _to_jpeg(canvas)


def render_release_card(
    *,
    artist: str,
    title: str,
    record_type: str,
    release_date: str,
    track_count: int,
    match_reason: str,
    index: int,
    total: int,
    cover: Image.Image | None,
    lang: str = "ru",
) -> bytes:
    """Render 1000x1060 hero release card for interactive single-message carousel."""
    w, h = 1000, 1060
    covers = [cover] if cover is not None else []
    c1 = _dominant_accent(cover, (139, 92, 246))
    c2 = (34, 211, 238)
    canvas = _dark_glass_canvas(w, h, covers, c1, c2)

    draw = ImageDraw.Draw(canvas, "RGBA")
    top_badge = f"NEW RELEASE  ·  {index + 1} / {total}" if lang == "en" else f"НОВЫЙ РЕЛИЗ  ·  {index + 1} / {total}"
    nx = _draw_pill(
        draw,
        64,
        60,
        top_badge,
        fill=(*c1, 225),
        outline=(255, 255, 255, 95),
        font_size=19,
        height=38,
    )
    reason_lbl = (
        ("BY YOUR STYLE" if match_reason == "style" else "YOUR ARTIST")
        if lang == "en"
        else ("ПО ТВОЕМУ СТИЛЮ" if match_reason == "style" else "ТВОЙ АРТИСТ")
    )
    _draw_pill(
        draw,
        nx,
        60,
        reason_lbl,
        fill=(16, 185, 129, 62) if match_reason == "style" else (255, 255, 255, 28),
        outline=(16, 185, 129, 185) if match_reason == "style" else (255, 255, 255, 65),
        font_size=18,
        height=38,
    )

    # Large spotlight cover art
    cov_size = 560
    cx = (w - cov_size) // 2
    cy = 138
    if cover is not None:
        cov_img = _rounded_cover(cover, cov_size, 32)
    else:
        cov_img = _mosaic_2x2([], cov_size, 32, c1)
    canvas.paste(cov_img, (cx, cy), cov_img)

    draw = ImageDraw.Draw(canvas, "RGBA")
    max_tw = w - 128
    art_txt = _fit_text(draw, artist, _font("bold", 30), max_tw)
    draw.text((64, 742), art_txt, font=_font("bold", 30), fill=(*c2, 245))

    ttl_txt = _fit_text(draw, title, _font("black", 46), max_tw)
    draw.text((64, 788), ttl_txt, font=_font("black", 46), fill=(248, 250, 252, 255))

    rtype_map = {"album": "ALBUM" if lang == "en" else "АЛЬБОМ", "ep": "EP", "single": "SINGLE" if lang == "en" else "СИНГЛ"}
    meta_y = 876
    mx = _draw_pill(
        draw,
        64,
        meta_y,
        rtype_map.get(record_type.lower(), record_type.upper()),
        fill=(255, 255, 255, 28),
        outline=(255, 255, 255, 65),
        font_size=18,
        height=36,
    )
    mx = _draw_pill(
        draw,
        mx,
        meta_y,
        release_date,
        fill=(255, 255, 255, 28),
        outline=(255, 255, 255, 65),
        font_weight="mono",
        font_size=18,
        height=36,
    )
    if track_count > 0:
        _draw_pill(
            draw,
            mx,
            meta_y,
            f"{track_count} TRK" if lang == "en" else f"{track_count} ТРЕК.",
            fill=(255, 255, 255, 28),
            outline=(255, 255, 255, 65),
            font_size=18,
            height=36,
        )

    # Subtle progress bar dots at card bottom
    dots_n = min(total, 12)
    dot_step = 18
    dx0 = (w - dots_n * dot_step) // 2
    active_dot = min(dots_n - 1, round(index * (dots_n - 1) / max(1, total - 1))) if total > 1 else 0
    for i in range(dots_n):
        col = (*c1, 255) if i == active_dot else (148, 163, 184, 90)
        r = 5 if i == active_dot else 4
        dx = dx0 + i * dot_step
        draw.ellipse((dx - r, 982 - r, dx + r, 982 + r), fill=col)

    return _to_jpeg(canvas)


def render_album_card(
    *,
    artist: str,
    title: str,
    tracks: list[Any],
    cover: Image.Image | None,
    lang: str = "ru",
) -> bytes:
    """Render 1080x640 dark-glass album/EP preview card sent before album tracks."""
    w, h = 1080, 640
    covers = [cover] if cover is not None else []
    c1 = _dominant_accent(cover, (139, 92, 246))
    c2 = (56, 189, 248)
    canvas = _dark_glass_canvas(w, h, covers, c1, c2)

    cov_img = _rounded_cover(cover, 356, 26) if cover is not None else _mosaic_2x2([], 356, 26, c1)
    canvas.paste(cov_img, (64, 152), cov_img)

    draw = ImageDraw.Draw(canvas, "RGBA")
    _draw_pill(
        draw,
        64,
        62,
        "RELEASE TRACKLIST" if lang == "en" else "ТРЕКЛИСТ РЕЛИЗА",
        fill=(*c1, 220),
        outline=(255, 255, 255, 90),
        font_size=19,
        height=38,
    )
    rx = 462
    max_tw = w - rx - 64
    draw.text((rx, 136), _fit_text(draw, artist, _font("bold", 24), max_tw), font=_font("bold", 24), fill=(*c2, 245))
    draw.text((rx, 170), _fit_text(draw, title, _font("black", 36), max_tw), font=_font("black", 36), fill=(248, 250, 252, 255))

    ry = 236
    for idx, tr in enumerate(tracks[:6], start=1):
        t_name = getattr(tr, "title", None) or (tr.get("title") if isinstance(tr, dict) else str(tr))
        dur = int(getattr(tr, "duration_s", 0) or (tr.get("duration_s", 0) if isinstance(tr, dict) else 0))
        mmss = f"{dur // 60}:{dur % 60:02d}" if dur > 0 else ""
        draw.rounded_rectangle(
            (rx, ry, w - 64, ry + 50),
            radius=12,
            fill=(255, 255, 255, 18 if idx % 2 else 11),
            outline=(255, 255, 255, 28),
            width=1,
        )
        draw.text((rx + 14, ry + 13), f"{idx:02d}", font=_font("mono", 18), fill=(*c1, 240))
        draw.text((rx + 56, ry + 12), _fit_text(draw, str(t_name), _font("bold", 19), max_tw - 140), font=_font("bold", 19), fill=(241, 245, 249, 255))
        if mmss:
            draw.text((w - 130, ry + 14), mmss, font=_font("mono", 17), fill=(148, 163, 184, 230))
        ry += 56

    if len(tracks) > 6:
        more = f"+ {len(tracks) - 6} more tracks" if lang == "en" else f"+ ещё {len(tracks) - 6} треков"
        draw.text((rx, 578), more, font=_font("semi", 17), fill=(148, 163, 184, 230))
    return _to_jpeg(canvas)


def render_taste_card(
    *,
    style_breakdown: list[tuple[str, int]],
    top_artists: list[str],
    likes_count: int,
    imports_count: int,
    covers: list[Image.Image],
    lang: str = "ru",
) -> bytes:
    """Render 1080x640 dark-glass Taste DNA card with horizontal genre spectrum bars."""
    w, h = 1080, 640
    c1, c2 = (139, 92, 246), (16, 185, 129)
    canvas = _dark_glass_canvas(w, h, covers, c1, c2)
    draw = ImageDraw.Draw(canvas, "RGBA")

    nx = _draw_pill(
        draw,
        64,
        60,
        "TASTE DNA" if lang == "en" else "ДНК ТВОЕГО ВКУСА",
        fill=(*c1, 225),
        outline=(255, 255, 255, 95),
        font_size=19,
        height=38,
    )
    nx = _draw_pill(
        draw,
        nx,
        60,
        f"{imports_count} TRACKS" if lang == "en" else f"{imports_count} ТРЕКОВ",
        fill=(255, 255, 255, 28),
        outline=(255, 255, 255, 65),
        font_size=18,
        height=38,
    )
    _draw_pill(
        draw,
        nx,
        60,
        f"{likes_count} LIKES" if lang == "en" else f"{likes_count} ЛАЙКОВ",
        fill=(236, 72, 153, 62),
        outline=(236, 72, 153, 160),
        font_size=18,
        height=38,
    )

    # Left: Top Style Percentage Bars
    draw.text((64, 134), "Style spectrum" if lang == "en" else "Карта стилей", font=_font("black", 34), fill=(248, 250, 252, 255))
    bars = style_breakdown[:5] or [("cloud rap", 38), ("trap", 28), ("pluggnb", 19), ("drill", 15)]
    palette = [(139, 92, 246), (34, 211, 238), (16, 185, 129), (249, 115, 22), (236, 72, 153)]
    by = 198
    bar_max_w = 540
    for idx, (tg, pct) in enumerate(bars):
        col = palette[idx % len(palette)]
        draw.text((64, by), tg.upper(), font=_font("bold", 18), fill=(226, 232, 240, 255))
        draw.text((64 + bar_max_w - 58, by), f"{pct}%", font=_font("mono", 18), fill=(*col, 255))
        track_y = by + 28
        draw.rounded_rectangle((64, track_y, 64 + bar_max_w, track_y + 16), radius=8, fill=(255, 255, 255, 28))
        fill_w = max(24, int(bar_max_w * min(100, pct) / 100.0))
        draw.rounded_rectangle((64, track_y, 64 + fill_w, track_y + 16), radius=8, fill=(*col, 235))
        by += 68

    # Right: Mosaic + Core Artists
    mosaic = _mosaic_2x2(covers, 290, 24, c1)
    canvas.paste(mosaic, (708, 134), mosaic)
    draw = ImageDraw.Draw(canvas, "RGBA")
    draw.text((708, 444), "CORE ARTISTS" if lang == "en" else "ОПОРНЫЕ АРТИСТЫ", font=_font("mono", 15), fill=(148, 163, 184, 230))
    ay = 472
    for art in top_artists[:4]:
        draw.text((708, ay), _fit_text(draw, f"• {art}", _font("bold", 20), 308), font=_font("bold", 20), fill=(241, 245, 249, 255))
        ay += 31

    return _to_jpeg(canvas)


def render_dj_mix_thumb(covers: list[Image.Image]) -> bytes:
    """Render 512x512 crisp 2x2 cover artwork for Telegram DJ crossfade MP3 thumbnail."""
    canvas = _mosaic_2x2(covers, 512, 0, (139, 92, 246))
    return _to_jpeg(canvas, quality=88)
