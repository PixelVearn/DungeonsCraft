"""
swim.py -- swimming for EVERY living entity (Minecraft-style, flattened to 2D)
---------------------------------------------------------------------------
Player, monsters, elves, villagers, sheep ... anything that is a LivingEntity.
Water ("~" sources and flooded holes, see water.py) is no longer a wall:

  * SWIM        every entity can walk into water.  While its feet are in it the
                entity is slower (SWIM_SPEED_MULT).  Nothing to add per class:
                LivingEntity.move_and_collide / Player.update read swim_mult.
  * CURRENT     FLOWING water carries whatever floats in it downstream, at the
                same direction the ripples drift.  Still water (lakes) does not
                push.  Stronger near the source, weaker at the tip.
  * EXPANSION   while the water is still spreading into a cell (the fill splash,
                water.hold) it shoves harder: the wavefront really does push you.
  * PITS        a DRY hole is still a solid pit.  If a source is scooped or a
                flow drains while somebody floats there, they are lifted out to
                the nearest free spot instead of being stuck inside the pit.
  * LOOK        no new art: the walk frames are reused, the body sinks a little,
                everything under the waterline is hidden, it bobs 1 pixel, and a
                small stair-stepped pixel ring pulses at the waterline (only over the visible liquid, never on the bank or its shore band).
                No ground shadow.

One call per entity per frame:   event = swim.update(entity, world, dt, other_rects)
It returns "enter" / "exit" / None so the caller can play a splash.
Drawing:                         swim.draw_swimmer(screen, img, x, y, entity, cam_x, cam_y)
"""
from __future__ import annotations

import math

import pygame

from dungeonscraft.liquids import water
from dungeonscraft.rendering import shore_autotile

# ── tuning ────────────────────────────────────────────────────────────────
SWIM_SPEED_MULT = 0.55      # walking speed multiplier while swimming
CURRENT_PUSH = 1.6          # tiles / second a full-strength current carries you
SURGE_MULT = 2.4            # extra shove while the water is still spreading into the cell
SWIM_BOB_SPEED = 5.0        # bob cycles use this angular speed (rad / s)
SINK_FRAC = 0.12            # how far the body sinks (fraction of sprite height)
VISIBLE_FRAC = 0.62         # how much of the sprite stays above the waterline
RESCUE_RADIUS = 6           # tiles searched when lifting someone out of a drained pit


# ── physics ───────────────────────────────────────────────────────────────

def update(ent, world, dt: float, extra_rects=()):
    """Water pass for one entity.  Call right after the entity's own update().
    Returns "enter", "exit" or None (the caller plays a splash on enter/exit)."""
    if world is None or not getattr(ent, "can_swim", True):
        return None
    if getattr(ent, "dying", False) or getattr(ent, "_in_bed", False) or getattr(ent, "sleeping", False):
        _leave_water(ent)
        return None

    _rescue_from_pit(ent, world)

    ts = ent.tile_size
    tx, ty = ent.rect.centerx // ts, ent.rect.centery // ts
    lvl = water.flow_level(world, tx, ty)
    was = ent.swimming
    now = lvl > 0

    ent.swim_level = lvl
    if not now:
        _leave_water(ent)
        return "exit" if was else None

    ent.swimming = True
    ent.swim_mult = SWIM_SPEED_MULT
    ent.swim_t += dt
    ent._ring_test = (water.is_water, world)       # the ring is only drawn over water tiles

    # -- current: flowing water pushes, still water does not ----------------
    dx, dy = water.flow_dir(world, tx, ty)
    if dx or dy:
        strength = 0.45 + 0.55 * min(lvl, water.MAX_FLOW) / water.MAX_FLOW
        push = CURRENT_PUSH * ts * strength
        if (tx, ty) in getattr(world, "water_hold", ()):     # the wavefront is arriving
            push *= SURGE_MULT
        ent.sweep_move(pygame.Vector2(dx, dy) * push * dt, world.colliders_for_rect, extra_rects)
    return "enter" if not was else None


def _leave_water(ent) -> None:
    ent.swimming = False
    ent.swim_mult = 1.0
    ent.swim_level = 0
    ent.swim_t = 0.0


