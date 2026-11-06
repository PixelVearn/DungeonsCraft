"""
map_generator.py  (v5 — flat retro tiles, no autotile)
------------------------------------------------------
Each chunk receives a world-level biome from WorldState:
  WB_GRASS   → normal green chunk (lakes possible, road possible)
  WB_DESERT  → sandy arid chunk   (no water, lots of sand, sparse trees)
  WB_SEA_*   → ocean chunk        (almost entirely water, maybe one island)
  WB_COAST_* → land chunk at ocean edge (beach strip on that side)
  WB_SEA_MID → deep ocean         (full water, no island)

Sea and desert span multiple chunks so they feel like real biomes.

Retro/flat tile model: water is always '~', sand is always 'x', road is
always '9'. No shore tiles, no corner tiles, no neighbour-aware auto-tiling
of any kind. What gets carved is exactly what ends up on the map — same
philosophy as Minecraft blocks, ready for a future sandbox place/remove
editor where every tile is a single fixed symbol.
"""

from __future__ import annotations
from dungeonscraft.worldgen.seed_generator import SeededRNG

DEFAULT_W = 40
DEFAULT_H = 30

# World biome constants (mirrored from world_state — no circular import)
WB_GRASS   = "grass"
WB_DESERT  = "desert"
WB_SEA_N   = "sea_N"
WB_SEA_S   = "sea_S"
WB_SEA_E   = "sea_E"
WB_SEA_W   = "sea_W"
WB_SEA_MID = "sea_mid"
WB_COAST_N = "coast_N"
WB_COAST_S = "coast_S"
WB_COAST_E = "coast_E"
WB_COAST_W = "coast_W"

# ── Tile symbol sets (flat — one symbol per terrain type) ──────────────
WATER_CHARS = {"~"}
SAND_CHARS  = {"x"}
ROAD_CHARS  = {"9"}


# ── Main entry ────────────────────────────────────────────────────────

def generate_outdoor_map(rng: SeededRNG,
                         w: int = DEFAULT_W,
                         h: int = DEFAULT_H,
                         chunk_biome: str = WB_GRASS,
                         ) -> tuple[list[str], dict[tuple[int,int], str]]:

    grid = [["." for _ in range(w)] for _ in range(h)]
    for x in range(w):
        grid[0][x] = "#"; grid[h-1][x] = "#"
    for y in range(h):
        grid[y][0] = "#"; grid[y][w-1] = "#"

    objs: dict[tuple[int, int], str] = {}

    # ── Dispatch by world biome ───────────────────────────────────
    if chunk_biome in (WB_SEA_N, WB_SEA_S, WB_SEA_E, WB_SEA_W, WB_SEA_MID):
        _gen_sea_chunk(grid, w, h, chunk_biome, rng)

    elif chunk_biome in (WB_COAST_N, WB_COAST_S, WB_COAST_E, WB_COAST_W):
        side = chunk_biome.split("_")[1]   # "N","S","E","W"
        _gen_coast_chunk(grid, w, h, side, rng)

    elif chunk_biome == WB_DESERT:
        _gen_desert_chunk(grid, w, h, rng)

    else:  # WB_GRASS (default)
        _gen_grass_chunk(grid, w, h, rng, objs)

    # ── Flat retro tiles: water/sand/road stay exactly as carved.
    # No shore tiles, no corner tiles, no auto-tiling of any kind.

    # ── Remove stray tiny water puddles (grass-chunk lakes only —
    #     sea/coast chunks are meant to be large water bodies) ───────
    if chunk_biome == WB_GRASS:
        _remove_tiny_water_blobs(grid, w, h, min_size=5)

    # ── Remove trees near water/sand/road/walls ───────────────────
    BAD = WATER_CHARS | SAND_CHARS | ROAD_CHARS | {"#", "b", "i"}
    for ty in range(h):
        for tx in range(w):
            if grid[ty][tx] != "T": continue
            for dx,dy in ((0,-1),(0,1),(1,0),(-1,0),(1,-1),(-1,-1),(1,1),(-1,1)):
                nx,ny = tx+dx, ty+dy
                if 0<=nx<w and 0<=ny<h and grid[ny][nx] in BAD:
                    grid[ty][tx] = "."; break

    # ── Extract trees ─────────────────────────────────────────────
    for ty in range(h):
        for tx in range(w):
            if grid[ty][tx] == "T":
                grid[ty][tx] = "."
                objs[(tx, ty)] = "T"

    return ["".join(r) for r in grid], objs


