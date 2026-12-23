"""
dungeon_generator.py
--------------------
Generates dungeon chunks for L1 (rock walls) and L2 (stone walls).

Key design:
  - Each chunk is a self-contained room/corridor layout
  - Mineshafts (branching wood tunnels) and strongholds (stone complexes) are
    stamped into chunks by structures.py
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
from dungeonscraft.worldgen.structures import carve_mineshaft, carve_stronghold, rail_autotile as _rail_autotile  # noqa: F401
from dungeonscraft.world.world_state import ChunkData, CHUNK_W, CHUNK_H


# ---------------------------------------------------------------------------
# Structure spacing
# ---------------------------------------------------------------------------
# Mineshafts and strongholds used to roll independently per chunk, so two big
# structures could be stamped into directly neighbouring chunks and visually
# merge across the chunk seam.  Each chunk now hashes its own coordinates with
# the world seed; it only receives a structure when it wins that hash inside
# its surrounding window.  The win condition depends on nothing but the world
# seed and chunk coordinates, so it stays correct even though chunks are
# generated lazily and in any order.
MINE_SPACING = 1          # no other mineshaft within 1 chunk (min gap: 2 chunks)
STRONGHOLD_SPACING = 2    # no other stronghold within 2 chunks

_SALT_MINESHAFT = 0x4D53   # "MS"
_SALT_STRONGHOLD = 0x5354  # "ST"


def _hash01(world_seed: int, cx: int, cy: int, salt: int) -> float:
    """Stable pseudo-random float in [0, 1) for one chunk + structure type."""
    n = (int(world_seed) * 0x9E3779B1) ^ (cx * 0x85EBCA6B) ^ (cy * 0xC2B2AE35) ^ (salt * 0x27D4EB2F)
    n &= 0xFFFFFFFF
    n ^= n >> 15
    n = (n * 0x2545F491) & 0xFFFFFFFF
    n ^= n >> 13
    n = (n * 0x27D4EB2F) & 0xFFFFFFFF
    n ^= n >> 16
    return n / 0xFFFFFFFF


def _structure_slot(cx: int, cy: int, world_seed: int, salt: int, radius: int) -> bool:
    """True if (cx, cy) is the single chunk allowed this structure in its
    (2*radius+1) x (2*radius+1) neighbourhood.  Ties (astronomically rare with
    32-bit hashes) are broken consistently by comparing the offset, so two
    chunks can never both believe they won."""
    mine = _hash01(world_seed, cx, cy, salt)
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            if dx == 0 and dy == 0:
                continue
            other = _hash01(world_seed, cx + dx, cy + dy, salt)
            if other > mine or (other == mine and (dx, dy) < (0, 0)):
                return False
    return True


# ---------------------------------------------------------------------------
# Portal strongholds -- the ones whose vault holds the Cursed-Skull gate to Netherfall
# ---------------------------------------------------------------------------
_SALT_PORTAL = 0x5047        # "PG"
PORTAL_CHANCE = 0.18         # any other stronghold has this chance of being a portal stronghold ...
PORTAL_ANCHORS = 3           # ... and the 3 strongholds closest to the world origin always are
_PORTAL_SEARCH_RADIUS = 7    # (chunks) how far from the origin the anchors are looked for
_anchor_cache: dict = {}


def portal_candidates(world_seed: int) -> list:
    """Stronghold slots near the origin, closest first (not every slot manages to build a stronghold)."""
    r = _PORTAL_SEARCH_RADIUS
    cands = [(cx, cy) for cy in range(-r, r + 1) for cx in range(-r, r + 1)
             if _structure_slot(cx, cy, world_seed, _SALT_STRONGHOLD, STRONGHOLD_SPACING)]
    cands.sort(key=lambda c: (c[0] * c[0] + c[1] * c[1], c))
    return cands


def set_portal_anchors(world_seed: int, chunks) -> None:
    """WorldState verifies which candidates really built a gate and registers the winners here."""
    _anchor_cache[world_seed] = frozenset(chunks)


def has_portal_anchors(world_seed: int) -> bool:
    return world_seed in _anchor_cache


def _portal_anchor_chunks(world_seed: int) -> frozenset:
    got = _anchor_cache.get(world_seed)
    if got is None:          # direct generator calls (tests): plain nearest-first guess, not cached
        return frozenset(portal_candidates(world_seed)[:PORTAL_ANCHORS])
    return got


def is_portal_stronghold(cx: int, cy: int, world_seed: int) -> bool:
    """Deterministic: does the stronghold of deep chunk (cx, cy) hold a skull gate?"""
    if not _structure_slot(cx, cy, world_seed, _SALT_STRONGHOLD, STRONGHOLD_SPACING):
        return False
    return (cx, cy) in _portal_anchor_chunks(world_seed) or \
        _hash01(world_seed, cx, cy, _SALT_PORTAL) < PORTAL_CHANCE


def _portal_spec(cx: int, cy: int, world_seed: int) -> dict:
    """Which of the gate's 12 frames already hold a skull (0-3, never all) -- same answer every time."""
    import random
    from dungeonscraft.netherfall.skull_gate import pre_filled_offsets
    r = random.Random((int(world_seed) * 1000003) ^ (cx * 7919) ^ (cy * 104729) ^ _SALT_PORTAL)
    return {"filled": pre_filled_offsets(r.random, max_filled=3)}


