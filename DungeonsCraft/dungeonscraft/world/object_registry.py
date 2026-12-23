"""
object_registry.py
------------------
Manages all game object images.

All non-rail objects (doors, chests, coins, potions, walls, tree, house,
lectern) are now cropped directly from tiles/DungeonsCraft_Tiles1.png —
there is no more standalone objects/ directory full of individual PNGs.
Coordinates verified against Tiles1_pos.txt against the actual artwork.

Rails (rH, rV, rHL, rHR, rVT, rVB, rTL, rTR, rBL, rBR) are decorative
objects with NO collision — the player walks through them freely.
Rails.png now lives in tiles/ alongside DungeonsCraft_Tiles1.png.

Rails.png layout (16x16 cells, 4x4 grid) per Rails_pos.txt:
  Horizontal isolated:      c3,r2
  Vertical isolated:        c2,r2
  H left end cap:           c0,r3
  H middle (open L+R):      c1,r3
  H right end cap:          c2,r3
  V top end cap (open D):   c0,r0
  V middle (open U+D):      c0,r1
  V bottom end cap (open U):c0,r2
  TL corner (open S+E):     c2,r0
  TR corner (open S+W):     c3,r0
  BL corner (open N+E):     c2,r1
  BR corner (open N+W):     c3,r1

Door state: "|" is closed (solid), "D" is open (walkable) — toggled by
game_panel._toggle_door(), same pattern as chest open/close but without
any inventory UI involved.
"""

from pathlib import Path

import pygame
from dungeonscraft.netherfall import sheet as nether_sheet
from dungeonscraft.world.composting import COMPOSTER_SYMBOLS, build_composter_images
from dungeonscraft.world import furniture
from dungeonscraft.world import flags

_CELL = 16  # Tiles1 cell size


def _crop_tile(sheet: pygame.Surface, col: int, row: int, out_px: int) -> pygame.Surface:
    """Crop one 16x16 cell from sheet, scale to out_px.

    NOTE: DungeonsCraft_Tiles1.png already has real per-pixel alpha (its
    background is (0,0,0,0), truly transparent) — it is NOT a black-is-
    transparent sheet. It used to call set_colorkey((0,0,0)) here, but
    pygame's colorkey match is RGB-only and ignores alpha, so it was also
    matching every OPAQUE (0,0,0,255) pixel — i.e. any pure-black outline
    stroke the art actually uses (coin, potion, etc.) — and silently
    erasing it. Blitting straight from the sheet already preserves the
    correct transparency with no outline loss.
    """
    src = pygame.Rect(col * _CELL, row * _CELL, _CELL, _CELL)
    raw = pygame.Surface((_CELL, _CELL), pygame.SRCALPHA)
    raw.blit(sheet, (0, 0), src)
    raw = raw.convert_alpha()
    if out_px == _CELL:
        return raw
    return pygame.transform.scale(raw, (out_px, out_px))


def _load_animation_frames(anim_dir: Path, filenames: list[str], out_px: int,
                           trim_bottom: bool = False) -> list[pygame.Surface]:
    """
    Load a numbered sequence of standalone 16x16 PNG animation frames
    (already individual files, not a spritesheet — unlike _crop_tile
    above) and scale each to out_px, same scaling approach as every
    other object image so an animated object is pixel-identical in size
    to a static one.

    Returns an empty list if the folder or any frame is missing/fails to
    load, rather than raising — callers should treat an empty list as
    "no animation available, fall back to the static tileset image",
    same defensive pattern from_tiles1 already uses when the sheet itself
    is missing.

    `trim_bottom` erases the sprite's lowest row of visible pixels (its bottom outline) before
    scaling -- used for the torch standing on the ground, so it sits cleanly on the tile.
    """
    frames: list[pygame.Surface] = []
    for name in filenames:
        path = anim_dir / name
        try:
            raw = pygame.image.load(str(path)).convert_alpha()
        except Exception:
            return []   # any missing/corrupt frame invalidates the whole set
        if trim_bottom:
            for yy in range(raw.get_height() - 1, -1, -1):
                row = [xx for xx in range(raw.get_width()) if raw.get_at((xx, yy)).a > 0]
                if row:
                    for xx in row:
                        raw.set_at((xx, yy), (0, 0, 0, 0))
                    break
        if out_px != raw.get_width():
            raw = pygame.transform.scale(raw, (out_px, out_px))
        frames.append(raw)
    return frames


