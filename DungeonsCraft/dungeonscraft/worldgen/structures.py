"""
structures.py -- Minecraft-style dungeon structures (mineshaft + stronghold)
============================================================================
Both are stamped into an already-generated dungeon chunk (a 40x30 grid of
characters + an objects dict), the same way dungeon_generator.py always did
its "special" bits.  Only existing map characters / object symbols are used:

    floor    M dirt, N wood, O stone          wall  # rock, S stone
    objects  F wooden fence, Sf stone fence, Smf smooth stone fence, L torch,
             Lv lever, Cd castle door (the stronghold's inner doors), Id iron door, Wm smooth
             stone, cm / cs chests (mineshaft / stronghold loot), rails r*,
             Bk bookshelf + Cw0..Cw3 cobwebs (new, drawn by world/structure_art.py)
    lava     A (the real lava tile -- vault only)

MINESHAFT  (carve_mineshaft, dungeon level 1)
    A branching tunnel network instead of one wood-floored rectangle:
      * 3-wide wood-floored tunnels (the walls beside wood floor render as wood
        automatically, see WorldMap._local_wall_type), 6-16 tiles long, that end
        in T-junctions, crossings, bends, dead ends with a chest, or a pillared
        mine hall;
      * a rail line down the middle of most tunnels (auto-tiled corners);
      * a fence-post support "beam" every 4 tiles on both sides, with a torch
        between beams -- posts only go where there is real wall behind them, so
        they never narrow a passage below one open tile;
      * cobwebs in corners, a minecart-style chest at the end of a rail;
      * one abandoned minecart, by default, left standing on the main line
        (carve_mineshaft returns its cell so the game can spawn the rideable
        Minecart when the chunk loads).

STRONGHOLD  (carve_stronghold, dungeon level 2)
    A whole stone complex (about 21x19 up to 35x25 tiles) instead of one square
    room: rooms sit on a grid separated by 3-wide "streets" of solid wall, joined
    by 1-wide corridors with castle doors (Cd), so the layout is a random spanning
    tree plus a loop or two.  Room types:
        hall      entry / great hall: rectangle, octagon or cross, pillars, torches
        cells     prison block: iron-barred cells, one lever per cell door,
                  prisoners (undead) and sometimes loot inside
        library   bookshelf rows and a reading table, chest at the back
        treasury  small chapel with a chest at the far wall
        vault     the deepest dead end: round room, lava moat, a one-tile stone
                  bridge to an island with the best chest, behind an iron door
    The only way in is a heavy iron gate (lever on both sides); every iron door
    gets its own lever, because iron doors in this game only answer to levers.
    The result is verified (every chest/lever/door reachable from outside) or
    thrown away completely, so a stronghold can never be half-built or sealed.
"""
from __future__ import annotations

import heapq
from collections import deque

from dungeonscraft.world.doors import CASTLE_DOOR

# walkable floor characters.  The last three are the (unbreakable, walkable) frame / core tiles of the
# Cursed-Skull gate that a "portal stronghold" keeps in its vault (see netherfall/skull_gate.py).
WALK = "MNO\u03a9\u03a8\u039e"
DIRS4 = ((1, 0), (-1, 0), (0, 1), (0, -1))

# Object symbols that block walking (doors are NOT here: they can be opened).
SOLID_OBJECTS = frozenset({
    "F", "Sf", "Smf", "Nf", "Ff", "Qf", "Bk", "Wm", "Wq", "Wr", "Ws", "Ww", "Wo", "c", "cm", "cs", "C", "K", "Tc",
    "Fu", "An", "En", "Le", "Bd", "Co", "Sg", "Ck",
})


# ===========================================================================
# Shared helpers
# ===========================================================================

def _near_objects(objects, r, w, h) -> set:
    """Every tile within Chebyshev distance `r` of any object."""
    out = set()
    for (ox, oy) in objects:
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                x, y = ox + dx, oy + dy
                if 0 <= x < w and 0 <= y < h:
                    out.add((x, y))
    return out


def _components(grid, w, h, skip=frozenset()) -> list:
    """Connected walkable areas (4-neighbour), ignoring tiles in `skip`."""
    seen = set()
    comps = []
    for y in range(h):
        for x in range(w):
            if grid[y][x] not in WALK or (x, y) in seen or (x, y) in skip:
                continue
            comp = {(x, y)}
            seen.add((x, y))
            q = deque([(x, y)])
            while q:
                cx, cy = q.popleft()
                for dx, dy in DIRS4:
                    n = (cx + dx, cy + dy)
                    if (0 <= n[0] < w and 0 <= n[1] < h and n not in seen
                            and n not in skip and grid[n[1]][n[0]] in WALK):
                        seen.add(n)
                        comp.add(n)
                        q.append(n)
            comps.append(comp)
    return comps


def _tunnel(grid, w, h, src, dst, forbidden, carve="M") -> bool:
    """Carve the cheapest path (walking existing floor is free, digging rock costs
    1) from any cell of `src` to any cell of `dst`, never touching `forbidden`."""
    dist = {c: 0 for c in src}
    prev = {}
    heap = [(0, c) for c in src]
    heapq.heapify(heap)
    hit = None
    while heap:
        d, c = heapq.heappop(heap)
        if d > dist.get(c, 1 << 30):
            continue
        if c in dst:
            hit = c
            break
        for dx, dy in DIRS4:
            n = (c[0] + dx, c[1] + dy)
            if not (1 <= n[0] <= w - 2 and 1 <= n[1] <= h - 2) or n in forbidden:
                continue
            nd = d + (0 if grid[n[1]][n[0]] in WALK else 1)
            if nd < dist.get(n, 1 << 30):
                dist[n] = nd
                prev[n] = c
                heapq.heappush(heap, (nd, n))
    if hit is None:
        return False
    c = hit
    while c in prev:
        if grid[c[1]][c[0]] not in WALK:
            grid[c[1]][c[0]] = carve
        c = prev[c]
    return True