# ---------------------------------------------------------------------------
# Wall-mounting
# ---------------------------------------------------------------------------
# Dungeon structures place their torches/levers as free-standing objects on
# the floor.  In this game (and in Minecraft) a torch or lever belongs ON a
# wall, so after the chunk is fully carved this moves each one onto a nearby
# solid wall tile, where world.wall_torches draws it flush against the wall.
#
# A wall is either a natural wall tile OR a placed wall OBJECT: strongholds
# build their halls out of smooth-stone blocks ("Wm"), and torch spots sit
# one tile in front of those posts, so without this the stronghold torches
# were left lying on the floor even though there was a wall right beside
# them.  The search starts at the adjacent ring and widens a little when a
# post already carries a torch; if still nothing is found the object stays
# free-standing -- that is the existing fallback, not an error.
_WALL_MOUNT_CHARS = ("#", "S", "Q")                     # rock / stone / obsidian
_WALL_MOUNT_OBJECTS = ("Wr", "Ws", "Ww", "Wm", "Wq", "Wo")    # placed wall blocks
_WALL_MOUNT_SEARCH = 3                                  # max Chebyshev ring

# Lever <-> iron door search radius, mirroring
# game_panel.GamePanel.LEVER_DOOR_SEARCH_RADIUS: relocating a lever must
# never hand it to a different door than the one it was carved beside.
_LEVER_DOOR_RADIUS = 3


def _nearest_iron_door(objects: dict, pos: tuple, radius: int = _LEVER_DOOR_RADIUS):
    """The iron door a lever at `pos` would toggle.

    Same rule as game_panel._interact_lever: nearest by squared distance,
    only inside the (2*radius+1) square, with the tile coordinate as the
    deterministic tie-break.  Returns None when no door is in range.
    """
    lx, ly = pos
    best_tile, best_dist = None, None
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            if dx == 0 and dy == 0:
                continue
            tile = (lx + dx, ly + dy)
            if objects.get(tile) not in ("Id", "Io"):
                continue
            dist = dx * dx + dy * dy
            if best_dist is None or dist < best_dist or (dist == best_dist and tile < best_tile):
                best_tile, best_dist = tile, dist
    return best_tile


