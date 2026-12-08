"""
nether_gen.py -- Netherfall chunk generator (infinite, seamless, deterministic from the world seed).

Terrain is value-noise sampled at GLOBAL tile coordinates, so chunks line up with no seams:

    crimson forest   '.' crimson nylium (recoloured grass) with crimson trees ("Tn")
    nether wastes    'M' netherrack (recoloured dirt)
    soul sand valley 'x' soul sand (recoloured sand)
    basalt delta     '9' basalt (recoloured road), the lava-richest biome
    lava pools       'A' everywhere -- a lot of them, as in the Nether
    rock outcrops    '#'  (dark nether rock)
    fortresses       4-chunk walled compounds (fortress.py)
                     (lava vault, iron gate + levers, libraries, prison cells, guarded)
    Vearn's Sanctum  chunk (0, 0): the Obsidian Sanctum, the boss arena, with a causeway to the
                     arrival platform where the skull gate drops you.
"""
from __future__ import annotations
import math

from dungeonscraft.world.world_state import ChunkData
from dungeonscraft.netherfall import constants as C
from dungeonscraft.netherfall import floors
from dungeonscraft.netherfall import fortress

IW, IH = 38, 28                 # interior of a chunk (the 1-tile border ring is never walked on)
_WALKABLE = (".", "M", "x", "9", "O")


# ---------------------------------------------------------------------------
# noise
# ---------------------------------------------------------------------------
def _h(seed: int, ix: int, iy: int, salt: int) -> float:
    n = (int(seed) * 0x9E3779B1) ^ (ix * 0x85EBCA6B) ^ (iy * 0xC2B2AE35) ^ (salt * 0x27D4EB2F)
    n &= 0xFFFFFFFF
    n ^= n >> 15
    n = (n * 0x2545F491) & 0xFFFFFFFF
    n ^= n >> 13
    n = (n * 0x27D4EB2F) & 0xFFFFFFFF
    n ^= n >> 16
    return n / 0xFFFFFFFF


def _smooth(t: float) -> float:
    return t * t * (3 - 2 * t)


def _vnoise(seed: int, salt: int, x: float, y: float, scale: float) -> float:
    fx, fy = x / scale, y / scale
    ix, iy = math.floor(fx), math.floor(fy)
    tx, ty = _smooth(fx - ix), _smooth(fy - iy)
    a, b = _h(seed, ix, iy, salt), _h(seed, ix + 1, iy, salt)
    c, d = _h(seed, ix, iy + 1, salt), _h(seed, ix + 1, iy + 1, salt)
    return (a + (b - a) * tx) * (1 - ty) + (c + (d - c) * tx) * ty


def _fbm(seed: int, salt: int, x: float, y: float, scale: float) -> float:
    return 0.65 * _vnoise(seed, salt, x, y, scale) + 0.35 * _vnoise(seed, salt + 1, x, y, scale / 2.3)


def biome_at(seed: int, gx: int, gy: int) -> str:
    b = _fbm(seed, 11, gx, gy, 70)
    if b < 0.38:
        return "wastes"
    if b < 0.60:
        return "forest"
    if b < 0.76:
        return "soul"
    return "delta"


