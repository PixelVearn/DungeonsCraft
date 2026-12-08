"""
wall_autotile.py — fuse touching walls into one solid mass
-----------------------------------------------------------
Every wall sprite in DungeonsCraft_Tiles1.png is drawn as a *single block*
with a light "highlight" frame on its edges (so a lone wall is easy to see).
That frame is great for a lone block, but when two walls touch, the light
line between them makes the wall look like a grid of separate boxes.

This module builds, on demand, a variant of a wall sprite in which the light
frame is replaced by the wall's NORMAL body colours on every side that has a
neighbouring wall of the same material.  Sides that face open floor keep the
original light frame, so the silhouette of the wall is still clearly marked.

    lone block        two blocks side by side      L-shaped group
    ┌──┐              ┌─────┐                      ┌──┐
    │  │              │     │                      │  └─┐   (light frame only
    └──┘              └─────┘                      └────┘    on the OUTSIDE)

Inner (concave) corners — where two neighbours exist but the tile diagonal
between them is open floor — keep a tiny piece of the original highlight so
the corner still reads as a corner instead of a notch.

Everything is generated from the real artwork at runtime (nothing is
hand-painted) and cached, so at most a few dozen 16x16 surfaces are ever
built per wall type.

Public API
~~~~~~~~~~
    auto = WallAutotiler(sheet, tile_px)          # sheet = Tiles1 spritesheet
    surf = auto.variant("rock", mask)             # -> pygame.Surface (tile_px)
    mat  = WallAutotiler.material_of("gold")      # -> "rock"

`mask` is the OR of the neighbour bits below (N/E/S/W = a wall of the same
material is touching that side, NE/SE/SW/NW = same for the diagonals).
"""

from __future__ import annotations

from pathlib import Path

import pygame

_CELL = 16

# ---------------------------------------------------------------------------
# Neighbour bits
# ---------------------------------------------------------------------------
N, E, S, W = 1, 2, 4, 8
NE, SE, SW, NW = 16, 32, 64, 128

# (side bit, dx, dy) — used by WorldMap to build the mask
SIDE_OFFSETS = ((N, 0, -1), (E, 1, 0), (S, 0, 1), (W, -1, 0))
DIAG_OFFSETS = ((NE, 1, -1), (SE, 1, 1), (SW, -1, 1), (NW, -1, -1))

# Corner -> (side A, side B, diagonal bit)
_CORNERS = (
    ("NE", N, E, NE),
    ("SE", S, E, SE),
    ("SW", S, W, SW),
    ("NW", N, W, NW),
)

# How far each frame band reaches into the 16x16 sprite.
_TOP_Y = 1        # rows 0..1   belong to the TOP    band
_BOT_Y = 12       # rows 12..15 belong to the BOTTOM band
_LEFT_X = 1       # cols 0..1   belong to the LEFT   band
_RIGHT_X = 14     # cols 14..15 belong to the RIGHT  band

# Size of the little highlight kept at an inner corner (in source pixels).
_CORNER_W = 2
_CORNER_TOP_H = 2          # rows kept at a top corner
_CORNER_BOT_H = 4          # rows kept at a bottom corner (the "lip" is 4 tall)


def _rgb(c):
    return (c[0], c[1], c[2])


# ---------------------------------------------------------------------------
# Per-sprite recipes
# ---------------------------------------------------------------------------
# cell        : (col,row) of the sprite in the 16px sheet
# material    : walls only fuse with walls of the SAME material
# light       : the highlight colours that make up the frame
# fill        : [(colour, weight)] — what replaces a removed highlight pixel.
#               Picked per-pixel by a fixed hash so the result is stable and
#               looks like the surrounding texture rather than a flat fill.
# bottom_rows : {row: spec} — rows of the bottom "lip" that are replaced
#               wholesale when the tile below is a wall.  spec is either
#               "fill"          -> body fill
#               "shade"         -> `shade` colour (keeps mortar lines going)
#               a colour tuple  -> that exact colour
# shade       : colour used for the "shade" spec
# edge_ref_row: a row whose left/right-most pixels are the plain light frame.
#               Where a bottom-lip row is replaced but the tile's LEFT/RIGHT
#               side is open floor, the frame is continued from this row so
#               the outline doesn't get little notches at the seam ends.
_ROCK_LIGHT = {(155, 158, 158), (147, 150, 150)}
_ROCK_FILL = [((106, 115, 115), 3), ((102, 110, 110), 1)]
_ROCK_BOTTOM = {14: "fill", 15: "fill"}     # (unused while "seam" is on)
_ROCK_EDGE_REF = 11

