"""
lava_gen.py -- where lava is generated
--------------------------------------
Minecraft puts its lava lakes underground (more of them the deeper you go) and
only very rarely on the surface.  Same here:

    dungeon level 1   ~45 % of chunks have a pool (small)
    dungeon level 2   ~80 % of chunks have 1-3 pools (bigger)
    overworld         ONLY in the desert, and rarely (~12 % of desert chunks)
                      -- never in grass / coast / sea / villages

Both functions use their own RNG branch ("lava"), called AFTER everything else
has been generated, so adding lava never changes any other part of an existing
seed's world: same terrain, same monsters, same ores -- just with lava on top.

A pool is placed only where it cannot hurt the layout:
  * only on plain floor ("M" in dungeons, sand "x" in the desert),
  * never next to a stair / chest / door / tree / any other object,
  * never within 2 tiles of a monster spawn (4 in the desert),
  * in a dungeon it must keep every walkable area connected (a pool may never
    cut a corridor in two, so you can always reach the stairs),
  * with a 1-tile walkway between it and the walls of its room.
"""
from __future__ import annotations

from collections import deque

LAVA = "A"
WALKABLE = "MNO"

DUNGEON_CHANCE = {1: 0.45, 2: 0.80}
DESERT_CHANCE = 0.12


def _ellipse(rng, cx, cy, rx, ry, ragged=True):
    cells = []
    for dy in range(-ry, ry + 1):
        for dx in range(-rx, rx + 1):
            d = (dx / (rx + 0.35)) ** 2 + (dy / (ry + 0.35)) ** 2
            if d > 1.0:
                continue
            if ragged and d > 0.55 and rng.chance(0.28):
                continue                       # ragged edge, not a perfect oval
            cells.append((cx + dx, cy + dy))
    return cells


def _near(points, cells, dist):
    for (px, py) in points:
        for (x, y) in cells:
            if abs(px - x) <= dist and abs(py - y) <= dist:
                return True
    return False


def _components(grid, w, h) -> int:
    seen = set()
    n = 0
    for y in range(h):
        for x in range(w):
            if grid[y][x] not in WALKABLE or (x, y) in seen:
                continue
            n += 1
            q = deque([(x, y)])
            seen.add((x, y))
            while q:
                cx, cy = q.popleft()
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, ny = cx + dx, cy + dy
                    if (0 <= nx < w and 0 <= ny < h and (nx, ny) not in seen
                            and grid[ny][nx] in WALKABLE):
                        seen.add((nx, ny))
                        q.append((nx, ny))
    return n


def carve_dungeon_lava(grid, objects, monsters, rooms, rng, w, h, depth) -> int:
    """Carve lava pools into the rooms of a dungeon chunk (grid = list of lists of
    chars).  `monsters` = [(kind, x, y)], `rooms` = [(x, y, w, h)].  Returns pools made."""
    if not rng.chance(DUNGEON_CHANCE.get(depth, DUNGEON_CHANCE[2])):
        return 0
    if depth == 1:
        want = 2 if rng.chance(0.15) else 1
        max_rx, max_ry = 3, 2
    else:
        want = rng.randint(1, 3)
        max_rx, max_ry = 4, 3

    obj_pts = list(objects.keys())
    mon_pts = [(m[1], m[2]) for m in monsters]
    order = list(rooms)
    rng.shuffle(order)
    made = 0
    for (rx0, ry0, rw, rh) in order:
        if made >= want:
            break
        if rw < 5 or rh < 5:
            continue
        # leave a 1-tile walkway between the pool and the room's walls
        rx = rng.randint(1, max(1, min(max_rx, (rw - 3) // 2)))
        ry = rng.randint(1, max(1, min(max_ry, (rh - 3) // 2)))
        lo_x, hi_x = rx0 + 1 + rx, rx0 + rw - 2 - rx
        lo_y, hi_y = ry0 + 1 + ry, ry0 + rh - 2 - ry
        if lo_x > hi_x or lo_y > hi_y:
            continue
        cx, cy = rng.randint(lo_x, hi_x), rng.randint(lo_y, hi_y)
        cells = _ellipse(rng, cx, cy, rx, ry)
        if len(cells) < 3:
            continue
        if any(not (1 <= x < w - 1 and 1 <= y < h - 1) or grid[y][x] != "M" for x, y in cells):
            continue
        if _near(obj_pts, cells, 1) or _near(mon_pts, cells, 2):
            continue
        before = _components(grid, w, h)
        for x, y in cells:
            grid[y][x] = LAVA
        if _components(grid, w, h) != before:        # would cut the level in two: undo
            for x, y in cells:
                grid[y][x] = "M"
            continue
        made += 1
    return made


def add_desert_lava(rows, objects, rng, monsters=()) -> list:
    """Rarely drop one lava pool into a desert chunk.  `rows` = list of str (modified
    in place), returns the list of lava cells (empty if none)."""
    h = len(rows)
    w = len(rows[0]) if h else 0
    if w < 24 or h < 24 or not rng.chance(DESERT_CHANCE):
        return []
    obj_pts = list(objects.keys())
    mon_pts = [(m[1], m[2]) for m in monsters]
    for _ in range(14):
        rx, ry = rng.randint(1, 3), rng.randint(1, 2)
        cx = rng.randint(8, w - 9)
        cy = rng.randint(8, h - 9)
        if cx < 13 and cy < 13:                      # keep clear of the player's spawn corner
            continue
        cells = _ellipse(rng, cx, cy, rx, ry)
        if len(cells) < 3:
            continue
        # the pool AND a 2-tile ring around it must be plain sand
        ring = [(x + dx, y + dy) for x, y in cells for dx in range(-2, 3) for dy in range(-2, 3)]
        if any(not (1 <= x < w - 1 and 1 <= y < h - 1) or rows[y][x] != "x" for x, y in ring):
            continue
        if _near(obj_pts, cells, 3) or _near(mon_pts, cells, 4):
            continue
        grid = [list(r) for r in rows]
        for x, y in cells:
            grid[y][x] = LAVA
        rows[:] = ["".join(r) for r in grid]
        return cells
    return []
