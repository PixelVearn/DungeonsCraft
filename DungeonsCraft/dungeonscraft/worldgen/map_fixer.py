"""
map_fixer.py
------------
Two entry points:

  fix_map_post_gen(rows)
      Lightweight — called automatically after procedural generation.
      Only does what the generator can't guarantee itself:
        1. Pad short rows
        2. Unknown tile → '.'
      Does NOT touch walls, water, or roads — the generator already
      handles those correctly and re-running fixers fights the generator.

  fix_map_sandbox(rows)
      Full cleanup — called after a player hand-edits tiles in the
      sandbox editor, where anything can be placed anywhere:
        1. All post-gen steps
        2. Border enforcement   — outer ring is always '#'
        3. Isolated wall removal — '#' with 0 wall neighbours → '.'
        4. Isolated floor fill  — floor fully enclosed by walls → '#'
        5. Isolated road cleanup — lone road tile → '.'

      No shore/corner auto-tiling. Sandbox placement is retro/flat —
      every tile (wall, water, floor, road) is a single fixed symbol.
      What you place is what you get, Minecraft-style.

Sandbox helpers place_tile() and flood_fill() use fix_map_sandbox().

Returns a new list[str] — original is never mutated.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Known tile sets
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Known tile sets — flat retro model, one symbol per terrain type
# ---------------------------------------------------------------------------

WATER_TILES  = {"~"}
HOLE_TILES   = {"H"}     # dug dirt — solid, drawn with autotiled shores
SAND_TILES   = {"x"}
ROAD_TILES_S = {"9"}
SOLID_TILES  = {"#", "V", "g", "i", "b"} | WATER_TILES | HOLE_TILES
FLOOR_TILES  = {".", "M", "N"} | SAND_TILES | ROAD_TILES_S
OBJECT_TILES = {"u", "d", "h", "Le", "T", "c", "C", "$", "p", "|", "D", "Tc", "Fu", "L"}
ALL_KNOWN    = SOLID_TILES | FLOOR_TILES | OBJECT_TILES



# ---------------------------------------------------------------------------
# Post-generation entry point  (lightweight — safe to always call)
# ---------------------------------------------------------------------------

def fix_map_post_gen(rows: list[str]) -> list[str]:
    """
    Minimal cleanup after procedural generation.
    Only pads rows and removes unknown symbols — nothing else.
    The generator's own water tiler, wall placer, and road carver
    are already correct; running heavier fixers here fights them.
    """
    if not rows:
        return rows

    grid = [list(row) for row in rows]
    h = len(grid)
    w = max(len(r) for r in grid)

    for r in grid:
        while len(r) < w:
            r.append(".")

    _fix_unknown(grid, w, h)

    return ["".join(row) for row in grid]


# Keep old name as alias so existing call-sites don't break.
# Callers that used fix_map() after generation should switch to
# fix_map_post_gen(); callers in the sandbox editor should switch
# to fix_map_sandbox().
def fix_map(rows: list[str]) -> list[str]:
    """Alias → fix_map_post_gen. Kept for backwards compatibility."""
    return fix_map_post_gen(rows)


# ---------------------------------------------------------------------------
# Sandbox entry point  (full cleanup after hand-editing)
# ---------------------------------------------------------------------------

def fix_map_sandbox(rows: list[str]) -> list[str]:
    """
    Full cleanup pass for sandbox/editor mode.
    Safe to call multiple times (idempotent).
    """
    if not rows:
        return rows

    grid = [list(row) for row in rows]
    h = len(grid)
    w = max(len(r) for r in grid)

    for r in grid:
        while len(r) < w:
            r.append(".")

    _fix_borders(grid, w, h)
    _fix_unknown(grid, w, h)
    _fix_isolated_walls(grid, w, h)
    _fix_isolated_floor(grid, w, h)
    _fix_isolated_road(grid, w, h)

    return ["".join(row) for row in grid]


# ---------------------------------------------------------------------------
# Individual fixers  (used by fix_map_sandbox)
# ---------------------------------------------------------------------------

def _fix_unknown(grid, w, h):
    """Replace any unrecognised tile symbol with '.'."""
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            if grid[y][x] not in ALL_KNOWN:
                grid[y][x] = "."


def _fix_borders(grid, w, h):
    """Outer ring must always be '#', preserving exit gaps on the bottom row."""
    bottom_gaps = {x: grid[h-1][x] for x in range(w) if grid[h-1][x] != "#"}

    for x in range(w):
        grid[0][x] = "#"
        grid[h - 1][x] = "#"
    for y in range(h):
        grid[y][0] = "#"
        grid[y][w - 1] = "#"

    for x, tile in bottom_gaps.items():
        if 0 < x < w - 1:
            grid[h-1][x] = tile


def _fix_isolated_walls(grid, w, h):
    """
    Remove interior wall tiles with ≤1 wall neighbour (isolated pixel or
    dead-end stub). Runs until stable. Only touches interior tiles so
    the border ring is never erased.
    """
    changed = True
    while changed:
        changed = False
        for y in range(1, h - 1):
            for x in range(1, w - 1):
                if grid[y][x] != "#":
                    continue
                n = sum(
                    1 for dx, dy in ((0,-1),(0,1),(1,0),(-1,0))
                    if 0 <= x+dx < w and 0 <= y+dy < h
                    and grid[y+dy][x+dx] == "#"
                )
                if n == 0:
                    grid[y][x] = "."
                    changed = True


def _fix_isolated_floor(grid, w, h):
    """
    Fill floor tiles that are completely enclosed by walls on all 4 sides.
    These are generation artefacts — single floor pixels inside a solid
    wall block that the player can never reach.
    """
    changed = True
    while changed:
        changed = False
        for y in range(1, h - 1):
            for x in range(1, w - 1):
                if grid[y][x] not in FLOOR_TILES:
                    continue
                n = sum(
                    1 for dx, dy in ((0,-1),(0,1),(1,0),(-1,0))
                    if 0 <= x+dx < w and 0 <= y+dy < h
                    and grid[y+dy][x+dx] == "#"
                )
                if n == 4:
                    grid[y][x] = "#"
                    changed = True


def _fix_isolated_road(grid, w, h):
    """Lone road tile with no road neighbours → grass."""
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            if grid[y][x] not in ROAD_TILES_S:
                continue
            n = sum(
                1 for dx, dy in ((0,-1),(0,1),(1,0),(-1,0))
                if 0 <= x+dx < w and 0 <= y+dy < h
                and grid[y+dy][x+dx] in ROAD_TILES_S
            )
            if n == 0:
                grid[y][x] = "."


# ---------------------------------------------------------------------------
# Sandbox helpers
# ---------------------------------------------------------------------------

def place_tile(rows: list[str], tx: int, ty: int, symbol: str) -> list[str]:
    """Place a single tile and run the full sandbox fixer."""
    grid = [list(row) for row in rows]
    h, w = len(grid), len(grid[0]) if grid else 0
    if 0 <= tx < w and 0 <= ty < h:
        grid[ty][tx] = symbol
    return fix_map_sandbox(["".join(row) for row in grid])


def flood_fill(rows: list[str], tx: int, ty: int, symbol: str) -> list[str]:
    """Flood-fill from (tx, ty) then run the full sandbox fixer."""
    grid = [list(row) for row in rows]
    h, w = len(grid), len(grid[0]) if grid else 0
    if not (0 <= tx < w and 0 <= ty < h):
        return rows

    target = grid[ty][tx]
    if target == symbol:
        return rows

    stack = [(tx, ty)]
    while stack:
        cx, cy = stack.pop()
        if not (0 <= cx < w and 0 <= cy < h):
            continue
        if grid[cy][cx] != target:
            continue
        grid[cy][cx] = symbol
        for dx, dy in ((0,-1),(0,1),(1,0),(-1,0)):
            stack.append((cx+dx, cy+dy))

    return fix_map_sandbox(["".join(row) for row in grid])