# ── Chunk generators ──────────────────────────────────────────────────

def _gen_sea_chunk(grid, w, h, biome, rng):
    """
    Entirely water. Fills the whole grid including borders with ~ so
    adjacent sea chunks connect seamlessly with no shore between them.
    One small grass island possible in directional chunks.
    """
    for y in range(h):
        for x in range(w):
            grid[y][x] = "~"

    # Island only in directional sea chunks (not deep mid-ocean), 60% chance
    if biome != WB_SEA_MID and rng.chance(0.60):
        _carve_one_island(grid, w, h, rng, min_r=2, max_r=4, margin=4)


def _gen_coast_chunk(grid, w, h, side, rng):
    """
    Land chunk with a beach on one side facing the ocean.
    - 1 row of water at the very edge (connects to sea chunk, gives shore direction)
    - 2-3 tiles of sand between water and grass interior
    - Rest is normal grass terrain
    """
    beach_w = rng.randint(2, 3)

    # 1-tile water row at the map edge facing sea (row/col 1 so border # is kept)
    # then sand strip, then grass
    if side == "N":
        # Water at top row, sand below
        for x in range(1, w-1):
            grid[1][x] = "~"
        for y in range(2, 2 + beach_w):
            for x in range(1, w-1):
                grid[y][x] = "x"
    elif side == "S":
        for x in range(1, w-1):
            grid[h-2][x] = "~"
        for y in range(h-2-beach_w, h-2):
            for x in range(1, w-1):
                grid[y][x] = "x"
    elif side == "W":
        for y in range(1, h-1):
            grid[y][1] = "~"
        for y in range(1, h-1):
            for x in range(2, 2+beach_w):
                grid[y][x] = "x"
    elif side == "E":
        for y in range(1, h-1):
            grid[y][w-2] = "~"
        for y in range(1, h-1):
            for x in range(w-2-beach_w, w-2):
                grid[y][x] = "x"

    # Fill rest with grass terrain
    _gen_grass_interior(grid, w, h, rng, avoid=SAND_CHARS | {"x", "~"})


def _gen_desert_chunk(grid, w, h, rng):
    """
    Arid sandy biome. No water. Mostly bare sand with rocky outcrops
    and very rare small oasis-like grass+tree clusters.
    """
    # Base: all sand
    for y in range(1, h-1):
        for x in range(1, w-1):
            grid[y][x] = "x"

    # Rocky outcrops
    n_rocks = rng.randint(1, 4)
    for _ in range(n_rocks):
        bx = rng.randint(3, w-4)
        by = rng.randint(3, h-4)
        bw = rng.randint(2, 5)
        bh = rng.randint(2, 4)
        for dy in range(bh):
            for dx in range(bw):
                nx, ny = bx+dx, by+dy
                if 1 < nx < w-1 and 1 < ny < h-1:
                    grid[ny][nx] = "#"

    # Rare small oasis clusters (0-2 per chunk)
    n_clusters = rng.randint(0, 2)
    oasis_tiles: set[tuple[int,int]] = set()
    for _ in range(n_clusters):
        cx = rng.randint(4, w-5)
        cy = rng.randint(4, h-5)
        r  = rng.randint(1, 2)
        for dy in range(-r, r+1):
            for dx in range(-r, r+1):
                if dx*dx + dy*dy <= r*r:
                    nx, ny = cx+dx, cy+dy
                    if 1 < nx < w-1 and 1 < ny < h-1:
                        grid[ny][nx] = "."
                        oasis_tiles.add((nx, ny))
        # Trees inside cluster
        for (nx, ny) in list(oasis_tiles):
            if grid[ny][nx] == "." and rng.chance(0.50):
                grid[ny][nx] = "T"

    # Wipe any stray grass that isn't part of an oasis
    for y in range(1, h-1):
        for x in range(1, w-1):
            if grid[y][x] == "." and (x, y) not in oasis_tiles:
                grid[y][x] = "x"


