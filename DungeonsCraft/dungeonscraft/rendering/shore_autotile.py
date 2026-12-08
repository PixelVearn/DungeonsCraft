"""
shore_autotile.py — shores for water AND holes, on every kind of ground
-----------------------------------------------------------------------
Water is no longer a flat blue square sitting on the ground: it is a *hole
filled with water*.  A dug hole ("H") is the same thing without the water.
Both are "liquid" cells, and the ground around them gets a 4px shore band on
every side that touches land:

        grass | dirt | road | sand | wood floor | stone floor
                       ↓ (any of them can border a liquid cell)
              ┌──────────────┐
              │▓▓▓▓▓▓▓▓▓▓▓▓▓▓│  <- band of the NORTH neighbour's ground
              │▓            ▓│
              │▓  water/hole ▓│  <- W / E bands, each in the ground type of
              │▓            ▓│     the neighbour on that side
              │▓▓▓▓▓▓▓▓▓▓▓▓▓▓│
              └──────────────┘

The art comes from the two hand-drawn grass shore tiles in
DungeonsCraft_Tiles1.png:

    left&right grass shores  = c16,r5     up&down grass shores = c17,r5

Those are only drawn for GRASS.  For the other grounds the same pixels are
recoloured (see _recolor) from the ground tile's own colours, so a dirt shore
is the same shape as a grass shore, just brown.

What gets built per liquid cell (all from the 8 neighbours):
  * a band on each side whose neighbour is land           (N, E, S, W)
  * where two bands meet (an INNER corner of the liquid), a 45° mitre so each
    band keeps its own ground type
  * where only the DIAGONAL neighbour is land (an OUTER corner of the land),
    a small 4x4 nub that joins the bands of the two neighbouring cells

Everything is composed once per distinct neighbourhood and cached.

The pixel logic is plain Python (no pygame) so it can be unit-tested; only
ShoreAutotiler (bottom of the file) touches pygame.
"""

from __future__ import annotations

try:                                   # pygame is only needed by ShoreAutotiler
    import pygame
except ImportError:                    # pragma: no cover - tests without pygame
    pygame = None

_CELL = 16
_BAND = 4           # width of a shore band in source pixels

# ---------------------------------------------------------------------------
# Spritesheet coordinates (col, row) in DungeonsCraft_Tiles1.png
# ---------------------------------------------------------------------------
SHORE_UD_CELL = (17, 5)    # up & down grass shores   (bands on top + bottom)
SHORE_LR_CELL = (16, 5)    # left & right grass shores (bands on left + right)

# The two liquids read from the sheet.  Water is a hole with water in it; "H" is
# a plain hole.  Lava ("A") has no sheet cell any more, so its 16x16 base grid is
# passed in by TileSet (see ShoreAutotiler/ShoreComposer `extra_bases`).
LIQUID_CELLS = {"~": (17, 7), "H": (15, 11)}
LIQUID_CHARS = frozenset(LIQUID_CELLS) | {"A"}

# The hole sprite has a round grey pit drawn in its centre.  That is right for
# a lone hole, but a 2x2 hole would show four separate pits, so a hole that
# touches another hole is drawn with a flat dark base instead ("h" = flat).
FLAT_HOLE = "h"


def liquid_variant(ch: str, side_chars) -> str:
    """Which base to draw for liquid `ch`, given the 4 side neighbours' chars."""
    if ch == "H" and "H" in side_chars:
        return FLAT_HOLE
    return ch

# Ground "style" -> tile it is coloured from
from dungeonscraft.netherfall import floors as _nf   # Netherfall's own ground blocks (art in reserved cells)

STYLE_CELLS = {
    "n_netherrack": _nf.ART_CELL[_nf.NETHERRACK], "n_nylium": _nf.ART_CELL[_nf.NYLIUM],
    "n_soul_sand": _nf.ART_CELL[_nf.SOUL_SAND], "n_basalt": _nf.ART_CELL[_nf.BASALT],
    "n_nether_brick": _nf.ART_CELL[_nf.NETHER_BRICK], "n_crimson": _nf.ART_CELL[_nf.CRIMSON_FLOOR],
    "grass": (13, 7),
    "dirt":  (14, 7),
    "road":  (15, 7),
    "sand":  (16, 7),
    "wood":  (11, 6),
    "stone": (12, 6),
}

