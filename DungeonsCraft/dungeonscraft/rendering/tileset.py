"""
tileset.py — single spritesheet, all tiles from DungeonsCraft_Tiles1.png
-------------------------------------------------------------------------
Every terrain tile is a flat single 16×16 cell cropped directly from
DungeonsCraft_Tiles1.png using coordinates from Tiles1_pos.txt.
No external sheets (Water&Grass, Dirt&Grass, Road&Grass, Sand&Grass)
are loaded — those files no longer exist in the project.

Tile coordinates (all from DungeonsCraft_Tiles1.png, 16px cells):
  Grass     c13,r7    Dirt      c14,r7    Road      c15,r7
  Sand/dirt c16,r7    Water     c17,r7    Hole c15,r11
  Grass shores: left&right c16,r5   up&down c17,r5  (see shore_autotile.py)
  Stair up  c11,r7    Stair dn  c12,r7    Wood floor c11,r6
  Rock wall c7,r6     Stone wall c8,r6    Wood wall  c8,r7
  Gold ore  c6,r6     Iron ore   c6,r7    Coal ore   c7,r7
"""

from __future__ import annotations
from pathlib import Path
import pygame

from dungeonscraft.netherfall import sheet as nether_sheet
from dungeonscraft.rendering.wall_autotile import WallAutotiler
from dungeonscraft.rendering.shore_autotile import ShoreAutotiler
from dungeonscraft.liquids import lava
from dungeonscraft.world import furniture

_CELL = 16  # every sheet uses 16×16 cells


# ---------------------------------------------------------------------------
# Low-level helpers
# ---------------------------------------------------------------------------

def _load_sheet(name: str, tiles_dir: Path) -> pygame.Surface | None:
    if name == nether_sheet.SHEET_NAME and (Path(tiles_dir) / name).exists():
        return nether_sheet.load(tiles_dir)     # Tiles1 + the Nether's own cells
    for p in [tiles_dir / name, tiles_dir.parent / name]:
        if p.exists():
            try:
                return pygame.image.load(str(p)).convert_alpha()
            except Exception as e:
                print(f"[TileSet] ERROR loading '{name}': {e}")
                return None
    print(f"[TileSet] WARNING: '{name}' not found.")
    return None


def _crop(sheet: pygame.Surface, col: int, row: int, out_px: int) -> pygame.Surface:
    """Crop one 16×16 cell, scale to out_px. No colorkey — terrain tiles
    should be fully opaque."""
    src = pygame.Rect(col * _CELL, row * _CELL, _CELL, _CELL)
    raw = pygame.Surface((_CELL, _CELL), pygame.SRCALPHA)
    raw.blit(sheet, (0, 0), src)
    if out_px == _CELL:
        return raw
    return pygame.transform.scale(raw, (out_px, out_px))


# Watered farmland: the dry farm tile (3 browns, three furrows) repainted by hand instead of
# tinted.  A flat multiply darkens every colour equally, which crushed the furrows into one muddy
# slab; mapping each of the 3 browns to its own wet brown keeps the furrow rhythm readable.
_WET_FARM_PALETTE = {
    (117, 72, 40): (92, 58, 38),     # soil
    (107, 67, 37): (82, 52, 35),     # furrow shadow
    (125, 79, 46): (101, 65, 43),    # furrow ridge
}
# No shine pixels on purpose: one shared tile image would repeat them in a visible dot grid.
# The wet look is just darker, slightly cooler soil with the same gentle furrow contrast as dry.


