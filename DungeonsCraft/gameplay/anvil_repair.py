"""
anvil_repair.py
---------------
The rules for REPAIRING gear at an anvil, the way Minecraft's anvil does it.
Pure logic only (no pygame, no game state) so it can be tested on its own;
game_panel.py feeds it the anvil grid and applies whatever it decides.

What can be repaired
--------------------
Iron and gold tools / weapons / armor -- exactly the gear the anvil crafts.
(Wood and stone tools are not repairable.)

Two ways to repair, both done by filling the anvil's 3x3 grid:

  1. Material repair   one damaged item + its metal ingots
                       (iron gear -> iron ingots, gold gear -> gold ingots).
                       Every ingot restores 1/4 of the item's maximum
                       durability. Only as many ingots as are actually
                       needed get used up -- put in a whole stack and the
                       rest stays in the grid.

  2. Combining         two of the SAME item, at least one damaged. The
                       result has both items' remaining durability added
                       together plus a 12% bonus (capped at full).

Anything else in the grid (a third item, the wrong ingot, an undamaged item
with nothing to fix it with, ...) means "no repair" and the normal anvil
crafting recipes apply instead.

Durability here is "uses remaining" -- the same unit game_panel already
tracks for tools and armor. An item that has never been used (or is fully
repaired) has no entry, which this module treats as `max` ("full").
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional, Sequence

from dungeonscraft.gameplay import crafting
from dungeonscraft.world.breakables import TOOL_DURABILITY

# Which metal repairs which tier. Tiers missing here (wood, stone) can't be
# repaired at an anvil.
REPAIR_MATERIAL_FOR_TIER = {"iron": "iron_ingot", "gold": "gold_ingot"}

# Minecraft: each unit of repair material restores a quarter of max durability.
MATERIAL_REPAIR_FRACTION = 4          # restores max // 4 per ingot
# Minecraft: combining two damaged items adds a 12% bonus on top of the sum.
COMBINE_BONUS_PERCENT = 12

_TOOL_SUFFIXES = ("_sword", "_axe", "_pickaxe", "_shovel", "_hoe")


@dataclass(frozen=True)
class RepairInfo:
    """What an anvil needs to know about one repairable item type."""
    tier: str            # "iron" / "gold"
    material: str        # the ingot that repairs it
    max_uses: int        # full durability


@dataclass(frozen=True)
class RepairPlan:
    """A repair the current anvil grid would perform if the player took the result."""
    kind: str                         # "material" or "combine"
    item: str                         # the item that comes out
    old_uses: int                     # durability of the item being repaired (the more worn one when combining)
    new_uses: int                     # durability after the repair
    max_uses: int
    item_cells: tuple                 # grid cells holding the item(s) that get consumed
    material_cells: tuple             # grid cells holding the ingots (material repair only)
    materials_used: int               # how many ingots get used up (material repair only)
    material: Optional[str] = None    # which ingot ("iron_ingot" / "gold_ingot")

    @property
    def is_full(self) -> bool:
        return self.new_uses >= self.max_uses


def repair_info(item_name: Optional[str]) -> Optional[RepairInfo]:
    """RepairInfo for `item_name`, or None if the anvil can't repair it."""
    if not item_name:
        return None
    max_uses = None
    tier = None
    for suffix in _TOOL_SUFFIXES:                     # tools & weapons: tier is the prefix
        if item_name.endswith(suffix):
            tier = item_name[: -len(suffix)]
            max_uses = TOOL_DURABILITY.get(tier)
            break
    else:                                             # armor: durability is per piece
        max_uses = crafting.ARMOR_DURABILITY.get(item_name)
        if max_uses is not None:
            tier = item_name.split("_", 1)[0]
    if max_uses is None or tier not in REPAIR_MATERIAL_FOR_TIER:
        return None
    return RepairInfo(tier=tier, material=REPAIR_MATERIAL_FOR_TIER[tier], max_uses=max_uses)


def is_repair_material(item_name: Optional[str]) -> bool:
    return item_name in REPAIR_MATERIAL_FOR_TIER.values()


def uses_per_material(max_uses: int) -> int:
    """Durability one ingot restores (a quarter of the maximum, at least 1)."""
    return max(1, max_uses // MATERIAL_REPAIR_FRACTION)


def repair_with_material(max_uses: int, uses: int, material_count: int) -> tuple[int, int]:
    """Spend up to `material_count` ingots on an item at `uses` durability.
    Returns (new_uses, ingots_used) -- stops as soon as the item is full, so
    ingots are never wasted."""
    uses = max(0, min(uses, max_uses))
    damage = max_uses - uses
    per = uses_per_material(max_uses)
    used = 0
    while damage > 0 and used < material_count:
        damage -= min(damage, per)
        used += 1
    return max_uses - damage, used


def combine_uses(max_uses: int, uses_a: int, uses_b: int) -> int:
    """Durability of two same-type items merged: both remainders plus a 12%
    bonus, capped at full."""
    bonus = max_uses * COMBINE_BONUS_PERCENT // 100
    return min(max_uses, uses_a + uses_b + bonus)


def plan_repair(grid: Sequence[Optional[tuple]],
                uses_of: Callable[[int], Optional[int]]) -> Optional[RepairPlan]:
    """Work out what repair (if any) the anvil `grid` describes.

    grid:    the 3x3 cells, each None or (item_name, count).
    uses_of: uses_of(cell_index) -> remaining durability of the tool/armor in
             that cell, or None when it is undamaged / untracked (= full).

    Returns None unless the grid is *exactly* one of:
      - one repairable item that is damaged + one or more of its ingots, or
      - two of the same repairable item, at least one damaged
    with nothing else in it.
    """
    gear = []          # (cell, name, RepairInfo) for every repairable item
    others = []        # (cell, name, count) for everything else
    for cell, slot in enumerate(grid):
        if slot is None:
            continue
        name, count = slot
        info = repair_info(name)
        if info is not None and count == 1:
            gear.append((cell, name, info))
        else:
            others.append((cell, name, count))

    def current_uses(cell: int, info: RepairInfo) -> int:
        u = uses_of(cell)
        return info.max_uses if u is None else max(0, min(int(u), info.max_uses))

    # ── Two of the same item: combine ───────────────────────────────────
    if len(gear) == 2 and not others:
        (c1, n1, i1), (c2, n2, _i2) = gear
        if n1 != n2:
            return None
        u1, u2 = current_uses(c1, i1), current_uses(c2, i1)
        if min(u1, u2) >= i1.max_uses:
            return None                                   # neither is damaged: nothing to fix
        return RepairPlan(kind="combine", item=n1, old_uses=min(u1, u2),
                          new_uses=combine_uses(i1.max_uses, u1, u2), max_uses=i1.max_uses,
                          item_cells=(c1, c2), material_cells=(), materials_used=0)

    # ── One item + its ingots: material repair ──────────────────────────
    if len(gear) == 1 and others:
        cell, name, info = gear[0]
        if any(n != info.material for _c, n, _cnt in others):
            return None                                   # wrong ingot / unrelated item present
        have = sum(cnt for _c, _n, cnt in others)
        uses = current_uses(cell, info)
        if uses >= info.max_uses:
            return None                                   # already full
        new_uses, used = repair_with_material(info.max_uses, uses, have)
        if used <= 0:
            return None
        return RepairPlan(kind="material", item=name, old_uses=uses, new_uses=new_uses,
                          max_uses=info.max_uses, item_cells=(cell,),
                          material_cells=tuple(c for c, _n, _cnt in others),
                          materials_used=used, material=info.material)
    return None
