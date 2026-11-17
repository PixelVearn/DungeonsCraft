"""
combat_fx.py
------------
Drawing for the free-aim combat (see core/combat.py):

* draw_aim_arrow   the arrowhead (with its little dotted trail) that circles the player and
                   points at the mouse cursor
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

_ARROW_READY = (250, 250, 246, 255)         # warm white
_ARROW_READY_SHADE = (190, 190, 196, 255)   # the light grey inner edge of the strokes
_ARROW_BUSY = (255, 120, 104, 255)          # swing on cooldown / out of energy
_ARROW_BUSY_SHADE = (190, 70, 60, 255)
_ARROW_EDGE = (16, 14, 20, 255)             # the thick black outline

_TRAIL_READY = (232, 232, 236)              # the dots that lead from the player to the arrowhead
_TRAIL_BUSY = (255, 150, 130)
# (distance behind the arrowhead's centre in art pixels, alpha): a short spark trail that
# starts right behind the head (never near the player's body) and gets brighter towards it.
_TRAIL_DOTS = ((8.6, 70), (6.8, 130), (5.0, 200))

_BASE_TILE_ART = 16                         # one tile = 16 art pixels
_ARROW_CACHE: dict = {}                     # (angle bucket, ready) -> 1px-per-art-pixel sprite

# Hunger Dungeon's aim marker, drawn pointing RIGHT in art pixels: a HOLLOW chevron (two thick
# strokes meeting at the tip, white on the outer edge and light grey on the inner edge) with a
# small tail chevron behind it.  Each stroke is (start, end, half thickness,
# colour) where colour is 'W' white, 'g' grey or 'two' (white outside, grey inside).
# The shape is scaled to the arrow's length / width and rotated so the tip points along the aim;
# a black drop shadow falls to the lower right (in SCREEN space, whatever the aim angle).
_STROKES = (
    ((-2.0, -3.2), (3.2, 0.0), 0.95, "two"),    # big chevron, upper arm
    ((-2.0, 3.2), (3.2, 0.0), 0.95, "two"),     # big chevron, lower arm
    ((-4.6, -1.6), (-3.2, 0.0), 0.6, "W"),      # tail chevron, upper arm
    ((-4.6, 1.6), (-3.2, 0.0), 0.6, "W"),       # tail chevron, lower arm
)
_HEAD_L, _HEAD_W = 9.5, 8.6                     # overall extent of the strokes above
_HEAD_MID_X = -0.6                              # x of the middle of that extent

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


def _stroke_sample(x: float, y: float):
    """Which part of the arrow (drawn pointing right) covers the point (x, y): 'W' white edge,
    'g' grey inner edge, or None for the empty middle / outside."""
    hit = None
    for (x0, y0), (x1, y1), half, mode in _STROKES:
        dx, dy = x1 - x0, y1 - y0
        ln2 = dx * dx + dy * dy
        t = max(0.0, min(1.0, ((x - x0) * dx + (y - y0) * dy) / ln2))
        px, py = x0 + dx * t, y0 + dy * t
        if (x - px) ** 2 + (y - py) ** 2 > half * half:
            continue
        if mode != "two":
            if mode == "g":
                hit = hit or "g"            # the spine never covers the white strokes
                continue
            return "W"
        # signed side of the stroke's centre line; the chevron's inside is the grey edge
        side = ((x - x0) * dy - (y - y0) * dx) / math.sqrt(ln2)
        if y0 > 0:
            side = -side                    # the lower arm runs the other way
        if side < -0.12:
            return "g"
        hit = "W"
    return hit


def _arrow_sprite(angle: float, ready: bool) -> pygame.Surface:
    """Hunger Dungeon's chunky pixel arrowhead, aimed along `angle`, one surface pixel per art pixel.

    The hollow chevron (see _STROKES) is scaled to the arrow's length / width, centred, rotated
    so its tip points along the aim and rasterised on the game's own pixel grid (16 art pixels per
    tile) by sampling each art-pixel cell, so every angle keeps the same blocky look.  A black
    drop shadow (down and to the right on screen) gives it the thick dark edge.  Rotations are
    bucketed every 3 degrees and cached.
    """
    bucket = int(round(math.degrees(angle) / 3.0)) % 120
    key = (bucket, bool(ready))
    cached = _ARROW_CACHE.get(key)
    if cached is not None:
        return cached

    a = math.radians(bucket * 3.0)
    length = max(7, int(round(AIM_ARROW_LENGTH_TILES * _BASE_TILE_ART)))
    width = max(7, int(round(AIM_ARROW_WIDTH_TILES * _BASE_TILE_ART)))
    sx = _HEAD_L / length                   # design units per art pixel, along / across
    sy = _HEAD_W / width
    ca, sa = math.cos(a), math.sin(a)

    radius = int(math.ceil(max(length, width) * 0.75)) + 2
    size = radius * 2 + 1
    fill = _ARROW_READY if ready else _ARROW_BUSY
    shade = _ARROW_READY_SHADE if ready else _ARROW_BUSY_SHADE
    ss = 4                                  # supersamples per art pixel (edge coverage)

    cell = [[None] * size for _ in range(size)]
    for j in range(size):
        for i in range(size):
            white = grey = 0
            for sub_y in range(ss):
                for sub_x in range(ss):
                    px = (i - radius) + (sub_x + 0.5) / ss - 0.5
                    py = (j - radius) + (sub_y + 0.5) / ss - 0.5
                    # Undo the rotation, then step into the chevron's own design units.
                    ux = (px * ca + py * sa) * sx + _HEAD_MID_X
                    uy = (-px * sa + py * ca) * sy
                    part = _stroke_sample(ux, uy)
                    if part == "W":
                        white += 1
                    elif part == "g":
                        grey += 1
            if (white + grey) * 5 >= ss * ss * 2:           # >= 40 % covered
                cell[j][i] = "g" if grey > white else "W"

    surf = pygame.Surface((size, size), pygame.SRCALPHA)
    for y in range(size):
        for x in range(size):
            c = cell[y][x]
            if c is not None:
                surf.set_at((x, y), shade if c == "g" else fill)
                continue
            # black drop shadow: any lit pixel to the left / above / up-left casts onto this one
            shadow = ((x > 0 and cell[y][x - 1] is not None)
                      or (y > 0 and cell[y - 1][x] is not None)
                      or (x > 0 and y > 0 and cell[y - 1][x - 1] is not None))
            if shadow:
                surf.set_at((x, y), _ARROW_EDGE)

    _ARROW_CACHE[key] = surf
    return surf


def draw_aim_arrow(screen: pygame.Surface, center, angle: float, tile_size: int,
                   ready: bool = True, kick: float = 0.0) -> None:
    """The aim arrow: a little arrowhead that orbits `center` (the player's torso, on screen)
    and points along `angle`, with three fading dots between the player and the head.

    `ready` False tints it red (swing on cooldown / no energy); `kick` (0..1) pushes it a little
    outward, used for the instant of a swing.
    """
    art = max(1, int(round(tile_size / _BASE_TILE_ART)))     # screen pixels per art pixel
    base = _arrow_sprite(angle, ready)
    img = pygame.transform.scale(base, (base.get_width() * art,
                                        base.get_height() * art))

    u = unit(angle)
    orbit = (AIM_ARROW_ORBIT_TILES + 0.12 * kick) * float(tile_size)

    # The dotted trail, drawn first so the head sits on top of it.
    trail = _TRAIL_READY if ready else _TRAIL_BUSY
    for back, alpha in _TRAIL_DOTS:
        d = orbit - back * art
        if d <= 0.0:
            continue
        dot = pygame.Surface((art, art), pygame.SRCALPHA)
        dot.fill((*trail, alpha))
        dx = int(round((center[0] + u.x * d - art / 2.0) / art)) * art
        dy = int(round((center[1] + u.y * d - art / 2.0) / art)) * art
        screen.blit(dot, (dx, dy))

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