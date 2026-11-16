"""
combat_fx.py
------------
Drawing for the free-aim combat (see core/combat.py):

* draw_aim_arrow   the arrow that circles the player and points at the mouse cursor
* draw_swing_arc   the crescent a swing leaves behind, in whatever direction it was aimed
* draw_telegraph   the red wedge a monster shows on the ground while it winds up a swing

All of them take SCREEN coordinates (world position minus the camera offset) and draw with
plain polygons on a small per-shape alpha surface, so they work at every display scale.
"""
from __future__ import annotations

import math

import pygame

from dungeonscraft.core.combat import (
    AIM_ARROW_LENGTH_TILES, AIM_ARROW_ORBIT_TILES, AIM_ARROW_WIDTH_TILES,
    sector_polygon, unit,
)

_ARROW_READY = (255, 255, 255, 235)
_ARROW_BUSY = (255, 120, 110, 220)          # swing on cooldown / out of energy
_ARROW_EDGE = (24, 20, 34, 235)

PLAYER_SWING_COLOR = (255, 255, 255)
ENEMY_SWING_COLOR = (255, 130, 90)
TELEGRAPH_COLOR = (255, 64, 56)


def _blit_poly(screen: pygame.Surface, pts, fill=None, outline=None, width: int = 1) -> None:
    """Draw a polygon with per-pixel alpha (pygame.draw ignores alpha on the display surface)."""
    if len(pts) < 3:
        return
    pad = width + 1
    x0 = int(math.floor(min(p[0] for p in pts))) - pad
    y0 = int(math.floor(min(p[1] for p in pts))) - pad
    x1 = int(math.ceil(max(p[0] for p in pts))) + pad
    y1 = int(math.ceil(max(p[1] for p in pts))) + pad
    w, h = x1 - x0, y1 - y0
    if w <= 0 or h <= 0 or w > 4096 or h > 4096:
        return
    if x1 < 0 or y1 < 0 or x0 > screen.get_width() or y0 > screen.get_height():
        return                                  # entirely off screen
    surf = pygame.Surface((w, h), pygame.SRCALPHA)
    local = [(p[0] - x0, p[1] - y0) for p in pts]
    if fill is not None:
        pygame.draw.polygon(surf, fill, local)
    if outline is not None:
        pygame.draw.polygon(surf, outline, local, width)
    screen.blit(surf, (x0, y0))


def aim_arrow_points(center, angle: float, tile_size: int, kick: float = 0.0) -> list:
    """The four corners (tip, right wing, notch, left wing) of the aim arrow."""
    u = unit(angle)
    p = pygame.Vector2(-u.y, u.x)
    ts = float(tile_size)
    orbit = (AIM_ARROW_ORBIT_TILES + 0.12 * kick) * ts
    length = AIM_ARROW_LENGTH_TILES * ts
    width = AIM_ARROW_WIDTH_TILES * ts
    c = pygame.Vector2(center)
    tip = c + u * (orbit + length / 2)
    back = c + u * (orbit - length / 2)
    notch = c + u * (orbit - length / 2 + length * 0.38)
    return [tip, back - p * (width / 2), notch, back + p * (width / 2)]


def draw_aim_arrow(screen: pygame.Surface, center, angle: float, tile_size: int,
                   ready: bool = True, kick: float = 0.0) -> None:
    """The aim arrow: orbits `center` (the player's torso, on screen) and points along `angle`.

    `ready` False tints it red (swing on cooldown / no energy); `kick` (0..1) pushes it a little
    outward, used for the instant of a swing.
    """
    pts = aim_arrow_points(center, angle, tile_size, kick)
    # the dark edge is the same shape drawn a little bigger underneath, so it never eats the fill
    mid = pygame.Vector2(sum(p.x for p in pts) / 4, sum(p.y for p in pts) / 4)
    grow = 1.0 + 1.8 / max(6.0, AIM_ARROW_LENGTH_TILES * tile_size)
    _blit_poly(screen, [mid + (p - mid) * grow for p in pts], fill=_ARROW_EDGE)
    _blit_poly(screen, pts, fill=_ARROW_READY if ready else _ARROW_BUSY)


def draw_swing_arc(screen: pygame.Surface, origin, angle: float, radius: float, arc: float,
                   progress: float, color=PLAYER_SWING_COLOR) -> None:
    """A crescent sweeping across the swing's sector. `progress` runs 0 -> 1 over the swing; the
    bright head sweeps from one edge of the arc to the other and the crescent fades as it goes."""
    progress = max(0.0, min(1.0, progress))
    half = arc / 2.0
    eased = 1.0 - (1.0 - progress) ** 2
    start = angle - half
    head = start + arc * eased
    tail = max(start, head - arc * 0.6)
    span = head - tail
    if span <= 1e-3 or radius <= 1:
        return
    n = max(3, int(span / (math.pi / 20)) + 1)
    ox, oy = float(origin[0]), float(origin[1])
    outer, inner = [], []
    for i in range(n + 1):
        a = tail + span * i / n
        outer.append((ox + math.cos(a) * radius, oy + math.sin(a) * radius))
        inner.append((ox + math.cos(a) * radius * 0.6, oy + math.sin(a) * radius * 0.6))
    alpha = int(60 + 170 * (1.0 - progress) ** 0.8)
    _blit_poly(screen, outer + inner[::-1], fill=(*color, alpha))


def draw_telegraph(screen: pygame.Surface, origin, angle: float, radius: float, arc: float,
                   charge: float) -> None:
    """The wedge a monster is about to strike: it fills in (`charge` 0 -> 1) as the wind-up runs."""
    charge = max(0.0, min(1.0, charge))
    pts = sector_polygon(origin, angle, radius, arc, steps=max(6, int(math.degrees(arc) / 8)))
    _blit_poly(screen, pts,
               fill=(*TELEGRAPH_COLOR, int(44 + 90 * charge)),
               outline=(*TELEGRAPH_COLOR, int(70 + 130 * charge)), width=1)