def _lever_wall(rows: list[str], objects: dict, pos: tuple, free_wall):
    """A wall tile for the generated lever at `pos`: usable from the same side of the door,
    and still the lever of the same door.  May clear one rock / lava tile (editing `rows`)
    so the wall can be reached."""
    door = _nearest_iron_door(objects, pos)
    w, h = len(rows[0]), len(rows)
    sides4 = ((1, 0), (-1, 0), (0, 1), (0, -1))

    def walkable(t):
        x, y = t
        return (1 <= x <= w - 2 and 1 <= y <= h - 2 and rows[y][x] not in _WALL_MOUNT_CHARS + ("A",)
                and objects.get(t) in (None, "Lv", "L", "rail", "Cd", "Co", "Fd", "Nd"))

    side, todo = {pos}, [pos]               # floor the player can use without passing a door
    while todo:
        x, y = todo.pop()
        for dx, dy in sides4:
            t = (x + dx, y + dy)
            if t not in side and max(abs(t[0] - pos[0]), abs(t[1] - pos[1])) <= 4 and walkable(t):
                side.add(t)
                todo.append(t)

    walls = [(pos[0] + dx, pos[1] + dy) for dx in range(-4, 5) for dy in range(-4, 5)]
    walls = sorted((t for t in walls if free_wall(t) and _nearest_iron_door(objects, t) == door),
                   key=lambda t: (abs(t[0] - pos[0]) + abs(t[1] - pos[1]), t))
    for x, y in walls:
        if any((x + dx, y + dy) in side for dx, dy in sides4):
            return (x, y)
    for x, y in walls:                      # open up the tile in front of the wall
        for dx, dy in sides4:
            fx, fy = x + dx, y + dy
            if (1 <= fx <= w - 2 and 1 <= fy <= h - 2 and rows[fy][fx] in ("#", "A")
                    and any((fx + i, fy + j) in side for i, j in sides4)):
                rows[fy] = rows[fy][:fx] + "M" + rows[fy][fx + 1:]
                return (x, y)
    if door is not None:                    # last resort: a fence beside the door becomes brick
        for x, y in ((door[0] - 1, door[1]), (door[0] + 1, door[1]),
                     (door[0], door[1] - 1), (door[0], door[1] + 1)):
            if (objects.get((x, y)) in ("Sf", "Ff") and _nearest_iron_door(objects, (x, y)) == door
                    and any((x + dx, y + dy) in side for dx, dy in sides4)):
                del objects[(x, y)]
                rows[y] = rows[y][:x] + "S" + rows[y][x + 1:]
                return (x, y)
    return None


