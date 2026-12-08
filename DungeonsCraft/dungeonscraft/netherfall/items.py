"""Netherfall items: names, hints and the icon loader (icons are cells of the Netherfall sheet, see sheet.py)."""
from __future__ import annotations
from pathlib import Path

import pygame

from dungeonscraft.netherfall import sheet as nether_sheet

ITEM_NAMES = {
    "cursed_skull":  "Cursed Skull",
    "crimson_stem":  "Crimson Stem",
    "crimson_plank": "Crimson Plank",
    "crimson_wall":  "Crimson Wall",
    "nether_rock":   "Nether Rock",
    "fortress_wall": "Fortress Wall",
    "netherrack":    "Netherrack",
    "crimson_fence": "Crimson Fence",
    "crimson_door": "Crimson Door",
    "fortress_door": "Fortress Door",
    "smooth_nether_rock": "Smooth Nether Rock",
    "smooth_nether_fence": "Smooth Nether Fence",
    "fortress_fence": "Fortress Fence",
    "nylium":        "Nylium",
    "soul_sand":     "Soul Sand",
    "basalt":        "Basalt",
    "nether_brick_floor": "Nether Brick Floor",
    "crimson_floor": "Crimson Floor",
}
ITEM_HINTS = {
    "cursed_skull":  "RMB on a skull-gate frame: seat it (RMB again to take it back)",
    "crimson_stem":  "Crimson wood from Netherfall: craft into planks",
    "crimson_plank": "Crimson wood: craft 9 into walls",
    "crimson_wall":  "RMB: Place",
    "nether_rock":   "Nether rock wall: RMB to place",
    "fortress_wall": "Nether-brick fortress wall: RMB to place",
    "crimson_fence": "RMB: Place",
    "crimson_door": "RMB: Place",
    "fortress_door": "RMB: Place",
    "smooth_nether_rock": "RMB: Place",
    "smooth_nether_fence": "RMB: Place (a pickaxe breaks it fastest)",
    "fortress_fence": "RMB: Place (a pickaxe breaks it fastest)",
    "netherrack":    "RMB: Fill a Hole / lay the base layer",
    "nylium":        "RMB: Place",
    "soul_sand":     "RMB: Place",
    "basalt":        "RMB: Place",
    "nether_brick_floor": "RMB: Place",
    "crimson_floor": "RMB: Place",
}
NETHER_ITEMS = frozenset(ITEM_NAMES)
_cache: dict = {}


def item_icon(project_dir: Path, name: str) -> pygame.Surface | None:
    """16x16 icon of a Netherfall item, or None if `name` isn't one."""
    if name not in NETHER_ITEMS:
        return None
    if name not in _cache:
        try:
            _cache[name] = nether_sheet.cell(name, Path(project_dir) / "assets" / "tiles")
        except Exception:
            _cache[name] = None
    return _cache[name]