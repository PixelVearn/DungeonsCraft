from __future__ import annotations
import re
from bisect import bisect_right
from contextlib import contextmanager
import pygame
from dungeonscraft.core.spatial import window_items
from dungeonscraft.world.composting import COMPOSTER_SYMBOLS
from dungeonscraft.world import furniture
from dungeonscraft.entities.pathfinding import inflate_blocked
from dungeonscraft.rendering import shadow
from dungeonscraft.rendering.wall_autotile import WallAutotiler, SIDE_OFFSETS, DIAG_OFFSETS
from dungeonscraft.rendering.shore_autotile import LIQUID_CHARS, style_of, liquid_variant
from dungeonscraft.liquids.water import GROUND as _FLOOR_CHARS   # bare floors a liquid can flood

# ── Wall fusing (see wall_autotile.py) ─────────────────────────────────
# Touching walls of the same material lose the light edge frame between
# them, so a block of wall reads as ONE solid mass with the light outline
# only on the outside. Set to True to also fuse across materials (e.g. a
# rock wall touching a stone wall) — left False so the boundary between two
# different materials stays clearly marked.
FUSE_ACROSS_MATERIALS = True    # EXPERIMENT: all wall types blend together. Set back to False to restore separate materials.

# Placed wall OBJECTS (sandbox) -> wall sprite
_WALL_OBJECT_SPRITE = {"Wr": "rock", "Ws": "stone", "Ww": "wood", "Wm": "smooth", "Wq": "nethersmooth", "Wo": "obsidian",
                       "Wn": "crimson", "Wk": "netherrock", "Wf": "fortress"}
# Map-tile characters that are walls (besides "#", whose material depends on
# the depth / nearby wood floor — see _local_wall_type) -> wall sprite
_WALL_CHAR_SPRITE = {"S": "stone", "g": "gold", "i": "iron", "b": "coal", "Q": "obsidian"}

_NEIGHBOUR_OFFSETS = SIDE_OFFSETS + DIAG_OFFSETS

# Neighbour order the shore autotiler expects: N, E, S, W, NE, SE, SW, NW
_SHORE_OFFSETS = ((0, -1), (1, 0), (0, 1), (-1, 0),
                  (1, -1), (1, 1), (-1, 1), (-1, -1))
_MISSING = object()
# One horizontal run of OPEN tiles in a row of the 0/1 grid built by WorldMap._ensure_components.
_OPEN_RUN = re.compile(rb"0+")

# ---------------------------------------------------------------------------
# Static tile-layer cache
# ---------------------------------------------------------------------------
# Ground / wall tiles almost never change, yet draw() used to re-blit every
# visible tile (~1000 blits at 1080p) every single frame. Now they are painted
# once into a larger off-screen "layer" and each frame just copies the visible
# window out of it with ONE blit. Objects, torches, levers, furnaces ... are
# animated / state-driven, so they are still drawn live, on top, every frame.
#
# The old draw-everything-every-frame code is kept as WorldMap._draw_uncached
# (used as the fallback and as the reference in tests).
# Set TILE_LAYER_CACHE = False to go back to the old behaviour entirely.
TILE_LAYER_CACHE = True
_LAYER_MARGIN = 3                        # extra tiles cached around the screen, each side
_LAYER_MAX_BYTES = 400 * 1024 * 1024     # safety: never allocate a bigger layer than this


class _TileLayer:
    """Pre-rendered ground/wall tiles for a window of the map (tile coords)."""
    __slots__ = ("surf", "tx0", "ty0", "n_cols", "n_rows", "key", "gen",
                 "tileset", "autotiler", "row_refs", "nrows", "wall_sig")