# ---------------------------------------------------------------------------
# generator
# ---------------------------------------------------------------------------
def generate_nether_chunk(rng, cx: int, cy: int, w: int, h: int, world_seed: int = 0) -> ChunkData:
    seed = int(world_seed)
    grid = [["#"] * w for _ in range(h)]
    objects: dict = {}

    for ly in range(1, h - 1):
        for lx in range(1, w - 1):
            gx, gy = cx * IW + (lx - 1), cy * IH + (ly - 1)
            biome = biome_at(seed, gx, gy)
            ch = {"wastes": "M", "forest": ".", "soul": "x", "delta": "9"}[biome]
            if biome == "forest" and _h(seed, gx, gy, 21) < 0.12:
                ch = "M"                                    # bare netherrack patches in the forest
            elif biome == "wastes" and _fbm(seed, 31, gx, gy, 14) > 0.66:
                ch = "."                                    # a little nylium creeping into the wastes
            elif biome == "soul" and _h(seed, gx, gy, 22) < 0.10:
                ch = "M"
            # lava: lots of it, most of all in the basalt delta
            lava_n = _fbm(seed, 41, gx, gy, 16)
            thr = 0.575 if biome == "delta" else 0.625
            if lava_n > thr:
                ch = "A"
            # dark nether rock outcrops
            elif _fbm(seed, 51, gx, gy, 9) > 0.715:
                ch = "#"
            elif ch == "." and _h(seed, gx, gy, 61) < 0.115:
                objects[(lx, ly)] = "Tn"                    # crimson tree
            grid[ly][lx] = ch

    monsters: list = []

    is_arena = (cx, cy) == C.ARENA_CHUNK
    if is_arena:
        _stamp_sanctum(grid, objects)
    else:
        # nether fortress: a 4-chunk walled compound (netherfall/fortress.py)
        cells = fortress.fortress_chunks(seed, cx, cy)
        if cells:
            fortress.stamp(grid, objects, monsters, rng.branch("fortress"), cx, cy, cells)
        else:
            fortress.clear_approaches(grid, objects, seed, cx, cy)

    # wandering monsters: magma slimes + the nether's undead
    mrng = rng.branch("nether_monsters")
    want = 0 if is_arena else mrng.randint(3, 6)
    tries = 0
    while want > 0 and tries < 300:
        tries += 1
        tx, ty = mrng.randint(3, w - 4), mrng.randint(3, h - 4)
        if grid[ty][tx] not in _WALKABLE or (tx, ty) in objects:
            continue
        if any(grid[ty + dy][tx + dx] in ("A", "#") for dx in (-1, 0, 1) for dy in (-1, 0, 1)):
            continue
        if any(abs(px - tx) + abs(py - ty) < 4 for _, px, py in monsters):
            continue
        monsters.append((mrng.choice(["magma_slime", "magma_slime", "undead"]), tx, ty))
        want -= 1

    # Everything above is written with the overworld's floor characters (the stronghold builder, the sanctum...
    # all speak them); the Nether's ground blocks are their own characters, see netherfall/floors.py.
    from dungeonscraft.worldgen.dungeon_generator import _mount_wall_objects
    plain = ["".join(r) for r in grid]
    wall_torches = _mount_wall_objects(plain, objects)       # levers and torches go on walls
    rows = [floors.to_nether(r) for r in plain]
    return ChunkData(rows=rows, objects=objects, monster_placements=monsters, wall_torches=wall_torches)


# ---------------------------------------------------------------------------
# Vearn's Obsidian Sanctum
# ---------------------------------------------------------------------------
def sanctum_distance(lx: float, ly: float) -> float:
    return math.hypot(lx - C.ARENA_CENTER[0], ly - C.ARENA_CENTER[1])


def _stamp_sanctum(grid, objects) -> None:
    ax, ay = C.ARENA_CENTER
    R = C.ARENA_RADIUS
    h, w = len(grid), len(grid[0])
    for ly in range(1, h - 1):
        for lx in range(1, w - 1):
            d = math.hypot(lx - ax, ly - ay)
            south = ly > ay and abs(lx - ax) <= 1          # the gate / causeway
            if d <= R:
                grid[ly][lx] = "O"                           # nether-brick sanctum floor
                objects.pop((lx, ly), None)
            elif d <= R + 1.3:
                grid[ly][lx] = "O" if south else "Q"         # obsidian ring, open to the south
                objects.pop((lx, ly), None)
            elif d <= R + 3.6:
                grid[ly][lx] = "O" if south else "A"         # lava moat, one causeway across
                objects.pop((lx, ly), None)
    # arrival platform (where the skull gate delivers you), tied into the causeway
    px, py = C.ARRIVAL_LOCAL
    for ly in range(py - 3, h - 1):
        for lx in range(px - 3, px + 4):
            grid[ly][lx] = "O"
            objects.pop((lx, ly), None)
    # obsidian pillars around the floor (cover from Vearn's hellfire)
    for k in range(8):
        a = k * math.pi / 4 + math.pi / 8
        x, y = round(ax + math.cos(a) * 6.4), round(ay + math.sin(a) * 6.4)
        objects[(x, y)] = "Wo"
    # the middle of the floor stays clear: Vearn's circle
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            objects.pop((ax + dx, ay + dy), None)