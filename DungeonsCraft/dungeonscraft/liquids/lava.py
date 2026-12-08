"""
lava.py -- Minecraft-style lava for DungeonsCraft
-------------------------------------------------
Same model as water.py ("a liquid is a hole filled with something"), with the
real Minecraft differences:

    "A"  a lava SOURCE   - a pool tile.  Generated in dungeons (more and bigger
                           pools the deeper you go) and, rarely, in the desert.
                           Also made by pouring a lava bucket into a hole.
                           Persisted as a normal tile edit, so it survives
                           save/load.
    "H"  a hole          - a dug pit.  If lava can reach it, it is FLOODED and
                           counts as flowing lava (derived from the sources,
                           never stored -> it can never go stale in a save).
    "Q"  OBSIDIAN        - what a lava source turns into when water touches it.

Rules (the real ones, flattened to 2D):
  * Lava is SLOW: one flow step every STEP seconds (water: 0.22 s), 6x slower,
    exactly Minecraft's 30-tick vs 5-tick ratio.
  * Lava only travels MAX_FLOW = 3 tiles from a source (Overworld rule; the
    Nether's 7 is not used).
  * NO infinite lava.  Unlike water, two sources never make a third one, so a
    bucket really takes the lava away.
  * WATER + LAVA (the cobblestone generator):
      - water touching a lava SOURCE turns it into OBSIDIAN;
      - water touching FLOWING lava turns that cell into COBBLESTONE;
      - a hole that touches BOTH lava and water hardens into cobblestone.
    The stone is a rock-wall BLOCK sitting in the hole (the hole stays under it), so when
    you mine it the hole is empty again, still touches both liquids, and a new block forms:
    an endless cobblestone generator, exactly like Minecraft's.
    The two liquids never mix: water will not flood a hole next to lava and lava will not
    flood a hole next to water, so water cannot "dive" through a lava channel and turn a
    far-away source into obsidian -- they meet at the border and make stone there.
  * Lava is not a wall: you can walk (wade) into it, very slowly, and it
    hurts (see update_entity).  Mobs treat it as a wall for pathfinding so
    they do not walk into it on purpose.
  * Lava is a light source (level 15, the brightest) -- see lamps().
  * Lava sets neighbouring flammable things (trees, doors, fences, flowers)
    on fire; they burn for a moment and are gone -- see tick_fire().
  * Dropped items that land in lava burn up.

Everything here is engine-agnostic (no sound / particles): update() and
update_entity() hand back plain event tuples and game_panel plays the sounds.
"""
from __future__ import annotations

import random
from bisect import bisect_left, bisect_right
from collections import deque

import pygame

from dungeonscraft.liquids import water, fragile

LAVA = "A"
OBSIDIAN = "Q"
HOLE = "H"
COBBLE = "#"
MAX_FLOW = 3
_N4 = ((1, 0), (-1, 0), (0, 1), (0, -1))
_N8 = _N4 + ((1, 1), (1, -1), (-1, 1), (-1, -1))

# Lava has no spritesheet cell: it is generated from lava_grid() (the sheet cell that
# used to hold it, (12,12), is now the bookshelf).  Obsidian is drawn in Tiles1 (c7,r5);
# lava.paint_art only fills it if that cell is empty.
OBSIDIAN_CELL = (7, 5)

