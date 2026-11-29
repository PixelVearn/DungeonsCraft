"""
furniture.py
------------
Tables, tablecloth tables, chairs, thrones and carpets (art in assets/tiles/props).

How each piece lives in the world
---------------------------------
* TABLES / CLOTH TABLES / CHAIRS / THRONES are ordinary solid *objects* (world.objects), so
  they collide like every other piece of furniture and can be broken with a hit.
    "Tbl"  table              "Tcl" "Tcl1".."Tcl6"  table with a carpet (any colour) laid over it
    "Chu" "Chr" "Chd" "Chl"   chair FACING up / right / down / left (the facing is part of the symbol)
    "Thk"  king's throne      "Thq"  queen's throne
  Tables are AUTOTILED: the sprite (left end / middle / right end / single) is picked when the
  tile is drawn, from the tables on its east and west side (render_symbol); nothing extra is
  stored, so breaking or adding a table re-tiles the neighbours for free.

* CARPETS are part of the GROUND (world.rows), not objects, so a chair or a table can stand on
  one and a carpet can never be laid on a table / chair (those are objects: the tile is taken).
  A carpet remembers what floor it lies on ("N" wood or "O" stone) so breaking it gives that
  floor back, and its colour: one tile character per (colour, floor) pair.  Carpets are
  AUTOTILED at draw time from the same-coloured carpets on the 4 sides:
    - a tile with neighbours on both axes is part of a rug (corner / edge / centre piece);
    - a tile with neighbours on one axis only is a runner (end cap or middle);
    - a lonely tile is a small mat (runner_h with both fringes).

Chairs face the PLAYER, like Minecraft's stairs: look south and place one and it looks north
(chair_facing_for_look).  The round stool in chairs.png is deliberately not used.

This module is pure logic + lazy pygame art building, so it can be unit-tested headlessly.
"""
from __future__ import annotations

from pathlib import Path

# ── Symbols ──────────────────────────────────────────────────────────────────
TABLE = "Tbl"
# A table with a carpet laid on it ("cloth table"): not an item of its own, one symbol per carpet
# colour -- "Tcl" is the red one, "Tcl1".."Tcl6" the others (index in CARPET_COLORS).
CARPET_COLORS = ("red", "black", "blue", "brown", "cream", "green", "purple")
CLOTH_TABLE_BY_COLOR = {c: ("Tcl" if i == 0 else f"Tcl{i}") for i, c in enumerate(CARPET_COLORS)}
COLOR_BY_CLOTH_TABLE = {v: k for k, v in CLOTH_TABLE_BY_COLOR.items()}
CLOTH_TABLE = CLOTH_TABLE_BY_COLOR["red"]
CLOTH_TABLE_SYMBOLS = frozenset(CLOTH_TABLE_BY_COLOR.values())
THRONE_KING = "Thk"
THRONE_QUEEN = "Thq"
CHAIR_BY_FACING = {"up": "Chu", "right": "Chr", "down": "Chd", "left": "Chl"}
FACING_BY_CHAIR = {v: k for k, v in CHAIR_BY_FACING.items()}
CHAIR_SYMBOLS = frozenset(CHAIR_BY_FACING.values())
TABLE_SYMBOLS = frozenset({TABLE} | CLOTH_TABLE_SYMBOLS)
THRONE_SYMBOLS = frozenset((THRONE_KING, THRONE_QUEEN))
FURNITURE_SYMBOLS = frozenset(TABLE_SYMBOLS | CHAIR_SYMBOLS | THRONE_SYMBOLS)
# Every one of these is solid (WorldMap.blocking_objects / ObjectRegistry.blocking_objects).
BLOCKING_FURNITURE = FURNITURE_SYMBOLS
from dungeonscraft.world import doors as _doors          # noqa: E402  (double doors join up like tables)
AUTOTILED_OBJECTS = TABLE_SYMBOLS | _doors.ALL_DOORS

