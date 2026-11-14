"""
melee_monster.py
----------------
Base class for monsters that fight with a weapon swing like the player does
(Undead, Elf) instead of hurting you just by touching you (Slime).

What a MeleeMonster does that a plain Monster doesn't
-----------------------------------------------------
* Swings.  Every swing plays the 3 attack frames for its direction
  (wind-up -> strike -> recovery).  Only the strike frame can hurt; the
  longer wind-up is the telegraph, so you can see it coming and dodge.
  Taking a hit interrupts a swing.
* Positions itself.  Instead of walking straight into you it picks a SIDE of
  you (left / right / above / below), walks to the spot on that side that is
  exactly lined up with you, stops at striking distance, faces you and swings.
  If you sidestep it re-aligns; if you are at a diagonal it slides into line.
* Spreads out.  Monsters of this kind see each other's chosen side, so a
  group fans out around you rather than stacking on one spot.  If the side it
  wants is taken but the other side of you is free, it walks round you to get
  there (flanking); if every side is taken it waits its turn a short way off,
  without piling onto its allies.
* Never walks THROUGH you to reach the far side of you -- it goes round.
* Won't swing through walls (needs a clear line to you).

Sprite folders (in addition to what Monster needs), 6 frames per file pair:

    monster/<name>/attack/<name>_att_d&u<n>.png   n=1-3 attack DOWN, n=4-6 attack UP
    monster/<name>/attack/<name>_att_l&r<n>.png   n=1-3 attack LEFT, n=4-6 attack RIGHT
"""
from __future__ import annotations

import math
from pathlib import Path

import pygame

from dungeonscraft.core.image_loader import load_frames
from dungeonscraft.entities.entity import tile_px
from dungeonscraft.entities.monster import Monster
from dungeonscraft.entities.pathfinding import has_line_of_sight

# Which side of the player a monster stands on -> unit vector from the player
# to that standing spot.
_SIDE_VECTORS = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}
# The direction a monster standing on `side` of the player has to swing in.
_FACING_FOR_SIDE = {"left": "right", "right": "left", "up": "down", "down": "up"}


