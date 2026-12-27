from pathlib import Path
import random as _random

import pygame

from dungeonscraft.gameplay import frost_fx
from dungeonscraft.core import combat
from dungeonscraft.core.image_loader import load_frames
from dungeonscraft.entities.entity import LivingEntity, hitbox_size
from dungeonscraft.entities import hurt_anim
from dungeonscraft.rendering.shadow import draw_shadow
from dungeonscraft.gameplay import nomads
from dungeonscraft.liquids import swim


class Animal(LivingEntity):
    """
    Base class of every passive wandering animal (Sheep, Cow, ...) -- the things that
    live in GamePanel.sheep (that list is really "passive animals").  Minecraft-style:
    unlike Monster it never chases the player: it idly wanders a small area, flees
    straight away from the player for a few seconds when hit, can be led on a lead,
    follows wheat, and breeds (see gameplay/animal_breeding.py).  Dies the same way
    monsters do (death frames play, then the sprite fades out) -- see is_dead()/take_damage().

    A species is a small subclass that only sets what differs: its sprites
    (_load_sprites), SPECIES / SOUND_KIND, speed, hit points and idle-sound timing.
    Sheep and Cow are SIBLINGS -- neither inherits from the other.

    Drops (wool / mutton, beef / leather) are NOT handled here, same as monsters
    don't own their own loot table -- see game_panel.py's _try_spawn_sheep_drops.
    """

    # ── per-species settings (override in the subclass) ─────────────────────
    SPECIES: str = "animal"        # save-file name + breeding compatibility (see animal_registry)
    DEFAULT_MAX_HP: int = 4
    BASE_SPEED: float = 32         # ambling pace while wandering (pixels/s at scale 1)
    BASE_FLEE_SPEED: float = 78    # a real "run" while fleeing, so it reads as spooked
    IDLE_SOUND_MIN_S: float = 8.0  # ambient sound: random delay between min and max seconds
    IDLE_SOUND_MAX_S: float = 20.0

    entity_kind: str = "animal"
    # The item that lures this animal and puts it in love (animal_breeding.py).
    BREED_FOOD: str = "wheat"
    # Which voice game_panel/sound_manager use for this animal ("sheep" / "cow").
    SOUND_KIND: str = "sheep"

    # ── Death art (same idea as Monster's death/ strip) ─────────────────────
    # assets/animal/<DEATH_SPRITE>_death<1..DEATH_FRAME_COUNT>.png. The art topples
    # to the right, so it is mirrored when the animal dies facing left.
    DEATH_SPRITE: str = "sheep"
    DEATH_FRAME_COUNT: int = 4
    DEATH_FRAME_TIME: float = 0.15   # seconds per death frame
    DEATH_FADE_TIME: float = 0.60    # alpha fade, played AFTER the last death frame
    FLIP_DEATH_WHEN_LEFT: bool = True

    # On the player's lead (GamePanel._try_animal_lead). Same rules as a leashed villager
    # (nomads.LEASH_*): stands by you when close, follows when you walk off, hurries when
    # you get ahead, and the rope snaps if you get too far. `lead_snapped` is only a
    # request: game_panel returns the lead to the player.
    # Same foot-box idea as Monster (see monster.py): small solid body at the feet, the old 0.6 x 0.6 box
    # kept as hurt_rect for sword hits and clicks.
    HITBOX_TILES = (0.45, 0.30)
    HURTBOX_TILES = (0.6, 0.6)

    leashed: bool = False
    lead_snapped: bool = False
    _lead_hurry: bool = False

    # ── Breeding / wheat lure (rules live in gameplay/animal_breeding.py) ──
    # baby_t > 0  -> still a baby, grows up when it reaches 0 (smaller sprite)
    # love_t > 0  -> "in love" (fed wheat): looks for a mate of its own kind
    # breed_cd    -> seconds before it can be fed / bred again
    # seek_pos    -> world point game_panel wants it to walk to this frame (the
    #                player holding wheat, or its mate); None = wander as usual
    baby_t: float = 0.0
    love_t: float = 0.0
    breed_cd: float = 0.0
    seek_pos = None
    seek_stop_tiles: float = 1.4
    _seeking: bool = False
    BABY_SPRITE_SCALE = 0.6
    SEEK_SPEED_MULT = 1.6          # walks to wheat / a mate a bit briskly, like a "tempted" mob

    @property
    def is_baby(self) -> bool:
        return self.baby_t > 0

    def make_baby(self, grow_seconds: float) -> None:
        """Turn this (freshly made or loaded) animal into a baby that grows up in
        `grow_seconds`: smaller sprite, can't breed, gives no loot or milk."""
        self.baby_t = float(grow_seconds)
        self.love_t = 0.0
        self.frames = self._apply_age_scale(self._load_sprites())
        self.death_frames = self._load_death_frames()

    def _load_death_frames(self) -> list:
        """The death strip at the current scale (and baby size, if a baby)."""
        frames = load_frames(Path(self.assets_dir), self.DEATH_SPRITE + "_death{}.png",
                             range(1, self.DEATH_FRAME_COUNT + 1), self.scale)
        if self.baby_t <= 0:
            return list(frames)
        return list(self._apply_age_scale({"d": frames})["d"])

    def _apply_age_scale(self, frames: dict) -> dict:
        """Babies draw smaller; adults use the frames as loaded."""
        if self.baby_t <= 0:
            return frames
        k = self.BABY_SPRITE_SCALE
        return {d: [pygame.transform.scale(img, (max(1, int(img.get_width() * k)),
                                                  max(1, int(img.get_height() * k))))
                    for img in lst]
                for d, lst in frames.items()}

    def _tick_age(self, dt: float) -> None:
        if self.love_t > 0:
            self.love_t = max(0.0, self.love_t - dt)
        if self.breed_cd > 0:
            self.breed_cd = max(0.0, self.breed_cd - dt)
        if self.baby_t > 0:
            self.baby_t -= dt
            if self.baby_t <= 0:                     # grew up: back to the full-size sprites
                self.baby_t = 0.0
                self.frames = self._load_sprites()
                self.death_frames = self._load_death_frames()

    def __init__(self, pos_px, tile_size: int, assets_dir: Path,
                 scale: int = 1, max_hp: int | None = None):
        if max_hp is None:
            max_hp = self.DEFAULT_MAX_HP
        sprite_x, sprite_y = pos_px
        center_x = sprite_x + tile_size // 2
        center_y = sprite_y + tile_size // 2
        hb_w = int(tile_size * 0.6)
        hb_h = int(tile_size * 0.6)
        hitbox_x = center_x - hb_w // 2
        hitbox_y = center_y - hb_h // 2

        super().__init__(hitbox_x, hitbox_y, tile_size, scale, max_hp=max_hp)

        self.assets_dir = assets_dir

        # Ambling pace while wandering; a real "run" while fleeing so it
        # actually reads as spooked rather than just sidestepping.
        self.speed = self.BASE_SPEED * max(1, scale)
        self.flee_speed = self.BASE_FLEE_SPEED * max(1, scale)
        self.flee_time = 2.5
        self._flee_t = 0.0
        self._flee_heading = None       # committed escape direction (unit vector), see _flee_step
        self._flee_commit_t = 0.0
        self.cowering = False           # cornered: nowhere to run, stands still facing the threat

        self.dying = False
        self._dying_t = 0.0
        self.death_frame_time = self.DEATH_FRAME_TIME
        self.death_fade_time = self.DEATH_FADE_TIME

        # 3 walk frames/direction (sheep_down1/2/3.png etc.) — a
        # different asset convention than Monster's 2-frame
        # "_down_1/_down_2" sheets, so this loads its own way; see
        # _load_sprites below.
        self._anim_t = 0.0
        self._anim_i = 0
        self.anim_frame_time = 0.20

        # `_hit_t` = seconds since last hurt (not drawn: a hit is shown with particles).
        self.hit_flash_time = 0.25
        self._hit_t = 0.0
        self.hit_fx: list = []               # [(amount, attacker)] waiting for game_panel to spawn particles
        self._hurt_start_ms = None           # when the current hit flinch began (hurt_anim.py)
        self._stagger_t = 0.0                # >0: staggered by a weapon hit, can't move yet

        self._hp_bar_visible_time = 2.5
        self._hp_bar_t = 0.0

        self._wander_target = None
        self._wander_wait_t = 0.0
        self._wander_move_t = 0.0
        self._rng = _random.Random(id(self))

        # Occasional idle bleat (Minecraft-style ambient mob sound) —
        # game_panel.py owns actually PLAYING it (it has the player's
        # position and the SoundManager), this just decides WHEN: an
        # independent per-sheep random timer, so a field of sheep don't
        # all bleat in lockstep. Starts already primed with a random
        # delay (not 0) for the same reason — otherwise every sheep
        # spawned in the same wave would bleat together on their very
        # first tick.
        self._idle_sound_t = self._rng.uniform(self.IDLE_SOUND_MIN_S, self.IDLE_SOUND_MAX_S)
        self.wants_idle_sound = False

        self.rect = pygame.Rect(0, 0, *hitbox_size(self.HITBOX_TILES, tile_size, scale))
        self.rect.midbottom = (center_x, center_y + int(tile_size * self.HURTBOX_TILES[1]) // 2)
        self.pos.update(self.rect.topleft)

        self.frames = self._load_sprites()
        self.death_frames = self._load_death_frames()

    def _load_sprites(self) -> dict[str, list]:
        """{"down"|"up"|"left"|"right": [3 walk frames]} scaled to self.scale.  Each
        species provides its own (different file naming)."""
        raise NotImplementedError

    def _on_rescale(self, new_tile_size: int, new_scale: int, ratio: float) -> None:
        self.rect.width, self.rect.height = hitbox_size(self.HITBOX_TILES, new_tile_size, new_scale)
        self.rect.topleft = (int(self.pos.x), int(self.pos.y))
        self.frames = self._apply_age_scale(self._load_sprites())
        self.death_frames = self._load_death_frames()

    def rescale(self, new_tile_size: int, new_scale: int) -> None:
        """Live-rescale in place — keeps current position and AI state,
        same approach as Monster.rescale."""
        old_speed_ratio = self.speed / max(1, self.scale)
        old_flee_ratio = self.flee_speed / max(1, self.scale)
        super().rescale(new_tile_size, new_scale)
        self.speed = old_speed_ratio * new_scale
        self.flee_speed = old_flee_ratio * new_scale

    @property
    def dying_time(self) -> float:
        """Length of the whole death sequence: every death frame, then the alpha fade."""
        return len(self.death_frames) * self.death_frame_time + self.death_fade_time

    def is_dead(self):
        return self.dying and self._dying_t >= self.dying_time

    def _death_frame_index(self) -> int:
        return min(len(self.death_frames) - 1, int(self._dying_t / self.death_frame_time))

    def _death_fade(self) -> float:
        """0.0 while the death frames are still playing, then ramps 0 -> 1 over
        death_fade_time."""
        t = self._dying_t - len(self.death_frames) * self.death_frame_time
        if t <= 0.0:
            return 0.0
        if self.death_fade_time <= 0.0:
            return 1.0
        return min(1.0, t / self.death_fade_time)

    def _current_frame(self) -> pygame.Surface:
        """What is on screen right now: a death frame while dying, else the walk frame."""
        if self.dying:
            img = self.death_frames[self._death_frame_index()]
            if self.FLIP_DEATH_WHEN_LEFT and self.direction == "left":
                img = pygame.transform.flip(img, True, False)
            return img
        hurt = hurt_anim.hurt_frame(self.death_frames, self.HURT_FRAMES, self._hurt_start_ms,
                                    self.HURT_ANIM_S)
        if hurt is not None:                 # the first death frames, forward and back
            if self.FLIP_DEATH_WHEN_LEFT and self.direction == "left":
                hurt = pygame.transform.flip(hurt, True, False)
            return hurt
        return self.frames[self.direction][self._anim_i]

    def is_dying(self):
        return self.dying

    HIT_PARTICLES = "hit"                 # particles.PARTICLE_COLORS key for what flies off when hit
    # A weapon hit leaves the animal staggered (can't move) this long, the knockback slide included,
    # before it bolts; the hit flinch (first death frames, forward and back) is exactly that long.
    HIT_STAGGER_S = combat.HIT_STAGGER_ANIMAL_S
    HURT_FRAMES = hurt_anim.HURT_FRAMES
    HURT_ANIM_S = combat.flinch_for_stun(HIT_STAGGER_S)

    def take_damage(self, amount: int):
        # No post-hit invincibility: a swing already hits a target once, so every hit lands.
        if self.dying:
            return False
        self.hp = max(0, self.hp - amount)
        self._hit_t = self.hit_flash_time
        if len(self.hit_fx) < 6:
            self.hit_fx.append((amount, None))
        self._hurt_start_ms = hurt_anim.start(busy=self.hp <= 0)   # a killing blow just dies
        self._hp_bar_t = self._hp_bar_visible_time
        if self.hp <= 0:
            self.dying = True
            self._dying_t = 0.0
            self._hit_t = 0.0
            self._hp_bar_t = 0.0
            self._flee_t = 0.0
        else:
            # Getting hit always (re)starts/refreshes the flee window and
            # cancels whatever idle-wander leg was in progress, so a
            # second hit while already fleeing extends the run instead
            # of fighting the wander state back on.
            self._flee_t = self.flee_time
            self._wander_target = None
        return True

    def apply_knockback(self, direction: pygame.Vector2, strength: float = 4.0,
                         time: float = 0.12):
        if self.dying:
            return
        # Only a weapon hit (the only caller) staggers: lava/fire damage never freezes an animal.
        self._stagger_t = max(self._stagger_t, self.HIT_STAGGER_S)
        super().apply_knockback(direction, strength, time)

    def _advance_anim(self, dt: float, moving: bool):
        if moving and self.step_ratio < self.BLOCKED_STEP_RATIO:
            moving = False            # blocked by a wall / tree / water edge: stand still
        if not moving:
            self._anim_i = 0
            self._anim_t = 0.0
            return
        self._anim_t += dt
        if self._anim_t >= self.anim_frame_time:
            self._anim_t = 0.0
            self._anim_i = (self._anim_i + 1) % 3

    def update(self, dt: float, player_rect: pygame.Rect,
               colliders_for_rect, tile_w: int, tile_h: int, is_blocked_tile,
               other_sheep_rects=()):
        if self._hit_t > 0:
            self._hit_t = max(0.0, self._hit_t - dt)
        if self._hp_bar_t > 0:
            self._hp_bar_t = max(0.0, self._hp_bar_t - dt)

        if self.dying:
            self._dying_t += dt
            return

        self._tick_age(dt)

        self._idle_sound_t -= dt
        if self._idle_sound_t <= 0:
            self.wants_idle_sound = True
            self._idle_sound_t = self._rng.uniform(self.IDLE_SOUND_MIN_S, self.IDLE_SOUND_MAX_S)

        if self._stagger_t > 0:
            self._stagger_t = max(0.0, self._stagger_t - dt)
        if self._knock_t > 0:
            self._knock_t = max(0.0, self._knock_t - dt)
            self.knockback_move(self._knock_vel * dt, colliders_for_rect, other_sheep_rects)
            self._advance_anim(dt, moving=True)
            return
        if self._stagger_t > 0:
            # slid back, now standing there dazed for the rest of the stagger before it bolts
            self._advance_anim(dt, moving=False)
            return

        move = pygame.Vector2(0, 0)
        self.stay_dry = True      # wandering AND fleeing animals keep out of lakes (a shove can still push them in)

        self._lead_hurry = False
        if self.leashed and self._flee_t <= 0:
            # On a lead: follow the player (straight line, like the wander steps; no wandering).
            # It may wade after you, so the stay-dry rule is lifted. A hit still makes it bolt.
            self.stay_dry = False
            self._wander_target = None
            to_p = pygame.Vector2(player_rect.center) - pygame.Vector2(self.rect.center)
            d = to_p.length() / self.tile_size
            if d > nomads.LEASH_BREAK_TILES:
                self.lead_snapped = True
            elif d > nomads.LEASH_SLACK_TILES and to_p.length_squared() > 0:
                move = to_p.normalize()
                self._lead_hurry = d > nomads.LEASH_RUN_TILES
        elif self._flee_t > 0:
            # Straight away from the player, recomputed fresh every
            # frame (not a fixed direction chosen once) so it curves
            # naturally as you close in from a different angle instead
            # of running in a fixed line that might lead back toward you.
            self._flee_t = max(0.0, self._flee_t - dt)
            self._wander_target = None
            move = self._flee_step(dt, player_rect, colliders_for_rect, other_sheep_rects)
        elif self.seek_pos is not None:
            # Wheat lure / walking to a mate: head for the point game_panel set, stop near it.
            self._wander_target = None
            to_t = pygame.Vector2(self.seek_pos) - pygame.Vector2(self.rect.center)
            if to_t.length() > self.seek_stop_tiles * self.tile_size:
                move = to_t.normalize()
                self._seeking = True
        else:
            cx = self.rect.centerx // self.tile_size
            cy = self.rect.centery // self.tile_size
            if self._wander_target is not None:
                tx, ty = self._wander_target
                target_px = pygame.Vector2((tx + 0.5) * self.tile_size,
                                            (ty + 0.5) * self.tile_size)
                to_target = target_px - pygame.Vector2(self.rect.center)
                self._wander_move_t = max(0.0, self._wander_move_t - dt)
                if to_target.length() <= self.tile_size * 0.6 or self._wander_move_t <= 0:
                    self._wander_target = None
                    self._wander_wait_t = self._rng.uniform(2.0, 5.0)
                elif to_target.length_squared() > 0:
                    move = to_target.normalize()
            else:
                self._wander_wait_t = max(0.0, self._wander_wait_t - dt)
                if self._wander_wait_t <= 0:
                    candidates = []
                    for dy in range(-3, 4):
                        for dx in range(-3, 4):
                            nx, ny = cx + dx, cy + dy
                            if 0 <= nx < tile_w and 0 <= ny < tile_h and not is_blocked_tile(nx, ny) and not self._wet(nx, ny):
                                candidates.append((nx, ny))
                    if candidates:
                        self._wander_target = self._rng.choice(candidates)
                        self._wander_move_t = 3.0

        if self._flee_t <= 0:
            self._flee_heading = None
            self.cowering = False
        move = self.steer_clear(move, colliders_for_rect)   # no grinding on wall corners
        moving = move.length_squared() > 0
        seeking, self._seeking = self._seeking, False
        if moving:
            if abs(move.x) > abs(move.y):
                self.direction = "right" if move.x > 0 else "left"
            else:
                self.direction = "down" if move.y > 0 else "up"
            if self._flee_t > 0:
                speed = self.flee_speed
            elif seeking:
                speed = self.speed * self.SEEK_SPEED_MULT
            elif self.leashed:
                # a stroll while close, a brisk catch-up (about the player's walking pace) when behind
                speed = 100 * max(1, self.scale) if self._lead_hurry else self.speed * 1.5
            else:
                speed = self.speed
            self.move_and_collide(move * speed * dt, colliders_for_rect, other_sheep_rects)

        self._advance_anim(dt, moving)

    # -- fleeing ---------------------------------------------------------
    FLEE_COMMIT_S = 0.35        # keeps an escape heading this long before re-evaluating
    FLEE_PROBE_TILES = 0.9      # how far ahead a heading is checked for walls / water / animals
    FLEE_HEADINGS = 16          # candidate directions around the circle

    def _heading_clear(self, d: pygame.Vector2, colliders_for_rect, extra_rects) -> float:
        """Share (0..1) of FLEE_PROBE_TILES that is free to walk along `d` -- 0 when a wall,
        a fence, water or another animal is right in the way."""
        reach = self.FLEE_PROBE_TILES * self.tile_size
        free = 0.0
        for f in (0.25, 0.5, 0.75, 1.0):
            r = self.rect.move(int(round(d.x * reach * f)), int(round(d.y * reach * f)))
            if any(r.colliderect(c) for c in colliders_for_rect(r)):
                break
            if extra_rects and r.collidelist([o for o in extra_rects if o is not self.rect]) != -1:
                break
            if self.stay_dry and self._wet(r.centerx // self.tile_size, r.centery // self.tile_size):
                break
            free = f
        return free

    def _flee_step(self, dt, player_rect, colliders_for_rect, extra_rects) -> pygame.Vector2:
        """Which way a frightened animal runs (a unit vector, or zero when cornered).

        Straight away from the player is right in the open, but against a wall / fence / corner
        that single direction pushed it into the obstacle (or flipped between two sides every
        frame = vibrating). Instead: score a ring of headings -- away from the player, with room
        to move -- and COMMIT to the best for a moment. Along a wall that means sliding to
        the side; never toward the player. If no heading has room (a pen corner, a trap), it
        stops, cowers and keeps facing the player instead of twitching."""
        me = pygame.Vector2(self.rect.center)
        away = me - pygame.Vector2(player_rect.center)
        if away.length_squared() < 1e-6:
            away = pygame.Vector2(1, 0).rotate(self._rng.uniform(0, 360))
        away = away.normalize()

        self._flee_commit_t -= dt
        cur = self._flee_heading
        blocked_now = self.step_ratio < self.BLOCKED_STEP_RATIO
        if cur is not None and self._flee_commit_t > 0 and not blocked_now:
            return pygame.Vector2(cur)

        best, best_sc = None, 0.0
        for k in range(self.FLEE_HEADINGS):
            d = pygame.Vector2(1, 0).rotate(k * 360.0 / self.FLEE_HEADINGS)
            dot = d.dot(away)
            if dot < -0.1:
                continue                         # never run toward the player
            free = self._heading_clear(d, colliders_for_rect, extra_rects)
            if free < 0.5:
                continue
            sc = dot + 0.4 * free
            if cur is not None and d.dot(cur) > 0.9:
                sc += 0.25                       # stay with the heading we had: no dithering
            if sc > best_sc:
                best, best_sc = d, sc
        self._flee_commit_t = self.FLEE_COMMIT_S
        self._flee_heading = best
        self.cowering = best is None
        if best is None:
            # Cornered: turn to face the player and hold still.
            if abs(away.x) > abs(away.y):
                self.direction = "left" if away.x > 0 else "right"
            else:
                self.direction = "up" if away.y > 0 else "down"
            return pygame.Vector2(0, 0)
        return pygame.Vector2(best)

    def get_draw_pos(self):
        img = self._current_frame()
        x = self.rect.centerx - img.get_width() // 2
        y = self.rect.bottom - img.get_height()
        return x, y

    def draw(self, screen: pygame.Surface, camera_offset: pygame.Vector2):
        img = self._current_frame()
        x = self.rect.centerx - img.get_width() // 2
        y = self.rect.bottom - img.get_height()

        # (No hit blink / alpha: a hit is shown with particles.)

        shadow_alpha = 50
        if self.dying:
            fade = self._death_fade()
            if fade > 0.0:
                img = img.copy()
                img.set_alpha(max(0, int(255 * (1.0 - fade))))
            shadow_alpha = max(0, int(shadow_alpha * (1.0 - fade)))

        if getattr(self, "magic_frozen", 0) > 0 and not self.dying:     # Frost Tome
            img = frost_fx.iced(img, self.tile_size)

        if self.swimming and not self.dying:
            swim.draw_swimmer(screen, img, x, y, self, int(camera_offset.x), int(camera_offset.y))
        else:
            if shadow_alpha > 0:
                draw_shadow(screen, self.rect.centerx, self.rect.bottom,
                            self.tile_size, camera_offset, alpha=shadow_alpha)
            screen.blit(img, (x - int(camera_offset.x), y - int(camera_offset.y)))

        if not self.dying and self._hp_bar_t > 0:
            bar_w = self.tile_size
            bar_h = max(3, self.tile_size // 4)
            bar_x = x - int(camera_offset.x)
            bar_y = (y - max(6, self.tile_size // 3)) - int(camera_offset.y)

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
                    fg.fill((200, 170, 60, alpha))
                    screen.blit(fg, (bar_x, bar_y))