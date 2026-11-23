"""
projectile.py
-------------
Things that fly in a straight line over the top-down world: ARROWS (from the bow) and thrown EGGS.
A projectile only moves itself and reports what it ran into; GamePanel decides what that means
(damage, drops, sounds), so the rules stay in one place next to the melee code.
"""
from __future__ import annotations

import math

import pygame


class Projectile:
    """One flying arrow / egg.

    kind        "arrow" | "egg"
    angle       flight direction in radians (0 = right, +90 deg = down): ANY angle, not 4 directions
    speed_px    pixels / second          range_px   how far it flies before it drops
    """

    HIT_BOX_TILES = 0.14        # side of the little square at the tip that touches creatures

    def __init__(self, kind: str, x: float, y: float, angle: float, speed_px: float,
                 range_px: float, tile_size: int, damage: int = 0, power: float = 1.0):
        self.kind = kind
        self.pos = pygame.Vector2(x, y)
        self.angle = angle
        self.dir = pygame.Vector2(math.cos(angle), math.sin(angle))
        self.speed_px = float(speed_px)
        self.range_px = float(range_px)
        self.tile_size = tile_size
        self.damage = damage
        self.power = power
        self.traveled = 0.0
        self.alive = True
        # Filled in by update() when it stops: "wall" / "hit" / "range", plus what it hit.
        self.end_reason: str | None = None
        self.hit_target = None
        self.end_pos = pygame.Vector2(x, y)
        # A stuck arrow (it hit something solid, or fell at the end of its range) stays in the
        # world, no longer flying, until `stuck_life` seconds have passed or it is picked up.
        self.stuck = False
        self.stuck_t = 0.0
        self.stuck_life = 0.0
        self.stuck_embed = 0.0          # px the tip sits inside the thing it hit
        self.stuck_in_solid = False
        self.hit_rect = None            # the solid block (pygame.Rect) the arrow ran into, if any

    def stick(self, life_s: float, embed_px: float = 0.0, in_solid: bool = False) -> None:
        """Stop flying and stay where we are (see `stuck`). Called by GamePanel after a landing."""
        self.stuck = True
        self.alive = True
        self.stuck_t = 0.0
        self.stuck_life = life_s
        self.stuck_embed = embed_px
        self.stuck_in_solid = in_solid

    # -- geometry --------------------------------------------------------------
    def _tip_rect(self) -> pygame.Rect:
        s = max(2, int(self.tile_size * self.HIT_BOX_TILES))
        r = pygame.Rect(0, 0, s, s)
        r.center = (int(self.pos.x), int(self.pos.y))
        return r

    def shift(self, dx: float, dy: float) -> None:
        """Move by (dx, dy) px. GamePanel calls this when the loaded map window slides one chunk
        (everything -- player, drops, arrows -- moves by the same exact delta), so an arrow keeps
        its place relative to the tiles instead of being lost or drifting."""
        self.pos.x += dx
        self.pos.y += dy
        self.end_pos.x += dx
        self.end_pos.y += dy
        if self.hit_rect is not None:
            self.hit_rect = self.hit_rect.move(dx, dy)

    def rescale(self, ratio: float, new_tile_size: int) -> None:
        self.pos *= ratio
        self.end_pos *= ratio
        self.speed_px *= ratio
        self.stuck_embed *= ratio
        self.range_px *= ratio
        self.traveled *= ratio
        self.tile_size = new_tile_size

    # -- one frame -------------------------------------------------------------
    def update(self, dt: float, colliders_for_rect, targets=()) -> None:
        """Fly for `dt` seconds. Moves in sub-steps of at most a quarter tile, so even a fast
        arrow on a slow frame cannot jump over a wall or a creature."""
        if self.stuck:                      # only ages, then despawns (end_reason "despawn")
            self.stuck_t += dt
            if self.stuck_t >= self.stuck_life:
                self.stuck = False
                self.alive = False
                self.end_reason = "despawn"
            return
        if not self.alive:
            return
        dist = self.speed_px * dt
        step_max = max(1.0, self.tile_size * 0.25)
        n = max(1, int(math.ceil(dist / step_max)))
        step = dist / n
        for _ in range(n):
            remaining = self.range_px - self.traveled
            if remaining <= 0:
                self._stop("range")
                return
            s = min(step, remaining)
            self.pos += self.dir * s
            self.traveled += s
            tip = self._tip_rect()
            hits = colliders_for_rect(tip)
            if hits:
                # remember WHICH block we hit (the one nearest the tip) so the arrow can be shown
                # buried toward its centre rather than at its edge
                self.hit_rect = min(hits, key=lambda r: (r.centerx - self.pos.x) ** 2
                                                        + (r.centery - self.pos.y) ** 2)
                self.pos -= self.dir * min(s, self.tile_size * 0.1)   # sit just outside the wall
                self._stop("wall")
                return
            for t in targets:
                try:
                    if t.is_dying() or t.is_dead():
                        continue
                    if tip.colliderect(t.hurt_rect):
                        self.hit_target = t
                        self._stop("hit")
                        return
                except AttributeError:
                    continue
        if self.range_px - self.traveled <= 0:
            self._stop("range")

    def _stop(self, reason: str) -> None:
        self.alive = False
        self.end_reason = reason
        self.end_pos = pygame.Vector2(self.pos)