"""
water.py -- Minecraft-style water for DungeonsCraft
---------------------------------------------------
Model (it matches shore_autotile.py: "water is a hole filled with water"):

    "~"  a water SOURCE   - a hole that is full of water (lakes, or a bucket
                            of water poured into a hole).  Persisted as a
                            normal tile edit, so it survives save/load.
    "H"  a hole           - a dug pit.  If water can reach it, it FLOODS:
                            the hole is drawn as water and counts as flowing
                            water.  Flowing water is NOT stored anywhere, it
                            is always derived from the sources, so it can
                            never go stale in a save file.

Rules (the real Minecraft ones, flattened to 2D):
  * A source pushes water into the 4 neighbouring holes at strength 7, and
    every flowing cell passes strength-1 on, so water travels 7 tiles along a
    trench of holes (dig a canal from a lake with a shovel!).
  * Water fills holes.  A source the player poured onto bare FLOOR is an OPEN source
    (world.liquid_src): its water also flows over floors, like Minecraft.  Natural lakes and
    sources poured into a dug hole never leave their holes.  Same for lava (3 tiles).
  * Take the source away and the flow drains back, tip first.
  * INFINITE WATER: a hole touching 2 or more sources becomes a source
    itself.  So a lake never runs out, and two buckets poured with a one-hole
    gap between them make a permanent well.
  * A bucket can only pick up sources, never flowing water.

SWIMMING (see swim.py): water is no longer a wall.  Sources and flooded holes
are swimmable by every entity; DRY holes (pits) stay solid.  This file only
answers the questions swim.py asks -- flow_level() / flow_dir() -- and tells the
world to rebuild its blocked-tile sets whenever the flooded set changes, so
collision always agrees with what is drawn.

LOOK: a source keeps the plain flat-blue water tile (so lakes look as always).
FLOWING water gets the "water expand" tile (c15,r5 of the spritesheet - blue
with pale ripple dashes) drawn over it by WaterSim.draw_flow: the ripples scroll
downstream, and thin out the further the water is from its source.  Still vs.
moving is readable at a glance.  When a flooded hole turns into a source (bucket,
or the infinite-water rule) the effect simply disappears.  See the FLOW_* constants.
"""
from __future__ import annotations

from collections import deque
from pathlib import Path

import pygame

from dungeonscraft.liquids import fragile

SRC = "~"
HOLE = "H"
MAX_FLOW = 7
_N4 = ((1, 0), (-1, 0), (0, 1), (0, -1))
GROUND = frozenset(".x9MNOfw") | frozenset("\ue100\ue101\ue102\ue103\ue104\ue105")   # + Netherfall's ground blocks (netherfall/floors.py)     # plain walkable ground a bucket can be poured onto (f/w = farmland)

# -- how FLOWING water looks (WaterSim.draw_flow) ---------------------------
FLOW_ANIM = True                  # False: ripples stand still
FLOW_FPS = 9                      # animation steps per second
FLOW_STEP_PX = 1                  # source pixels (of 16) the ripples move per step
# Share of the tile's ripple dashes kept, from next-to-the-source (levels 7-6)
# down to the very tip (level 1): fewer ripples = thinner, shallower trickle.
FLOW_DENSITY = (1.0, 0.75, 0.55, 0.35)
_CELL = 16
_FULL_MASK = tuple((True,) * _CELL for _ in range(_CELL))
_MAX_LOOKS = 150                          # distinct overlay looks cached before a reset

# -- water poured on bare FLOOR (an "open" source) --------------------------
# Water dug into holes keeps the normal canal behaviour above.  Water poured on the floor is a
# puddle: it creeps out slowly and stops after a few tiles (a 7-tile diamond is ~110 tiles of
# flood from one bucket, which looked like an explosion).
FLOOR_REACH = 4                   # max tiles water spreads over bare floor from its source
FLOOR_STEP = 0.6                  # seconds per ring of floor puddle (a hole canal uses WaterSim.STEP)