def _rescue_from_pit(ent, world) -> None:
    """The water under a swimmer can disappear (bucket scooped, flow drained),
    leaving a solid pit.  Lift the entity to the nearest spot where its whole body fits."""
    ts = ent.tile_size
    tx, ty = ent.rect.centerx // ts, ent.rect.centery // ts
    if not (0 <= tx < world.w and 0 <= ty < world.h):
        return
    if (world.rows[ty][tx] != "H" or world.is_water_tile(tx, ty)
            or world.is_lava_tile(tx, ty)):          # flowing lava is wadeable too (lava.py)
        return                                    # not standing in a dry pit
    here = pygame.Vector2(ent.rect.center)
    best, best_d = None, 1e18
    for r in range(1, RESCUE_RADIUS + 1):
        for oy in range(-r, r + 1):
            for ox in range(-r, r + 1):
                if max(abs(ox), abs(oy)) != r:
                    continue
                nx, ny = tx + ox, ty + oy
                if not (0 <= nx < world.w and 0 <= ny < world.h):
                    continue
                probe = ent.rect.copy()
                probe.center = (nx * ts + ts // 2, ny * ts + ts // 2)
                if world.colliders_for_rect(probe):
                    continue
                d = here.distance_squared_to(probe.center)
                if d < best_d:
                    best, best_d = probe.center, d
        if best is not None:
            break
    if best is not None:
        ent.rect.center = best
        ent.pos.update(float(ent.rect.x), float(ent.rect.y))
        ent.swim_t = 0.0


# ── looks (retro: no new frames, just sink + clip + bob + a pixel-art ring) ──

_WATER_FOAM = (205, 232, 255)     # the ring colour (one flat colour, no transparency)
_RING_CELLS: dict = {}


def _ring_cells(rx: int, ry: int):
    """Outline of an ellipse on a coarse grid (radii in ART PIXELS): the little
    stair-stepped circle of an old 16-bit game."""
    key = (rx, ry)
    cells = _RING_CELLS.get(key)
    if cells is None:
        pts = set()
        n = max(24, 6 * (rx + ry))
        for i in range(n):
            a = 6.283185307 * i / n
            pts.add((round(rx * math.cos(a)), round(ry * math.sin(a))))
        cells = _RING_CELLS[key] = tuple(pts)
    return cells


def _over_liquid(is_liquid, world, wx: int, wy: int, ts: int, u: int) -> bool:
    """Is world pixel (wx, wy) over the VISIBLE liquid?  Not enough to ask "is this tile
    liquid": the shore art (a grassy band shore_autotile._BAND art-pixels wide) is painted
    INSIDE the liquid tile, along every side that touches land -- so that band counts as bank."""
    tx, ty = wx // ts, wy // ts
    if not is_liquid(world, tx, ty):
        return False
    band = shore_autotile._BAND * u
    lx, ly = wx - tx * ts, wy - ty * ts
    return not ((lx < band and not is_liquid(world, tx - 1, ty))
                or (lx >= ts - band and not is_liquid(world, tx + 1, ty))
                or (ly < band and not is_liquid(world, tx, ty - 1))
                or (ly >= ts - band and not is_liquid(world, tx, ty + 1)))


def _body_size(ent, img) -> tuple:
    """Size of the ordinary WALK sprite.  Attack frames are bigger (32x16 sideways,
    16x32 up / down) and the waterline must not move when one plays, so everything
    below is measured from the feet and this size, never from the current frame."""
    bs = getattr(ent, "_base_size", None)                     # Monster / Elf / Villager
    if bs:
        return bs
    try:
        return ent.frames[ent.direction][0].get_size()        # Player / Sheep
    except Exception:
        return img.get_size()


def draw_swimmer(screen: pygame.Surface, img: pygame.Surface, x: int, y: int,
                 ent, cam_x: int, cam_y: int) -> None:
    """Blit `img` (its top-left is the world position x, y) as a swimmer: the body
    sits a little lower, is cut off at the waterline, bobs 1 pixel, and a small
    stair-stepped pixel ring around the waterline pulses between 3 sizes.

    The waterline is fixed to the entity's FEET, so attack frames (wider / taller
    than the walk frames) do not make it jump.  The part of a downward swing that
    reaches below the feet is left visible so the attack still reads."""
    ts = ent.tile_size
    nw, nh = _body_size(ent, img)
    w, h = img.get_size()
    u = max(1, ts // 16)                                      # one "art pixel"
    bob = int(round(math.sin(ent.swim_t * SWIM_BOB_SPEED))) * u
    sink = int(nh * SINK_FRAC) + bob
    feet = ent.rect.bottom - cam_y + sink                     # where the feet are on screen now
    line = feet - int(nh * (1.0 - VISIBLE_FRAC))              # the waterline (screen y)
    sx, sy = x - cam_x, y - cam_y + sink

    old = screen.get_clip()
    screen.set_clip(pygame.Rect(0, -10000, 20000, line + 10000).clip(old))       # body: above the line
    screen.blit(img, (sx, sy))
    if sy + h > feet:                                         # a frame reaching below the feet (down swing)
        screen.set_clip(pygame.Rect(0, feet, 20000, 10000).clip(old))
        screen.blit(img, (sx, sy))
    screen.set_clip(old)

    # pixel ring: small -> medium -> big -> small ... (about 4 steps a second)
    ring = getattr(ent, "swim_ring", None) or _WATER_FOAM        # lava.py gives lava its own colour
    k = int(ent.swim_t * 4) % 3
    rx = max(3, int(nw * 0.36) // u) + k
    ry = max(1, int(nh * 0.09) // u) + (1 if k == 2 else 0)
    cx = ent.rect.centerx - cam_x
    # The ring is a full-width circle around the entity, but an entity counts as swimming
    # when its CENTRE is in the liquid -- so at a shore half the ring used to land on the
    # bank.  Only draw the pieces that are over liquid (water, or lava for a lava swimmer).
    test = getattr(ent, "_ring_test", None)
    for dx, dy in _ring_cells(rx, ry):
        rx_px, ry_px = cx + dx * u, line + dy * u
        if test is not None:
            is_liquid, world = test
            if not _over_liquid(is_liquid, world, rx_px + cam_x, ry_px + cam_y, ts, u):
                continue
        screen.fill(ring, pygame.Rect(rx_px, ry_px, u, u))