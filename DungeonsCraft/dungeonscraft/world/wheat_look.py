"""
wheat_look.py -- how fully grown wheat LOOKS (no gameplay in here)
------------------------------------------------------------------
Two things, both purely visual:

  * AUTOTILING   ripe wheat ("Wh4") and the 3rd growth stage ("Wh3") each have one
                 16x16 sprite.  Neighbouring wheat of EITHER stage joins up into one
                 field.  Where a ripe tile touches a 3rd-stage tile, the ripe side gets
                 a dithered green->gold transition instead of a hard edge.  Ripe: a side that touches another
                 ripe tile is closed (the notches along the top are filled in),
                 a side that faces open ground gets a slightly ragged / rounded
                 edge, like a bundle.  16 variants (N/E/S/W mask), built once
                 per display scale and looked up as "Wh4#<mask>" / "Wh3#<mask>".

  * BODY COVER   anything standing in 3rd-stage or ripe wheat (player, monsters, elves,
                 sheep ...) has its lower body hidden behind the stalks, the
                 same idea as swim.draw_swimmer's waterline, no new frames.
                 It is an overlay drawn AFTER the entities: the wheat tiles
                 under the feet are blitted again, clipped to the lower part of
                 the body, so the ragged top of the field is the "waterline".

Nothing here changes collision, speed or growth.
"""
from __future__ import annotations

import pygame

RIPE = "Wh4"
GROWING = "Wh3"                  # 3rd stage: autotiles too (see _make_growing_variant)
_CELL = 16                       # art size of a Tiles1 cell
_COL, _ROW = 4, 3                # ripe (4th stage) wheat cell in Tiles1
_GROW_COL, _GROW_ROW = 3, 3      # 3rd-stage wheat cell in Tiles1

N, E, S, W = 1, 2, 4, 8          # side bits: that neighbour is ripe wheat too
C_NE, C_SE, C_SW, C_NW = 16, 32, 64, 128   # INNER-corner bits: both sides joined, diagonal missing

COVER_FRAC = 0.55                # how much of a tile height (above the feet) ripe stalks hide
COVER_ART_PX_GROWING = 6         # 3rd stage hides this many ART pixels (a tile is 16), so it is a
                                 # whole number of screen pixels at every zoom: 12 / 18 / 24 px on
                                 # 32 / 48 / 64 px tiles.  Keep it a small even number.
COVER_FRAC_GROWING = COVER_ART_PX_GROWING / 16.0   # = 0.375 of a tile (ripe: COVER_FRAC)


FIELD = (GROWING, RIPE)          # the stages that autotile together


def variant_symbol(mask: int, sym: str = RIPE, mix: int = 0) -> str:
    """Image key.  `mix` (ripe tiles only) = side bits whose neighbour is a 3rd-stage tile."""
    return f"{sym}#{mask}" + (f"m{mix}" if mix else "")


def mix_mask(objects: dict, tx: int, ty: int) -> int:
    """Side bits (N/E/S/W) whose neighbour is a 3rd-stage tile (used for the ripe transition)."""
    g = lambda dx, dy: objects.get((tx + dx, ty + dy)) == GROWING
    return (N if g(0, -1) else 0) | (E if g(1, 0) else 0) | (S if g(0, 1) else 0) | (W if g(-1, 0) else 0)


def variant_for(objects: dict, tx: int, ty: int):
    """Image key for the wheat tile at (tx, ty), or None if it is not a joining stage."""
    sym = objects.get((tx, ty))
    if sym not in FIELD:
        return None
    return variant_symbol(connection_mask(objects, tx, ty), sym,
                          mix_mask(objects, tx, ty) if sym == RIPE else 0)