# ── tuning ────────────────────────────────────────────────────────────────
STEP = 1.5                  # seconds per flow step (Minecraft: 1.5 s in the Overworld)
INTERACT_EVERY = 0.25       # how often water<->lava contact is checked
LAVA_SPEED_MULT = 0.35      # walking speed multiplier while in lava
LAVA_CURRENT_PUSH = 0.5      # tiles / second a full-strength lava flow carries you (water: 1.6)
LAVA_HIT_DAMAGE = 2         # HP per hit (player has 10 HP: Minecraft's 4 of 20)
LAVA_HIT_INTERVAL = 0.5     # seconds between hits while standing in lava
LAVA_RING = (255, 226, 120)  # the swimmer's ring: pale gold (the lava itself is orange, so orange vanished)
BURN_SECONDS = 8.0          # how long you keep burning after touching lava
BURN_TICK = 1.5             # seconds between burn damage ticks
BURN_DAMAGE = 1
LAMP_SPACING = 2            # a light only every ~2 tiles inside a big pool (speed)
FIRE_TICK = 1.0             # seconds between fire-spread rolls
# -- floors lava burns ------------------------------------------------------------------------
# Lava lying on a flammable floor burns it down to bare dirt: wood floor "N" burns away,
# grass "." is scorched.  Everything else RESISTS lava -- stone floor "O" (even under a lava
# SOURCE), sand "x", road "9" and dirt "M" are never changed.
FLOOR_BURNS = {"N": "M", ".": "M"}
FLOOR_BURN_CHANCE = 0.35    # per fire tick (1 s), per flammable floor tile that lava lies on

FIRE_IGNITE_CHANCE = 0.50   # chance per roll that a flammable thing touching lava catches fire
                            # (every flammable neighbour rolls on its own: a tree next to lava
                            # is alight within a few seconds, wherever it is in a big pool)
BURN_OUT_TIME = (1.6, 3.2)  # how long a burning object lasts before it is destroyed

# Objects that lava can set on fire (wood things and plants; NOT chests / beds /
# furniture that hold loot or village state).
FLAMMABLE_OBJECTS = frozenset({"T", "|", "D", "F", "Y", "Ww", "Sg",
                               "m1", "m2", "f1", "f2", "f3", "f4"})

ENV = type("LavaEnv", (), {"__repr__": lambda self: "<lava>"})()   # "attacker" for lava damage


# ═══════════════════════════════════════════════════════════════════════════
#  Cell queries (same shape as water.py)
# ═══════════════════════════════════════════════════════════════════════════

def is_source(world, x: int, y: int) -> bool:
    return 0 <= x < world.w and 0 <= y < world.h and world.rows[y][x] == LAVA


def is_flowing(world, x: int, y: int) -> bool:
    return ((x, y) in getattr(world, "lava_flow", ())
            and 0 <= y < world.h and 0 <= x < world.w and world.rows[y][x] in water.FLOODABLE)


def is_lava(world, x: int, y: int) -> bool:
    return is_source(world, x, y) or is_flowing(world, x, y)


def can_pour_into(world, x: int, y: int) -> bool:
    """A lava bucket can go into a hole (dry or flooded by lava) or replace a
    flowing cell -- but never into a hole that holds water or has an object."""
    if not (0 <= x < world.w and 0 <= y < world.h):
        return False
    if world.rows[y][x] != HOLE or water.object_blocks(world, x, y, fragile.lava_destroys()):
        return False
    return not water.is_water(world, x, y)


def _holes(world):
    for y in range(1, world.h - 1):
        row = world.rows[y]
        x = row.find(HOLE, 1)
        while 0 <= x < world.w - 1:
            yield x, y
            x = row.find(HOLE, x + 1)


def _sources(world):
    for y in range(1, world.h - 1):
        row = world.rows[y]
        x = row.find(LAVA, 1)
        while 0 <= x < world.w - 1:
            yield x, y
            x = row.find(LAVA, x + 1)


def _next_to_water(world, x: int, y: int) -> bool:
    wf = getattr(world, "flow", ())
    for dx, dy in _N4:
        nx, ny = x + dx, y + dy
        if (nx, ny) in wf or (0 <= nx < world.w and 0 <= ny < world.h
                              and world.rows[ny][nx] == water.SRC):
            return True
    return False