class MeleeMonster(Monster):
    """Monster that attacks with a directional weapon swing."""

    deals_touch_damage = False

    # ── Swing timing (seconds) ──────────────────────────────────────────
    # One entry per attack frame: wind-up, strike, recovery.
    ATTACK_FRAME_TIMES = (0.28, 0.12, 0.16)
    ATTACK_ACTIVE_FRAME = 1        # index of the frame whose hitbox can hurt
    # Optional per-direction time (seconds from the start of the swing) at which
    # the hit starts to count. Default (direction missing) = the moment the
    # ATTACK_ACTIVE_FRAME begins. Use it when the art shows the blade already
    # swinging BEFORE that frame, so the damage doesn't land noticeably late.
    # The hit window always ends when the active frame ends.
    ATTACK_HIT_START: dict = {}
    ATTACK_COOLDOWN = 0.80         # pause after a swing before the next one
    ATTACK_DAMAGE = 2

    # ── Reach (tiles, measured from the edge of the monster's hitbox) ───
    # Per direction because the art is lopsided: the hitbox sits at the feet,
    # so a swing UP reaches visibly further beyond it than a swing DOWN.
    # Values = how far the weapon really reaches on screen + a little slack.
    ATTACK_REACH_TILES = {"down": 0.50, "up": 0.84, "left": 0.51, "right": 0.51}
    ATTACK_WIDTH_TILES = 0.65      # how wide the swing is across its direction
    # A swing is STARTED a bit before the player is at the very edge of reach,
    # so that stepping back a hair during the wind-up doesn't instantly dodge it
    # while a real sidestep / retreat still does.
    STRIKE_MARGIN_TILES = 0.12
    # ...but only if it is properly lined up: the player's centre must be this
    # close (tiles) to the swing's centre line. Without this a monster would
    # swing the moment you merely clip the edge of its reach, and mostly
    # graze or miss. Misaligned, it slides into line first (see _pick_slot).
    STRIKE_ALIGN_TILES = 0.30

    # ── Positioning ─────────────────────────────────────────────────────
    SLOT_GAP_FRACTION = 0.70       # stand at this fraction of strike range
    STEER_RANGE_TILES = 2.5        # closer than this (+ clear line) -> walk straight to the spot
    SLOT_SWITCH_MARGIN_TILES = 0.9 # only change side if another is this much better
    # A side a closer ally already claimed is useless (we could only queue
    # there), so any free side -- even one reached by circling the player --
    # must beat it. Far larger than any detour cost (the longest arc is ~6 tiles).
    SLOT_CROWD_PENALTY_TILES = 30.0
    QUEUE_RADIUS_TILES = 1.9       # where a monster waits / circles (centre-to-centre) round the player
    FLANK_STEP_DEGREES = 40        # how far round the player each flanking step aims

    def __init__(self, pos_px, tile_size: int, assets_dir: Path, scale: int = 1,
                 max_hp: int | None = None, aggro_tiles: int | None = None):
        super().__init__(pos_px, tile_size, assets_dir, scale, max_hp, aggro_tiles)

        self.attack_damage = self.ATTACK_DAMAGE
        self.attacking = False
        self.attack_dir = "down"
        self._attack_t = 0.0
        self._attack_hit_done = False
        # Start with a short random cooldown so a pack that spots you at the
        # same moment doesn't swing in perfect unison.
        self._attack_cd_t = self._rng.uniform(0.2, 0.7)

        self._slot_side: str | None = None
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

    def _start_attack(self, direction: str) -> None:
        self.attacking = True
        self.attack_dir = direction
        self.direction = direction          # facing is locked for the whole swing
        self._attack_t = 0.0
        self._attack_hit_done = False
        self._path = []

    def _finish_attack(self) -> None:
        self.attacking = False
        self._attack_cd_t = self.ATTACK_COOLDOWN * self._rng.uniform(0.9, 1.3)

    def take_damage(self, amount: int, attacker=None):
        landed = super().take_damage(amount, attacker)
        if landed and self.attacking:
            # Getting hit knocks the weapon out of the swing.
            self.attacking = False
            self._attack_cd_t = max(self._attack_cd_t, 0.35)
        return landed

    def attack_rect(self, direction: str, reach: int | None = None) -> pygame.Rect:
        """The area a swing in `direction` covers, right now."""
        ts = self.tile_size
        if reach is None:
            reach = tile_px(self.ATTACK_REACH_TILES[direction], ts, self.scale)
        thick = tile_px(self.ATTACK_WIDTH_TILES, ts, self.scale)
        r = self.rect           # swings reach out of the solid (foot) body, the same box the slots around a target are
                                # computed from, so a mob standing next to its target always reaches it
        if direction == "right":
            return pygame.Rect(r.right, r.centery - thick // 2, reach, thick)
        if direction == "left":
            return pygame.Rect(r.left - reach, r.centery - thick // 2, reach, thick)
        if direction == "up":
            return pygame.Rect(r.centerx - thick // 2, r.top - reach, thick, reach)
        return pygame.Rect(r.centerx - thick // 2, r.bottom, thick, reach)

    def _strike_reach(self, direction: str) -> int:
        """How far out the player may be for this monster to START a swing."""
        return tile_px(self.ATTACK_REACH_TILES[direction] - self.STRIKE_MARGIN_TILES, self.tile_size, self.scale)

    def consume_melee_hit(self, player_rect: pygame.Rect) -> bool:
        """True exactly once per swing, on the strike frame, if the swing
        actually reaches the player. game_panel calls this every frame and
        applies attack_damage when it returns True."""
        if not self.attacking or self.dying or self._attack_hit_done:
            return False
        frame_start = sum(self.ATTACK_FRAME_TIMES[:self.ATTACK_ACTIVE_FRAME])
        frame_end = frame_start + self.ATTACK_FRAME_TIMES[self.ATTACK_ACTIVE_FRAME]
        hit_start = min(self.ATTACK_HIT_START.get(self.attack_dir, frame_start), frame_start)
        if not (hit_start <= self._attack_t < frame_end):
            return False
        if self.attack_rect(self.attack_dir).colliderect(player_rect):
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
            if self._attack_t >= sum(self.ATTACK_FRAME_TIMES):
                self._finish_attack()
        super().update(dt, player_rect, colliders_for_rect, tile_w, tile_h, is_blocked_tile,
                       other_monster_rects, reachable_check, other_monsters)

    # ── Smart positioning ───────────────────────────────────────────────

    def _chase(self, dt, player_rect, to_player, dist, tile_w, tile_h,
               is_blocked_tile, reachable_check, other_monsters) -> pygame.Vector2:
        ts = self.tile_size
        self._steer_block_t = max(0.0, self._steer_block_t - dt)

        my_tile = (max(0, min(tile_w - 1, self.rect.centerx // ts)),
                   max(0, min(tile_h - 1, self.rect.centery // ts)))
        player_tile = (max(0, min(tile_w - 1, player_rect.centerx // ts)),
                       max(0, min(tile_h - 1, player_rect.centery // ts)))

        # 1) Close enough to swing: stop, face the player, strike when ready.
        strike_dir = self._strike_direction(player_rect, to_player)
        if strike_dir is not None:
            self.direction = strike_dir
            self._slot_side = _FACING_FOR_SIDE[strike_dir]   # (swinging right = standing on the player's left)
            self._path = []
            if (self._attack_cd_t <= 0
                    and has_line_of_sight(my_tile[0], my_tile[1], player_tile[0], player_tile[1],
                                          is_blocked_tile)):
                self._start_attack(strike_dir)
            return pygame.Vector2(0, 0)

        # 2) Otherwise move to a spot beside the player from which to swing.
        slot = self._pick_slot(player_rect, my_tile, tile_w, tile_h,
                               is_blocked_tile, reachable_check, other_monsters)
        if slot is None:
            # Nowhere sensible to stand (walled in, every side blocked, ...):
            # behave like an ordinary chaser and path to the player.
            return self._follow_path_to(dt, player_tile, tile_w, tile_h,
                                        is_blocked_tile, reachable_check)

        point, tile, crowded, flank = slot
        if flank and not crowded:
            # The free side is on the far side of the player: circle round to it
            # (never straight through the player).
            waypoint = self._flank_waypoint(player_rect, point, tile_w, tile_h, is_blocked_tile)
            if waypoint is None:
                crowded = True            # no room to go round: wait instead
            else:
                point, tile = waypoint
        if crowded:
            # A closer ally already holds this side: wait in line a little way
            # off rather than stacking on top of it.
            point, tile = self._queue_spot(player_rect, tile_w, tile_h, is_blocked_tile, point, tile)
            if (point - pygame.Vector2(self.rect.center)).length() <= 0.3 * ts:
                self._path = []
                return self._nudge_off_allies(other_monsters)

        can_steer = dist <= self.STEER_RANGE_TILES * ts and (
            tile == my_tile
            or (self._steer_block_t <= 0
                and self._dry_line_to(point)          # don't cut straight across a pond; path round it
                and has_line_of_sight(my_tile[0], my_tile[1], tile[0], tile[1], is_blocked_tile)))
        if can_steer:
            move = self._steer_toward(dt, point)
            if move.length_squared() == 0 and not crowded and not flank and self._slot_side in _SIDE_VECTORS:
                # "Arrived" at the spot (steering stops within ~2 px of it) but the strike check above
                # still says out of reach.  At a small display scale (tiles of 16 px, bodies of 7 px) the
                # spot is only ~2 px inside striking range, so the 2 px arrival tolerance can leave the
                # mob parked just OUT of reach: it stood in front of its target forever, taking hits
                # and never swinging.  Close in along the swing axis until the strike check passes.
                move = -pygame.Vector2(_SIDE_VECTORS[self._slot_side])
            return move

        self._steer_check_t = 0.0
        return self._follow_path_to(dt, tile, tile_w, tile_h, is_blocked_tile, reachable_check)

    def _strike_direction(self, player_rect: pygame.Rect, to_player: pygame.Vector2):
        """Direction to swing in if the player is within striking distance AND
        lined up with the swing, else None. Tries the axis the player is
        mostly along first."""
        horiz = "right" if to_player.x > 0 else "left"
        vert = "down" if to_player.y > 0 else "up"
        horizontal_first = abs(to_player.x) >= abs(to_player.y)
        order = (horiz, vert) if horizontal_first else (vert, horiz)
        align = self.STRIKE_ALIGN_TILES * self.tile_size
        for d in order:
            # Distance off the swing's centre line (across the swing direction).
            off_axis = abs(to_player.y) if d in ("left", "right") else abs(to_player.x)
            if off_axis > align:
                continue
            if self.attack_rect(d, self._strike_reach(d)).colliderect(player_rect):
                return d
        return None

    def _pick_slot(self, player_rect, my_tile, tile_w, tile_h,
                   is_blocked_tile, reachable_check, other_monsters):
        """Choose the side of the player to stand on. Returns
        (exact_point, tile, crowded, flank) or None when no side is usable.

        * `crowded` -- even the best side is already claimed by a closer ally.
        * `flank`   -- the best side is on the far side of the player, so
          getting there means circling round them (see _flank_waypoint).

        Each side is scored by how far it is from here (for a far side: the
        way round the player), plus a penalty if a closer ally already claimed
        it. We keep our current side unless another is clearly better, so we
        don't dither between two equal ones.
        """
        ts = self.tile_size
        me = pygame.Vector2(self.rect.center)
        target = pygame.Vector2(player_rect.center)
        away = me - target
        away_u = away.normalize() if away.length_squared() > 0 else pygame.Vector2(1, 0)
        ring_px = self.QUEUE_RADIUS_TILES * ts

        best = None
        current = None
        for side, (sx, sy) in _SIDE_VECTORS.items():
            v = pygame.Vector2(sx, sy)
            align = v.dot(away_u)       # 1: straight ahead of me ... -1: behind the player
            facing = _FACING_FOR_SIDE[side]
            gap = self.SLOT_GAP_FRACTION * self._strike_reach(facing)
            if sx:
                half = (self.rect.width + player_rect.width) / 2
            else:
                half = (self.rect.height + player_rect.height) / 2
            point = target + v * (half + gap)
            tile = (int(point.x // ts), int(point.y // ts))
            if not (0 <= tile[0] < tile_w and 0 <= tile[1] < tile_h):
                continue
            if is_blocked_tile(*tile):
                continue
            if reachable_check is not None and not reachable_check(my_tile, tile):
                continue
            crowd = self._crowd_penalty(side, point, me, other_monsters)
            if self._wet(*tile):
                crowd += self.WATER_PATH_PENALTY * ts      # a dry side beats a wet one (still usable if all are wet)
            far = align < -0.2
            if far:
                # Round the player on the ring: get onto the ring, then the arc.
                cost = abs(away.length() - ring_px) + math.acos(max(-1.0, align)) * ring_px + crowd
            else:
                cost = (point - me).length() + crowd
            entry = (cost, side, point, tile, crowd > 0, far)
            if best is None or cost < best[0]:
                best = entry
            if side == self._slot_side:
                current = entry

        if best is None:
            self._slot_side = None
            return None
        if current is not None and current[0] <= best[0] + self.SLOT_SWITCH_MARGIN_TILES * ts:
            best = current
        self._slot_side = best[1]
        return best[2], best[3], best[4], best[5]

    def _flank_waypoint(self, player_rect, slot_point, tile_w, tile_h, is_blocked_tile):
        """Next point on the ring round the player, heading (the short way
        round) towards the side we want. None if there is no room to go round."""
        ts = self.tile_size
        target = pygame.Vector2(player_rect.center)
        away = pygame.Vector2(self.rect.center) - target
        away_u = away.normalize() if away.length_squared() > 0 else pygame.Vector2(1, 0)
        want_u = (slot_point - target)
        want_u = want_u.normalize() if want_u.length_squared() > 0 else away_u
        turn = 1 if away_u.cross(want_u) >= 0 else -1      # which way round is shorter
        ring_px = self.QUEUE_RADIUS_TILES * ts
        for direction in (turn, -turn):                    # if blocked, try going the other way
            spot = target + away_u.rotate(direction * self.FLANK_STEP_DEGREES) * ring_px
            tile = (int(spot.x // ts), int(spot.y // ts))
            if 0 <= tile[0] < tile_w and 0 <= tile[1] < tile_h and not is_blocked_tile(*tile):
                return spot, tile
        return None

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
    def _queue_spot(self, player_rect, tile_w, tile_h, is_blocked_tile, slot_point, slot_tile):
        """Where to wait when every side of the player is taken: on the line
        from the player out to us, at QUEUE_RADIUS_TILES. Falls back to the
        (crowded) slot itself if that spot is inside a wall."""
        ts = self.tile_size
        me = pygame.Vector2(self.rect.center)
        target = pygame.Vector2(player_rect.center)
        away = me - target
        away_u = away.normalize() if away.length_squared() > 0 else pygame.Vector2(1, 0)
        spot = target + away_u * (self.QUEUE_RADIUS_TILES * ts)
        tile = (int(spot.x // ts), int(spot.y // ts))
        if 0 <= tile[0] < tile_w and 0 <= tile[1] < tile_h and not is_blocked_tile(*tile):
            return spot, tile
        return slot_point, slot_tile

    def _crowd_penalty(self, side: str, point: pygame.Vector2, me: pygame.Vector2, others) -> float:
        """Cost for aiming at a side that a CLOSER fellow melee monster has
        already claimed (the closest one keeps it, ties broken by id)."""
        penalty = 0.0
        my_d = (point - me).length_squared()
        for o in others:
            if o is self or not isinstance(o, MeleeMonster):
                continue
            if o.dying or not o.is_aggroed or o._slot_side != side:
                continue
            if o.eff_target() is not self.eff_target():
                continue     # it is lining up on someone else, not queueing for my target
            their_d = (point - pygame.Vector2(o.rect.center)).length_squared()
            if their_d < my_d or (their_d == my_d and id(o) < id(self)):
                penalty += self.SLOT_CROWD_PENALTY_TILES * self.tile_size
        return penalty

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