def connection_mask(objects: dict, tx: int, ty: int) -> int:
    """Side bits (N/E/S/W neighbour is a 3rd-stage OR ripe wheat tile) plus an inner-corner bit for every corner whose
    two sides are both joined but whose diagonal neighbour is NOT ripe (a concave corner of
    the field: a hole or the inside of an L).  47 distinct values, like a blob autotile."""
    def ripe(dx, dy):
        return objects.get((tx + dx, ty + dy)) in FIELD
    n, e, s_, w = ripe(0, -1), ripe(1, 0), ripe(0, 1), ripe(-1, 0)
    m = (N if n else 0) | (E if e else 0) | (S if s_ else 0) | (W if w else 0)
    if n and e and not ripe(1, -1):  m |= C_NE
    if s_ and e and not ripe(1, 1):  m |= C_SE
    if s_ and w and not ripe(-1, 1): m |= C_SW
    if n and w and not ripe(-1, -1): m |= C_NW
    return m


def _all_masks() -> list:
    """Every mask connection_mask() can actually return."""
    out = set()
    for sides in range(16):
        n, e, s_, w = bool(sides & N), bool(sides & E), bool(sides & S), bool(sides & W)
        corners = [(C_NE, n and e), (C_SE, s_ and e), (C_SW, s_ and w), (C_NW, n and w)]
        possible = [bit for bit, ok in corners if ok]
        for k in range(1 << len(possible)):
            m = sides
            for i, bit in enumerate(possible):
                if k >> i & 1:
                    m |= bit
            out.add(m)
    return sorted(out)


# ── variants ──────────────────────────────────────────────────────────────

_OUTLINE_TOP = (174, 115, 29, 255)       # the sprite's own darker edge colours
_OUTLINE_BOTTOM = (139, 82, 58, 255)


def _carve(img: pygame.Surface, pts) -> None:
    for x, y in pts:
        if 0 <= x < _CELL and 0 <= y < _CELL:
            img.set_at((x, y), (0, 0, 0, 0))


def _copy_row(img: pygame.Surface, src: pygame.Surface, dst_y: int, src_y: int) -> None:
    for x in range(_CELL):
        img.set_at((x, dst_y), src.get_at((x, src_y)))


def _copy_col(img: pygame.Surface, dst_x: int, src_x: int) -> None:
    for y in range(_CELL):
        img.set_at((dst_x, y), img.get_at((src_x, y)))


def _make_variant(raw: pygame.Surface, mask: int) -> pygame.Surface:
    """The ripe sprite is a golden block with a dark outline on the sides, a tufted top and
    a band of brown stalk bases at the bottom.  Every side that touches another ripe tile
    loses its 'edge' look so the tiles melt into one field:
      N joined -> the tufted top becomes plain golden body
      S joined -> the stalk-base band becomes plain golden body (only the field's front
                  row shows the stalk bases)
      W / E joined -> the dark outline column is replaced by body colour
    Open sides keep the outline; open corners are rounded."""
    img = raw.copy()
    n, e, s, w = bool(mask & N), bool(mask & E), bool(mask & S), bool(mask & W)

    # Joined sides are filled with the mirrored body texture (not a plain copy of the next
    # row / column), so neither a stripe nor a doubled line shows up at the seam.
    if n:
        for dst, src in ((0, 7), (1, 6), (2, 5)):
            _copy_row(img, raw, dst, src)
    if s:
        for dst, src in ((12, 11), (13, 10), (14, 9), (15, 8)):
            _copy_row(img, raw, dst, src)
    if w:
        _copy_col(img, 0, 2)
    if e:
        _copy_col(img, 15, 13)

    # inner corners (a hole / the inside of an L): the outline of one edge has to turn into
    # the outline of the other.  Without this the golden fill runs straight into the corner
    # and the two outlines meet with a gap.  A small L-shaped elbow closes it.
    for bit, cx, cy, dx, dy, col in ((C_NW, 0, 0, 1, 1, _OUTLINE_TOP), (C_NE, 15, 0, -1, 1, _OUTLINE_TOP),
                                     (C_SW, 0, 15, 1, -1, _OUTLINE_BOTTOM), (C_SE, 15, 15, -1, -1, _OUTLINE_BOTTOM)):
        if mask & bit:
            for px, py in ((cx, cy), (cx + dx, cy), (cx, cy + dy)):
                img.set_at((px, py), col)

    # open corners (both sides facing open ground): round them off
    if not n and not w: _carve(img, [(0, 2), (1, 2)])
    if not n and not e: _carve(img, [(15, 2), (14, 2)])
    if not s and not w: _carve(img, [(0, 15), (0, 14), (1, 15)])
    if not s and not e: _carve(img, [(15, 15), (15, 14), (14, 15)])
    return img


