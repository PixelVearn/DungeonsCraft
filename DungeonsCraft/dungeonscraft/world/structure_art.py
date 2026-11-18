"""
structure_art.py -- sprites for the decor that dungeon structures use
---------------------------------------------------------------------
The bookshelf now uses the artist's own sprite from Tiles1:

    (12,12)  the empty wooden shelf frame
    (13,12)  ten 2x4-pixel book spines (5 per row), layered into the frame

A shelf holds at most six books; `bookshelf_image` composites a deterministic
selection of spines into the dark interior strip (x=2..13, y=8..10).  The result
is cached per (seed, count, slot mask) by ObjectRegistry.

Cobwebs ("Cw0".."Cw3") still have no sheet art, so they are drawn in code: one
corner of its tile each, NOT solid.  The worldgen picks the variant that matches
the corner it sits in (see structures.py).

If anything goes wrong here the caller falls back to existing sprites, so a
drawing bug can never stop the game from starting.
"""
from __future__ import annotations

import random

import pygame

BOOKSHELF_CELL = (12, 12)
BOOK_SPINES_CELL = (13, 12)

# Book spines inside (13,12): five 2px-wide columns per row, two rows.
_SPINE_X = (2, 5, 8, 11, 14)
_SPINE_Y = (0, 5)
_SPINE_W = 2
_SPINE_H = 3                 # top three rows fit the shelf's 3px interior strip
# Six slots, 2px each, fill the 12px interior strip (x=2..13) at y=8..10.
_SLOT_X = (2, 4, 6, 8, 10, 12)
_SHELF_Y = 8
MAX_BOOKS = len(_SLOT_X)

WEB = (232, 232, 238, 215)


def _cell_native(sheet: pygame.Surface | None, col: int, row: int) -> pygame.Surface:
    """One native 16x16 sheet cell, or a blank tile when the sheet is missing."""
    surf = pygame.Surface((16, 16), pygame.SRCALPHA)
    if sheet is not None:
        surf.blit(sheet, (0, 0), pygame.Rect(col * 16, row * 16, 16, 16))
    return surf


def _spine_sprites(sheet: pygame.Surface | None) -> list[pygame.Surface]:
    """The ten native 2x3 spine crops, row-major."""
    out: list[pygame.Surface] = []
    for sy in _SPINE_Y:
        for sx in _SPINE_X:
            spine = pygame.Surface((_SPINE_W, _SPINE_H), pygame.SRCALPHA)
            if sheet is not None:
                spine.blit(sheet, (0, 0), pygame.Rect(
                    BOOK_SPINES_CELL[0] * 16 + sx,
                    BOOK_SPINES_CELL[1] * 16 + sy,
                    _SPINE_W, _SPINE_H))
            out.append(spine)
    return out


def bookshelf_image(sheet: pygame.Surface | None, px: int,
                    seed: int = 0, count: int = 0, mask: int | None = None) -> pygame.Surface:
    """The shelf frame with deterministic book spines in it.

    `mask` says WHICH of the six slots hold a book (bit i set = slot i, 0 = leftmost), so a
    lone book put in the middle slot is drawn in the middle.  Without a mask the first `count`
    (0..6) slots are filled left to right, as before.  Each slot always gets the same spine for a
    given seed, so a book does not change colour when its neighbours come and go.
    """
    frame = _cell_native(sheet, *BOOKSHELF_CELL)
    if mask is None:
        mask = (1 << max(0, min(MAX_BOOKS, int(count)))) - 1
    mask = int(mask) & ((1 << MAX_BOOKS) - 1)
    if mask and sheet is not None:
        spines = _spine_sprites(sheet)
        rnd = random.Random(int(seed) & 0x7FFFFFFF)
        picks = [rnd.randrange(len(spines)) for _ in range(MAX_BOOKS)]      # one fixed spine per slot
        for i in range(MAX_BOOKS):
            if (mask >> i) & 1:
                frame.blit(spines[picks[i]], (_SLOT_X[i], _SHELF_Y))
    return pygame.transform.scale(frame, (px, px))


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


def build_structure_images(tile_px: int, sheet: pygame.Surface | None = None) -> dict:
    """{symbol: Surface} for the objects above, scaled to `tile_px`."""
    imgs = {"Bk": bookshelf_image(sheet, tile_px)}
    for c in range(4):
        imgs[f"Cw{c}"] = _cobweb(tile_px, c)
    return imgs