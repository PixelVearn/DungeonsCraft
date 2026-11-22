"""
melee_monster.py
----------------
Base class for monsters that fight with a weapon swing like the player does
(Undead, Elf, village guards) instead of hurting you just by touching you (Slime).

Free-aim combat (like the arena fighters: any angle, diagonals included)
-----------------------------------------------------------------------
* A swing is a SECTOR, not a box in front of one of four sides: an origin (the monster's
  body), an aim angle, a reach and an arc width (see core/combat.py).  The monster aims
  straight at its target, so it strikes from any direction -- a player standing diagonally
  from it is hit just the same as one standing in front.
* The aim is locked when the swing starts and the long wind-up is the telegraph: a red wedge
  is drawn on the ground where the blow will land, so it can be read and dodged in any
  direction.  Only the strike frame can hurt.  Taking a hit interrupts a swing (not for guards)
  and briefly stops the mob starting another; the strike frame also steps the mob forward (lunge).
* The 4-way attack sprites are just the picture: the one nearest to the aim angle is shown.

What a MeleeMonster does that a plain Monster doesn't
-----------------------------------------------------
* Closes in and swings as soon as the target is inside its reach -- no lining up with one side.
* Spreads out.  Each monster claims an angle (a "slot") around its target and walks to that
  spot; monsters that see a closer ally on the same angle take a free one 55 degrees further
  round, so a group fans out around you instead of stacking on one spot.  If no slot is free it
  waits its turn a short way off without piling onto its allies.
* Won't swing through walls (needs a clear line to the target).

Sprite folders (in addition to what Monster needs), 6 frames per file pair:

    monster/<name>/attack/<name>_att_d&u<n>.png   n=1-3 attack DOWN, n=4-6 attack UP
    monster/<name>/attack/<name>_att_l&r<n>.png   n=1-3 attack LEFT, n=4-6 attack RIGHT
"""
from __future__ import annotations

import math
from pathlib import Path

import pygame

from dungeonscraft.core import combat
from dungeonscraft.core.image_loader import load_frames
from dungeonscraft.entities import hurt_anim
from dungeonscraft.entities.entity import tile_px
from dungeonscraft.entities.monster import Monster
from dungeonscraft.entities.pathfinding import has_line_of_sight
from dungeonscraft.rendering import combat_fx