# The 3rd-stage sprite has short vertical dashes of a darker green in its body.  Repeated over a
# whole field they read as dark holes, so inside the body they are swapped for lighter greens that
# are already in the sprite (alternating by pixel parity so the area keeps a little texture).
_DASH_DARK = (114, 150, 73)
_DASH_LIGHT = ((171, 196, 54), (163, 184, 61))


def _lighten_body(img: pygame.Surface, mask: int) -> None:
    """Replace the dark dashes by lighter greens.  Kept as they are: the dark base band at an OPEN bottom (rows 12-15),
    the ragged tuft at an OPEN top (rows 0-5) and the outer column of an OPEN left / right side,
    because those give the edge of a patch its shading."""
    n, e, s, w = bool(mask & N), bool(mask & E), bool(mask & S), bool(mask & W)
    for y in range(_CELL):
        if (y < 6 and not n) or (y >= 12 and not s):
            continue                      # open top tuft / open dark base band stay as drawn
        for x in range(_CELL):
            if (x == 0 and not w) or (x == _CELL - 1 and not e):
                continue
            c = img.get_at((x, y))
            if c.a and (c.r, c.g, c.b) == _DASH_DARK:
                r, g, b = _DASH_LIGHT[(x + y) % 2]
                img.set_at((x, y), (r, g, b, c.a))


def _make_growing_variant(raw: pygame.Surface, mask: int) -> pygame.Surface:
    """The 3rd-stage sprite has a ragged tufted top (rows 3-5), a full-width body and a darker
    base band (rows 12-15), with no outline on the sides.  Every side that touches another
    wheat tile is filled with body texture so the tiles melt into one patch:
      N joined -> the ragged top rows become body
      S joined -> the dark base band becomes body (only the patch's front row shows the base)
      W / E joined -> the outermost column is replaced by the column two in (no edge seam)
    The body rows are repeated in order (6..11, 6..11, ...), not mirrored, so the vertical
    grass blades of the sprite keep running straight through the joins instead of turning
    into symmetric ovals.  Open bottom corners are rounded off."""
    img = raw.copy()
    n, e, s, w = bool(mask & N), bool(mask & E), bool(mask & S), bool(mask & W)
    if n:
        for k in range(6):                       # rows 0..5  <- body rows 6..11
            _copy_row(img, raw, k, 6 + k)
    if s:
        for k in range(4):                       # rows 12..15 <- body rows 6..9
            _copy_row(img, raw, 12 + k, 6 + k)
    if w:
        _copy_col(img, 0, 2)
    if e:
        _copy_col(img, 15, 13)
    _lighten_body(img, mask)
    if not s and not w: _carve(img, [(0, 15), (0, 14), (1, 15)])
    if not s and not e: _carve(img, [(15, 15), (15, 14), (14, 15)])
    return img


def build_growing_variants(tiles1: pygame.Surface | None, tile_px: int) -> dict:
    """{"Wh3#<mask>": Surface} for every reachable mask scaled to tile_px (empty if the sheet is missing)."""
    if tiles1 is None:
        return {}
    raw = pygame.Surface((_CELL, _CELL), pygame.SRCALPHA)
    raw.blit(tiles1, (0, 0), pygame.Rect(_GROW_COL * _CELL, _GROW_ROW * _CELL, _CELL, _CELL))
    out = {}
    for mask in _all_masks():
        img = _make_growing_variant(raw, mask)
        if tile_px != _CELL:
            img = pygame.transform.scale(img, (tile_px, tile_px))
        out[variant_symbol(mask, GROWING)] = img
    return out


