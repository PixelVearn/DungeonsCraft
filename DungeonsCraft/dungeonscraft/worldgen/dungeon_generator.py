"""
dungeon_generator.py
--------------------
Generates dungeon chunks for L1 (rock walls) and L2 (stone walls).

Key design:
  - Each chunk is a self-contained room/corridor layout
  - Mineshaft PATCHES are carved into chunks as biome zones (wood floor+walls)
    NOT as entire separate levels — just like a lake is a zone in the overworld
  - Rails are placed inside mineshaft patches using full auto-tile connection logic
  - Stairs link to the overworld stair registry (connected, not parallel)

Rail auto-tiling works exactly like wall auto-tiling:
  For each rail cell check N/E/S/W neighbours that are also rails,
  then pick the matching sprite from Rails_pos.txt layout.
"""

from __future__ import annotations
from collections import deque
from dungeonscraft.world.plants import scatter_cave_mushrooms
from dungeonscraft.worldgen.lava_gen import carve_dungeon_lava
from dungeonscraft.worldgen.seed_generator import SeededRNG
from dungeonscraft.world.world_state import ChunkData, CHUNK_W, CHUNK_H


# ---------------------------------------------------------------------------
# Shared room carver
# ---------------------------------------------------------------------------

def _blank_grid(w: int, h: int, fill: str = "#") -> list[list[str]]:
    return [[fill] * w for _ in range(h)]


def _carve_rooms(
    grid: list[list[str]],
    rng: SeededRNG,
    w: int,
    h: int,
    floor_tile: str,
    num_rooms: int = 6,
) -> list[tuple[int, int, int, int]]:
    """Carve rectangular rooms + L-corridors. Returns room list (rx,ry,rw,rh)."""

    def carve(gx, gy, gw, gh):
        for dy in range(gh):
            for dx in range(gw):
                nx, ny = gx + dx, gy + dy
                if 1 <= nx < w - 1 and 1 <= ny < h - 1:
                    grid[ny][nx] = floor_tile

    rooms: list[tuple[int, int, int, int]] = []
    attempts = 0
    while len(rooms) < num_rooms and attempts < 300:
        attempts += 1
        rw2 = rng.randint(4, 9)
        rh2 = rng.randint(3, 7)
        rx = rng.randint(2, w - rw2 - 2)
        ry = rng.randint(2, h - rh2 - 2)
        overlap = any(
            rx - 1 < ox + ow + 1 and rx + rw2 + 1 > ox - 1 and
            ry - 1 < oy + oh + 1 and ry + rh2 + 1 > oy - 1
            for ox, oy, ow, oh in rooms
        )
        if overlap:
            continue
        carve(rx, ry, rw2, rh2)
        rooms.append((rx, ry, rw2, rh2))

    if not rooms:
        carve(2, 2, 8, 5)
        rooms = [(2, 2, 8, 5)]

    # Connect rooms with 2-wide corridors
    cor_rng = rng.branch("corridors")
    shuffled = list(rooms)
    cor_rng.shuffle(shuffled)
    for i in range(len(shuffled) - 1):
        ax, ay, aw, ah = shuffled[i]
        bx, by, bw, bh = shuffled[i + 1]
        cx1, cy1 = ax + aw // 2, ay + ah // 2
        cx2, cy2 = bx + bw // 2, by + bh // 2
        x0, x1 = min(cx1, cx2), max(cx1, cx2)
        for x in range(x0, x1 + 1):
            for dy in range(2):
                ny = cy1 + dy
                if 1 <= x < w - 1 and 1 <= ny < h - 1:
                    grid[ny][x] = floor_tile
        y0, y1 = min(cy1, cy2), max(cy1, cy2)
        for y in range(y0, y1 + 1):
            for dx in range(2):
                nx = cx2 + dx
                if 1 <= nx < w - 1 and 1 <= y < h - 1:
                    grid[y][nx] = floor_tile

    # Enforce border
    for x in range(w):
        grid[0][x] = "#"
        grid[h - 1][x] = "#"
    for y in range(h):
        grid[y][0] = "#"
        grid[y][w - 1] = "#"

    return rooms


def _clear_around(grid, w, h, tx, ty, floor_tile):
    for dy in range(-1, 2):
        for dx in range(-1, 2):
            nx, ny = tx + dx, ty + dy
            if 1 <= nx < w - 1 and 1 <= ny < h - 1:
                grid[ny][nx] = floor_tile