def _load_rails(rails_path: Path, tile_px: int) -> dict[str, pygame.Surface]:
    """
    Load all rail tile variants from Rails.png.
    Returns dict mapping symbol → surface.
    """
    if not rails_path.exists():
        placeholder = pygame.Surface((tile_px, tile_px), pygame.SRCALPHA)
        placeholder.fill((180, 120, 60, 200))
        return {sym: placeholder for sym in (
            "rH", "rV", "rHL", "rHR", "rVT", "rVB",
            "rTL", "rTR", "rBL", "rBR"
        )}

    try:
        sheet = pygame.image.load(str(rails_path)).convert_alpha()
    except Exception:
        placeholder = pygame.Surface((tile_px, tile_px), pygame.SRCALPHA)
        placeholder.fill((180, 120, 60, 200))
        return {sym: placeholder for sym in (
            "rH", "rV", "rHL", "rHR", "rVT", "rVB",
            "rTL", "rTR", "rBL", "rBR"
        )}

    def r(col, row):
        return _crop_tile(sheet, col, row, tile_px)

    return {
        # Isolated
        "rH":  r(3, 2),   # Horizontal isolated
        "rV":  r(2, 2),   # Vertical isolated (also used as middle)

        # Horizontal runs
        "rHL": r(0, 3),   # H left end cap
        "rHM": r(1, 3),   # H middle run
        "rHR": r(2, 3),   # H right end cap

        # Vertical runs
        "rVT": r(0, 0),   # V top end cap
        "rVM": r(0, 1),   # V middle run
        "rVB": r(0, 2),   # V bottom end cap

        # Corners
        "rTL": r(2, 0),   # Top-Left corner (open S+E)
        "rTR": r(3, 0),   # Top-Right corner (open S+W)
        "rBL": r(2, 1),   # Bottom-Left corner (open N+E)
        "rBR": r(3, 1),   # Bottom-Right corner (open N+W)
    }


# All rail symbols — these have NO collision
RAIL_SYMBOLS: set[str] = {
    "rH", "rV", "rHL", "rHM", "rHR",
    "rVT", "rVM", "rVB",
    "rTL", "rTR", "rBL", "rBR",
}


