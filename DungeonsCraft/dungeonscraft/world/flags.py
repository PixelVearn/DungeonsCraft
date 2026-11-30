"""Wall flags (banners): every city flies its OWN flag.

Art: assets/tiles/props/Flags1.png -- a 3 x 3 sheet of 16 x 16 flags.  Columns are the colours
(blue, red, purple), rows the designs (plain banner, arch, crest), so there are 9 different flags.

How a flag behaves (it follows the bell / torch / lever, nothing new is needed elsewhere):
  * It is a WALL-MOUNTED decoration: it lives in `world.wall_torches` under its own symbol and can
    only be put on a wall tile (natural wall, or a placed wall block) -- never on open ground.
  * It is breakable like a torch: by hand, 2 hits, and it drops itself so it can be hung again.
  * It cannot be crafted (yet): the only way to get one is to take it off a city wall.

Pure data + lazy pygame imports (like furniture.py), so world generation can import it headless.
"""

from __future__ import annotations

from pathlib import Path

COLORS = ("blue", "red", "purple")
DESIGNS = ("plain", "arch", "crest")


def _item_name(color: str, design: str) -> str:
    return f"flag_{color}" if design == "plain" else f"flag_{color}_{design}"


# Index i = row * 3 + col of the sheet: the same index names the symbol, so it never drifts from the art.
_CELL = [(col, row) for row in range(len(DESIGNS)) for col in range(len(COLORS))]
ALL_ITEMS = tuple(_item_name(COLORS[c], DESIGNS[r]) for (c, r) in _CELL)
_CELL_OF_ITEM = dict(zip(ALL_ITEMS, _CELL))

# Wall-mounted symbol of each flag (the key in world.wall_torches).
SYMBOL_OF_ITEM = {item: f"Flg{i}" for i, item in enumerate(ALL_ITEMS)}
ITEM_OF_SYMBOL = {v: k for k, v in SYMBOL_OF_ITEM.items()}
FLAG_SYMBOLS = frozenset(ITEM_OF_SYMBOL)


def is_flag_item(name: str) -> bool:
    return name in SYMBOL_OF_ITEM


def is_flag_symbol(symbol: str) -> bool:
    return symbol in ITEM_OF_SYMBOL


def symbol_for_item(item: str) -> str | None:
    return SYMBOL_OF_ITEM.get(item)


def item_for_symbol(symbol: str) -> str | None:
    return ITEM_OF_SYMBOL.get(symbol)


def flag_for_city(rng) -> str:
    """Pick a city's flag (an ITEM name) from a SeededRNG branch -- same city, same flag, always."""
    return rng.choice(ALL_ITEMS)


# ── Names / hints (merged into ui.py) ────────────────────────────────────────
def _display_name(item: str) -> str:
    c, r = _CELL_OF_ITEM[item]
    design = DESIGNS[r]
    return f"{COLORS[c].title()} Flag" if design == "plain" else f"{COLORS[c].title()} {design.title()} Flag"


ITEM_NAMES = {item: _display_name(item) for item in ALL_ITEMS}
ITEM_HINTS = {item: "RMB: Hang on a wall" for item in ALL_ITEMS}


# ── What breaking gives ──────────────────────────────────────────────────────
# The break "kind" of a flag is simply its item name, so each colour drops exactly itself.
FLAG_HP = {item: 2 for item in ALL_ITEMS}                  # cloth: a couple of hits, by hand
FLAG_DROPS = {item: (item, 1) for item in ALL_ITEMS}

_CLOTH = {"blue": (40, 90, 170), "red": (170, 25, 25), "purple": (130, 30, 150)}
PARTICLE_COLORS = {item: [_CLOTH[COLORS[_CELL_OF_ITEM[item][0]]], (190, 150, 50)] for item in ALL_ITEMS}


def break_kind(symbol: str) -> str | None:
    """Breakable kind of a wall-mounted flag symbol (None for anything else)."""
    return ITEM_OF_SYMBOL.get(symbol)


# ═════════════════════════════════════════════════════════════════════════════
#  Art (pygame is imported lazily, so the data above works without it)
# ═════════════════════════════════════════════════════════════════════════════
SHEET = "Flags1.png"
CELL_PX = 16


def _sheet(project_dir):
    import pygame
    path = Path(project_dir) / "assets" / "tiles" / "props" / SHEET
    return pygame.image.load(str(path)).convert_alpha()


def _cell(sheet, col: int, row: int):
    import pygame
    surf = pygame.Surface((CELL_PX, CELL_PX), pygame.SRCALPHA)
    surf.blit(sheet, (0, 0), pygame.Rect(col * CELL_PX, row * CELL_PX, CELL_PX, CELL_PX))
    return surf


def build_object_images(project_dir, tile_px: int) -> dict:
    """symbol -> Surface (scaled to one tile) for every wall flag."""
    imgs: dict = {}
    try:
        import pygame
        sheet = _sheet(project_dir)
        for item, (c, r) in _CELL_OF_ITEM.items():
            raw = _cell(sheet, c, r)
            imgs[SYMBOL_OF_ITEM[item]] = raw if tile_px == CELL_PX else pygame.transform.scale(raw, (tile_px, tile_px))
    except Exception as exc:                      # a missing sheet must never crash the game
        print(f"[flags] could not load {SHEET}: {exc}")
    return imgs


def item_icon(project_dir, name: str):
    """16x16 inventory / drop icon of a flag ITEM (None if it is not one)."""
    cell = _CELL_OF_ITEM.get(name)
    if cell is None:
        return None
    try:
        return _cell(_sheet(project_dir), *cell)
    except Exception as exc:
        print(f"[flags] icon for {name}: {exc}")
        return None
