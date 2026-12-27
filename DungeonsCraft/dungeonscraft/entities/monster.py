"""
monster.py
----------
Base class for every mob that roams the world with pathfinding AI
(Slime, Undead, Elf, ...).

A concrete monster only *describes itself* -- sprite folder, frame counts,
stats -- and overrides a few small hooks. Pathfinding, animation, the death
sequence and drawing all live here so they behave the same for every mob.

Sprite folder layout expected for a monster called "<name>":

    monster/<name>/move/<name><n>.png            walk frames
    monster/<name>/death/<name>_death<n>.png     death frames

(Melee monsters also have an attack/ folder -- see melee_monster.py.)

Walk strips that hold 12 frames are 4 directions x 3 frames, in this order:

    frames 1-3 = down,  4-6 = right,  7-9 = up,  10-12 = left

A strip with only a few frames (the slime's 3) is used for every direction.
"""
from __future__ import annotations

import math
import random
from pathlib import Path

import pygame

from dungeonscraft.gameplay import frost_fx
from dungeonscraft.core import combat
from dungeonscraft.core.image_loader import load_frames
from dungeonscraft.entities.entity import LivingEntity, hitbox_size
from dungeonscraft.entities import hurt_anim
from dungeonscraft.entities.pathfinding import astar, has_line_of_sight
from dungeonscraft.rendering.shadow import draw_shadow
from dungeonscraft.liquids import swim

# Order of the directions inside a directional (12-frame) walk strip.
MOVE_DIRECTION_ORDER = ("down", "right", "up", "left")


class _PlayerTarget:
    """Marker meaning 'the local player' wherever a monster's target (or the
    attacker that hurt it) can be either the player or another entity."""
    def __repr__(self) -> str:
        return "PLAYER"


PLAYER = _PlayerTarget()