# Map character -> shore style of that ground.  Anything not listed here
# (walls, ores, liquids, void...) is NOT land: no shore is drawn against it.
CHAR_STYLE = {
    ".": "grass", "T": "grass",
    "M": "dirt",  "u": "dirt", "d": "dirt", "f": "dirt", "w": "dirt",
    "9": "road",
    "x": "sand",
    "N": "wood",
    "O": "stone",
    _nf.NETHERRACK: "n_netherrack", _nf.NYLIUM: "n_nylium", _nf.SOUL_SAND: "n_soul_sand",
    _nf.BASALT: "n_basalt", _nf.NETHER_BRICK: "n_nether_brick", _nf.CRIMSON_FLOOR: "n_crimson",
}


def style_of(ch: str):
    """Shore style of the ground a map character stands for, or None."""
    return CHAR_STYLE.get(ch)


def is_liquid(ch: str) -> bool:
    return ch in LIQUID_CHARS


# The hand-drawn left/right tile has its brown lip on the OUTER cell edge
# (col 0 / col 15) while the up/down tile has it on the INNER edge (row 3 /
# row 12, the side facing the water).  Used as drawn, a west shore would be
# "land | brown line | green strip | water" - the strip would look detached.
# Mirroring the left/right bands makes all four sides face the water the same
# way.  Set to False to use the left/right tile exactly as drawn.
MIRROR_LR_BANDS = True

# ---------------------------------------------------------------------------
# Recolouring the grass shore for other grounds
# ---------------------------------------------------------------------------
# role of every colour that appears in the two shore tiles
_ROLE_OF = {
    (103, 162, 92): "base",     # bright grass
    (86, 138, 80):  "mid",      # grass speckle
    (81, 124, 76):  "dark",     # shaded grass
    (82, 125, 77):  "dark",
    (134, 89, 54):  "lip_hi",   # exposed dirt lip (the edge facing the liquid)
    (117, 72, 40):  "lip_mid",
    (99, 61, 33):   "lip_lo",
}
# role -> brightness factor applied to the target ground's base colour
_ROLE_FACTOR = {
    # surface rows stay close to the ground colour (so the band blends in
    # instead of looking like a muddy frame); the lip is clearly darker
    "base": 1.00, "mid": 0.95, "dark": 0.88,
    "lip_hi": 0.68, "lip_mid": 0.57, "lip_lo": 0.46,
}


def _most_common_opaque(grid):
    counts: dict = {}
    for row in grid:
        for px in row:
            if px[3]:
                counts[px[:3]] = counts.get(px[:3], 0) + 1
    return max(counts, key=counts.get)


def _recolor(band_grid, base_rgb):
    """Recolour a grass shore band so it matches another ground whose most
    common colour is `base_rgb` (same pixels, same pattern, new palette)."""
    out = []
    for row in band_grid:
        new_row = []
        for px in row:
            role = _ROLE_OF.get(px[:3]) if px[3] else None
            if role is None:
                new_row.append(px)
            else:
                f = _ROLE_FACTOR[role]
                new_row.append((min(255, int(base_rgb[0] * f + 0.5)),
                                min(255, int(base_rgb[1] * f + 0.5)),
                                min(255, int(base_rgb[2] * f + 0.5)), px[3]))
        out.append(new_row)
    return out


_GRASS_REF = (103, 162, 92)


def _is_original_grass(rgb) -> bool:
    """True when the "grass" ground still has the overworld's green (False for e.g. crimson nylium)."""
    return sum(abs(a - b) for a, b in zip(rgb, _GRASS_REF)) < 40


_TRANSPARENT = (0, 0, 0, 0)


def _blank():
    return [[_TRANSPARENT] * _CELL for _ in range(_CELL)]


def _mask(src, keep):
    """Copy of `src` keeping only the pixels where keep(x, y) is True."""
    out = _blank()
    for y in range(_CELL):
        for x in range(_CELL):
            if keep(x, y):
                out[y][x] = src[y][x]
    return out