def _gen_grass_chunk(grid, w, h, rng, objs):
    """Normal green chunk: grass, forest zones, maybe one lake, road,
    and occasionally a small wood house."""
    # Road (50% chance) — placed first so lake avoids road tiles
    has_road = rng.chance(0.50)
    if has_road:
        road_y = h//2 + rng.randint(-2, 2)
        road_x = w//2 + rng.randint(-3, 3)
        for x in range(1, w-1):
            if grid[road_y][x] == ".":   grid[road_y][x] = "9"
            if grid[road_y+1][x] == ".": grid[road_y+1][x] = "9"
        for y in range(1, h-1):
            if grid[y][road_x] == ".":   grid[y][road_x] = "9"
            if grid[y][road_x+1] == ".": grid[y][road_x+1] = "9"

    # Trees and forest zones
    _gen_grass_interior(grid, w, h, rng)

    # Lake AFTER interior so forest clearings don't carve into it
    if rng.chance(0.25):
        _carve_grass_lake(grid, w, h, rng)

    # Ores — only inside the rocky outcrops carved above. Must run BEFORE
    # the house: a house's walls are "#" too and must never turn into ore.
    _sprinkle_overworld_ores(grid, w, h, rng)

    # Small wood house — rare (like the dungeon's "underground house"),
    # AFTER the lake so it never gets placed somewhere that's now water.
    _maybe_carve_house(grid, w, h, rng, objs)


def _gen_grass_interior(grid, w, h, rng, avoid=None):
    """Scatter trees and forest patches on empty grass tiles."""
    avoid = avoid or set()
    zone_cols, zone_rows = 4, 3
    zone_w = (w-2)//zone_cols
    zone_h = (h-2)//zone_rows

    biomes_pool = (["open"]*4 + ["forest"]*3 + ["rocky"]*1)

    for zr in range(zone_rows):
        for zc in range(zone_cols):
            x0 = 1 + zc*zone_w
            y0 = 1 + zr*zone_h
            x1 = x0+zone_w if zc < zone_cols-1 else w-1
            y1 = y0+zone_h if zr < zone_rows-1 else h-1
            b  = rng.choice(biomes_pool)

            if b == "open":
                for y in range(y0,y1):
                    for x in range(x0,x1):
                        if grid[y][x] == "." and rng.chance(0.10):
                            grid[y][x] = "T"
            elif b == "forest":
                for y in range(y0,y1):
                    for x in range(x0,x1):
                        if grid[y][x] == "." and rng.chance(0.55):
                            grid[y][x] = "T"
                # Clearings
                for _ in range(rng.randint(1,3)):
                    cx = rng.randint(x0,x1-1)
                    cy = rng.randint(y0,y1-1)
                    r  = rng.randint(1,2)
                    for dy in range(-r,r+1):
                        for dx in range(-r,r+1):
                            nx,ny = cx+dx, cy+dy
                            if x0<=nx<x1 and y0<=ny<y1 and grid[ny][nx] not in avoid:
                                grid[ny][nx] = "."
            elif b == "rocky":
                bw2 = rng.randint(3, min(6,x1-x0-2))
                bh2 = rng.randint(3, min(5,y1-y0-2))
                mx = max(x0+1, x1-bw2-1)
                my = max(y0+1, y1-bh2-1)
                if mx > x0+1 and my > y0+1:
                    bx = rng.randint(x0+1, mx)
                    by = rng.randint(y0+1, my)
                    for dy in range(bh2):
                        for dx in range(bw2):
                            nx,ny = bx+dx, by+dy
                            if x0<nx<x1-1 and y0<ny<y1-1:
                                grid[ny][nx] = "#"
                for y in range(y0,y1):
                    for x in range(x0,x1):
                        if grid[y][x] == "." and rng.chance(0.08):
                            grid[y][x] = "T"


