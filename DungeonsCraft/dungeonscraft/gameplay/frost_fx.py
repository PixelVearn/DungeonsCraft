"""frost_fx.py -- how a creature frozen by the Frost Tome looks: its own sprite turned to ice."""
from __future__ import annotations

import weakref

import pygame

# dark outline -> white frost
ICE = ((20, 40, 74), (36, 74, 122), (63, 134, 196), (111, 176, 220), (168, 207, 224), (244, 255, 255))
_CACHE: "weakref.WeakKeyDictionary[pygame.Surface, pygame.Surface]" = weakref.WeakKeyDictionary()


def iced(img: pygame.Surface, tile_size: int) -> pygame.Surface:
    """A frozen copy of `img`, the same size, painted on the 16px art grid."""
    out = _CACHE.get(img)
    if out is None:
        k = max(1, tile_size // 16)
        art = pygame.transform.scale(img, (img.get_width() // k, img.get_height() // k)).convert_alpha() \
            if pygame.display.get_surface() else \
            pygame.transform.scale(img, (img.get_width() // k, img.get_height() // k))
        out = _CACHE[img] = pygame.transform.scale(_freeze(art), img.get_size())
    return out


def _freeze(art: pygame.Surface) -> pygame.Surface:
    w, h = art.get_size()
    out = art.copy()

    def solid(x, y):
        return 0 <= x < w and 0 <= y < h and art.get_at((x, y)).a > 0

    bottom = 0
    for y in range(h):
        for x in range(w):
            p = art.get_at((x, y))
            if not p.a:
                continue
            bottom = y
            light = (p.r * 3 + p.g * 6 + p.b) // 10
            level = 0 if light < 30 else 1 if light < 70 else 2 if light < 120 else 3 if light < 180 else 4
            if level and (not solid(x, y - 1) or (solid(x, y - 1) and sum(art.get_at((x, y - 1))[:3]) < 90)):
                level = 5                                   # frost settles on every top edge
            elif level and (x + y) % 9 == 0:
                level = min(5, level + 1)                   # thin diagonal glints
            out.set_at((x, y), (*ICE[level], p.a))
    # small shards around the feet, only where the sprite leaves room
    cols = [x for x in range(w) if solid(x, bottom) or solid(x, bottom - 1)]
    if cols:
        for x0, height in ((cols[0] - 1, 4), (cols[0], 2), (cols[-1] + 1, 3), (cols[-1], 2)):
            for i in range(height):
                x, y = x0, bottom - i
                if 0 <= x < w and 0 <= y < h:
                    out.set_at((x, y), (*ICE[5 if i == height - 1 else 3 if i else 2], 255))
    return out