# Rock seams: instead of painting the joint between two stacked walls with
# flat noise, COPY a slice of the real cracked rock body and lay it across the
# joint (see WallAutotiler._seam_patch).  Source slices are 6 rows tall; the
# first 4 rows land on the bottom of the upper tile (rows 12..15) and the last
# 2 rows on the top of the lower tile (rows 0..1), so cracks run through the
# seam and the two tiles read as one piece of stone.
_SEAM_SLICE_STARTS = (2, 3, 5, 6)   # body rows that contain cracks
_SEAM_VARIANTS = 16                 # 4 slices x mirror x 2 horizontal shifts
_SEAM_BOT_ROWS = (12, 13, 14, 15)
_SEAM_TOP_ROWS = (0, 1)

_RECIPES: dict[str, dict] = {
    "rock": dict(cell=(7, 6), material="rock", light=_ROCK_LIGHT,
                 fill=_ROCK_FILL, bottom_rows=_ROCK_BOTTOM,
                 edge_ref_row=_ROCK_EDGE_REF, seam=True),
    # Ores are rock with ore pixels on top — same frame, same fuse rules,
    # and they fuse with plain rock walls around them.
    "gold": dict(cell=(6, 6), material="rock", light=_ROCK_LIGHT,
                 fill=_ROCK_FILL, bottom_rows=_ROCK_BOTTOM,
                 edge_ref_row=_ROCK_EDGE_REF, seam=True),
    "iron": dict(cell=(6, 7), material="rock", light=_ROCK_LIGHT,
                 fill=_ROCK_FILL, bottom_rows=_ROCK_BOTTOM,
                 edge_ref_row=_ROCK_EDGE_REF, seam=True),
    "coal": dict(cell=(7, 7), material="rock", light=_ROCK_LIGHT,
                 fill=_ROCK_FILL, bottom_rows=_ROCK_BOTTOM,
                 edge_ref_row=_ROCK_EDGE_REF, seam=True),

    # Smooth stone (furnace-smelted rock): flat, crack-free body inside the
    # same stippled light frame the rock wall uses.  Fusing is just "frame ->
    # body colour"; rows 14/15 are the dark bottom lip, replaced when another
    # smooth block sits below.  Nothing to seam, so no crack slices needed.
    "smooth": dict(cell=(8, 5), material="smooth", light=_ROCK_LIGHT,
                   fill=[((109, 118, 118), 1)],
                   bottom_rows={14: "fill", 15: "fill"},
                   edge_ref_row=12,
                   # The frame is exactly 1px wide here (row 0, row 13, col 0,
                   # col 15), unlike rock whose bands are 2px.  Narrow bands
                   # stop corner pixels being treated as part of two frames,
                   # which left a 1px light tick at every tile seam.
                   bands=(0, 13, 0, 15),
                   # Concave (inner) corners: the frame of the two neighbouring
                   # walls meets diagonally at the open tile's corner, so only
                   # the exact junction pixels are light - no stubs.
                   #   corner -> [((dst_x, dst_y), (src_x, src_y)), ...]
                   # Top corners need one pixel.  Bottom corners also carry the
                   # frame column down through the 2px lip (rows 14-15), the
                   # same way an open side edge does.
                   corner_px={
                       "NW": [((0, 0), (0, 0))],
                       "NE": [((15, 0), (15, 0))],
                       "SW": [((0, 13), (0, 13)), ((0, 14), (0, 11)), ((0, 15), (0, 12))],
                       "SE": [((15, 13), (15, 13)), ((15, 14), (15, 11)), ((15, 15), (15, 12))],
                   }),

    # Obsidian (placed block "Wo" and the "Q" tile water leaves on lava): same layout as
    # smooth stone - a 1px stippled frame (row 0, row 13, col 0, col 15) around a body, with a
    # 2px dark lip (rows 14-15).  Fusing turns the purple frame into body colours.
    "obsidian": dict(cell=(7, 5), material="obsidian",
                     light={(74, 40, 118), (132, 92, 186), (37, 20, 59)},
                     fill=[((44, 22, 72), 5), ((41, 21, 66), 2), ((38, 20, 61), 1)],
                     bottom_rows={14: "fill", 15: "fill"},
                     edge_ref_row=12,
                     bands=(0, 13, 0, 15),
                     corner_px={
                         "NW": [((0, 0), (0, 0))],
                         "NE": [((15, 0), (15, 0))],
                         "SW": [((0, 13), (0, 13)), ((0, 14), (0, 11)), ((0, 15), (0, 12))],
                         "SE": [((15, 13), (15, 13)), ((15, 14), (15, 11)), ((15, 15), (15, 12))],
                     }),

    # Stone bricks: light frame is only ~12 levels brighter than the brick
    # body, so just blend it to body.  With a wall below, rows
    # 13-14 finish the bottom bricks; row 15 is the mortar between tiles.
    "stone": dict(cell=(8, 6), material="stone",
                  light={(156, 156, 156), (155, 158, 158)},
                  fill=[((144, 142, 140), 1)],
                  bottom_rows={13: "brick", 14: "brick"},
                  edge_ref_row=12),

    # Wood planks: light frame -> plank colour.  The 2 dark rows at the
    # bottom become "one more plank + one plank seam" so stacked planks keep
    # a regular rhythm (plank, seam, plank, seam ...).
    "wood": dict(cell=(8, 7), material="wood",
                 light={(201, 137, 95)},
                 fill=[((181, 122, 80), 3), ((189, 128, 86), 1)],
                 bottom_rows={13: "fill", 14: "fill", 15: (166, 106, 63)},
                 edge_ref_row=11),
}

