"""
structure_art.py -- sprites for the decor that dungeon structures use
---------------------------------------------------------------------
Two small objects the spritesheet has no art for, drawn in code (16x16, then
scaled with nearest-neighbour like every other tile) so no sheet edit is needed:

    "Bk"                      bookshelf   -- SOLID   (stronghold library)
    "Cw0" "Cw1" "Cw2" "Cw3"   cobweb in the top-left / top-right / bottom-left /
                              bottom-right corner of its tile -- NOT solid
                              (mineshaft corners and dead ends)

The worldgen picks the cobweb variant that matches the corner it sits in
(see structures.py).  If anything goes wrong here the caller falls back to
existing sprites, so a drawing bug can never stop the game from starting.
"""
from __future__ import annotations

import pygame

BOOK_COLOURS = [
    (150, 44, 44), (60, 92, 152), (62, 122, 72), (196, 152, 62),
    (122, 72, 142), (170, 96, 52), (88, 88, 96),
]
FRAME = (112, 74, 40)
FRAME_DARK = (72, 46, 24)
FRAME_LIGHT = (148, 104, 60)
BACK = (38, 26, 16)
WEB = (232, 232, 238, 215)


def _bookshelf(px: int) -> pygame.Surface:
    s = pygame.Surface((16, 16), pygame.SRCALPHA)
    s.fill(FRAME_DARK)
    pygame.draw.rect(s, FRAME, pygame.Rect(0, 0, 16, 16), 1)
    pygame.draw.rect(s, BACK, pygame.Rect(1, 1, 14, 14))
    # two shelves of books (rows y=2..6 and y=9..13), plank between and below
    for top in (2, 9):
        x = 1
        i = top * 3
        while x < 15:
            bw = 2 if (i % 3) else 1
            bh = 5 - (i % 2)                       # slightly uneven spines
            col = BOOK_COLOURS[i % len(BOOK_COLOURS)]
            pygame.draw.rect(s, col, pygame.Rect(x, top + (5 - bh), bw, bh))
            x += bw
            i += 1
        pygame.draw.rect(s, FRAME_LIGHT, pygame.Rect(1, top + 5, 14, 1))
    pygame.draw.rect(s, FRAME_LIGHT, pygame.Rect(0, 0, 16, 1))
    return pygame.transform.scale(s, (px, px))


def _cobweb(px: int, corner: int) -> pygame.Surface:
    """corner: 0 = top-left, 1 = top-right, 2 = bottom-left, 3 = bottom-right."""
    s = pygame.Surface((16, 16), pygame.SRCALPHA)
    # drawn for the top-left corner, flipped afterwards for the others
    for tx, ty in ((15, 0), (13, 5), (9, 9), (5, 13), (0, 15)):
        pygame.draw.line(s, WEB, (0, 0), (tx, ty), 1)
    for r in (5, 9, 13):                           # the concentric strands
        pygame.draw.line(s, WEB, (r, 0), (int(r * 0.78), int(r * 0.45)), 1)
        pygame.draw.line(s, WEB, (int(r * 0.78), int(r * 0.45)), (int(r * 0.45), int(r * 0.78)), 1)
        pygame.draw.line(s, WEB, (int(r * 0.45), int(r * 0.78)), (0, r), 1)
    if corner in (1, 3):
        s = pygame.transform.flip(s, True, False)
    if corner in (2, 3):
        s = pygame.transform.flip(s, False, True)
    return pygame.transform.scale(s, (px, px))


def build_structure_images(tile_px: int) -> dict:
    """{symbol: Surface} for the objects above, scaled to `tile_px`."""
    imgs = {"Bk": _bookshelf(tile_px)}
    for c in range(4):
        imgs[f"Cw{c}"] = _cobweb(tile_px, c)
    return imgs
