"""Nether fortresses: one walled compound covering 4 chunks.

The shape is a random tetromino (square, line, L, T, S, any rotation).  Everything is
derived from the world seed and the chunk coordinate, so each chunk can build its own
quarter without knowing whether the others exist yet.
"""
from __future__ import annotations
import random

from dungeonscraft.netherfall import constants as C

REGION = 6                      # one fortress per REGION x REGION chunks
_BASE = (((0, 0), (1, 0), (0, 1), (1, 1)),      # square
         ((0, 0), (1, 0), (2, 0), (3, 0)),      # line
         ((0, 0), (0, 1), (0, 2), (1, 2)),      # L
         ((0, 0), (1, 0), (2, 0), (1, 1)),      # T
         ((1, 0), (2, 0), (0, 1), (1, 1)))      # S
_NETHER = {"Sf": "Ff", "Smf": "Qf", "Wm": "Wq",
           "Cd": "Fd"}                          # overworld pieces -> the Nether's own


def _shape(rnd: random.Random):
    cells = rnd.choice(_BASE)
    if rnd.random() < 0.5:
        cells = [(-x, y) for x, y in cells]      # mirrored
    for _ in range(rnd.randrange(4)):
        cells = [(-y, x) for x, y in cells]      # rotated
    mx, my = min(x for x, _ in cells), min(y for _, y in cells)
    return [(x - mx, y - my) for x, y in cells]


def fortress_chunks(seed: int, cx: int, cy: int):
    """The 4 chunks of the fortress that includes (cx, cy), or None."""
    rx, ry = cx // REGION, cy // REGION
    rnd = random.Random(f"fortress:{int(seed)}:{rx}:{ry}")
    shape = _shape(rnd)
    bw, bh = max(x for x, _ in shape) + 1, max(y for _, y in shape) + 1
    spots = [(ox, oy) for ox in range(REGION - bw) for oy in range(REGION - bh)]
    rnd.shuffle(spots)
    for ox, oy in spots:
        cells = {(rx * REGION + ox + x, ry * REGION + oy + y) for x, y in shape}
        if C.ARENA_CHUNK not in cells:
            return cells if (cx, cy) in cells else None
    return None


def _gate_tiles(side, w, h, depth):
    """3-wide strip in the middle of one side of a chunk, `depth` tiles in from the edge."""
    dx, dy = side
    for k in (-1, 0, 1):
        if dx:
            yield (1 + depth if dx < 0 else w - 2 - depth), h // 2 + k
        else:
            yield w // 2 + k, (1 + depth if dy < 0 else h - 2 - depth)


def clear_approaches(grid, objects, seed: int, cx: int, cy: int) -> None:
    """In a chunk NEXT TO a fortress: dry ground in front of its entrances."""
    h, w = len(grid), len(grid[0])
    for side in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        if fortress_chunks(seed, cx + side[0], cy + side[1]):
            for depth in range(4):
                for x, y in _gate_tiles(side, w, h, depth):
                    grid[y][x] = "M"
                    objects.pop((x, y), None)


def stamp(grid, objects, monsters, rng, cx: int, cy: int, cells) -> None:
    """Build this chunk's part of the compound."""
    from dungeonscraft.worldgen.structures import carve_stronghold
    h, w = len(grid), len(grid[0])
    objects.clear()
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            grid[y][x] = "O"

    # outer wall: only on sides with no neighbouring fortress chunk
    wall = set()
    outer = [s for s in ((-1, 0), (1, 0), (0, -1), (0, 1)) if (cx + s[0], cy + s[1]) not in cells]
    for dx, dy in outer:
        if dx:
            wall |= {(1 if dx < 0 else w - 2, y) for y in range(1, h - 1)}
        else:
            wall |= {(x, 1 if dy < 0 else h - 2) for x in range(1, w - 1)}
    for dx, dy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):         # inner corners of L / T / S
        if (cx + dx, cy) in cells and (cx, cy + dy) in cells and (cx + dx, cy + dy) not in cells:
            wall.add((1 if dx < 0 else w - 2, 1 if dy < 0 else h - 2))
    for side in outer:
        wall -= set(_gate_tiles(side, w, h, 0))
    for x, y in wall:
        grid[y][x] = "S"

    # one stronghold building per chunk; retry if it fails or breaks the outer wall
    for attempt in range(16):
        snap = [row[:] for row in grid], dict(objects), list(monsters)
        built = carve_stronghold(grid, objects, rng.branch(f"hall{attempt}"), w, h, monsters,
                                 chance=1.0, margin=4, library=False)      # margin: a courtyard path around it
        if built and all(grid[y][x] == "S" and (x, y) not in objects for x, y in wall):
            break
        for y in range(h):
            grid[y][:] = snap[0][y]
        objects.clear()
        objects.update(snap[1])
        monsters[:] = snap[2]
    for pos, sym in list(objects.items()):
        objects[pos] = _NETHER.get(sym, sym)

    # crimson posts beside each entrance, nether-brick posts across the open courtyard
    def open_ground(x, y):
        return all(grid[y + j][x + i] == "O" and (x + i, y + j) not in objects
                   for i in (-1, 0, 1) for j in (-1, 0, 1))

    for dx, dy in outer:
        for k in (-2, 2):
            p = ((2 if dx < 0 else w - 3), h // 2 + k) if dx else (w // 2 + k, (2 if dy < 0 else h - 3))
            if grid[p[1]][p[0]] == "O" and p not in objects:
                objects[p] = "Nf"
    for y in range(3, h - 3, 6):
        for x in range(3, w - 3, 6):
            if open_ground(x, y):
                objects[(x, y)] = "Ff"