def _reachable(grid, objects, w, h, start) -> set:
    """Tiles reachable on foot from `start` (doors count as open)."""
    if not (0 <= start[0] < w and 0 <= start[1] < h) or grid[start[1]][start[0]] not in WALK:
        return set()
    seen = {start}
    q = deque([start])
    while q:
        cx, cy = q.popleft()
        for dx, dy in DIRS4:
            n = (cx + dx, cy + dy)
            if n in seen or not (0 <= n[0] < w and 0 <= n[1] < h):
                continue
            if grid[n[1]][n[0]] not in WALK or objects.get(n) in SOLID_OBJECTS:
                continue
            seen.add(n)
            q.append(n)
    return seen


def rail_autotile(rx: int, ry: int, rail_cells: set) -> str:
    """Pick the rail sprite symbol for a rail cell from its N/E/S/W rail neighbours
    (same symbols the old mineshaft used: rH rVT rVB rHL rHR rVM rHM rBL rBR rTL rTR)."""
    N = (rx, ry - 1) in rail_cells
    S = (rx, ry + 1) in rail_cells
    E = (rx + 1, ry) in rail_cells
    W = (rx - 1, ry) in rail_cells
    if N and E and not S and not W:
        return "rBL"
    if N and W and not S and not E:
        return "rBR"
    if S and E and not N and not W:
        return "rTL"
    if S and W and not N and not E:
        return "rTR"
    if N and S:
        return "rVM"
    if E and W:
        return "rHM"
    if N and not S and not E and not W:
        return "rVB"
    if S and not N and not E and not W:
        return "rVT"
    if E and not W and not N and not S:
        return "rHL"
    if W and not E and not N and not S:
        return "rHR"
    if N or S:
        return "rVM"
    if E or W:
        return "rHM"
    return "rH"


# ===========================================================================
# MINESHAFT
# ===========================================================================

