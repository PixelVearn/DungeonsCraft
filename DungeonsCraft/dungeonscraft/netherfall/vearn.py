"""
vearn.py -- Vearn, the Demon King of Netherfall (the "dragon").  Beat him to open the way home.

Stats (the player has 10 HP):
    HP 150          an iron sword hits for 4  ->  ~38 hits
    melee swing     4 damage, big reach
    hellfire orb    3 damage + burning   (phase 1: 1 orb, phase 2: 3-fan, phase 3: 5-fan + faster)
    eruption        4 damage + burning   a red circle warns ~1.1 s before the fire pillar (3/5/7 pillars)
    ground slam     3 damage + knockback a red circle warns 0.9 s, only if you stand next to him
    summon sigil    magma slimes (phase 2+)
Phases change at 66% and 33% HP: he roars, summons, and from phase 3 he is faster and casts quicker.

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

SPRITE_UPSCALE = 2          # Vearn is drawn 2x bigger than a normal mob (he is a boss)

# --- damage table ---------------------------------------------------------------------------
DMG_MELEE = 4
DMG_ORB = 3
DMG_ERUPTION = 4
DMG_SLAM = 3
BURN_ORB = 3.0
BURN_ERUPTION = 3.0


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

    MAX_HP = VEARN_MAX_HP
    SPEED = 46
    AGGRO_TILES = 14
    HITBOX_TILES = (0.9, 0.5)
    LOOT_CHANCE = 0.0
    DROPS = ()

    ATTACK_DAMAGE = DMG_MELEE
    ATTACK_FRAME_TIMES = (0.38, 0.14, 0.24)
    ATTACK_COOLDOWN = 1.1
    ATTACK_REACH_TILES = 1.35
    ATTACK_ARC_DEGREES = 95.0

    HP_BAR_NAME = "Vearn, the Demon King"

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
        self._spell_cd = 2.0
        self._summon_cd = 6.0
        self._clock = 0.0
        self._blocked = None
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
        self._snd("demon_king_death", at=False)

    def _is_busy(self) -> bool:
        return self.attacking or self.casting is not None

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
        return landed

    def _px_per_tile(self) -> float:
        return float(self.tile_size)

    # ── casting ──────────────────────────────────────────────────────────────────────────
    CAST_TIME = {"orb": 0.9, "eruption": 1.0, "slam": 1.1, "summon": 1.3}

    def _choose_spell(self, dist_tiles: float) -> str:
        if dist_tiles <= 2.8 and random.random() < 0.55:
            return "slam"
        pool = [("orb", 45), ("eruption", 35)]
        if self.phase >= 2 and self.alive_minions < 4 and self._summon_cd <= 0:
            pool.append(("summon", 30))
        total = sum(w for _, w in pool)
        r = random.uniform(0, total)
        for name, w in pool:
            r -= w
            if r <= 0:
                return name
        return "orb"

    def _begin_cast(self, kind: str, player_rect: pygame.Rect) -> None:
        aim = math.atan2(player_rect.centery - self.rect.centery, player_rect.centerx - self.rect.centerx)
        self._face_angle(aim)
        dur = self.CAST_TIME[kind] * (0.8 if self.phase == 3 else 1.0)
        self.casting = {"kind": kind, "t": 0.0, "dur": dur, "aim": aim, "done": False,
                        "target": player_rect.center}
        self._path = []
        self._snd("demon_king_charge")
        ts = self.tile_size
        if kind == "eruption":
            n = {1: 3, 2: 5, 3: 7}[self.phase]
            tx, ty = player_rect.center
            spots = [(tx, ty)]
            for _ in range(n - 1):
                a = random.uniform(0, math.tau)
                r = random.uniform(0.8, 3.4) * ts
                spots.append((tx + math.cos(a) * r, ty + math.sin(a) * r))
            for (px, py) in spots:
                self.pillars.append({"x": px, "y": py, "t": -dur - 0.1 * random.random(), "hit": False})
            self._snd("eruption_warning")
        elif kind == "summon":
            n = 2 if self.phase == 2 else 3
            for k in range(n):
                a = random.uniform(0, math.tau)
                r = random.uniform(2.2, 3.6) * ts
                self.sigils.append({"x": self.rect.centerx + math.cos(a) * r,
                                    "y": self.rect.centery + math.sin(a) * r, "t": -0.3 * k, "spawned": False})
            self._snd("summon_sigil")
            self._summon_cd = 12.0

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
    def update(self, dt, player_rect, colliders_for_rect, tile_w, tile_h, is_blocked_tile,
               other_monster_rects=(), reachable_check=None, other_monsters=()):
        self._clock += dt
        self._blocked = is_blocked_tile
        if self.dying:
            self._tick_spells(dt, player_rect)
            return super().update(dt, player_rect, colliders_for_rect, tile_w, tile_h, is_blocked_tile,
                                  other_monster_rects, reachable_check, other_monsters)
        self.speed = self.SPEED * max(1, self.scale) * (1.3 if self.phase == 3 else 1.0)
        dist_tiles = math.hypot(player_rect.centerx - self.rect.centerx,
                                player_rect.centery - self.rect.centery) / self.tile_size
        self.engaged = dist_tiles <= self.AGGRO_TILES
        if self._spell_cd > 0:
            self._spell_cd -= dt
        if self._summon_cd > 0:
            self._summon_cd -= dt
        if self.casting is not None:
            self._tick_cast(dt)
        elif (self.engaged and not self.attacking and self._spell_cd <= 0
              and self._knock_t <= 0 and self._attack_cd_t > 0.15):
            self._begin_cast(self._choose_spell(dist_tiles), player_rect)
        super().update(dt, player_rect, colliders_for_rect, tile_w, tile_h, is_blocked_tile,
                       other_monster_rects, reachable_check, other_monsters)
        self._keep_in_arena()
        self._tick_spells(dt, player_rect)

    def _keep_in_arena(self) -> None:
        if not self.home_px or self.arena_radius_px <= 0:
            return
        hx, hy = self.home_px
        dx, dy = self.rect.centerx - hx, self.rect.centery - hy
        d = math.hypot(dx, dy)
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
        super().draw(screen, camera_offset)

    def draw_hud(self, screen: pygame.Surface, font=None) -> None:
        """Big boss bar across the top of the screen while he is alive and the player is near."""
        if self.dying or not self.engaged:
            return
        w = int(screen.get_width() * 0.6)
        h = max(10, self.tile_size // 3)
        x = (screen.get_width() - w) // 2
        y = max(8, int(self.tile_size * 1.7))      # below the toast line
        pygame.draw.rect(screen, (20, 8, 8), (x - 3, y - 3, w + 6, h + 6))
        col = (190, 40, 30) if self.phase == 1 else (230, 110, 20) if self.phase == 2 else (255, 60, 200)
        pygame.draw.rect(screen, (60, 20, 20), (x, y, w, h))
        pygame.draw.rect(screen, col, (x, y, int(w * self.hp_fraction), h))
        for t in (0.33, 0.66):
            pygame.draw.line(screen, (20, 8, 8), (x + int(w * t), y), (x + int(w * t), y + h), 2)
        if font is None:
            try:
                font = pygame.font.Font(None, max(16, self.tile_size // 2))
            except Exception:
                font = None
        if font is not None:
            txt = font.render(self.HP_BAR_NAME, True, (255, 230, 210))
            screen.blit(txt, (x + (w - txt.get_width()) // 2, y + h + 4))
