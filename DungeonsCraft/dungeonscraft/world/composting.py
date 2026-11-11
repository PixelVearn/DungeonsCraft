"""
composting.py
-------------
Minecraft's composter and bone meal, as plain rules (no pygame, so they are easy to test).

THE COMPOSTER
  * Its fill level is kept IN THE OBJECT SYMBOL, the same way wheat keeps its growth stage:
        "Co"  = empty        "Co1".."Co6" = filling        "Co7" = READY (full of compost)
    So every level has its own sprite, and the level is saved and loaded with the object
    like any other -- no separate state to persist.
  * Right-click it with a compostable item: the item is ALWAYS used up, but only has a CHANCE
    to raise the level (seeds and saplings 30%, wheat and apples 65%, bread 85% -- Minecraft's
    own numbers). Seven successes fill it.
  * Right-click a READY composter (any item, or an empty hand): out comes 1 bone meal and it is
    empty again. Breaking a ready composter spills the bone meal too.
  * The farmer's job block is a composter at ANY fill level (see nomads.is_jobsite).

BONE MEAL  (1 bone crafts into 3; a composter gives 1)
  * On a young wheat plant: it jumps 1-2 growth stages. Never wasted on ripe wheat.
  * On a sapling: a 45% chance it becomes a tree at once. Used up either way.

The fill-level art is painted onto the composter sprite (Tiles1 cell c17,r11): compost rises
bottom-up inside the barrel's opening, and a ready composter shows dark finished compost with
white bone-meal specks.
"""
from __future__ import annotations

COMPOSTER_MAX = 7                       # fill level at which it is ready
COMPOSTER_SYMBOLS = ("Co",) + tuple(f"Co{n}" for n in range(1, COMPOSTER_MAX + 1))
_LEVEL_OF = {sym: lvl for lvl, sym in enumerate(COMPOSTER_SYMBOLS)}

# chance that ONE item raises the level (Minecraft's composting chances). Only items this game has.
COMPOST_CHANCE: dict[str, float] = {
    "wheat_seeds": 0.30,
    "sapling":     0.30,
    "wheat":       0.65,
    "apple":       0.65,
    "bread":       0.85,
}

BONEMEAL_WHEAT_STEPS = (1, 2)           # growth stages one bone meal adds to wheat (min, max)
BONEMEAL_SAPLING_CHANCE = 0.45          # chance one bone meal turns a sapling into a tree


def is_composter(symbol) -> bool:
    return symbol in _LEVEL_OF


def composter_level(symbol) -> int | None:
    """0..COMPOSTER_MAX for a composter symbol, None for anything else."""
    return _LEVEL_OF.get(symbol)


def composter_symbol(level: int) -> str:
    return COMPOSTER_SYMBOLS[max(0, min(COMPOSTER_MAX, int(level)))]


def compost_chance(item) -> float | None:
    """Chance `item` raises the level, or None if it can't be composted."""
    return COMPOST_CHANCE.get(item)


def try_compost(level: int, item: str, roll: float) -> tuple[int, bool]:
    """Put `item` into a composter at `level` (`roll` is a random number in [0, 1)).
    Returns (new level, item_used_up). Not compostable, or already ready: (level, False)."""
    chance = COMPOST_CHANCE.get(item)
    if chance is None or level >= COMPOSTER_MAX:
        return level, False
    return (level + 1 if roll < chance else level), True


def bonemeal_wheat_stage(stage: int, steps: int, n_stages: int = 4) -> int:
    """The wheat growth stage index after bone meal added `steps` stages (capped at ripe)."""
    return min(n_stages - 1, stage + steps)


# ── the fill-level art ───────────────────────────────────────────────────────
# The opening of the barrel on the 16x16 composter cell, measured from the real sprite:
# row -> (first x, last x). That is 38 pixels for compost to fill.
INTERIOR = {5: (5, 10), 6: (4, 11), 7: (4, 11), 8: (4, 11), 9: (4, 11)}
_COMPOST = [(138, 118, 60), (118, 134, 56), (156, 134, 70), (96, 116, 48)]   # olive humus + green bits
_READY = [(92, 62, 34), (110, 78, 42), (128, 92, 50)]                        # rich finished compost
_SPECK = (236, 230, 206)                                                     # bone-meal white
_SPECKS = ((5, 6), (8, 7), (10, 8), (6, 9), (9, 5))


def _fill_order() -> list[tuple[int, int]]:
    order = []
    for y in sorted(INTERIOR, reverse=True):                 # bottom row first: compost rises
        x0, x1 = INTERIOR[y]
        row = [(x, y) for x in range(x0, x1 + 1)]
        row.sort(key=lambda p: (p[0] * 5 + p[1] * 3) % 7)    # a fixed, ragged order within a row
        order += row
    return order


_ORDER = _fill_order()


def overlay_pixels(level: int) -> list[tuple[int, int, tuple[int, int, int]]]:
    """(x, y, rgb) pixels to paint on the 16x16 composter cell for a fill level (empty: none)."""
    if level <= 0:
        return []
    ready = level >= COMPOSTER_MAX
    n = len(_ORDER) if ready else round(len(_ORDER) * level / COMPOSTER_MAX)
    out = []
    for i, (x, y) in enumerate(_ORDER[:n]):
        h = (x * 7 + y * 13 + i) % 11
        if ready:
            col = _READY[h % 3]
        else:
            col = _COMPOST[h % 4] if h % 4 != 3 or h > 6 else _COMPOST[3]
        out.append((x, y, col))
    if ready:
        out += [(x, y, _SPECK) for (x, y) in _SPECKS]
    return out


def build_composter_images(sheet, tile_px: int) -> dict:
    """{"Co1": surface, ... "Co7": surface}: the composter sprite with each fill level painted
    on, built at the sheet's native 16x16 and then scaled like every other object sprite."""
    import pygame
    images = {}
    for level in range(1, COMPOSTER_MAX + 1):
        if sheet is None:                                    # same magenta placeholder as from_tiles1
            surf = pygame.Surface((tile_px, tile_px), pygame.SRCALPHA)
            surf.fill((255, 0, 255, 255))
        else:
            raw = pygame.Surface((16, 16), pygame.SRCALPHA)
            raw.blit(sheet, (0, 0), pygame.Rect(17 * 16, 11 * 16, 16, 16))
            for x, y, rgb in overlay_pixels(level):
                raw.set_at((x, y), (*rgb, 255))
            surf = pygame.transform.scale(raw, (tile_px, tile_px))
        images[composter_symbol(level)] = surf
    return images