# ── Overworld ores ────────────────────────────────────────────────────
# Minecraft logic: ore never floats in open grass. It only exists INSIDE
# stone, and it comes as a small vein (a cluster), not as lone random dots.
# Here "stone" = the rocky outcrops (blobs of "#") that _gen_grass_interior
# already carves. Only coal ("b") and iron ("i") — gold stays dungeon-only.
# Deliberately far rarer than dungeons (_sprinkle_ore_veins turns ~1 in 9
# wall tiles into ore there); tune the numbers below to taste.
OVERWORLD_COAL_VEIN_CHANCE  = 0.22   # per rock outcrop
OVERWORLD_IRON_VEIN_CHANCE  = 0.06   # per rock outcrop (iron >> rarer than coal)
OVERWORLD_COAL_VEIN_SIZE    = (2, 4) # tiles per vein
OVERWORLD_IRON_VEIN_SIZE    = (1, 3)
OVERWORLD_COAL_MIN_OUTCROP  = 6      # outcrop must have at least this many tiles
OVERWORLD_IRON_MIN_OUTCROP  = 9      # iron needs a bigger rock mass


def _rock_outcrops(grid, w, h):
    """4-connected groups of '#' tiles, ignoring the chunk's border ring
    (which is the chunk edge wall, not an outcrop)."""
    seen: set[tuple[int, int]] = set()
    outcrops: list[list[tuple[int, int]]] = []
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            if grid[y][x] != "#" or (x, y) in seen:
                continue
            comp = []
            stack = [(x, y)]
            seen.add((x, y))
            while stack:
                cx, cy = stack.pop()
                comp.append((cx, cy))
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, ny = cx + dx, cy + dy
                    if (1 <= nx < w - 1 and 1 <= ny < h - 1
                            and grid[ny][nx] == "#" and (nx, ny) not in seen):
                        seen.add((nx, ny))
                        stack.append((nx, ny))
            outcrops.append(comp)
    return outcrops


def _grow_vein(grid, outcrop_tiles, size, rng, symbol):
    """Grow one vein of `symbol` inside an outcrop: start on a random plain
    rock tile, then keep spreading to touching plain rock tiles."""
    free = {t for t in outcrop_tiles if grid[t[1]][t[0]] == "#"}
    if not free:
        return
    start = rng.choice(sorted(free))
    vein = [start]
    grid[start[1]][start[0]] = symbol
    free.discard(start)
    while len(vein) < size:
        frontier = sorted(
            {(vx + dx, vy + dy)
             for vx, vy in vein
             for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))
             if (vx + dx, vy + dy) in free}
        )
        if not frontier:
            break
        nxt = rng.choice(frontier)
        vein.append(nxt)
        grid[nxt[1]][nxt[0]] = symbol
        free.discard(nxt)


