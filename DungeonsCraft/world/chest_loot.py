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

_TABLES: dict[str, list] = {
    "house":      _LOOT_TABLE_HOUSE,
    "mineshaft":  _LOOT_TABLE_MINESHAFT,
    "stronghold": _LOOT_TABLE_STRONGHOLD,
}

# Stronghold chests feel like a genuine haul, not just "one better item" —
# a couple more stacks than the other two tables.
_NUM_STACKS_RANGE: dict[str, tuple] = {
    "house":      (3, 5),
    "mineshaft":  (3, 5),
    "stronghold": (4, 7),
}


def generate_chest_loot(cx: int, cy: int, depth: int = 0,
                        loot_kind: str = "house") -> list:
    """
    Return a 27-element slot list [(name, count) or None, ...]
    deterministically from the chest's world tile (cx, cy, depth) AND
    which of the three structures it was found in.

    The result is always the same for the same coords + loot_kind, so a
    fresh-generated world and a loaded world both see the same chest
    contents before the player touches it.
    """
    table = _TABLES.get(loot_kind, _LOOT_TABLE_HOUSE)
    lo, hi = _NUM_STACKS_RANGE.get(loot_kind, (3, 5))

    rng = SeededRNG(hash((cx, cy, depth, loot_kind, 0xC4E5_7)) & 0xFFFF_FFFF)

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

    return slots