def _mount_wall_objects(rows: list[str], objects: dict) -> dict:
    """Move "L"/"Lv" objects onto a nearby wall tile; return wall_torches."""
    wall_torches: dict[tuple[int, int], str] = {}
    if not rows:
        return wall_torches
    w, h = len(rows[0]), len(rows)

    def is_wall(tile: tuple[int, int]) -> bool:
        x, y = tile
        # Keep mounts off the chunk's outer border: save/load only carries
        # interior tiles (see game_panel's chunk torch extraction), so a
        # torch mounted at x=0 would silently vanish on the next reload.
        if not (1 <= x <= w - 2 and 1 <= y <= h - 2):
            return False
        return (rows[y][x] in _WALL_MOUNT_CHARS
                or objects.get(tile) in _WALL_MOUNT_OBJECTS)

    def free_wall(tile: tuple[int, int]) -> bool:
        return tile not in wall_torches and is_wall(tile)

    # Adjacent ring first (wall above reads best, then the sides, then
    # below, then the diagonals), then widening rings nearest-first.
    adjacent = ((0, -1), (-1, 0), (1, 0), (0, 1),
                (-1, -1), (1, -1), (-1, 1), (1, 1))

    # levers first, so a torch never takes the only wall a lever can use
    for pos, sym in sorted(objects.items(), key=lambda kv: kv[1] != "Lv"):
        if sym == "Lv":
            spot = _lever_wall(rows, objects, pos, free_wall)
            if spot is not None:
                del objects[pos]
                wall_torches[spot] = sym
            continue
        if sym not in ("L", "Lv"):
            continue
        x, y = pos

        candidates: list[tuple[int, int]] = [(x + dx, y + dy) for dx, dy in adjacent]
        for r in range(2, _WALL_MOUNT_SEARCH + 1):
            ring = [(x + dx, y + dy)
                    for dy in range(-r, r + 1)
                    for dx in range(-r, r + 1)
                    if max(abs(dx), abs(dy)) == r]
            ring.sort(key=lambda p: (abs(p[0] - x) + abs(p[1] - y), p))
            candidates.extend(ring)

        # A lever must keep toggling the door it was carved beside.
        original_door = _nearest_iron_door(objects, pos) if sym == "Lv" else None

        target = None
        for tile in candidates:
            if not free_wall(tile):
                continue
            if (sym == "Lv" and original_door is not None
                    and _nearest_iron_door(objects, tile) != original_door):
                continue
            target = tile
            break
        if target is None:
            continue
        del objects[pos]
        wall_torches[target] = sym
    return wall_torches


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
    BLOCKING_OBJECTS = {"c", "cm", "cs", "|", "D", "Nd", "Ndo", "Fd", "Fdo", "Id", "Io", "Tc", "Fu", "An", "En",
                        "Wr", "Ws", "Ww", "Wm", "Wq", "Wo", "Bk", "F", "Sf", "Smf", "Nf", "Ff", "Qf"}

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
    world_seed: int = 0,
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

    # Mineshaft patch — 40% chance per chunk, and only in a chunk that wins the
    # mineshaft spacing hash (see _structure_slot), so two shafts never end up
    # back-to-back across a chunk border.
    mine_rng = rng.branch("mineshaft")
    mineshaft_carts: list[tuple[int, int]] = []
    if (_structure_slot(cx, cy, world_seed, _SALT_MINESHAFT, MINE_SPACING)
            and mine_rng.chance(0.40) and len(rooms) >= 3):
        # branching tunnels, rails, beams (structures.py); the returned cells are
        # the shaft's default minecart(s), spawned by GamePanel when the chunk loads.
        mineshaft_carts = carve_mineshaft(grid, objects, mine_rng, w, h)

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
    # Torches/levers belong on a wall, not in the middle of the floor.
    wall_torches = _mount_wall_objects(rows, objects)
    return ChunkData(rows=rows, objects=objects, monster_placements=monsters,
                     cart_placements=mineshaft_carts, wall_torches=wall_torches)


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
    world_seed: int = 0,
    force_portal: bool = False,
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

    # Stronghold: a multi-room stone complex (halls, prison cells, library, lava vault)
    # behind an iron gate -- see structures.py.  Rarer than it looks: it is only
    # attempted in a chunk that wins the stronghold spacing hash, so no two
    # strongholds ever generate within STRONGHOLD_SPACING chunks of each other.
    if _structure_slot(cx, cy, world_seed, _SALT_STRONGHOLD, STRONGHOLD_SPACING):
        _portal = _portal_spec(cx, cy, world_seed) if (force_portal or is_portal_stronghold(cx, cy, world_seed)) else None
        carve_stronghold(grid, objects, rng, w, h, monsters, chance=1.0, portal=_portal)

    # Cave mushrooms (deep: poisonous red only).
    rows = ["".join(row) for row in grid]
    scatter_cave_mushrooms(rows, objects, rng.branch("plants"), depth=2)

    # Lava pools LAST (own RNG branch; after mushrooms too, so every other part of an
    # existing seed stays identical -- lava only ever replaces plain floor, see lava_gen.py).
    grid = [list(r) for r in rows]
    carve_dungeon_lava(grid, objects, monsters, rooms, rng.branch("lava"), w, h, depth=2)
    rows = ["".join(r) for r in grid]
    # Torches/levers belong on a wall, not in the middle of the floor.
    wall_torches = _mount_wall_objects(rows, objects)
    return ChunkData(rows=rows, objects=objects, monster_placements=monsters,
                     wall_torches=wall_torches)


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
        if grid[ty][tx] not in ("M", "N", "O"):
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