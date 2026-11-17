"""
combat_fx.py
------------
Drawing for the free-aim combat (see core/combat.py):

* draw_aim_arrow   the arrow that circles the player and points at the mouse cursor
* draw_swing_arc   the crescent a swing leaves behind, in whatever direction it was aimed
* draw_telegraph   the red wedge a monster shows on the ground while it winds up a swing

All of them take SCREEN coordinates (world position minus the camera offset). The aim arrow is
built on the game's art-pixel grid so it stays crisp and blocky at every display scale; the
swing arc and telegraph are plain polygons on a small per-shape alpha surface.
"""
from __future__ import annotations

import math

import pygame

from dungeonscraft.core.combat import (
    AIM_ARROW_LENGTH_TILES, AIM_ARROW_ORBIT_TILES, AIM_ARROW_WIDTH_TILES,
    sector_polygon, unit,
)

_ARROW_READY = (250, 250, 246, 255)         # warm white, like Hunger Dungeon's cursor
_ARROW_READY_SHADE = (204, 204, 198, 255)   # its grey shaded side
_ARROW_BUSY = (255, 120, 104, 255)          # swing on cooldown / out of energy
_ARROW_BUSY_SHADE = (198, 74, 62, 255)
_ARROW_EDGE = (16, 14, 20, 255)             # the pointer's thick black outline

_BASE_TILE_ART = 16                         # one tile = 16 art pixels
_ARROW_CACHE: dict = {}                     # (angle bucket, ready) -> 1px-per-art-pixel sprite

# Hunger Dungeon's cursor: a chunky classic pointer (sharp tip, notched back, white body with
# a grey shaded side and a thick black outline). The aim arrow reuses that silhouette, rotated
# so its tip points along the aim; the cursor's little leg is left off so the tip always reads
# as the front while it spins around the player.
_POINTER = ((0.0, 0.0), (0.0, 16.5), (4.5, 12.5), (12.0, 11.5))
_POINTER_W, _POINTER_H = 12.0, 19.0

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


def _point_in_poly(x: float, y: float, pts) -> bool:
    """Ray-cast test used to rasterise the arrow on the art-pixel grid."""
    inside = False
    n = len(pts)
    j = n - 1
    for i in range(n):
        xi, yi = pts[i]
        xj, yj = pts[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _arrow_sprite(angle: float, ready: bool) -> pygame.Surface:
    """Hunger Dungeon's chunky pixel pointer, aimed along `angle`, one surface pixel per art pixel.

    The classic mouse-pointer outline is scaled to the arrow's length / width, centred on its
    centroid and rotated so its tip points along the aim. It is rasterised on the game's own
    pixel grid (16 art pixels per tile) by sampling each art-pixel cell against the rotated
    polygon, so every angle keeps the same chunky silhouette and thick outline. Rotations are
    bucketed every 3 degrees and cached.
    """
    bucket = int(round(math.degrees(angle) / 3.0)) % 120
    key = (bucket, bool(ready))
    cached = _ARROW_CACHE.get(key)
    if cached is not None:
        return cached

    a = math.radians(bucket * 3.0)

    length = max(9, int(round(AIM_ARROW_LENGTH_TILES * _BASE_TILE_ART)))
    width = max(7, int(round(AIM_ARROW_WIDTH_TILES * _BASE_TILE_ART)))
    sx = width / _POINTER_W                 # across the pointer
    sy = length / _POINTER_H                # along the pointer

    # Scale, centre on the centroid (so it spins in place), then rotate the tip onto the aim.
    scaled = [(x * sx, y * sy) for x, y in _POINTER]
    cx = sum(p[0] for p in scaled) / len(scaled)
    cy = sum(p[1] for p in scaled) / len(scaled)
    delta = a - math.atan2(-cy, -cx)        # the tip's angle in unrotated pointer space
    ca, sa = math.cos(delta), math.sin(delta)
    pts = []
    for x, y in scaled:
        x, y = x - cx, y - cy
        pts.append((x * ca - y * sa, x * sa + y * ca))

    radius = int(math.ceil(max(math.hypot(x, y) for x, y in pts))) + 1
    size = radius * 2 + 1
    fill = _ARROW_READY if ready else _ARROW_BUSY
    shade = _ARROW_READY_SHADE if ready else _ARROW_BUSY_SHADE
    ss = 3                                  # supersamples per art pixel (edge coverage)

    body = [[False] * size for _ in range(size)]
    shaded = [[False] * size for _ in range(size)]
    for j in range(size):
        for i in range(size):
            hits = 0
            dark = 0
            for sub_y in range(ss):
                for sub_x in range(ss):
                    px = (i - radius) + (sub_x + 0.5) / ss - 0.5
                    py = (j - radius) + (sub_y + 0.5) / ss - 0.5
                    # Undo the rotation to test against the unrotated pointer.
                    ux = px * ca + py * sa
                    uy = -px * sa + py * ca
                    if _point_in_poly(ux + cx, uy + cy, scaled):
                        hits += 1
                        if ux + cx > width * 0.52:
                            dark += 1
            body[j][i] = hits * 2 >= ss * ss
            shaded[j][i] = body[j][i] and dark * 2 >= hits

    surf = pygame.Surface((size, size), pygame.SRCALPHA)
    for y in range(size):
        for x in range(size):
            if body[y][x]:
                surf.set_at((x, y), shade if shaded[y][x] else fill)
                continue
            # 1 art-pixel outline (8-neighbour dilation), so it never has gaps
            edge = any(
                0 <= x + dx < size and 0 <= y + dy < size and body[y + dy][x + dx]
                for dx in (-1, 0, 1) for dy in (-1, 0, 1)
            )
            if edge:
                surf.set_at((x, y), _ARROW_EDGE)

    _ARROW_CACHE[key] = surf
    return surf


def draw_aim_arrow(screen: pygame.Surface, center, angle: float, tile_size: int,
                   ready: bool = True, kick: float = 0.0) -> None:
    """The aim arrow: orbits `center` (the player's torso, on screen) and points along `angle`.

    `ready` False tints it red (swing on cooldown / no energy); `kick` (0..1) pushes it a little
    outward, used for the instant of a swing.
    """
    art = max(1, int(round(tile_size / _BASE_TILE_ART)))     # screen pixels per art pixel
    base = _arrow_sprite(angle, ready)
    img = pygame.transform.scale(base, (base.get_width() * art,
                                        base.get_height() * art))

    u = unit(angle)
    orbit = (AIM_ARROW_ORBIT_TILES + 0.12 * kick) * float(tile_size)
    cx = center[0] + u.x * orbit
    cy = center[1] + u.y * orbit
    # Snap to the art-pixel grid so every pixel of the arrow stays a clean square.
    left = int(round((cx - img.get_width() / 2.0) / art)) * art
    top = int(round((cy - img.get_height() / 2.0) / art)) * art
    screen.blit(img, (left, top))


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
