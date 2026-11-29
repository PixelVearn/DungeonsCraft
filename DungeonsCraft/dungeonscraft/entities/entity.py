"""
entity.py
---------
Minecraft-style entity hierarchy for 2D top-down DungeonsCraft.

Everything that exists in the world with a position inherits from Entity.
Creatures with HP and collision use LivingEntity; hostile AI mobs extend
Monster (see monster.py); the player extends LivingEntity directly.

Future entity types (NPCs, projectiles, minecarts, etc.) should subclass
Entity or LivingEntity here rather than inventing a parallel system.
"""
from __future__ import annotations

import math

import pygame

from dungeonscraft.core import combat


BASE_TILE_PX = 16      # the art's own tile size: tile_size == BASE_TILE_PX * scale at every display scale


def tile_px(fraction: float, tile_size: int, scale: int) -> int:
    """`fraction` of a tile in pixels, as WHOLE art pixels times the display scale: the same
    fraction of a tile at every scale (see hitbox_size). Use it for every size that decides who can
    hit whom, instead of int(tile_size * fraction), which drifts by up to ~5% of a tile between
    scales. Zero stays 0 and a negative fraction scales the same way (never 0 by accident); a
    positive one is never smaller than one art pixel."""
    s = max(1, int(scale))
    base = max(1, int(tile_size) // s)
    px = round(fraction * base)
    return (px if fraction <= 0 else max(1, px)) * s


def hitbox_size(fractions, tile_size: int, scale: int) -> tuple:
    """A hitbox (width, height) in pixels from fractions of a tile, built out of WHOLE art pixels
    times the display scale, so it is the SAME fraction of a tile -- the same physical size -- at
    every scale.

    `int(tile_size * 0.30)` is not: it is 4 px tall at x1 (0.25 of a tile) but 19 px at x4 (0.30).
    The box then changed size whenever the scale changed; its top-left stayed put (position is
    scaled exactly) so its bottom/right edges slid, the sprite drawn from it shifted, and a
    character standing against a wall could end up inside it."""
    return tuple(tile_px(f, tile_size, scale) for f in fractions)


class Entity:
    """Base world object — position, scale, and absolute world coordinates."""

    entity_kind: str = "entity"

    def __init__(self, x: float, y: float, tile_size: int, scale: int = 1):
        self.tile_size = tile_size
        self.scale = max(1, scale)
        self.pos = pygame.Vector2(x, y)
        # Absolute world-pixel position (used by the sliding-chunk viewport).
        self._world_px = float(x)
        self._world_py = float(y)

    def rescale(self, new_tile_size: int, new_scale: int) -> None:
        """
        Live-apply a new display scale without recreating the entity.
        Subclasses reload sprites / resize hitboxes in _on_rescale().
        """
        if new_tile_size == self.tile_size and new_scale == self.scale:
            return
        ratio = new_tile_size / self.tile_size
        self.pos *= ratio
        self._world_px *= ratio
        self._world_py *= ratio
        self.tile_size = new_tile_size
        self.scale = max(1, new_scale)
        self._on_rescale(new_tile_size, self.scale, ratio)

    def _on_rescale(self, new_tile_size: int, new_scale: int, ratio: float) -> None:
        pass

    def shift_screen_pos(self, dx: float, dy: float) -> None:
        """Move by a pixel delta when the viewport slides (chunk scroll)."""
        self.pos.x -= dx
        self.pos.y -= dy

    @property
    def world_x(self) -> float:
        return self._world_px

    @property
    def world_y(self) -> float:
        return self._world_py


class LivingEntity(Entity):
    """Entity with a collision rect, HP, knockback, and directional facing."""

    entity_kind: str = "living"

    # Two boxes, like the player's "feet only" trick (top-down 2D): `rect` is the SOLID body that
    # walls, trees and other bodies stop and that the AI / pathfinding stand on -- a small box at the
    # FEET, so the head can overlap a wall above and the face looks close to it. `hurt_rect` is the
    # taller box that counts as "this creature" for the PLAYER'S sword and for mouse clicks. (Fights
    # between mobs, villagers and the player stay foot box vs foot box: everything that decides where
    # they stand around a target is computed from those.) None = same as rect.
    HURTBOX_TILES = None             # (width, height) in tiles, bottom-centred on rect

    @property
    def hurt_rect(self) -> pygame.Rect:
        if not self.HURTBOX_TILES:
            return self.rect
        r = pygame.Rect(0, 0, *hitbox_size(self.HURTBOX_TILES, self.tile_size, self.scale))
        r.midbottom = self.rect.midbottom
        return r

    # -- swimming (state is driven by swim.update(), once a frame, for EVERY living
    #    entity: player, monsters, elves, villagers, animals).  Class-level defaults
    #    so no subclass needs to change its __init__.
    can_swim: bool = True            # set False on a subclass for something that must stay dry
    swimming: bool = False           # feet in water this frame
    swim_mult: float = 1.0           # walking-speed factor right now (1.0 on land)
    swim_level: int = 0              # 0 dry, 1..7 flowing water, 8 still water
    swim_t: float = 0.0              # seconds spent in the water: drives the bob / ripples
    avoid_water_fn = None            # (tx, ty) -> bool; idle wandering uses it to stay out of lakes
    # How much of its last WALKING step actually happened (1.0 = all of it, 0.0 = it walked into
    # a wall / tree / entity / the shore and went nowhere). The walk animation uses it so a blocked
    # entity stands instead of marching on the spot. Written by move_and_collide / the player.
    step_ratio: float = 1.0
    BLOCKED_STEP_RATIO = 0.2         # below this share of the step, it counts as "blocked" (no walk animation)
    spawn_dry_check: bool = True     # a NEW mob is checked once, before its first update, so it never
                                     # starts life in water (see GamePanel._ensure_dry_spawn)
    stay_dry: bool = False           # set by the AI each frame: a calm entity (wandering, grazing, fleeing
                                     # animal) never steps from land INTO water. A chase, a shove
                                     # (knockback) or a current still can -- see move_and_collide

    def __init__(
        self,
        x: float,
        y: float,
        tile_size: int,
        scale: int = 1,
        max_hp: int = 1,
    ):
        super().__init__(x, y, tile_size, scale)
        self.max_hp = max_hp
        self.hp = max_hp
        self.rect = pygame.Rect(0, 0, 0, 0)
        self._knock_vel = pygame.Vector2(0, 0)
        self._knock_t = 0.0
        self.direction = "down"

    def is_alive(self) -> bool:
        return self.hp > 0

    def _wet(self, tx: int, ty: int) -> bool:
        """True if tile (tx, ty) is water AND this entity should not pick it as an
        idle destination.  Everybody CAN swim (a chase, a shove or a current takes
        them in), but nobody strolls into a lake for no reason -- like Minecraft mobs."""
        fn = self.avoid_water_fn
        return fn is not None and fn(tx, ty)

    def apply_knockback(
        self,
        direction: pygame.Vector2,
        strength: float = 3.5,
        time: float = 0.15,
    ) -> None:
        if direction.length_squared() <= 0:
            return
        # KNOCKBACK_SCALE is the one global "everybody shoves a little harder" knob (core/combat.py).
        self._knock_vel = direction.normalize() * (strength * self.tile_size * combat.KNOCKBACK_SCALE)
        self._knock_t = max(self._knock_t, time)

    def sync_rect_from_pos(self) -> None:
        self.rect.x = int(self.pos.x)
        self.rect.y = int(self.pos.y)

    def eject_from_solids(self, colliders_for_rect) -> bool:
        """Safety net for EVERY way a solid can end up on top of an entity: a block placed or a
        sapling grown on it, a door closing on it, a wall built by a villager, a bed it just woke
        up in, a save loaded wrong ... Whatever the cause, an entity must never be left overlapping
        a wall: while it is, the move code can't tell which side it belongs on, and walking can
        carry it clean through the block (the "put a bookshelf on yourself and walk through the
        wall" glitch).

        If the body overlaps a solid tile/object it is moved out by the SHORTEST way -- the nearest
        face of the block, trying again if that lands in the next block -- never past a whole
        block it only clips. If that fails (boxed in on all sides) the nearest free tile within a
        few tiles is used. Returns True if the entity was moved. Sleeping / dying bodies are left
        alone (a sleeper lies inside the bed on purpose).
        """
        if getattr(self, "sleeping", False) or getattr(self, "dying", False):
            return False

        def hits(box):
            return [c for c in colliders_for_rect(box) if box.colliderect(c)]

        if not hits(self.rect):
            return False
        best = self.rect.copy()
        for _ in range(6):                 # a few passes: several blocks may overlap at once
            blocking = hits(best)
            if not blocking:
                break
            cur = best
            options = []
            for c in blocking:
                options += [cur.move(c.left - cur.right, 0), cur.move(c.right - cur.left, 0),
                            cur.move(0, c.top - cur.bottom), cur.move(0, c.bottom - cur.top)]
            best = min(options, key=lambda o: (len(hits(o)), abs(o.x - cur.x) + abs(o.y - cur.y)))
        if hits(best):
            # Boxed in: look for the nearest free tile, ring by ring around where we are.
            ts = self.tile_size
            cx, cy = self.rect.center
            tx0, ty0 = cx // ts, cy // ts
            found = None
            for radius in range(1, 7):
                ring = [(tx0 + dx, ty0 + dy)
                        for dx in range(-radius, radius + 1) for dy in range(-radius, radius + 1)
                        if max(abs(dx), abs(dy)) == radius]
                ring.sort(key=lambda t: (t[0] * ts + ts // 2 - cx) ** 2 + (t[1] * ts + ts // 2 - cy) ** 2)
                for tx, ty in ring:
                    cand = self.rect.copy()
                    cand.center = (tx * ts + ts // 2, ty * ts + ts // 2)
                    if not hits(cand):
                        found = cand
                        break
                if found is not None:
                    break
            if found is None:
                return False               # nothing free anywhere near: leave it rather than guess
            best = found
        self.pos.update(float(best.x), float(best.y))
        self.rect.x, self.rect.y = best.x, best.y
        return True

    def sweep_move(
        self,
        delta: pygame.Vector2,
        colliders_for_rect,
        extra_rects=(),
        push_fn=None,
        push_ratio: float = 0.55,
        stop_knock: bool = False,
    ) -> bool:
        """THE collision routine -- walking, being shoved and knockback all go through
        this, so there is a single place where "does this entity stay out of walls and
        bodies?" is decided.

        * Solid tiles / objects (`colliders_for_rect`) always block.
        * `extra_rects` are other entities' rects. They block too, EXCEPT ones we were
          already overlapping before the move: those are ignored until we are clear of
          them. Resolving against an overlapping body by direction of travel snaps us to
          its far side -- and into/through whatever wall is behind it (this was the
          "got pushed by an elf and ended up through the wall" glitch). Overlaps like
          that happen all the time (mobs walk into the player, the separation pass in
          game_panel eases them apart).
        * Sub-stepped: the move is cut into steps of a few pixels, so a long frame can't
          jump over a thin wall.
        * Several hits at once -> the most restrictive wins (not whichever is listed first).
        * `push_fn(rect, dx, dy)` (optional) lets a blocking entity be shoved aside first
          (see game_panel._push_entity_by_rect); it only ever moves entities, never tiles.
          While pushing we advance at `push_ratio` of our speed.
        * Finally, if a step still ended inside a solid TILE, it is undone (last-good
          position wins), so nothing can end a move inside a wall.
        * An entity that STARTS the move overlapping a solid is first pushed out to the nearest
          free spot (eject_from_solids), so it can never tunnel through the block it clips.

        `stop_knock=True` also zeroes the knockback velocity along a blocked axis.
        Returns True if anything blocked the move.
        """
        dx, dy = float(delta.x), float(delta.y)
        if dx == 0.0 and dy == 0.0:
            return False
        # Never start a move already inside a wall: resolving a hit by "direction of travel" would
        # snap us to the FAR side of the block we are clipping (through the wall). Get out first.
        self.eject_from_solids(colliders_for_rect)
        extra = list(extra_rects)
        step_px = max(2, min(self.rect.width, self.rect.height) // 4)
        steps = max(1, min(64, math.ceil(max(abs(dx), abs(dy)) / step_px)))
        sx, sy = dx / steps, dy / steps
        blocked = False
        for _ in range(steps):
            for axis in (0, 1):
                s = sx if axis == 0 else sy
                if s == 0.0:
                    continue
                before = self.rect.copy()
                old_pos = self.pos.copy()
                if axis == 0:
                    self.pos.x += s
                    self.rect.x = int(self.pos.x)
                else:
                    self.pos.y += s
                    self.rect.y = int(self.pos.y)
                tiles = [c for c in colliders_for_rect(self.rect) if self.rect.colliderect(c)]
                ents = [r for r in extra
                        if self.rect.colliderect(r) and not before.colliderect(r)]
                if push_fn is not None and ents:
                    for r in ents:
                        if axis == 0:
                            if s > 0:
                                push_fn(r, min(self.rect.right - r.left, s * push_ratio), 0.0)
                            else:
                                push_fn(r, -min(r.right - self.rect.left, -s * push_ratio), 0.0)
                        else:
                            if s > 0:
                                push_fn(r, 0.0, min(self.rect.bottom - r.top, s * push_ratio))
                            else:
                                push_fn(r, 0.0, -min(r.bottom - self.rect.top, -s * push_ratio))
                    # entity rects are live objects: re-test now that they may have moved
                    ents = [r for r in ents if self.rect.colliderect(r)]
                hits = tiles + ents
                if not hits:
                    continue
                blocked = True
                if axis == 0:
                    if s > 0:
                        self.rect.right = min(c.left for c in hits)
                    else:
                        self.rect.left = max(c.right for c in hits)
                    self.pos.x = float(self.rect.x)
                    if stop_knock:
                        self._knock_vel.x = 0
                    sx = 0.0
                else:
                    if s > 0:
                        self.rect.bottom = min(c.top for c in hits)
                    else:
                        self.rect.top = max(c.bottom for c in hits)
                    self.pos.y = float(self.rect.y)
                    if stop_knock:
                        self._knock_vel.y = 0
                    sy = 0.0
                # Last line of defence: snapping to a body must never leave us in a wall.
                # (Only if we started this step clear of walls -- something already stuck
                # inside a block keeps its old way of working itself out.)
                if (any(self.rect.colliderect(c) for c in colliders_for_rect(self.rect))
                        and not any(before.colliderect(c) for c in colliders_for_rect(before))):
                    self.pos.update(old_pos)
                    self.rect.x, self.rect.y = int(self.pos.x), int(self.pos.y)
                    if axis == 0:
                        sx = 0.0
                    else:
                        sy = 0.0
            if sx == 0.0 and sy == 0.0:
                break
        return blocked

    def steer_clear(self, move: pygame.Vector2, colliders_for_rect,
                    lookahead: float | None = None) -> pygame.Vector2:
        """Turn a wanted walking direction into one that does not grind on a wall.

        Diagonals are still allowed -- if the body fits, `move` is returned unchanged.
        Only when a diagonal step would clip a solid tile within `lookahead` pixels
        (default 0.3 tile) is it replaced by a straight step along the axis that IS
        free, at full speed. Without this the entity heads diagonally into a corner,
        sweep_move blocks one axis and it creeps along the other at a fraction of its
        speed ("pushing until it makes it"). Straight moves, standing still and
        entities already inside something (they have their own way out) are untouched.
        """
        mx, my = float(move.x), float(move.y)
        if mx == 0.0 or my == 0.0:
            return move
        la = lookahead if lookahead is not None else max(4.0, self.tile_size * 0.3)

        def clear(vx: float, vy: float) -> bool:
            r = self.rect.move(int(round(vx * la)), int(round(vy * la)))
            return not any(r.colliderect(c) for c in colliders_for_rect(r))

        if any(self.rect.colliderect(c) for c in colliders_for_rect(self.rect)):
            return move
        ux = 1.0 if mx > 0 else -1.0
        uy = 1.0 if my > 0 else -1.0
        length = move.length()

        def axis_move(axis: int) -> pygame.Vector2:
            return pygame.Vector2(ux * length, 0.0) if axis == 0 else pygame.Vector2(0.0, uy * length)

        def axis_ok(axis: int) -> bool:
            # An axis only counts as a way round if we really want to go that way: a tiny
            # sideways component (a nudge from a crowd, a near-straight walk) must not be
            # blown up into a full-speed sideways run.
            comp = abs(mx) if axis == 0 else abs(my)
            return comp >= 0.3 * length and (clear(ux, 0.0) if axis == 0 else clear(0.0, uy))

        axis = getattr(self, "_steer_axis", None)
        hold = getattr(self, "_steer_hold", 0)
        if clear(mx, my):
            # The diagonal is free again -- but right after steering round a corner keep
            # to the chosen axis for a few frames, so we don't flip between the two every
            # frame (that makes the sprite shuffle on the spot).
            if hold > 0 and axis is not None and axis_ok(axis):
                self._steer_hold = hold - 1
                return axis_move(axis)
            self._steer_hold = 0
            return move

        x_free, y_free = axis_ok(0), axis_ok(1)
        if x_free and not y_free:
            axis = 0
        elif y_free and not x_free:
            axis = 1
        elif x_free and y_free:
            # Only the corner itself is in the way: run along the axis we mostly want to
            # travel on, and stay with that choice unless the other clearly takes over.
            dominant = 0 if abs(mx) >= abs(my) else 1
            hi, lo = max(abs(mx), abs(my)), min(abs(mx), abs(my))
            if axis is None or (axis != dominant and hi > 1.35 * lo):
                axis = dominant
        else:
            return move                      # boxed in: let sweep_move do what it can
        self._steer_axis = axis
        self._steer_hold = 6
        return axis_move(axis)

    def knockback_move(self, delta, colliders_for_rect, extra_rects=()) -> bool:
        """Knockback step: same as sweep_move, and a blocked axis kills that velocity."""
        return self.sweep_move(delta, colliders_for_rect, extra_rects, stop_knock=True)

    def move_and_collide(self, delta, colliders_for_rect, extra_rects=()) -> None:
        """Normal walking (shared by mobs). See sweep_move.
        Swimming is slower: swim_mult is 1.0 on land (see swim.py)."""
        if self.swim_mult != 1.0:
            delta = delta * self.swim_mult
        p0 = pygame.Vector2(self.pos)
        intended = delta
        if self.stay_dry and self.avoid_water_fn is not None:
            delta = self._keep_out_of_water(delta)
        self.sweep_move(delta, colliders_for_rect, extra_rects)
        self._record_step(p0, intended)

    def _record_step(self, p0, intended) -> None:
        """Remember how much of the step we just tried (`intended`, from position `p0`) really
        happened -> step_ratio. Sliding along a wall still counts; pushing straight into it does not."""
        want = intended.length()
        if want < 1e-6:
            self.step_ratio = 1.0
            return
        got = (pygame.Vector2(self.pos) - p0).length()
        raw = min(1.0, got / want)
        # Smoothed over a few frames: while shoving a mob/animal the pushed body only moves a
        # whole pixel at a time, so single frames can stall even though the push is working.
        # Averaging keeps the walk animation going for a successful push, and still stops it
        # within ~3 frames (50 ms) of walking into something that really does not give.
        self.step_ratio = 0.5 * self.step_ratio + 0.5 * raw

    def _keep_out_of_water(self, delta):
        """Cancel the part of `delta` that would carry the body from dry land into a water
        tile (per axis, so the entity slides along the shore instead of freezing). Does
        nothing if it is already standing in water, so it can always walk back out."""
        ts = self.tile_size
        r = self.rect
        if self.avoid_water_fn(r.centerx // ts, r.centery // ts):
            return delta
        dx, dy = delta.x, delta.y
        if dx:
            ex = r.right + dx if dx > 0 else r.left + dx        # leading edge after the step
            if any(self.avoid_water_fn(int(ex) // ts, y // ts) for y in (r.top, r.centery, r.bottom - 1)):
                dx = 0.0
        if dy:
            ey = r.bottom + dy if dy > 0 else r.top + dy
            if any(self.avoid_water_fn(x // ts, int(ey) // ts) for x in (r.left, r.centerx, r.right - 1)):
                dy = 0.0
        if dx == delta.x and dy == delta.y:
            return delta
        return pygame.Vector2(dx, dy)