# Netherfall's own walls.  Each one has the geometry of an overworld wall in Nether colours, so it has no
# recipe of its own: its variants are that wall's variants recoloured (see WallAutotiler._recolour).
#   sprite id   -> (overworld wall it is built like, (col, row) of its art on the Netherfall sheet)
_NETHER_TWINS = {
    "crimson":    ("wood",  (8, 7)),     # "Wn" crimson wall (crimson planks)
    "netherrock": ("rock",  (7, 6)),     # "Wk" the red rock outcrops
    "fortress":   ("stone", (8, 6)),     # "Wf" nether-brick fortress wall
}
for _tid, (_tmpl, _cell) in _NETHER_TWINS.items():
    _RECIPES[_tid] = dict(_RECIPES[_tmpl], material=_tid if _tid == "crimson" else _RECIPES[_tmpl]["material"])

# Smooth nether rock: smooth stone's geometry; its art is a PNG of its own.
_RECIPES["nethersmooth"] = dict(_RECIPES["smooth"])
_NETHERSMOOTH_PNG = Path(__file__).resolve().parents[2] / "assets/tiles/netherfall/items/smooth_nether_rock.png"


def _colour_map(ref: pygame.Surface, new: pygame.Surface) -> dict:
    """{colour on `ref`: colour at the same pixel on `new`} for every opaque pixel, or {} when the
    two sprites are identical.  The Netherfall sheet is made by re-mapping each tile's colours onto a
    new ramp (tools/make_netherfall_assets.py), so this recovers that mapping exactly."""
    out: dict = {}
    differs = False
    for y in range(_CELL):
        for x in range(_CELL):
            a = ref.get_at((x, y))
            if a[3] == 0:
                continue
            b = new.get_at((x, y))
            ka, kb = (a[0], a[1], a[2]), (b[0], b[1], b[2])
            out.setdefault(ka, kb)
            if ka != kb:
                differs = True
    return out if differs else {}


