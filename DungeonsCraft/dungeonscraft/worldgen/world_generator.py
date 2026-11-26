"""
world_generator.py
------------------
Generates the outdoor world layout — no houses.
Places:
  - Monsters (slimes, elves, undead) at random positions
  - Wilderness dungeon entrances (stairs down 'd') scattered around the map
"""

from __future__ import annotations
from dataclasses import dataclass, field
from dungeonscraft.worldgen.seed_generator import SeededRNG

SAFE_TILES  = {".", "9", "M", "N"}
GRASS_ONLY  = {"."}

# Water tile symbol — monsters must not spawn on or adjacent to it.
# Flat retro tile model: water is always '~', no shore/corner variants.
SOLID_CHARS = {"#", "V", "~", "H", "g", "i", "b", "A", "Q"}   # A = lava, Q = obsidian


def _is_clear_spawn(rows: list[str], tx: int, ty: int,
                    objects: dict, blocking_objects: set) -> bool:
    """Return True only if the tile and all 8 neighbours are non-solid.
    Flat retro tile model — water is a single solid symbol, no shore
    or corner variants to worry about."""
    h = len(rows)
    w = len(rows[0]) if h else 0
    for dy in range(-1, 2):
        for dx in range(-1, 2):
            nx, ny = tx + dx, ty + dy
            if not (0 <= nx < w and 0 <= ny < h):
                return False
            if rows[ny][nx] in SOLID_CHARS:
                return False
            if objects.get((nx, ny)) in blocking_objects:
                return False
    return True

# (type, minimum distance from the spawn point in tiles, weight)
MONSTER_TYPES = [
    ("slime",  4, 3),   # weakest: the only thing found right next to the spawn
    ("undead", 6, 2),   # hostile melee fighter
]


@dataclass
class WorldLayout:
    player_spawn: tuple[int, int]
    house_tiles: list[tuple[int, int]]          # kept empty — no houses
    house_has_dungeon: list[bool]               # kept empty
    monster_placements: list[tuple[str, int, int]]
    dungeon_stair_tiles: list[tuple[int, int]]
    objects: dict[tuple[int, int], str] = field(default_factory=dict)


def generate_world_layout(
    rng: SeededRNG,
    rows: list[str],
    num_houses: int | None = None,
    num_monsters: int | None = None,
    existing_objects: dict | None = None,
) -> WorldLayout:
    h = len(rows)
    w = len(rows[0]) if h > 0 else 0

    # Objects already on the map (e.g. trees) — monsters must not overlap these
    existing_objects = existing_objects or {}
    BLOCKING = {"h", "Le", "T", "|", "c", "C"}

    monster_rng = rng.branch("monsters")
    stair_rng   = rng.branch("wilderness_stairs")

    grass_tiles: list[tuple[int, int]] = []
    safe_tiles:  list[tuple[int, int]] = []

    for ty in range(2, h - 2):
        for tx in range(2, w - 2):
            ch = rows[ty][tx]
            if ch in GRASS_ONLY:
                grass_tiles.append((tx, ty))
            if ch in SAFE_TILES:
                safe_tiles.append((tx, ty))

    if not grass_tiles:
        grass_tiles = safe_tiles

    player_spawn = (2, 2)

    def dist_from_spawn(tx, ty):
        return abs(tx - player_spawn[0]) + abs(ty - player_spawn[1])

    occupied: set[tuple[int, int]] = {player_spawn}

    # --- Monsters ---
    if num_monsters is None:
        num_monsters = monster_rng.randint(1, 3)      # per new chunk (was 2-4: too many monsters)

    monster_placements: list[tuple[str, int, int]] = []
    monster_candidates = [
        t for t in safe_tiles
        if dist_from_spawn(*t) >= 5
        and t not in occupied
        and _is_clear_spawn(rows, t[0], t[1], existing_objects, BLOCKING)
    ]
    monster_rng.shuffle(monster_candidates)

    types, weights = zip(*[(t, wt) for t, _, wt in MONSTER_TYPES])
    min_dists = {t: d for t, d, _ in MONSTER_TYPES}

    for (mx, my) in monster_candidates:
        if len(monster_placements) >= num_monsters:
            break
        if (mx, my) in occupied:
            continue
        eligible = [t for t in types if dist_from_spawn(mx, my) >= min_dists[t]]
        if not eligible:
            continue
        mtype = monster_rng.choice(eligible)
        monster_placements.append((mtype, mx, my))
        occupied.add((mx, my))

    # --- Dungeon stairs — place 2-4 scattered entrances ---
    dungeon_stair_tiles: list[tuple[int, int]] = []
    num_stairs = stair_rng.randint(2, 4)
    stair_candidates = [
        t for t in grass_tiles
        if dist_from_spawn(*t) >= 8
        and t not in occupied
        and _is_clear_spawn(rows, t[0], t[1], existing_objects, BLOCKING)
    ]
    stair_rng.shuffle(stair_candidates)

    for (sx, sy) in stair_candidates:
        if len(dungeon_stair_tiles) >= num_stairs:
            break
        # Space stairs apart from each other
        if any(abs(sx - ox) + abs(sy - oy) < 6 for ox, oy in dungeon_stair_tiles):
            continue
        dungeon_stair_tiles.append((sx, sy))
        occupied.add((sx, sy))

    # --- Build objects dict ---
    objects: dict[tuple[int, int], str] = {}
    for (sx, sy) in dungeon_stair_tiles:
        objects[(sx, sy)] = "d"

    return WorldLayout(
        player_spawn=player_spawn,
        house_tiles=[],
        house_has_dungeon=[],
        monster_placements=monster_placements,
        dungeon_stair_tiles=dungeon_stair_tiles,
        objects=objects,
    )