def inside(world, x: int, y: int) -> bool:
    """Playable interior of the stitched map (the outer ring is filler)."""
    return 1 <= x < world.w - 1 and 1 <= y < world.h - 1


def count_sources(world, x: int, y: int) -> int:
    n = 0
    for dx, dy in _N4:
        nx, ny = x + dx, y + dy
        if 0 <= nx < world.w and 0 <= ny < world.h and world.rows[ny][nx] == SRC:
            n += 1
    return n


def is_source(world, x: int, y: int) -> bool:
    return 0 <= x < world.w and 0 <= y < world.h and world.rows[y][x] == SRC


def is_flowing(world, x: int, y: int) -> bool:
    return (x, y) in getattr(world, "flow", ())


def is_water(world, x: int, y: int) -> bool:
    return is_source(world, x, y) or is_flowing(world, x, y)


def flow_level(world, x: int, y: int) -> int:
    """How much water is in this cell: 0 = none, 1..MAX_FLOW = flowing water
    (7 = right next to a source), MAX_FLOW + 1 = a still source."""
    if is_source(world, x, y):
        return MAX_FLOW + 1
    return getattr(world, "flow", {}).get((x, y), 0)


def flow_dir(world, x: int, y: int):
    """Unit step (dx, dy) the water travels at (x, y): away from the strongest
    neighbour that feeds it (a source counts as strongest).  (0, 0) for still
    water, dry cells, or flow that nothing feeds (only for a moment while
    things change).  This is also what the ripple overlay uses, so what you
    SEE drifting is exactly what pushes entities."""
    flow = getattr(world, "flow", {})
    lvl = flow.get((x, y), 0)
    if not lvl:
        return (0, 0)
    best, step = lvl, (0, 0)
    for dx, dy in _N4:
        s = MAX_FLOW + 1 if is_source(world, x + dx, y + dy) else flow.get((x + dx, y + dy), 0)
        if s > best:
            best, step = s, (-dx, -dy)
    return step


def object_blocks(world, x: int, y: int, soft) -> bool:
    """Does an object stand here that a liquid cannot wipe away?  `soft` = the symbols that
    liquid washes away (fragile.py): a torch / flower / rail does not block it."""
    obj = world.objects.get((x, y))
    return obj is not None and obj not in soft


def can_pour_into(world, x: int, y: int) -> bool:
    """A bucket of water can go into an empty or merely-flooded hole (a torch, flower ... that
    stands in it is washed away)."""
    return (0 <= x < world.w and 0 <= y < world.h
            and world.rows[y][x] == HOLE and not object_blocks(world, x, y, fragile.water_washes()))


def can_pour_on_ground(world, x: int, y: int, soft=None) -> bool:
    """A bucket (water or lava) can also be poured straight onto bare ground: that tile
    becomes a source.  (Water still only FLOWS through holes, so it stays a pond unless
    you dig a trench next to it.)"""
    soft = fragile.water_washes() if soft is None else soft
    return (inside(world, x, y) and world.rows[y][x] in GROUND
            and not object_blocks(world, x, y, soft))


def next_to_lava(world, x: int, y: int) -> bool:
    """Is a 4-neighbour of (x, y) lava (a source or a flowing cell)?"""
    lf = getattr(world, "lava_flow", ())
    for dx, dy in _N4:
        nx, ny = x + dx, y + dy
        if (nx, ny) in lf or (0 <= nx < world.w and 0 <= ny < world.h
                              and world.rows[ny][nx] == "A"):
            return True
    return False


def _holes(world):
    for y in range(1, world.h - 1):
        row = world.rows[y]
        x = row.find(HOLE, 1)
        while 0 <= x < world.w - 1:
            yield x, y
            x = row.find(HOLE, x + 1)


FLOODABLE = GROUND | {HOLE}      # cells a liquid can occupy (floors only for OPEN sources)