def _dither_edge(img: pygame.Surface, green: pygame.Surface, mix: int) -> None:
    """Soften the side(s) of a ripe tile that touch a 3rd-stage tile: the outermost 3 pixel
    lines take the 3rd-stage colours at 100% / 50% / 25% (ordered dither), so gold fades into
    green instead of meeting it with a hard line."""
    def level(k: int, x: int, y: int) -> bool:
        if k == 0:
            return True
        if k == 1:
            return (x + y) % 2 == 0
        return x % 2 == 0 and y % 2 == 0
    for k in range(3):
        for i in range(_CELL):
            spots = []
            if mix & N: spots.append((i, k))
            if mix & S: spots.append((i, _CELL - 1 - k))
            if mix & W: spots.append((k, i))
            if mix & E: spots.append((_CELL - 1 - k, i))
            for x, y in spots:
                if level(k, x, y):
                    img.set_at((x, y), green.get_at((x, y)))


def _subsets(bits: int):
    """Every subset of the set bits in `bits` (including 0 and `bits`)."""
    sub = bits
    while True:
        yield sub
        if sub == 0:
            return
        sub = (sub - 1) & bits


def build_ripe_variants(tiles1: pygame.Surface | None, tile_px: int) -> dict:
    """{"Wh4#<mask>" / "Wh4#<mask>m<mix>": Surface} for every reachable mask (and, for every side
    that is joined, the case where that neighbour is a 3rd-stage tile) scaled to tile_px
    (empty if the sheet is missing)."""
    if tiles1 is None:
        return {}
    raw = pygame.Surface((_CELL, _CELL), pygame.SRCALPHA)
    raw.blit(tiles1, (0, 0), pygame.Rect(_COL * _CELL, _ROW * _CELL, _CELL, _CELL))
    raw3 = pygame.Surface((_CELL, _CELL), pygame.SRCALPHA)
    raw3.blit(tiles1, (0, 0), pygame.Rect(_GROW_COL * _CELL, _GROW_ROW * _CELL, _CELL, _CELL))
    green = _make_growing_variant(raw3, N | E | S | W)      # fully joined 3rd-stage body (opaque)
    out = {}
    for mask in _all_masks():
        base = _make_variant(raw, mask)
        for mix in _subsets(mask & (N | E | S | W)):
            img = base.copy()
            if mix:
                _dither_edge(img, green, mix)
            if tile_px != _CELL:
                img = pygame.transform.scale(img, (tile_px, tile_px))
            out[variant_symbol(mask, RIPE, mix)] = img
    return out


# ── body cover ────────────────────────────────────────────────────────────

def _smoothstep(lo: float, hi: float, v: float) -> float:
    t = max(0.0, min(1.0, (v - lo) / (hi - lo)))
    return t * t * (3.0 - 2.0 * t)


