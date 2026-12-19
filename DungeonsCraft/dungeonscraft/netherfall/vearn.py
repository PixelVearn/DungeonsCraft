"""
vearn.py -- Vearn, King of Netherfall (the "dragon").  Beat him to open the way home.

Stats (the player has 10 HP):
    HP 150          an iron sword hits for 4  ->  ~38 hits
    melee swing     4 damage, big reach, and the burning sword sets you alight
                    (0.22 s wind-up, then the hit; the gap between swings is short and gets
                    shorter in phases 2 and 3)
    hellfire orb    3 damage + burning   (phase 1: 1 orb, phase 2: 3-fan, phase 3: 5-fan + faster)
    eruption        4 damage + burning   a red circle warns ~1.1 s before the fire pillar (3/5/7 pillars)
    ground slam     3 damage + knockback a red circle warns 0.9 s, only if you stand next to him
    summon sigil    magma slimes (phase 2+)
    shadow step     blink to a safe spot when the player gets in his face (all phases, shorter
                    cooldown in later phases)
Phases change at 66% and 33% HP: he roars, summons, and from phase 3 he is faster and casts quicker.

AI (strategic rather than a sword rusher):
    * He holds a preferred range and circles the player instead of walking into sword range.
      The sword is a punish for stepping into his reach, not his way of travelling.
    * Orbs are aimed with a lead on the player's current velocity (more accurate in later phases).
    * Eruptions are aimed at the player's predicted position and ringed around it to cut off
      the obvious sideways dodge; the ring tightens and fills in as the phases progress.
    * Summons appear on the player-facing side of him, and in phase 3 one sigil is placed
      behind the player to pincer them.
    * Shadow step gets him out of melee and sets up an immediate follow-up cast.

Art:    assets/boss/Vearn/{move,attack,cast,death}  and  Vearn_spells/*
Sounds: assets/sound/sound vearn/*.wav  (played by game_panel from `self.sound_events`)
"""
from __future__ import annotations

import math
import random
from pathlib import Path

import pygame

from dungeonscraft.core.image_loader import load_frames
from dungeonscraft.entities.melee_monster import MeleeMonster
from dungeonscraft.entities.monster import MOVE_DIRECTION_ORDER
from dungeonscraft.netherfall.constants import VEARN_MAX_HP
from dungeonscraft.rendering import combat_fx

SPRITE_UPSCALE = 1          # 1 = Vearn is drawn at his real 16x16 art size, like every other mob (was 2 = 32x32)

# --- damage table ---------------------------------------------------------------------------
DMG_MELEE = 4
DMG_ORB = 3
DMG_ERUPTION = 4
DMG_SLAM = 3
BURN_ORB = 3.0
BURN_ERUPTION = 3.0

# --- strategic movement / casting tuning (tiles, seconds) -------------------------------------
# Preferred distance from the player by phase: he orbits here and casts, instead of running in.
PREFERRED_RANGE = {1: 4.6, 2: 4.0, 3: 3.3}
# Closer than this he backs away / slides sideways out of sword range.
TOO_CLOSE_RANGE = {1: 1.9, 2: 2.1, 3: 2.4}
# How strongly orbs lead the player's movement (0 = aim at where they are now).
ORB_LEAD = {1: 0.45, 2: 0.65, 3: 0.85}
# Shadow step: trigger distance, cooldown and landing distance from the player.
BLINK_TRIGGER = {1: 1.8, 2: 2.1, 3: 2.4}
BLINK_COOLDOWN = {1: 8.5, 2: 6.0, 3: 4.2}
BLINK_LANDING = {1: 4.5, 2: 4.4, 3: 4.2}
BLINK_VFX_S = 0.36