# ── Items ────────────────────────────────────────────────────────────────────
ITEM_TABLE = "table"
ITEM_CHAIR = "chair"
ITEM_THRONE_KING = "throne_king"
ITEM_THRONE_QUEEN = "throne_queen"

CARPET_ITEMS = tuple("carpet" if c == "red" else f"carpet_{c}" for c in CARPET_COLORS)
_COLOR_OF_ITEM = dict(zip(CARPET_ITEMS, CARPET_COLORS))
CARPET_FLOORS = ("N", "O")            # a carpet is laid on a wood or a stone floor, nothing else

FURNITURE_ITEMS = (ITEM_TABLE, ITEM_CHAIR, ITEM_THRONE_KING, ITEM_THRONE_QUEEN)
ALL_ITEMS = FURNITURE_ITEMS + CARPET_ITEMS

ITEM_NAMES = {
    ITEM_TABLE: "Table", ITEM_CHAIR: "Chair",
    ITEM_THRONE_KING: "King's Throne", ITEM_THRONE_QUEEN: "Queen's Throne",
    **{it: ("Carpet" if c == "red" else f"{c.title()} Carpet") for it, c in zip(CARPET_ITEMS, CARPET_COLORS)},
}
ITEM_HINTS = {
    ITEM_TABLE: "RMB: Place (tables join up in a row; lay a carpet on one for a tablecloth)",
    ITEM_CHAIR: "RMB: Place (it faces you, like in Minecraft)",
    ITEM_THRONE_KING: "RMB: Place",
    ITEM_THRONE_QUEEN: "RMB: Place",
    **{it: "RMB: Lay on a wood or stone floor (joins up into rugs and runners)" for it in CARPET_ITEMS},
}
for _it in CARPET_ITEMS:
    ITEM_HINTS[_it] = "RMB: Lay on a wood / stone floor, or on a table to make a tablecloth"

# Item -> object symbol, for the items that are one fixed object (the chair depends on facing).
ITEM_SYMBOL = {ITEM_TABLE: TABLE, ITEM_THRONE_KING: THRONE_KING, ITEM_THRONE_QUEEN: THRONE_QUEEN}

# ── Carpet tile characters ───────────────────────────────────────────────────
# One character per (colour, floor).  Greek letters: they cannot clash with any terrain character.
_WOOD_BASE = 0x3B1        # alpha ...  (carpet on wood floor "N")
_STONE_BASE = 0x391       # ALPHA ...  (carpet on stone floor "O")


def carpet_char(color: str, floor: str = "N") -> str:
    i = CARPET_COLORS.index(color)
    return chr((_STONE_BASE if floor == "O" else _WOOD_BASE) + i)


_CHAR_INFO: dict[str, tuple[str, str]] = {}
for _c in CARPET_COLORS:
    for _f in CARPET_FLOORS:
        _CHAR_INFO[carpet_char(_c, _f)] = (_c, _f)
CARPET_CHARS = frozenset(_CHAR_INFO)


def is_carpet(ch: str) -> bool:
    return ch in _CHAR_INFO


def carpet_info(ch: str):
    """(colour, floor char) of a carpet tile character, or None."""
    return _CHAR_INFO.get(ch)


def carpet_item_for_char(ch: str) -> str | None:
    info = _CHAR_INFO.get(ch)
    if info is None:
        return None
    return "carpet" if info[0] == "red" else f"carpet_{info[0]}"


def carpet_color_of_item(item: str) -> str | None:
    return _COLOR_OF_ITEM.get(item)


def is_carpet_item(item: str) -> bool:
    return item in _COLOR_OF_ITEM


def carpet_floor_under(ch: str) -> str:
    """The floor character that is revealed when the carpet is picked up."""
    info = _CHAR_INFO.get(ch)
    return info[1] if info else ch