class Monster(LivingEntity):
    """Mob with pathfinding AI -- base for Slime, Undead, Elf, etc."""

    entity_kind: str = "mob"

    # Extra loot dropped on death: a tuple of (item name, min count, max count). A subclass
    # sets its own, e.g. Undead -> bones, Slime -> slime balls (see
    # game_panel._try_spawn_monster_drops).
    DROPS: tuple = ()
    # Chance (0..1) that this monster ALSO gives the usual coin-or-potion drop (70% coin,
    # 30% potion). 1.0 = always, as every monster used to. A subclass whose own DROPS are
    # its main loot lowers it, e.g. the undead.
    LOOT_CHANCE: float = 1.0

    # The solid body is the same small FEET box as the player's (0.45 x 0.30 tile), bottom-anchored, so a
    # mob walking up to a wall stops with its feet at the wall and its head overlapping it -- the usual
    # top-down look. The taller box it had before (0.6 x 0.6) lives on as `hurt_rect`: that is what
    # the player's sword hits and what the mouse clicks, so hitting and clicking things feel
    # about as they did. (Mob-vs-mob and mob-vs-player fights stay foot box vs foot box.)
    HITBOX_TILES = (0.45, 0.30)
    HURTBOX_TILES = (0.6, 0.6)

    # ── Art (override in subclasses) ────────────────────────────────────
    SPRITE_NAME: str = ""            # folder + filename prefix inside monster/
    MOVE_FRAME_COUNT: int = 3        # number of files in move/
    DIRECTIONAL_MOVE: bool = False   # True: move/ is 4 directions x N frames
    DEATH_FRAME_COUNT: int = 4       # number of files in death/
    ALWAYS_ANIMATE: bool = False     # keep cycling walk frames while standing still
    ANIM_FRAME_TIME: float = 0.20    # seconds per walk frame
    # A walking mob keeps its walk cycle going through a standstill this short
    # (a path node being swapped, a repath, one blocked frame) instead of
    # snapping to the standing pose and restarting the cycle every time.
    WALK_ANIM_GRACE: float = 0.12
    # How much one axis must out-weigh the other before the mob turns to face
    # along it. Stops it flickering between e.g. "left" and "down" every frame
    # while it moves along a diagonal.
    FACING_SWITCH_RATIO: float = 1.35
    DEATH_FRAME_TIME: float = 0.15   # seconds per death frame
    DEATH_FADE_TIME: float = 0.60    # the old alpha fade, played AFTER the last death frame
    # 1-based death frames that are drawn WITHOUT a ground shadow (the slime
    # has burst into loose droplets on its last two frames).
    NO_SHADOW_DEATH_FRAMES: tuple = ()
    # The elf/undead death art topples to the right, so it is mirrored when the
    # mob dies facing left. Mobs with no real facing (slime) turn this off.
    FLIP_DEATH_WHEN_LEFT: bool = True
    # Some art also ships a native left-facing death set (the male noble: its hat
    # feather is asymmetric, so mirroring the right set puts the feather on the
    # wrong side). A subclass that fills this list gets it played as-is when dying
    # facing left, with no mirroring; up/down still use the right-facing set.
    death_frames_left: list | None = None
    # Some death art is drawn on a BIGGER canvas than the walk frames (Vearn's 32x32 collapse).
    # DEATH_BODY_OFFSET is where the walk-size BODY sits inside the FIRST death frame, in art
    # pixels at 1x -- Vearn's standing 16x16 pose is at (8, 11) of its 32x32 frame. When set, the
    # death animation is placed by that offset, so the mob dies on the exact spot it stood on
    # instead of jumping sideways/up by the extra canvas around the body. None = anchor bigger
    # frames by their `extend_dir`, like attack frames.
    DEATH_BODY_OFFSET: tuple | None = None

    # ── Stats (override in subclasses) ──────────────────────────────────
    MAX_HP: int = 3
    SPEED: float = 55                # pixels/sec at 1x display scale
    AGGRO_TILES: int = 7

    # While the player is invisible GamePanel sets this to the distance (px) inside
    # which mobs can still notice them (None = normal). Shared by every mob. Mobs that
    # already chase give up beyond STEALTH_LOSE_FACTOR x that distance.
    player_stealth_px: float | None = None
    STEALTH_LOSE_FACTOR: float = 1.75

    def _player_notice_px(self) -> float:
        """How far away this mob can spot the player right now."""
        s = Monster.player_stealth_px
        return self.aggro_radius_px if s is None else min(self.aggro_radius_px, s)

    def _player_hidden_from_chaser(self, dist: float) -> bool:
        """Invisible player and we are too far away to keep tracking them?"""
        s = Monster.player_stealth_px
        return s is not None and dist > s * self.STEALTH_LOSE_FACTOR

    # ── Targeting (modelled on Minecraft's targetSelector) ──────────────
    # A hostile mob owns ONE target at a time and picks it by priority:
    #   1 "revenge"  whoever hurt it (HurtByTargetGoal)
    #   2 "player"   the player, if in range with a clear line (NearestAttackable)
    #   3 "elf"      the nearest elf in range with a clear line
    # The priorities only decide who is picked when the mob has NO target. Once it
    # has one it sticks to the FIRST target: a scan never swaps it because someone
    # else wandered into range (that was the "changes target for no reason" bug).
    # It lets go only when the target dies, gets further than the leash radius
    # (Minecraft: follow range), stays out of sight for `lose_aggro_after` seconds
    # (Minecraft: 60 ticks = 3 s) -- or when something ELSE hurts it while the
    # current target has not (see notice_attacker).
    TARGETS_ELVES: bool = True       # Elf turns this off: elves keep their own player-only grudge AI
    ATTRACTS_MONSTERS: bool = False  # Elf turns this on: hostile mobs may target it
    TARGET_SCAN_INTERVAL: float = 0.25
    TARGET_PRIORITY = {"revenge": 1, "player": 2, "elf": 3}
    TOUCH_ATTACK_COOLDOWN: float = 0.8   # touch-damage mobs (slime) vs a non-player target
    # A target that can be SEEN but not REACHED (an elf behind a fence / closed door) is kept, but
    # once it has been unreachable this long the mob stops trying to path to it: it mills about
    # nearby instead of standing frozen, goes for it the moment a way opens, and may swap to any
    # other target it CAN reach (e.g. the player walking up to it).
    UNREACHABLE_TARGET_S: float = 0.6
    # Minecraft's land mobs give WATER a path cost of 8 (not a ban): they walk round a pond if a
    # dry route exists, and only wade in when that is the only way or the detour is longer than
    # that. Counted in tiles of extra walking. 0 = ignores water (e.g. a swimmer subclass).
    WATER_PATH_PENALTY: float = 8.0
    # Touch-damage mobs (slime) don't strike the instant they touch: on FIRST contact they
    # wind up for a random moment first, so a pack arriving together doesn't all hit in the
    # same frame (nothing is invincible any more -- every hit that is struck lands).
    TOUCH_WINDUP_S: tuple = (0.10, 0.35)
    # Hit reaction (core/combat.py): a landed hit "paralyses" the mob -- it can't START an attack
    # (melee swing or touch strike) for HIT_STUN_S, but it can still walk, so it keeps closing in.
    HIT_STUN_S: float = combat.HIT_STUN_MONSTER_S
    # Hit flinch: the first death frames (the recoil) played forward and back -- see hurt_anim.py.
    # Its length: None = derived from HIT_STUN_S (the stun minus a short recovery beat, see
    # combat.flinch_for_stun), so retuning a stun retunes its flinch. A number overrides it.
    HURT_FRAMES: tuple = hurt_anim.HURT_FRAMES
    HURT_ANIM_S: float | None = None
    # Optional dedicated flinch art. A subclass can ship its own strip next to move/ and
    # death/ -- e.g. monster/undead/stan/undead_stan1-2.png -- and the flinch then uses those
    # frames instead of borrowing the first death frames. Leave both empty (the default) to
    # keep the death frames.
    HURT_ART_FOLDER: str = ""
    HURT_ART_FRAME_COUNT: int = 0
    hurt_frames: list = []               # loaded in _load_sprites when HURT_ART_FOLDER is set
    HIT_PARTICLES: str = "hit"           # particles.PARTICLE_COLORS key for what flies off when hit
    # Optional glow carried with the mob while it lives (a LightKind tuple: radius_tiles,
    # brightness[, tint]), e.g. the magma slime's embers. None = no light. Read every frame by
    # GamePanel._active_light_sources.
    LIGHT: tuple | None = None

    # ── How this mob hurts the player ───────────────────────────────────
    # True  -> hurts just by touching the player (game_panel's touch check).
    # False -> only hurts through its own attack: game_panel asks
    #          consume_melee_hit() and applies `attack_damage` (see MeleeMonster).
    deals_touch_damage: bool = True
    attack_damage: int = 0

    def __init__(
        self,
        pos_px,
        tile_size: int,
        assets_dir: Path,
        scale: int = 1,
        max_hp: int | None = None,
        aggro_tiles: int | None = None,
    ):
        sprite_x, sprite_y = pos_px
        center_x = sprite_x + tile_size // 2
        center_y = sprite_y + tile_size // 2
        hb_w = int(tile_size * 0.6)
        hb_h = int(tile_size * 0.6)
        hitbox_x = center_x - hb_w // 2
        hitbox_y = center_y - hb_h // 2

        super().__init__(hitbox_x, hitbox_y, tile_size, scale,
                         max_hp=self.MAX_HP if max_hp is None else max_hp)

        if aggro_tiles is None:
            aggro_tiles = self.AGGRO_TILES

        self.assets_dir = assets_dir
        self.speed = self.SPEED * max(1, scale)
        self.aggro_radius_px = aggro_tiles * tile_size
        self.leash_radius_px = self.aggro_radius_px * 1.6
        self._aggro_tiles = aggro_tiles

        self.is_aggroed = False
        self._lost_sight_t = 0.0
        self.lose_aggro_after = 3.0

        # Current target: None, PLAYER, or another entity (an elf).
        self.target = None
        self.target_kind: str | None = None     # "revenge" | "player" | "elf"
        self._target_hurt_me = False            # has the CURRENT target ever hurt this mob?
        self._target_unseen_t = 0.0
        self._scan_t = random.uniform(0.0, self.TARGET_SCAN_INTERVAL)
        self._touch_cd_t = 0.0
        self._touch_contact = False             # was in strike range last time touch_strike_ready ran
        self._unreach_t = 0.0
        self._target_stalled = False            # target is seen but cannot be reached right now

        # Death sequence: the death frames play first, then the sprite fades
        # out with the old alpha animation. See dying_time / draw().
        self.dying = False
        self._dying_t = 0.0
        self.death_frame_time = self.DEATH_FRAME_TIME
        self.death_fade_time = self.DEATH_FADE_TIME
        # Scaled DEATH_BODY_OFFSET (see the class attribute); _load_sprites fills it in when the
        # class declares one. None = place the death frames by their extend direction as usual.
        self._death_body_offset = None

        self._anim_t = 0.0
        self._anim_i = 0
        self._idle_t = 0.0   # time since the mob last actually moved (see WALK_ANIM_GRACE)
        self.anim_frame_time = self.ANIM_FRAME_TIME

        # `_hit_t` = seconds since this mob was last hurt. It is NOT drawn any more (hits are
        # shown with particles, see hit_fx / ParticleSystem.spawn_hit); the despawn logic uses
        # it to keep a mob that is in a fight.
        self.hit_flash_time = 0.25
        self._hit_t = 0.0
        self.hit_fx: list = []                  # [(amount, attacker)] waiting for game_panel to spawn particles
        self._hurt_start_ms = None              # when the current hit flinch began (hurt_anim.py)

        self._hp_bar_visible_time = 2.5
        self._hp_bar_t = 0.0

        self._path = []
        self._repath_t = 0.0
        self.repath_interval = 0.40
        # How many tiles the player's goal tile needs to shift before
        # forcing an early repath ahead of the normal repath_interval
        # cadence — see the repath block below for why this exists
        # (without it, the interval throttle was effectively defeated
        # by ordinary player movement). Kept small enough that a real
        # direction change still gets reacted to promptly.
        self.GOAL_SHIFT_REPATH_THRESHOLD_TILES = 2
        self._last_goal = None
        # A confirmed-unreachable goal (see the repath block below) and
        # how much longer that confirmation is still valid for. A
        # sealed-off player (a door/wall closed between them and every
        # chasing monster) makes astar exhaust its ENTIRE reachable
        # search area every single time it's asked — measured at
        # ~15-20ms for one search on a realistic open-world viewport
        # size, and that's PER MONSTER, all landing in roughly the same
        # window since every aggroed monster repaths on the same
        # ~0.4s cadence. Remembering "this exact goal was just proven
        # unreachable" for a couple of seconds means the next several
        # repath cycles skip the expensive search entirely instead of
        # re-discovering the identical dead end over and over while the
        # standoff continues — without ever permanently giving up, so a
        # door opening or wall breaking still gets noticed promptly
        # once the cooldown lapses.
        self._unreachable_goal = None
        self._unreachable_goal_t = 0.0
        self.UNREACHABLE_GOAL_COOLDOWN_S = 1.5
        # How far (in tiles) the player's goal tile may drift from the
        # spot that was last proven unreachable while STILL counting as
        # "the same dead end" — see skip_due_to_known_unreachable below.
        # A player holed up in a sealed pocket is almost never standing
        # on one exact tile: placing the last block, mining, crafting,
        # just shuffling around all shift their tile by a step or two.
        # Matching the cached goal EXACTLY meant nearly any of that
        # ordinary movement missed the cache and paid for the full
        # expensive search again, which is why sealing yourself in was
        # only partly cheaper after the first pass, not fully fixed.
        self.UNREACHABLE_GOAL_TOLERANCE_TILES = 3
        self._last_pos = pygame.Vector2(0, 0)
        self._stuck_t = 0.0
        self.stuck_threshold = 0.3

        self._wander_target = None
        self._wander_wait_t = 0.0
        self._wander_move_t = 0.0
        self._rng = random.Random(id(self))

        # Solid body = a small box at the feet (see LivingEntity.hurt_rect). Its bottom is exactly where
        # the old, taller box ended, so the sprite (drawn bottom-anchored on the rect) does not move.
        self.rect = pygame.Rect(0, 0, *hitbox_size(self.HITBOX_TILES, tile_size, scale))
        self.rect.midbottom = (center_x, center_y + int(tile_size * self.HURTBOX_TILES[1]) // 2)
        self.pos.update(self.rect.topleft)

        self._load_sprites()

    # ── Sprites ─────────────────────────────────────────────────────────

    def _load_sprites(self) -> None:
        """(Re)load every sprite at self.scale. Called from __init__ and
        again by _on_rescale() when the display scale changes."""
        base = Path(self.assets_dir) / self.SPRITE_NAME
        name = self.SPRITE_NAME

        move = load_frames(base / "move", name + "{}.png",
                           range(1, self.MOVE_FRAME_COUNT + 1), self.scale)
        if self.DIRECTIONAL_MOVE:
            per_dir = len(move) // len(MOVE_DIRECTION_ORDER)
            self.frames = {
                d: move[i * per_dir:(i + 1) * per_dir]
                for i, d in enumerate(MOVE_DIRECTION_ORDER)
            }
        else:
            self.frames = {d: move for d in MOVE_DIRECTION_ORDER}

        self.death_frames = load_frames(base / "death", name + "_death{}.png",
                                        range(1, self.DEATH_FRAME_COUNT + 1), self.scale)

        # Optional dedicated flinch strip (see HURT_ART_FOLDER).
        self.hurt_frames: list = []
        if self.HURT_ART_FOLDER and self.HURT_ART_FRAME_COUNT:
            self.hurt_frames = load_frames(
                base / self.HURT_ART_FOLDER,
                name + "_" + self.HURT_ART_FOLDER + "{}.png",
                range(1, self.HURT_ART_FRAME_COUNT + 1), self.scale)

        # Size of one ordinary walk frame. Attack / death frames can be wider
        # or taller than this, and are positioned relative to it so the body
        # never appears to slide (see _sprite_pos).
        self._base_size = self.frames["down"][0].get_size()

        # Death art on a bigger canvas than the walk frame: remember where its body sits so the
        # death animation plays on the spot (see _sprite_pos).
        if self.DEATH_BODY_OFFSET is not None:
            k = max(1, self.scale)
            self._death_body_offset = tuple(v * k for v in self.DEATH_BODY_OFFSET)
        else:
            self._death_body_offset = None

    def _on_rescale(self, new_tile_size: int, new_scale: int, ratio: float) -> None:
        self.rect.width, self.rect.height = hitbox_size(self.HITBOX_TILES, new_tile_size, new_scale)
        self.rect.topleft = (int(self.pos.x), int(self.pos.y))
        self.aggro_radius_px = self._aggro_tiles * new_tile_size
        self.leash_radius_px = self.aggro_radius_px * 1.6
        self._load_sprites()

    def rescale(self, new_tile_size: int, new_scale: int) -> None:
        """Live-rescale in place — keeps current position and AI state."""
        old_speed_ratio = self.speed / max(1, self.scale)
        super().rescale(new_tile_size, new_scale)
        self.speed = old_speed_ratio * new_scale

    # ── Hooks for subclasses ────────────────────────────────────────────

    @property
    def is_hostile(self) -> bool:
        """True while this mob counts as a threat to the player (used for the
        'monsters nearby' sleep check, the debug overlay, ...). A peaceful
        elf overrides this; everything else is always hostile."""
        return True

    def _wants_aggro(self) -> bool:
        """May this mob NOTICE the player and start chasing on its own? Peaceful
        mobs return False until something provokes them."""
        return True

    def _on_aggro_lost(self) -> None:
        """Called when the mob gives up the chase (player too far / out of sight)."""

    def _legacy_focus_rect(self, player_rect: pygame.Rect) -> pygame.Rect:
        """What a mob that does NOT run the target selector (a peaceful elf)
        chases and strikes at: the player, unless a subclass says otherwise."""
        return player_rect

    def _on_death(self) -> None:
        """Called once, the moment HP reaches 0."""

    def _is_busy(self) -> bool:
        """True while the mob must stand still (e.g. mid melee swing)."""
        return False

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

    def _hp_bar_color(self) -> tuple:
        return (200, 50, 50)

    # ── Update ──────────────────────────────────────────────────────────

    def _separate_from_player(self, player_rect: pygame.Rect, colliders_for_rect):
        """
        Push monster away from player along the axis with least overlap.
        Never moves diagonally, never ignores walls.
        """
        if not self.rect.colliderect(player_rect):
            return

        ov = pygame.Vector2(self.rect.center) - pygame.Vector2(player_rect.center)
        if ov.length_squared() == 0:
            ov = pygame.Vector2(1, 0)

        if ov.x >= 0:
            ox = self.rect.right  - player_rect.left
        else:
            ox = player_rect.right - self.rect.left

        if ov.y >= 0:
            oy = self.rect.bottom - player_rect.top
        else:
            oy = player_rect.bottom - self.rect.top

        if ox <= oy:
            dx = ox if ov.x >= 0 else -ox
            candidate = self.rect.move(int(dx), 0)
            if not any(candidate.colliderect(c) for c in colliders_for_rect(candidate)):
                self.pos.x += dx
                self.rect.x = int(self.pos.x)
        else:
            dy = oy if ov.y >= 0 else -oy
            candidate = self.rect.move(0, int(dy))
            if not any(candidate.colliderect(c) for c in colliders_for_rect(candidate)):
                self.pos.y += dy
                self.rect.y = int(self.pos.y)

    def update(self, dt: float, player_rect: pygame.Rect,
               colliders_for_rect, tile_w: int, tile_h: int, is_blocked_tile,
               other_monster_rects=(), reachable_check=None, other_monsters=()):
        """Advance the AI one frame.

        `other_monster_rects` is only used to stop knockback sliding through
        other bodies; `other_monsters` (the monster objects themselves) lets
        melee mobs coordinate with each other -- spreading around the player
        instead of all piling onto the same side, elves calling for help, ...
        """
        if self._hit_t > 0:
            self._hit_t = max(0.0, self._hit_t - dt)
        if self._hp_bar_t > 0:
            self._hp_bar_t = max(0.0, self._hp_bar_t - dt)

        if self.dying:
            self._dying_t += dt
            return

        if self._knock_t > 0:
            self._knock_t = max(0.0, self._knock_t - dt)
            self._advance_walk_anim(dt, moving=False)
            self.knockback_move(self._knock_vel * dt, colliders_for_rect, other_monster_rects)
            return

        if self._touch_cd_t > 0:
            self._touch_cd_t = max(0.0, self._touch_cd_t - dt)

        # Who are we after? Hostile mobs run the target selector (player or
        # an elf); everything else (peaceful elves) keeps the old player-only
        # grudge. `focus_rect` is whatever we are chasing / striking at.
        if self.TARGETS_ELVES:
            self._update_target(dt, player_rect, is_blocked_tile, other_monsters, reachable_check)
            focus_rect = self._target_rect(player_rect)
        else:
            focus_rect = self._legacy_focus_rect(player_rect)

        to_player = pygame.Vector2(focus_rect.center) - pygame.Vector2(self.rect.center)
        dist = to_player.length()

        my_tile = (int(self.rect.centerx) // self.tile_size, int(self.rect.centery) // self.tile_size)
        focus_tile = (int(focus_rect.centerx) // self.tile_size, int(focus_rect.centery) // self.tile_size)

        if not self.TARGETS_ELVES:
            self._update_aggro(dt, dist, my_tile, focus_tile, is_blocked_tile)

        self.stay_dry = True          # idle / waiting about: no swimming for no reason (the chase branch lifts it)
        if self._is_busy():
            move = pygame.Vector2(0, 0)
        elif self.is_aggroed and self._target_stalled:
            # Can see the target but cannot get to it (fence, closed door): wait about nearby
            # instead of freezing. Reachability is re-checked every frame, so it charges as soon
            # as a way opens.
            self._path = []
            self._last_goal = None
            move = self._wander_move(dt, tile_w, tile_h, is_blocked_tile, reachable_check)
        elif self.is_aggroed and to_player.length_squared() > 0:
            self._wander_target = None
            self.stay_dry = False         # chasing: it may follow you into the water
            move = self._chase(dt, focus_rect, to_player, dist, tile_w, tile_h,
                               is_blocked_tile, reachable_check, other_monsters)
        else:
            self._path = []
            self._last_goal = None
            move = self._wander_move(dt, tile_w, tile_h, is_blocked_tile, reachable_check)

        # Diagonals are fine in the open; near a wall corner run along the free
        # axis instead of grinding into it (see LivingEntity.steer_clear).
        move = self.steer_clear(move, colliders_for_rect)

        moving = move.length_squared() > 0
        if moving:
            self._idle_t = 0.0
            self._face_movement(move)
        else:
            self._idle_t += dt
        # Keep the walk cycle running through a split-second standstill while
        # chasing; only snap to the standing pose once it has really stopped.
        self._advance_walk_anim(dt, moving or (self.is_aggroed and self._idle_t < self.WALK_ANIM_GRACE))

        self.move_and_collide(move * self.speed * dt, colliders_for_rect)

    def _face_movement(self, move: pygame.Vector2) -> None:
        """Turn to face the way we are moving, with hysteresis: keep facing along
        the current axis until the other axis clearly dominates. A plain
        |x| > |y| test flips the sprite every frame when walking near a 45 degree
        diagonal (and the A* paths are 8-directional), which looked like the mob
        was jittering between two poses while chasing."""
        ax, ay = abs(move.x), abs(move.y)
        ratio = self.FACING_SWITCH_RATIO
        if self.direction in ("left", "right"):
            horizontal = not (ay > ax * ratio)
        else:
            horizontal = ax > ay * ratio
        if horizontal:
            self.direction = "right" if move.x > 0 else "left"
        else:
            self.direction = "down" if move.y > 0 else "up"

    def _advance_walk_anim(self, dt: float, moving: bool) -> None:
        """Cycle the walk frames while moving; show the standing frame (frame 1
        of the current direction) when not -- unless ALWAYS_ANIMATE."""
        if moving and self.step_ratio < self.BLOCKED_STEP_RATIO:
            moving = False            # walking into a wall / tree / mob: stand, do not march on the spot
        if not moving and not self.ALWAYS_ANIMATE:
            self._anim_t = 0.0
            self._anim_i = 0
            return
        self._anim_t += dt
        if self._anim_t >= self.anim_frame_time:
            self._anim_t = 0.0
            self._anim_i = (self._anim_i + 1) % len(self.frames[self.direction])

    def _update_aggro(self, dt: float, dist: float, my_tile, player_tile, is_blocked_tile) -> None:
        if not self.is_aggroed:
            if self._wants_aggro() and dist <= self._player_notice_px() and has_line_of_sight(
                    my_tile[0], my_tile[1], player_tile[0], player_tile[1], is_blocked_tile):
                self.is_aggroed = True
                self._lost_sight_t = 0.0
        else:
            if dist > self.leash_radius_px or self._player_hidden_from_chaser(dist):
                self._lose_aggro()
            elif has_line_of_sight(my_tile[0], my_tile[1], player_tile[0], player_tile[1], is_blocked_tile):
                self._lost_sight_t = 0.0
            else:
                self._lost_sight_t += dt
                if self._lost_sight_t >= self.lose_aggro_after:
                    self._lose_aggro()

    def _lose_aggro(self) -> None:
        self.is_aggroed = False
        self._on_aggro_lost()

    # ── Target selector (hostile mobs) ──────────────────────────────────

    def eff_target(self):
        """What this mob is effectively after: its target, or PLAYER when it
        has none (the legacy player-only behaviour of peaceful elves)."""
        return self.target if self.target is not None else PLAYER

    def _target_rect(self, player_rect: pygame.Rect) -> pygame.Rect:
        t = self.target
        if t is None or t is PLAYER:
            return player_rect
        return t.rect

    @staticmethod
    def _target_alive(t) -> bool:
        if t is PLAYER:
            return True
        return not t.is_dying() and getattr(t, "hp", 1) > 0

    def _set_target(self, target, kind: str, hurt_me: bool = False) -> None:
        self.target = target
        self.target_kind = kind
        self._target_hurt_me = hurt_me
        self._target_unseen_t = 0.0
        self._unreach_t = 0.0
        self._target_stalled = False
        self.is_aggroed = True
        self._wander_target = None
        self._path = []          # new target -> plan a fresh route
        self._last_goal = None

    def _drop_target(self) -> None:
        had = self.target is not None
        self.target = None
        self.target_kind = None
        self._target_hurt_me = False
        self._target_unseen_t = 0.0
        self._unreach_t = 0.0
        self._target_stalled = False
        self.is_aggroed = False
        if had:
            self._on_aggro_lost()

    def notice_attacker(self, attacker) -> None:
        """HurtByTargetGoal: whoever hurts us while we have no target becomes our target. If we
        already have one we only turn on a NEW attacker when our current target has not hurt us
        (we were hit by someone else); one that is already hurting us is kept. Only the player
        or an elf can be the object of revenge."""
        if not self.TARGETS_ELVES or attacker is None or self.dying:
            return
        if attacker is not PLAYER and not getattr(attacker, "ATTRACTS_MONSTERS", False):
            return
        if attacker is self.target:
            self.target_kind = "revenge"      # promote: they hurt us
            self._target_hurt_me = True
            self._target_unseen_t = 0.0
        elif self.target is None or not self._target_hurt_me:
            self._set_target(attacker, "revenge", hurt_me=True)
        # else: the one we are fighting is already hurting us -- stay on them

    def _target_reachable(self, rect: pygame.Rect, is_blocked_tile, reachable_check) -> bool:
        """Can a walking path exist from here to `rect` right now? (O(1) component lookup.)
        When either end sits on a blocked tile the lookup can't tell, so call it reachable."""
        if reachable_check is None:
            return True
        ts = self.tile_size
        a = (self.rect.centerx // ts, self.rect.centery // ts)
        b = (rect.centerx // ts, rect.centery // ts)
        if is_blocked_tile(*a) or is_blocked_tile(*b):
            return True
        return reachable_check(a, b)

    def _update_target(self, dt: float, player_rect: pygame.Rect,
                       is_blocked_tile, other_monsters, reachable_check=None) -> None:
        ts = self.tile_size
        my_tile = (self.rect.centerx // ts, self.rect.centery // ts)

        # 1) Keep the current target? (Minecraft: TargetGoal.canContinueToUse)
        if self.target is not None:
            t = self.target
            if not self._target_alive(t):
                self._drop_target()
            else:
                rect = self._target_rect(player_rect)
                d = pygame.Vector2(rect.center).distance_to(self.rect.center)
                if d > self.leash_radius_px:
                    self._drop_target()
                elif (t is PLAYER and self.target_kind != "revenge"
                        and self._player_hidden_from_chaser(d)):
                    self._drop_target()           # invisible player slipped away
                else:
                    t_tile = (rect.centerx // ts, rect.centery // ts)
                    if has_line_of_sight(my_tile[0], my_tile[1], t_tile[0], t_tile[1], is_blocked_tile):
                        self._target_unseen_t = 0.0
                    else:
                        self._target_unseen_t += dt
                        if self._target_unseen_t >= self.lose_aggro_after:
                            self._drop_target()

        # 1b) Can we actually get to it? Seen-but-unreachable for a moment -> "stalled".
        if self.target is not None:
            if self._target_reachable(self._target_rect(player_rect), is_blocked_tile, reachable_check):
                self._unreach_t = 0.0
                self._target_stalled = False
            else:
                self._unreach_t += dt
                if self._unreach_t >= self.UNREACHABLE_TARGET_S:
                    self._target_stalled = True

        # 2) Every so often look for a target -- but ONLY while we have none. A mob that is
        # already after someone stays on its first target (see notice_attacker for the one
        # way to be pulled off it: being hurt by somebody else).
        self._scan_t -= dt
        if self._scan_t > 0:
            return
        self._scan_t = self.TARGET_SCAN_INTERVAL * self._rng.uniform(0.8, 1.25)
        if self.target is not None and self.target is not PLAYER and self.target not in other_monsters:
            self._drop_target()               # the elf despawned / was unloaded
        if self.target is not None and not self._target_stalled:
            return
        # No target -> take the best one (reachable ones first). Stalled on an unreachable one ->
        # only swap to something we CAN reach, otherwise keep waiting for the way to open.
        found = self._scan_for_target(player_rect, is_blocked_tile, other_monsters,
                                      reachable_check, reachable_only=self.target is not None)
        if found is None:
            return
        cand, kind = found
        if cand is self.target:
            return
        self._set_target(cand, kind)

    def _scan_for_target(self, player_rect, is_blocked_tile, other_monsters,
                         reachable_check=None, reachable_only: bool = False):
        """NearestAttackableTargetGoal: the player first (priority 2), else the nearest elf
        (priority 3). Either must be inside the aggro radius with a clear line of sight.
        Targets we can actually walk to beat ones we can only see (an elf behind a fence); if
        nothing reachable exists the best seen one is returned -- unless `reachable_only`."""
        ts = self.tile_size
        my_tile = (self.rect.centerx // ts, self.rect.centery // ts)
        mc = pygame.Vector2(self.rect.center)
        reach = self.aggro_radius_px

        options = []          # (target, kind, reachable), in priority order
        if self._wants_aggro() and pygame.Vector2(player_rect.center).distance_to(mc) <= self._player_notice_px():
            pt = (player_rect.centerx // ts, player_rect.centery // ts)
            if has_line_of_sight(my_tile[0], my_tile[1], pt[0], pt[1], is_blocked_tile):
                options.append((PLAYER, "player",
                                self._target_reachable(player_rect, is_blocked_tile, reachable_check)))

        elves = []
        for o in other_monsters:
            if o is self or not getattr(o, "ATTRACTS_MONSTERS", False) or o.is_dying():
                continue
            d = pygame.Vector2(o.rect.center).distance_to(mc)
            if d > reach:
                continue
            ot = (o.rect.centerx // ts, o.rect.centery // ts)
            if has_line_of_sight(my_tile[0], my_tile[1], ot[0], ot[1], is_blocked_tile):
                elves.append((d, o))
        elves.sort(key=lambda e: e[0])
        for _d, o in elves:
            options.append((o, "elf", self._target_reachable(o.rect, is_blocked_tile, reachable_check)))

        for cand, kind, ok in options:
            if ok:
                return cand, kind
        if options and not reachable_only:
            return options[0][0], options[0][1]
        return None

    # ── Movement decisions ──────────────────────────────────────────────

    def _chase(self, dt, player_rect, to_player, dist, tile_w, tile_h,
               is_blocked_tile, reachable_check, other_monsters) -> pygame.Vector2:
        """Direction to move this frame while chasing. The default simply
        paths to the player's own tile (slime-style: run into them).
        MeleeMonster overrides this to position itself for a swing."""
        goal = (
            max(0, min(tile_w - 1, int(player_rect.centerx) // self.tile_size)),
            max(0, min(tile_h - 1, int(player_rect.centery) // self.tile_size)),
        )
        move = self._follow_path_to(dt, goal, tile_w, tile_h, is_blocked_tile, reachable_check)
        if move.length_squared() == 0:
            my_tile = (
                max(0, min(tile_w - 1, int(self.rect.centerx) // self.tile_size)),
                max(0, min(tile_h - 1, int(self.rect.centery) // self.tile_size)),
            )
            # The tile path ends at the CENTRE of the player's tile, and its last node is
            # dropped as soon as we are within half a tile of that centre. Approaching from
            # the side that can drop it while we are still on the border of the NEXT tile
            # (half a tile from the centre = the tile edge): the path is empty, but
            # `my_tile == goal` is False, so this used to give up right there -- up to a
            # full tile away from a player standing near the far edge of their tile, just
            # out of a slime's touch range (0.75 tile), so it touched the player from the
            # side and never hurt. Close the final gap whenever the target's tile is next
            # to ours / nearby and the straight line to it is clear (never through a wall).
            if (to_player.length() > self.tile_size * 0.45
                    and to_player.length() <= self.tile_size * 1.5
                    and has_line_of_sight(my_tile[0], my_tile[1], goal[0], goal[1],
                                          is_blocked_tile)):
                move = to_player.normalize()
        return move

    def _water_step_cost(self, x: int, y: int) -> float:
        """Extra A* cost of stepping onto tile (x, y): the water penalty if it is water."""
        return self.WATER_PATH_PENALTY if self.WATER_PATH_PENALTY and self._wet(x, y) else 0.0

    def _dry_line_to(self, point) -> bool:
        """True if the straight line from us to `point` (pixels) crosses no water tile."""
        if not self.WATER_PATH_PENALTY or self.avoid_water_fn is None:
            return True
        ts = self.tile_size
        a = pygame.Vector2(self.rect.center)
        b = pygame.Vector2(point)
        n = max(1, int((b - a).length() / (ts * 0.5)))
        for i in range(n + 1):
            p = a.lerp(b, i / n)
            if self._wet(int(p.x // ts), int(p.y // ts)):
                return False
        return True

    def _follow_path_to(self, dt: float, goal, tile_w: int, tile_h: int,
                        is_blocked_tile, reachable_check) -> pygame.Vector2:
        """A* toward the `goal` tile; returns the unit direction of the next
        step (or a zero vector when there is nowhere to go)."""
        move = pygame.Vector2(0, 0)
        goal = (max(0, min(tile_w - 1, goal[0])), max(0, min(tile_h - 1, goal[1])))
        start = (
            max(0, min(tile_w - 1, int(self.rect.centerx) // self.tile_size)),
            max(0, min(tile_h - 1, int(self.rect.centery) // self.tile_size)),
        )

        if is_blocked_tile(*start):
            for nx, ny in ((start[0]+1, start[1]), (start[0]-1, start[1]),
                           (start[0], start[1]+1), (start[0], start[1]-1)):
                if 0 <= nx < tile_w and 0 <= ny < tile_h and not is_blocked_tile(nx, ny):
                    start = (nx, ny)
                    break

        moved_dist = (self.pos - self._last_pos).length()
        self._last_pos = pygame.Vector2(self.pos)
        if moved_dist < self.tile_size * 0.06:
            self._stuck_t += dt
        else:
            self._stuck_t = 0.0
        if self._stuck_t >= self.stuck_threshold:
            self._stuck_t = 0.0
            self._repath_t = 0.0
            self._path = []
            self._stuck_fired = True      # one-shot event: village doors read it (see _update_doors)

        self._repath_t = max(0.0, self._repath_t - dt)
        # Only force an EARLY repath (bypassing the interval below)
        # if the goal tile moved far enough that the current path
        # is actually likely stale — not on every single tile the
        # player's own position happens to cross, which is nearly
        # every frame while they're simply walking around. A
        # goal that shifted by just 1-2 adjacent tiles is still
        # very likely a fine approximate target for the path
        # that's already in progress; it's fine to let the normal
        # repath_interval cadence catch up to it rather than
        # recalculating immediately. GOAL_SHIFT_REPATH_THRESHOLD_TILES
        # is the line between "small drift, can wait" and "moved
        # meaningfully, should react now" (e.g. player changed
        # direction or rounded a corner).
        goal_shifted_far = (
            self._last_goal is not None and
            max(abs(goal[0] - self._last_goal[0]),
                abs(goal[1] - self._last_goal[1]))
            > self.GOAL_SHIFT_REPATH_THRESHOLD_TILES
        )
        # An empty self._path only means "needs recomputing" if the
        # monster ISN'T already standing at the goal tile — astar
        # itself legitimately returns [] the moment start == goal
        # (nowhere left to path to), which is a completely
        # different situation from a stale/exhausted path. Without
        # this distinction, a monster that's closed the distance
        # and is now standing right next to (or on) the player's
        # tile would re-run full astar on literally every single
        # subsequent frame forever — exactly the scenario a whole
        # crowd of chasers pressed up against a door/the player at
        # close range hits hardest, since every one of them would
        # be doing this at once.
        path_needs_recompute = not self._path and start != goal
        # Skip the actual astar() call entirely if the goal is still
        # within the same dead end that was JUST confirmed
        # unreachable — see _unreachable_goal_t's comment above
        # __init__ for the full reasoning. Checked against a small
        # TOLERANCE rather than the exact tile (see
        # UNREACHABLE_GOAL_TOLERANCE_TILES above): a player standing
        # in a sealed pocket keeps landing on a new exact tile almost
        # every frame just from ordinary movement, and an exact match
        # missed the cache on nearly all of it, running the full
        # search again each time — that's what was still causing lag
        # after the first pass. Still lets goal_shifted_far / the
        # normal interval force a fresh attempt once the cooldown
        # lapses or the player moves meaningfully far from the
        # confirmed dead end, so this never becomes a permanent
        # "gave up forever" state — only a brief pause on repeating
        # the identical expensive search.
        skip_due_to_known_unreachable = (
            self._unreachable_goal is not None and
            self._unreachable_goal_t > 0.0 and
            max(abs(goal[0] - self._unreachable_goal[0]),
                abs(goal[1] - self._unreachable_goal[1]))
            <= self.UNREACHABLE_GOAL_TOLERANCE_TILES
        )
        # Shared, O(1) answer for "is a path even possible from here
        # right now" — see WorldMap.same_component in world_map.py.
        # It uses the exact same adjacency rules as astar() itself
        # (8-directional, same corner-cut rule), so "different
        # component" and "astar would search everywhere and still
        # find nothing" are always the same answer — this never
        # skips a search that could have succeeded, only a dead end
        # that's already certain. This is what actually removes the
        # fps dip when several monsters get walled off at once:
        # before this, EACH of them still had to pay for its own
        # full search (via the cache above) to discover the exact
        # same shared fact — this settles it once per wall change,
        # for every monster, instead of once per monster.
        definitely_unreachable = (
            reachable_check is not None and not reachable_check(start, goal)
        )
        if definitely_unreachable:
            self._path = []
            self._last_goal = goal
            self._repath_t = self.repath_interval
        elif (self._repath_t <= 0 or goal_shifted_far or path_needs_recompute) \
                and not skip_due_to_known_unreachable:
            self._repath_t = self.repath_interval
            self._last_goal = goal
            self._path = astar(start, goal, is_blocked_tile, tile_w, tile_h,
                               tile_cost=self._water_step_cost)
            if not self._path and start != goal:
                # A genuine "searched everywhere reachable, found no
                # route" result (NOT the trivial start==goal case,
                # which also returns [] but for a totally different,
                # cheap-to-detect reason already excluded above) —
                # remember it so the next several repath cycles
                # don't pay for the identical exhaustive search
                # again while nothing has actually changed.
                self._unreachable_goal = goal
                self._unreachable_goal_t = self.UNREACHABLE_GOAL_COOLDOWN_S
        if self._unreachable_goal_t > 0.0:
            self._unreachable_goal_t = max(0.0, self._unreachable_goal_t - dt)

        # Skip every node we are already close enough to, THEN head for the next
        # one -- in the same frame. (This used to pop a node and return a zero
        # vector, so the mob stood still for one frame at every tile it crossed:
        # a visible hitch, and the walk animation snapped back to the standing
        # pose each time.) Reaching the LAST node still ends in a zero vector.
        center = pygame.Vector2(self.rect.center)
        while self._path:
            tx, ty = self._path[0]
            target = pygame.Vector2((tx + 0.5) * self.tile_size,
                                    (ty + 0.5) * self.tile_size)
            to_target = target - center
            if to_target.length() <= self.tile_size * 0.5:
                self._path.pop(0)
                continue
            if to_target.length_squared() > 0:
                move = to_target.normalize()
            break
        return move

    def _wander_move(self, dt: float, tile_w: int, tile_h: int, is_blocked_tile,
                     reachable_check=None) -> pygame.Vector2:
        """Idle behaviour: amble to a random nearby tile, pause, repeat."""
        move = pygame.Vector2(0, 0)
        cx = int(self.rect.centerx) // self.tile_size
        cy = int(self.rect.centery) // self.tile_size

        if self._wander_target is not None:
            tx, ty = self._wander_target
            target = pygame.Vector2((tx + 0.5) * self.tile_size,
                                    (ty + 0.5) * self.tile_size)
            to_target = target - pygame.Vector2(self.rect.center)
            self._wander_move_t = max(0.0, self._wander_move_t - dt)
            if to_target.length() <= self.tile_size * 0.6 or self._wander_move_t <= 0:
                self._wander_target = None
                self._wander_wait_t = self._rng.uniform(1.5, 4.0)
            elif to_target.length_squared() > 0:
                move = to_target.normalize() * 0.45
        else:
            self._wander_wait_t = max(0.0, self._wander_wait_t - dt)
            if self._wander_wait_t <= 0:
                candidates = []
                # Only wander to spots we can really walk to (not tiles behind a wall / fence).
                use_reach = reachable_check is not None and not is_blocked_tile(cx, cy)
                for dy in range(-3, 4):
                    for dx in range(-3, 4):
                        nx, ny = cx + dx, cy + dy
                        if 0 <= nx < tile_w and 0 <= ny < tile_h:
                            if not is_blocked_tile(nx, ny) and not self._wet(nx, ny) \
                                    and (not use_reach or reachable_check((cx, cy), (nx, ny))):
                                candidates.append((nx, ny))
                if candidates:
                    self._wander_target = self._rng.choice(candidates)
                    self._wander_move_t = 3.0
        return move

    # ── Life cycle ──────────────────────────────────────────────────────

    @property
    def dying_time(self) -> float:
        """Length of the whole death sequence: every death frame, then the alpha fade."""
        return len(self._death_frames_for(self.direction)) * self.death_frame_time + self.death_fade_time

    def is_dead(self):
        return self.dying and self._dying_t >= self.dying_time

    def is_dying(self):
        return self.dying

    def take_damage(self, amount: int, attacker=None):
        """`attacker` is PLAYER, another entity, or None (unknown). A mob
        that is hurt remembers who did it and goes after them."""
        if self.dying:
            return False
        # No post-hit invincibility: every hit lands. A swing already damages a target once
        # (the swinger's `attack_damage_applied` / consume_melee_hit), and a repeating source
        # (lava, a touch mob) has its own interval -- the ATTACKER limits how often it hits.
        self.hp = max(0, self.hp - amount)
        self._hit_t = self.hit_flash_time
        if len(self.hit_fx) < 6:
            self.hit_fx.append((amount, attacker))
        # A flinch for a hit it survives; a killing blow goes straight to the death animation.
        self._hurt_start_ms = hurt_anim.start(busy=self.hp <= 0 or self._is_busy())
        if self.hp > 0 and self.deals_touch_damage:
            # Touch mobs (slime) get the same attack lockout melee mobs do: one that is being hit
            # can't strike back at once. (Melee mobs lock their swing timer instead: MeleeMonster.)
            self._touch_cd_t = max(self._touch_cd_t, self._hit_stun_s())
        self._hp_bar_t = self._hp_bar_visible_time
        if self.hp <= 0:
            self.killed_by = attacker       # who landed the killing blow (PLAYER, an elf, or None)
            self.dying = True
            self._dying_t = 0.0
            self._hit_t = 0.0
            self._hp_bar_t = 0.0
            self._on_death()
        else:
            self.notice_attacker(attacker)
        return True

    def apply_knockback(self, direction: pygame.Vector2, strength: float = 4.5, time: float = 0.12):
        if self.dying:
            return
        super().apply_knockback(direction, strength, time)

    def touch_strike_ready(self, in_range: bool) -> bool:
        """For touch-damage mobs: True on the frame this mob strikes. The cooldown starts
        HERE, when it strikes -- not when the victim accepts the hit -- so how often a mob
        hits is decided by the mob alone (the victim has no invincibility to wait out).
        First contact costs a short random wind-up; after a strike it waits
        TOUCH_ATTACK_COOLDOWN, then strikes again as long as it stays in range."""
        if not in_range:
            self._touch_contact = False
            return False
        if self._touch_cd_t > 0:
            return False
        if not self._touch_contact:
            self._touch_contact = True
            self._touch_cd_t = self._rng.uniform(*self.TOUCH_WINDUP_S)
            return False
        self._touch_cd_t = self.TOUCH_ATTACK_COOLDOWN
        return True

    def consume_melee_hit(self, player_rect: pygame.Rect) -> bool:
        """True once per landed melee swing. Mobs that only hurt by touching
        (slime) never swing; MeleeMonster overrides this."""
        return False

    # ── Drawing ─────────────────────────────────────────────────────────

    def _death_frame_index(self) -> int:
        frames = self._death_frames_for(self.direction)
        return min(len(frames) - 1, int(self._dying_t / self.death_frame_time))

    def _death_frames_for(self, direction: str) -> list:
        """The death art to use facing `direction`: the native left set when the
        art ships one, else the single right-facing set that _orient_death_frame
        mirrors for a left-facing death."""
        if self.death_frames_left and direction == "left":
            return self.death_frames_left
        return self.death_frames

    def _orient_death_frame(self, img):
        """(surface, extend_dir) for a death / flinch frame: a native left set is
        drawn as-is, otherwise the right-facing art is mirrored when facing left."""
        if self.death_frames_left:
            return img, ("left" if self.direction == "left" else "right")
        if self.FLIP_DEATH_WHEN_LEFT and self.direction == "left":
            return pygame.transform.flip(img, True, False), "left"
        return img, "right"

    def _death_fade(self) -> float:
        """0.0 while the death frames are still playing, then ramps 0 -> 1
        over death_fade_time (the old alpha fade-out)."""
        t = self._dying_t - len(self._death_frames_for(self.direction)) * self.death_frame_time
        if t <= 0.0:
            return 0.0
        if self.death_fade_time <= 0.0:
            return 1.0
        return min(1.0, t / self.death_fade_time)

    def _current_frame(self):
        """(surface, extend_dir) for what is on screen right now. `extend_dir`
        is the side a frame that is bigger than the walk sprite sticks out
        towards -- _sprite_pos keeps the opposite edge pinned."""
        if self.dying:
            img = self._death_frames_for(self.direction)[self._death_frame_index()]
            return self._orient_death_frame(img)
        if self.hurt_frames:
            # Dedicated flinch art (e.g. the undead's stand strip): the same art in every
            # direction, mirrored when facing left, exactly like the walk frames.
            hurt = hurt_anim.hurt_frame(self.hurt_frames, self.HURT_FRAMES,
                                        self._hurt_start_ms, self._hurt_anim_s())
            if hurt is not None and not self._is_busy():
                if self.FLIP_DEATH_WHEN_LEFT and self.direction == "left":
                    hurt = pygame.transform.flip(hurt, True, False)
                return hurt, None
        else:
            hurt = hurt_anim.hurt_frame(self._death_frames_for(self.direction), self.HURT_FRAMES,
                                        self._hurt_start_ms, self._hurt_anim_s())
            if hurt is not None and not self._is_busy():
                # same art and mirroring as the death frames it is borrowed from
                return self._orient_death_frame(hurt)
        frames = self.frames[self.direction]
        return frames[self._anim_i % len(frames)], None

    def _sprite_pos(self, img: pygame.Surface, extend_dir=None):
        """Top-left screen position for `img` so the monster's BODY stays
        where the ordinary walk sprite would be, however big the frame is.

        Attack and death frames are wider/taller than the 16x16 walk frames
        (32x16 or 16x32). Plain centering would make the body seem to step
        sideways every time one plays -- the same problem the player's
        attack frames have, solved the same way here: a frame that sticks
        out to the right keeps its left edge fixed, one that sticks out to
        the left keeps its right edge fixed, and one that reaches downward
        keeps its top where the walk sprite's top is.
        """
        nw, nh = self._base_size
        iw, ih = img.get_size()
        if self.dying and self._death_body_offset is not None:
            # Death art drawn on a bigger canvas (see DEATH_BODY_OFFSET): pin the BODY inside it to
            # the exact top-left the walk sprite occupied, so the mob collapses where it stood
            # instead of snapping by the extra canvas around it.
            ox, oy = self._death_body_offset
            if extend_dir == "left" and not self.death_frames_left:   # mirrored frame: measure from its right
                ox = iw - nw - ox
            return self.rect.centerx - nw // 2 - ox, self.rect.bottom - nh - oy
        norm_x = self.rect.centerx - nw // 2

        if extend_dir == "right" and iw != nw:
            x = norm_x
        elif extend_dir == "left" and iw != nw:
            x = norm_x + nw - iw
        else:
            x = self.rect.centerx - iw // 2

        if extend_dir == "down" and ih != nh:
            y = self.rect.bottom - nh
        else:
            y = self.rect.bottom - ih
        return x, y

    def get_draw_pos(self):
        img, extend_dir = self._current_frame()
        return self._sprite_pos(img, extend_dir)

    def _death_shadow_alpha(self, fade: float) -> int:
        if (self._death_frame_index() + 1) in self.NO_SHADOW_DEATH_FRAMES:
            return 0
        return max(0, int(50 * (1.0 - fade)))

    def draw(self, screen: pygame.Surface, camera_offset: pygame.Vector2):
        img, extend_dir = self._current_frame()
        x, y = self._sprite_pos(img, extend_dir)
        cam_x, cam_y = int(camera_offset.x), int(camera_offset.y)

        # (No hit blink / alpha: a hit is shown with particles.)

        # Village bell: hostile mobs inside the village glow for a few seconds
        # (VillageManager.ring_bell sets glow_until_ms), like raiders do in Minecraft.
        glow_left = getattr(self, "glow_until_ms", 0) - pygame.time.get_ticks()
        if glow_left > 0 and not self.dying:
            pulse = 0.65 + 0.35 * math.sin(pygame.time.get_ticks() / 120.0)
            alpha = int(255 * pulse * min(1.0, glow_left / 600.0))
            outline = pygame.mask.from_surface(img).to_surface(
                setcolor=(255, 235, 120, alpha), unsetcolor=(0, 0, 0, 0))
            for ox, oy in ((-2, 0), (2, 0), (0, -2), (0, 2)):
                screen.blit(outline, (x - cam_x + ox, y - cam_y + oy))

        shadow_alpha = 50
        if getattr(self, "_in_bed", False):          # lying in a bed (villagers): not standing, no shadow
            shadow_alpha = 0
        if self.dying:
            fade = self._death_fade()
            if fade > 0.0:
                img = img.copy()
                img.set_alpha(max(0, int(255 * (1.0 - fade))))
            shadow_alpha = self._death_shadow_alpha(fade)

        if getattr(self, "magic_frozen", 0) > 0 and not self.dying:     # Frost Tome
            img = frost_fx.iced(img, self.tile_size)

        if self.swimming and not self.dying:
            swim.draw_swimmer(screen, img, x, y, self, cam_x, cam_y)   # no shadow on water
        else:
            if shadow_alpha > 0:
                draw_shadow(screen, self.rect.centerx, self.rect.bottom,
                            self.tile_size, camera_offset, alpha=shadow_alpha)
            screen.blit(img, (x - cam_x, y - cam_y))

        if not self.dying and self._hp_bar_t > 0:
            # Anchored to the ordinary walk sprite, NOT the current frame, so
            # the bar doesn't jump up and down as tall attack frames play.
            nw, nh = self._base_size
            bar_w = self.tile_size
            bar_h = max(3, self.tile_size // 4)
            bar_x = (self.rect.centerx - nw // 2) - cam_x
            bar_y = (self.rect.bottom - nh - max(6, self.tile_size // 3)) - cam_y

            alpha = 255
            if self._hp_bar_t < 0.5:
                alpha = int(255 * (self._hp_bar_t / 0.5))

            bg = pygame.Surface((bar_w, bar_h), pygame.SRCALPHA)
            bg.fill((40, 40, 40, alpha))
            screen.blit(bg, (bar_x, bar_y))

            if self.max_hp > 0:
                fill_w = int(bar_w * (self.hp / self.max_hp))
                if fill_w > 0:
                    fg = pygame.Surface((fill_w, bar_h), pygame.SRCALPHA)
                    fg.fill((*self._hp_bar_color(), alpha))
                    screen.blit(fg, (bar_x, bar_y))