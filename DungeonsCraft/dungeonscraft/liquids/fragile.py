"""
fragile.py -- which objects a liquid wipes away (Minecraft: "water breaks torches").
------------------------------------------------------------------------------------
In Minecraft a liquid does not stop at every block.  Non-solid, "attached" things (torches,
levers, rails, saplings, flowers, mushrooms, cobwebs) are simply washed away when it flows
into them:

    WATER  breaks them and they DROP as items; it also puts out a campfire (campfire "K" and
           a cauldron-on-campfire "Ck").  There is no "unlit campfire" tile in this game, so a
           campfire hit by water is removed and drops itself, like the other objects.
    LAVA   destroys them with a hiss and NO drop.  It does not touch a campfire (a solid block).

Solid things (trees, walls, doors, fences, chests, signs ...) still BLOCK a liquid exactly like
before; lava sets the flammable ones on fire instead (see lava.tick_fire).

The sets are built lazily (first use) because the symbol tables live in modules that import
the liquid code, and importing them at load time would be circular.
"""
from __future__ import annotations

_sets: dict = {}


def _build() -> dict:
    from dungeonscraft.world.object_registry import RAIL_SYMBOLS
    from dungeonscraft.world.plants import PLANTS
    # Cobwebs (Cw0..Cw3) are non-solid too: water flows into them and washes
    # them away (dropping the cobweb item via BREAK_DROPS); lava destroys them.
    cobwebs = frozenset(f"Cw{i}" for i in range(4))
    soft = (frozenset({"L", "Lv", "Y", "Wh1", "Wh2", "Wh3", "Wh4"})
            | cobwebs | frozenset(PLANTS) | frozenset(RAIL_SYMBOLS))
    return {"water": soft | {"K", "Ck"}, "lava": soft}


def water_washes() -> frozenset:
    """Object symbols flowing / poured water wipes away (and drops)."""
    if not _sets:
        _sets.update(_build())
    return _sets["water"]


def lava_destroys() -> frozenset:
    """Object symbols lava wipes away (no drop)."""
    if not _sets:
        _sets.update(_build())
    return _sets["lava"]