class ObjectRegistry:
    def __init__(self, project_dir: Path, display_scale: int, sheet_name: str = "DungeonsCraft_Tiles1.png"):
        self.display_scale = display_scale
        tiles_dir = project_dir / "assets" / "tiles"

        tile_px = 16 * display_scale

        # Blocking objects — rails are intentionally NOT in this set.
        # "D" (open door) is intentionally NOT solid — only "|" (closed) is.
        # "L" (torch) is intentionally NOT solid — walkable, like a placed light.
        # "Lv" (lever) is intentionally NOT solid — mounted on a surface,
        # same as a torch, you walk right past it.
        # "F" (wooden fence), "Sf" (stone fence), "Smf" (smooth stone fence)
        # and "K" (campfire) ARE solid, matching real Minecraft.
        # "Sg" (free-standing sign) IS solid — same idea as a fence post,
        # and per this game's own design choice (real Minecraft signs are
        # actually non-solid; this project deliberately diverges — see
        # game_panel.py's sign placement comments). "Sw" (wall-mounted
        # sign) is NOT separately solid — the wall it's mounted on
        # already is, same reasoning as torch/lever staying out of this
        # set entirely.
        # Wr/Ws/Ww are wall objects placed by sandbox mode (solid)
        # NOTE: this set (and is_blocking() below) is NOT what actually
        # governs player-vs-object collision — WorldMap.blocking_objects
        # in world_map.py is. Keep both in sync if you change either, but
        # world_map.py's copy is the one rebuild_blocked()/is_blocked_tile()
        # actually read.
        self.blocking_objects = {"h", "Le", "T", "Tn", "Wn", "Wk", "Wf", "|", "Cd", "Fd", "Nd", "c", "C", "cm", "cs", "ct", "Wr", "Ws", "Ww", "Wm", "Wq", "Wo", "Tc", "Fu", "An", "En", "Id", "F", "Sf", "Smf", "Nf", "Ff", "Qf", "K", "Bd", "Sg", "Ck", "Co", "Bk"} | set(COMPOSTER_SYMBOLS) | set(furniture.BLOCKING_FURNITURE)

        # Load Tiles1 spritesheet — the single source for every object now
        tiles1_path = tiles_dir / sheet_name
        if not tiles1_path.exists():
            tiles1_path = tiles_dir / "DungeonsCraft_Tiles1.png"
        try:
            tiles1 = (nether_sheet.load(tiles_dir) if sheet_name == nether_sheet.SHEET_NAME
                      else pygame.image.load(str(tiles1_path)).convert_alpha())
        except Exception:
            tiles1 = None

        def from_tiles1(col, row):
            if tiles1 is None:
                surf = pygame.Surface((tile_px, tile_px), pygame.SRCALPHA)
                surf.fill((255, 0, 255, 255))
                return surf
            return _crop_tile(tiles1, col, row, tile_px)

        house = from_tiles1(12, 6)
        tree  = from_tiles1(13, 6)

        # Netherfall's crimson wood: "Tn" = a crimson tree, "Wn" = a crimson wall.  Both are always
        # cut from the recoloured Netherfall sheet, so a crimson wall you carry home keeps its colour.
        def from_nether(col, row):
            try:
                nsheet = nether_sheet.load(tiles_dir)
                return _crop_tile(nsheet, col, row, tile_px)
            except Exception:
                return from_tiles1(col, row)
        lectern = from_tiles1(10, 6)

        # Walls the player PLACES keep their normal art even when this registry is the recoloured
        # Netherfall one (otherwise a stone wall turns into a red fortress wall, a wood wall pink).
        _main_sheet = [None]
        def from_main(col, row):
            if sheet_name == "DungeonsCraft_Tiles1.png":
                return from_tiles1(col, row)
            if _main_sheet[0] is None:
                try:
                    _main_sheet[0] = pygame.image.load(str(tiles_dir / "DungeonsCraft_Tiles1.png")).convert_alpha()
                except Exception:
                    return from_tiles1(col, row)
            return _crop_tile(_main_sheet[0], col, row, tile_px)

        # ── Wall objects (sandbox-ready) ──
        # Wr = rock wall (c7r6), Ws = dungeon wall (c8r6), Ww = wood wall (c8r7)
        wall_rock    = from_main(7, 6)
        wall_dungeon = from_main(8, 6)
        wall_wood    = from_main(8, 7)
        wall_smooth  = from_main(8, 5)   # Wm = smooth stone (c8r5)
        wall_obsidian = from_main(7, 5)  # Wo = obsidian (c7r5)

        self.images: dict[str, pygame.Surface] = {
            "|": from_tiles1(11, 10),   # door (closed)
            "D": from_tiles1(12, 10),   # door (open) — toggled, not solid
            "$": from_tiles1(17, 10),   # coin
            "p": from_tiles1(16, 10),   # red potion (pickup)
            "h": house,
            "T": tree,
            "Tn": from_nether(13, 6),   # crimson tree (Netherfall)
            "Wn": from_nether(8, 7),    # crimson wall (made of crimson planks)
            "Wk": from_nether(7, 6),    # nether rock wall (the red rock outcrops)
            "Wf": from_nether(8, 6),    # fortress wall (nether brick)
            "Le": lectern,
            "c": from_tiles1(7, 11),    # chest (closed) — house loot
            "C": from_tiles1(8, 11),    # chest (open) — universal open sprite for all chest kinds
            "cm": from_tiles1(7, 11),   # chest (closed) — mineshaft loot (same sprite as "c")
            "cs": from_tiles1(7, 11),   # chest (closed) — stronghold loot (same sprite as "c")
            "ct": from_tiles1(7, 11),   # chest (closed) — buried treasure (dug up from a Treasure Map)
            # Wall objects — sandbox-ready, same tiles as map '#' walls
            "Wr": wall_rock,
            "Ws": wall_dungeon,
            "Ww": wall_wood,
            "Wm": wall_smooth,
            "Wq": from_nether(*nether_sheet.ITEM_CELLS["smooth_nether_rock"]),
            "Wo": wall_obsidian,
            # ── Crafting system objects ──
            "Tc": from_tiles1(9, 7),    # Crafting Table (functional, 3x3 grid)
            "Fu": from_tiles1(9, 6),    # Furnace (functional, smelting)
            "Fu_burning": from_tiles1(12, 11),  # Furnace with fuel actively burning —
                                                 # swapped in via WorldMap.draw()'s
                                                 # symbol_override_fn, not a separate
                                                 # placeable item of its own.
            "En": from_main(6, 14),     # Enchanting Table
            "An": from_tiles1(10, 7),   # Anvil (functional, 3x3 metal-gear crafting)
            "Id": from_tiles1(13, 10),  # Dungeon Door (iron bars, closed) — solid
            "Io": from_tiles1(14, 10),  # Dungeon Door (iron bars, opened) — walkable
            "Cd": from_tiles1(10, 13),  # Castle door (closed) — solid; noble mansions, the keep, castle barracks
            "Fd": from_nether(*nether_sheet.ITEM_CELLS["fortress_door"]),
            "Fdo": from_nether(*nether_sheet.ITEM_CELLS["fortress_door_open"]),
            "Nd": from_nether(*nether_sheet.ITEM_CELLS["crimson_door"]),
            "Ndo": from_nether(*nether_sheet.ITEM_CELLS["crimson_door_open"]),
            "Cdo": from_tiles1(11, 13), # Castle door (open) — walkable (see world/doors.py)
            "L":  from_tiles1(15, 10),  # Torch (placeable, not solid)
            "Y":  from_tiles1(14, 6),   # Sapling (planted, growing — not solid)
            "Wh1": from_tiles1(1, 3),   # Wheat just planted (not solid)
            "Wh2": from_tiles1(2, 3),   # Wheat growing a little (not solid)
            "Wh3": from_tiles1(3, 3),   # Wheat growing medium (not solid)
            "Wh4": from_tiles1(4, 3),   # Wheat fully grown = ready to harvest (not solid)
            # Sugar cane: a short stalk just planted, and the tall ripe stalk.
            # Both are walk-through plants exactly like wheat (see game_panel's
            # SUGAR_STAGES), so neither belongs in blocking_objects.
            "Sc1": from_tiles1(6, 3),   # Sugar cane, small (growing)
            "Sc2": from_tiles1(7, 3),   # Sugar cane, fully grown
            "F":  from_tiles1(9, 11),   # Fence (placeable, solid)
            "Sf": from_tiles1(13, 13),  # Stone fence (placeable, solid)
            "Smf": from_tiles1(12, 13), # Smooth stone fence (placeable, solid)
            # Netherfall fences: same art in both dimensions
            "Nf": from_nether(*nether_sheet.ITEM_CELLS["crimson_fence"]),
            "Ff": from_nether(*nether_sheet.ITEM_CELLS["fortress_fence"]),
            "Qf": from_nether(*nether_sheet.ITEM_CELLS["smooth_nether_fence"]),
            "Lv": from_tiles1(10, 11),  # Lever (placeable, not solid) — static fallback;
                                        # animated frames loaded separately, see below
            "K":  from_tiles1(11, 11),  # Campfire (placeable, solid) — static fallback;
                                        # animated frames loaded separately, see below
            "Co": from_tiles1(17, 11),  # Composter (farmer job-site, solid decor)
            "Bd": from_tiles1(13, 11),  # Bed (placeable, solid) — sets player spawn on RMB
            "Sg": from_tiles1(15, 6),   # Sign, free-standing/floor variant — SOLID
            # Sign, wall-mounted variant: the pillar-free board at c14,r11 (it was
            # blank in older versions of the sheet, so this used to reuse the
            # free-standing "Sg" art; the current sheet has the real sprite).
            "Sw": from_tiles1(14, 11),
            # Bell (c8,r12) — wall-mounted like a torch/lever (lives in
            # world.wall_torches, never free-standing), not solid. Static
            # fallback; the 4 ring frames are loaded below.
            "Bl": from_tiles1(8, 12),
        }

        # Load rails from Rails.png — now lives in tiles/, not objects/
        rails_path = tiles_dir / "Rails.png"
        rail_images = _load_rails(rails_path, tile_px)
        self.images.update(rail_images)

        # Structure decor: the bookshelf sprite comes from Tiles1 (12,12) with book spines
        # composited from (13,12); cobwebs are still drawn in code.
        try:
            from dungeonscraft.world.structure_art import build_structure_images
            self.images.update(build_structure_images(tile_px, tiles1))
        except Exception:   # never let decor art stop the game from starting
            self.images["Bk"] = self.images["Le"]
            for _c in range(4):
                self.images[f"Cw{_c}"] = pygame.Surface((tile_px, tile_px), pygame.SRCALPHA)

        # Cobwebs: the hand-drawn tile at c16,r12 of Tiles1 (replaces the old code-drawn corner webs).
        # The four variants keep their old symbols (Cw0..Cw3, so saved worlds still load) but are
        # the same art flipped, so neighbouring webs in a mineshaft do not look copy-pasted.
        try:
            _web = from_tiles1(16, 12)
            if _web.get_bounding_rect().width > 0:          # the sheet really has the tile
                self.images["Cw0"] = _web
                self.images["Cw1"] = pygame.transform.flip(_web, True, False)
                self.images["Cw2"] = pygame.transform.flip(_web, False, True)
                self.images["Cw3"] = pygame.transform.flip(_web, True, True)
        except Exception:
            pass                                             # keep whatever was drawn above

        self.tile_px = tile_px
        self._bookshelf_sheet = tiles1
        self._bookshelf_cache: dict[tuple, pygame.Surface] = {}

        # Mushrooms + flowers (several varieties per sheet cell; see plants.py).
        # Non-solid, so deliberately NOT in blocking_objects.
        from dungeonscraft.world.plants import build_plant_images
        self.images.update(build_plant_images(tiles1, tile_px))

        # Composter fill levels "Co1".."Co7" (see composting.py): the composter sprite with compost
        # painted into the barrel. They are solid like "Co" (see blocking_objects above).
        self.images.update(build_composter_images(tiles1, tile_px))

        # Furniture (tables with their 4 autotile pieces "Tbl#l" ..., chairs, thrones): solid, see
        # blocking_objects above. Art: assets/tiles/props (see world/furniture.py).
        self.images.update(furniture.build_object_images(project_dir, tile_px))

        # Wall flags (world/flags.py): wall-mounted like the bell (they live in world.wall_torches,
        # never free-standing, not solid). Art: assets/tiles/props/Flags1.png.
        self.images.update(flags.build_object_images(project_dir, tile_px))

        # Double doors: "Cd#l" / "Cd#r" (and Cdo, |, D) are the left / right leaf of two doors side by
        # side, cut from the single-door art (see world/doors.py).
        if tiles1 is not None:
            from dungeonscraft.world import doors as _doors
            self.images.update(_doors.double_door_images(
                lambda c, r: tiles1.subsurface((c * _CELL, r * _CELL, _CELL, _CELL)).copy(), tile_px,
                lambda c, r, ns=nether_sheet.load(tiles_dir): ns.subsurface((c * _CELL, r * _CELL, _CELL, _CELL)).copy()))

        # Wheat autotiling: "Wh4#<mask>" (ripe) and "Wh3#<mask>" (3rd stage) variants
        # (see wheat_look.py).
        from dungeonscraft.world.wheat_look import build_ripe_variants, build_growing_variants
        self.images.update(build_ripe_variants(tiles1, tile_px))
        self.images.update(build_growing_variants(tiles1, tile_px))

        # ── Animated objects ─────────────────────────────────────────────
        # Each entry in self.images above is a SINGLE static frame (used
        # as the fallback if animation frames fail to load, and as what
        # every other symbol always uses). Animated symbols additionally
        # get a frame list here; image_for() picks a frame from this list
        # based on elapsed time when one exists, otherwise it falls back
        # to self.images exactly as before — so this is purely additive,
        # nothing about the static path changes for non-animated symbols.
        anim_dir = project_dir / "assets" / "animation"
        self._animated_frames: dict[str, list[pygame.Surface]] = {}
        self._anim_fps: dict[str, float] = {}

        torch_frames = _load_animation_frames(
            anim_dir / "torch",
            ["dungeon_torch1.png", "dungeon_torch2.png",
             "dungeon_torch3.png", "dungeon_torch4.png"],
            tile_px,
        )
        if torch_frames:
            self._animated_frames["L"] = torch_frames
            self._anim_fps["L"] = 6.0   # brisk flicker

        # "Lg": the same torch when it stands on the GROUND (world.objects), drawn without the
        # sprite's bottom outline so it looks properly set down. Wall-mounted torches keep "L".
        # Render-only symbol: world_map swaps "L" for "Lg" when it draws a ground object.
        ground_torch_frames = _load_animation_frames(
            anim_dir / "torch",
            ["dungeon_torch1.png", "dungeon_torch2.png",
             "dungeon_torch3.png", "dungeon_torch4.png"],
            tile_px, trim_bottom=True,
        )
        if ground_torch_frames:
            self._animated_frames["Lg"] = ground_torch_frames
            self._anim_fps["Lg"] = 6.0

        lever_frames = _load_animation_frames(
            anim_dir / "lever",
            ["Lever1.png", "Lever2.png", "Lever3.png"],
            tile_px,
        )
        if lever_frames:
            self._animated_frames["Lv"] = lever_frames
            self._anim_fps["Lv"] = 4.0   # gentle idle shimmer

        # Bell swing: frames 2 and 4 are the centred (resting) bell, 1 is swung left, 3 right. Like
        # the lever it is STATE-driven (game_panel._bell_frame picks the
        # frame via frame_override), so the fps here is only a fallback.
        bell_frames = _load_animation_frames(
            anim_dir / "bell",
            ["bell1.png", "bell2.png", "bell3.png", "bell4.png"],
            tile_px,
        )
        if bell_frames:
            self._animated_frames["Bl"] = bell_frames
            self._anim_fps["Bl"] = 8.0

        campfire_frames = _load_animation_frames(
            anim_dir / "firecamp",
            ["CampFire1.png", "CampFire2.png", "CampFire3.png"],
            tile_px,
        )
        if campfire_frames:
            self._animated_frames["K"] = campfire_frames
            self._anim_fps["K"] = 6.0   # brisk flicker, same as torch

        # ── "Ck": cauldron sitting ON a campfire ──────────────────────────
        # Each animated campfire frame with the full-size iron pot drawn over it.
        cauldron_img = from_tiles1(16, 11)

        def _compose(base: pygame.Surface) -> pygame.Surface:
            """Full-size cauldron drawn cleanly over the campfire tile."""
            surf = base.copy()
            surf.blit(cauldron_img, (0, 0))
            return surf

        self.images["Ck"] = _compose(self.images["K"])
        if campfire_frames:
            self._animated_frames["Ck"] = [_compose(f) for f in campfire_frames]
            self._anim_fps["Ck"] = 6.0

    def is_blocking(self, symbol: str) -> bool:
        return symbol in self.blocking_objects

    def bookshelf_image(self, seed: int, count: int, mask: int | None = None) -> pygame.Surface:
        """A bookshelf with `count` books, cached per (seed, count, mask) — see structure_art.py.
        `mask` (bit i = slot i holds a book) puts each book in its own slot; None = left to right."""
        key = (int(seed), int(count), None if mask is None else int(mask))
        surf = self._bookshelf_cache.get(key)
        if surf is None:
            from dungeonscraft.world.structure_art import bookshelf_image
            surf = self._bookshelf_cache[key] = bookshelf_image(
                self._bookshelf_sheet, self.tile_px, key[0], key[1], key[2])
        return surf

    def image_for(self, symbol: str, t: float = 0.0, frame_override: int | None = None):
        """
        Return the image for `symbol`.

        Two selection modes:
        - frame_override given (an explicit int index): use that frame
          directly, no time math at all. For state-driven objects like a
          lever, where the caller (game_panel._lever_frame) already knows
          exactly which of the 3 frames is correct based on toggle state,
          not elapsed time — passing t here would make it loop forever
          instead of resting on the correct position.
        - frame_override omitted: fall back to `t`-based cycling, exactly
          as before — torch/campfire's continuous flicker is unaffected.

        Every non-animated symbol ignores both `t` and `frame_override`
        and returns its one static image, exactly as before either
        parameter existed.

        "Bk#<seed>#<count>[#<slot mask>]" is a generated bookshelf variant (how many books
        are on the shelf, and in which slots); every other symbol uses the normal lookups below.
        """
        if isinstance(symbol, str) and symbol.startswith("Bk#"):
            try:
                parts = symbol.split("#")
                mask = int(parts[3]) if len(parts) == 4 else None
                if len(parts) not in (3, 4):
                    raise ValueError(symbol)
                return self.bookshelf_image(int(parts[1]), int(parts[2]), mask)
            except (ValueError, TypeError):
                pass
        if symbol == "Lg" and "Lg" not in self._animated_frames:
            symbol = "L"                  # trimmed frames failed to load: the normal torch
        frames = self._animated_frames.get(symbol)
        if frames:
            if frame_override is not None:
                idx = max(0, min(len(frames) - 1, frame_override))
                return frames[idx]
            fps = self._anim_fps.get(symbol, 6.0)
            idx = int(t * fps) % len(frames)
            return frames[idx]
        return self.images.get(symbol)