def _hash(x: int, y: int) -> int:
    """Small deterministic integer hash (no RNG state to worry about)."""
    h = (x * 73856093) ^ (y * 19349663) ^ 0x9E3779B1
    h ^= h >> 13
    h = (h * 0x5BD1E995) & 0xFFFFFFFF
    h ^= h >> 15
    return h


def _pick(fill: list, x: int, y: int):
    total = sum(w for _, w in fill)
    r = _hash(x, y) % total
    for colour, w in fill:
        if r < w:
            return colour
        r -= w
    return fill[-1][0]


class WallAutotiler:
    """Builds and caches fused wall variants from the Tiles1 sheet."""

    # sprite id -> material ("rock" / "stone" / "wood")
    @staticmethod
    def material_of(sprite_id: str) -> str:
        return _RECIPES[sprite_id]["material"]

    @staticmethod
    def known(sprite_id: str) -> bool:
        return sprite_id in _RECIPES

    def __init__(self, sheet: pygame.Surface | None, tile_px: int,
                 reference: "WallAutotiler | None" = None,
                 crimson_sheet: pygame.Surface | None = None):
        """`reference`: an autotiler built from the NORMAL sheet, given when `sheet` is a recoloured
        copy of it (Netherfall).  The recipes above hard-code the normal sheet's colours, so for every
        wall that was recoloured the variant is built from the normal art and then recoloured with the
        exact colour mapping between the two sheets -- the Nether walls then fuse like any other wall.
        `crimson_sheet`: a sheet holding the crimson wall at (8,7) (the Netherfall sheet), so the
        "crimson" wall works in both dimensions."""
        self.tile_px = tile_px
        self._base: dict[str, pygame.Surface] = {}     # untouched 16x16 sprites
        self._cache: dict[tuple, pygame.Surface] = {}
        # sprite id -> (autotiler that builds the normal-art variant, its sprite id, colour map)
        self._recoloured: dict[str, tuple] = {}
        self._recolour_cache: dict[tuple, pygame.Surface] = {}
        self._nearest: dict[tuple, tuple] = {}
        if sheet is None:
            return
        for sid, rec in _RECIPES.items():
            if sid in _NETHER_TWINS or sid == "nethersmooth":
                continue
            col, row = rec["cell"]
            raw = pygame.Surface((_CELL, _CELL), pygame.SRCALPHA)
            raw.blit(sheet, (0, 0), pygame.Rect(col * _CELL, row * _CELL, _CELL, _CELL))
            self._base[sid] = raw
        if reference is not None and reference._base:
            for sid in list(self._base):
                cmap = _colour_map(reference._base[sid], self._base[sid])
                if cmap:
                    self._recoloured[sid] = (reference, sid, cmap)
        src = reference if (reference is not None and reference._base) else self
        raw = pygame.image.load(str(_NETHERSMOOTH_PNG))
        self._base["nethersmooth"] = raw
        self._recoloured["nethersmooth"] = (src, "smooth", _colour_map(src._base["smooth"], raw))
        if crimson_sheet is not None:               # (the Netherfall sheet: art of the Nether-only walls)
            src = reference if (reference is not None and reference._base) else self
            for tid, (tmpl, (col, row)) in _NETHER_TWINS.items():
                raw = pygame.Surface((_CELL, _CELL), pygame.SRCALPHA)
                raw.blit(crimson_sheet, (0, 0), pygame.Rect(col * _CELL, row * _CELL, _CELL, _CELL))
                self._base[tid] = raw
                # the NORMAL art of the template wall is what gets fused; the colours come from the Nether art
                cmap = _colour_map(src._base[tmpl], raw)
                if cmap:
                    self._recoloured[tid] = (src, tmpl, cmap)

    @property
    def ready(self) -> bool:
        return bool(self._base)

    # ------------------------------------------------------------------
    @staticmethod
    def normalise(mask: int) -> int:
        """A diagonal only matters when BOTH touching sides are fused, so drop
        the others.  Collapses 256 raw masks to 47 distinct looks."""
        out = mask & (N | E | S | W)
        for _, a, b, diag in _CORNERS:
            if (mask & a) and (mask & b) and (mask & diag):
                out |= diag
        return out

    def variant(self, sprite_id: str, mask: int, pos=None) -> pygame.Surface:
        """`pos` = (tx, ty) of the tile.  Only used by recipes with a crack
        seam: it picks WHICH rock slice is copied across each joint, so the
        joints don't repeat every tile.  The joint between (tx,ty) and
        (tx,ty+1) gets the same slice on both tiles so the cracks line up."""
        if sprite_id in _NETHER_TWINS and sprite_id not in self._base:
            sprite_id = _NETHER_TWINS[sprite_id][0]  # no Netherfall art available: the plain overworld wall
        rc = self._recoloured.get(sprite_id)
        if rc is not None:
            src, src_sid, cmap = rc
            return self._recolour(sprite_id, src.variant(src_sid, mask, pos), cmap)
        mask = self.normalise(mask)
        top_v = bot_v = 0
        if pos is not None and _RECIPES[sprite_id].get("seam"):
            tx, ty = pos
            if mask & N:
                top_v = _hash(tx, ty - 1) % _SEAM_VARIANTS
            if mask & S:
                bot_v = _hash(tx, ty) % _SEAM_VARIANTS
        key = (sprite_id, mask, top_v, bot_v)
        surf = self._cache.get(key)
        if surf is None:
            surf = self._build(sprite_id, mask, top_v, bot_v)
            self._cache[key] = surf
        return surf

    # ------------------------------------------------------------------
    def _recolour(self, sprite_id: str, surf: pygame.Surface, cmap: dict) -> pygame.Surface:
        """`surf` (built from the normal art, cached by its own autotiler) with every colour
        translated through `cmap`.  Colours the fusing adds that are not on the sprite itself
        (e.g. a shade line) take the translation of the closest colour that is."""
        key = (sprite_id, id(surf))
        out = self._recolour_cache.get(key)
        if out is not None:
            return out
        out = surf.copy()
        w, h = out.get_size()
        keys = list(cmap)
        for y in range(h):
            for x in range(w):
                r, g, b, a = out.get_at((x, y))
                if a == 0:
                    continue
                c = (r, g, b)
                m = cmap.get(c)
                if m is None:
                    m = self._nearest.get((sprite_id, c))
                    if m is None:
                        k = min(keys, key=lambda q: (q[0] - r) ** 2 + (q[1] - g) ** 2 + (q[2] - b) ** 2)
                        m = self._nearest[(sprite_id, c)] = cmap[k]
                out.set_at((x, y), (m[0], m[1], m[2], a))
        self._recolour_cache[key] = out
        self._recolour_surfs = getattr(self, "_recolour_surfs", [])
        self._recolour_surfs.append(surf)          # keep id(surf) unique: the source cache owns it anyway
        return out

    def _build(self, sprite_id: str, mask: int,
               top_v: int = 0, bot_v: int = 0) -> pygame.Surface:
        base = self._base[sprite_id]
        if (mask & (N | E | S | W)) == 0:
            # Nothing touching: the original block, unchanged.
            return self._scaled(base)

        rec = _RECIPES[sprite_id]
        light = rec["light"]
        fill = rec["fill"]
        bottom_rows = rec.get("bottom_rows", {})
        shade = rec.get("shade")
        fused = mask

        out = base.copy()
        top_y, bot_y, left_x, right_x = rec.get(
            "bands", (_TOP_Y, _BOT_Y, _LEFT_X, _RIGHT_X))

        def sides_of(x: int, y: int) -> int:
            s = 0
            if y <= top_y:    s |= N
            if y >= bot_y:    s |= S
            if x <= left_x:   s |= W
            if x >= right_x:  s |= E
            return s

        for y in range(_CELL):
            for x in range(_CELL):
                sides = sides_of(x, y)
                if not sides:
                    continue
                # A pixel that touches two bands (a corner) only blends away
                # when BOTH of those sides are fused — otherwise the open
                # side's frame keeps running right up to the corner.
                if (sides & fused) != sides:
                    continue

                r, g, b, a = base.get_at((x, y))
                if a == 0:
                    continue

                if (r, g, b) in light:
                    out.set_at((x, y), (*_pick(fill, x, y), a))

        if sprite_id == "wood" and (fused & (E | W)):
            self._wood_seam(out, base, fused)

        if sprite_id == "stone" and (fused & (E | W)):
            self._stone_bond(out, base, fused)

        # Whole rows of the bottom lip (shading / bevel lines).  These only
        # change when the tile BELOW is a wall.  In the two outermost columns
        # the left/right side matters too: if that side is open floor, the
        # light frame is continued down through the row instead of leaving a
        # dark notch, so the outline stays unbroken.
        if rec.get("seam"):
            self._apply_seams(out, base, rec, fused, top_v, bot_v)
            bottom_rows = {}

        if fused & S:
            ref_row = rec.get("edge_ref_row")
            for row, spec in bottom_rows.items():
                for x in range(_CELL):
                    a = base.get_at((x, row))[3]
                    if a == 0:
                        continue

                    side = 0
                    if x <= _LEFT_X:  side = W
                    if x >= _RIGHT_X: side = E
                    if side and not (fused & side) and ref_row is not None:
                        ref = base.get_at((x, ref_row))
                        if _rgb(ref) in light:
                            out.set_at((x, row), (ref[0], ref[1], ref[2], a))
                            continue
                        # (not a plain frame pixel — fall through to the
                        #  normal body colour for this row)

                    if spec == "fill":
                        col = _pick(fill, x, row)
                    elif spec == "shade":
                        # carry vertical mortar (very dark pixels) down from
                        # the row above, otherwise use the brick-shade colour
                        above = out.get_at((x, row - 1))
                        lum = (above[0] + above[1] + above[2]) // 3
                        col = _rgb(above) if lum < 60 else shade
                    elif spec == "brick":
                        # finish the brick: vertical mortar carries down,
                        # the rest copies the middle course (rows 8 and 9)
                        above = out.get_at((x, row - 1))
                        if sum(above[:3]) < 180:
                            col = _rgb(above)
                        else:
                            sx = min(max(x, 2), 13)
                            if sum(base.get_at((sx, row - 5))[:3]) < 180:
                                sx -= 1
                            col = _rgb(base.get_at((sx, row - 5)))
                    else:
                        col = spec
                    out.set_at((x, row), (*col, a))

            if sprite_id == "stone":    # keep the side outline unbroken
                for x, side in ((0, W), (15, E)):
                    if not fused & side:
                        out.set_at((x, 15), base.get_at((x, 12)))

        # Inner corners: both neighbours present but the diagonal is open
        # floor -> bring back a little of the original highlight so the
        # concave corner doesn't become a bare notch.
        for name, sa, sb, diag in _CORNERS:
            if (fused & sa) and (fused & sb) and not (fused & diag):
                spec = rec.get("corner_px")
                if spec is not None:
                    for (dx, dy), (sx, sy) in spec[name]:
                        px = base.get_at((sx, sy))
                        if px[3]:
                            out.set_at((dx, dy), px)
                else:
                    self._restore_corner(out, base, name, light)

        return self._scaled(out)

    def _seam_patch(self, v: int, light) -> list:
        """A 16x6 block of colours copied from the real rock body.

        Source is the PLAIN rock sprite (never an ore tile, so no ore pixels
        get smeared into joints).  `v` picks the slice (which cracks), a
        mirror flip and a horizontal shift.  Light frame pixels in the slice
        are swapped for body colours so no highlight line ends up inside the
        stone."""
        src = self._base["rock"]
        start = _SEAM_SLICE_STARTS[v % 4]
        flip = (v >> 2) & 1
        shift = 8 if (v >> 3) & 1 else 0
        fill = _RECIPES["rock"]["fill"]
        rows = []
        for r in range(6):
            line = []
            for x in range(_CELL):
                sx = (x + shift) % _CELL
                if flip:
                    sx = _CELL - 1 - sx
                px = src.get_at((sx, start + r))
                if _rgb(px) in light:
                    col = _pick(fill, sx, start + r)
                else:
                    col = _rgb(px)
                line.append(col)
            rows.append(line)
        return rows

    def _apply_seams(self, out, base, rec, fused, top_v, bot_v):
        light = rec["light"]
        ref_row = rec.get("edge_ref_row")
        # Colours of the plain rock art.  Anything else on the sprite is an
        # ORE pixel (rows 1 and 12 hold some) and must never be painted over.
        rock_pal = set(_ROCK_LIGHT) | {(106, 115, 115), (102, 110, 110),
                                       (86, 93, 93), (94, 100, 100)}

        def open_edge(x):
            if x <= _LEFT_X and not (fused & W):
                return True
            if x >= _RIGHT_X and not (fused & E):
                return True
            return False

        if fused & S:
            patch = self._seam_patch(bot_v, light)
            for i, row in enumerate(_SEAM_BOT_ROWS):
                for x in range(_CELL):
                    a = base.get_at((x, row))[3]
                    if a == 0 or _rgb(base.get_at((x, row))) not in rock_pal:
                        continue
                    if open_edge(x):
                        # side faces open floor: keep the outline unbroken
                        if row >= 14 and ref_row is not None:
                            ref = base.get_at((x, ref_row))
                            if _rgb(ref) in light:
                                out.set_at((x, row), (ref[0], ref[1], ref[2], a))
                                continue
                        else:
                            continue      # rows 12/13: original frame stays
                    out.set_at((x, row), (*patch[i][x], a))

        if fused & N:
            patch = self._seam_patch(top_v, light)
            for i, row in enumerate(_SEAM_TOP_ROWS):
                for x in range(_CELL):
                    a = base.get_at((x, row))[3]
                    if a == 0 or open_edge(x):
                        continue
                    if _rgb(base.get_at((x, row))) not in rock_pal:
                        continue
                    out.set_at((x, row), (*patch[4 + i][x], a))

    @staticmethod
    def _wood_seam(out: pygame.Surface, base: pygame.Surface, fused: int):
        """Planks that touch left/right: the outermost column holds light
        plank-edge pixels and light grain dashes.  Replace them with the
        plank's own texture (taken from the column just inside), and make the
        two plank-seam lines (rows 5 and 10) run through in the seam colour."""
        body = (181, 122, 80)
        seam = (166, 106, 63)
        keep = {(181, 122, 80), (154, 103, 68), (128, 128, 128), seam}   # A, C, nails, seam
        for edge_x, src_x, bit in ((0, 2, W), (15, 13, E)):
            if not (fused & bit):
                continue
            for y in range(1, 13):
                a = base.get_at((edge_x, y))[3]
                if y in (5, 10):
                    col = seam
                else:
                    c = _rgb(base.get_at((src_x, y)))
                    col = c if c in keep and c != (128, 128, 128) else body
                out.set_at((edge_x, y), (*col, a))

    @staticmethod
    def _stone_bond(out: pygame.Surface, base: pygame.Surface, fused: int):
        """Make side-by-side stone bricks read as one brick wall, using only
        pixels from the original brick art.

        Each tile has 3 brick courses (rows 1-4, 6-9, 11-12), with one
        vertical mortar joint per course (x=6, x=11, x=3).  Across a tile
        boundary that leaves ~15px bricks, so extra joints are added by
        copying a whole existing joint (mortar + the brick ends on both
        sides of it) from the same course:
            course 1: joint copied onto the seam itself
            course 2: copy of the x=11 joint placed at x=3
            course 3: copy of the x=3  joint placed at x=11
        The light bevel / shade columns at fused edges are replaced by
        real brick-body columns (x=8,9) of the same course.
        """
        COURSE_A, COURSE_B, COURSE_C = range(1, 5), range(6, 10), range(11, 13)

        def paste(dst_xs, src_xs, rows):
            for y in rows:
                for dx, sx in zip(dst_xs, src_xs):
                    out.set_at((dx, y), base.get_at((sx, y)))

        # The two horizontal mortar lines (rows 5 and 10) have a light frame
        # pixel at each end.  When fused that pixel must become MORTAR again,
        # not brick colour, or a light dot shows up inside the dark line.
        for y in (5, 10):
            if fused & W: out.set_at((0, y), base.get_at((1, y)))
            if fused & E: out.set_at((15, y), base.get_at((14, y)))

        # filler for the fused edge columns (no joint there)
        for rows in (COURSE_B, COURSE_C):
            if fused & W: paste((0, 1), (8, 9), rows)
            if fused & E: paste((14, 15), (8, 9), rows)

        # The top row of the bottom course (row 11) is a flat light strip in
        # the original art, which looks "erased" next to the textured bricks
        # above once tiles are joined.  Give it the speckled texture of the
        # matching row of the middle course (row 7), skipping mortar pixels
        # and any frame column that is still an open edge.
        for x in range(_CELL):
            if x <= 1 and not (fused & W):
                continue
            if x >= 14 and not (fused & E):
                continue
            src = base.get_at((x, 7))
            if _rgb(src) in _RECIPES["stone"]["light"]:   # frame pixel -> brick body
                src = pygame.Color(*_RECIPES["stone"]["fill"][0][0], src[3])
            if (src[0] + src[1] + src[2]) // 3 >= 60:
                out.set_at((x, 11), src)

        # Joints are STAGGERED course to course (running bond) so they never
        # stack into "+" crosses.  Bricks stay ~7px long across the seam:
        #     course 1: joints at x=6, 14      (original joint + a copy)
        #     course 2: joints at x=2, 10
        #     course 3: joints at x=4, 12
        if fused & W: paste((0, 1), (7, 8), COURSE_A)
        if fused & E: paste((13, 14, 15), (5, 6, 7), COURSE_A)
        for jx in (2, 10):
            paste((jx - 1, jx, jx + 1), (10, 11, 12), COURSE_B)
        for jx in (4, 12):
            paste((jx - 1, jx, jx + 1), (2, 3, 4), COURSE_C)

    @staticmethod
    def _restore_corner(out: pygame.Surface, base: pygame.Surface, corner: str,
                        light):
        top = corner in ("NE", "NW")
        left = corner in ("NW", "SW")
        xs = range(0, _CORNER_W) if left else range(_CELL - _CORNER_W, _CELL)
        h = _CORNER_TOP_H if top else _CORNER_BOT_H
        ys = range(0, h) if top else range(_CELL - h, _CELL)
        for y in ys:
            for x in xs:
                px = base.get_at((x, y))
                # Only bring back the LIGHT highlight — never the dark
                # bottom-lip shading, which looked like a stray dark corner.
                if _rgb(px) in light:
                    out.set_at((x, y), px)

    def _scaled(self, surf: pygame.Surface) -> pygame.Surface:
        if self.tile_px == _CELL:
            return surf
        return pygame.transform.scale(surf, (self.tile_px, self.tile_px))