def can_lay_carpet(ground_char: str, obj_at_tile) -> bool:
    """A carpet is laid on a bare wood / stone FLOOR only: not on another carpet, not on grass,
    and not on a chair, bed or chest standing there (the tile is taken).  A carpet put on a TABLE
    is not a floor carpet at all: it becomes the table's cloth (can_cloth_table)."""
    return ground_char in CARPET_FLOORS and obj_at_tile is None


def can_cloth_table(item: str, obj_at_tile) -> bool:
    """A carpet of any colour laid on a plain table turns it into a cloth table of that colour."""
    return is_carpet_item(item) and obj_at_tile == TABLE


def cloth_symbol_for_item(item: str) -> str:
    return CLOTH_TABLE_BY_COLOR[_COLOR_OF_ITEM[item]]


# ── Chairs: face the player ──────────────────────────────────────────────────
_OPPOSITE = {"up": "down", "down": "up", "left": "right", "right": "left"}


def chair_facing_for_look(look: str) -> str:
    """The way a chair faces when the player LOOKS `look` while placing it: toward the player.
    Looking south (down) -> the chair faces north (up), at them, exactly like Minecraft."""
    return _OPPOSITE.get(look, "down")


def chair_symbol_for_look(look: str) -> str:
    return CHAIR_BY_FACING[chair_facing_for_look(look)]


def cardinal_from_delta(dx: float, dy: float, fallback: str = "down") -> str:
    """Nearest of up / down / left / right for a direction vector (screen space, y grows down)."""
    if dx == 0 and dy == 0:
        return fallback
    if abs(dx) > abs(dy):
        return "right" if dx > 0 else "left"
    return "down" if dy > 0 else "up"


# ── Table autotile ───────────────────────────────────────────────────────────

def table_piece(has_west: bool, has_east: bool) -> str:
    """'s' single, 'l' left end, 'm' middle, 'r' right end."""
    if has_west and has_east:
        return "m"
    if has_east:
        return "l"
    if has_west:
        return "r"
    return "s"


def render_symbol(objects, tx: int, ty: int, obj: str) -> str:
    """The symbol to DRAW for `obj` at (tx, ty): a table becomes 'Tbl#l' / 'Tcl#m' ... depending on
    the tables beside it; everything else is unchanged."""
    if obj in TABLE_SYMBOLS:
        w = objects.get((tx - 1, ty)) in TABLE_SYMBOLS
        e = objects.get((tx + 1, ty)) in TABLE_SYMBOLS
        return f"{obj}#{table_piece(w, e)}"
    if obj in _doors.ALL_DOORS:                      # two doors side by side = one double door
        return _doors.piece_symbol(objects, tx, ty, obj)
    return obj


# ── Carpet autotile ──────────────────────────────────────────────────────────

def carpet_piece(rows, x: int, y: int) -> str:
    """Which piece of the carpet art the carpet tile at (x, y) uses.  Neighbours count only when
    they are carpets of the SAME colour.  Returns one of:
      nw n ne w center e sw s se        (rug pieces: neighbours on both axes)
      end_n end_s end_w end_e v h       (runner pieces: neighbours on one axis)
      single                            (nothing around it)"""
    color = carpet_info(rows[y][x])[0]

    def same(nx: int, ny: int) -> bool:
        if not (0 <= ny < len(rows) and 0 <= nx < len(rows[ny])):
            return False
        i = _CHAR_INFO.get(rows[ny][nx])
        return i is not None and i[0] == color
    n, s, w, e = same(x, y - 1), same(x, y + 1), same(x - 1, y), same(x + 1, y)
    horiz, vert = w or e, n or s
    if horiz and vert:
        v = "n" if not n else ("s" if not s else "")
        h = "w" if not w else ("e" if not e else "")
        return (v + h) or "center"
    if horiz:
        return "h" if (w and e) else ("end_w" if e else "end_e")
    if vert:
        return "v" if (n and s) else ("end_n" if s else "end_s")
    return "single"


