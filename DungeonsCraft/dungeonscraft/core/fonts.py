"""
fonts.py
--------
One place that loads the game's custom pixel font
(font/x12y16pxMaruMonica.ttf) so every screen - HUD, inventory, menus,
trading, debug overlay - looks the same.

The font is drawn on a 16-pixel grid, so it is sharpest at 16, 32, 48 ...
(24, 40 ... are acceptable).  Odd sizes like 13 or 19 come out blurry or with
clipped glyphs, so every size is snapped to a multiple of 8 (minimum 16).

    pixel_font(24)    -> exact pixel size (snapped)
    legacy_font(22)   -> drop-in for the old pygame.font.Font(None, 22);
                         pygame's built-in font is ~0.7x shorter than a TTF of
                         the same nominal size, so the size is scaled down
                         before snapping to keep the old layouts looking right.

If the .ttf is missing the game falls back to pygame's default font instead of
crashing.
"""
from __future__ import annotations

from pathlib import Path
from dungeonscraft.paths import ASSETS_DIR

import pygame

FONT_PATH = ASSETS_DIR / "font" / "x12y16pxMaruMonica.ttf"

MIN_SIZE = 16
_LEGACY_SCALE = 0.72
_cache: dict[int, pygame.font.Font] = {}


def snap_size(px: float) -> int:
    """Nearest multiple of 8, never below MIN_SIZE."""
    return max(MIN_SIZE, int(round(px / 8.0)) * 8)


def pixel_font(px: float) -> pygame.font.Font:
    if not pygame.font.get_init():
        pygame.font.init()
    size = snap_size(px)
    f = _cache.get(size)
    if f is None:
        try:
            f = pygame.font.Font(str(FONT_PATH), size)
        except (FileNotFoundError, OSError, pygame.error):
            f = pygame.font.Font(None, int(size / _LEGACY_SCALE))
        _cache[size] = f
    return f


def legacy_font(default_font_size: float) -> pygame.font.Font:
    """Replacement for pygame.font.Font(None, size)."""
    return pixel_font(default_font_size * _LEGACY_SCALE)