class _Spells:
    """Frames of every spell, loaded once per scale."""
    _cache: dict = {}

    @classmethod
    def get(cls, folder: Path, tile_size: int):
        key = (str(folder), tile_size)
        got = cls._cache.get(key)
        if got is None:
            k = max(1, tile_size // 16)           # the sprites are 16 px = 1 tile

            def frames(name, n):
                return load_frames(folder, name + "_{}.png", range(1, n + 1), k)
            got = cls._cache[key] = {
                "orb": frames("hellfire_orb", 4), "impact": frames("hellfire_impact", 4),
                "warn": frames("eruption_warning", 2), "pillar": frames("eruption_pillar", 5),
                "wave": frames("shockwave", 4), "sigil": frames("summon_sigil", 6),
            }
        return got


class Vearn(MeleeMonster):
    SPRITE_NAME = "Vearn"
    is_boss = True
    persistent = True            # never despawned by the distance rules
    fire_immune = True
    TARGETS_ELVES = False

    DIRECTIONAL_MOVE = True
    MOVE_FRAME_COUNT = 12
    DEATH_FRAME_COUNT = 9
    DEATH_FRAME_TIME = 0.28
    DEATH_FADE_TIME = 1.2
    FLIP_DEATH_WHEN_LEFT = False
    # The death art is a 32x32 canvas while he walks on 16x16 frames; the standing pose sits at
    # (8, 11) inside it (verified pixel-for-pixel against Vearn_moves1). With this anchor he dies
    # on the exact spot his solid body was standing on, instead of sliding half a tile.
    DEATH_BODY_OFFSET = (8, 11)

    MAX_HP = VEARN_MAX_HP
    SPEED = 46
    AGGRO_TILES = 14
    HITBOX_TILES = (0.45, 0.30)      # same solid body as the player and other humans
    LOOT_CHANCE = 0.0
    DROPS = ()

    ATTACK_DAMAGE = DMG_MELEE
    # The swing itself keeps its readable wind-up -> strike -> recovery animation.  The faster
    # pace comes from the short cooldown (and from it shrinking further in later phases).
    ATTACK_FRAME_TIMES = (0.22, 0.10, 0.18)   # wind-up, STRIKE (the damage frame), recovery
    ATTACK_COOLDOWN = 0.55                     # pause after a swing before the next one
    ATTACK_REACH_TILES = 1.4                   # same reach as the player's own sword swing
    ATTACK_ARC_DEGREES = 95.0
    IGNITE_SECONDS = 3.0                       # a sword hit sets the player on fire (same as the orbs)

    HP_BAR_NAME = "Vearn, King of Netherfall"

    # Normal mobs flinch by borrowing the first frames of their DEATH art.  Vearn's death frames are big
    # 32x32 "collapsing" sprites, so every hit looked like he started dying -- he gets no flinch frames:
    # he keeps his walk / attack sprite and just takes the knockback + hit particles.
    HURT_FRAMES = ()

    # ── sprites ──────────────────────────────────────────────────────────────────────────
    def _load_sprites(self) -> None:
        k = max(1, self.scale) * SPRITE_UPSCALE
        base = Path(self.assets_dir).parent / "boss" / "Vearn"
        move = load_frames(base / "move", "Vearn_moves{}.png", range(1, 13), k)
        self.frames = {d: move[i * 3:(i + 1) * 3] for i, d in enumerate(MOVE_DIRECTION_ORDER)}
        self.death_frames = load_frames(base / "death", "Vearn_death{}.png", range(1, 10), k)
        du = load_frames(base / "attack", "Vearn_att_d&u{}.png", range(1, 7), k)
        lr = load_frames(base / "attack", "Vearn_att_l&r{}.png", range(1, 7), k)
        self.attack_frames = {"down": du[0:3], "up": du[3:6], "left": lr[0:3], "right": lr[3:6]}
        cast = load_frames(base / "cast", "Vearn_cast{}.png", range(1, 17), k)
        self.cast_frames = {d: cast[i * 4:(i + 1) * 4] for i, d in enumerate(MOVE_DIRECTION_ORDER)}
        self._base_size = self.frames["down"][0].get_size()
        # Death frames are 32x32 while the walk frames are 16x16: keep the standing pose inside
        # them exactly where the walk sprite stands (see DEATH_BODY_OFFSET / Monster._sprite_pos).
        self._death_body_offset = tuple(v * k for v in self.DEATH_BODY_OFFSET)
        self._spell_art = _Spells.get(base / "Vearn_spells", self.tile_size)

    def __init__(self, pos_px, tile_size, assets_dir, scale=1, max_hp=None, aggro_tiles=None):
        # state that _load_sprites / base __init__ may touch must exist first
        self.phase = 1
        self.casting: dict | None = None
        self.orbs: list = []
        self.pillars: list = []
        self.sigils: list = []
        self.waves: list = []
        self.player_hits: list = []        # [(damage, burn_seconds, (x, y), knockback)] -> game_panel
        self.sound_events: list = []       # [(name, x, y)] -> game_panel
        self.pending_summons: list = []    # [("magma_slime", x, y)] -> game_panel
        self.alive_minions = 0             # set by game_panel
        self.engaged = False
        self.home_px: tuple | None = None  # centre of the arena (set by game_panel every frame)
        self.arena_radius_px = 0.0
        self.defeated_reported = False
        # smooth boss-bar state (see draw_hud)
        self._bar_fill = None          # eased fill fraction that is drawn
        self._bar_trail = None         # pale "damage taken" chunk that drains a moment later
        self._bar_hold = 0.0
        self._bar_target_prev = None
        self._bar_alpha = 0.0
        self._bar_ms = None
        self._bar_phase_col = None
        self._spell_cd = 1.8
        self._summon_cd = 6.0
        self._clock = 0.0
        self._blocked = None
        # strategic AI state
        self.blinks: list = []             # shadow-step bursts: [{"x", "y", "t"}]
        self._blink_cd = 2.5
        self._last_spell: str | None = None
        self._player_prev = None           # last frame's player centre (for velocity)
        self._player_vel = pygame.Vector2(0, 0)
        self._strafe_dir = 1.0             # -1..1, eases through 0 when switching orbit side
        self._strafe_target = 1.0
        self._strafe_flip_t = random.uniform(1.8, 3.2)
        self._look_angle: float | None = None
        # collision steering: a detour is committed for a moment instead of flipping every frame
        self._avoid_t = 0.0
        self._avoid_dir = pygame.Vector2(0, 0)
        self._avoid_side = 1.0
        self._path_mode = False
        self._colliders_fn = None
        super().__init__(pos_px, tile_size, assets_dir, scale, max_hp, aggro_tiles)
        self.attack_damage = DMG_MELEE
        self.leash_radius_px = 10 ** 6

    # ── helpers ──────────────────────────────────────────────────────────────────────────
    @property
    def hp_fraction(self) -> float:
        return self.hp / max(1, self.max_hp)

    def _snd(self, name, at=True):
        x, y = (self.rect.centerx, self.rect.centery) if at else (None, None)
        self.sound_events.append((name, x, y))

    def _on_death(self) -> None:
        super()._on_death()
        self.casting = None
        self.orbs.clear(); self.pillars.clear(); self.sigils.clear(); self.waves.clear()
        self.blinks.clear()
        self._snd("demon_king_death", at=False)

    def _is_busy(self) -> bool:
        return self.attacking or self.casting is not None

    def _start_attack(self, angle: float) -> None:
        """Vearn attacks again sooner than any other melee mob, and later phases shorten the
        gap further.  The swing animation itself stays at the base speed: the cooldown is
        derived from the class default each time, so the phase multipliers never compound."""
        mult = 1.35 if self.phase >= 3 else (1.15 if self.phase == 2 else 1.0)
        self.ATTACK_COOLDOWN = type(self).ATTACK_COOLDOWN / mult
        # His own sword-fire whoosh replaces the generic "swing" sound game_panel plays.
        self._swing_snd_done = True
        self._snd("demon_king_sword_swing")
        super()._start_attack(angle)

    def _update_aggro(self, dt, dist, my_tile, player_tile, is_blocked_tile) -> None:
        self.is_aggroed = self.engaged

    def take_damage(self, amount, attacker=None):
        before = self.phase
        landed = super().take_damage(amount, attacker)
        if landed:
            self._snd("demon_king_hurt")
            if not self.dying:
                f = self.hp_fraction
                self.phase = 3 if f <= 0.33 else (2 if f <= 0.66 else 1)
                if self.phase > before:
                    self._snd("demon_king_roar", at=False)
                    self._summon_cd = 0.0
                    self._spell_cd = min(self._spell_cd, 0.6)
                    self._blink_cd = min(self._blink_cd, 1.0)
        return landed

    def _px_per_tile(self) -> float:
        return float(self.tile_size)

    # ── casting ──────────────────────────────────────────────────────────────────────────
    CAST_TIME = {"orb": 0.9, "eruption": 1.0, "slam": 1.1, "summon": 1.3}

    def _choose_spell(self, dist_tiles: float) -> str:
        """Pick a spell that fits the current spacing and phase (never purely random).
        Close = slam/punish; mid/far = lead orbs and zone with eruptions; summon when the
        field is empty and the player isn't already in his face.  A spell he just used is
        strongly discouraged so he chains different tools instead of repeating one."""
        p = self.phase
        w: dict[str, float] = {}
        if dist_tiles <= 2.4:
            w["slam"] = 72.0
            w["eruption"] = 22.0
            w["orb"] = 6.0
        elif dist_tiles <= 3.6:
            w["slam"] = 22.0 if p >= 2 else 14.0
            w["orb"] = 40.0
            w["eruption"] = 38.0
        else:
            w["orb"] = 45.0 + (8.0 if p == 3 else 0.0)
            w["eruption"] = 36.0
        if p >= 2 and dist_tiles > 2.6 and self.alive_minions < 4 and self._summon_cd <= 0:
            if self.alive_minions == 0:
                w["summon"] = 62.0
            elif self.alive_minions < 2:
                w["summon"] = 34.0
            else:
                w["summon"] = 16.0
            if p == 3:
                w["summon"] *= 1.25
        if self._last_spell in w and len(w) > 1:
            w[self._last_spell] *= 0.22
        total = sum(w.values())
        r = random.uniform(0, total)
        for name, weight in w.items():
            r -= weight
            if r <= 0:
                return name
        return "orb"

    def _lead_target(self, player_rect: pygame.Rect, speed_px: float) -> tuple[float, float]:
        """Where to aim a projectile so it meets a moving player (clamped and phase-scaled)."""
        tx, ty = player_rect.center
        dx, dy = tx - self.rect.centerx, ty - self.rect.centery
        travel = math.hypot(dx, dy) / max(1.0, speed_px)
        lead = self._player_vel * (travel * ORB_LEAD.get(self.phase, 0.65))
        cap = self.tile_size * 3.2
        if lead.length() > cap:
            lead.scale_to_length(cap)
        return tx + lead.x, ty + lead.y

    def _clamp_arena_point(self, x: float, y: float) -> tuple[float, float]:
        """Keep spell targets on the sanctum floor (inside the seal and off blocked tiles)."""
        ts = self.tile_size
        if self.home_px is not None and self.arena_radius_px > 0:
            hx, hy = self.home_px
            rmax = max(ts, self.arena_radius_px - ts * 0.35)
            dx, dy = x - hx, y - hy
            d = math.hypot(dx, dy)
            if d > rmax:
                k = rmax / d
                x, y = hx + dx * k, hy + dy * k
        if self._blocked is not None:
            for _ in range(3):
                if not self._blocked(int(x // ts), int(y // ts)):
                    break
                if self.home_px is None:
                    break
                hx, hy = self.home_px
                vx, vy = hx - x, hy - y
                d = math.hypot(vx, vy)
                if d < 1e-6:
                    break
                x += vx / d * ts * 0.65
                y += vy / d * ts * 0.65
        return x, y

    def _begin_cast(self, kind: str, player_rect: pygame.Rect) -> None:
        ts = self.tile_size
        self._last_spell = kind
        if kind == "orb":
            orb_speed = ts * (5.2 if self.phase < 3 else 6.4)
            tx, ty = self._lead_target(player_rect, orb_speed)
        else:
            tx, ty = player_rect.center
        aim = math.atan2(ty - self.rect.centery, tx - self.rect.centerx)
        self._face_angle(aim)
        self._look_angle = aim
        dur = self.CAST_TIME[kind] * (0.8 if self.phase == 3 else 1.0)
        self.casting = {"kind": kind, "t": 0.0, "dur": dur, "aim": aim, "done": False,
                        "target": (tx, ty)}
        self._path = []
        self._snd("demon_king_charge")
        if kind == "eruption":
            n = {1: 3, 2: 5, 3: 7}[self.phase]
            current = pygame.Vector2(player_rect.center)
            # Predict the player's position at the moment the pillars erupt, then ring the
            # predicted spot to cover the sideways dodge.  Later phases predict further and
            # use a tighter, more complete ring.
            factor = {1: 0.55, 2: 0.75, 3: 0.92}[self.phase]
            pred = current + self._player_vel * (dur * factor * 0.72)
            cap = ts * {1: 2.2, 2: 2.8, 3: 3.4}[self.phase]
            delta = pred - current
            if delta.length() > cap:
                pred = current + delta.normalize() * cap
            pred = pygame.Vector2(*self._clamp_arena_point(pred.x, pred.y))
            spots = [(pred.x, pred.y)]
            if len(spots) < n and (current - pred).length() > ts * 0.55:
                cx, cy = self._clamp_arena_point(current.x, current.y)
                spots.append((cx, cy))
            remaining = n - len(spots)
            if remaining > 0:
                if self._player_vel.length() >= ts * 0.6:
                    base_ang = math.atan2(self._player_vel.y, self._player_vel.x) + math.pi / 2
                else:
                    base_ang = random.uniform(0, math.tau)
                base_ang += random.uniform(-0.18, 0.18)
                ring_r = ts * {1: 1.45, 2: 1.35, 3: 1.22}[self.phase]
                for i in range(remaining):
                    ang = base_ang + i * math.tau / remaining
                    rr = ring_r * random.uniform(0.9, 1.12)
                    px, py = self._clamp_arena_point(pred.x + math.cos(ang) * rr,
                                                     pred.y + math.sin(ang) * rr)
                    spots.append((px, py))
            for px, py in spots:
                self.pillars.append({"x": px, "y": py, "t": -dur - 0.08 * random.random(),
                                     "hit": False})
            self._snd("eruption_warning")
        elif kind == "summon":
            n = 2 if self.phase == 2 else 3
            toward = math.atan2(player_rect.centery - self.rect.centery,
                                player_rect.centerx - self.rect.centerx)
            for k in range(n):
                if self.phase >= 3 and k == n - 1:
                    # the extra phase-3 sigil lands behind the player to cut off their retreat
                    a = toward + math.pi + random.uniform(-0.9, 0.9)
                    r = random.uniform(2.4, 3.0) * ts
                    sx = player_rect.centerx + math.cos(a) * r
                    sy = player_rect.centery + math.sin(a) * r
                else:
                    a = toward + (k - (n - 1) / 2.0) * 0.95 + random.uniform(-0.2, 0.2)
                    r = random.uniform(2.1, 3.1) * ts
                    sx = self.rect.centerx + math.cos(a) * r
                    sy = self.rect.centery + math.sin(a) * r
                sx, sy = self._clamp_arena_point(sx, sy)
                self.sigils.append({"x": sx, "y": sy, "t": -0.3 * k, "spawned": False})
            self._snd("summon_sigil")
            self._summon_cd = 12.0 if self.phase == 2 else 9.0

    def _release(self, c: dict) -> None:
        kind, ts = c["kind"], self.tile_size
        self._snd("demon_king_cast_release")
        if kind == "orb":
            n = {1: 1, 2: 3, 3: 5}[self.phase]
            spread = math.radians(16)
            for i in range(n):
                a = c["aim"] + (i - (n - 1) / 2) * spread
                speed = ts * (5.2 if self.phase < 3 else 6.4)
                self.orbs.append({"x": float(self.rect.centerx), "y": float(self.rect.centery - ts * 0.4),
                                  "vx": math.cos(a) * speed, "vy": math.sin(a) * speed, "life": 3.2,
                                  "t": 0.0, "dead": 0.0})
            self._snd("hellfire_orb_launch")
        elif kind == "slam":
            self.waves.append({"x": self.rect.centerx, "y": self.rect.centery, "t": 0.0, "hit": False})
            self._snd("shockwave")
        # eruption / summon were armed at the start of the cast and play out on their own

    def _tick_cast(self, dt: float) -> None:
        c = self.casting
        c["t"] += dt
        if not c["done"] and c["t"] >= c["dur"] * 0.72:
            c["done"] = True
            self._release(c)
        if c["t"] >= c["dur"]:
            self.casting = None
            self._spell_cd = random.uniform(1.8, 3.2) * (0.7 if self.phase == 3 else 1.0)

    def _cast_frame(self):
        c = self.casting
        frames = self.cast_frames[self.direction]
        f = c["t"] / c["dur"]
        return frames[0 if f < 0.35 else 1 if f < 0.72 else 2 if f < 0.86 else 3]

    def _current_frame(self):
        if self.casting is not None and not self.dying:
            return self._cast_frame(), None
        return super()._current_frame()

    # ── per-frame update ─────────────────────────────────────────────────────────────────
    def _track_player(self, dt: float, player_rect: pygame.Rect) -> None:
        """Remember the player's smoothed velocity so spells can lead their target."""
        cur = pygame.Vector2(player_rect.center)
        if self._player_prev is None or dt <= 0:
            self._player_prev = cur
            return
        step = cur - self._player_prev
        if step.length() > self.tile_size * 8:          # viewport slide / respawn: not movement
            self._player_vel.update(0.0, 0.0)
        else:
            inst = step / dt
            k = 1.0 - math.exp(-12.0 * dt)
            self._player_vel += (inst - self._player_vel) * k
        self._player_prev = cur

    def update(self, dt, player_rect, colliders_for_rect, tile_w, tile_h, is_blocked_tile,
               other_monster_rects=(), reachable_check=None, other_monsters=()):
        self._clock += dt
        self._blocked = is_blocked_tile
        self._colliders_fn = colliders_for_rect
        if self.dying:
            self._tick_spells(dt, player_rect)
            return super().update(dt, player_rect, colliders_for_rect, tile_w, tile_h, is_blocked_tile,
                                  other_monster_rects, reachable_check, other_monsters)
        self._track_player(dt, player_rect)
        self.speed = self.SPEED * max(1, self.scale) * (1.3 if self.phase == 3 else 1.0)
        dist_tiles = math.hypot(player_rect.centerx - self.rect.centerx,
                                player_rect.centery - self.rect.centery) / self.tile_size
        self.engaged = dist_tiles <= self.AGGRO_TILES
        if self._spell_cd > 0:
            self._spell_cd -= dt
        if self._summon_cd > 0:
            self._summon_cd -= dt
        if self._blink_cd > 0:
            self._blink_cd -= dt
        if self.casting is not None:
            self._tick_cast(dt)
        elif (self.engaged and not self.attacking and self._spell_cd <= 0
              and self._knock_t <= 0):
            self._begin_cast(self._choose_spell(dist_tiles), player_rect)
        elif (self.engaged and self._blink_cd <= 0 and not self._is_busy()
              and self._knock_t <= 0 and dist_tiles <= BLINK_TRIGGER[self.phase]):
            self._blink_away(player_rect, tile_w, tile_h, is_blocked_tile,
                             colliders_for_rect, reachable_check)
        super().update(dt, player_rect, colliders_for_rect, tile_w, tile_h, is_blocked_tile,
                       other_monster_rects, reachable_check, other_monsters)
        self._keep_in_arena()
        self._tick_spells(dt, player_rect)

    # ── strategic movement (replaces MeleeMonster's walk-into-the-player chase) ───────────
    def _face_movement(self, move: pygame.Vector2) -> None:
        """Keep facing the player while circling so his casts and sword stay aimed at them."""
        if self.engaged and self._look_angle is not None:
            self._face_angle(self._look_angle)
            return
        super()._face_movement(move)

    def _chase(self, dt, player_rect, to_player, dist, tile_w, tile_h,
               is_blocked_tile, reachable_check, other_monsters) -> pygame.Vector2:
        ts = self.tile_size
        if dist <= 1e-6 or to_player.length_squared() <= 0:
            return pygame.Vector2(0, 0)
        me = pygame.Vector2(self.rect.center)
        tc = pygame.Vector2(player_rect.center)
        aim = math.atan2(to_player.y, to_player.x)
        self._look_angle = aim

        p_tile = (max(0, min(tile_w - 1, player_rect.centerx // ts)),
                  max(0, min(tile_h - 1, player_rect.centery // ts)))
        los = self._sight_clear(me.x, me.y, tc.x, tc.y, is_blocked_tile)

        # Sword: a close-range punish, not his travel method.
        if los and self._can_strike(player_rect, aim) and self._attack_cd_t <= 0:
            self._face_angle(aim)
            self._path = []
            self._avoid_t = 0.0
            self._path_mode = False
            self._start_attack(aim)
            return pygame.Vector2(0, 0)

        if self._path_mode:
            self._path_mode = False
            self._path = []
            self._last_goal = None
            self._avoid_t = 0.0

        away = me - tc
        away_u = away.normalize() if away.length_squared() > 0 else -to_player.normalize()
        dist_tiles = dist / ts
        want = PREFERRED_RANGE[self.phase]
        too_close = TOO_CLOSE_RANGE[self.phase]

        # Radial: positive = back away from the player, negative = close in.  It is a smooth
        # function of the range error with no sign jumps: a jump at a band edge made him
        # bounce back and forth around the preferred distance every frame.
        err = dist_tiles - want                       # <0 too close, >0 too far
        if err < 0.0:
            radial = min(1.5, (-err) * 0.85)
        else:
            radial = -min(1.0, err * 0.55)
        if dist_tiles < too_close:
            radial += min(0.8, (too_close - dist_tiles) * 0.8)

        # Strafe less when right in his face or far away, strongest while circling at range.
        if dist_tiles <= want + 0.3:
            tangent_w = 0.82
        else:
            tangent_w = max(0.0, 0.82 * (1.0 - (dist_tiles - (want + 0.3)) / 2.0))
        if dist_tiles < too_close:
            tangent_w = min(tangent_w, 0.45)

        # Ease the orbit direction through zero on a flip instead of snapping 180 degrees.
        self._strafe_flip_t -= dt
        if self._strafe_flip_t <= 0:
            self._strafe_target = -self._strafe_target
            self._strafe_flip_t = self._rng.uniform(2.2, 4.0)
        step = 4.5 * dt
        if self._strafe_dir < self._strafe_target:
            self._strafe_dir = min(self._strafe_target, self._strafe_dir + step)
        elif self._strafe_dir > self._strafe_target:
            self._strafe_dir = max(self._strafe_target, self._strafe_dir - step)
        tangent = pygame.Vector2(-away_u.y, away_u.x) * self._strafe_dir
        move = away_u * radial + tangent * tangent_w

        # Stay off the sealed wall: lean back toward the arena centre near the edge.
        if self.home_px is not None and self.arena_radius_px > 0:
            hx, hy = self.home_px
            hd = math.hypot(me.x - hx, me.y - hy)
            edge = self.arena_radius_px * 0.72
            if hd > edge:
                inward = pygame.Vector2(hx - me.x, hy - me.y)
                if inward.length_squared() > 0:
                    f = min(1.0, (hd - edge) / max(1.0, self.arena_radius_px - edge)) * 1.6
                    move += inward.normalize() * f

        if move.length_squared() <= 1e-6:
            return pygame.Vector2(0, 0)
        move = move.normalize()

        # Collision steering with commitment/hysteresis.  Without this, a wall or pillar
        # flips the wanted direction every frame (the "vibrating on collision" glitch):
        # once a detour is picked it is followed for a beat, and while it stays blocked we
        # keep turning the SAME way round the obstacle instead of trying both sides.
        lookahead = ts * 0.42
        if self._avoid_t > 0 and self._avoid_dir.length_squared() > 0:
            # Re-check physical clearance while a detour is committed.
            if self._dir_clear(self._avoid_dir, lookahead):
                self._avoid_t -= dt
                if self._avoid_t > 0:
                    return self._avoid_dir
            else:
                # Drifted into the obstacle: keep bending round it in the SAME turn direction
                # instead of picking a fresh detour that can flip to the other side.
                bent = self._bend_around(self._avoid_dir, lookahead)
                if bent is not None:
                    self._avoid_dir = bent
                    self._avoid_t = 0.35
                    return bent
                self._avoid_t = 0.0
        if not self._dir_clear(move, lookahead):
            detour = self._pick_detour(move, lookahead)
            if detour is not None:
                self._avoid_dir = detour
                self._avoid_t = 0.42
                return detour
            self._avoid_t = 0.2
            self._path_mode = True
            return self._follow_path_to(dt, p_tile, tile_w, tile_h, is_blocked_tile, reachable_check)
        return move

    def _bend_around(self, direction: pygame.Vector2, lookahead_px: float):
        """Turn `direction` further along the committed turning side until it is clear."""
        side = self._avoid_side
        for extra in (30, 60, 90, 120, 150):
            ang = side * math.radians(extra)
            c, s = math.cos(ang), math.sin(ang)
            cand = pygame.Vector2(direction.x * c - direction.y * s,
                                  direction.x * s + direction.y * c)
            if self._dir_clear(cand, lookahead_px):
                return cand
        return None

    def _dir_clear(self, direction: pygame.Vector2, lookahead_px: float) -> bool:
        """True if walking `direction` for the next lookahead keeps the body out of walls."""
        if direction.length_squared() <= 1e-9:
            return False
        la = max(2.0, lookahead_px)
        fn = self._colliders_fn
        dx, dy = direction.x * la, direction.y * la
        # check two sample points so a fast step cannot hop into a thin obstacle
        for frac in (0.55, 1.0):
            probe = self.rect.move(int(round(dx * frac)), int(round(dy * frac)))
            if fn is not None:
                if any(probe.colliderect(c) for c in fn(probe)):
                    return False
        if self._blocked is not None:
            ts = self.tile_size
            px = self.rect.centerx + dx
            py = self.rect.centery + dy
            tx, ty = int(px // ts), int(py // ts)
            if self._blocked(tx, ty):
                return False
        return True

    def _sight_clear(self, x0: float, y0: float, x1: float, y1: float,
                     is_blocked) -> bool:
        """Geometric line of sight between two pixel points (blocked tiles along the
        segment).  Unlike the tile-centre Bresenham/supercover test this changes
        continuously as he walks, so steering around a pillar corner can't flicker
        between 'visible' and 'hidden' every time a pixel crosses a tile edge."""
        ts = self.tile_size
        dx, dy = x1 - x0, y1 - y0
        dist = math.hypot(dx, dy)
        if dist < 1e-6:
            return True
        steps = max(1, int(dist / (ts * 0.2)))
        margin = ts * 0.2
        seen = set()
        for i in range(1, steps):
            t = i / steps
            px = x0 + dx * t
            py = y0 + dy * t
            x_lo, x_hi = int((px - margin) // ts), int((px + margin) // ts)
            y_lo, y_hi = int((py - margin) // ts), int((py + margin) // ts)
            for ty in range(y_lo, y_hi + 1):
                for tx in range(x_lo, x_hi + 1):
                    key = (tx, ty)
                    if key in seen:
                        continue
                    seen.add(key)
                    if is_blocked(tx, ty):
                        return False
        return True

    def _pick_detour(self, move: pygame.Vector2, lookahead_px: float):
        """Nearest clear heading around an obstacle, preferring one consistent turn side so
        he slides along walls/pillars instead of oscillating between the two sides."""
        side = self._avoid_side
        signed = []
        for d in (45, 90, 135, 180):
            signed.append(side * math.radians(d))
            signed.append(-side * math.radians(d))
        for ang in signed:
            c, s = math.cos(ang), math.sin(ang)
            cand = pygame.Vector2(move.x * c - move.y * s, move.x * s + move.y * c)
            if self._dir_clear(cand, lookahead_px):
                self._avoid_side = side if ang * side > 0 else -side
                return cand
        return None

    def _blink_away(self, player_rect, tile_w, tile_h, is_blocked_tile,
                    colliders_for_rect, reachable_check=None) -> bool:
        """Shadow step: when the player gets in his face, burst to a safe spot on the ring
        around them (inside the arena, off walls/pillars) and line up a quick follow-up cast."""
        ts = self.tile_size
        pc = pygame.Vector2(player_rect.center)
        me = pygame.Vector2(self.rect.center)
        my_tile = (int(self.rect.centerx) // ts, int(self.rect.centery) // ts)
        landing = BLINK_LANDING[self.phase]
        best = None
        for r_tiles in (landing, landing - 0.6, landing - 1.2):
            for i in range(16):
                ang = i * math.tau / 16 + self._rng.uniform(-0.09, 0.09)
                x = pc.x + math.cos(ang) * r_tiles * ts
                y = pc.y + math.sin(ang) * r_tiles * ts
                if self.home_px is not None and self.arena_radius_px > 0:
                    hd = math.hypot(x - self.home_px[0], y - self.home_px[1])
                    if hd > self.arena_radius_px * 0.9:
                        continue
                tx, ty = int(x // ts), int(y // ts)
                if not (0 <= tx < tile_w and 0 <= ty < tile_h):
                    continue
                if is_blocked_tile(tx, ty):
                    continue
                if reachable_check is not None and not reachable_check(my_tile, (tx, ty)):
                    continue
                cand = self.rect.copy()
                cand.center = (int(x), int(y))
                if any(cand.colliderect(c) for c in colliders_for_rect(cand)):
                    continue
                if cand.colliderect(player_rect):
                    continue
                score = math.hypot(x - me.x, y - me.y) / ts * 0.12
                if self.home_px is not None and self.arena_radius_px > 0:
                    score += (1.0 - hd / self.arena_radius_px) * 0.8
                score += self._rng.uniform(-0.12, 0.12)
                if best is None or score > best[0]:
                    best = (score, x, y)
            if best is not None:
                break
        if best is None:
            self._blink_cd = 0.5            # boxed in: try again shortly
            return False
        _, nx, ny = best
        ox, oy = self.rect.centerx, self.rect.centery
        self.rect.center = (int(nx), int(ny))
        self.pos.update(self.rect.topleft)
        self._path = []
        self._path_mode = False
        self._avoid_t = 0.0
        self._avoid_dir.update(0, 0)
        self._steer_anchor = pygame.Vector2(self.pos)
        self.blinks.append({"x": ox, "y": oy, "t": 0.0})
        self.blinks.append({"x": self.rect.centerx, "y": self.rect.centery, "t": 0.0})
        self._snd_at("hellfire_impact", ox, oy)
        self._snd("demon_king_charge")
        self._blink_cd = BLINK_COOLDOWN[self.phase] * self._rng.uniform(0.9, 1.15)
        self._spell_cd = min(self._spell_cd, 0.45)
        self._face_angle(math.atan2(player_rect.centery - self.rect.centery,
                                    player_rect.centerx - self.rect.centerx))
        return True

    # ── chunk changes (see GamePanel._shift_viewport / _thaw_or_freeze) ───────────────────
    def shift_world(self, dx: float, dy: float) -> None:
        """The viewport slid by (dx, dy) pixels (the player crossed a chunk border).  Vearn himself is moved
        like every monster; everything ELSE he keeps in screen coordinates has to slide with the grid, or
        the arena clamp drags him a whole chunk away and his fire lands where the arena USED to be."""
        if self.home_px is not None:
            self.home_px = (self.home_px[0] + dx, self.home_px[1] + dy)
        for lst in (self.orbs, self.pillars, self.waves, self.sigils, self.blinks):
            for e in lst:
                e["x"] += dx
                e["y"] += dy
        if self.casting is not None and self.casting.get("target") is not None:
            tx, ty = self.casting["target"]
            self.casting["target"] = (tx + dx, ty + dy)
        self._path = []                       # tile path / goals were in the old grid's coordinates
        for attr in ("_wander_target", "_last_goal", "_unreachable_goal"):
            if hasattr(self, attr):
                setattr(self, attr, None)

    def on_thaw(self) -> None:
        """Back in a loaded chunk after being frozen (or stashed while the player was on another level).
        His spells were in the coordinates of a view that no longer exists: drop them, forget the arena
        centre until game_panel sets it again, and give a short breather before the next cast."""
        self.casting = None
        self.orbs.clear(); self.pillars.clear(); self.waves.clear(); self.sigils.clear()
        self.blinks.clear()
        self.home_px = None
        self.engaged = False
        self._player_prev = None
        self._player_vel.update(0.0, 0.0)
        self._avoid_t = 0.0
        self._avoid_dir.update(0, 0)
        self._path_mode = False
        self._spell_cd = max(self._spell_cd, 1.5)
        self._blink_cd = max(self._blink_cd, 2.0)

    def _keep_in_arena(self) -> None:
        if not self.home_px or self.arena_radius_px <= 0:
            return
        hx, hy = self.home_px
        dx, dy = self.rect.centerx - hx, self.rect.centery - hy
        d = math.hypot(dx, dy)
        if d > self.arena_radius_px * 4:
            # Nowhere near the arena: the centre is stale (the view slid), not Vearn lost.  Clamping to it
            # would teleport him a whole chunk away -- wait for game_panel to hand over the fresh centre.
            self.home_px = None
            return
        if d > self.arena_radius_px:
            k = self.arena_radius_px / d
            nx, ny = hx + dx * k, hy + dy * k
            self.rect.center = (int(nx), int(ny))
            self.pos.update(self.rect.topleft)

    # ── spells in flight ─────────────────────────────────────────────────────────────────
    def _hit_player(self, dmg, burn, src, knock=False):
        self.player_hits.append((dmg, burn, src, knock))

    def _tick_spells(self, dt: float, player_rect: pygame.Rect) -> None:
        ts = self.tile_size
        art = self._spell_art
        # orbs
        for o in self.orbs:
            if o["dead"] > 0:
                o["dead"] += dt
                continue
            o["t"] += dt
            o["life"] -= dt
            o["x"] += o["vx"] * dt
            o["y"] += o["vy"] * dt
            hit = False
            if pygame.Rect(int(o["x"] - ts * 0.3), int(o["y"] - ts * 0.3), int(ts * 0.6), int(ts * 0.6)
                           ).colliderect(player_rect):
                self._hit_player(DMG_ORB, BURN_ORB, (o["x"], o["y"]))
                hit = True
            elif self._blocked is not None and self._blocked(int(o["x"] // ts), int(o["y"] // ts)):
                hit = True
            elif o["life"] <= 0:
                hit = True
            if hit:
                o["dead"] = 1e-6
                o["vx"] = o["vy"] = 0.0
                self._snd_at("hellfire_impact", o["x"], o["y"])
        self.orbs = [o for o in self.orbs if o["dead"] < 0.36]
        # eruption pillars: t < 0 = warning circle, then the fire
        for p in self.pillars:
            if p["t"] < 0 and p["t"] + dt >= 0:
                self._snd_at("eruption_pillar", p["x"], p["y"])
            p["t"] += dt
            if 0.09 <= p["t"] <= 0.36 and not p["hit"]:
                if math.hypot(player_rect.centerx - p["x"], player_rect.centery - p["y"]) <= ts * 0.8:
                    p["hit"] = True
                    self._hit_player(DMG_ERUPTION, BURN_ERUPTION, (p["x"], p["y"]))
        self.pillars = [p for p in self.pillars if p["t"] < 0.5]
        # ground slam
        for w in self.waves:
            w["t"] += dt
            r = w["t"] / 0.5 * 3.2 * ts
            if not w["hit"] and w["t"] > 0.04 and math.hypot(player_rect.centerx - w["x"],
                                                              player_rect.centery - w["y"]) <= r + ts * 0.3 \
                    and math.hypot(player_rect.centerx - w["x"], player_rect.centery - w["y"]) <= 3.2 * ts:
                w["hit"] = True
                self._hit_player(DMG_SLAM, 0.0, (w["x"], w["y"]), True)
        self.waves = [w for w in self.waves if w["t"] < 0.55]
        # summon sigils: the minions step out at the sigil's 5th frame
        for s in self.sigils:
            s["t"] += dt
            if s["t"] >= 0.72 and not s["spawned"]:
                s["spawned"] = True
                self.pending_summons.append(("magma_slime", s["x"], s["y"]))
        self.sigils = [s for s in self.sigils if s["t"] < 1.05]
        # shadow-step bursts
        for b in self.blinks:
            b["t"] += dt
        self.blinks = [b for b in self.blinks if b["t"] < BLINK_VFX_S]

    # ── fire on the sword ────────────────────────────────────────────────────────────────
    def _swing_progress(self) -> float:
        """0..1 through the damaging part of the sword swing (0 during the wind-up)."""
        windup = sum(self.ATTACK_FRAME_TIMES[:self.ATTACK_ACTIVE_FRAME])
        rest = max(1e-6, sum(self.ATTACK_FRAME_TIMES) - windup)
        return max(0.0, min(1.0, (self._attack_t - windup) / rest))

    def _snd_at(self, name, x, y):
        self.sound_events.append((name, x, y))

    # ── drawing ──────────────────────────────────────────────────────────────────────────
    def draw_ground_fx(self, screen: pygame.Surface, camera_offset) -> None:
        """Warning circles, sigils and the slam telegraph -- drawn UNDER the monsters."""
        ts, art = self.tile_size, self._spell_art
        cx, cy = int(camera_offset.x), int(camera_offset.y)
        if self.casting is not None and self.casting["kind"] == "slam":
            c = self.casting
            r = int(3.2 * ts)
            surf = pygame.Surface((r * 2, r * 2), pygame.SRCALPHA)
            a = int(40 + 90 * min(1.0, c["t"] / c["dur"]))
            pygame.draw.circle(surf, (220, 40, 20, a), (r, r), r)
            pygame.draw.circle(surf, (255, 140, 60, min(255, a + 80)), (r, r), r, max(2, ts // 10))
            screen.blit(surf, (self.rect.centerx - r - cx, self.rect.centery - r - cy))
        for p in self.pillars:
            if p["t"] < 0:
                img = art["warn"][int(self._clock * 6) % 2]
                big = pygame.transform.scale(img, (int(ts * 1.7), int(ts * 1.7)))
                screen.blit(big, (p["x"] - big.get_width() // 2 - cx, p["y"] - big.get_height() // 2 - cy))
        for s in self.sigils:
            if s["t"] >= 0:
                img = art["sigil"][min(5, int(s["t"] / 0.17))]
                big = pygame.transform.scale(img, (int(ts * 2.0), int(ts * 2.0)))
                screen.blit(big, (s["x"] - big.get_width() // 2 - cx, s["y"] - big.get_height() // 2 - cy))
        for b in self.blinks:
            if b["t"] >= 0:
                img = art["impact"][min(3, int(b["t"] / 0.09))]
                big = pygame.transform.scale(img, (int(ts * 1.8), int(ts * 1.8)))
                screen.blit(big, (b["x"] - big.get_width() // 2 - cx, b["y"] - big.get_height() // 2 - cy))

    def draw_air_fx(self, screen: pygame.Surface, camera_offset) -> None:
        """Orbs, pillars and the shockwave ring -- drawn OVER the monsters."""
        ts, art = self.tile_size, self._spell_art
        cx, cy = int(camera_offset.x), int(camera_offset.y)
        for p in self.pillars:
            if p["t"] >= 0:
                img = art["pillar"][min(4, int(p["t"] / 0.1))]
                img = pygame.transform.scale(img, (int(img.get_width() * 1.6), int(img.get_height() * 1.6)))
                screen.blit(img, (p["x"] - img.get_width() // 2 - cx, p["y"] - img.get_height() + ts * 0.5 - cy))
        for o in self.orbs:
            if o["dead"] > 0:
                img = art["impact"][min(3, int(o["dead"] / 0.09))]
            else:
                img = art["orb"][int(o["t"] * 12) % 4]
            screen.blit(img, (o["x"] - img.get_width() // 2 - cx, o["y"] - img.get_height() // 2 - cy))
        for w in self.waves:
            r = max(2, int(w["t"] / 0.5 * 3.2 * ts))
            img = pygame.transform.scale(art["wave"][min(3, int(w["t"] / 0.14))], (r * 2, r * 2))
            screen.blit(img, (w["x"] - r - cx, w["y"] - r - cy))

    def draw(self, screen, camera_offset):
        self._hp_bar_t = 0.0            # the big screen bar replaces the small floating one
        super().draw(screen, camera_offset)

    # ── boss bar ─────────────────────────────────────────────────────────────────────────
    BAR_TOP = 8                      # px from the top of the screen (Minecraft-style, top centre)

    def _bar_visible(self) -> bool:
        return self._bar_alpha > 0.01

    def _tick_bar(self) -> None:
        """Ease the bar toward the real HP with real elapsed time (frame-rate independent)."""
        now = pygame.time.get_ticks()
        dt = 0.0 if self._bar_ms is None else min(0.1, max(0.0, (now - self._bar_ms) / 1000.0))
        self._bar_ms = now
        target = max(0.0, min(1.0, self.hp_fraction))
        if self._bar_fill is None:                       # first frame: no sweep from zero
            self._bar_fill = self._bar_trail = self._bar_target_prev = target
        if target < self._bar_target_prev - 1e-6:        # just got hit: the trail waits, then drains
            self._bar_hold = 0.45
        self._bar_target_prev = target
        self._bar_fill += (target - self._bar_fill) * (1.0 - math.exp(-12.0 * dt))
        if abs(self._bar_fill - target) < 0.0005:
            self._bar_fill = target
        if self._bar_trail < self._bar_fill:
            self._bar_trail = self._bar_fill
        elif self._bar_hold > 0:
            self._bar_hold -= dt
        else:
            self._bar_trail += (self._bar_fill - self._bar_trail) * (1.0 - math.exp(-3.5 * dt))
        want = 1.0 if (self.engaged or self.dying) else 0.0
        step = dt * (4.0 if want > self._bar_alpha else 1.6)      # quick in, slow out
        self._bar_alpha = min(want, self._bar_alpha + step) if want > self._bar_alpha \
            else max(want, self._bar_alpha - step)
        # phase colour glides instead of snapping
        goal = (190, 40, 30) if self.phase == 1 else (230, 110, 20) if self.phase == 2 else (255, 60, 200)
        if self._bar_phase_col is None:
            self._bar_phase_col = goal
        else:
            k = 1.0 - math.exp(-6.0 * dt)
            self._bar_phase_col = tuple(c + (g - c) * k for c, g in zip(self._bar_phase_col, goal))

    def hud_height(self, screen: pygame.Surface, font=None) -> int:
        """Pixels the bar uses at the top of the screen (0 when hidden) -- toasts move below it."""
        if not self._bar_visible():
            return 0
        fh = (font.get_linesize() if font is not None else max(16, self.tile_size // 2))
        h = max(8, self.tile_size // 4)
        return int((self.BAR_TOP + fh + 2 + h + 10) * min(1.0, self._bar_alpha * 2))

    def draw_hud(self, screen: pygame.Surface, font=None) -> None:
        """Boss bar, top centre: name above, smooth fill, pale damage trail, phase ticks."""
        self._tick_bar()
        if not self._bar_visible():
            return
        if font is None:
            try:
                font = pygame.font.Font(None, max(16, self.tile_size // 2))
            except Exception:
                font = None
        sw = screen.get_width()
        w = max(120, min(int(sw * 0.5), self.tile_size * 14))
        h = max(8, self.tile_size // 4)
        name = font.render(self.HP_BAR_NAME, True, (255, 232, 214)) if font is not None else None
        name_h = name.get_height() + 2 if name is not None else 0
        pad = 3
        surf = pygame.Surface((w + pad * 2, name_h + h + pad * 2), pygame.SRCALPHA)
        by = name_h
        if name is not None:
            shadow = font.render(self.HP_BAR_NAME, True, (20, 6, 6))
            nx = (surf.get_width() - name.get_width()) // 2
            surf.blit(shadow, (nx + 1, 1))
            surf.blit(name, (nx, 0))
        bar = pygame.Rect(pad, by + pad, w, h)
        rad = max(2, h // 3)
        pygame.draw.rect(surf, (14, 5, 6, 235), bar.inflate(pad * 2, pad * 2), border_radius=rad + 2)   # frame
        pygame.draw.rect(surf, (58, 20, 22, 255), bar, border_radius=rad)                                  # empty
        col = tuple(int(c) for c in self._bar_phase_col)

        def fill_to(frac, color):
            fw = max(0.0, frac) * w
            full = int(fw)
            part = fw - full
            if full >= 1:
                pygame.draw.rect(surf, color, (bar.x, bar.y, full, h), border_radius=rad)
            if part > 0.02 and full < w:                       # sub-pixel leading edge: no stepping
                edge = pygame.Surface((1, h), pygame.SRCALPHA)
                edge.fill((*color, int(255 * part)))
                surf.blit(edge, (bar.x + full, bar.y))
        fill_to(self._bar_trail, (236, 214, 190))               # pale chunk that was just lost
        fill_to(self._bar_fill, col)
        # soft highlight on the upper third of the fill
        hl_w = int(self._bar_fill * w)
        if hl_w > 2:
            hl = pygame.Surface((hl_w, max(1, h // 3)), pygame.SRCALPHA)
            hl.fill((255, 255, 255, 55))
            surf.blit(hl, (bar.x, bar.y + 1))
        for t in (0.33, 0.66):
            x = bar.x + int(w * t)
            pygame.draw.line(surf, (14, 5, 6, 255), (x, bar.y), (x, bar.bottom - 1), 2)
        pygame.draw.rect(surf, (120, 70, 60, 255), bar, 1, border_radius=rad)
        surf.set_alpha(int(255 * min(1.0, self._bar_alpha)))
        screen.blit(surf, ((sw - surf.get_width()) // 2, self.BAR_TOP))