# ---------------------------------------------------------------------------
# The compositor (no pygame)
# ---------------------------------------------------------------------------
# Neighbour order used everywhere: N, E, S, W, NE, SE, SW, NW
_N, _E, _S, _W, _NE, _SE, _SW, _NW = range(8)


class ShoreComposer:
    """Builds 16x16 RGBA pixel grids ([y][x] -> (r,g,b,a)) for liquid cells.

    `read_cell(col, row)` must return a 16x16 grid for that spritesheet cell.
    """

    def __init__(self, read_cell, extra_bases=None):
        ud = read_cell(*SHORE_UD_CELL)
        lr = read_cell(*SHORE_LR_CELL)

        # The four grass bands, each as a full 16x16 grid that is transparent
        # outside the band.  Lip always faces the liquid (see MIRROR_LR_BANDS).
        if MIRROR_LR_BANDS:
            w_src = [[lr[y][_BAND - 1 - x] if x < _BAND else _TRANSPARENT
                      for x in range(_CELL)] for y in range(_CELL)]
            e_src = [[lr[y][_CELL + 11 - x] if x >= _CELL - _BAND else _TRANSPARENT
                      for x in range(_CELL)] for y in range(_CELL)]
        else:
            w_src = _mask(lr, lambda x, y: x < _BAND)
            e_src = _mask(lr, lambda x, y: x >= _CELL - _BAND)
        grass_bands = {
            "N": _mask(ud, lambda x, y: y < _BAND),
            "S": _mask(ud, lambda x, y: y >= _CELL - _BAND),
            "W": w_src,
            "E": e_src,
        }

        self.bases = {ch: read_cell(*cell) for ch, cell in LIQUID_CELLS.items()}
        self.bases.update(extra_bases or {})     # e.g. the generated lava base
        flat = _most_common_opaque(self.bases["H"])
        self.bases[FLAT_HOLE] = [[flat + (255,)] * _CELL for _ in range(_CELL)]

        self.bands: dict[str, dict[str, list]] = {}
        for style, cell in STYLE_CELLS.items():
            base_rgb = _most_common_opaque(read_cell(*cell))
            if style == "grass" and _is_original_grass(base_rgb):
                # The artist's own grass shore: used untouched.
                self.bands[style] = grass_bands
            else:
                # Other grounds -- and a recoloured "grass" such as Netherfall's crimson nylium, whose
                # shore used to stay overworld-green -- get the band recoloured to their own palette.
                self.bands[style] = {k: _recolor(g, base_rgb)
                                     for k, g in grass_bands.items()}
        self._cache: dict = {}
        self._mask_cache: dict = {}

    # -- public ------------------------------------------------------------
    def water_mask(self, liquid_ch: str, nb):
        """16x16 tuple-of-tuples of bool: True where this composed tile still
        shows OPEN liquid (not a shore band or corner nub).  Lets effects such
        as flowing-water streaks stay off the shore.  Cached per neighbourhood."""
        key = (liquid_ch, tuple(nb))
        hit = self._mask_cache.get(key)
        if hit is None:
            base = self.bases[liquid_ch]
            grid = self.compose(liquid_ch, nb)
            hit = self._mask_cache[key] = tuple(
                tuple(grid[y][x] == base[y][x] for x in range(_CELL))
                for y in range(_CELL))
        return hit

    def compose(self, liquid_ch: str, nb) -> list:
        """nb = 8 style names / None in the order N,E,S,W,NE,SE,SW,NW.
        Returns a fresh-or-cached 16x16 grid (do not mutate it)."""
        key = (liquid_ch, tuple(nb))
        hit = self._cache.get(key)
        if hit is None:
            hit = self._cache[key] = self._build(liquid_ch, nb)
        return hit

    # -- internals ---------------------------------------------------------
    def _build(self, liquid_ch, nb):
        base = self.bases[liquid_ch]
        out = [row[:] for row in base]
        bn, be, bs, bw = nb[_N], nb[_E], nb[_S], nb[_W]
        band = self.bands
        last = _CELL - 1

        for y in range(_CELL):
            for x in range(_CELL):
                # ── bands that cover this pixel: (distance to own edge, order, pixel)
                best = None
                if bn and y < _BAND:
                    best = (y, 0, band[bn]["N"][y][x])
                if bs and y >= _CELL - _BAND:
                    cand = (last - y, 0, band[bs]["S"][y][x])
                    if best is None or cand[:2] < best[:2]:
                        best = cand
                if bw and x < _BAND:
                    cand = (x, 1, band[bw]["W"][y][x])
                    if best is None or cand[:2] < best[:2]:
                        best = cand
                if be and x >= _CELL - _BAND:
                    cand = (last - x, 1, band[be]["E"][y][x])
                    if best is None or cand[:2] < best[:2]:
                        best = cand
                if best is not None:
                    px = best[2]
                    if px[3]:
                        out[y][x] = px
                    continue

                # ── outer-corner nubs: diagonal is land, both sides are not
                nub = self._nub_pixel(nb, x, y)
                if nub is not None and nub[3]:
                    out[y][x] = nub
        return out

    def _nub_pixel(self, nb, x, y):
        """Pixel of a 4x4 corner nub at (x, y), or None if (x, y) isn't in one."""
        band = self.bands
        # (corner index, adjacent side A, adjacent side B, in-corner test,
        #  horizontal band key, vertical band key, dx, dy)
        left, right = x < _BAND, x >= _CELL - _BAND
        top, bottom = y < _BAND, y >= _CELL - _BAND
        if top and left:
            corner, sa, sb, hk, vk, dx, dy = _NW, _N, _W, "N", "W", x, y
        elif top and right:
            corner, sa, sb, hk, vk, dx, dy = _NE, _N, _E, "N", "E", _CELL - 1 - x, y
        elif bottom and left:
            corner, sa, sb, hk, vk, dx, dy = _SW, _S, _W, "S", "W", x, _CELL - 1 - y
        elif bottom and right:
            corner, sa, sb, hk, vk, dx, dy = _SE, _S, _E, "S", "E", _CELL - 1 - x, _CELL - 1 - y
        else:
            return None
        style = nb[corner]
        if not style or nb[sa] or nb[sb]:
            return None
        if dx == _BAND - 1:             # column facing the liquid: lip of the vertical band
            return band[style][vk][y][x]
        if dy == _BAND - 1:             # row facing the liquid: lip of the horizontal band
            return band[style][hk][y][x]
        return band[style][hk if dx >= dy else vk][y][x]


