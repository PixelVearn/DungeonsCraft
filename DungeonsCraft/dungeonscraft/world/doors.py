"""
doors.py
--------
Hand-operated doors: every CLOSED door symbol and its OPEN twin, in one place.

    "|"   wooden door, closed (solid)        "D"    wooden door, open (walkable)
    "Cd"  castle door, closed (solid)        "Cdo"  castle door, open (walkable)
    "Fd"  fortress door, closed (solid)      "Fdo"  fortress door, open (Nether sheet art)
    "Nd"  crimson door, closed (solid)       "Ndo"  crimson door, open  (Nether sheet art)

They behave identically (right-click / E toggles them, villagers open them on their way and shut
them behind, monsters never open them, arrows stop at a closed one); only the art differs.  The
castle door (Tiles1 c10,r13 closed / c11,r13 open) is NOT craftable and not breakable (its Nether
fortress and crimson versions are both): it is only
placed by the city generator, on noble mansions, the keep and the castle barracks.

The iron-bars dungeon door ("Id"/"Io") is NOT here: it answers to levers only.
"""
from __future__ import annotations

WOOD_DOOR, WOOD_DOOR_OPEN = "|", "D"
CASTLE_DOOR, CASTLE_DOOR_OPEN = "Cd", "Cdo"
FORTRESS_DOOR, FORTRESS_DOOR_OPEN = "Fd", "Fdo"      # Nether fortress version of the castle door
CRIMSON_DOOR, CRIMSON_DOOR_OPEN = "Nd", "Ndo"        # Nether version of the wooden door

OPEN_OF = {WOOD_DOOR: WOOD_DOOR_OPEN, CASTLE_DOOR: CASTLE_DOOR_OPEN,
           FORTRESS_DOOR: FORTRESS_DOOR_OPEN, CRIMSON_DOOR: CRIMSON_DOOR_OPEN}                                # closed -> its open twin
CLOSED_OF = {v: k for k, v in OPEN_OF.items()}                               # open -> its closed twin

CLOSED_DOORS = frozenset(OPEN_OF)
OPEN_DOORS = frozenset(CLOSED_OF)
ALL_DOORS = CLOSED_DOORS | OPEN_DOORS


# ── Double doors ────────────────────────────────────────────────────────────────────────────────
# Two doors of the same kind and state side by side (the keep's gate, a pair the player builds)
# are drawn as ONE double door and work as one: opening, closing, a villager passing.  Along a
# row of such doors they pair from the left (0+1, 2+3, ...), so an odd one out stays single.
# Art: the single-door sprite is re-cut at load time (double_door_images), nothing new to draw.

def pair_tiles(objects, tile) -> tuple:
    """The tiles of the double door `tile` belongs to: (tile, partner) in x order, or just (tile,)."""
    sym = objects.get(tile)
    if sym not in ALL_DOORS:
        return (tile,)
    x, y = tile
    start = x
    while objects.get((start - 1, y)) == sym:
        start -= 1
    if (x - start) % 2 == 0:
        return (tile, (x + 1, y)) if objects.get((x + 1, y)) == sym else (tile,)
    return ((x - 1, y), tile)


def piece_symbol(objects, tx: int, ty: int, sym: str) -> str:
    """The symbol to DRAW for door `sym` at (tx, ty): 'Cd#l' / 'Cd#r' for the left / right leaf of
    a double door, the plain symbol for a single door."""
    pair = pair_tiles(objects, (tx, ty))
    if len(pair) == 1:
        return sym
    return f"{sym}#{'l' if pair[0] == (tx, ty) else 'r'}"


# Each pair is built SYMMETRIC from the single-door cell so it can never look patched together:
#   right leaf = the single-door art, with its inner (seam-side) corner made straight;
#   left leaf  = the mirror image of the right leaf.
# door symbol -> sheet cell, and whether it is an open door (only the frame / swung leaves show)
_DOUBLE = {
    CASTLE_DOOR:      dict(cell=(10, 13), open=False, arch=True),
    WOOD_DOOR:        dict(cell=(11, 10), open=False, arch=False),
    CASTLE_DOOR_OPEN: dict(cell=(11, 13), open=True,  arch=True),
    WOOD_DOOR_OPEN:   dict(cell=(12, 10), open=True,  arch=False),
    FORTRESS_DOOR:      dict(cell=(11, 15), open=False, arch=True, nether=True),
    FORTRESS_DOOR_OPEN: dict(cell=(12, 15), open=True,  arch=True, nether=True),
    CRIMSON_DOOR:       dict(cell=(13, 15), open=False, arch=False, nether=True),
    CRIMSON_DOOR_OPEN:  dict(cell=(14, 15), open=True,  arch=False, nether=True),
}


def double_door_images(cell_fn, tile_px: int, nether_cell_fn=None) -> dict:
    """{'Cd#l': Surface, 'Cd#r': ..., 'Cdo#l': ..., '|#l': ..., ...} built from the 16x16 single-door
    cells.  cell_fn(col, row) -> a fresh 16x16 Surface.
    Closed: two mirrored leaves meeting in a clean seam (handles / emblems sit symmetrically).
    Open: only the outer frame posts / swung leaves remain, the doorway between them is clear."""
    import pygame
    out = {}

    def finish(surf):
        return surf if tile_px == 16 else pygame.transform.scale(surf, (tile_px, tile_px))

    def mirror(surf):
        return pygame.transform.flip(surf, True, False)

    def copy_block(dst, src, dx, sx, w, rows):
        for i in range(w):
            for y in rows:
                dst.set_at((dx + i, y), src.get_at((sx + i, y)))

    def clear_cols(img, xs):
        for x in xs:
            for y in range(16):
                img.set_at((x, y), (0, 0, 0, 0))

    for sym, spec in _DOUBLE.items():
        s = (nether_cell_fn if spec.get("nether") else cell_fn)(*spec["cell"])
        right = pygame.Surface((16, 16), pygame.SRCALPHA)
        right.blit(s, (0, 0))
        if not spec["open"]:
            if spec["arch"]:
                # the arched top has rounded corners: straighten the inner one so the lintel runs
                # unbroken across both leaves (the outer corners keep their curve)
                copy_block(right, s, 0, 6, 4, range(3))
        elif spec["arch"]:
            # open castle gate: keep only the outer post, clear the seam-side post and carry the
            # 1px lintel straight over the doorway
            clear_cols(right, range(0, 4))
            copy_block(right, s, 0, 8, 4, range(1))
        else:
            # open wooden door: only the swung leaf at the outer edge remains
            clear_cols(right, range(0, 12))
        out[f"{sym}#l"], out[f"{sym}#r"] = finish(mirror(right)), finish(right)
    return out