def _wet_farmland(sheet: pygame.Surface, out_px: int) -> pygame.Surface:
    """Hydrated farmland, painted from the dry farm tile (c13,r5) of the sheet."""
    raw = _crop(sheet, 13, 5, _CELL)
    for y in range(_CELL):
        for x in range(_CELL):
            r, g, b, a = raw.get_at((x, y))
            if (r, g, b) in _WET_FARM_PALETTE:
                raw.set_at((x, y), _WET_FARM_PALETTE[(r, g, b)] + (a,))
            else:                                  # a repainted sheet: still go darker, never magenta
                raw.set_at((x, y), (r * 3 // 4, g * 3 // 4, b * 3 // 4, a))
    return raw if out_px == _CELL else pygame.transform.scale(raw, (out_px, out_px))


def _solid(color: tuple, size: int) -> pygame.Surface:
    """Fallback solid-color tile when the spritesheet is unavailable."""
    s = pygame.Surface((size, size))
    s.fill(color)
    return s


class TileSet:
    def __init__(self, tiles_dir: Path, display_scale: int, sheet_name: str = "DungeonsCraft_Tiles1.png"):
        self.display_scale = display_scale
        tile_px = 16 * display_scale   # e.g. 32px at scale=2

        # ── Single source: DungeonsCraft_Tiles1.png (Netherfall passes its recoloured copy) ──
        sh = _load_sheet(sheet_name, tiles_dir)
        # Lava + obsidian have no art in the sheet: paint them into free cells (in memory).
        # Must happen before anything reads the sheet (the shore autotiler does).
        lava.paint_art(sh)
        # Netherfall's own ground blocks (netherrack, nylium, soul sand...) live in reserved cells of the Netherfall
        # sheet; the overworld sheet gets them painted in too, so a block carried home still draws.
        from dungeonscraft.netherfall import floors as nf_floors
        _nether_sheet = (sh if sheet_name != "DungeonsCraft_Tiles1.png"
                         else _load_sheet("netherfall/DungeonsCraft_Tiles_Nether.png", tiles_dir))
        nf_floors.paint_art(sh, _nether_sheet)

        def t(col: int, row: int) -> pygame.Surface:
            """Crop one 16×16 cell from Tiles1, scale to tile_px."""
            if sh is None:
                return _solid((255, 0, 255), tile_px)
            return _crop(sh, col, row, tile_px)

        # ── Terrain tiles (all from Tiles1 per Tiles1_pos.txt) ─────────
        tile_grass      = t(13, 7)   # Grass Tile
        tile_dirt       = t(14, 7)   # Dirt Tile (dark brown, used for dungeon floor "M" too)
        tile_road       = t(15, 7)   # Road Tile (golden/sandy road)
        tile_sand       = t(16, 7)   # Dirt Tile variant (lighter sandy dirt, used for "x")
        tile_water      = t(17, 7)   # Water Tile (flat blue, solid/impassable)
        tile_farm       = t(13, 5)   # Farm Tile (c13,r5) — soil tilled with a hoe, char "f"
        tile_farm_wet   = _wet_farmland(sh, tile_px) if sh is not None else tile_farm   # watered farmland
        tile_hole       = t(15, 11)  # Hole Tile (c15,r11) — what digging dirt leaves
        tile_lava       = lava.lava_surface(tile_px)  # generated art (no sheet cell)
        tile_obsidian   = t(*lava.OBSIDIAN_CELL)      # painted by lava.paint_art

        tile_stair_u    = t(11, 7)   # Stair up   (c11,r7)
        tile_stair_d    = t(12, 7)   # Stair down (c12,r7)

        tile_wood_floor = t(11, 6)   # Wood floor  (c11,r6) — house interiors
        tile_stone_floor= t(12, 6)   # Stone floor (c12,r6) — dungeon floors (future use)
        tile_tree       = t(13, 6)   # Tree tile (object drawn under tree object sprite)

        # ── Wall tiles (Tiles1) ────────────────────────────────────────
        tile_wall_rock    = t(7, 6)   # Rock wall  — overworld + dungeon depth 1
        tile_wall_dungeon = t(8, 6)   # Stone wall — deep dungeon depth 2
        tile_wall_wood    = t(8, 7)   # Wood wall  — mineshaft
        tile_wall_smooth  = t(8, 5)   # Smooth stone — smelted from rock in a furnace
        tile_wall_obsidian = t(7, 5)  # Obsidian — drawn in Tiles1 (c7,r5)

        # ── Ore wall tiles (Tiles1) ────────────────────────────────────
        tile_ore_gold = t(6, 6)   # Gold ore (c6,r6)
        tile_ore_iron = t(6, 7)   # Iron ore (c6,r7)
        tile_ore_coal = t(7, 7)   # Coal ore (c7,r7)

        # Public wall tile map — keyed by wall_type string from world_state
        self.wall_tiles: dict[str, pygame.Surface] = {
            "rock":  tile_wall_rock,
            "stone": tile_wall_dungeon,
            "wood":  tile_wall_wood,
            "smooth": tile_wall_smooth,
            "obsidian": tile_wall_obsidian,
        }

        # Fused-wall variants: same artwork, but the light edge frame is
        # blended into the normal wall colours on every side that touches
        # another wall of the same material (see wall_autotile.py). None if
        # the spritesheet is missing — WorldMap then just draws flat tiles.
        # The crimson wall ("Wn") lives on the Netherfall sheet; both dimensions need its art.
        self.wall_autotiler: WallAutotiler | None = None
        if sh is not None and sheet_name == "DungeonsCraft_Tiles1.png":
            self.wall_autotiler = WallAutotiler(sh, tile_px, crimson_sheet=_nether_sheet)
        elif sh is not None:
            # Netherfall passes a RECOLOURED sheet.  The autotiler recipes hard-code the normal sheet's
            # colours, so the Nether autotiler is built against the normal one (`reference`) and recolours
            # its variants with the exact sheet-to-sheet colour mapping: fortress bricks, nether rock and
            # the crimson wall fuse like every other wall.
            # Walls the PLAYER places keep their normal look (like the crimson wall keeps its colour in
            # the overworld); only generated walls use the Nether art.  WorldMap picks `placed_twin`
            # for placed wall objects (see _fused_wall_surface).
            _main_sheet = _load_sheet("DungeonsCraft_Tiles1.png", tiles_dir)
            _twin = (WallAutotiler(_main_sheet, tile_px, crimson_sheet=_nether_sheet)
                     if _main_sheet is not None else None)
            self.wall_autotiler = WallAutotiler(sh, tile_px, reference=_twin, crimson_sheet=_nether_sheet)
            self.wall_autotiler.placed_twin = _twin

        # Water and holes are "liquid" cells: the ground around them gets
        # shore bands (grass, dirt, road, sand... each in its own colours),
        # autotiled from the 8 neighbours — see shore_autotile.py. None if the
        # spritesheet is missing; WorldMap then just draws the flat tiles below.
        self.shore_autotiler: ShoreAutotiler | None = (
            ShoreAutotiler(sh, tile_px, extra_bases={"A": lava.lava_grid_rgba()})
            if sh is not None else None
        )

        # "Water expand" (c15,r5): water blue with pale ripple dashes. WaterSim
        # scrolls these along the flow so flowing water looks different from a
        # source. Native 16x16 (None if the spritesheet is missing).
        self.water_ripple_raw: pygame.Surface | None = (
            _crop(sh, 15, 5, _CELL) if sh is not None else None
        )

        # Keep grass surface accessible so world_map can draw it under trees
        self.tile_grass = tile_grass

        # ── Static image map ───────────────────────────────────────────
        # Every map-tile character that can appear in world.rows maps to
        # a single flat image here — no autotiling, no neighbour checks.
        self.images: dict[str, pygame.Surface] = {
            # Terrain
            ".": tile_grass,
            "~": tile_water,      # fallback only — WorldMap draws water with shores
            "H": tile_hole,       # fallback only — a dug hole, drawn with shores too
            "A": tile_lava,       # fallback only — lava is drawn with shores too (see lava.py)
            "Q": tile_obsidian,   # obsidian: water met a lava source
            "x": tile_sand,
            "9": tile_road,
            "f": tile_farm,       # farmland (tilled with a hoe; seeds are planted on it)
            "w": tile_farm_wet,   # farmland with water within 4 tiles (crops grow faster)
            "M": tile_dirt,       # dirt / dungeon floor
            "N": tile_wood_floor, # wood floor (house interiors + mineshaft)
            "O": tile_stone_floor, # stone floor (L2 stronghold-room interiors)
            "T": tile_tree,
            **{_nch: t(*nf_floors.ART_CELL[_nch]) for _nch in nf_floors.CHARS},   # Netherfall's ground blocks

            # Map-tile wall — world_map uses get_wall_tile() per-depth,
            # but we still register "#" here as a fallback for image_for().
            "#": tile_wall_rock,
            # "S" — an explicit STONE wall patch, regardless of depth's
            # default wall_type. Used to sprinkle stronghold-like stone
            # sections into the (otherwise rock) deep dungeon.
            "S": tile_wall_dungeon,

            # Wall objects (sandbox mode)
            "Wr": tile_wall_rock,
            "Ws": tile_wall_dungeon,
            "Ww": tile_wall_wood,
            "Wm": tile_wall_smooth,
            "Wq": pygame.transform.scale(nether_sheet.cell("smooth_nether_rock", tiles_dir), (tile_px, tile_px)),
            "Wo": tile_wall_obsidian,

            # Stairs
            "u": tile_stair_u,
            "d": tile_stair_d,

            # Ore walls — solid, require a pickaxe to mine
            "g": tile_ore_gold,
            "i": tile_ore_iron,
            "b": tile_ore_coal,
        }

        # Carpets are ground tiles (one character per colour + floor, see world/furniture.py).
        # WorldMap draws them autotiled through `carpet_art`; the flat floor image below is only
        # the fallback for anything that asks for a plain image (minimap, icons...).
        _carpet_floors = {"N": tile_wood_floor, "O": tile_stone_floor}
        if sheet_name != "DungeonsCraft_Tiles1.png":      # carpets of a Nether fortress lie on nether brick
            _carpet_floors = {"N": t(*nf_floors.ART_CELL[nf_floors.CRIMSON_FLOOR]),
                              "O": t(*nf_floors.ART_CELL[nf_floors.NETHER_BRICK])}
        for _ch in furniture.CARPET_CHARS:
            self.images[_ch] = _carpet_floors[furniture.carpet_info(_ch)[1]]
        self.carpet_art = furniture.CarpetArt(Path(tiles_dir).parent.parent, tile_px, _carpet_floors)

        # ── Netherfall: the Cursed-Skull gate is made of ordinary FLOOR tiles ──────────────
        from dungeonscraft.netherfall import constants as _nf
        _gate_dir = Path(tiles_dir).parent / "tiles" / "skull_gate"

        def _gate_img(name: str, fallback: pygame.Surface) -> pygame.Surface:
            try:
                img = pygame.image.load(str(_gate_dir / name)).convert_alpha()
                return img if img.get_width() == tile_px else pygame.transform.scale(img, (tile_px, tile_px))
            except Exception:
                return fallback
        self.images[_nf.GATE_FRAME_EMPTY] = _gate_img("portal_frame_empty.png", tile_stone_floor)
        self.images[_nf.GATE_FRAME_SKULL] = _gate_img("portal_frame_skull.png", tile_stone_floor)
        self.images[_nf.GATE_FRAME_LIT]   = _gate_img("portal_frame_skull_lit.png", tile_stone_floor)
        self.images[_nf.GATE_CORE]        = tile_stone_floor
        # the open gate: frame 1 of the swirl (the animated frames are drawn live, see world_map)
        self.gate_open_frames = [_gate_img(f"portal_open_{i}.png", tile_stone_floor) for i in range(1, 5)]
        self.images[_nf.GATE_OPEN] = self.gate_open_frames[0]

        self.solid_tiles: set[str] = {
            "#", "V", "S",
            "~",            # water — impassable
            "H",            # hole (dug dirt) — impassable, same as water
            "g", "i", "b",  # ore walls — solid until mined
            "Q",            # obsidian — solid (lava "A" is NOT: you can wade into it)
        }

    # -----------------------------------------------------------------------
    # Lookups
    # -----------------------------------------------------------------------

    def get_wall_tile(self, wall_type: str) -> pygame.Surface:
        """Return the wall tile for the given wall_type string."""
        return self.wall_tiles.get(wall_type, self.wall_tiles["rock"])

    def image_for(self, symbol: str) -> pygame.Surface:
        return self.images.get(symbol, self.images["."])