# ── What breaking gives ──────────────────────────────────────────────────────
KIND_TABLE, KIND_CLOTH_TABLE, KIND_CHAIR = "table", "tablecloth_table", "chair"
KIND_THRONE_KING, KIND_THRONE_QUEEN = "throne_king", "throne_queen"
KIND_CARPET = "carpet"                       # every colour shares one kind (same HP / feedback)

OBJECT_KIND = {TABLE: KIND_TABLE, **{s: KIND_CLOTH_TABLE for s in CLOTH_TABLE_SYMBOLS},
               THRONE_KING: KIND_THRONE_KING, THRONE_QUEEN: KIND_THRONE_QUEEN,
               **{s: KIND_CHAIR for s in CHAIR_SYMBOLS}}

# Hits to break (tool-multiplied: an axe is fastest, see breakables.MINING_TOOL_CATEGORY).
# A cloth table is hit in two layers: ONE hit (by hand, like any carpet) takes the cloth off and leaves a plain
# table, which then takes the table's own 4 hits (GamePanel._strip_table_cloth).
FURNITURE_HP = {KIND_TABLE: 4, KIND_CLOTH_TABLE: 1, KIND_CHAIR: 3,
                KIND_THRONE_KING: 8, KIND_THRONE_QUEEN: 8, KIND_CARPET: 1}
FURNITURE_DROPS = {KIND_TABLE: (ITEM_TABLE, 1), KIND_CLOTH_TABLE: (ITEM_TABLE, 1),
                   KIND_CHAIR: (ITEM_CHAIR, 1), KIND_THRONE_KING: (ITEM_THRONE_KING, 1),
                   KIND_THRONE_QUEEN: (ITEM_THRONE_QUEEN, 1)}


def extra_drops(symbol: str):
    """A cloth table gives its CARPET (of its colour) back on top of the table: (item, count) or None."""
    color = COLOR_BY_CLOTH_TABLE.get(symbol)
    if color is None:
        return None
    return ("carpet" if color == "red" else f"carpet_{color}", 1)


def break_kind(symbol: str) -> str | None:
    """Breakable kind of a furniture OBJECT symbol or a carpet TILE character, else None."""
    if symbol in OBJECT_KIND:
        return OBJECT_KIND[symbol]
    if symbol in _CHAR_INFO:
        return KIND_CARPET
    return None


# ── Recipes (registered in gameplay/crafting.py) ─────────────────────────────
# (output, count, rows)  -- None = empty cell.  Colouring a carpet: carpet + a flower / coal /
# mushroom / cane next to it (this game has no dyes).
DYE_FOR_COLOR = {"black": "coal", "blue": "flower_cornflower", "brown": "mushroom_brown",
                 "cream": "flower_dandelion", "green": "sugar_cane"}


def recipes():
    out = [
        (ITEM_TABLE, 1, [["wood_plank", "wood_plank", "wood_plank"],
                         ["stick", None, "stick"],
                         ["stick", None, "stick"]]),
        (ITEM_CHAIR, 2, [["stick", None],
                         ["wood_plank", "wood_plank"],
                         ["stick", "stick"]]),
        ("carpet", 3, [["wool", "wool"]]),
        (ITEM_THRONE_KING, 1, [[None, "gold_ingot", None],
                               ["gold_ingot", "carpet", "gold_ingot"],
                               ["wood_plank", "wood_plank", "wood_plank"]]),
        (ITEM_THRONE_QUEEN, 1, [[None, "gold_ingot", None],
                                ["gold_ingot", "carpet_purple", "gold_ingot"],
                                ["wood_plank", "wood_plank", "wood_plank"]]),
    ]
    for color, dye in DYE_FOR_COLOR.items():
        out.append((f"carpet_{color}", 1, [["carpet", dye]]))
    out.append(("carpet_purple", 1, [["carpet", "flower_cornflower"],
                                     ["flower_poppy", None]]))
    return out