class _MineBuilder:
    """Grows the tunnel network, then furnishes it (rails, beams, torches...)."""

    def __init__(self, grid, objects, rng, w, h):
        self.grid, self.objects, self.rng, self.w, self.h = grid, objects, rng, w, h
        self.owner: dict = {}            # mine cell -> id of the tunnel/room that carved it
        self.segs: list = []             # tunnels and rooms, indexed by id
        self.prot = _near_objects(objects, 1, w, h)
        self.max_segs = rng.randint(6, 10)
        self.chests = 0
        self.carts: list[tuple[int, int]] = []   # rail cells that get a rideable minecart

    # -- carving ----------------------------------------------------------
    def _free(self, x, y, allowed) -> bool:
        """May (x, y) become mine floor?  Inside the safe area, away from stairs and
        other objects, and not touching any tunnel except the `allowed` ones (that
        gap is what keeps parallel tunnels from fusing into one wide blob)."""
        if not (2 <= x <= self.w - 3 and 2 <= y <= self.h - 3) or (x, y) in self.prot:
            return False
        for ox in (-1, 0, 1):
            for oy in (-1, 0, 1):
                o = self.owner.get((x + ox, y + oy))
                if o is not None and o not in allowed:
                    return False
        return True

    def _carve(self, x, y, sid):
        self.grid[y][x] = "N"
        self.owner.setdefault((x, y), sid)

    def _fit(self, x, y, dx, dy, want, allowed) -> int:
        for L in range(want, 4, -1):
            if all(self._free(x + dx * t - dy * o, y + dy * t + dx * o, allowed)
                   for t in range(1, L + 1) for o in (-1, 0, 1)):
                return L
        return 0

    def grow(self, x, y, dx, dy, depth, allowed):
        """Dig a 3-wide tunnel from node (x, y) heading (dx, dy).  Returns its id."""
        if len(self.segs) >= self.max_segs:
            return None
        want = self.rng.randint(8, 16) if depth == 0 else self.rng.randint(6, 13)
        L = self._fit(x, y, dx, dy, want, allowed)
        if L < 5:
            return None
        sid = len(self.segs)
        seg = {"id": sid, "x": x, "y": y, "dx": dx, "dy": dy, "L": L,
               "rails": sid == 0 or self.rng.chance(0.7), "end": "dead"}
        self.segs.append(seg)
        for t in range(0, L + 1):
            for o in (-1, 0, 1):
                self._carve(x + dx * t - dy * o, y + dy * t + dx * o, sid)
        self._finish(seg, depth)
        return sid

    def _finish(self, seg, depth):
        """What sits at the far end of a tunnel: hall, junction, bend or dead end."""
        rng = self.rng
        dx, dy = seg["dx"], seg["dy"]
        ex, ey = seg["x"] + dx * seg["L"], seg["y"] + dy * seg["L"]
        group = {seg["id"]}
        roll = rng.random()
        if len(self.segs) >= self.max_segs or depth >= 4:
            kind = "room" if roll < 0.35 else "dead"
        elif roll < 0.30:
            kind = "room"
        elif roll < 0.72:
            kind = "junction"
        elif roll < 0.88:
            kind = "bend"
        else:
            kind = "dead"

        if kind == "room" and self._try_room(seg, ex, ey, dx, dy, group):
            seg["end"] = "room"
            return
        left, right = (-dy, dx), (dy, -dx)
        if kind == "junction":
            r2 = rng.random()
            if r2 < 0.55:
                dirs = [left, right]
            elif r2 < 0.75:
                dirs = [left, right, (dx, dy)]
            else:
                dirs = [rng.choice([left, right])] + ([(dx, dy)] if rng.chance(0.5) else [])
        elif kind == "bend":
            dirs = [left, right]
            rng.shuffle(dirs)
            dirs = dirs[:1] if rng.chance(0.8) else dirs   # sometimes try both
        else:
            dirs = []
        made = 0
        rng.shuffle(dirs)
        for d in dirs:
            cid = self.grow(ex, ey, d[0], d[1], depth + 1, set(group))
            if cid is not None:
                group.add(cid)
                made += 1
                if kind == "bend":
                    break
        if made:
            seg["end"] = "junction" if kind == "junction" else "bend"

    def _try_room(self, seg, ex, ey, dx, dy, group) -> bool:
        for wid, dep in ((9, 8), (7, 7), (7, 6), (5, 5)):
            half = wid // 2
            cells = [(ex + dx * v - dy * u, ey + dy * v + dx * u)
                     for v in range(1, dep + 1) for u in range(-half, half + 1)]
            if all(self._free(cx, cy, group) for cx, cy in cells):
                rid = len(self.segs)
                self.segs.append({"id": rid, "room": True, "ex": ex, "ey": ey,
                                  "dx": dx, "dy": dy, "wid": wid, "dep": dep})
                for cx, cy in cells:
                    self._carve(cx, cy, rid)
                return True
        return False

    # -- furnishing ---------------------------------------------------------
    def _center(self, seg, t):
        return seg["x"] + seg["dx"] * t, seg["y"] + seg["dy"] * t

    def _lane(self, seg, t, o):
        cx, cy = self._center(seg, t)
        return cx - seg["dy"] * o, cy + seg["dx"] * o

    def furnish(self):
        grid, objects, rng = self.grid, self.objects, self.rng
        tunnels = [s for s in self.segs if "room" not in s]
        rooms = [s for s in self.segs if "room" in s]

        # dead-end chest (a "minecart chest" at the end of the rail)
        chest_ends = set()
        for seg in tunnels:
            if seg["end"] == "dead" and self.chests < 3 and rng.chance(0.55):
                end = self._center(seg, seg["L"])
                if end not in objects:
                    objects[end] = "cm"
                    chest_ends.add(end)
                    self.chests += 1

        # rails down the middle of the tunnels that have them
        rail_cells = set()
        for seg in tunnels:
            if not seg["rails"]:
                continue
            for t in range(0, seg["L"] + 1):
                c = self._center(seg, t)
                if c not in chest_ends and c not in objects:
                    rail_cells.add(c)
        for c in sorted(rail_cells):
            objects[c] = rail_autotile(c[0], c[1], rail_cells)

        # One abandoned minecart, by default, on the MAIN line (segment 0 -- the one
        # every mineshaft has, and the one a player walking in from the dungeon meets
        # first).  The cell keeps its rail; the game turns this record into a rideable
        # Minecart when the chunk loads (see GamePanel._spawn_chunk_carts).  No RNG is
        # used here, so every existing seed keeps exactly the same layout.
        main = next((s for s in tunnels if s["id"] == 0 and s["rails"]), None)
        if main is None:
            railed = [s for s in tunnels if s["rails"]]
            main = max(railed, key=lambda s: s["L"]) if railed else None
        if main is not None:
            for t in (main["L"] // 2, main["L"] // 2 - 1, 2, 1):
                cell = self._center(main, max(0, min(main["L"], t)))
                if cell in rail_cells:
                    self.carts.append(cell)
                    break

        # support beams (fence posts) every 4 tiles + a torch between them
        for seg in tunnels:
            for k, t in enumerate(range(3, seg["L"] - 1, 4)):
                for o in (-1, 1):
                    lx, ly = self._lane(seg, t, o)
                    bx, by = lx - seg["dy"] * o, ly + seg["dx"] * o     # tile behind the lane
                    if (self.owner.get((lx, ly)) == seg["id"] and (lx, ly) not in objects
                            and grid[by][bx] not in WALK):
                        objects[(lx, ly)] = "F"
                if STRUCTURE_TORCHES and k % 2 == 0:
                    o = 1 if (k // 2) % 2 == 0 else -1
                    lx, ly = self._lane(seg, t + 1, o)
                    bx, by = lx - seg["dy"] * o, ly + seg["dx"] * o
                    if (self.owner.get((lx, ly)) == seg["id"] and (lx, ly) not in objects
                            and grid[by][bx] not in WALK):
                        objects[(lx, ly)] = "L"

        # mine halls: pillars, torches, chest in a far corner
        for room in rooms:
            ex, ey, dx, dy = room["ex"], room["ey"], room["dx"], room["dy"]
            half, dep = room["wid"] // 2, room["dep"]

            def rc(v, u, ex=ex, ey=ey, dx=dx, dy=dy):
                return ex + dx * v - dy * u, ey + dy * v + dx * u

            for v in range(2, dep, 3):
                for u in (-2, 2):
                    if abs(u) <= half and rc(v, u) not in objects:
                        objects[rc(v, u)] = "F"
            for u in (-half, half):
                if STRUCTURE_TORCHES and rc(1, u) not in objects:
                    objects[rc(1, u)] = "L"
            if self.chests < 3 and rng.chance(0.6):
                pos = rc(dep, rng.choice([-half, half]))
                if pos not in objects:
                    objects[pos] = "cm"
                    self.chests += 1

        # cobwebs in corners (variant = which corner of the tile the web hangs in)
        cands = []
        for (x, y) in self.owner:
            if (x, y) in objects:
                continue
            up, dn = grid[y - 1][x] not in WALK, grid[y + 1][x] not in WALK
            lf, rt = grid[y][x - 1] not in WALK, grid[y][x + 1] not in WALK
            if up and lf and not dn and not rt:
                cands.append(((x, y), "Cw0"))
            elif up and rt and not dn and not lf:
                cands.append(((x, y), "Cw1"))
            elif dn and lf and not up and not rt:
                cands.append(((x, y), "Cw2"))
            elif dn and rt and not up and not lf:
                cands.append(((x, y), "Cw3"))
        rng.shuffle(cands)
        for (c, sym) in cands[:rng.randint(3, 8)]:
            objects[c] = sym


def carve_mineshaft(grid, objects, rng, w, h) -> list:
    """Carve one mineshaft network into a dungeon chunk.

    Returns the rail cells that carry a minecart (empty when no shaft was made).
    The cart cell still holds its rail object; the game spawns the rideable
    Minecart on it when the chunk loads.

    Rooted on an existing cave floor tile, so it is always connected to the rest of
    the dungeon (wood floor replaces dirt where a tunnel crosses a cave room).
    """
    mrng = rng.branch("mine_net")
    b = _MineBuilder(grid, objects, mrng, w, h)
    cands = [(x, y) for y in range(5, h - 5) for x in range(5, w - 5)
             if grid[y][x] == "M" and (x, y) not in b.prot]
    if not cands:
        return []
    rx, ry = mrng.choice(cands)
    ax, ay = mrng.choice([(1, 0), (0, 1)])
    a = b.grow(rx, ry, ax, ay, 0, set())
    c = b.grow(rx, ry, -ax, -ay, 0, {a} if a is not None else set())
    if a is None and c is None:
        # no room to dig along either axis from here; try the other axis once
        a = b.grow(rx, ry, ay, ax, 0, set())
        if a is None:
            return []
    b.furnish()
    return list(b.carts)


# ===========================================================================
# STRONGHOLD
# ===========================================================================

# Mineshafts and strongholds are dark, forbidden places: no free torches on their walls or floors.
# Set True to light them again (tunnel torches, hall torches, stronghold torches).
STRUCTURE_TORCHES = False

STREET = 3                           # width of the solid "street" between room slots


class _Room:
    def __init__(self, kind, slot, rect, shape):
        self.kind, self.slot, self.rect, self.shape = kind, slot, rect, shape
        rx, ry, rw, rh = rect
        self.floor: set = set()
        self.ports: list = []        # inside tiles where a corridor/gate enters
        self.open_tiles: list = []   # corridor tile just outside each port (where a door may stand)
        self.aisle_rows: list = []   # cells: rows the corridors may enter on
        self.cx, self.cy = rx + rw // 2, ry + rh // 2


class _Plan:
    def __init__(self, fw, fh):
        self.fw, self.fh = fw, fh
        self.lg = [["S"] * fw for _ in range(fh)]
        self.objs: dict = {}
        self.guards: list = []
        self.rooms: list = []
        self.must_reach: list = []   # tiles that must be reachable from outside
        self.gate_door = (0, 0)
        self.gate_dir = (0, 0)


def _shape_cells(shape, rw, rh) -> set:
    cells = set()
    cx, cy = (rw - 1) / 2.0, (rh - 1) / 2.0
    cut = max(1, min(rw, rh) // 4)
    for dy in range(rh):
        for dx in range(rw):
            if shape == "octagon":
                if (dx + dy < cut or (rw - 1 - dx) + dy < cut
                        or dx + (rh - 1 - dy) < cut or (rw - 1 - dx) + (rh - 1 - dy) < cut):
                    continue
            elif shape == "cross":
                if not (abs(dx - cx) <= max(1, rw // 6) + 0.5 or abs(dy - cy) <= max(1, rh // 6) + 0.5):
                    continue
            elif shape == "round":
                if ((dx - cx) / (rw / 2.0)) ** 2 + ((dy - cy) / (rh / 2.0)) ** 2 > 1.0:
                    continue
            cells.add((dx, dy))
    return cells


def _ports(room, side):
    """Inside tiles on `side` of the room where a corridor may enter."""
    rx, ry, rw, rh = room.rect
    if side == "E":
        cand = [(rx + rw - 1, y) for y in range(ry, ry + rh)]
    elif side == "W":
        cand = [(rx, y) for y in range(ry, ry + rh)]
    elif side == "N":
        cand = [(x, ry) for x in range(rx, rx + rw)]
    else:
        cand = [(x, ry + rh - 1) for x in range(rx, rx + rw)]
    cand = [c for c in cand if c in room.floor]
    if room.kind == "vault":
        cand = [c for c in cand if (c[1] == room.cy if side in "EW" else c[0] == room.cx)]
    elif room.kind == "cells":
        cand = [c for c in cand if side in "EW" and c[1] in room.aisle_rows]
    if room.kind in ("hall", "library", "treasury") and len(cand) > 2:
        cand = cand[1:-1]                      # never in a room corner
    return cand


def _spaced(room, cands):
    """Keep only candidate ports that can't open a gap in the wall beside a door.

    Two corridors leaving the same wall on neighbouring tiles fuse into one
    double-wide opening: only one of them gets a door, so the other is a hole
    that lets you walk straight in and the door becomes pointless.  A new port
    must therefore either reuse an existing port exactly (both corridors then
    share that one doorway) or sit at least two tiles away from every port the
    room already has, so a solid wall tile always separates the doorways.
    """
    have = room.ports
    return [c for c in cands
            if c in have or all(max(abs(c[0] - e[0]), abs(c[1] - e[1])) >= 2 for e in have)]


def _door_every_opening(plan, entry_room):
    """A room that has a door must be sealed by doors on ALL of its openings.

    Doors used to go only on the child end of a corridor, so the parent end of the
    same corridor was a bare gap in the wall.  Corridors in the streets run into
    each other, so you could reach that gap without ever opening the room's own
    door.  Rooms whose door roll failed stay open archways throughout (no door is
    ever bypassed because there isn't one), and the entry hall is guarded by the
    iron gate instead.
    """
    for room in plan.rooms:
        if room is entry_room or room.kind == "vault":
            continue
        if any(plan.objs.get(t) == CASTLE_DOOR for t in room.open_tiles):
            for t in room.open_tiles:
                if t not in plan.objs:
                    plan.objs[t] = CASTLE_DOOR


def _door_leaks(plan) -> bool:
    """True if some door can still be walked around (never the case for a good plan)."""
    lg, fw, fh = plan.lg, plan.fw, plan.fh

    def walk(t):
        return 0 <= t[0] < fw and 0 <= t[1] < fh and lg[t[1]][t[0]] in WALK

    for t, sym in plan.objs.items():
        if sym == CASTLE_DOOR and sum(walk((t[0] + dx, t[1] + dy)) for dx, dy in DIRS4) != 2:
            return True                          # a door must fill a one-tile-wide doorway
    for room in plan.rooms:
        outside = set()
        for (x, y) in room.floor:
            if lg[y][x] not in WALK:
                continue
            for dx, dy in DIRS4:
                n = (x + dx, y + dy)
                if n not in room.floor and walk(n):
                    outside.add(n)
        for (x, y) in outside:                   # two touching doorways = a double-wide gap
            if (x + 1, y) in outside or (x, y + 1) in outside:
                return True
    return False


def _build_plan(rng, cols, rows, sw, sh, portal=None, library=True):
    fw = 2 + cols * sw + STREET * (cols - 1)
    fh = 2 + rows * sh + STREET * (rows - 1)
    plan = _Plan(fw, fh)
    plan.portal = portal         # None, or {"filled": [frame offsets that already hold a skull]}
    lg, objs = plan.lg, plan.objs

    def slot_xy(c, r):
        return 1 + c * (sw + STREET), 1 + r * (sh + STREET)

    nodes = [(c, r) for r in range(rows) for c in range(cols)]

    def nbrs(n):
        return [(n[0] + dx, n[1] + dy) for dx, dy in DIRS4
                if 0 <= n[0] + dx < cols and 0 <= n[1] + dy < rows]

    # ---- layout graph: random spanning tree (DFS = long winding path) + loops ----
    entry = rng.choice(nodes)
    depth, seen, stack, tree = {entry: 0}, {entry}, [entry], []
    while stack:
        cur = stack[-1]
        opts = [m for m in nbrs(cur) if m not in seen]
        if not opts:
            stack.pop()
            continue
        m = rng.choice(opts)
        seen.add(m)
        depth[m] = depth[cur] + 1
        tree.append((cur, m))
        stack.append(m)
    degree = {n: 0 for n in nodes}
    for a, b in tree:
        degree[a] += 1
        degree[b] += 1
    leaves = [n for n in nodes if n != entry and degree[n] == 1]
    if not leaves:
        return None
    deepest = max(depth[n] for n in leaves)
    vault = rng.choice([n for n in leaves if depth[n] == deepest])

    edges = list(tree)
    extra = [(a, b) for a in nodes for b in nbrs(a) if a < b and (a, b) not in tree and (b, a) not in tree
             and vault not in (a, b)]
    rng.shuffle(extra)
    for e in extra[:2]:
        if rng.chance(0.5):
            edges.append(e)

    # ---- room kinds ----
    kinds = {entry: "hall", vault: "vault"}
    others = [n for n in nodes if n not in kinds]
    rng.shuffle(others)
    if others and sw >= 7 and sh >= 6:
        n = others.pop(0)
        kinds[n] = "cells"
    wanted = ["library", "treasury", "library", "hall"] if library else ["treasury", "hall"]
    for n in others:
        k = wanted.pop(0) if wanted else "hall"
        if k == "library" and not (sw >= 9 and sh >= 7):
            k = "treasury"
        kinds[n] = k
    if vault != entry and (sw < 7 or sh < 7):
        return None

    # ---- rooms ----
    rooms = {}
    for n in nodes:
        k = kinds[n]
        x0, y0 = slot_xy(*n)
        shape = "rect"
        if k == "vault":
            rw = rh = 9 if (sw >= 9 and sh >= 9) else 7
            shape = "round"
        elif k == "cells":
            cn = (sw + 1) // 4
            rw = 4 * cn - 1
            rh = 8 if sh >= 8 else min(sh, 6)
        elif k == "library":
            rw, rh = min(sw, 11), min(sh, 9)
        elif k == "treasury":
            rw = rh = min(rng.choice([5, 7]), sw, sh)
        else:
            rw = rng.randint(min(sw, max(5, sw - 3)), sw)
            rh = rng.randint(min(sh, max(5, sh - 3)), sh)
            shapes = ["rect", "rect"]
            if rw >= 6 and rh >= 6:
                shapes.append("octagon")
            if rw >= 7 and rh >= 7:
                shapes.append("cross")
            shape = rng.choice(shapes)
        room = _Room(k, n, (x0 + rng.randint(0, sw - rw), y0 + rng.randint(0, sh - rh), rw, rh), shape)
        for (dx, dy) in _shape_cells(shape, rw, rh):
            room.floor.add((room.rect[0] + dx, room.rect[1] + dy))
        if k == "cells":
            room.aisle_rows = ([room.rect[1] + 3, room.rect[1] + 4] if rh >= 8
                               else list(range(room.rect[1] + 3, room.rect[1] + rh)))
        rooms[n] = room
        plan.rooms.append(room)
        for (x, y) in room.floor:
            lg[y][x] = "O"

    # ---- corridors ----
    def carve_path(cells):
        for (x, y) in cells:
            lg[y][x] = "O"

    for a, b in edges:
        if depth[a] > depth[b]:
            a, b = b, a                              # a = parent side, b = child side
        ra, rb = rooms[a], rooms[b]
        horizontal = a[1] == b[1]
        via = None
        if horizontal:
            left, right = (ra, rb) if a[0] < b[0] else (rb, ra)
            sideL, sideR = "E", "W"
            pl, pr = _ports(left, sideL), _ports(right, sideR)
        else:
            top, bottom = (ra, rb) if a[1] < b[1] else (rb, ra)
            left, right = top, bottom
            if "cells" in (ra.kind, rb.kind):
                # a cell block can only be entered through its side aisle: go via the street beside it
                c = top.slot[0]
                via = "E" if c < cols - 1 else "W"
                sideL = sideR = via
            else:
                via = None
                sideL, sideR = "S", "N"
            pl, pr = _ports(top, sideL), _ports(bottom, sideR)
        pl, pr = _spaced(left, pl), _spaced(right, pr)
        if not pl or not pr:
            return None
        best = None
        for p in pl:
            for q in pr:
                d = abs(p[1] - q[1]) if horizontal else abs(p[0] - q[0])
                key = (d, rng.random())
                if best is None or key < best[0]:
                    best = (key, p, q)
        _, p, q = best
        if horizontal:
            a_out, b_out = (p[0] + 1, p[1]), (q[0] - 1, q[1])
            sx = slot_xy(left.slot[0], left.slot[1])[0] + sw + 1
            path = [(x, a_out[1]) for x in range(a_out[0], sx + 1)]
            step = 1 if b_out[1] >= a_out[1] else -1
            path += [(sx, y) for y in range(a_out[1] + step, b_out[1] + step, step)]
            path += [(x, b_out[1]) for x in range(sx + 1, b_out[0] + 1)]
        elif via:
            o = 1 if via == "E" else -1
            a_out, b_out = (p[0] + o, p[1]), (q[0] + o, q[1])
            c0 = left.slot[0]
            sx = slot_xy(c0, 0)[0] + sw + 1 if via == "E" else slot_xy(c0, 0)[0] - 2
            xs = range(a_out[0], sx + o, o)
            path = [(x, a_out[1]) for x in xs]
            step = 1 if b_out[1] >= a_out[1] else -1
            path += [(sx, y) for y in range(a_out[1] + step, b_out[1] + step, step)]
            path += [(x, b_out[1]) for x in range(sx - o, b_out[0] - o, -o)]
        else:
            a_out, b_out = (p[0], p[1] + 1), (q[0], q[1] - 1)
            sy = slot_xy(left.slot[0], left.slot[1])[1] + sh + 1
            path = [(a_out[0], y) for y in range(a_out[1], sy + 1)]
            step = 1 if b_out[0] >= a_out[0] else -1
            path += [(x, sy) for x in range(a_out[0] + step, b_out[0] + step, step)]
            path += [(b_out[0], y) for y in range(sy + 1, b_out[1] + 1)]
        carve_path(path)
        left.ports.append(p)
        right.ports.append(q)
        left.open_tiles.append(path[0])
        right.open_tiles.append(path[-1])
        # the door goes on the corridor tile next to the CHILD room (the deeper one)
        child_is_first = (rooms[b] is left)
        door = path[0] if child_is_first else path[-1]
        beside = path[1] if child_is_first else path[-2]
        if rb.kind == "vault":
            objs[door] = "Id"
            objs[beside] = "Lv"                      # lever on the approach side
            plan.must_reach.append(beside)
        elif rng.chance(0.75):
            objs[door] = CASTLE_DOOR

    # ---- the gate in the outer wall (entry hall) ----
    er = rooms[entry]
    sides = []
    if entry[0] == 0:
        sides.append(("W", (-1, 0)))
    if entry[0] == cols - 1:
        sides.append(("E", (1, 0)))
    if entry[1] == 0:
        sides.append(("N", (0, -1)))
    if entry[1] == rows - 1:
        sides.append(("S", (0, 1)))
    rng.shuffle(sides)
    gate_done = False
    for side, (gdx, gdy) in sides:
        pts = _spaced(er, _ports(er, side))
        if not pts:
            continue
        p = rng.choice(pts)
        x, y = p
        path = []
        while True:
            x, y = x + gdx, y + gdy
            path.append((x, y))
            if x in (0, fw - 1) or y in (0, fh - 1):
                break
        carve_path(path)
        er.ports.append(p)
        plan.gate_door = path[-1]
        plan.gate_dir = (gdx, gdy)
        objs[path[-1]] = "Id"
        inside = path[-2] if len(path) >= 2 else p
        if inside not in objs:
            objs[inside] = "Lv"
            plan.must_reach.append(inside)
        gate_done = True
        break
    if not gate_done:
        return None

    _door_every_opening(plan, er)

    # ---- furnishing ----
    def reserve_for(room):
        res = set()
        for p in room.ports:
            cur = p
            res.add(cur)
            for _ in range(40):
                if cur == (room.cx, room.cy):
                    break
                ddx, ddy = room.cx - cur[0], room.cy - cur[1]
                if abs(ddx) >= abs(ddy) and ddx != 0:
                    cur = (cur[0] + (1 if ddx > 0 else -1), cur[1])
                elif ddy != 0:
                    cur = (cur[0], cur[1] + (1 if ddy > 0 else -1))
                else:
                    cur = (cur[0] + (1 if ddx > 0 else -1), cur[1])
                res.add(cur)
        return res

    def free(c, res):
        return (0 <= c[0] < fw and 0 <= c[1] < fh and lg[c[1]][c[0]] == "O"
                and c not in objs and c not in res)

    gate_in = plan.gate_door
    for room in plan.rooms:
        res = reserve_for(room)
        rx, ry, rw, rh = room.rect
        k = room.kind
        if room.ports:
            plan.must_reach.append(room.ports[0])

        if k == "hall":
            pts = [(rx + 1, ry + 1), (rx + rw - 2, ry + 1), (rx + 1, ry + rh - 2), (rx + rw - 2, ry + rh - 2)]
            if room.shape != "cross" and rw >= 6 and rh >= 6:
                for (px, py) in pts:
                    if free((px, py), res):
                        objs[(px, py)] = "Wm"
                        tx = px + (1 if px < room.cx else -1)
                        if STRUCTURE_TORCHES and free((tx, py), res):
                            objs[(tx, py)] = "L"
            elif room.shape == "cross":
                for tip in ((room.cx, ry + 1), (room.cx, ry + rh - 2), (rx + 1, room.cy), (rx + rw - 2, room.cy)):
                    if STRUCTURE_TORCHES and free(tip, res):
                        objs[tip] = "L"
            # one or two guards, never right next to the gate
            for _ in range(2 if rw * rh >= 50 else 1):
                spots = [c for c in room.floor if free(c, res)
                         and abs(c[0] - gate_in[0]) + abs(c[1] - gate_in[1]) >= 7
                         and abs(c[0] - room.cx) <= 2 and abs(c[1] - room.cy) <= 2]
                if spots and (room.slot != entry or rng.chance(0.5)):
                    g = rng.choice(spots)
                    plan.guards.append(("undead", g[0], g[1]))

        elif k == "library":
            cx = room.cx
            rows_y = [ry, ry + rh - 1]
            if rh >= 7:
                rows_y += [ry + 2, ry + rh - 3]
            for y in rows_y:
                lo, hi = (rx + 1, rx + rw - 2) if y in (ry, ry + rh - 1) else (rx + 2, rx + rw - 3)
                for x in range(lo, hi + 1):
                    if x == cx and y not in (ry, ry + rh - 1):
                        continue                         # aisle through the middle rows
                    if free((x, y), res):
                        objs[(x, y)] = "Bk"
            tbl = (cx, room.cy)
            if free(tbl, res):
                objs[tbl] = "Le"
            for tip in ((rx, room.cy), (rx + rw - 1, room.cy)):
                if STRUCTURE_TORCHES and free(tip, res):
                    objs[tip] = "L"
            if rng.chance(0.5):
                chest = (cx, ry)
                if chest in objs and objs[chest] == "Bk":
                    del objs[chest]
                if free(chest, res):
                    objs[chest] = "cs"
                    plan.must_reach.append(chest)
            spots = [c for c in room.floor if free(c, res)
                     and abs(c[0] - gate_in[0]) + abs(c[1] - gate_in[1]) >= 7]
            if spots and rng.chance(0.7):
                g = rng.choice(spots)
                plan.guards.append(("undead", g[0], g[1]))

        elif k == "cells":
            cn = (rw + 1) // 4
            double = rh >= 8
            tops = [(ry + 2, [ry + 3], ry, ry + 1)]                 # front row, lever row, back rows
            bots = [(ry + 5, [ry + 4], ry + rh - 1, ry + rh - 2)] if double else []
            all_cells = []
            for i in range(cn):
                x0 = rx + 4 * i
                for (front, lever_rows, back1, back2) in tops + bots:
                    all_cells.append((x0, front, lever_rows[0], back1, back2))
                # partitions between this cell and the next (cell rows + front row)
                if i < cn - 1:
                    sx = x0 + 3
                    for y in list(range(ry, ry + 3)) + (list(range(ry + 5, ry + rh)) if double else []):
                        lg[y][sx] = "S"
            for (x0, front, lever_row, b1, b2) in all_cells:
                # A stronghold is a stone prison: the bars beside each iron
                # cell door are stone fences, not wooden ones.
                objs[(x0, front)] = "Sf"
                objs[(x0 + 2, front)] = "Sf"
                objs[(x0 + 1, front)] = "Id"
                objs[(x0 + 1, lever_row)] = "Lv"
                plan.must_reach.append((x0 + 1, lever_row))
                plan.must_reach.append((x0 + 1, b1))
            chest_at = rng.choice(all_cells) if rng.chance(0.45) else None
            for cell in all_cells:
                x0, front, lever_row, b1, b2 = cell
                spot = (x0 + 1, b1)
                if cell == chest_at:
                    objs[spot] = "cs"
                    plan.must_reach.append(spot)
                elif rng.chance(0.4):
                    plan.guards.append(("undead", spot[0], spot[1]))
            for i in range(cn - 1):
                t = (rx + 4 * i + 3, ry + 3)
                if STRUCTURE_TORCHES and lg[t[1]][t[0]] == "O" and t not in objs:
                    objs[t] = "L"

        elif k == "treasury":
            for (px, py) in ((rx, ry), (rx + rw - 1, ry), (rx, ry + rh - 1), (rx + rw - 1, ry + rh - 1)):
                if free((px, py), res):
                    objs[(px, py)] = "Wm"
            p = room.ports[0] if room.ports else (rx, room.cy)
            fdx = 0 if rx < p[0] < rx + rw - 1 else (-1 if p[0] == rx + rw - 1 else 1)
            fdy = 0 if fdx != 0 else (-1 if p[1] == ry + rh - 1 else 1)
            far = (room.cx + fdx * (rw // 2), room.cy + fdy * (rh // 2))
            if free(far, res):
                objs[far] = "cs"
                plan.must_reach.append(far)
                # A low smooth-stone rail either side of the altar chest,
                # running along the far wall: this is the stronghold's
                # dressed-stone chapel, so it gets the refined fence rather
                # than the prison's rough one. The rails sit PERPENDICULAR to
                # the chest's facing, so they never wall off the only way in.
                if fdx != 0:                      # chest against an E/W wall
                    rails = ((far[0], far[1] - 1), (far[0], far[1] + 1))
                else:                             # chest against a N/S wall
                    rails = ((far[0] - 1, far[1]), (far[0] + 1, far[1]))
                for rail in rails:
                    if free(rail, res):
                        objs[rail] = "Smf"
            for tip in ((room.cx - 1, room.cy), (room.cx + 1, room.cy)):
                if STRUCTURE_TORCHES and free(tip, res) and tip != far:
                    objs[tip] = "L"

        elif k == "vault" and plan.portal is not None:
            # PORTAL STRONGHOLD: the vault holds the Cursed-Skull gate instead of the lava-moat chest.
            from dungeonscraft.netherfall.skull_gate import stamp_gate
            cx, cy = room.cx, room.cy
            stamp_gate(lg, cx, cy, filled=plan.portal.get("filled", ()))
            plan.must_reach.append((cx, cy))
            for (tx_, ty_) in ((cx - 3, cy - 3), (cx + 3, cy - 3), (cx - 3, cy + 3), (cx + 3, cy + 3)):
                if 0 <= tx_ < plan.fw and 0 <= ty_ < plan.fh and lg[ty_][tx_] == "O" and (tx_, ty_) not in objs:
                    objs[(tx_, ty_)] = "L" if STRUCTURE_TORCHES else "Wm"

        elif k == "vault":
            cx, cy = room.cx, room.cy
            p = room.ports[0] if room.ports else (rx, cy)
            ax = 1 if p[0] > cx else (-1 if p[0] < cx else 0)
            ay = 1 if p[1] > cy else (-1 if p[1] < cy else 0)
            big = rw >= 9
            r_island, r_lava = (1.5, 3.2) if big else (1.0, 2.2)
            bridge = {(cx + ax * k2, cy + ay * k2) for k2 in range(0, rw // 2 + 1)}
            for (x, y) in room.floor:
                d = ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5
                if r_island < d <= r_lava and (x, y) not in bridge:
                    lg[y][x] = "A"
            objs[(cx, cy)] = "cs"
            plan.must_reach.append((cx, cy))
            reach = 3 if big else 2
            for (sx_, sy_) in ((-reach, -reach), (reach, -reach), (-reach, reach), (reach, reach)):
                c = (cx + sx_, cy + sy_)
                if lg[c[1]][c[0]] == "O" and c not in objs:
                    objs[c] = "Wm"
                    t = (c[0] + (-1 if sx_ > 0 else 1), c[1])
                    if STRUCTURE_TORCHES and lg[t[1]][t[0]] == "O" and t not in objs:
                        objs[t] = "L"
    # Last line of defence: never hand back a plan whose doors can be walked around.
    return None if _door_leaks(plan) else plan


def _snapshot(grid, objects, monsters):
    return [row[:] for row in grid], dict(objects), list(monsters)


def _restore(snap, grid, objects, monsters):
    for y, row in enumerate(snap[0]):
        grid[y][:] = row
    objects.clear()
    objects.update(snap[1])
    monsters[:] = snap[2]


_STRONGHOLD_SIZES = [(3, 2, 9, 10), (3, 2, 8, 9), (2, 2, 12, 10),
                     (2, 2, 10, 9), (2, 2, 9, 8), (2, 2, 8, 7)]


def carve_stronghold(grid, objects, rng, w, h, monsters, chance=0.28, portal=None, margin=2, library=True) -> bool:
    """Stamp one stronghold into a deep-dungeon chunk (about `chance` of chunks).

    `monsters` is the chunk's [(kind, x, y)] list; it is edited in place (monsters that
    were standing where the stronghold went are dropped, guards are added).  Returns
    True when a stronghold was built; on any failure the chunk is left untouched.
    """
    srng = rng.branch("stronghold")
    if not srng.chance(chance):
        return False
    prot = _near_objects(objects, 2, w, h)
    sizes = srng.sample(_STRONGHOLD_SIZES[:3], 3) + srng.sample(_STRONGHOLD_SIZES[3:], 3)

    for attempt, (cols, rows, sw, sh) in enumerate(sizes):
        fw = 2 + cols * sw + STREET * (cols - 1)
        fh = 2 + rows * sh + STREET * (rows - 1)
        if fw > w - 2 * margin or fh > h - 2 * margin:
            continue
        for _ in range(14):
            fx = srng.randint(margin, w - margin - fw)
            fy = srng.randint(margin, h - margin - fh)
            box = {(x, y) for y in range(fy - 1, fy + fh + 1) for x in range(fx - 1, fx + fw + 1)}
            if box & prot:
                continue
            plan = _build_plan(srng.branch(f"plan{attempt}_{fx}_{fy}"), cols, rows, sw, sh, portal=portal, library=library)
            if plan is None:
                break
            if _stamp(grid, objects, monsters, plan, fx, fy, w, h):
                return True
            break
    return False


def _stamp(grid, objects, monsters, plan, fx, fy, w, h) -> bool:
    snap = _snapshot(grid, objects, monsters)
    fw, fh = plan.fw, plan.fh
    foot = {(fx + x, fy + y) for y in range(fh) for x in range(fw)}

    for (ox, oy) in [o for o in objects if o in foot]:
        del objects[(ox, oy)]
    for y in range(fh):
        for x in range(fw):
            grid[fy + y][fx + x] = plan.lg[y][x]
    for (x, y), sym in plan.objs.items():
        objects[(fx + x, fy + y)] = sym
    monsters[:] = [m for m in monsters if (m[1], m[2]) not in foot]

    gx, gy = plan.gate_door
    out = (fx + gx + plan.gate_dir[0], fy + gy + plan.gate_dir[1])
    if not (1 <= out[0] <= w - 2 and 1 <= out[1] <= h - 2):
        _restore(snap, grid, objects, monsters)
        return False
    if grid[out[1]][out[0]] not in WALK:
        grid[out[1]][out[0]] = "M"
    if out not in objects:
        objects[out] = "Lv"                                   # lever on the outside of the gate

    # The footprint replaced part of the cave: put every walkable area back in touch.
    comps = _components(grid, w, h, skip=foot)
    if not comps:
        _restore(snap, grid, objects, monsters)
        return False
    main = next((c for c in comps if any(objects.get(t) == "u" for t in c)),
                max(comps, key=len))
    main = set(main)
    for comp in comps:
        if comp is main or comp <= main:
            continue
        if not _tunnel(grid, w, h, comp, main, foot):
            _restore(snap, grid, objects, monsters)
            return False
        main |= comp
    # Verify: from outside the gate, every lever / chest / door / room is reachable
    # and the up-stair(s) are still connected to the gate.
    reach = _reachable(grid, objects, w, h, out)
    stairs = [t for t, sym in objects.items() if sym == "u"]
    ok = bool(reach) and (not stairs or any(t in reach for t in stairs))
    for (x, y) in plan.must_reach:
        t = (fx + x, fy + y)
        if t in reach:
            continue
        # a chest is a solid tile: it counts as reachable if you can stand next to it
        if objects.get(t) in SOLID_OBJECTS and any((t[0] + dx, t[1] + dy) in reach for dx, dy in DIRS4):
            continue
        ok = False
        break
    if not ok:
        _restore(snap, grid, objects, monsters)
        return False

    for (kind, x, y) in plan.guards:
        c = (fx + x, fy + y)
        if c in reach and c not in objects and grid[c[1]][c[0]] == "O":
            monsters.append((kind, c[0], c[1]))
    return True