def _sprinkle_overworld_ores(grid, w, h, rng):
    # Own RNG branch: never shifts any other generation, so trees, lakes and
    # houses come out exactly the same as before this feature existed.
    ore_rng = rng.branch("overworld_ores")
    for outcrop in _rock_outcrops(grid, w, h):
        # Roll BOTH dice for every outcrop (even when too small) so the
        # random sequence doesn't depend on tuning values.
        coal_roll = ore_rng.random()
        iron_roll = ore_rng.random()
        coal_size = ore_rng.randint(*OVERWORLD_COAL_VEIN_SIZE)
        iron_size = ore_rng.randint(*OVERWORLD_IRON_VEIN_SIZE)
        n = len(outcrop)
        if n >= OVERWORLD_IRON_MIN_OUTCROP and iron_roll < OVERWORLD_IRON_VEIN_CHANCE:
            _grow_vein(grid, outcrop, min(iron_size, n // 3), ore_rng, "i")
        if n >= OVERWORLD_COAL_MIN_OUTCROP and coal_roll < OVERWORLD_COAL_VEIN_CHANCE:
            _grow_vein(grid, outcrop, min(coal_size, n // 2), ore_rng, "b")


def _carve_grass_lake(grid, w, h, rng):
    """
    Carve one grass lake well inside the chunk.
    Minimum 4 tiles wide and 4 tiles tall so there is always at least
    1 pure water tile between opposite shores (N shore + 1+ center + S shore
    needs height >= 3, plus 1 tile margin each side = min 4 internal rows).
    """
    lw = rng.randint(8, 14)
    lh = rng.randint(6, 10)
    # Keep at least 4 tiles from every edge
    max_lx = w - 4 - lw
    max_ly = h - 4 - lh
    if max_lx < 4 or max_ly < 4:
        return  # chunk too small, skip
    lx = rng.randint(4, max_lx)
    ly = rng.randint(4, max_ly)
    for y in range(ly, ly + lh):
        for x in range(lx, lx + lw):
            grid[y][x] = "~"


def _maybe_carve_house(grid, w, h, rng, objs, chance=0.25):
    """
    Occasionally drops a small self-contained wood house onto open grass
    — same idea as the dungeon's rare "underground house": wood floor
    ("N") inside, which makes the walls around it automatically render
    as wood (world_map's wall-blend checks for wood floor touching a
    wall — same trick the mineshaft/underground-house patches use), with
    exactly one door. Unlike the dungeon version there's no existing
    room to reuse, so this just needs an open rectangle of plain grass
    to build into — skips entirely if no clear spot is found rather than
    forcing itself onto water/road/an existing clearing.
    """
    house_rng = rng.branch("house")
    if not house_rng.chance(chance):
        return

    inner_w = house_rng.randint(3, 4)
    inner_h = house_rng.randint(3, 4)
    outer_w = inner_w + 2
    outer_h = inner_h + 2

    for _ in range(20):
        hx = house_rng.randint(2, w - outer_w - 2)
        hy = house_rng.randint(2, h - outer_h - 2)
        clear = all(
            grid[hy + dy][hx + dx] == "."
            for dy in range(outer_h) for dx in range(outer_w)
        )
        if not clear:
            continue

        # Walls all around, wood floor inside
        for dy in range(outer_h):
            for dx in range(outer_w):
                on_edge = dx == 0 or dy == 0 or dx == outer_w - 1 or dy == outer_h - 1
                grid[hy + dy][hx + dx] = "#" if on_edge else "N"

        # One door, centered on a random side
        side = house_rng.choice(["top", "bottom", "left", "right"])
        if side == "top":
            door = (hx + outer_w // 2, hy)
        elif side == "bottom":
            door = (hx + outer_w // 2, hy + outer_h - 1)
        elif side == "left":
            door = (hx, hy + outer_h // 2)
        else:
            door = (hx + outer_w - 1, hy + outer_h // 2)

        grid[door[1]][door[0]] = "N"
        objs[door] = "|"

        # A guaranteed chest inside — same house-flavored loot table as
        # the dungeon's underground house (see chest_loot.py / game_panel's
        # _CHEST_LOOT_KIND). Any interior floor cell works; this house is
        # small enough (3-4 tiles per side) that picking one at random is
        # simple and always lands somewhere sensible.
        interior_cells = [
            (hx + dx, hy + dy)
            for dy in range(1, outer_h - 1)
            for dx in range(1, outer_w - 1)
            if (hx + dx, hy + dy) not in objs
        ]
        if interior_cells:
            chest_pos = house_rng.choice(interior_cells)
            objs[chest_pos] = "c"
        return


def _carve_one_island(grid, w, h, rng, min_r=2, max_r=4, margin=4):
    """Carve exactly one ellipse grass island. Large ones get sand ring.
    min_r enforced at 2 so the island is always at least 5 tiles wide/tall
    giving room for a water center tile between grass and shore on each side."""
    min_r = max(min_r, 2)  # never smaller than radius 2
    for _ in range(20):
        cx = rng.randint(margin, w-1-margin)
        cy = rng.randint(margin, h-1-margin)
        rw = rng.randint(min_r, max_r)
        rh = rng.randint(min_r, max_r)
        if cx-rw < 2 or cx+rw > w-3: continue
        if cy-rh < 2 or cy+rh > h-3: continue

        # Carve grass
        for dy in range(-rh, rh+1):
            for dx in range(-rw, rw+1):
                if (dx*dx)/(rw*rw)+(dy*dy)/(rh*rh) <= 1.0:
                    nx,ny = cx+dx, cy+dy
                    if 1<=nx<w-1 and 1<=ny<h-1:
                        grid[ny][nx] = "."

        # Large island: add 1-tile sand border
        if rw >= 4 or rh >= 4:
            for dy in range(-rh-1, rh+2):
                for dx in range(-rw-1, rw+2):
                    nx,ny = cx+dx, cy+dy
                    if not (1<=nx<w-1 and 1<=ny<h-1): continue
                    if grid[ny][nx] in WATER_CHARS:
                        if any(grid[ny+ddy][nx+ddx]=="."
                               for ddx,ddy in ((0,-1),(0,1),(1,0),(-1,0))
                               if 0<=nx+ddx<w and 0<=ny+ddy<h):
                            grid[ny][nx] = "x"
        return


# ── Water auto-tiling ─────────────────────────────────────────────────

def _is_land(grid, w, h, x, y):
    if x < 0 or y < 0 or x >= w or y >= h:
        return False   # out-of-bounds = open water (sea connects to neighbours)
    ch = grid[y][x]
    if ch == "#":
        return False   # border walls treated as open water so sea edges stay open
    return ch not in WATER_CHARS


def _remove_tiny_water_blobs(grid, w, h, min_size=5):
    """
    Flood-fill cleanup: any water blob smaller than min_size tiles is
    filled back to grass. This is NOT autotiling — water stays '~' for
    every tile, this just prevents stray 1-2 tile puddle artefacts from
    generation. Purely a quality pass on raw flat tiles.
    """
    visited = [[False] * w for _ in range(h)]
    for sy in range(1, h - 1):
        for sx in range(1, w - 1):
            if visited[sy][sx] or grid[sy][sx] not in WATER_CHARS:
                continue
            region, queue = [], [(sx, sy)]
            visited[sy][sx] = True
            while queue:
                cx, cy = queue.pop()
                region.append((cx, cy))
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, ny = cx + dx, cy + dy
                    if 0 <= nx < w and 0 <= ny < h and not visited[ny][nx] \
                            and grid[ny][nx] in WATER_CHARS:
                        visited[ny][nx] = True
                        queue.append((nx, ny))
            if len(region) < min_size:
                for rx, ry in region:
                    grid[ry][rx] = "."


# ── Helper ────────────────────────────────────────────────────────────

def _weighted_choice(rng, items, weights):
    total = sum(weights)
    r = rng.uniform(0, total)
    acc = 0
    for item, w in zip(items, weights):
        acc += w
        if r <= acc: return item
    return items[-1]

def carve_path(grid, x0, y0, x1, y1, tile="."):
    x, y = x0, y0
    while x != x1:
        grid[y][x] = tile
        x += 1 if x1>x else -1
    while y != y1:
        grid[y][x] = tile
        y += 1 if y1>y else -1
    grid[y][x] = tile