def compute_target(world) -> dict:
    """Steady-state flow {(x, y): level 1..MAX_FLOW} of every cell lava reaches."""
    objects = world.objects
    water_flow = getattr(world, "flow", {})
    existing = getattr(world, "lava_flow", {})
    open_src = getattr(world, "liquid_src", ())
    kills = fragile.lava_destroys()

    def open_cell(x, y):
        """Lava may flood this cell: no solid block sits in it (a torch / flower / rail is just
        destroyed), water has not got there first,
        and (for a NEW cell) it does not touch water -- they meet as stone instead."""
        obj = objects.get((x, y))
        if (obj is not None and obj not in kills) or (x, y) in water_flow:
            return False
        return (x, y) in existing or not _next_to_water(world, x, y)

    # Most lava (a whole Netherfall's worth) is ringed by lava / rock / floor and has no hole
    # beside it, so test the tile character first and only then the (much dearer) open_cell().
    # open_cell() has no side effects, so the order does not change the result.
    seeds: dict = {}
    rows = world.rows
    gx1, gy1 = world.w - 1, world.h - 1                # water.inside(): 1 <= x < w-1, 1 <= y < h-1
    ground = water.GROUND
    for sx, sy in _sources(world):
        fl = (sx, sy) in open_src                # poured on the floor -> may flow over floors
        for dx, dy in _N4:
            nx, ny = sx + dx, sy + dy
            if not (1 <= nx < gx1 and 1 <= ny < gy1):
                continue
            ch = rows[ny][nx]
            if not (ch == HOLE or (fl and ch in ground)) or not open_cell(nx, ny):
                continue
            seeds[(nx, ny)] = (MAX_FLOW, seeds.get((nx, ny), (0, False))[1] or fl)
    return water.flood(world, seeds, MAX_FLOW, open_cell)


def flow_dir(world, x: int, y: int):
    """Unit step the lava drifts at (x, y) (away from its strongest feeder)."""
    flow = getattr(world, "lava_flow", {})
    lvl = flow.get((x, y), 0)
    if not lvl:
        return (0, 0)
    best, step = lvl, (0, 0)
    for dx, dy in _N4:
        s = MAX_FLOW + 1 if is_source(world, x + dx, y + dy) else flow.get((x + dx, y + dy), 0)
        if s > best:
            best, step = s, (-dx, -dy)
    return step


def _near_water(world, x: int, y: int) -> bool:
    return any(water.is_water(world, x + dx, y + dy) for dx, dy in _N4)


# ═══════════════════════════════════════════════════════════════════════════
#  The simulation
# ═══════════════════════════════════════════════════════════════════════════