# ═════════════════════════════════════════════════════════════════════════════
# Art (pygame is imported lazily so everything above stays headless-testable)
# ═════════════════════════════════════════════════════════════════════════════

def props_dir(project_dir) -> Path:
    return Path(project_dir) / "assets" / "tiles" / "props"


def _load(path: Path):
    import pygame
    return pygame.image.load(str(path)).convert_alpha()


def _scaled(surf, px: int):
    import pygame
    if surf.get_size() == (px, px):
        return surf
    return pygame.transform.scale(surf, (px, px))


def _chair_sheet_cell(sheet, col: int, row: int):
    import pygame
    cell = pygame.Surface((16, 16), pygame.SRCALPHA)
    cell.blit(sheet, (0, 0), pygame.Rect(col * 16, row * 16, 16, 16))
    return cell


# chairs.png is a 3 x 2 grid.  (2, 0) is the round stool: NOT used.
_CHAIR_CELL = {"right": (0, 0),     # backrest on the left  -> looks right
               "left": (1, 0),      # backrest on the right -> looks left
               "down": (0, 1),      # backrest behind the seat, seen from the front -> looks at the camera
               "up": (1, 1)}        # seen from behind -> looks away


def build_object_images(project_dir, tile_px: int) -> dict:
    """symbol -> Surface for every furniture object (tables with their 4 autotile pieces)."""
    d = props_dir(project_dir)
    imgs: dict = {}
    try:
        word = {"l": "left", "m": "mid", "r": "right", "s": "single"}
        for piece, w in word.items():
            imgs[f"{TABLE}#{piece}"] = _scaled(_load(d / f"table_{w}.png"), tile_px)
        imgs[TABLE] = imgs[f"{TABLE}#s"]
        red_cloth = {piece: _load(d / "carpets" / f"table_cloth_{w}.png") for piece, w in word.items()}
        for color, sym in CLOTH_TABLE_BY_COLOR.items():
            cmap = {} if color == "red" else carpet_color_map(d / "carpets", color)
            for piece, raw in red_cloth.items():
                imgs[f"{sym}#{piece}"] = _scaled(recolor_cloth(raw, cmap) if cmap else raw, tile_px)
            imgs[sym] = imgs[f"{sym}#s"]
        imgs[THRONE_KING] = _scaled(_load(d / "throne_king.png"), tile_px)
        imgs[THRONE_QUEEN] = _scaled(_load(d / "throne_queen.png"), tile_px)
        sheet = _load(d / "chairs.png")
        for facing, (c, r) in _CHAIR_CELL.items():
            imgs[CHAIR_BY_FACING[facing]] = _scaled(_chair_sheet_cell(sheet, c, r), tile_px)
    except Exception as exc:                      # a missing file must never crash the game
        print(f"[furniture] could not load props art: {exc}")
    return imgs


_CLOTH_MAIN = (184, 58, 70)          # the red cloth's base colour (= the red carpet's main colour)
_CLOTH_HIGHLIGHT = (207, 74, 85)     # the one cloth colour the carpets do not have: a lighter main


def highlight_of(main):
    """The cloth's highlight for a given base colour: the same 'a bit lighter' step as red's."""
    return tuple(min(255, int(c * 1.12 + 8)) for c in main)


def remap_rgb(rgb, cmap: dict):
    """New colour for one cloth pixel under a red->colour map, or None to leave it (the outline)."""
    if rgb in cmap:
        return cmap[rgb]
    if rgb == _CLOTH_HIGHLIGHT and _CLOTH_MAIN in cmap:
        return highlight_of(cmap[_CLOTH_MAIN])
    return None