# A pit that is wider than a 1-tile canal (it contains a 2x2 block of holes) is filled COMPLETELY
# as soon as liquid reaches it.  Without this the level just runs out with distance and the far
# corners of a big pit stay dry, which looks broken.  (A 1-wide trench keeps its reach limit.)
POND_FILL_MAX = 400               # a connected pit bigger than this keeps the normal level decay


class Target(dict):
    """{(x, y): level} from flood(), plus `.pond` = the cells that were only filled because
    they belong to a pit the liquid reached (their level is 1; see fill_ponds)."""
    pond: frozenset = frozenset()


def fill_ponds(world, target: Target, open_cell) -> None:
    """Fill every pit (a connected group of holes containing a 2x2 block) that the liquid
    already touches, so no corner of it is left dry.  New cells get level 1 and are listed in
    target.pond (the sims let them spread one ring per step, from any flooded neighbour)."""
    holes = {c for c in _holes(world) if open_cell(*c)}
    pits = set()
    for x, y in holes:
        if (x + 1, y) in holes and (x, y + 1) in holes and (x + 1, y + 1) in holes:
            pits.update(((x, y), (x + 1, y), (x, y + 1), (x + 1, y + 1)))
    added = set()
    seen = set()
    for start in pits:
        if start in seen:
            continue
        comp, q = [start], deque([start])
        seen.add(start)
        while q:                                   # one connected pit
            cx, cy = q.popleft()
            for dx, dy in _N4:
                n = (cx + dx, cy + dy)
                if n in pits and n not in seen:
                    seen.add(n)
                    comp.append(n)
                    q.append(n)
        if len(comp) > POND_FILL_MAX or not any(c in target for c in comp):
            continue                               # liquid never got in (or it is a huge cavern)
        for c in comp:
            if c not in target:
                target[c] = 1
                added.add(c)
    target.pond = frozenset(added)


def pond_fed(world, c, before) -> bool:
    """Is pit cell `c` next to liquid that already stands there (a source or a flooded cell)?"""
    x, y = c
    return any(before.get((x + dx, y + dy), 0) >= 1 or is_source(world, x + dx, y + dy)
               for dx, dy in _N4)


def flood(world, seeds: dict, max_flow: int, open_cell, floor_min: int = 1) -> dict:
    """Spread a liquid.  `seeds` = {(x, y): (level, floor_ok)}.  A cell may be a hole always;
    bare floor only when the liquid reached it from an OPEN source (one poured on the floor),
    so natural lakes and dungeon lava pools never creep over the land.
    A bare-floor cell is only entered while its level stays >= floor_min (limits how far a
    puddle spreads; holes are not limited).
    Returns {(x, y): level 1..max_flow}."""
    target = Target()
    floor: dict = {}
    q = deque()
    for c, (lvl, fl) in seeds.items():
        target[c] = lvl
        floor[c] = fl
        q.append(c)
    while q:
        c = q.popleft()
        lvl, fl = target[c], floor[c]
        if lvl <= 1:
            continue
        cx, cy = c
        for dx, dy in _N4:
            nx, ny = cx + dx, cy + dy
            if not inside(world, nx, ny):
                continue
            ch = world.rows[ny][nx]
            if not (ch == HOLE or (fl and ch in GROUND)) or not open_cell(nx, ny):
                continue
            if ch != HOLE and lvl - 1 < floor_min:      # too far over bare floor
                continue
            old = target.get((nx, ny), 0)
            if old < lvl - 1:
                target[(nx, ny)] = lvl - 1
                floor[(nx, ny)] = fl
                q.append((nx, ny))
            elif old == lvl - 1 and fl and not floor[(nx, ny)]:
                floor[(nx, ny)] = True          # same strength, but this way can also cross floors
                q.append((nx, ny))
    if target:
        fill_ponds(world, target, open_cell)
    return target