class LavaSim:
    def __init__(self):
        self.flow: dict = {}             # flooded holes {(x, y): level}
        self.burning: dict = {}          # {(x, y): seconds left} objects on fire
        self._rows_obj = None
        self._row_refs: list = []
        self._acc = 0.0
        self._acc_i = 0.0
        self._acc_fire = 0.0
        self._destroy = None
        self._dirty = True
        self._obj_n = -1                 # len(world.objects) last seen (a block placed / mined)
        self._clock = 0.0
        self._cells: list | None = None  # every lava cell (sources + flooded holes)
        self._lamps: list | None = None  # thinned-out cells that emit light
        self._plan = None                # overlay draw plan
        self._plan_world = None
        self._ovs: dict = {}             # (nbkey, variant, frame) -> overlay surface
        self._ov_ts = None
        self._specks = None
        self.rng = random.Random(1337)

    # ── public ────────────────────────────────────────────────────────
    def poke(self):
        """Something that might change the flow changed -- re-evaluate soon."""
        self._dirty = True
        self._cells = self._lamps = self._plan = None

    def adopt(self, world):
        """Settle the flow of a freshly built world right now (before drawing)."""
        if world is not None and world.rows is not self._rows_obj:
            self._hard_reset(world)

    @property
    def cells(self) -> list:
        return self._cells or []

    def cells_for(self, world) -> list:
        if self._cells is None and world is not None:
            self._cells = sorted(set(_sources(world)) | set(self.flow))
        return self._cells or []

    def lamps(self, world) -> list:
        """Lava cells that emit light.  A big pool does not need a light per tile:
        a light every LAMP_SPACING tiles lights it just as well and is ~4x cheaper."""
        if self._lamps is None and world is not None:
            picked: list = []
            taken: set = set()
            offs = [(dx, dy) for dx in range(-LAMP_SPACING + 1, LAMP_SPACING)
                    for dy in range(-LAMP_SPACING + 1, LAMP_SPACING)]
            for (x, y) in self.cells_for(world):
                for dx, dy in offs:
                    if (x + dx, y + dy) in taken:
                        break
                else:
                    taken.add((x, y))
                    picked.append((x, y))
            self._lamps = picked
        return self._lamps or []

    def cells_near(self, world, tx: int, ty: int, radius: int) -> list:
        r2 = radius * radius
        cells = self.cells_for(world)               # sorted by (x, y): slice out the x-band first
        lo = bisect_left(cells, (tx - radius, -1))
        hi = bisect_left(cells, (tx + radius + 1, -1))
        return [c for c in cells[lo:hi]
                if (c[0] - tx) ** 2 + (c[1] - ty) ** 2 <= r2]

    def lamps_in_x(self, world, x0: int, x1: int) -> list:
        """The lamps with x0 <= x <= x1 (lamps() is sorted by x), so callers that only care
        about a window do not walk every lamp of a lava-rich map."""
        lamps = self.lamps(world)
        return lamps[bisect_left(lamps, (x0, -10 ** 9)):bisect_right(lamps, (x1, 10 ** 9))]

    def update(self, world, dt: float, convert, place_rock=None, destroy=None) -> list:
        """Advance the lava.  `convert(x, y, ch)` must set + persist a tile.
        `place_rock(x, y)` puts a rock-wall block on a hole (the generator's stone); without
        it the cell is turned into a "#" tile instead.
        Returns events: ("obsidian", x, y) / ("cobble", x, y) when water met lava."""
        events: list = []
        if world is None:
            return events
        self._clock += dt
        if destroy is not None:
            self._destroy = destroy      # callback(x, y, symbol): lava reached a torch / flower / rail
        world.lava_flow = self.flow
        if world.rows is not self._rows_obj:
            self._hard_reset(world)
        elif any(a is not b for a, b in zip(self._row_refs, world.rows)):
            self._row_refs = list(world.rows)
            self._dirty = True
            self._cells = self._lamps = self._plan = None

        n = len(world.objects)           # a block was placed in / mined out of a hole
        if n != self._obj_n:
            self._obj_n = n
            self._dirty = True

        self._acc_i += dt
        if self._acc_i >= INTERACT_EVERY:
            self._acc_i = 0.0
            events += self._interact(world, convert, place_rock)

        self._acc += dt
        if self._acc >= STEP:
            self._acc = 0.0
            if self._dirty:
                self._step(world)
        return events

    def tick_fire(self, world, dt: float) -> list:
        """Fire spread.  Returns [("burnt", x, y, obj)] for objects that finished
        burning (the caller deletes them); `self.burning` holds the ones on fire."""
        out: list = []
        if world is None:
            return out
        for pos in list(self.burning):
            if world.objects.get(pos) not in FLAMMABLE_OBJECTS:
                del self.burning[pos]            # broken / removed meanwhile
                continue
            self.burning[pos] -= dt
            if self.burning[pos] <= 0:
                out.append(("burnt", pos[0], pos[1], world.objects[pos]))
                del self.burning[pos]
        self._acc_fire += dt
        if self._acc_fire >= FIRE_TICK:
            self._acc_fire = 0.0
            # Look at what TOUCHES the lava, not at random lava cells: sampling a few random
            # cells of a big pool and then one random neighbour made a tree beside the lava
            # take minutes to catch (and sometimes never seem to).  Each flammable object next
            # to any lava cell (8 directions) now rolls once per tick.
            objects = world.objects
            touching: set = set()
            # Same set as "every neighbour of every lava cell that holds a flammable object", but
            # found from the other side: there are far fewer flammable objects than lava cells (none
            # at all in most of Netherfall), and walking 4000+ lava cells x 8 neighbours cost ~5 ms.
            flam = [pos for pos, o in objects.items()
                    if o in FLAMMABLE_OBJECTS and pos not in self.burning]
            if flam:
                lava_cells = set(self.cells_for(world))
                for pos in flam:
                    px, py = pos
                    for dx, dy in _N8:
                        if (px + dx, py + dy) in lava_cells:
                            touching.add(pos)
                            break
            for pos in sorted(touching):             # sorted: same seed -> same fires
                if self.rng.random() < FIRE_IGNITE_CHANCE:
                    self.burning[pos] = self.rng.uniform(*BURN_OUT_TIME)
                    out.append(("ignite", pos[0], pos[1], objects[pos]))
            # flammable FLOOR under flowing lava (a lava source only ever sits on a lava tile)
            rows = world.rows
            for (x, y) in sorted(self.flow):
                to = FLOOR_BURNS.get(rows[y][x])
                if to is not None and self.rng.random() < FLOOR_BURN_CHANCE:
                    out.append(("scorch", x, y, to))
        return out

    # ── internals ─────────────────────────────────────────────────────
    def _hard_reset(self, world):
        self._rows_obj = world.rows
        self._row_refs = list(world.rows)
        self.flow.clear()
        self.burning.clear()
        self.flow.update(compute_target(world))        # already settled, no animation
        world.lava_flow = self.flow
        world.mark_water_dirty(list(self.flow))
        world.rebuild_blocked()
        self._dirty = True
        self._cells = self._lamps = self._plan = None

    def _interact(self, world, convert, place_rock=None) -> list:
        """Water meets lava (see the module docstring):
          lava source + water            -> obsidian
          flowing lava + water           -> cobblestone (in that cell)
          a hole touching lava AND water -> cobblestone (the generator's stone)"""
        events: list = []
        changed = False
        # Water is what makes lava do anything here.  With no water source and no flowing water in
        # the map (always the case in Netherfall, and in most dungeons) both loops below find nothing,
        # yet they walk every lava cell -- ~20 ms for a lava-rich Netherfall viewport, 4 times a second.
        if not getattr(world, "flow", None) and not any(water.SRC in row for row in world.rows):
            return events

        def rock(x, y):
            if place_rock is not None:
                place_rock(x, y)             # block on the hole: mine it and it grows back
            else:
                convert(x, y, COBBLE)

        for (x, y) in list(self.cells_for(world)):
            if not _near_water(world, x, y) and not water.is_water(world, x, y):
                continue
            if world.rows[y][x] == LAVA:
                convert(x, y, OBSIDIAN)
                events.append(("obsidian", x, y))
            elif (x, y) in self.flow and world.rows[y][x] in water.FLOODABLE:
                rock(x, y)
                self.flow.pop((x, y), None)
                events.append(("cobble", x, y))
            else:
                continue
            changed = True

        # a free hole that touches lava on one side and water on another hardens into stone
        done: set = set()
        for (x, y) in list(self.cells_for(world)):
            if not is_lava(world, x, y):
                continue
            for dx, dy in _N4:
                nx, ny = x + dx, y + dy
                if ((nx, ny) in done or not water.inside(world, nx, ny)
                        or world.rows[ny][nx] not in water.FLOODABLE or (nx, ny) in world.objects
                        or is_lava(world, nx, ny) or water.is_water(world, nx, ny)):
                    continue
                if _near_water(world, nx, ny):
                    done.add((nx, ny))
                    rock(nx, ny)
                    events.append(("cobble", nx, ny))
                    changed = True

        if changed:
            self._row_refs = list(world.rows)
            self._cells = self._lamps = self._plan = None
            self._dirty = True
            world.rebuild_blocked()
        return events

    def _step(self, world):
        target = compute_target(world)
        pond = getattr(target, "pond", ())
        changed: list = []
        before = dict(self.flow)                 # feed from the PREVIOUS step only, so lava
        for c, lvl in target.items():            # advances exactly one ring per step
            if c in self.flow:
                if self.flow[c] != lvl:
                    self.flow[c] = lvl
                continue
            x, y = c
            fed = any(is_source(world, x + dx, y + dy) for dx, dy in _N4) or any(
                before.get((x + dx, y + dy), 0) >= lvl + 1 for dx, dy in _N4) \
                or (c in pond and water.pond_fed(world, c, before))
            if fed:
                self.flow[c] = lvl
                changed.append(c)
        for c in list(self.flow):                # drain tip first
            if c in target:
                continue
            x, y = c
            lvl = self.flow[c]
            feeds = lvl > 1 and any(self.flow.get((x + dx, y + dy), -1) == lvl - 1
                                    for dx, dy in _N4)
            if (world.rows[y][x] not in water.FLOODABLE or not feeds
                    or water.object_blocks(world, x, y, fragile.lava_destroys())):
                del self.flow[c]
                changed.append(c)
        if self._destroy is not None:             # lava reached torches, levers, flowers, rails ...
            kills = fragile.lava_destroys()
            for c in [c for c in self.flow if world.objects.get(c) in kills]:
                self._destroy(c[0], c[1], world.objects[c])
        if changed:
            world.mark_water_dirty(changed)
            world.rebuild_blocked()
            self._cells = self._lamps = self._plan = None
        self._dirty = set(self.flow) != set(target)

    # ── drawing: animated bubbles over every visible lava cell ────────
    def draw(self, screen, cam_offset, tile_size: int, world, tileset):
        """Live overlay (not part of the cached tile layer): bright specks that
        pulse, and drift along the current on flowing lava."""
        if world is None:
            return
        cells = self.cells_for(world)
        if not cells:
            return
        if tile_size != self._ov_ts:
            self._ovs.clear()
            self._plan = None
            self._ov_ts = tile_size
        if self._specks is None:
            self._specks = _make_specks()
        shore = getattr(tileset, "shore_autotiler", None)
        if self._plan is None or self._plan_world is not world:
            self._plan = {}
            self._plan_world = world
        ox, oy = int(cam_offset.x), int(cam_offset.y)
        sw, sh = screen.get_size()
        frame = int(self._clock * 3.0) % 4
        objs = world.objects
        # cells are sorted by (x, y): skip straight to the on-screen columns instead of testing
        # every lava cell of the whole loaded map every frame
        c0 = bisect_left(cells, (ox // tile_size - 1, -1))
        c1 = bisect_left(cells, ((ox + sw) // tile_size + 2, -1))
        for (x, y) in cells[c0:c1]:
            px, py = x * tile_size - ox, y * tile_size - oy
            if px <= -tile_size or py <= -tile_size or px >= sw or py >= sh:
                continue
            if (x, y) in objs:
                continue
            ent = self._plan.get((x, y))
            if ent is None:
                nb = tuple(world.shore_styles(x, y))
                lvl = self.flow.get((x, y), 0) if world.rows[y][x] in water.FLOODABLE else 0
                ent = self._plan[(x, y)] = (nb, (x * 7 + y * 13) % 4, flow_dir(world, x, y), lvl)
            nb, variant, (fdx, fdy), lvl = ent
            f = (frame + variant) % 4
            shift = int(self._clock * 6.0) % 16 if (fdx or fdy) else 0
            key = (nb, f, fdx, fdy, shift, lvl)
            ov = self._ovs.get(key)
            if ov is None:
                mask = shore.water_mask(LAVA, nb) if shore is not None else None
                if lvl:      # flowing lava: its own darker, streaky look (not a copy of the source)
                    ov = self._build_flow_overlay(mask, f, fdx, fdy, shift, lvl, tile_size)
                else:
                    ov = self._build_overlay(mask, f, fdx, fdy, shift, tile_size)
                self._ovs[key] = ov
                if len(self._ovs) > 1500:
                    self._ovs.clear()
            screen.blit(ov, (px, py))

    def _build_overlay(self, mask, frame, fdx, fdy, shift, tile_size):
        surf = pygame.Surface((16, 16), pygame.SRCALPHA)
        for i, (sx, sy, col) in enumerate(self._specks):
            if (i + frame) % 4 > 1:                       # about half of the specks lit per frame
                continue
            x = (sx + (fdx * shift)) % 16
            y = (sy + (fdy * shift)) % 16
            if mask is None or mask[y][x]:
                surf.set_at((x, y), col + (255,))
        if tile_size != 16:
            surf = pygame.transform.scale(surf, (tile_size, tile_size))
        return surf


    def _build_flow_overlay(self, mask, frame, fdx, fdy, shift, lvl, tile_size):
        """Flowing lava: same colour as the source, plus light streaks that slide along
        the current (like the ripples on flowing water).  Fewer streaks toward the tip."""
        surf = pygame.Surface((16, 16), pygame.SRCALPHA)
        look = max(0, min(MAX_FLOW - lvl, MAX_FLOW - 1))          # 0 = next to source ... tip
        horiz = not fdy                                            # streak axis = flow axis
        keep = (9, 7, 5)[look]
        for i, (sx, sy, ln) in enumerate(_flow_streaks()[:keep]):
            col = (255, 214, 80, 255) if i % 2 else (255, 236, 150, 255)
            for k in range(ln):
                x = (sx + (k if horiz else 0) + fdx * shift) % 16
                y = (sy + (0 if horiz else k) + fdy * shift) % 16
                if mask is None or mask[y][x]:
                    surf.set_at((x, y), col)
        if tile_size != 16:
            surf = pygame.transform.scale(surf, (tile_size, tile_size))
        return surf


def _flow_streaks():
    rnd = random.Random(31)
    return [(rnd.randrange(16), rnd.randrange(16), rnd.randint(3, 5)) for _ in range(9)]


def _make_specks():
    rnd = random.Random(99)
    cols = [(255, 214, 80), (255, 236, 150), (255, 176, 40)]
    return [(rnd.randrange(16), rnd.randrange(16), rnd.choice(cols)) for _ in range(14)]


# ═══════════════════════════════════════════════════════════════════════════
#  Entities: lava hurts and sets you on fire
# ═══════════════════════════════════════════════════════════════════════════

def _hurt(ent, amount: int) -> bool:
    try:
        return bool(ent.take_damage(amount, attacker=ENV))
    except TypeError:
        return bool(ent.take_damage(amount))


def update_entity(ent, world, dt: float, immune: bool = False) -> list:
    """Lava pass for ONE entity (player, monster, villager, animal ...).  Call right
    after swim.update().  Returns events: "enter", "hurt", "burn", "extinguish", "flame"."""
    ev: list = []
    if world is None or getattr(ent, "dying", False) or getattr(ent, "sleeping", False) \
            or getattr(ent, "_in_bed", False):
        ent.in_lava = False
        return ev
    immune = immune or getattr(ent, "fire_immune", False)
    ts = ent.tile_size
    tx, ty = ent.rect.centerx // ts, ent.rect.centery // ts
    was = getattr(ent, "in_lava", False)
    now = is_lava(world, tx, ty)
    burn = getattr(ent, "burn_t", 0.0)

    if burn > 0 and water.is_water(world, tx, ty):         # water puts the fire out
        ent.burn_t = burn = 0.0
        ev.append("extinguish")
    if immune:
        ent.burn_t = burn = 0.0

    ent.in_lava = now
    if now:
        ent.swimming = True                                # reuse the swim look (sink + ring)
        ent.swim_mult = min(getattr(ent, "swim_mult", 1.0), LAVA_SPEED_MULT)
        # swim.update() runs first and, since this is not water, zeroes swim_t every frame,
        # so lava keeps its OWN clock -- otherwise the bob and the pulsing ring never animate.
        ent._lava_t = getattr(ent, "_lava_t", 0.0) + dt
        ent.swim_t = ent._lava_t
        ent.swim_ring = LAVA_RING                          # bright, so it shows against the lava
        ent._ring_test = (is_lava, world)                  # ring only over lava tiles
        fdx, fdy = flow_dir(world, tx, ty)                 # flowing lava drifts you, slowly
        if (fdx or fdy) and hasattr(ent, "sweep_move"):
            lvl = world.lava_flow.get((tx, ty), 0)
            strength = 0.45 + 0.55 * min(lvl, MAX_FLOW) / MAX_FLOW
            ent.sweep_move(pygame.Vector2(fdx, fdy) * (LAVA_CURRENT_PUSH * ts * strength * dt),
                           world.colliders_for_rect, ())
        if not was:
            ev.append("enter")
            ent._lava_hit_t = 0.0
        if not immune:
            ent.burn_t = burn = BURN_SECONDS
            ent._lava_hit_t = getattr(ent, "_lava_hit_t", 0.0) - dt
            if ent._lava_hit_t <= 0:
                if _hurt(ent, LAVA_HIT_DAMAGE):
                    ev.append("hurt")
                ent._lava_hit_t = LAVA_HIT_INTERVAL
    elif was:
        ent.swim_ring = None
        ent._lava_t = 0.0

    if burn > 0 and not immune:
        ent.burn_t = burn - dt
        ent._burn_tick = getattr(ent, "_burn_tick", BURN_TICK) - dt
        ent._flame_t = getattr(ent, "_flame_t", 0.0) - dt
        if ent._flame_t <= 0:
            ent._flame_t = 0.12
            ev.append("flame")
        if ent._burn_tick <= 0:
            ent._burn_tick = BURN_TICK
            if _hurt(ent, BURN_DAMAGE):
                ev.append("burn")
        if ent.burn_t <= 0:
            ent.burn_t = 0.0
    return ev


# ═══════════════════════════════════════════════════════════════════════════
#  Procedural art (the spritesheet has no lava / obsidian)
# ═══════════════════════════════════════════════════════════════════════════

def _blobs(rnd, base, shades, n_blobs, size):
    """16x16 pixel grid that wraps around (so neighbouring tiles line up)."""
    g = [[base] * 16 for _ in range(16)]
    for col, count in shades:
        for _ in range(count):
            cx, cy = rnd.randrange(16), rnd.randrange(16)
            w, h = rnd.randint(1, size), rnd.randint(1, max(1, size - 1))
            for dy in range(h):
                for dx in range(w):
                    g[(cy + dy) % 16][(cx + dx) % 16] = col
    return g


def lava_grid():
    rnd = random.Random(2024)
    orange, red, deep = (240, 104, 18), (200, 62, 14), (140, 36, 10)
    gold, pale = (255, 190, 52), (255, 232, 130)
    g = _blobs(rnd, orange, [(red, 7), (deep, 3), (gold, 6)], 16, 3)
    for _ in range(4):
        g[rnd.randrange(16)][rnd.randrange(16)] = pale
    return g


def lava_grid_rgba():
    """lava_grid() with an opaque alpha byte, ready for the shore composer."""
    return [[px + (255,) for px in row] for row in lava_grid()]


def lava_surface(tile_px: int) -> "pygame.Surface":
    """The generated lava tile as a scaled pygame Surface (no sheet cell needed)."""
    raw = pygame.Surface((16, 16), pygame.SRCALPHA)
    for y, row in enumerate(lava_grid()):
        for x, rgb in enumerate(row):
            raw.set_at((x, y), rgb + (255,))
    if tile_px != 16:
        raw = pygame.transform.scale(raw, (tile_px, tile_px))
    return raw


def obsidian_grid():
    rnd = random.Random(77)
    base, mid, hi, spark = (24, 12, 40), (44, 22, 72), (74, 40, 118), (132, 92, 186)
    g = _blobs(rnd, base, [(mid, 9), (hi, 4)], 16, 3)
    for _ in range(5):
        g[rnd.randrange(16)][rnd.randrange(16)] = spark
    return g


def _paint(sheet, cell, grid):
    ox, oy = cell[0] * 16, cell[1] * 16
    for y in range(16):
        for x in range(16):
            sheet.set_at((ox + x, oy + y), grid[y][x] + (255,))


def paint_art(sheet) -> None:
    """Draw the obsidian tile into a free cell of the loaded spritesheet
    (in memory only; the PNG file is never touched).  Skips a cell that already
    has art, so an artist can later draw their own into the PNG.

    Lava is NOT painted into the sheet any more -- its old cell (12,12) is the
    bookshelf sprite now.  Lava comes from lava_grid()/lava_surface()."""
    if sheet is None:
        return
    for cell, grid in ((OBSIDIAN_CELL, obsidian_grid()),):
        if sheet.get_at((cell[0] * 16 + 8, cell[1] * 16 + 8)).a == 0:
            _paint(sheet, cell, grid)