"""
skull_gate.py -- the Cursed-Skull gate ("end portal").

Layout (5x5, seen from above) -- 12 frames, a 3x3 core, 4 plain corners:

        . F F F .
        F C C C F
        F C C C F
        F C C C F
        . F F F .

Every tile is a FLOOR tile (you can walk over all of them) and none can be dug or mined.  A frame
starts empty; right-click it holding a Cursed Skull to seat one, right-click a seated skull with an
empty hand to take it back.  The moment the 12th skull is seated the core opens.
"""
from __future__ import annotations
from dungeonscraft.netherfall.constants import (
    GATE_FRAME_EMPTY, GATE_FRAME_SKULL, GATE_FRAME_LIT, GATE_CORE, GATE_OPEN,
    GATE_CHARS, GATE_FRAME_CHARS,
)

FRAME_OFFSETS = tuple(
    [(dx, -2) for dx in (-1, 0, 1)] + [(dx, 2) for dx in (-1, 0, 1)]
    + [(-2, dy) for dy in (-1, 0, 1)] + [(2, dy) for dy in (-1, 0, 1)])
CORE_OFFSETS = tuple((dx, dy) for dy in (-1, 0, 1) for dx in (-1, 0, 1))
FRAME_COUNT = len(FRAME_OFFSETS)            # 12


def stamp_gate(grid, cx: int, cy: int, filled=()):
    """Write a gate centred on (cx, cy) into a mutable grid (list of lists OR list of lists-of-chars).
    `filled` = iterable of frame offsets that already hold a skull."""
    filled = set(filled)
    for dx, dy in FRAME_OFFSETS:
        grid[cy + dy][cx + dx] = GATE_FRAME_SKULL if (dx, dy) in filled else GATE_FRAME_EMPTY
    for dx, dy in CORE_OFFSETS:
        grid[cy + dy][cx + dx] = GATE_CORE


def pre_filled_offsets(rng_float, max_filled: int = 4):
    """Which frames come with a skull already seated.  `rng_float()` -> [0,1).  Never all 12 -- the
    portal must always be missing some skulls."""
    n = int(rng_float() * (max_filled + 1))
    offs = list(FRAME_OFFSETS)
    out = []
    for _ in range(min(n, FRAME_COUNT - 1)):
        out.append(offs.pop(int(rng_float() * len(offs))))
    return out


def find_gate_center(get_char, x: int, y: int):
    """Given any tile of a gate, return its centre (cx, cy), or None.  `get_char(x, y) -> str`."""
    for ox in range(-2, 3):
        for oy in range(-2, 3):
            cx, cy = x + ox, y + oy
            if all(get_char(cx + dx, cy + dy) in (GATE_CORE, GATE_OPEN) for dx, dy in CORE_OFFSETS) and \
               all(get_char(cx + dx, cy + dy) in GATE_FRAME_CHARS for dx, dy in FRAME_OFFSETS):
                return cx, cy
    return None


def count_skulls(get_char, cx: int, cy: int) -> int:
    return sum(1 for dx, dy in FRAME_OFFSETS if get_char(cx + dx, cy + dy) in (GATE_FRAME_SKULL, GATE_FRAME_LIT))


def is_complete(get_char, cx: int, cy: int) -> bool:
    return count_skulls(get_char, cx, cy) == FRAME_COUNT


def is_open(get_char, cx: int, cy: int) -> bool:
    return get_char(cx, cy) == GATE_OPEN


def set_open(set_char, cx: int, cy: int, opened: bool) -> None:
    """Light/unlight the frames and open/close the core.  `set_char(x, y, ch)`."""
    for dx, dy in FRAME_OFFSETS:
        set_char(cx + dx, cy + dy, GATE_FRAME_LIT if opened else GATE_FRAME_SKULL)
    for dx, dy in CORE_OFFSETS:
        set_char(cx + dx, cy + dy, GATE_OPEN if opened else GATE_CORE)


def is_gate_char(ch: str) -> bool:
    return ch in GATE_CHARS