def carpet_color_map(carpets_dir, color: str) -> dict:
    """{red carpet RGB: that colour's carpet RGB}, read off the carpet art itself by comparing the
    same pixels of the red and the coloured carpet pieces (so black keeps its silver trim, cream its
    red trim ...).  The cloth is painted with exactly the red carpet's palette."""
    votes: dict = {}
    for piece in CarpetArt._AREA:
        a = _load(Path(carpets_dir) / f"carpet_{piece}.png")
        b = _load(Path(carpets_dir) / f"carpet_{color}_{piece}.png")
        for y in range(min(a.get_height(), b.get_height())):
            for x in range(min(a.get_width(), b.get_width())):
                ca, cb = tuple(a.get_at((x, y))), tuple(b.get_at((x, y)))
                if ca[3] and cb[3]:
                    votes.setdefault(ca[:3], {}).setdefault(cb[:3], 0)
                    votes[ca[:3]][cb[:3]] += 1
    return {k: max(v.items(), key=lambda kv: kv[1])[0] for k, v in votes.items()}


def recolor_cloth(surf, cmap: dict):
    """A recoloured copy of a (red) cloth sprite."""
    out = surf.copy()
    for y in range(out.get_height()):
        for x in range(out.get_width()):
            c = tuple(out.get_at((x, y)))
            if c[3]:
                new = remap_rgb(c[:3], cmap)
                if new is not None:
                    out.set_at((x, y), (*new, c[3]))
    return out


def item_icon(project_dir, name: str):
    """16x16 inventory / drop icon of a furniture or carpet ITEM (None if it is not one)."""
    d = props_dir(project_dir)
    try:
        if name == ITEM_TABLE:
            return _load(d / "table_single.png")
        if name == ITEM_THRONE_KING:
            return _load(d / "throne_king.png")
        if name == ITEM_THRONE_QUEEN:
            return _load(d / "throne_queen.png")
        if name == ITEM_CHAIR:
            return _chair_sheet_cell(_load(d / "chairs.png"), *_CHAIR_CELL["down"])
        if is_carpet_item(name):
            color = carpet_color_of_item(name)
            return _load(d / "carpets" / (f"carpet_{'' if color == 'red' else color + '_'}center.png"))
    except Exception as exc:
        print(f"[furniture] icon for {name}: {exc}")
    return None


class CarpetArt:
    """Draws carpet tiles: the floor under the carpet + the right piece of the carpet art."""

    _AREA = ("nw", "n", "ne", "w", "center", "e", "sw", "s", "se")

    def __init__(self, project_dir, tile_px: int, floor_surfaces: dict):
        self.dir = props_dir(project_dir) / "carpets"
        self.px = tile_px
        self.floors = floor_surfaces            # {"N": Surface, "O": Surface} at tile_px
        self._raw: dict = {}
        self._cache: dict = {}

    def _piece_raw(self, color: str, piece: str):
        key = (color, piece)
        if key in self._raw:
            return self._raw[key]
        import pygame
        tag = "" if color == "red" else color + "_"
        try:
            if piece in self._AREA:
                surf = _load(self.dir / f"carpet_{tag}{piece}.png")
            elif piece == "single":
                surf = _load(self.dir / f"runner_{tag}h.png").copy()
                surf.blit(_load(self.dir / f"runner_{tag}end_w.png"), (0, 0), pygame.Rect(0, 0, 2, 16))
                surf.blit(_load(self.dir / f"runner_{tag}end_e.png"), (14, 0), pygame.Rect(14, 0, 2, 16))
            else:                                # end_n end_s end_w end_e h v
                surf = _load(self.dir / f"runner_{tag}{piece}.png")
        except Exception:
            surf = None
        self._raw[key] = surf
        return surf

    def tile(self, ch: str, piece: str):
        """The finished tile surface for carpet character `ch` drawn as `piece`."""
        key = (ch, piece)
        got = self._cache.get(key)
        if got is not None:
            return got
        color, floor = _CHAR_INFO[ch]
        import pygame
        base = self.floors.get(floor)
        surf = base.copy() if base is not None else pygame.Surface((self.px, self.px))
        raw = self._piece_raw(color, piece)
        if raw is not None:
            surf.blit(_scaled(raw, self.px), (0, 0))
        self._cache[key] = surf
        return surf