def compute_target(world) -> dict:
    """Steady-state flow: {(x, y): level 1..7} for every cell water reaches."""
    objects = world.objects
    lava_flow = getattr(world, "lava_flow", {})
    existing = getattr(world, "flow", {})
    open_src = getattr(world, "liquid_src", ())
    washes = fragile.water_washes()

    def open_cell(x, y):
        """Water may flood this cell: no solid block sits in it (a torch, flower, rail ... does
        not count, the water washes it away), lava has not got there first,
        and (for a NEW cell) it does not touch lava -- water never creeps up to lava, the
        two meet in a cell that turns to stone instead (see lava.py)."""
        obj = objects.get((x, y))
        if (obj is not None and obj not in washes) or (x, y) in lava_flow:
            return False
        return (x, y) in existing or not next_to_lava(world, x, y)

    seeds: dict = {}
    for x, y in _holes(world):
        if count_sources(world, x, y) >= 1 and open_cell(x, y):
            fl = any((x + dx, y + dy) in open_src for dx, dy in _N4)
            seeds[(x, y)] = (MAX_FLOW, fl)
    for (sx, sy) in open_src:                    # a bucket poured on the floor flows over floors
        if not is_source(world, sx, sy):
            continue
        for dx, dy in _N4:
            nx, ny = sx + dx, sy + dy
            if (inside(world, nx, ny) and world.rows[ny][nx] in GROUND
                    and open_cell(nx, ny)):
                seeds[(nx, ny)] = (MAX_FLOW, True)
    return flood(world, seeds, MAX_FLOW, open_cell, floor_min=MAX_FLOW + 1 - FLOOR_REACH)


