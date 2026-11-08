"""
wheat_look.py -- how fully grown wheat LOOKS (no gameplay in here)
------------------------------------------------------------------
Two things, both purely visual:

  * AUTOTILING   ripe wheat ("Wh3") has one 16x16 sprite.  Neighbouring ripe
                 tiles now join up into one field: a side that touches another
                 ripe tile is closed (the notches along the top are filled in),
                 a side that faces open ground gets a slightly ragged / rounded
                 edge, like a bundle.  16 variants (N/E/S/W mask), built once
                 per display scale and looked up as "Wh3#<mask>".

  * BODY COVER   anything standing in ripe wheat (player, monsters, elves,
                 sheep ...) has its lower body hidden behind the stalks, the
                 same idea as swim.draw_swimmer's waterline, no new frames.
                 It is an overlay drawn AFTER the entities: the wheat tiles
                 under the feet are blitted again, clipped to the lower part of
                 the body, so the ragged top of the field is the "waterline".

Nothing here changes collision, speed or growth.
"""
from __future__ import annotations

import pygame

RIPE = "Wh3"
_CELL = 16                       # art size of a Tiles1 cell
_COL, _ROW = 3, 3                # ripe wheat cell in Tiles1

N, E, S, W = 1, 2, 4, 8          # connection mask bits

COVER_FRAC = 0.55                # how much of a tile height (above the feet) the stalks hide


def variant_symbol(mask: int) -> str:
    return f"{RIPE}#{mask}"


def connection_mask(objects: dict, tx: int, ty: int) -> int:
    """Which of the 4 neighbours are ripe wheat too."""
    m = 0
    if objects.get((tx, ty - 1)) == RIPE: m |= N
    if objects.get((tx + 1, ty)) == RIPE: m |= E
    if objects.get((tx, ty + 1)) == RIPE: m |= S
    if objects.get((tx - 1, ty)) == RIPE: m |= W
    return m


# ── variants ──────────────────────────────────────────────────────────────

def _carve(img: pygame.Surface, pts) -> None:
    for x, y in pts:
        if 0 <= x < _CELL and 0 <= y < _CELL:
            img.set_at((x, y), (0, 0, 0, 0))


def _make_variant(raw: pygame.Surface, mask: int) -> pygame.Surface:
    img = raw.copy()
    n, e, s, w = bool(mask & N), bool(mask & E), bool(mask & S), bool(mask & W)

    # closed top: fill the notches of the ragged top edge from the row below
    if n:
        for x in range(_CELL):
            for y in (1, 0):
                if img.get_at((x, y)).a == 0:
                    img.set_at((x, y), raw.get_at((x, 2)))

    # open sides: a few missing pixels so the field has a soft, uneven edge
    if not w: _carve(img, [(0, 5), (0, 10)])
    if not e: _carve(img, [(15, 6), (15, 11)])
    if not s: _carve(img, [(5, 15), (10, 15)])

    # open corners (both sides facing open ground): round them off
    if not n and not w: _carve(img, [(0, 2), (1, 2)])
    if not n and not e: _carve(img, [(15, 2), (14, 2)])
    if not s and not w: _carve(img, [(0, 15), (0, 14), (1, 15)])
    if not s and not e: _carve(img, [(15, 15), (15, 14), (14, 15)])
    return img


def build_ripe_variants(tiles1: pygame.Surface | None, tile_px: int) -> dict:
    """{"Wh3#0".."Wh3#15": Surface} scaled to tile_px (empty if the sheet is missing)."""
    if tiles1 is None:
        return {}
    raw = pygame.Surface((_CELL, _CELL), pygame.SRCALPHA)
    raw.blit(tiles1, (0, 0), pygame.Rect(_COL * _CELL, _ROW * _CELL, _CELL, _CELL))
    out = {}
    for mask in range(16):
        img = _make_variant(raw, mask)
        if tile_px != _CELL:
            img = pygame.transform.scale(img, (tile_px, tile_px))
        out[variant_symbol(mask)] = img
    return out


# ── body cover ────────────────────────────────────────────────────────────

def draw_cover(screen: pygame.Surface, entities, world, object_registry,
               cam_x: int, cam_y: int, ts: int) -> None:
    """Re-blit the ripe wheat tiles under each entity's feet, clipped to the lower part of
    the body, so the entity looks like it stands IN the crop.  Call after the entities are
    drawn (and before lighting / particles)."""
    objects = getattr(world, "objects", None)
    if not objects or object_registry is None:
        return
    sw, sh = screen.get_size()
    band = max(1, int(ts * COVER_FRAC))
    old = screen.get_clip()
    for ent in entities:
        rect = getattr(ent, "rect", None)
        if rect is None or getattr(ent, "swimming", False):
            continue
        if rect.right - cam_x < -ts or rect.left - cam_x > sw + ts \
                or rect.bottom - cam_y < -ts or rect.top - cam_y > sh + ts:
            continue
        feet_ty = (rect.bottom - 1) // ts
        for tx in range(rect.left // ts, (rect.right - 1) // ts + 1):
            if objects.get((tx, feet_ty)) != RIPE:
                continue
            img = object_registry.image_for(variant_symbol(connection_mask(objects, tx, feet_ty)))
            if img is None:
                img = object_registry.image_for(RIPE)
            if img is None:
                continue
            tile_x, tile_y = tx * ts - cam_x, feet_ty * ts - cam_y
            line = max(tile_y, rect.bottom - cam_y - band)       # top of the hidden part
            clip = pygame.Rect(tile_x, line, ts, tile_y + ts - line).clip(old)
            if clip.w <= 0 or clip.h <= 0:
                continue
            screen.set_clip(clip)
            screen.blit(img, (tile_x, tile_y))
    screen.set_clip(old)
