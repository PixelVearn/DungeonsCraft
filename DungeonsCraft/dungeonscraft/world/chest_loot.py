"""
chest_loot.py  — Minecraft-style random chest loot tables.

Each chest gets a deterministic set of random items derived from its
world-coordinate seed. Loot now varies by WHERE the chest was found —
three distinct tables, not one generic list:

  "house"      — the small wood house (L1 underground house AND the
                 overworld house use this same modest, everyday table)
  "mineshaft"  — chests placed inside an L1 mineshaft patch
  "stronghold" — the L2 stronghold room's chest — deliberately the best
                 of the three, and made of different items entirely
                 (finished ingots/tools, not raw ore), not just bigger
                 numbers of the same stuff

Chests no longer spawn scattered through ordinary dungeon rooms at
all — only inside these three specific structures — so the loot_kind a
caller passes in should always be one of the three above.
"""
from __future__ import annotations
from dungeonscraft.worldgen.seed_generator import SeededRNG

CHEST_ROWS = 3
CHEST_COLS = 9
CHEST_SIZE = CHEST_ROWS * CHEST_COLS   # 27 slots, same as Minecraft

# (item_name, weight, min_count, max_count)

_LOOT_TABLE_HOUSE: list = [
    ("coin",         50, 1, 6),
    ("potion",       25, 1, 2),
    ("wood_sword",   10, 1, 1),
    ("stone_axe",    8,  1, 1),
    ("torch",        8,  1, 2),
    ("coal",         12, 1, 3),
    ("wood_pickaxe", 6,  1, 1),
]

_LOOT_TABLE_MINESHAFT: list = [
    ("coal",         30, 2, 6),
    ("raw_iron",     25, 1, 4),
    ("coin",         20, 1, 6),
    ("rail",         15, 2, 5),
    ("stone_pickaxe",10, 1, 1),
    ("torch",        10, 1, 1),
    ("raw_gold",     6,  1, 2),
]

_LOOT_TABLE_STRONGHOLD: list = [
    ("iron_ingot",   20, 2, 5),
    ("coin",         20, 8, 20),
    ("raw_gold",     15, 1, 3),
    ("gold_ingot",   10, 1, 2),
    ("iron_pickaxe", 10, 1, 1),
    ("iron_sword",   10, 1, 1),
    ("potion",       15, 2, 4),
]

SKULLS_PER_STRONGHOLD_CHEST = (1, 2)      # 1-2 Cursed Skulls per stronghold chest, never more

# Netherfall fortress chests: nether-flavoured haul, and NO cursed skulls.
_LOOT_TABLE_FORTRESS: list = [
    ("gold_ingot",    24, 1, 4),
    ("coin",          22, 6, 18),
    ("raw_gold",      14, 1, 3),
    ("iron_ingot",    14, 1, 3),
    ("potion",        14, 1, 3),
    ("iron_sword",     6, 1, 1),
    ("coal",          10, 2, 6),
]

# A BURIED treasure chest (the librarian's Treasure Map): you dug for it, so it pays well in
# coins and ingots, with a chance of a good tool, armour or a potion.
_LOOT_TABLE_TREASURE: list = [
    ("coin",          30, 12, 30),
    ("gold_ingot",    18, 2, 5),
    ("iron_ingot",    16, 3, 7),
    ("raw_gold",      12, 2, 5),
    ("potion",        10, 1, 3),
    ("gold_sword",     5, 1, 1),
    ("iron_pickaxe",   5, 1, 1),
    ("iron_chestplate", 3, 1, 1),
    ("gold_helmet",    3, 1, 1),
]

_TABLES: dict[str, list] = {
    "treasure":   _LOOT_TABLE_TREASURE,
    "fortress":   _LOOT_TABLE_FORTRESS,
    "house":      _LOOT_TABLE_HOUSE,
    "mineshaft":  _LOOT_TABLE_MINESHAFT,
    "stronghold": _LOOT_TABLE_STRONGHOLD,
}

# Stronghold chests feel like a genuine haul, not just "one better item" —
# a couple more stacks than the other two tables.
_NUM_STACKS_RANGE: dict[str, tuple] = {
    "treasure":   (5, 8),
    "fortress":   (4, 6),
    "house":      (3, 5),
    "mineshaft":  (3, 5),
    "stronghold": (4, 7),
}


def _loot_rng_seed(wx: int, wy: int, depth: int, loot_kind: str, world_seed: int) -> int:
    """Stable 32-bit seed for one chest.

    Built with crc32 over a plain string -- NOT hash((..., loot_kind, ...)): Python
    randomises str hashes per process (PYTHONHASHSEED), so the old version rolled
    DIFFERENT loot for the same untouched chest every time the game was launched.
    The WORLD SEED is part of it, so two worlds no longer share identical chests
    just because a chest happens to sit on the same coordinates.
    """
    import zlib
    return zlib.crc32(f"chest|{world_seed}|{wx}|{wy}|{depth}|{loot_kind}".encode("utf-8")) & 0xFFFF_FFFF


def generate_chest_loot(cx: int, cy: int, depth: int = 0,
                        loot_kind: str = "house", world_seed: int = 0) -> list:
    """
    Return a 27-element slot list [(name, count) or None, ...]
    deterministically from the chest's STABLE world tile (cx, cy = world
    coordinates, not viewport-local ones), the depth, the world seed AND which
    of the three structures it was found in.

    The result is always the same for the same world + coords + loot_kind --
    in every launch of the game -- so a fresh-generated world and a loaded
    world both see the same chest contents before the player touches it.
    """
    table = _TABLES.get(loot_kind, _LOOT_TABLE_HOUSE)
    lo, hi = _NUM_STACKS_RANGE.get(loot_kind, (3, 5))

    rng = SeededRNG(_loot_rng_seed(cx, cy, depth, loot_kind, world_seed))

    num_stacks = rng.randint(lo, hi)
    slots: list = [None] * CHEST_SIZE

    total_weight = sum(w for _, w, _, _ in table)
    chosen_positions: set[int] = set()

    for _ in range(num_stacks):
        # Weighted random item
        roll = rng.randint(0, total_weight - 1)
        cumulative = 0
        name, _, min_c, max_c = table[0]
        for item_name, weight, mn, mx in table:
            cumulative += weight
            if roll < cumulative:
                name, min_c, max_c = item_name, mn, mx
                break

        count = rng.randint(min_c, max_c)

        # Random empty slot
        empty = [i for i in range(CHEST_SIZE) if i not in chosen_positions]
        if not empty:
            break
        pos = rng.choice(empty)
        chosen_positions.add(pos)
        slots[pos] = (name, count)

    # Cursed Skulls (the keys to Netherfall) are NOT craftable -- they come from stronghold chests only,
    # and every stronghold chest holds 1-2 of them (the skull gate needs 12 in all).
    if loot_kind == "stronghold":
        empty = [i for i in range(CHEST_SIZE) if i not in chosen_positions]
        if empty:
            slots[rng.choice(empty)] = ("cursed_skull", rng.randint(*SKULLS_PER_STRONGHOLD_CHEST))

    return slots