class WaterSim:
    STEP = 0.22        # seconds per flow step (Minecraft: 0.25)
    FX_TIME = 0.2      # length of the fill splash

    def __init__(self, anim_dir: Path | None = None):
        self.anim_dir = anim_dir
        self.flow: dict = {}
        self.hold: set = set()          # cells drawn as a pit while the splash plays
        self.fx: list = []              # [x, y, t]
        self._rows_obj = None
        self._row_refs: list = []
        self._acc = 0.0
        self._floor_t = 0.0             # time since the floor puddle last grew a ring
        self._wash = None               # callback(x, y, symbol): water reached a washable object
        self._dirty = True
        self._obj_n = -1                # len(world.objects) last seen: a block placed in / removed
        self._frames: list = []
        self._frames_ts = None
        self._clock = 0.0               # drives the flow streaks (stops when paused)
        # draw_flow bookkeeping: what to draw where (rebuilt only when the water or
        # the terrain changed), and the overlay surfaces it uses (built lazily).
        self._plan = None               # [(x, y, look_id)] or None = rebuild
        self._plan_world = None
        self._bids: dict = {}           # (neighbourhood, dx, dy, look) -> look_id
        self._bkeys: list = []          # look_id -> that key
        self._ovs: list = []            # look_id -> [overlay per animation frame]
        self._ov_ts = None
        self._ripple_src = None         # the tile surface the ripple data came from
        self._ripple = None             # [[(x, y, (r, g, b)), ...] per dash] or None

    # ── public ────────────────────────────────────────────────────────
    def splash(self, world, x: int, y: int):
        """Play the fill animation on a cell that just became water."""
        self.hold.add((x, y))
        self.fx.append([x, y, 0.0])
        self._plan = None
        world.mark_water_dirty([(x, y)])

    def poke(self):
        """Something changed that might affect flow -- re-evaluate soon."""
        self._dirty = True
        self._plan = None
        self._acc = max(self._acc, self.STEP * 0.5)

    def update(self, world, dt: float, convert, wash=None):
        """`wash(x, y, symbol)` (optional) is called for every washable object (torch, flower,
        rail, campfire, cobweb ...) that flowing water has reached: the caller removes it + drops it."""
        if world is None:
            return
        if wash is not None:
            self._wash = wash
        self._clock += dt
        world.flow, world.water_hold = self.flow, self.hold
        if world.rows is not self._rows_obj:
            self._hard_reset(world)
        elif any(a is not b for a, b in zip(self._row_refs, world.rows)):
            self._row_refs = list(world.rows)
            self._dirty = True
            self._plan = None

        if self.fx:
            done = []
            for f in self.fx:
                f[2] += dt
                if f[2] >= self.FX_TIME:
                    done.append(f)
            for f in done:
                self.fx.remove(f)
                self.hold.discard((f[0], f[1]))
            if done:
                self._plan = None
                world.mark_water_dirty([(f[0], f[1]) for f in done])

        n = len(world.objects)          # a block now sits in (or left) a hole: re-check the flow
        if n != self._obj_n:
            self._obj_n = n
            self._dirty = True

        self._acc += dt
        if self._acc >= self.STEP:
            self._acc = 0.0
            if self._dirty:
                self._step(world, convert)

    def adopt(self, world):
        """Work out the flow of a freshly built world RIGHT NOW (call it straight
        after the WorldMap is created, before anything is drawn).  Otherwise the
        first frames drawn with the new world show every flooded hole as a dry
        pit until the next update() gets to it - a visible flash on chunk shifts."""
        if world is not None and world.rows is not self._rows_obj:
            self._hard_reset(world)

    def draw_fx(self, screen, cam_offset, tile_size: int):
        if not self.fx:
            return
        frames = self._get_frames(tile_size)
        if not frames:
            return
        ox, oy = int(cam_offset.x), int(cam_offset.y)
        n = len(frames)
        for x, y, t in self.fx:
            i = min(n - 1, int(t / self.FX_TIME * n))
            screen.blit(frames[i], (x * tile_size - ox, y * tile_size - oy))

    def draw_flow(self, screen, cam_offset, tile_size: int, world, tileset):
        """Draw the "this is flowing, not a source" look over every flooded hole
        on screen.  Call right after world.draw() (next to draw_fx).

        It is a live overlay, NOT part of the cached tile layer, so level
        changes and animation never force a tile repaint.  Each overlay is
        masked to the open-water pixels of that tile, so it never paints over
        the shore band.  Which look each cell gets (neighbourhood, direction,
        distance from the source) is worked out once per change of the water
        (the "plan"); a frame is then just one blit per visible flowing cell."""
        if not self.flow or world is None:
            return
        if tile_size != self._ov_ts or len(self._ovs) > _MAX_LOOKS:
            self._bids.clear()                       # display scale changed (or cache got big)
            self._bkeys.clear()
            self._ovs.clear()
            self._plan = None
            self._ov_ts = tile_size
        rip_src = getattr(tileset, "water_ripple_raw", None)
        if rip_src is not self._ripple_src:          # first call / new tileset
            self._ripple_src = rip_src
            self._ripple = self._load_ripple(rip_src)
            self._bids.clear(); self._bkeys.clear(); self._ovs.clear()
            self._plan = None
        if self._ripple is None:                     # no ripple tile: flowing = plain water
            return
        if self._plan is None or self._plan_world is not world:
            self._plan = self._make_plan(world)
            self._plan_world = world
        shore = getattr(tileset, "shore_autotiler", None)
        ox, oy = int(cam_offset.x), int(cam_offset.y)
        sw, sh = screen.get_size()
        frame = (int(self._clock * FLOW_FPS) % (_CELL // FLOW_STEP_PX)) if FLOW_ANIM else 0
        ovs, objs, blit = self._ovs, world.objects, screen.blit
        for x, y, bid in self._plan:
            px, py = x * tile_size - ox, y * tile_size - oy
            if px <= -tile_size or py <= -tile_size or px >= sw or py >= sh:
                continue
            if (x, y) in objs:                       # something stands here: leave it alone
                continue
            looks = ovs[bid]
            ov = looks[frame]
            if ov is None:
                nb, ddx, ddy, look = self._bkeys[bid]
                mask = shore.water_mask(SRC, nb) if shore is not None else _FULL_MASK
                ov = looks[frame] = self._build_flow_overlay(mask, ddx, ddy, frame, look, tile_size)
            blit(ov, (px, py))

    def _make_plan(self, world) -> list:
        """[(x, y, look_id)] for every flooded hole whose splash has finished."""
        plan = []
        hold, nlooks = self.hold, len(FLOW_DENSITY)
        for (x, y), lvl in self.flow.items():
            if (x, y) in hold:                       # splash still playing: shown as a pit
                continue
            ddx, ddy = self._downstream(world, x, y, lvl) if FLOW_ANIM else (0, 0)
            bkey = (tuple(world.shore_styles(x, y)), ddx, ddy, (MAX_FLOW - lvl) * nlooks // MAX_FLOW)
            bid = self._bids.get(bkey)
            if bid is None:
                bid = self._bids[bkey] = len(self._ovs)
                self._bkeys.append(bkey)
                self._ovs.append([None] * (_CELL // FLOW_STEP_PX))
            plan.append((x, y, bid))
        return plan

    def _downstream(self, world, x: int, y: int, lvl: int):
        """Unit step (dx, dy) the water travels at (x, y): away from the
        strongest neighbour that feeds it (a source counts as strongest).
        (0, 0) if nothing feeds it (only for a moment while things change)."""
        return flow_dir(world, x, y)

    @staticmethod
    def _load_ripple(tile):
        """Split the "water expand" tile into its ripple dashes: every connected
        group of pixels that is not the tile's base water colour.  Returns
        [[(x, y, rgb), ...], ...] or None if the tile has no ripples."""
        if tile is None:
            return None
        px = {}
        for y in range(_CELL):
            for x in range(_CELL):
                r, g, b, a = tile.get_at((x, y))
                if a:
                    px[(x, y)] = (r, g, b)
        if not px:
            return None
        base = max(set(px.values()), key=list(px.values()).count)
        todo = {p for p, c in px.items() if c != base}
        dashes = []
        while todo:                                  # flood-fill each dash
            stack = [todo.pop()]
            dash = []
            while stack:
                x, y = stack.pop()
                dash.append((x, y, px[(x, y)]))
                for dx, dy in _N4:
                    q = (x + dx, y + dy)
                    if q in todo:
                        todo.discard(q)
                        stack.append(q)
            dashes.append(sorted(dash))
        dashes.sort(key=lambda d: (d[0][1], d[0][0]))   # top-to-bottom, stable
        return dashes or None

    def _build_flow_overlay(self, mask, ddx, ddy, frame, look, tile_size):
        """The ripple dashes, thinned for this distance-from-source look, shifted
        `frame` steps downstream (wrapping every 16px so neighbouring tiles line
        up), turned 90 degrees for vertical flow, and masked to open water."""
        surf = pygame.Surface((_CELL, _CELL), pygame.SRCALPHA)
        keep = FLOW_DENSITY[look]
        vertical = bool(ddy)
        shift = (ddx + ddy) * frame * FLOW_STEP_PX    # 0 when nothing feeds the cell
        for i, dash in enumerate(self._ripple):
            if (i * 0.6180339887) % 1.0 >= keep:      # evenly thinned, deterministic
                continue
            for x, y, rgb in dash:
                if vertical:
                    x, y = y, x
                    y = (y + shift) % _CELL
                else:
                    x = (x + shift) % _CELL
                if mask[y][x]:
                    surf.set_at((x, y), rgb + (255,))
        if tile_size != _CELL:
            surf = pygame.transform.scale(surf, (tile_size, tile_size))
        return surf

    # ── internals ─────────────────────────────────────────────────────
    def _hard_reset(self, world):
        self._rows_obj = world.rows
        self._row_refs = list(world.rows)
        self.hold.clear()
        self.fx.clear()
        self.flow.clear()
        self.flow.update(compute_target(world))   # already settled, no animation
        world.flow, world.water_hold = self.flow, self.hold
        # A frame can be drawn with this (brand-new) world BEFORE the sim has seen
        # it, which caches every flooded hole as a dry pit.  Flow just changed from
        # "nothing" to "settled", so make the tile layer repaint those cells.
        world.mark_water_dirty(list(self.flow))
        # Flooded holes are swimmable, dry ones are pits: collision follows the flow.
        world.rebuild_blocked()
        self._dirty = True
        self._plan = None

    def _step(self, world, convert):
        w = world
        # 1. infinite-water rule: a hole touching 2+ sources becomes a source
        converted = False
        for x, y in list(_holes(w)):
            if count_sources(w, x, y) >= 2 and (x, y) not in w.objects:
                shown = (x, y) in self.flow and (x, y) not in self.hold
                convert(x, y)
                self.flow.pop((x, y), None)
                if not shown:            # already looked like water: no pit-flash
                    self.splash(w, x, y)
                converted = True
        if converted:
            self._row_refs = list(w.rows)

        target = compute_target(w)
        pond = getattr(target, "pond", ())
        changed = []
        flooded_set_changed = False

        # 2. grow ONE ring per step.  "Fed" is judged on the flow as it was at the START of the
        # step: judging it on self.flow while adding to it let every ring feed the next one in
        # the same loop, so the whole puddle appeared in a single frame (112 tiles at once).
        before = dict(self.flow)
        self._floor_t += self.STEP
        floor_turn = self._floor_t >= FLOOR_STEP        # bare floor grows slower than a canal
        if floor_turn:
            self._floor_t = 0.0
        for c, lvl in target.items():
            if c in self.flow:
                self.flow[c] = lvl
                continue
            x, y = c
            if w.rows[y][x] != HOLE and not floor_turn:
                continue
            fed = count_sources(w, x, y) >= 1 or any(
                before.get((x + dx, y + dy), 0) >= lvl + 1 for dx, dy in _N4) \
                or (c in pond and pond_fed(w, c, before))
            if fed:
                self.flow[c] = lvl
                if w.rows[y][x] == HOLE:   # (bare floor was never a pit: no fill splash)
                    self.splash(w, x, y)   # (the splash cell also gives swimmers a surge shove)
                else:
                    changed.append(c)      # flooded floor: repaint it as water (no splash to do it)
                flooded_set_changed = True

        # 3. drain tip first; also forget cells that are no longer holes
        for c in list(self.flow):
            if c in target:
                continue
            x, y = c
            lvl = self.flow[c]
            is_hole = w.rows[y][x] in FLOODABLE      # a hole, or floor an open source flooded
            feeds = lvl > 1 and any(self.flow.get((x + dx, y + dy), -1) == lvl - 1 for dx, dy in _N4)
            if not is_hole or not feeds or object_blocks(w, x, y, fragile.water_washes()):   # (a solid block built in the water ends it)
                del self.flow[c]
                self.hold.discard(c)
                changed.append(c)
                flooded_set_changed = True

        if self._wash is not None:                   # water reached torches, flowers, rails, campfires...
            washes = fragile.water_washes()
            for c in [c for c in self.flow if w.objects.get(c) in washes]:
                self._wash(c[0], c[1], w.objects[c])
        if changed:
            w.mark_water_dirty(changed)
        if flooded_set_changed:
            # A hole just flooded (now swimmable) or drained (a solid pit again):
            # the blocked-tile sets used by walking AND by pathfinding must follow.
            w.rebuild_blocked()
        self._dirty = converted or (set(self.flow) != set(target))
        self._plan = None

    def _get_frames(self, ts: int):
        if self._frames_ts == ts:
            return self._frames
        self._frames_ts = ts
        self._frames = []
        if self.anim_dir is None:
            return self._frames
        for i in range(1, 5):
            p = self.anim_dir / f"water{i}.png"
            try:
                img = pygame.image.load(str(p)).convert_alpha()
                self._frames.append(pygame.transform.scale(img, (ts, ts)))
            except Exception:
                self._frames = []
                break
        return self._frames