class WorldMap:
    # >0 while inside batched_rebuild(): rebuild_blocked() calls are collected and run ONCE at the end.
    _rebuild_batch = 0
    _rebuild_pending = False

    def __init__(self, rows, tile_size, solid_tiles, inflate_margin=1, objects=None, wall_torches=None):
        self.rows = rows
        self.tile_size = tile_size
        self.solid_tiles = solid_tiles
        self.objects = objects or {}
        # Torches mounted on a wall — see ChunkData.wall_torches. Kept as
        # a separate dict so breaking a torch never touches the wall
        # underneath it, and vice versa. Never added to blocking_objects:
        # a torch, wall-mounted or not, never blocks movement.
        self.wall_torches = wall_torches or {}
        self.h = len(rows)
        self.w = len(rows[0]) if self.h > 0 else 0
        self.inflate_margin = inflate_margin
        # Draw walls with their touching edges fused together (cheap: the
        # result is cached per tile and cleared whenever a tile or object
        # changes — see _invalidate_wall_cache).
        self.fuse_walls = True
        # Optional callable (local_tx, local_ty) -> stable world (wx, wy). Set by
        # game_panel. Wall crack seams pick their look from a hash of the tile's
        # position; hashing the LOCAL coords made every wall change its cracks
        # whenever the 3x3 viewport re-centred on a new chunk.
        self.abs_pos_fn = None
        # Water (see water.py): flooded holes + cells whose fill splash is still playing.
        self.flow = {}
        self.water_hold = set()
        # Lava (see lava.py): flooded holes {(x, y): level}.  "A" tiles are lava sources.
        self.lava_flow = {}
        # Sources the player poured on bare FLOOR (they flow over floors; see water.flood).
        self.liquid_src = set()
        self._water_dirty = []
        self._wall_cache_owner = None
        self._invalidate_wall_cache()
        # Wall objects are solid — "#" map tile + Wr/Ws/Ww placed objects.
        # Tc/Fu/An (Crafting Table / Furnace / Anvil) are placed stations —
        # solid, same as a chest. F (wooden fence), Sf (stone fence) and
        # Smf (smooth stone fence) and K (campfire) are solid too.
        # "Sg" (free-standing sign) is ALSO solid — a deliberate departure
        # from real Minecraft (vanilla signs have no collision at all) —
        # see game_panel.py's sign placement code for why. "Sw" (the
        # wall-mounted sign variant, stored in wall_torches rather than
        # here) is intentionally absent: the wall it's mounted on is
        # already solid, same reasoning that already keeps "L" (torch)
        # and "Lv" (lever) out of this set.
        self.blocking_objects = {"h", "Le", "T", "Tn", "Wn", "Wk", "Wf", "|", "Cd", "Fd", "Nd", "c", "C", "cm", "cs", "ct", "Wr", "Ws", "Ww", "Wm", "Wq", "Wo", "Tc", "Fu", "An", "En", "Id", "F", "Sf", "Smf", "Nf", "Ff", "Qf", "K", "Bd", "Sg", "Ck", "Co", "Bk"} | set(COMPOSTER_SYMBOLS) | set(furniture.BLOCKING_FURNITURE)
        # Solid objects you can still SEE through (a fence is just bars): line of sight ignores
        # them (see pathfinding.has_line_of_sight / SEE_THROUGH); walking is still blocked.
        self.see_through_objects = {"F", "Sf", "Smf", "Nf", "Ff", "Qf"}
        self.see_through: frozenset = frozenset()
        # Solid BODIES that are not tiles (right now: parked / rolling minecarts), as pixel rects in
        # the same space as the tiles. game_panel refreshes the list every frame. Because every
        # mover (player, monsters, villagers, animals, knockback, swimming) already asks
        # colliders_for_rect, one list here makes the cart solid for all of them.
        self.dynamic_solids: list = []
        self.rebuild_blocked()

    def set_tile(self, tx: int, ty: int, new_char: str):
        """
        Replace the tile character at (tx, ty) with new_char.
        Rows are plain strings (immutable), so this rebuilds the row.
        Caller is responsible for calling rebuild_blocked() afterward.
        """
        if not (0 <= ty < self.h and 0 <= tx < self.w):
            return
        row = self.rows[ty]
        self.rows[ty] = row[:tx] + new_char + row[tx + 1:]
        self._invalidate_wall_cache()

    def mark_water_dirty(self, cells):
        """Water look changed on these cells (flooded / drained / splash done):
        repaint them in the cached tile layer."""
        self._water_dirty.extend(cells)
        # a flooded floor tile also changes the shore bands of the liquid tiles around it
        self._water_dirty.extend((x + dx, y + dy) for (x, y) in cells
                                 for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1),
                                                (1, 1), (1, -1), (-1, 1), (-1, -1)))
        self._invalidate_wall_cache()

    def rebuild_blocked(self):
        if self._rebuild_batch:             # inside batched_rebuild(): do it once, at the end
            self._rebuild_pending = True
            return
        self._rebuild_blocked_now()

    @contextmanager
    def batched_rebuild(self):
        """Run several rebuild_blocked() calls as ONE.

        A chunk shift used to rebuild the collision sets three times in a row (the shift itself,
        then water.adopt, then lava.adopt), and only the last result was ever used. Inside this
        block the calls are just remembered; when the block ends the rebuild runs once, with the
        final rows / objects / water / lava, i.e. exactly what the last of the old calls saw.
        Nothing inside the block may READ raw_blocked / inflated_blocked / same_component."""
        self._rebuild_batch += 1
        try:
            yield self
        finally:
            self._rebuild_batch -= 1
            if self._rebuild_batch == 0 and self._rebuild_pending:
                self._rebuild_pending = False
                self._rebuild_blocked_now()

    def _rebuild_blocked_now(self):
        solid = self.solid_tiles
        w = self.w
        flow = self.flow
        # Water is SWIMMABLE, not a wall (see swim.py): a "~" source and a flooded
        # hole are left out here; only DRY holes (pits) stay solid.
        lava_flow = self.lava_flow
        base: set[tuple[int, int]] = {
            (tx, ty)
            for ty, row in enumerate(self.rows)
            for tx, ch in enumerate(row[:w])
            if ch in solid and ch != "~" and not (ch == "H" and ((tx, ty) in flow or (tx, ty) in lava_flow))
        }
        # Lava can be waded into (it hurts, see lava.py) but it is no walkway: for the AI
        # (pathfinding / line of sight / spawning) a lava tile is a wall, so mobs never
        # walk into it on purpose -- and the inflate margin keeps them a tile away.
        for ty, row in enumerate(self.rows):
            x = row.find("A")
            while 0 <= x < w:
                base.add((x, ty))
                x = row.find("A", x + 1)
        base.update(lava_flow)
        see = set()
        for (tx, ty), obj in self.objects.items():
            if obj in self.blocking_objects:
                base.add((tx, ty))
                if obj in self.see_through_objects:
                    see.add((tx, ty))
        # a fence tile that sits on a solid map tile (wall) stays opaque
        self.see_through = frozenset(t for t in see if not (0 <= t[1] < self.h and 0 <= t[0] < self.w
                                                            and self.rows[t[1]][t[0]] in solid))
        self.raw_blocked      = frozenset(base)
        self.inflated_blocked = inflate_blocked(base, self.w, self.h, margin=self.inflate_margin)
        # Invalidate the cached reachability components (see
        # _ensure_components / same_component below) — any block placed
        # or broken can merge or split regions, so the previous
        # partition can no longer be trusted. Recomputed lazily, once,
        # the next time same_component() is actually asked a question,
        # rather than eagerly here on every single tile edit.
        self._component_ids = None
        # Walls may have been placed/broken -> neighbours' fused edges change.
        self._invalidate_wall_cache()

    @property
    def pixel_width(self):  return self.w * self.tile_size
    @property
    def pixel_height(self): return self.h * self.tile_size

    # --- collision queries ---

    def is_blocked_tile(self, tx: int, ty: int) -> bool:
        return (tx, ty) in self.inflated_blocked

    def is_wall_tile(self, tx: int, ty: int) -> bool:
        return (tx, ty) in self.raw_blocked

    def is_wall_face(self, tx: int, ty: int) -> bool:
        """Is this tile drawn as a WALL (map walls, ores, placed wall blocks)? Used to keep
        flat ground marks such as entity shadows off wall faces."""
        if not (0 <= tx < self.w and 0 <= ty < self.h):
            return False
        return (self.objects.get((tx, ty)) in _WALL_OBJECT_SPRITE
                or self.rows[ty][tx] == "#" or self.rows[ty][tx] in _WALL_CHAR_SPRITE)

    def is_water_tile(self, tx: int, ty: int) -> bool:
        """Swimmable water: a "~" source, or a hole that is flooded right now.
        (A dry hole is a pit -- solid, see colliders_for_rect.)"""
        if not (0 <= tx < self.w and 0 <= ty < self.h):
            return False
        ch = self.rows[ty][tx]
        return ch == "~" or ((ch == "H" or ch in _FLOOR_CHARS) and (tx, ty) in self.flow)

    def is_lava_tile(self, tx: int, ty: int) -> bool:
        """Lava: an "A" source, or a hole that lava has flooded right now."""
        if not (0 <= tx < self.w and 0 <= ty < self.h):
            return False
        ch = self.rows[ty][tx]
        return ch == "A" or ((ch == "H" or ch in _FLOOR_CHARS) and (tx, ty) in self.lava_flow)

    # --- shared reachability (connected components) ---
    #
    # Used by monster AI to answer "can anything possibly reach the
    # player from here?" in O(1) once computed, instead of every
    # chasing monster individually running a full A* search just to
    # discover the same shared answer (e.g. "no, the player's pocket is
    # completely sealed off"). One flood-fill over the whole map — done
    # once, only when the wall layout actually changes, not once per
    # monster per repath cycle — replaces N independent expensive
    # searches with one shared lookup table plus O(1) checks.
    #
    # The adjacency used here — 8-directional, with the same
    # no-corner-cutting rule (a diagonal needs both flanks open) — is deliberately identical to
    # astar()'s own neighbor rules in pathfinding.py. That equivalence
    # is what makes this safe: "same component" and "astar could find a
    # path" are always the same answer, so this never tells a monster
    # something is unreachable when a real path actually exists — it
    # only skips proving something that's already certain. Monsters
    # don't get any worse at finding you; they just stop wasting frames
    # re-proving the same dead end.
    # Implementation note: a diagonal step is only allowed when BOTH side tiles are open, and then
    # those two side tiles already join the two cells with plain up/down/left/right steps. So
    # "astar can find a path" is exactly 4-connectivity, and the labelling below works on whole
    # horizontal RUNS of open tiles instead of one tile at a time. Same answers as the old
    # tile-by-tile 8-direction flood fill (checked against it on random and real generated maps),
    # but several times faster, and it grows with the number of runs, not the number of tiles.

    def _ensure_components(self):
        if self._component_ids is not None:
            return
        w, h = self.w, self.h
        grid = bytearray(b"0") * (w * h)            # b"0" = open, b"1" = blocked
        for (x, y) in self.raw_blocked:
            if 0 <= x < w and 0 <= y < h:
                grid[y * w + x] = 49
        parent: list[int] = []                      # union-find over runs

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        row_starts, row_ends, row_runs = [], [], []
        prev_s = prev_e = prev_i = ()
        finditer = _OPEN_RUN.finditer
        for y in range(h):
            off = y * w
            s_l, e_l, i_l = [], [], []
            for m in finditer(grid, off, off + w):
                s_l.append(m.start() - off)
                e_l.append(m.end() - off)           # exclusive
                i_l.append(len(parent))
                parent.append(len(parent))
            # join each run to the runs of the row above that it overlaps (two-pointer sweep)
            a = b = 0
            na, nb = len(prev_s), len(s_l)
            while a < na and b < nb:
                if prev_s[a] < e_l[b] and s_l[b] < prev_e[a]:
                    root_a, root_b = find(prev_i[a]), find(i_l[b])
                    if root_a != root_b:
                        parent[root_b] = root_a
                if prev_e[a] <= e_l[b]:
                    a += 1
                else:
                    b += 1
            row_starts.append(s_l)
            row_ends.append(e_l)
            row_runs.append(i_l)
            prev_s, prev_e, prev_i = s_l, e_l, i_l
        row_comp = [[find(i) for i in ids] for ids in row_runs]
        self._component_ids = (row_starts, row_ends, row_comp)

    def same_component(self, a: tuple[int, int], b: tuple[int, int]) -> bool:
        """True only if a real path could possibly exist between tiles a
        and b given the CURRENT wall layout — a cheap lookup after the
        first call following any wall change. False for a blocked or
        out-of-bounds tile on either end (nothing off the walkable grid
        belongs to a component)."""
        self._ensure_components()
        ax, ay = a
        bx, by = b
        if not (0 <= ax < self.w and 0 <= ay < self.h and 0 <= bx < self.w and 0 <= by < self.h):
            return False
        starts, ends, comps = self._component_ids
        i = bisect_right(starts[ay], ax) - 1        # the run of row ay that could hold ax
        if i < 0 or ax >= ends[ay][i]:
            return False                            # ax is blocked
        j = bisect_right(starts[by], bx) - 1
        if j < 0 or bx >= ends[by][j]:
            return False
        return comps[ay][i] == comps[by][j]

    def colliders_for_rect(self, r: pygame.Rect) -> list[pygame.Rect]:
        left   = max(0, r.left   // self.tile_size)
        right  = min(self.w - 1, (r.right  - 1) // self.tile_size)
        top    = max(0, r.top    // self.tile_size)
        bottom = min(self.h - 1, (r.bottom - 1) // self.tile_size)
        cols = []
        for ty in range(top, bottom + 1):
            for tx in range(left, right + 1):
                ch = self.rows[ty][tx]
                # Water (source or flooded hole) is swimmable: it never blocks.
                if ch in self.solid_tiles and not (
                        ch == "~" or (ch == "H" and ((tx, ty) in self.flow
                                                     or (tx, ty) in self.lava_flow))):
                    cols.append(pygame.Rect(
                        tx * self.tile_size, ty * self.tile_size,
                        self.tile_size, self.tile_size))
                elif (tx, ty) in self.objects and self.objects[(tx, ty)] in self.blocking_objects:
                    cols.append(pygame.Rect(
                        tx * self.tile_size, ty * self.tile_size,
                        self.tile_size, self.tile_size))
        if self.dynamic_solids:
            for body in self.dynamic_solids:
                if body.colliderect(r):
                    cols.append(body)
        return cols

    def raw_colliders_for_rect(self, r: pygame.Rect) -> list[pygame.Rect]:
        return self.colliders_for_rect(r)

    # --- wall-type helper for renderer ---

    def _local_wall_type(self, tx: int, ty: int, default_wall: str) -> str:
        """Return 'wood' if a wood-floor tile (N) is adjacent (including
        diagonally, so the CORNER walls of a fully-enclosed wood room
        read as wood too, not just the four edge-facing walls), else
        default."""
        for dx, dy in ((0, 1), (0, -1), (1, 0), (-1, 0),
                       (1, 1), (1, -1), (-1, 1), (-1, -1)):
            nx, ny = tx + dx, ty + dy
            if 0 <= nx < self.w and 0 <= ny < self.h and self.rows[ny][nx] == "N":
                return "wood"
        return default_wall

    # --- wall fusing ---

    def _invalidate_wall_cache(self):
        self._wall_sprite_cache = {}
        self._wall_surf_cache = {}
        self._shore_wall_style_cache = {}
        # Anything that changes which sprite a tile gets also makes the cached
        # tile layer stale (it is repainted on the next draw).
        self._layer_gen = getattr(self, "_layer_gen", 0) + 1
        if not hasattr(self, "_layer"):
            self._layer = None

    def _wall_sprite(self, tx: int, ty: int, default_wall: str):
        """Sprite id ('rock'/'stone'/'wood'/'gold'/'iron'/'coal') of the wall
        at (tx, ty), or None if that tile isn't a wall (or is off the map)."""
        if not (0 <= tx < self.w and 0 <= ty < self.h):
            return None
        key = (tx, ty)
        hit = self._wall_sprite_cache.get(key, _MISSING)
        if hit is not _MISSING:
            return hit
        sid = _WALL_OBJECT_SPRITE.get(self.objects.get(key))
        if sid is None:
            ch = self.rows[ty][tx]
            if ch == "#":
                sid = self._local_wall_type(tx, ty, default_wall)
                if not WallAutotiler.known(sid):
                    sid = "rock"
            else:
                sid = _WALL_CHAR_SPRITE.get(ch)
        self._wall_sprite_cache[key] = sid
        return sid

    def _fused_wall_surface(self, tx: int, ty: int, default_wall: str, autotiler):
        """The wall sprite for (tx, ty) with its light edge frame blended away
        on every side that touches a wall of the same material, or None if
        (tx, ty) isn't a wall. Cached per tile."""
        key = (tx, ty)
        hit = self._wall_surf_cache.get(key, _MISSING)
        if hit is not _MISSING:
            return hit
        sid = self._wall_sprite(tx, ty, default_wall)
        if sid is None:
            surf = None
        else:
            material = WallAutotiler.material_of(sid)
            mask = 0
            for bit, dx, dy in _NEIGHBOUR_OFFSETS:
                nsid = self._wall_sprite(tx + dx, ty + dy, default_wall)
                if nsid is not None and (
                        FUSE_ACROSS_MATERIALS
                        or WallAutotiler.material_of(nsid) == material):
                    mask |= bit
            pos = (tx, ty)
            if self.abs_pos_fn is not None:
                pos = self.abs_pos_fn(tx, ty)   # stable across chunk/viewport shifts
            tiler = autotiler
            if self.objects.get(key) in _WALL_OBJECT_SPRITE:
                # a wall the player PLACED keeps its normal art even in Netherfall (recoloured sheet)
                tiler = getattr(autotiler, "placed_twin", None) or autotiler
            surf = tiler.variant(sid, mask, pos)
        self._wall_surf_cache[key] = surf
        return surf

    # --- shores (water + holes) ---

    def eff_char(self, tx: int, ty: int) -> str:
        """The tile char as it LOOKS: a floor tile that flowing water / lava covers counts as
        that liquid (so neighbours draw no shore band against it)."""
        ch = self.rows[ty][tx]
        if ch in _FLOOR_CHARS:
            if (tx, ty) in self.flow:
                return "~"
            if (tx, ty) in self.lava_flow:
                return "A"
        return ch

    def is_flat_liquid(self, tx: int, ty: int) -> bool:
        """Liquid lying on bare FLOOR (a bucket poured on the ground, or water / lava that
        flowed over it).  It is a puddle, not a hole filled with liquid, so it is drawn flat:
        no shore bands (see shore_styles)."""
        if not (0 <= tx < self.w and 0 <= ty < self.h):
            return False
        ch = self.rows[ty][tx]
        if ch in _FLOOR_CHARS:
            return (tx, ty) in self.flow or (tx, ty) in self.lava_flow
        return ch in ("~", "A") and (tx, ty) in self.liquid_src

    def _ground_surface(self, tx: int, ty: int, ch: str, tileset):
        """Surface for a plain ground tile. Water ("~") and holes ("H") are
        drawn together with a shore band on every side that touches land,
        each band in the ground type of the neighbour on that side (grass,
        dirt, road, sand...) — see shore_autotile.py. Everything else is just
        its flat tile image."""
        if ch in furniture.CARPET_CHARS:             # a carpet: floor + the piece its neighbours call for
            art = getattr(tileset, "carpet_art", None)
            if art is not None:
                return art.tile(ch, furniture.carpet_piece(self.rows, tx, ty))
            return tileset.image_for(furniture.carpet_floor_under(ch))
        if ch in _FLOOR_CHARS:                       # floor under flowing water / lava
            ch = self.eff_char(tx, ty)
        if ch in LIQUID_CHARS:
            # A flooded hole looks like water; a source whose splash is still
            # playing looks like the empty pit underneath it.
            if ch == "H" and (tx, ty) in self.flow and (tx, ty) not in self.water_hold:
                ch = "~"
            elif ch == "~" and (tx, ty) in self.water_hold:
                ch = "H"
            elif ch == "H" and (tx, ty) in self.lava_flow:
                ch = "A"            # a hole lava has flooded looks like lava
            shore = getattr(tileset, "shore_autotiler", None)
            if shore is not None:
                rows = self.rows
                w, h = self.w, self.h
                styles = self.shore_styles(tx, ty)
                sides = [self.eff_char(tx + dx, ty + dy)
                         for dx, dy in _SHORE_OFFSETS[:4]
                         if 0 <= tx + dx < w and 0 <= ty + dy < h]
                return shore.tile(liquid_variant(ch, sides), styles)
        return tileset.image_for(ch)

    def _shore_style_for_wall(self, tx: int, ty: int):
        """Ground style to paint in a shore band next to a rock/wall tile (#).

        Generated rocks overwrite the ground tile, so they have no ground style
        of their own.  Infer the ground they stand on from the terrain around
        their connected rock blob — preferring ground that itself touches a
        liquid (the sand of a beach, the grass around a lake) — so a rock on
        the shore does not leave the water next to it with no shore band."""
        key = (tx, ty)
        cache = getattr(self, "_shore_wall_style_cache", None)
        if cache is None:
            cache = self._shore_wall_style_cache = {}
        if key in cache:
            return cache[key]
        rows, w, h = self.rows, self.w, self.h
        if not (0 <= tx < w and 0 <= ty < h) or rows[ty][tx] != "#" \
                or tx in (0, w - 1) or ty in (0, h - 1):
            cache[key] = None
            return None

        seen = {key}
        queue = [key]
        qi = 0
        ground_seen: set[tuple[int, int]] = set()
        preferred: dict[str, int] = {}
        fallback = None
        while qi < len(queue) and len(seen) <= 64:
            cx, cy = queue[qi]
            qi += 1
            for dx, dy in _SHORE_OFFSETS:
                nx, ny = cx + dx, cy + dy
                if not (0 <= nx < w and 0 <= ny < h):
                    continue
                ch = self.eff_char(nx, ny)
                if ch == "#":
                    if (nx, ny) in seen or nx in (0, w - 1) or ny in (0, h - 1):
                        continue
                    seen.add((nx, ny))
                    queue.append((nx, ny))
                    continue
                if (nx, ny) in ground_seen:
                    continue
                ground_seen.add((nx, ny))
                style = style_of(ch)
                if style is None:
                    continue
                if fallback is None:
                    fallback = style
                touches_liquid = any(
                    0 <= nx + sx < w and 0 <= ny + sy < h
                    and self.eff_char(nx + sx, ny + sy) in LIQUID_CHARS
                    for sx, sy in _SHORE_OFFSETS[:4])
                if touches_liquid:
                    preferred[style] = preferred.get(style, 0) + 1
        result = (max(preferred, key=preferred.get) if preferred else fallback)
        cache[key] = result
        return result

    def shore_styles(self, tx: int, ty: int) -> list:
        """Ground style (grass / dirt / ... or None) of the 8 neighbours of a
        liquid cell, in the order N, E, S, W, NE, SE, SW, NW.  Together with
        the liquid char this is the exact key the shore tile is built from."""
        rows = self.rows
        w, h = self.w, self.h
        if self.is_flat_liquid(tx, ty):         # a puddle on the floor has no shore at all
            return [None] * 8
        styles = []
        for dx, dy in _SHORE_OFFSETS:
            nx, ny = tx + dx, ty + dy
            # The outermost ring of a stitched viewport is filler, not
            # real ground — never draw a shore against it.
            if 0 < nx < w - 1 and 0 < ny < h - 1:
                ch = self.eff_char(nx, ny)
                style = style_of(ch)
                if style is None and ch == "#":
                    style = self._shore_style_for_wall(nx, ny)
                styles.append(style)
            else:
                styles.append(None)
        # A corner nub only exists to join the shore bands of two neighbouring liquid cells.
        # Next to a flat puddle (flooded floor) there is no band to join, so the nub would
        # float alone in the water: drop it.
        for diag, (sa, sb) in ((4, (0, 1)), (5, (2, 1)), (6, (2, 3)), (7, (0, 3))):
            if styles[diag]:
                for side in (sa, sb):
                    dx, dy = _SHORE_OFFSETS[side]
                    if self.is_flat_liquid(tx + dx, ty + dy):
                        styles[diag] = None
                        break
        return styles

    # --- draw ---

    # ---- tile layer helpers ----

    def _layer_rows_unchanged(self, L) -> bool:
        """Safety net: True if no map row has been replaced since the layer was
        painted (rows are immutable strings, so identity == unchanged). Catches
        any edit that forgot to call _invalidate_wall_cache()."""
        rows = self.rows
        if len(rows) != L.nrows:
            return False
        for ty, s in L.row_refs:
            if rows[ty] is not s:
                return False
        return True

    def _wall_object_sig(self):
        """Which placed wall objects (Wr/Ws/Ww/Wm) exist where. Together with the
        map rows this is everything the painted ground/wall pixels depend on."""
        return frozenset((pos, o) for pos, o in self.objects.items()
                         if o in _WALL_OBJECT_SPRITE)

    def _layer_revalidate(self, L, tileset, wall_type, autotiler, fuse) -> bool:
        """The world's caches were invalidated and/or a map row was replaced.
        Work out WHAT actually changed and patch just that, instead of
        repainting the whole layer:
          - a door opened / a sapling grew (objects only)  -> nothing to repaint
          - set_tile() edits (mining, placing, grass...)   -> repaint a 5x5 patch
            around each changed tile (a wall's look depends on its neighbours)
        Returns False if the change is too big / unexplained -> full repaint."""
        rows = self.rows
        wd, self._water_dirty = self._water_dirty, []
        if len(rows) != L.nrows:
            return False
        changed = []
        rows_replaced = 0
        for ty, old in L.row_refs:
            new = rows[ty]
            if new is old:
                continue
            rows_replaced += 1
            if rows_replaced > 8 or len(new) != len(old):
                return False                       # e.g. a viewport shift
            if new != old:
                for tx, (a, b) in enumerate(zip(old, new)):
                    if a != b:
                        changed.append((tx, ty))
                if len(changed) > 64:
                    return False
        sig = self._wall_object_sig()
        if sig != L.wall_sig:
            changed.extend(pos for pos, _ in (sig ^ L.wall_sig))
            if len(changed) > 64:
                return False
        for tx, ty in set(changed):
            self._paint_layer(L, tx - 2, tx + 3, ty - 2, ty + 3,
                              tileset, wall_type, autotiler, fuse)
        # liquid look changed: just those cells (their neighbours are already in the list),
        # one tile each -- a big flood no longer repaints thousands of tiles per step
        for tx, ty in set(wd) - set(changed):
            self._paint_layer(L, tx, tx + 1, ty, ty + 1, tileset, wall_type, autotiler, fuse)
        L.wall_sig = sig
        L.gen = self._layer_gen
        self._layer_snapshot_rows(L)
        return True

    def _layer_snapshot_rows(self, L):
        rows = self.rows
        lo = max(0, L.ty0 - 1)                       # +-1: wall type looks at neighbours
        hi = min(len(rows), L.ty0 + L.n_rows + 1)
        L.row_refs = [(ty, rows[ty]) for ty in range(lo, hi)]
        L.nrows = len(rows)

    def _paint_layer(self, L, tx_from, tx_to, ty_from, ty_to,
                     tileset, wall_type, autotiler, fuse):
        """Repaint tiles [tx_from, tx_to) x [ty_from, ty_to) of the layer from
        scratch (cleared to black first, exactly like the screen is before the
        old per-frame draw). Same per-tile logic as _draw_uncached."""
        ts = self.tile_size
        surf = L.surf
        fx0, fx1 = max(tx_from, L.tx0), min(tx_to, L.tx0 + L.n_cols)
        fy0, fy1 = max(ty_from, L.ty0), min(ty_to, L.ty0 + L.n_rows)
        if fx1 <= fx0 or fy1 <= fy0:
            return
        surf.fill((0, 0, 0), ((fx0 - L.tx0) * ts, (fy0 - L.ty0) * ts,
                              (fx1 - fx0) * ts, (fy1 - fy0) * ts))
        rows = self.rows
        fused = self._fused_wall_surface
        x_lo, x_hi = max(fx0, 0), min(fx1, self.w)
        for ty in range(max(fy0, 0), min(fy1, self.h)):
            row = rows[ty]
            y = (ty - L.ty0) * ts
            for tx in range(x_lo, x_hi):
                ch = row[tx]
                x = (tx - L.tx0) * ts
                wall_surf = fused(tx, ty, wall_type, autotiler) if fuse else None
                if wall_surf is not None:
                    surf.blit(wall_surf, (x, y))
                elif ch == "#":
                    lwt = self._local_wall_type(tx, ty, wall_type)
                    surf.blit(tileset.get_wall_tile(lwt), (x, y))
                elif ch == "S":
                    surf.blit(tileset.get_wall_tile("stone"), (x, y))
                else:
                    surf.blit(self._ground_surface(tx, ty, ch, tileset), (x, y))

    def _layer_rebuild(self, screen, key, n_cols, n_rows, vis_tx0, vis_tx1, vis_ty0, vis_ty1,
                       tileset, wall_type, autotiler, fuse):
        """Paint the whole layer window from scratch. Returns the layer, or
        None if it would be unreasonably large (caller falls back)."""
        ts = self.tile_size
        w_px, h_px = n_cols * ts, n_rows * ts
        if w_px * h_px * max(1, screen.get_bytesize()) > _LAYER_MAX_BYTES:
            self._layer = None
            return None
        old = self._layer
        if old is not None and old.surf.get_size() == (w_px, h_px) and old.key == key:
            surf = old.surf                           # reuse the big allocation
        else:
            surf = pygame.Surface((w_px, h_px), 0, screen)   # same pixel format as the screen
        L = _TileLayer()
        L.surf, L.key, L.gen = surf, key, self._layer_gen
        L.tileset, L.autotiler = tileset, autotiler
        L.n_cols, L.n_rows = n_cols, n_rows
        L.tx0 = vis_tx0 - (n_cols - (vis_tx1 - vis_tx0 + 1)) // 2    # centre the view
        L.ty0 = vis_ty0 - (n_rows - (vis_ty1 - vis_ty0 + 1)) // 2
        self._paint_layer(L, L.tx0, L.tx0 + n_cols, L.ty0, L.ty0 + n_rows,
                          tileset, wall_type, autotiler, fuse)
        self._layer_snapshot_rows(L)
        L.wall_sig = self._wall_object_sig()
        self._layer = L
        return L

    def _layer_recentre(self, L, screen, key, vis_tx0, vis_tx1, vis_ty0, vis_ty1,
                        tileset, wall_type, autotiler, fuse):
        """The camera drifted toward the edge of the cached window: slide the
        window (scroll the existing pixels) and paint only the thin new strips."""
        ts = self.tile_size
        ntx0 = vis_tx0 - (L.n_cols - (vis_tx1 - vis_tx0 + 1)) // 2
        nty0 = vis_ty0 - (L.n_rows - (vis_ty1 - vis_ty0 + 1)) // 2
        dxt, dyt = ntx0 - L.tx0, nty0 - L.ty0
        if abs(dxt) >= L.n_cols or abs(dyt) >= L.n_rows:       # big jump: nothing to reuse
            return self._layer_rebuild(screen, key, L.n_cols, L.n_rows,
                                       vis_tx0, vis_tx1, vis_ty0, vis_ty1,
                                       tileset, wall_type, autotiler, fuse)
        otx0, oty0 = L.tx0, L.ty0
        L.surf.scroll(-dxt * ts, -dyt * ts)
        L.tx0, L.ty0 = ntx0, nty0
        args = (tileset, wall_type, autotiler, fuse)
        if dxt > 0:
            self._paint_layer(L, otx0 + L.n_cols, ntx0 + L.n_cols, nty0, nty0 + L.n_rows, *args)
        elif dxt < 0:
            self._paint_layer(L, ntx0, otx0, nty0, nty0 + L.n_rows, *args)
        if dyt > 0:
            self._paint_layer(L, ntx0, ntx0 + L.n_cols, oty0 + L.n_rows, nty0 + L.n_rows, *args)
        elif dyt < 0:
            self._paint_layer(L, ntx0, ntx0 + L.n_cols, nty0, oty0, *args)
        self._layer_snapshot_rows(L)
        return L

    def _draw_cached(self, screen, camera_offset, tileset, object_registry, wall_type,
                     anim_t, lever_frame_fn, symbol_override_fn, bell_frame_fn) -> bool:
        """Tile-layer draw path. Returns False if it can't be used (caller
        then uses the old per-tile path)."""
        ts = self.tile_size
        sw, sh = screen.get_width(), screen.get_height()
        if ts <= 0 or sw <= 0 or sh <= 0:
            return False
        ox, oy = int(camera_offset.x), int(camera_offset.y)

        autotiler = getattr(tileset, "wall_autotiler", None)
        fuse = bool(self.fuse_walls and autotiler is not None and autotiler.ready)
        if fuse and (self._wall_cache_owner is None
                     or self._wall_cache_owner[0] is not autotiler
                     or self._wall_cache_owner[1] != wall_type):
            self._invalidate_wall_cache()
            self._wall_cache_owner = (autotiler, wall_type)

        n_cols = sw // ts + 4 + 2 * _LAYER_MARGIN
        n_rows = sh // ts + 4 + 2 * _LAYER_MARGIN
        vis_tx0, vis_tx1 = ox // ts, (ox + sw) // ts + 1
        vis_ty0, vis_ty1 = oy // ts, (oy + sh) // ts + 1

        key = (ts, wall_type, fuse, sw, sh, screen.get_bitsize(), screen.get_masks())
        L = self._layer
        usable = (L is not None and L.key == key and L.tileset is tileset
                  and L.autotiler is autotiler)
        if usable and (L.gen != self._layer_gen or not self._layer_rows_unchanged(L)):
            usable = self._layer_revalidate(L, tileset, wall_type, autotiler, fuse)
        if not usable:
            L = self._layer_rebuild(screen, key, n_cols, n_rows,
                                    vis_tx0, vis_tx1, vis_ty0, vis_ty1,
                                    tileset, wall_type, autotiler, fuse)
            if L is None:
                return False
        elif not (L.tx0 <= vis_tx0 and vis_tx1 < L.tx0 + L.n_cols
                  and L.ty0 <= vis_ty0 and vis_ty1 < L.ty0 + L.n_rows):
            L = self._layer_recentre(L, screen, key, vis_tx0, vis_tx1, vis_ty0, vis_ty1,
                                     tileset, wall_type, autotiler, fuse)
            if L is None:
                return False

        # ── 1. copy the visible window out of the layer (one big blit) ────
        lw, lh = L.surf.get_size()
        ax, ay = ox - L.tx0 * ts, oy - L.ty0 * ts        # screen origin in layer pixels
        sx0, sy0 = max(0, ax), max(0, ay)
        sx1, sy1 = min(lw, ax + sw), min(lh, ay + sh)
        if sx1 > sx0 and sy1 > sy0:
            screen.blit(L.surf, (sx0 - ax, sy0 - ay), (sx0, sy0, sx1 - sx0, sy1 - sy0))

        # ── 2. objects + wall-mounted things, live, same order as before ──
        start_tx = max(0, ox // ts)
        end_tx   = min(self.w - 1, (ox + sw) // ts + 1)
        start_ty = max(0, oy // ts)
        end_ty   = min(self.h - 1, (oy + sh) // ts + 1)

        if self.objects:
            # Only the tiles on screen are looked at: a city / castle holds thousands of objects
            # but the screen shows a few hundred tiles (see core/spatial.py).
            vis = [(ty, tx, o) for (tx, ty), o
                   in window_items(self.objects, start_tx, end_tx, start_ty, end_ty)]
            vis.sort()
            for ty, tx, obj in vis:
                if (fuse and obj in _WALL_OBJECT_SPRITE
                        and self._fused_wall_surface(tx, ty, wall_type, autotiler) is not None):
                    continue            # already part of the fused wall in the layer
                render_symbol = obj
                if obj in furniture.AUTOTILED_OBJECTS:      # tables join up with their neighbours
                    render_symbol = furniture.render_symbol(self.objects, tx, ty, obj)
                if symbol_override_fn:
                    override = symbol_override_fn(tx, ty, obj)
                    if override is not None:
                        render_symbol = override
                if render_symbol == "L":
                    render_symbol = "Lg"          # torch on the ground: no bottom outline (see object_registry)
                frame_override = lever_frame_fn(tx, ty) if (obj == "Lv" and lever_frame_fn) else None
                img = (object_registry.image_for(render_symbol, anim_t, frame_override) if object_registry else None) \
                      or tileset.image_for("L" if render_symbol == "Lg" else render_symbol)
                if img is not None:
                    screen.blit(img, (tx * ts - ox, ty * ts - oy))

        if self.wall_torches:
            vis = [(ty, tx, o) for (tx, ty), o
                   in window_items(self.wall_torches, start_tx, end_tx, start_ty, end_ty)]
            vis.sort()
            for ty, tx, torch in vis:
                frame_override = lever_frame_fn(tx, ty) if (torch == "Lv" and lever_frame_fn) else None
                if torch == "Bl" and bell_frame_fn:
                    frame_override = bell_frame_fn(tx, ty)
                timg = (object_registry.image_for(torch, anim_t, frame_override) if object_registry else None) \
                       or tileset.image_for(torch)
                if timg is not None:
                    screen.blit(timg, (tx * ts - ox, ty * ts - oy))
        return True

    def draw(self, screen, camera_offset, tileset, object_registry=None, wall_type="rock",
             anim_t: float = 0.0, lever_frame_fn=None, symbol_override_fn=None,
             bell_frame_fn=None):
        """Draw the visible part of the map. See _draw_uncached for what the
        optional callbacks do. Ground/walls come from a cached tile layer;
        objects and torches are drawn live on top (see TILE_LAYER_CACHE)."""
        shadow.set_wall_test(self.is_wall_face, self.tile_size)   # entities draw right after us
        if TILE_LAYER_CACHE and self._draw_cached(
                screen, camera_offset, tileset, object_registry, wall_type,
                anim_t, lever_frame_fn, symbol_override_fn, bell_frame_fn):
            return
        self._draw_uncached(screen, camera_offset, tileset, object_registry, wall_type,
                            anim_t, lever_frame_fn, symbol_override_fn, bell_frame_fn)

    def _draw_uncached(self, screen, camera_offset, tileset, object_registry=None, wall_type="rock",
             anim_t: float = 0.0, lever_frame_fn=None, symbol_override_fn=None,
             bell_frame_fn=None):
        """
        lever_frame_fn(tx, ty) -> int | None — optional callback that
        returns which of the 3 lever frames (0/1/2) to show at that
        position, based on its actual toggle state (see
        game_panel._lever_frame). A lever is state-driven, not a
        continuous flicker like torch/campfire, so it can't just use
        anim_t the way every other animated symbol does — this is the
        hook that lets game_panel (the only place that knows a given
        lever's on/off state) override the frame for "Lv" specifically,
        leaving every other symbol's anim_t-based cycling untouched.

        symbol_override_fn(tx, ty, symbol) -> str | None — optional
        callback for swapping which SYMBOL (not frame — a different
        sprite entirely) renders at a position, e.g. a furnace showing
        its burning variant while lit vs its idle sprite otherwise (see
        game_panel._furnace_render_symbol). Called for every object/
        wall-torch symbol found; return None to render normally, or a
        different symbol string to substitute. Kept separate from
        lever_frame_fn because this swaps the whole sprite look-up
        target, not which frame of an already-selected animation plays.

        bell_frame_fn(tx, ty) -> int | None — same idea as lever_frame_fn
        but for the wall-mounted bell ("Bl"): 1 = resting (centred), 0/2 = swung left/right
        (see game_panel._bell_frame).
        """
        sw, sh = screen.get_width(), screen.get_height()
        ox, oy = int(camera_offset.x), int(camera_offset.y)

        # Fused walls: cached surfaces are only valid for one tileset (scale)
        # and one default wall type — drop them if either changed.
        autotiler = getattr(tileset, "wall_autotiler", None)
        fuse = bool(self.fuse_walls and autotiler is not None and autotiler.ready)
        if fuse and (self._wall_cache_owner is None
                     or self._wall_cache_owner[0] is not autotiler
                     or self._wall_cache_owner[1] != wall_type):
            self._invalidate_wall_cache()
            self._wall_cache_owner = (autotiler, wall_type)

        start_tx = max(0, ox // self.tile_size)
        end_tx   = min(self.w - 1, (ox + sw) // self.tile_size + 1)
        start_ty = max(0, oy // self.tile_size)
        end_ty   = min(self.h - 1, (oy + sh) // self.tile_size + 1)

        for ty in range(start_ty, end_ty + 1):
            row = self.rows[ty]
            for tx in range(start_tx, end_tx + 1):
                ch = row[tx]
                x = tx * self.tile_size - ox
                y = ty * self.tile_size - oy

                wall_surf = (self._fused_wall_surface(tx, ty, wall_type, autotiler)
                             if fuse else None)
                if wall_surf is not None:
                    # Covers map-tile walls (#, S, ores) AND placed wall
                    # objects (Wr/Ws/Ww/Wm) — all drawn with fused edges.
                    screen.blit(wall_surf, (x, y))
                elif ch == "#":
                    lwt = self._local_wall_type(tx, ty, wall_type)
                    screen.blit(tileset.get_wall_tile(lwt), (x, y))
                elif ch == "S":
                    # Explicit stone patch (deep-dungeon variety) — always
                    # stone, not subject to the depth default or the
                    # wood-floor blend "#" gets.
                    screen.blit(tileset.get_wall_tile("stone"), (x, y))
                else:
                    screen.blit(self._ground_surface(tx, ty, ch, tileset), (x, y))

                obj = self.objects.get((tx, ty))
                if obj is not None and not (wall_surf is not None
                                            and obj in _WALL_OBJECT_SPRITE):
                    render_symbol = obj
                    if obj in furniture.AUTOTILED_OBJECTS:  # tables join up with their neighbours
                        render_symbol = furniture.render_symbol(self.objects, tx, ty, obj)
                    if symbol_override_fn:
                        override = symbol_override_fn(tx, ty, obj)
                        if override is not None:
                            render_symbol = override
                    if render_symbol == "L":
                        render_symbol = "Lg"      # torch on the ground: no bottom outline (see object_registry)
                    frame_override = lever_frame_fn(tx, ty) if (obj == "Lv" and lever_frame_fn) else None
                    img = (object_registry.image_for(render_symbol, anim_t, frame_override) if object_registry else None) \
                          or tileset.image_for("L" if render_symbol == "Lg" else render_symbol)
                    if img is not None:
                        screen.blit(img, (x, y))

                torch = self.wall_torches.get((tx, ty))
                if torch is not None:
                    frame_override = lever_frame_fn(tx, ty) if (torch == "Lv" and lever_frame_fn) else None
                    if torch == "Bl" and bell_frame_fn:
                        frame_override = bell_frame_fn(tx, ty)
                    timg = (object_registry.image_for(torch, anim_t, frame_override) if object_registry else None) \
                           or tileset.image_for(torch)
                    if timg is not None:
                        screen.blit(timg, (x, y))