def _maybe_carve_special_room(grid, rooms, objects, w, h, floor_tile, rng,
                              room_floor_char, door_symbol,
                              wall_symbol=None, chest_symbol=None, chance=0.35):
    """
    Doors are meant to be a rare, special find — NOT a fixture on every
    room. This picks AT MOST one room per dungeon (odds set by `chance`)
    and turns it into a small sealed room: re-floored with
    `room_floor_char` ("N" wood for the L1 underground house, "O" stone
    for the L2 stronghold room) and closed behind exactly one
    `door_symbol`. Every other room in the dungeon is left completely
    untouched — open, doorless, exactly as if this function didn't run.

    Getting the seal actually airtight turned out to need more than a
    predictive check. The first pass only required a room to have
    exactly one "genuine corridor" connection (a gap where the tile one
    step further out is ALSO open floor) — but a gap can be open floor
    that dead-ends immediately (nothing beyond it) and still not count
    as a "genuine corridor" by that test, while still being a real,
    walkable opening a player could step through. Worse, re-flooring the
    room can accidentally MERGE with an unrelated, already-unsealed area
    that happens to use the same floor character next door (a mineshaft
    patch also uses wood floor "N"), silently reconnecting the "sealed"
    room to the rest of the dungeon.

    Rather than trying to enumerate every such case ahead of time, this
    now VERIFIES the result directly: after tentatively placing the
    door and re-flooring, it flood-fills the room's own floor and checks
    that literally nothing borders it except solid tiles/objects and the
    door cell itself. If anything leaks, the whole change is reverted
    tile-for-tile and the next candidate room is tried instead. If no
    room in the dungeon can be fully sealed, no special room is placed
    at all that dungeon — matching the "rare, sometimes absent" intent
    rather than ever shipping a half-sealed door.

    `wall_symbol`, if given (e.g. "S" for explicit stone), also re-skins
    every wall tile immediately surrounding the room to match — so the
    stronghold room reads as a distinct stone structure rather than
    blending into the depth's default wall material. Left as None for
    the wood house, which instead relies on world_map's existing
    wood-floor-adjacency wall blend (the same trick the mineshaft
    patches use).

    `chest_symbol`, if given (e.g. "c" for the house, "cs" for the
    stronghold), places exactly one chest inside the room once it's
    confirmed sealed — this is the ONLY guaranteed treasure in either
    dungeon type; everything else is down to a mineshaft patch's own
    independent chance. The symbol chosen here is what determines which
    loot table the chest rolls from when opened (see
    GamePanel._CHEST_LOOT_KIND).
    """
    special_rng = rng.branch("special_room")
    if not rooms or special_rng.random() > chance:
        return

    # Anything that's inherently solid (never needs a door/wall check)
    # or a placed object that already blocks movement — either one is a
    # legitimate seal, not a leak, if it happens to border the room.
    SOLID_CHARS = {"#", "S", "~", "H", "g", "i", "b", "V"}
    BLOCKING_OBJECTS = {"c", "cm", "cs", "|", "D", "Id", "Io", "Tc", "Fu", "An",
                        "Wr", "Ws", "Ww", "Wm", "Wo"}

    def leads_somewhere(cell, ox, oy):
        cx, cy = cell
        nx, ny = cx + ox, cy + oy
        return 0 <= nx < w and 0 <= ny < h and grid[ny][nx] == floor_tile

    def find_good_runs(rx, ry, rw2, rh2):
        edge_defs = [
            (lambda: [(x, ry - 1) for x in range(rx, rx + rw2)],       (0, -1)),
            (lambda: [(x, ry + rh2) for x in range(rx, rx + rw2)],     (0, 1)),
            (lambda: [(rx - 1, y) for y in range(ry, ry + rh2)],       (-1, 0)),
            (lambda: [(rx + rw2, y) for y in range(ry, ry + rh2)],     (1, 0)),
        ]
        runs = []
        for cells_fn, (ox, oy) in edge_defs:
            edge_cells = cells_fn()
            i, n = 0, len(edge_cells)
            while i < n:
                x, y = edge_cells[i]
                if not (0 <= x < w and 0 <= y < h) or grid[y][x] != floor_tile:
                    i += 1
                    continue
                j = i
                while j < n:
                    ex, ey = edge_cells[j]
                    if 0 <= ex < w and 0 <= ey < h and grid[ey][ex] == floor_tile:
                        j += 1
                    else:
                        break
                run = edge_cells[i:j]
                if any(leads_somewhere(c, ox, oy) for c in run):
                    runs.append((run, ox, oy))
                i = j
        return runs

    def verify_sealed(rx, ry, rw2, rh2, door_cell):
        """Flood-fill the room's OWN floor (post-transformation) and
        confirm every tile bordering that floor is either the door,
        something solid, or a blocking object — i.e. there is truly no
        other way out."""
        start = None
        for y in range(ry, ry + rh2):
            for x in range(rx, rx + rw2):
                if grid[y][x] == room_floor_char:
                    start = (x, y)
                    break
            if start:
                break
        if start is None:
            return False

        seen = {start}
        queue = deque([start])
        while queue:
            cx, cy = queue.popleft()
            for ddx, ddy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = cx + ddx, cy + ddy
                if (nx, ny) in seen or not (0 <= nx < w and 0 <= ny < h):
                    continue
                if grid[ny][nx] == room_floor_char:
                    seen.add((nx, ny))
                    queue.append((nx, ny))

        for (cx, cy) in seen:
            for ddx, ddy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = cx + ddx, cy + ddy
                if (nx, ny) in seen or not (0 <= nx < w and 0 <= ny < h):
                    continue
                if (nx, ny) == door_cell:
                    continue
                if grid[ny][nx] in SOLID_CHARS:
                    continue
                if objects.get((nx, ny)) in BLOCKING_OBJECTS:
                    continue
                return False  # a real leak
        return True

    candidates = list(rooms)
    special_rng.shuffle(candidates)

    for (rx, ry, rw2, rh2) in candidates:
        good_runs = find_good_runs(rx, ry, rw2, rh2)
        if len(good_runs) != 1:
            # 0 connections (shouldn't happen, but leave it alone if so)
            # or 2+ connections (a through-room — sealing one side would
            # leave the other wide open). Either way, skip this room.
            continue

        chosen_run, cox, coy = good_runs[0]
        good_cells = [c for c in chosen_run if leads_somewhere(c, cox, coy)]
        door_cell = good_cells[len(good_cells) // 2]
        if door_cell in objects:
            continue  # something (a stair?) already claimed the one spot

        # Snapshot everything this transformation could touch, so a
        # failed verification can be undone tile-for-tile.
        box_x0, box_y0 = max(0, rx - 1), max(0, ry - 1)
        box_x1, box_y1 = min(w - 1, rx + rw2), min(h - 1, ry + rh2)
        snap_grid = {
            (x, y): grid[y][x]
            for y in range(box_y0, box_y1 + 1)
            for x in range(box_x0, box_x1 + 1)
        }
        snap_objects = {pos: objects.get(pos) for pos in snap_grid}

        # Apply: re-floor interior, door + wall off the gap's redundant
        # width, re-skin the perimeter if requested.
        for y in range(ry, ry + rh2):
            for x in range(rx, rx + rw2):
                if grid[y][x] == floor_tile:
                    grid[y][x] = room_floor_char
        fill_symbol = wall_symbol if wall_symbol else "#"
        for cell in chosen_run:
            if cell != door_cell:
                cx, cy = cell
                grid[cy][cx] = fill_symbol
        objects[door_cell] = door_symbol
        if wall_symbol:
            for y in range(ry - 1, ry + rh2 + 1):
                for x in range(rx - 1, rx + rw2 + 1):
                    if 0 <= x < w and 0 <= y < h and grid[y][x] == "#":
                        grid[y][x] = wall_symbol

        if verify_sealed(rx, ry, rw2, rh2, door_cell):
            if chest_symbol:
                interior_cells = [
                    (x, y)
                    for y in range(ry, ry + rh2)
                    for x in range(rx, rx + rw2)
                    if grid[y][x] == room_floor_char and (x, y) not in objects
                ]
                if interior_cells:
                    chest_pos = special_rng.choice(interior_cells)
                    objects[chest_pos] = chest_symbol
            return  # genuinely sealed — done for this dungeon

        # Leak found — revert this room to exactly how it was and try
        # the next candidate instead of shipping a half-sealed room.
        for (x, y), ch in snap_grid.items():
            grid[y][x] = ch
        for pos, val in snap_objects.items():
            if val is None:
                objects.pop(pos, None)
            else:
                objects[pos] = val

    # No room in this dungeon could be fully sealed — no special room
    # this time, rather than a broken one.


# ---------------------------------------------------------------------------
# Mineshaft patch carver
# ---------------------------------------------------------------------------

def _carve_mineshaft_patch(
    grid: list[list[str]],
    objects: dict[tuple[int, int], str],
    rng: SeededRNG,
    w: int,
    h: int,
    num_patches: int = 1,
):
    """
    Carve 1-2 mineshaft patches into an existing dungeon grid.
    Patches use wood floor 'N'. The walls around them become wood '#' visually
    (handled by wall_type blending in renderer — we just mark patch cells with 'N').
    Rail objects are placed inside with full auto-tile connection logic.
    """
    patch_rng = rng.branch("mineshaft_patches")
    placed_rails: set[tuple[int, int]] = set()

    for patch_i in range(num_patches):
        # Find a floor region to overwrite with wood
        prw = patch_rng.randint(5, 10)
        prh = patch_rng.randint(4, 7)
        prx = patch_rng.randint(3, w - prw - 3)
        pry = patch_rng.randint(3, h - prh - 3)

        # Only overwrite existing floor tiles (M) — never walls
        patch_cells: list[tuple[int, int]] = []
        for dy in range(prh):
            for dx in range(prw):
                nx, ny = prx + dx, pry + dy
                if 1 <= nx < w - 1 and 1 <= ny < h - 1 and grid[ny][nx] == "M":
                    grid[ny][nx] = "N"
                    patch_cells.append((nx, ny))

        if not patch_cells:
            continue

        # Place rail lines inside this patch
        _place_rails_in_patch(grid, objects, patch_rng, patch_cells, w, h, placed_rails)

        # Maybe a chest, sitting on the patch's own wood floor, clear of
        # any rail or other object — a mineshaft doesn't always have
        # one (real minecart chests are a minority of mineshaft tiles
        # too), so this is a per-patch chance, not guaranteed.
        if patch_rng.chance(0.55):
            free_cells = [c for c in patch_cells if c not in objects]
            if free_cells:
                chest_pos = patch_rng.choice(free_cells)
                objects[chest_pos] = "cm"


def _place_rails_in_patch(
    grid: list[list[str]],
    objects: dict[tuple[int, int], str],
    rng: SeededRNG,
    patch_cells: list[tuple[int, int]],
    w: int,
    h: int,
    placed_rails: set[tuple[int, int]],
):
    """
    Lay a single connected rail path through a mineshaft patch, then
    auto-tile it.

    Builds the path as a random walk: pick a start cell, walk in a
    straight line for a random length, then optionally turn 90° once
    and continue. Never allows the path to touch itself (no cell is
    revisited, and no newly-placed cell may end up diagonally adjacent
    to an earlier segment) — this is what prevents degenerate shapes
    like a closed 2x2 loop, which would auto-tile into 4 corner pieces
    forming a disconnected-looking circle instead of a proper bend.

    A "corner" only ever happens where exactly two straight segments
    meet, end to end — never as an accidental side-effect of two
    separate runs landing next to each other.
    """
    if not patch_cells:
        return

    patch_set = set(patch_cells)

    def neighbors_8(cell):
        cx, cy = cell
        for ddx in (-1, 0, 1):
            for ddy in (-1, 0, 1):
                if ddx == 0 and ddy == 0:
                    continue
                yield (cx + ddx, cy + ddy)

    def is_safe_extension(cell, path, path_set):
        """
        True if `cell` can be appended to the path without the path
        touching itself, OR any rail already placed by an earlier
        patch in this same dungeon — anywhere it shouldn't.

        A brand-new cell is always diagonally adjacent to the last 1-2
        cells already in the current path — that's just geometry, and
        it's exactly what makes a clean L-bend look connected. Those
        last two cells are the only exception; if `cell` touches
        anything else already placed (this path or a previous patch's
        rails), it would create a thickened, looped, or cross-patch
        degenerate shape, so reject it.
        """
        allowed = set(path[-2:])
        for n in neighbors_8(cell):
            if n in placed_rails and n not in allowed:
                return False
            if n in path_set and n not in allowed:
                return False
        return True

    # ── Build one connected path via random walk ───────────────────
    # Pick a start cell that isn't on top of, or touching, rails from
    # an earlier patch in this same dungeon.
    candidates = [
        c for c in patch_cells
        if c not in placed_rails
        and all(n not in placed_rails for n in neighbors_8(c))
    ]
    if not candidates:
        return  # no room left to start a new path without touching existing rails
    start = rng.choice(candidates)
    path: list[tuple[int, int]] = [start]
    path_set = {start}

    DIRS = [(1, 0), (-1, 0), (0, 1), (0, -1)]
    direction = DIRS[rng.randint(0, 3)]
    max_total_length = rng.randint(6, 16)
    turns_remaining = rng.randint(1, 2)   # at most 1-2 bends in the whole path
    min_run_before_turn = rng.randint(2, 4)  # walk straight a bit before any turn

    while len(path) < max_total_length:
        cx, cy = path[-1]

        # Decide whether to deliberately turn this step (only after a
        # minimum straight run, and only if we still have turns left).
        want_turn = (
            turns_remaining > 0
            and len(path) >= min_run_before_turn
            and rng.chance(0.30)
        )

        if not want_turn:
            nx, ny = cx + direction[0], cy + direction[1]
            if (nx, ny) in patch_set and (nx, ny) not in path_set \
                    and (nx, ny) not in placed_rails \
                    and is_safe_extension((nx, ny), path, path_set):
                path.append((nx, ny))
                path_set.add((nx, ny))
                min_run_before_turn = len(path) + rng.randint(2, 4)
                continue
            # Straight blocked — fall through to try turning instead

        # Try turning (either by choice, or because straight was blocked)
        if turns_remaining > 0:
            opposite = (-direction[0], -direction[1])
            perp = [d for d in DIRS if d != direction and d != opposite]
            rng.shuffle(perp)
            turned = False
            for cand_dir in perp:
                tx, ty = cx + cand_dir[0], cy + cand_dir[1]
                if (tx, ty) in patch_set and (tx, ty) not in path_set \
                        and (tx, ty) not in placed_rails \
                        and is_safe_extension((tx, ty), path, path_set):
                    path.append((tx, ty))
                    path_set.add((tx, ty))
                    direction = cand_dir
                    turns_remaining -= 1
                    min_run_before_turn = len(path) + rng.randint(2, 4)
                    turned = True
                    break
            if turned:
                continue
            elif want_turn:
                # Wanted to turn but couldn't — just keep going straight
                # instead of dead-ending the whole path over a preference.
                nx, ny = cx + direction[0], cy + direction[1]
                if (nx, ny) in patch_set and (nx, ny) not in path_set \
                        and (nx, ny) not in placed_rails \
                        and is_safe_extension((nx, ny), path, path_set):
                    path.append((nx, ny))
                    path_set.add((nx, ny))
                    continue

        # Dead end — stop the walk here
        break

    if len(path) < 2:
        return  # too short to be worth placing

    # ── Auto-tile the finished path ─────────────────────────────────
    for (rx, ry) in path:
        if (rx, ry) in placed_rails or (rx, ry) in objects:
            continue
        sym = _rail_autotile(rx, ry, path_set)
        objects[(rx, ry)] = sym
        placed_rails.add((rx, ry))


def _rail_autotile(rx: int, ry: int, rail_cells: set[tuple[int, int]]) -> str:
    """
    Auto-tile a rail cell based on its neighbours in rail_cells.

    Rail connection lookup using Rails_pos.txt layout:
      N=(rx,ry-1)  S=(rx,ry+1)  E=(rx+1,ry)  W=(rx-1,ry)

    Full 16-case mapping:
      0000 → rH   (isolated — use H isolated since most rails are horizontal)
      N000 → rVT  (open south only)
      0S00 → rVB  (open north only)
      00E0 → rHL  (open east — left end cap, open to right)
      000W → rHR  (open west — right end cap, open to left)
      NS00 → rVM  (vertical run middle)
      00EW → rHM  (horizontal run middle)
      N0E0 → rBL  (open N+E = bottom-left corner)
      N00W → rBR  (open N+W = bottom-right corner)
      0SE0 → rTL  (open S+E = top-left corner)
      0S0W → rTR  (open S+W = top-right corner)
      NSE0 → rVM  (T-junction — use vertical middle)
      NS0W → rVM
      N0EW → rHM
      0SEW → rHM
      NSEW → rHM  (cross — use horizontal middle)
    """
    N = (rx,     ry - 1) in rail_cells
    S = (rx,     ry + 1) in rail_cells
    E = (rx + 1, ry    ) in rail_cells
    W = (rx - 1, ry    ) in rail_cells

    # Corners (exactly two perpendicular connections)
    if N and E and not S and not W:  return "rBL"
    if N and W and not S and not E:  return "rBR"
    if S and E and not N and not W:  return "rTL"
    if S and W and not N and not E:  return "rTR"

    # Runs / end caps
    if N and S:   return "rVM"   # vertical middle (also T-junctions with N+S)
    if E and W:   return "rHM"   # horizontal middle

    if N and not S and not E and not W:  return "rVB"  # only opens south (top of a V run coming from below)
    if S and not N and not E and not W:  return "rVT"  # only opens north
    if E and not W and not N and not S:  return "rHL"  # open right
    if W and not E and not N and not S:  return "rHR"  # open left

    # T-junctions and cross — fall back to whichever axis dominates
    if N or S:  return "rVM"
    if E or W:  return "rHM"

    # Isolated
    return "rH"


# ---------------------------------------------------------------------------
# Level 1 — Dungeon  (rock walls, M floor, optional mineshaft patch)
# ---------------------------------------------------------------------------

def _sprinkle_ore_veins(grid: list[list[str]], w: int, h: int, rng: SeededRNG, depth: int):
    """
    Convert a sparse, random selection of '#' wall tiles that border a
    floor tile into ore walls — coal is common, iron is less common,
    gold is rare. Deeper levels get slightly better gold/iron odds,
    matching the usual "better loot deeper down" expectation.

    Only wall tiles adjacent to at least one floor tile are eligible —
    an ore vein needs to be reachable/visible from a room, not buried
    in the middle of solid rock no one will ever see.
    """
    FLOOR = ("M", "N", ".")
    candidates = []
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            if grid[y][x] != "#":
                continue
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                if grid[y + dy][x + dx] in FLOOR:
                    candidates.append((x, y))
                    break

    if not candidates:
        return

    # Depth 2 (deep dungeon) is slightly richer in iron/gold than depth 1.
    if depth >= 2:
        weights = [("b", 0.55), ("i", 0.30), ("g", 0.10)]
    else:
        weights = [("b", 0.65), ("i", 0.22), ("g", 0.05)]

    ore_rng = rng.branch("ore_veins")
    # Roughly 1 in 9 eligible wall tiles becomes some kind of ore.
    for (x, y) in candidates:
        if not ore_rng.chance(1 / 9):
            continue
        roll = ore_rng.random()
        acc = 0.0
        for sym, p in weights:
            acc += p
            if roll <= acc:
                grid[y][x] = sym
                break


def _sprinkle_stone_patches(grid: list[list[str]], w: int, h: int, rng: SeededRNG):
    """
    The deep dungeon is primarily rock — but like a stronghold, it
    sometimes shows a different material in patches. This converts a
    few small random-walk blobs of '#' wall tiles into explicit stone
    ("S", always renders as the stone wall tile no matter what the
    chunk's own default is) — everything else stays exactly the rock
    the depth would otherwise use uniformly.

    Not every chunk gets one: about half don't, so stone patches read as
    an occasional find rather than a constant.
    """
    patch_rng = rng.branch("stone_patches")
    if not patch_rng.chance(0.5):
        return

    patch_count = patch_rng.randint(1, 2)
    for _ in range(patch_count):
        cx = patch_rng.randint(2, w - 3)
        cy = patch_rng.randint(2, h - 3)
        blob_size = patch_rng.randint(10, 24)
        for _ in range(blob_size):
            if grid[cy][cx] == "#":
                grid[cy][cx] = "S"
            dx, dy = patch_rng.choice([(1, 0), (-1, 0), (0, 1), (0, -1)])
            nx, ny = cx + dx, cy + dy
            if 1 <= nx < w - 1 and 1 <= ny < h - 1:
                cx, cy = nx, ny


def generate_dungeon_chunk(
    rng: SeededRNG,
    cx: int,
    cy: int,
    w: int = CHUNK_W,
    h: int = CHUNK_H,
    entry_positions: list[tuple[int, int]] | None = None,
) -> ChunkData:
    """
    Generate a L=1 dungeon chunk.

    entry_positions — list of local (lx, ly) tile coords where the overworld
    down-stairs are located.  An up-stair ("u") is carved at each of these
    positions so that every overworld stair connects to its own exclusive
    up-stair at the identical (wx, wy) coordinate.  If entry_positions is
    empty or None a fallback up-stair is placed in the first room.
    """
    grid = _blank_grid(w, h, "#")
    num_rooms = rng.randint(5, 8)
    rooms = _carve_rooms(grid, rng, w, h, "M", num_rooms)

    objects: dict[tuple[int, int], str] = {}

    # ── Up-stairs at exact overworld stair positions ──────────────────
    # Each entry position gets its own "u" stair carved into the floor.
    # This is the core of the 1-to-1 stair guarantee.
    placed_up_stairs: list[tuple[int, int]] = []
    if entry_positions:
        for (elx, ely) in entry_positions:
            # Clamp to valid interior range (away from border walls)
            elx = max(1, min(w - 2, elx))
            ely = max(1, min(h - 2, ely))
            _clear_around(grid, w, h, elx, ely, "M")
            objects[(elx, ely)] = "u"
            placed_up_stairs.append((elx, ely))

    # Fallback: if no entry positions were provided (shouldn't happen in
    # normal play, but keeps the generator safe), put one in room 0.
    if not placed_up_stairs:
        sx, sy = rooms[0][0] + rooms[0][2] // 2, rooms[0][1] + rooms[0][3] // 2
        _clear_around(grid, w, h, sx, sy, "M")
        objects[(sx, sy)] = "u"
        placed_up_stairs.append((sx, sy))

    # ── Down stair to deep dungeon in the last room ───────────────────
    lx, ly, lw, lh = rooms[-1]
    dx2, dy2 = lx + lw // 2, ly + lh // 2
    # Avoid collision with any up-stair
    if (dx2, dy2) in objects and len(rooms) > 1:
        lx, ly, lw, lh = rooms[-2]
        dx2, dy2 = lx + lw // 2, ly + lh // 2
    if (dx2, dy2) not in objects:
        _clear_around(grid, w, h, dx2, dy2, "M")
        objects[(dx2, dy2)] = "d"

    # Chests no longer scatter through random middle rooms — they now
    # only appear inside a mineshaft patch or the special house room
    # (both handled below), so most rooms have no treasure at all.

    # Mineshaft patch — 40% chance per chunk
    mine_rng = rng.branch("mineshaft")
    if mine_rng.chance(0.40) and len(rooms) >= 3:
        num_patches = mine_rng.randint(1, 2)
        _carve_mineshaft_patch(grid, objects, mine_rng, w, h, num_patches)

    # Monsters
    monster_rng = rng.branch("monsters")
    monsters = _gen_cave_monsters(monster_rng, w, h, grid, objects, depth=1)

    # Ore veins — sprinkle gold/iron/coal into eligible wall tiles
    _sprinkle_ore_veins(grid, w, h, rng, depth=1)

    # Doors are rare — at most one room per dungeon becomes a small
    # wood-floored "underground house" behind a single Wood Door. Last,
    # so it can see (and avoid clobbering) every stair/chest/mineshaft
    # object placed above.
    _maybe_carve_special_room(grid, rooms, objects, w, h, "M", rng,
                              room_floor_char="N", door_symbol="|",
                              chest_symbol="c")

    # Cave mushrooms (own RNG branch, runs last so nothing else shifts).
    rows = ["".join(row) for row in grid]
    scatter_cave_mushrooms(rows, objects, rng.branch("plants"), depth=1)

    # Lava pools LAST (own RNG branch; after mushrooms too, so every other part of an
    # existing seed stays identical -- lava only ever replaces plain floor, see lava_gen.py).
    grid = [list(r) for r in rows]
    carve_dungeon_lava(grid, objects, monsters, rooms, rng.branch("lava"), w, h, depth=1)
    rows = ["".join(r) for r in grid]
    return ChunkData(rows=rows, objects=objects, monster_placements=monsters)


# ---------------------------------------------------------------------------
# Level 2 — Deep Dungeon  (stone walls, M floor, more mineshaft patches)
# ---------------------------------------------------------------------------

def generate_deep_chunk(
    rng: SeededRNG,
    cx: int,
    cy: int,
    w: int = CHUNK_W,
    h: int = CHUNK_H,
    entry_positions: list[tuple[int, int]] | None = None,
) -> ChunkData:
    """
    Generate a L=2 deep dungeon chunk.

    entry_positions — local (lx, ly) of the down-stairs in the dungeon chunk
    above.  An up-stair is carved at each position (same 1-to-1 guarantee).
    """
    grid = _blank_grid(w, h, "#")
    num_rooms = rng.randint(6, 9)
    rooms = _carve_rooms(grid, rng, w, h, "M", num_rooms)

    objects: dict[tuple[int, int], str] = {}

    # ── Up-stairs at exact dungeon down-stair positions ───────────────
    placed_up_stairs: list[tuple[int, int]] = []
    if entry_positions:
        for (elx, ely) in entry_positions:
            elx = max(1, min(w - 2, elx))
            ely = max(1, min(h - 2, ely))
            _clear_around(grid, w, h, elx, ely, "M")
            objects[(elx, ely)] = "u"
            placed_up_stairs.append((elx, ely))

    if not placed_up_stairs:
        sx, sy = rooms[0][0] + rooms[0][2] // 2, rooms[0][1] + rooms[0][3] // 2
        _clear_around(grid, w, h, sx, sy, "M")
        objects[(sx, sy)] = "u"
        placed_up_stairs.append((sx, sy))

    # Chests no longer scatter through random middle rooms — the ONLY
    # chest down here comes from the stronghold room below (if one
    # generates at all), so most deep-dungeon visits have no treasure.

    # Monsters
    monster_rng = rng.branch("monsters")
    monsters = _gen_cave_monsters(monster_rng, w, h, grid, objects, depth=2)

    # Ore veins — sprinkle gold/iron/coal into eligible wall tiles
    _sprinkle_ore_veins(grid, w, h, rng, depth=2)

    # Stronghold-like variety: mostly rock, with the occasional stone patch
    _sprinkle_stone_patches(grid, w, h, rng)

    # Doors are rare — at most one room per dungeon becomes a small
    # stone-floored "stronghold room" behind a single iron Dungeon Door.
    _maybe_carve_special_room(grid, rooms, objects, w, h, "M", rng,
                              room_floor_char="O", door_symbol="Id",
                              wall_symbol="S", chest_symbol="cs")

    # Cave mushrooms (deep: poisonous red only).
    rows = ["".join(row) for row in grid]
    scatter_cave_mushrooms(rows, objects, rng.branch("plants"), depth=2)

    # Lava pools LAST (own RNG branch; after mushrooms too, so every other part of an
    # existing seed stays identical -- lava only ever replaces plain floor, see lava_gen.py).
    grid = [list(r) for r in rows]
    carve_dungeon_lava(grid, objects, monsters, rooms, rng.branch("lava"), w, h, depth=2)
    rows = ["".join(r) for r in grid]
    return ChunkData(rows=rows, objects=objects, monster_placements=monsters)


# ---------------------------------------------------------------------------
# Monster placement helper
# ---------------------------------------------------------------------------

def _gen_cave_monsters(
    rng: SeededRNG,
    w: int,
    h: int,
    grid: list[list[str]],
    objects: dict[tuple[int, int], str],
    depth: int = 1,
) -> list[tuple[str, int, int]]:
    if depth == 1:
        num = rng.randint(2, 4)
        pool = ["slime", "undead", "slime", "undead"]
    else:
        num = rng.randint(2, 5)
        pool = ["undead", "undead", "slime", "undead", "slime"]

    def _wall_nearby(tx, ty, margin=1):
        for dy in range(-margin, margin + 1):
            for dx in range(-margin, margin + 1):
                nx, ny = tx + dx, ty + dy
                if 0 <= nx < w and 0 <= ny < h and grid[ny][nx] == "#":
                    return True
        return False

    placements = []
    attempts = 0
    while len(placements) < num and attempts < 400:
        attempts += 1
        tx = rng.randint(3, w - 3)
        ty = rng.randint(3, h - 3)
        # Must be on a walkable floor tile
        if grid[ty][tx] not in ("M", "N"):
            continue
        # Must not overlap an object (stair, chest, etc.)
        if (tx, ty) in objects:
            continue
        # Must not be adjacent to a wall
        if _wall_nearby(tx, ty, margin=2):
            continue
        # Keep away from top-left corner (spawn area)
        if tx < 5 and ty < 5:
            continue
        # No two monsters on the same tile
        if any(px == tx and py == ty for _, px, py in placements):
            continue
        placements.append((rng.choice(pool), tx, ty))
    return placements