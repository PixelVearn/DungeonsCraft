"""The Netherfall spritesheet.

DungeonsCraft_Tiles_Nether.png holds ONLY the Nether's own art (everything else is
transparent).  At load time those cells are laid over DungeonsCraft_Tiles1.png, so
overworld art lives in one place.  Cell list: assets/tiles/netherfall/Tiles Nether pos.txt
"""
from __future__ import annotations
from pathlib import Path

import pygame

from dungeonscraft.paths import ASSETS_DIR   # frozen-build-safe; never derive this from __file__

TILES_DIR = ASSETS_DIR / "tiles"
SHEET_NAME = "netherfall/DungeonsCraft_Tiles_Nether.png"

# item name -> (col, row) of its icon on the Nether sheet
ITEM_CELLS = {
    "nether_rock": (7, 6), "fortress_wall": (8, 6), "crimson_wall": (8, 7),
    "crimson_stem": (11, 8), "crimson_plank": (12, 8),
    "netherrack": (6, 14), "nylium": (7, 14), "soul_sand": (8, 14), "basalt": (9, 14),
    "nether_brick_floor": (10, 14), "crimson_floor": (11, 14),
    "cursed_skull": (6, 15), "smooth_nether_rock": (7, 15), "crimson_fence": (8, 15),
    "fortress_fence": (9, 15), "smooth_nether_fence": (10, 15),
    "fortress_door": (11, 15), "fortress_door_open": (12, 15),
    "crimson_door": (13, 15), "crimson_door_open": (14, 15),
}


def load(tiles_dir: Path = TILES_DIR) -> pygame.Surface:
    """Tiles1 with every non-empty Nether cell replacing the cell under it."""
    sheet = pygame.image.load(str(Path(tiles_dir) / "DungeonsCraft_Tiles1.png")).convert_alpha()
    own = pygame.image.load(str(Path(tiles_dir) / SHEET_NAME)).convert_alpha()
    for y in range(0, own.get_height(), 16):
        for x in range(0, own.get_width(), 16):
            rect = pygame.Rect(x, y, 16, 16)
            if own.subsurface(rect).get_bounding_rect().width:
                sheet.fill((0, 0, 0, 0), rect)
                sheet.blit(own, rect.topleft, rect)
    return sheet


def cell(name: str, tiles_dir: Path = TILES_DIR) -> pygame.Surface:
    """The 16x16 art of one Nether item / block."""
    col, row = ITEM_CELLS[name]
    return load(tiles_dir).subsurface((col * 16, row * 16, 16, 16)).copy()