def field_depth(objects: dict, px: float, py: float, ts: int) -> float:
    """0..1 'how deep inside a wheat field (3rd stage or ripe) is this point': bilinear blend of
    the 4 nearest tiles (wheat = 1).  It is 0.5 exactly on the edge of the field, 1 in the middle of a tile
    whose neighbours are ripe too, and it changes SMOOTHLY while walking, so the cover below
    grows / shrinks instead of popping when the feet cross a tile boundary."""
    u, v = px / ts - 0.5, py / ts - 0.5
    ix, iy = int(u // 1), int(v // 1)
    fx, fy = u - ix, v - iy
    def at(x, y):
        return 1.0 if objects.get((x, y)) in FIELD else 0.0
    top = at(ix, iy) * (1 - fx) + at(ix + 1, iy) * fx
    bot = at(ix, iy + 1) * (1 - fx) + at(ix + 1, iy + 1) * fx
    return top * (1 - fy) + bot * fy


def feet_depth(objects: dict, feet_x: float, feet_y: float, ts: int) -> float:
    """field_depth() sampled just above the feet (the cover and the shadow share this)."""
    return field_depth(objects, feet_x, feet_y - ts * 0.1, ts)


def shadow_factor(objects: dict, feet_x: float, feet_y: float, ts: int) -> float:
    """1 on open ground, 0 deep inside 3rd-stage / ripe wheat: the ground is hidden under the stalks, so
    an entity casts no shadow there.  Fades with the same smooth depth as the cover."""
    if not objects:
        return 1.0
    return 1.0 - _smoothstep(0.5, 0.85, feet_depth(objects, feet_x, feet_y, ts))


def draw_cover(screen: pygame.Surface, entities, world, object_registry,
               cam_x: int, cam_y: int, ts: int) -> None:
    """Hide the lower body of anything standing in 3rd-stage / ripe wheat by re-blitting the wheat
    tiles over it.  How much is hidden follows field_depth() at the feet (0 on the field's edge,
    COVER_FRAC of a tile in the middle), so entering / leaving / crossing tiles is smooth.  Each
    tile hides its own share: a ripe tile COVER_FRAC, a 3rd-stage tile only COVER_FRAC_GROWING.
    The top of the hidden part is ragged (stalk tips), not a straight line.
    Call after the entities are drawn (and before lighting / particles)."""
    objects = getattr(world, "objects", None)
    if not objects or object_registry is None:
        return
    sw, sh = screen.get_size()
    u = max(1, ts // 16)                                    # one art pixel
    full = ts * COVER_FRAC
    old = screen.get_clip()
    for ent in entities:
        rect = getattr(ent, "rect", None)
        if rect is None or getattr(ent, "swimming", False):
            continue
        if rect.right - cam_x < -ts or rect.left - cam_x > sw + ts \
                or rect.bottom - cam_y < -ts or rect.top - cam_y > sh + ts:
            continue
        d = feet_depth(objects, rect.centerx, rect.bottom, ts)
        k = _smoothstep(0.5, 1.0, d)                        # 0 at the field's edge .. 1 inside
        h = int(full * k)
        h_grow = int(round(COVER_ART_PX_GROWING * k)) * u   # 3rd stage: whole art pixels only
        if h < u:
            continue
        feet = rect.bottom
        x0, x1 = rect.centerx - int(ts * 0.6), rect.centerx + int(ts * 0.6)
        for ty in range((feet - h - 2 * u) // ts, (feet - 1) // ts + 1):
            for tx in range(x0 // ts, (x1 - 1) // ts + 1):
                sym = objects.get((tx, ty))
                if sym not in FIELD:
                    continue
                # this tile's own cover height (3rd-stage wheat covers less than ripe)
                ht = h if sym == RIPE else h_grow
                if ht < u:
                    continue
                img = object_registry.image_for(variant_for(objects, tx, ty))
                if img is None:
                    img = object_registry.image_for(sym)
                if img is None:
                    continue
                tile_x, tile_y = tx * ts - cam_x, ty * ts - cam_y
                cx0 = max(tile_x, x0 - cam_x)
                cx1 = min(tile_x + ts, x1 - cam_x)
                top = feet - cam_y - ht                        # nominal top of the hidden part
                # body of the cover (below the ragged tips)
                _blit_clipped(screen, img, (tile_x, tile_y), old,
                              pygame.Rect(cx0, top + 2 * u, cx1 - cx0, ht - 2 * u), tile_y, ts)
                # ragged tips: 1-art-pixel columns of different heights
                for ax in range(cx0 // u, (cx1 + u - 1) // u):
                    wx = ax + cam_x // u
                    tip = (0, 1, 2, 1, 0, 2, 1)[wx % 7]         # 0..2 art px above the body line
                    _blit_clipped(screen, img, (tile_x, tile_y), old,
                                  pygame.Rect(ax * u, top + (2 - tip) * u, u, tip * u + 0), tile_y, ts)
    screen.set_clip(old)


def _blit_clipped(screen, img, pos, old_clip, rect, tile_y, ts) -> None:
    """Blit img at pos, only inside rect (and only inside its own tile rows)."""
    top = max(rect.top, tile_y)
    bot = min(rect.bottom, tile_y + ts)
    if bot <= top or rect.w <= 0:
        return
    clip = pygame.Rect(rect.left, top, rect.w, bot - top).clip(old_clip)
    if clip.w <= 0 or clip.h <= 0:
        return
    screen.set_clip(clip)
    screen.blit(img, pos)