"""Bot branding: bilingual RU/EN Telegram profile setup + clean minimalist avatar generator."""

from __future__ import annotations

import logging
import math
from pathlib import Path

from aiogram import Bot
from aiogram.types import BotCommand
from PIL import Image, ImageDraw, ImageFilter

from bot.config import get_settings
from bot.i18n import BRAND_COMMANDS, BRAND_DESCRIPTION, BRAND_NAME, BRAND_SHORT_DESC

log = logging.getLogger(__name__)


def generate_avatar(dest: Path | None = None) -> Path:
    """Render a crisp 1024x1024 dark-obsidian minimalist music wave avatar (4x supersampled)."""
    out_path = dest or (get_settings().assets_dir / "avatar.png")
    out_path.parent.mkdir(parents=True, exist_ok=True)

    size = 1024
    # 1. Base deep obsidian background (#0A0D16) with subtle purple/cyan radial glow
    img = Image.new("RGBA", (size, size), (10, 13, 22, 255))
    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow)

    # Top-left electric violet aura, bottom-right cyan aura
    for r in range(420, 40, -14):
        alpha = int(18 * (1 - r / 440) ** 1.6)
        gdraw.ellipse((310 - r, 330 - r, 310 + r, 330 + r), fill=(139, 92, 246, alpha))
    for r in range(420, 40, -14):
        alpha = int(16 * (1 - r / 440) ** 1.6)
        gdraw.ellipse((714 - r, 694 - r, 714 + r, 694 + r), fill=(6, 182, 212, alpha))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=42))
    img = Image.alpha_composite(img, glow)

    # 2. High-res overlay (2x supersampling) for razor-sharp vinyl/wave geometry
    ss = 2
    s = size * ss
    layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    cx, cy = s // 2, s // 2

    # Outer subtle vinyl/ring halo (fits comfortably inside Telegram circular crop)
    ring_r = int(s * 0.37)
    draw.ellipse(
        (cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r),
        outline=(148, 163, 184, 46),
        width=6 * ss,
    )
    inner_r = int(s * 0.31)
    draw.ellipse(
        (cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r),
        outline=(99, 102, 241, 36),
        width=3 * ss,
    )

    # Glowing soundwave bars (7 symmetric rounded capsules with violet -> magenta -> cyan gradient)
    bar_heights = [0.16, 0.30, 0.44, 0.56, 0.42, 0.28, 0.15]
    n_bars = len(bar_heights)
    bar_w = int(s * 0.046)
    gap = int(s * 0.036)
    total_w = n_bars * bar_w + (n_bars - 1) * gap
    start_x = cx - total_w // 2

    # Create bloom & crisp specular highlight layers (true alpha compositing, no gray artifacts)
    bloom = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    bdraw = ImageDraw.Draw(bloom)
    spec = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(spec)

    def _lerp_color(t_val: float) -> tuple[int, int, int]:
        # Electric Violet (#8B5CF6) -> Vibrant Pink-Purple (#D946EF) -> Cyan (#22D3EE)
        if t_val < 0.5:
            k = t_val * 2.0
            c1, c2 = (139, 92, 246), (217, 70, 239)
        else:
            k = (t_val - 0.5) * 2.0
            c1, c2 = (217, 70, 239), (34, 211, 238)
        return (
            int(c1[0] + (c2[0] - c1[0]) * k),
            int(c1[1] + (c2[1] - c1[1]) * k),
            int(c1[2] + (c2[2] - c1[2]) * k),
        )

    for i, frac in enumerate(bar_heights):
        t_val = i / max(1, n_bars - 1)
        col = _lerp_color(t_val)
        x0 = start_x + i * (bar_w + gap)
        x1 = x0 + bar_w
        h = int(s * frac * 0.80)
        dy = int(math.sin(t_val * math.pi * 2.0) * s * 0.014)
        y0 = cy - h // 2 + dy
        y1 = cy + h // 2 + dy
        radius = bar_w // 2

        bdraw.rounded_rectangle((x0 - 12, y0 - 12, x1 + 12, y1 + 12), radius=radius + 12, fill=(*col, 145))
        draw.rounded_rectangle((x0, y0, x1, y1), radius=radius, fill=(*col, 255))
        # Soft luminous core down the center of each capsule
        inset = max(8, bar_w // 4)
        sdraw.rounded_rectangle(
            (x0 + inset, y0 + inset, x1 - inset, y1 - inset),
            radius=max(6, radius - inset),
            fill=(255, 255, 255, 65),
        )

    bloom_small = bloom.resize((size, size), Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(radius=30))
    sharp_small = layer.resize((size, size), Image.Resampling.LANCZOS)
    spec_small = spec.resize((size, size), Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(radius=6))

    img = Image.alpha_composite(img, bloom_small)
    img = Image.alpha_composite(img, sharp_small)
    img = Image.alpha_composite(img, spec_small)
    img.convert("RGB").save(out_path, format="PNG", optimize=True)
    log.info("Generated bot avatar: %s", out_path)
    return out_path


async def apply_bot_branding(bot: Bot) -> list[str]:
    """Apply localized RU & EN name, description, short description, and commands via Bot API."""
    report: list[str] = []
    # 1. Name (default + ru + en)
    for lang_key, lang_param in [("default", None), ("ru", "ru"), ("en", "en")]:
        try:
            await bot.set_my_name(name=BRAND_NAME[lang_key], language_code=lang_param)
            report.append(f"name[{lang_key}]=ok")
        except Exception as e:
            report.append(f"name[{lang_key}]=skip({e.__class__.__name__})")

        try:
            await bot.set_my_short_description(short_description=BRAND_SHORT_DESC[lang_key], language_code=lang_param)
            report.append(f"short[{lang_key}]=ok")
        except Exception as e:
            report.append(f"short[{lang_key}]=err({e.__class__.__name__})")

        try:
            await bot.set_my_description(description=BRAND_DESCRIPTION[lang_key], language_code=lang_param)
            report.append(f"desc[{lang_key}]=ok")
        except Exception as e:
            report.append(f"desc[{lang_key}]=err({e.__class__.__name__})")

    # 2. Commands (default=en, ru, en)
    for lang_key, lang_param in [("en", None), ("ru", "ru"), ("en", "en")]:
        cmds = [BotCommand(command=c, description=d) for c, d in BRAND_COMMANDS[lang_key]]
        try:
            await bot.set_my_commands(commands=cmds, language_code=lang_param)
            report.append(f"cmds[{lang_param or 'default'}]=ok")
        except Exception as e:
            report.append(f"cmds[{lang_param or 'default'}]=err({e.__class__.__name__})")

    log.info("Bot branding applied: %s", ", ".join(report))
    return report
