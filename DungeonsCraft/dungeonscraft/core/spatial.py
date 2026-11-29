"""
spatial.py
----------
Tiny pygame-free helper for "what is inside this window of tiles?" on the sparse tile dicts the
world keeps (world.objects, world.wall_torches).

Those dicts hold EVERYTHING in the loaded map (a city or a castle: thousands of walls, fences,
doors, tables, torches...) but the screen only ever shows a few hundred tiles.  Looping over the
whole dict every frame just to find what is on screen made big towns slow.  window_items() picks
whichever is cheaper, so the cost follows the size of the SCREEN, not of the loaded world.
"""
from __future__ import annotations

_MISSING = object()


def window_items(d: dict, x0: int, x1: int, y0: int, y1: int) -> list:
    """[((tx, ty), value), ...] for every entry of the tile dict `d` inside the INCLUSIVE window
    x0..x1 / y0..y1.  Same entries a full scan of `d` would find; the order is unspecified (sort if
    you need one).

    A dict with fewer entries than the window has tiles is scanned directly (a small room);
    a bigger one is probed tile by tile (a city / castle)."""
    if x1 < x0 or y1 < y0 or not d:
        return []
    area = (x1 - x0 + 1) * (y1 - y0 + 1)
    if len(d) <= area:
        return [(k, v) for k, v in d.items() if x0 <= k[0] <= x1 and y0 <= k[1] <= y1]
    get = d.get
    out = []
    for ty in range(y0, y1 + 1):
        for tx in range(x0, x1 + 1):
            v = get((tx, ty), _MISSING)
            if v is not _MISSING:
                out.append(((tx, ty), v))
    return out