class MeleeMonster(Monster):
    """Monster that attacks with a free-aim weapon swing."""

    deals_touch_damage = False

    # ── Swing timing (seconds) ──────────────────────────────────────────
    # One entry per attack frame: wind-up, strike, recovery.
    ATTACK_FRAME_TIMES = (0.28, 0.12, 0.16)
    ATTACK_ACTIVE_FRAME = 1        # index of the frame whose sector can hurt
    # Optional per-direction time (seconds from the start of the swing) at which
    # the hit starts to count. Default (direction missing) = the moment the
    # ATTACK_ACTIVE_FRAME begins. Use it when the art shows the blade already
    # swinging BEFORE that frame, so the damage doesn't land noticeably late.
    # Keyed by the sprite direction the swing is drawn with (the one nearest its angle).
    # The hit window always ends when the active frame ends.
    ATTACK_HIT_START: dict = {}
    ATTACK_COOLDOWN = 0.80         # pause after a swing before the next one
    # Hit reaction (core/combat.py): being hit cancels a swing in progress and "paralyses" the
    # mob -- it can't START a new attack for HIT_STUN_S (counted from the hit, slide included) --
    # and a swing steps the mob LUNGE_TILES forward during its strike frame.
    HIT_STUN_S = combat.HIT_STUN_MONSTER_S
    # Hit flinch length: None = derived from HIT_STUN_S (the stun minus a short recovery beat, see
    # combat.flinch_for_stun), so retuning a stun retunes its flinch. A number overrides it.
    HURT_ANIM_S = None
    LUNGE_TILES = combat.MONSTER_LUNGE_TILES
    ATTACK_DAMAGE = 2

    # ── Reach ───────────────────────────────────────────────────────────
    # EITHER a single number: the reach in tiles from the CENTRE of the body, the same in every
    # direction (left = right = up = down, like the player's swing) -- Undead and guards use this;
    # OR a dict {"down", "up", "left", "right"} in tiles measured from the EDGE of the monster's
    # hitbox, per direction because the art is lopsided (the hitbox sits at the feet, so a swing UP
    # reaches visibly further than one DOWN); a diagonal swing blends the two nearest directions.
    # See attack_radius.
    ATTACK_REACH_TILES = {"down": 0.50, "up": 0.84, "left": 0.51, "right": 0.51}
    ATTACK_ARC_DEGREES = 64.0      # how wide the swing is: the sector's total angle
    # A swing is STARTED a bit before the target is at the very edge of reach,
    # so that stepping back a hair during the wind-up doesn't instantly dodge it
    # while a real sidestep / retreat still does.
    STRIKE_MARGIN_TILES = 0.12
    # Show the red wedge on the ground while winding up (guards turn it off: their jab is too quick to read).
    SHOW_TELEGRAPH = True

    # ── Positioning ─────────────────────────────────────────────────────
    SLOT_GAP_FRACTION = 0.70       # stand at this fraction of strike range
    STEER_RANGE_TILES = 2.5        # closer than this (+ clear line) -> walk straight to the spot
    SLOT_SPREAD_DEGREES = 55.0     # how far round the target the next monster stands
    SLOT_MAX_SHIFT_DEGREES = 115.0 # never aim for a spot further round than this from where we are
                                   # (further than that means walking THROUGH the target: wait instead)
    QUEUE_RADIUS_TILES = 1.9       # where a monster waits round the target when every slot is taken

    def __init__(self, pos_px, tile_size: int, assets_dir: Path, scale: int = 1,
                 max_hp: int | None = None, aggro_tiles: int | None = None):
        super().__init__(pos_px, tile_size, assets_dir, scale, max_hp, aggro_tiles)

        self.attack_damage = self.ATTACK_DAMAGE
        self.attacking = False
        self.attack_dir = "down"            # sprite direction of the swing (nearest to attack_angle)
        self.attack_angle = math.pi / 2     # where the swing is really aimed (radians, screen space)
        self._attack_t = 0.0
        self._attack_hit_done = False
        # Start with a short random cooldown so a pack that spots you at the
        # same moment doesn't swing in perfect unison.
        self._attack_cd_t = self._rng.uniform(0.2, 0.7)

        self._slot_angle: float | None = None   # the angle round the target this monster claims
        self._settled = False              # standing in reach of its target, swinging from its spot
        self._steer_block_t = 0.0          # >0: straight-line steering paused, use the tile path
        self._steer_check_t = 0.0
        self._steer_anchor = pygame.Vector2(self.pos)

    # ── Sprites ─────────────────────────────────────────────────────────

    def _load_sprites(self) -> None:
        super()._load_sprites()
        name = self.SPRITE_NAME
        folder = Path(self.assets_dir) / name / "attack"
        du = load_frames(folder, name + "_att_d&u{}.png", range(1, 7), self.scale)
        lr = load_frames(folder, name + "_att_l&r{}.png", range(1, 7), self.scale)
        # First three frames of each file pair are one direction, last three the other.
        self.attack_frames = {
            "down":  du[0:3],
            "up":    du[3:6],
            "left":  lr[0:3],
            "right": lr[3:6],
        }

    def _current_frame(self):
        if self.attacking and not self.dying:
            frames = self.attack_frames[self.attack_dir]
            return frames[self._attack_frame_index()], self.attack_dir
        return super()._current_frame()

    # ── Swing state machine ─────────────────────────────────────────────

    def _is_busy(self) -> bool:
        return self.attacking

    def _on_death(self) -> None:
        self.attacking = False

    def _attack_frame_index(self) -> int:
        t = self._attack_t
        for i, frame_time in enumerate(self.ATTACK_FRAME_TIMES):
            if t < frame_time:
                return i
            t -= frame_time
        return len(self.ATTACK_FRAME_TIMES) - 1

    def _face_angle(self, angle: float) -> None:
        """Turn the sprite to the 4-way direction nearest `angle` (with hysteresis, so a target
        sitting on a 45 degree line does not make the sprite flicker between two poses)."""
        self.direction = combat.facing_from_angle(angle, self.direction, self.FACING_SWITCH_RATIO)

    def _start_attack(self, angle: float) -> None:
        self.attacking = True
        self.attack_angle = angle           # the aim is locked for the whole swing
        self.attack_dir = combat.facing_from_angle(angle, self.direction, self.FACING_SWITCH_RATIO)
        self.direction = self.attack_dir
        self._attack_t = 0.0
        self._attack_hit_done = False
        self._path = []

    def _finish_attack(self) -> None:
        self.attacking = False
        self._attack_cd_t = self.ATTACK_COOLDOWN * self._rng.uniform(0.9, 1.3)

    def _hit_stun_s(self) -> float:
        """How long a landed hit keeps this mob from starting an attack (see HIT_STUN_S)."""
        return self.HIT_STUN_S

    def _hurt_anim_s(self) -> float:
        """The hit flinch is tied to the stun (the stun minus a short recovery beat), so the
        animation ends just before the mob may attack again -- unless HURT_ANIM_S overrides it.
        Uses the class's nominal HIT_STUN_S, not _hit_stun_s(): a guard that shrugs hits off
        (stun 0) still plays the same flinch when it isn't mid-swing."""
        if self.HURT_ANIM_S is not None:
            return self.HURT_ANIM_S
        return combat.flinch_for_stun(self.HIT_STUN_S, combat.HURT_RECOVERY_MONSTER_S)

    def take_damage(self, amount: int, attacker=None):
        landed = super().take_damage(amount, attacker)
        if landed and not self.dying:
            if self.attacking:
                # Getting hit knocks the weapon out of the swing: the wind-up is cancelled.
                self.attacking = False
                # ...so it is no longer "busy": show the flinch (Monster.take_damage skipped it
                # because the mob was still mid-swing when the hit came in).
                self._hurt_start_ms = hurt_anim.start()
            # "Paralysis": whether or not it was mid-swing, it can't start a new attack for a
            # moment. It can still walk, so a hit mob keeps closing in rather than freezing.
            self._attack_cd_t = max(self._attack_cd_t, self._hit_stun_s())
        return landed

    def _tick_lunge(self, dt: float, colliders_for_rect, target_rect=None) -> None:
        """Step forward along the locked swing angle during the strike frame (LUNGE_TILES in
        total), blocked by walls and by the target's own body so the mob never walks into it."""
        if self.LUNGE_TILES <= 0 or getattr(self, "swim_mult", 1.0) != 1.0:
            return
        start = sum(self.ATTACK_FRAME_TIMES[:self.ATTACK_ACTIVE_FRAME])
        length = self.ATTACK_FRAME_TIMES[self.ATTACK_ACTIVE_FRAME]
        inside = min(self._attack_t, start + length) - max(self._attack_t - dt, start)
        if inside <= 0.0:
            return
        dist = tile_px(self.LUNGE_TILES, self.tile_size, self.scale) * inside / length
        self.sweep_move(combat.unit(self.attack_angle) * dist, colliders_for_rect,
                        (target_rect,) if target_rect is not None else ())

    # ── The swing's shape ───────────────────────────────────────────────

    def attack_radius(self, angle: float, margin_tiles: float = 0.0) -> float:
        """Reach of a swing aimed at `angle`, in pixels from the CENTRE of the body. Straight
        left / right / up / down it is exactly the old per-direction reach (measured from the
        edge of the hitbox, so half the box plus the reach); in between, the horizontal and
        vertical reaches are blended, so a diagonal swing reaches about as far as you'd expect.
        When ATTACK_REACH_TILES is a single number the reach is that many tiles from the centre,
        the same whichever way the swing points."""
        ts, sc = self.tile_size, self.scale
        if not isinstance(self.ATTACK_REACH_TILES, dict):
            return float(tile_px(self.ATTACK_REACH_TILES - margin_tiles, ts, sc))
        ux, uy = math.cos(angle), math.sin(angle)
        r_h = self.rect.width / 2 + tile_px(self.ATTACK_REACH_TILES["right" if ux >= 0 else "left"] - margin_tiles, ts, sc)
        r_v = self.rect.height / 2 + tile_px(self.ATTACK_REACH_TILES["down" if uy >= 0 else "up"] - margin_tiles, ts, sc)
        return ux * ux * r_h + uy * uy * r_v

    def attack_sector(self, angle: float | None = None):
        """(origin, angle, reach_px, arc_radians) of this monster's swing. Defaults to the angle
        the current swing was locked at."""
        a = self.attack_angle if angle is None else angle
        return (pygame.Vector2(self.rect.center), a, self.attack_radius(a),
                math.radians(self.ATTACK_ARC_DEGREES))

    def _can_strike(self, target_rect: pygame.Rect, aim: float) -> bool:
        """Is the target close enough to START a swing at (a hair inside the real reach)?"""
        return combat.sector_hits_rect(self.rect.center, aim,
                                       self.attack_radius(aim, self.STRIKE_MARGIN_TILES),
                                       math.radians(self.ATTACK_ARC_DEGREES), target_rect)

    def consume_melee_hit(self, player_rect: pygame.Rect) -> bool:
        """True exactly once per swing, on the strike frame, if the swing's sector actually
        reaches `player_rect` (the player's feet box -- or any other target's). game_panel calls
        this every frame and applies attack_damage when it returns True."""
        if not self.attacking or self.dying or self._attack_hit_done:
            return False
        frame_start = sum(self.ATTACK_FRAME_TIMES[:self.ATTACK_ACTIVE_FRAME])
        frame_end = frame_start + self.ATTACK_FRAME_TIMES[self.ATTACK_ACTIVE_FRAME]
        hit_start = min(self.ATTACK_HIT_START.get(self.attack_dir, frame_start), frame_start)
        if not (hit_start <= self._attack_t < frame_end):
            return False
        origin, angle, radius, arc = self.attack_sector()
        if combat.sector_hits_rect(origin, angle, radius, arc, player_rect):
            self._attack_hit_done = True
            return True
        return False

    # ── Update ──────────────────────────────────────────────────────────

    def update(self, dt, player_rect, colliders_for_rect, tile_w, tile_h, is_blocked_tile,
               other_monster_rects=(), reachable_check=None, other_monsters=()):
        if self._attack_cd_t > 0:
            self._attack_cd_t = max(0.0, self._attack_cd_t - dt)
        if self.attacking and not self.dying:
            self._attack_t += dt
            self._tick_lunge(dt, colliders_for_rect, player_rect)
            if self._attack_t >= sum(self.ATTACK_FRAME_TIMES):
                self._finish_attack()
        if not self.is_aggroed:
            self._slot_angle = None         # not after anybody: nothing is claimed
            self._settled = False
        super().update(dt, player_rect, colliders_for_rect, tile_w, tile_h, is_blocked_tile,
                       other_monster_rects, reachable_check, other_monsters)

    # ── Chasing: close in, fan out, swing ───────────────────────────────

    def _chase(self, dt, player_rect, to_player, dist, tile_w, tile_h,
               is_blocked_tile, reachable_check, other_monsters) -> pygame.Vector2:
        ts = self.tile_size
        self._steer_block_t = max(0.0, self._steer_block_t - dt)

        my_tile = (max(0, min(tile_w - 1, self.rect.centerx // ts)),
                   max(0, min(tile_h - 1, self.rect.centery // ts)))
        player_tile = (max(0, min(tile_w - 1, player_rect.centerx // ts)),
                       max(0, min(tile_h - 1, player_rect.centery // ts)))
        me = pygame.Vector2(self.rect.center)
        tc = pygame.Vector2(player_rect.center)
        aim = math.atan2(to_player.y, to_player.x) if to_player.length_squared() > 0 else self.attack_angle

        # 1) Inside reach with a clear line: stop, face the target, swing when ready -- from
        #    WHEREVER we stand round it, diagonals included.
        away = me - tc
        here = math.atan2(away.y, away.x) if away.length_squared() > 0 else aim + math.pi
        if (self._can_strike(player_rect, aim)
                and not self._displaced_by_settled_ally(here, other_monsters)
                and has_line_of_sight(my_tile[0], my_tile[1], player_tile[0], player_tile[1],
                                      is_blocked_tile)):
            self._settled = True
            self._face_angle(aim)
            self._slot_angle = here
            self._path = []
            if self._attack_cd_t <= 0:
                self._start_attack(aim)
            return pygame.Vector2(0, 0)

        # 2) Otherwise walk to a spot round the target from which to swing.
        self._settled = False
        slot = self._pick_slot(player_rect, my_tile, tile_w, tile_h,
                               is_blocked_tile, reachable_check, other_monsters)
        if slot is None:
            # Nowhere sensible to stand (walled in, every spot blocked, ...):
            # behave like an ordinary chaser and path to the target.
            return self._follow_path_to(dt, player_tile, tile_w, tile_h,
                                        is_blocked_tile, reachable_check)

        point, tile, crowded = slot
        if crowded:
            # Every spot round the target is already held by a closer ally: wait in line a
            # little way off rather than stacking on top of it.
            point, tile = self._queue_spot(player_rect, tile_w, tile_h, is_blocked_tile, point, tile)
            if (point - me).length() <= 0.3 * ts:
                self._path = []
                return self._nudge_off_allies(other_monsters)

        can_steer = dist <= self.STEER_RANGE_TILES * ts and (
            tile == my_tile
            or (self._steer_block_t <= 0
                and self._dry_line_to(point)          # don't cut straight across a pond; path round it
                and has_line_of_sight(my_tile[0], my_tile[1], tile[0], tile[1], is_blocked_tile)))
        if can_steer:
            move = self._steer_toward(dt, point)
            if move.length_squared() == 0 and not crowded and to_player.length_squared() > 0:
                # "Arrived" at the spot (steering stops within ~2 px of it) but the strike check above
                # still says out of reach.  At a small display scale (tiles of 16 px, bodies of 7 px) the
                # spot is only ~2 px inside striking range, so the 2 px arrival tolerance can leave the
                # mob parked just OUT of reach: it stood in front of its target forever, taking hits
                # and never swinging.  Close in on the target until the strike check passes.
                move = to_player.normalize()
            return move

        self._steer_check_t = 0.0
        return self._follow_path_to(dt, tile, tile_w, tile_h, is_blocked_tile, reachable_check)

    def _stand_distance(self, angle: float, target_rect: pygame.Rect) -> float:
        """How far from the target's CENTRE to stand when attacking from `angle` round it: the
        target's own half-size in that direction, plus SLOT_GAP_FRACTION of our reach."""
        u = combat.unit(angle)
        hx, hy = target_rect.width / 2.0, target_rect.height / 2.0
        half = min(hx / abs(u.x) if abs(u.x) > 1e-6 else 1e9,
                   hy / abs(u.y) if abs(u.y) > 1e-6 else 1e9)
        # we will be swinging back the way we came: aim = angle + pi
        reach = self.attack_radius(angle + math.pi, self.STRIKE_MARGIN_TILES)
        return half + self.SLOT_GAP_FRACTION * reach

    def _ally_holds_slot(self, o) -> bool:
        """Is `o` a fellow melee mob that has claimed a spot round the SAME target as ours?"""
        return (o is not self and isinstance(o, MeleeMonster) and not o.dying and o.is_aggroed
                and o._slot_angle is not None and o.eff_target() is self.eff_target())

    def _displaced_by_settled_ally(self, angle: float, others) -> bool:
        """Reached striking range on the way round to a spot, but an ally already stands swinging
        from this part of the ring? Then keep going to a free one rather than stacking on top of it."""
        near = math.radians(self.SLOT_SPREAD_DEGREES) * 0.8
        for o in others:
            if (self._ally_holds_slot(o) and getattr(o, "_settled", False)
                    and abs(combat.angle_diff(o._slot_angle, angle)) < near):
                return True
        return False

    def _slot_taken(self, angle: float, point: pygame.Vector2, me: pygame.Vector2, others) -> bool:
        """Has a CLOSER ally (ties: by id) already claimed this part of the ring round the target?"""
        near = math.radians(self.SLOT_SPREAD_DEGREES) * 0.8
        my_d = (point - me).length_squared()
        for o in others:
            if not self._ally_holds_slot(o):
                continue
            if abs(combat.angle_diff(o._slot_angle, angle)) >= near:
                continue
            their_d = (point - pygame.Vector2(o.rect.center)).length_squared()
            if their_d < my_d or (their_d == my_d and id(o) < id(self)):
                return True
        return False

    def _pick_slot(self, target_rect, my_tile, tile_w, tile_h,
                   is_blocked_tile, reachable_check, other_monsters):
        """Choose the spot round the target to walk to. Returns (point, tile, crowded) or None
        when no spot is usable.

        We start with the angle we are already at (the way in is the shortest), and keep the spot we
        claimed last time while it stays free. If a closer ally holds it, we try the ring further
        round -- 55 degrees one way, then the other, then 110 -- so a pack fans out. If every spot
        within reach is taken, `crowded` is True and the caller waits in line instead.
        """
        ts = self.tile_size
        me = pygame.Vector2(self.rect.center)
        tc = pygame.Vector2(target_rect.center)
        away = me - tc
        cur = math.atan2(away.y, away.x) if away.length_squared() > 0 else 0.0
        step = math.radians(self.SLOT_SPREAD_DEGREES)
        limit = math.radians(self.SLOT_MAX_SHIFT_DEGREES)
        sign = 1.0 if id(self) % 2 else -1.0            # which way round to try first: varies per mob

        def usable(angle, allow_wet):
            point = tc + combat.unit(angle) * self._stand_distance(angle, target_rect)
            tile = (int(point.x // ts), int(point.y // ts))
            if not (0 <= tile[0] < tile_w and 0 <= tile[1] < tile_h):
                return None
            if is_blocked_tile(*tile):
                return None
            if reachable_check is not None and not reachable_check(my_tile, tile):
                return None
            if not allow_wet and self._wet(*tile):
                return None
            return point, tile

        blocked_everywhere = True
        for allow_wet in (False, True):                  # a dry spot beats a wet one (still usable if all are wet)
            candidates = []
            if self._slot_angle is not None and abs(combat.angle_diff(cur, self._slot_angle)) <= limit:
                candidates.append(self._slot_angle)      # the spot we already claimed comes first
            candidates += [cur, cur + sign * step, cur - sign * step,
                           cur + 2 * sign * step, cur - 2 * sign * step]
            for angle in candidates:
                if abs(combat.angle_diff(cur, angle)) > limit + 1e-6 and angle != self._slot_angle:
                    continue
                spot = usable(angle, allow_wet)
                if spot is None:
                    continue
                blocked_everywhere = False
                if self._slot_taken(angle, spot[0], me, other_monsters):
                    continue
                self._slot_angle = angle
                return spot[0], spot[1], False
            if not blocked_everywhere:
                break                                   # usable spots exist (all taken): queue, don't go wet

        if blocked_everywhere:
            self._slot_angle = None
            return None
        # Every usable spot is held by a closer ally: wait our turn (and claim nothing).
        self._slot_angle = None
        spot = usable(cur, True)
        if spot is None:
            return None
        return spot[0], spot[1], True

    def _queue_spot(self, target_rect, tile_w, tile_h, is_blocked_tile, slot_point, slot_tile):
        """Where to wait when every spot round the target is taken: on the line from the target
        out to us, at QUEUE_RADIUS_TILES. Falls back to the (crowded) spot itself if that is
        inside a wall."""
        ts = self.tile_size
        me = pygame.Vector2(self.rect.center)
        target = pygame.Vector2(target_rect.center)
        away = me - target
        away_u = away.normalize() if away.length_squared() > 0 else pygame.Vector2(1, 0)
        spot = target + away_u * (self.QUEUE_RADIUS_TILES * ts)
        tile = (int(spot.x // ts), int(spot.y // ts))
        if 0 <= tile[0] < tile_w and 0 <= tile[1] < tile_h and not is_blocked_tile(*tile):
            return spot, tile
        return slot_point, slot_tile

    def _nudge_off_allies(self, others) -> pygame.Vector2:
        """While waiting in line: a gentle shove away from any ally overlapping
        us, so a queue spreads out instead of becoming one pile."""
        push = pygame.Vector2(0, 0)
        me = pygame.Vector2(self.rect.center)
        for o in others:
            if o is self or o.dying or not isinstance(o, MeleeMonster) or not self.rect.colliderect(o.rect):
                continue
            away = me - pygame.Vector2(o.rect.center)
            if away.length_squared() == 0:                  # exactly on top of each other: split by id
                away = pygame.Vector2(1 if id(self) > id(o) else -1, 0)
            push += away.normalize()
        return push.normalize() * 0.5 if push.length_squared() > 0 else push

    def _steer_toward(self, dt: float, point: pygame.Vector2) -> pygame.Vector2:
        """Walk straight at an exact point (used for the final approach, where
        the tile grid is too coarse to line up with a player who isn't
        standing neatly on a tile centre)."""
        # If half a second of steering got us nowhere (a wall corner in the
        # way), fall back to the tile path for a moment.
        self._steer_check_t += dt
        if self._steer_check_t >= 0.5:
            moved = (self.pos - self._steer_anchor).length()
            self._steer_anchor = pygame.Vector2(self.pos)
            self._steer_check_t = 0.0
            if moved < self.tile_size * 0.15:
                self._steer_block_t = 1.2

        vec = point - pygame.Vector2(self.rect.center)
        if vec.length() <= max(2.0, self.tile_size * 0.06):
            return pygame.Vector2(0, 0)
        self._path = []
        return vec.normalize()

    # ── Drawing: where the swing will land / is landing ─────────────────

    def draw(self, screen: pygame.Surface, camera_offset: pygame.Vector2):
        if self.attacking and not self.dying and combat.SHOW_ENEMY_FX:     # debug-only (F3 + F3+A)
            self._draw_swing_fx(screen, camera_offset)
        super().draw(screen, camera_offset)

    def _draw_swing_fx(self, screen: pygame.Surface, camera_offset: pygame.Vector2) -> None:
        """Wind-up: a red wedge filling in on the ground along the locked aim (so a swing in any
        direction can be read and dodged). Strike + recovery: a slash crescent sweeping across it."""
        origin, angle, radius, arc = self.attack_sector()
        o = (origin.x - int(camera_offset.x), origin.y - int(camera_offset.y))
        windup = sum(self.ATTACK_FRAME_TIMES[:self.ATTACK_ACTIVE_FRAME])
        if self._attack_t < windup:
            if self.SHOW_TELEGRAPH and combat.SHOW_ENEMY_TELEGRAPH:
                combat_fx.draw_telegraph(screen, o, angle, radius, arc, self._attack_t / max(1e-6, windup))
            return
        rest = max(1e-6, sum(self.ATTACK_FRAME_TIMES) - windup)
        combat_fx.draw_swing_arc(screen, o, angle, radius, arc, (self._attack_t - windup) / rest,
                                 combat_fx.ENEMY_SWING_COLOR)