"""
floors.py -- the ground of Netherfall is NOT the overworld's ground in a red coat.

Like Minecraft, the Nether has its own blocks.  Each one is a real map-tile character (so a block you dig
up and carry home keeps its look, exactly like the crimson wall keeps its colour), with its own item:

    netherrack          the base layer (the overworld's dirt "M")  -- dig it and you get a hole "H"
    nylium              the surface (the overworld's grass ".")    -- sits on netherrack
    soul sand           (sand "x")       basalt        (road "9")
    nether brick floor  (stone floor "O")                crimson floor (wood floor "N")

Every one of them behaves like its overworld ANALOG (walkable, a liquid can flood it, ...) -- that is the
only thing the rest of the game needs to know, see ANALOG.  The art lives in reserved cells of the Netherfall
sheet (tools/make_netherfall_assets.py) and is painted into whichever sheet is loaded (see paint_art), the
same trick the game already uses for obsidian.
"""
from __future__ import annotations

NETHERRACK    = "\ue100"
NYLIUM        = "\ue101"
SOUL_SAND     = "\ue102"
BASALT        = "\ue103"
NETHER_BRICK  = "\ue104"
CRIMSON_FLOOR = "\ue105"

CHARS = (NETHERRACK, NYLIUM, SOUL_SAND, BASALT, NETHER_BRICK, CRIMSON_FLOOR)
BASE = NETHERRACK                                   # what is under everything (the overworld's "M")

# nether char -> the overworld char whose rules it follows
ANALOG = {NETHERRACK: "M", NYLIUM: ".", SOUL_SAND: "x", BASALT: "9",
          NETHER_BRICK: "O", CRIMSON_FLOOR: "N"}
# overworld char -> nether char (what the Nether generator writes, and what old saves are migrated to)
NETHER_OF = {v: k for k, v in ANALOG.items()}

# (col, row) on the Netherfall sheet where each block's art lives (free cells of the sheet)
ART_CELL = {NETHERRACK: (6, 14), NYLIUM: (7, 14), SOUL_SAND: (8, 14),
            BASALT: (9, 14), NETHER_BRICK: (10, 14), CRIMSON_FLOOR: (11, 14)}

# break kind (see world/breakables.py) and item of each block
KIND = {NETHERRACK: "floor_netherrack", NYLIUM: "floor_nylium", SOUL_SAND: "floor_soul_sand",
        BASALT: "floor_basalt", NETHER_BRICK: "floor_nether_brick", CRIMSON_FLOOR: "floor_crimson"}
ITEM = {NETHERRACK: "netherrack", NYLIUM: "nylium", SOUL_SAND: "soul_sand",
        BASALT: "basalt", NETHER_BRICK: "nether_brick_floor", CRIMSON_FLOOR: "crimson_floor"}
CHAR_OF_ITEM = {v: k for k, v in ITEM.items()}
KIND_ITEMS = frozenset(ITEM.values())               # the placeable floor items of the Nether

_TABLE = {ord(o): n for o, n in NETHER_OF.items()}


def analog(ch: str) -> str:
    """The overworld character whose rules `ch` follows (any other character is returned as is)."""
    return ANALOG.get(ch, ch)


def to_nether(text: str) -> str:
    """Overworld floor characters -> Netherfall's own (a chunk row, or a single tile char)."""
    return text.translate(_TABLE)


def paint_art(sheet, nether_sheet) -> None:
    """Copy the six blocks' art from `nether_sheet` into their reserved cells of `sheet` (in memory), so
    the overworld tileset can draw them too.  Cells that are already painted are left alone."""
    if sheet is None or nether_sheet is None:
        return
    import pygame
    for ch in CHARS:
        col, row = ART_CELL[ch]
        rect = pygame.Rect(col * 16, row * 16, 16, 16)
        if sheet is not nether_sheet:
            sheet.fill((0, 0, 0, 0), rect)
            sheet.blit(nether_sheet, rect.topleft, rect)