# ---------------------------------------------------------------------------
# pygame wrapper
# ---------------------------------------------------------------------------

class ShoreAutotiler:
    """Hands out ready-to-blit tile Surfaces for water / hole cells.

        auto = ShoreAutotiler(sheet, tile_px)      # sheet = Tiles1 spritesheet
        surf = auto.tile("~", (N, E, S, W, NE, SE, SW, NW))   # style names / None
    """

    def __init__(self, sheet, tile_px: int, extra_bases=None):
        if pygame is None:
            raise RuntimeError("ShoreAutotiler needs pygame")
        self.tile_px = tile_px
        self._sheet = sheet

        def read_cell(col, row):
            grid = []
            for y in range(_CELL):
                grid.append([tuple(sheet.get_at((col * _CELL + x, row * _CELL + y)))
                             for x in range(_CELL)])
            return grid

        self._composer = ShoreComposer(read_cell, extra_bases)
        self._surfaces: dict = {}
        self.ready = True

    def water_mask(self, liquid_ch: str, nb):
        """See ShoreComposer.water_mask."""
        return self._composer.water_mask(liquid_ch, nb)

    def tile(self, liquid_ch: str, nb) -> "pygame.Surface":
        key = (liquid_ch, tuple(nb))
        surf = self._surfaces.get(key)
        if surf is None:
            grid = self._composer.compose(liquid_ch, nb)
            raw = pygame.Surface((_CELL, _CELL), pygame.SRCALPHA)
            for y in range(_CELL):
                row = grid[y]
                for x in range(_CELL):
                    raw.set_at((x, y), row[x])
            if self.tile_px != _CELL:
                raw = pygame.transform.scale(raw, (self.tile_px, self.tile_px))
            surf = self._surfaces[key] = raw
        return surf