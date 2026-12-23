"""
particles.py
------------
The particle *engine* — everything about spawning, animating, and
drawing particles. Split out of breakables.py (which now holds only
breaking/mining GAME LOGIC: HP tables, drop tables, tool-tier gating)
and out of game_panel.py (which now only decides WHEN/WHERE to spawn —
the actual particle behavior lives here). Nothing in this file knows
about tile symbols, furnaces, or breaking; it only deals in positions,
colors, and timing, so it stays reusable for whatever effect the game
wants next.

Pieces:
  1. Particle / ParticleSystem         — one-off break/hit bursts
  2. FireParticle / FireParticleSystem — continuous flame/ember output
     for a burning furnace, campfire, or torch

Both systems take a `scale` at construction (pass game_panel's
self.display_scale) and multiply every spatial constant (size,
velocity, gravity, spawn jitter) by it. Every base constant below is
tuned at display_scale=1 (a 16px tile) — without the multiply, a
particle stayed a fixed number of raw pixels while every tile/sprite
around it scaled up 2x/3x/4x, so at higher scale settings particles
shrank to a barely-visible speck relative to everything else instead
of covering the same FRACTION of a tile at any scale.
"""

from __future__ import annotations
import random
import math

# Particle color per breakable "kind" — small flat-color chips, no
# sprites needed. Kept to a tight, blocky palette (2-3 tones) per kind,
# like an 8-bit block-break effect rather than a smooth modern particle
# gradient. Keys match breakables.break_kind_for_symbol's return values.
PARTICLE_COLORS: dict[str, list[tuple[int, int, int]]] = {
    "tree": [(101, 67, 33), (74, 122, 42)],        # bark brown, leaf green
    "wall_rock": [(128, 128, 128), (96, 96, 96)],   # grey stone chips
    "wall_stone": [(110, 110, 120), (80, 80, 90)],  # cooler bluish-grey chips
    "wall_smooth": [(109, 118, 118), (147, 150, 150)],  # pale smooth-stone chips
    "wall_obsidian": [(24, 12, 40), (74, 40, 118), (132, 92, 186)],   # obsidian chips
    "wall_wood": [(101, 67, 33), (134, 96, 60)],    # wood brown chips
    "rail": [(160, 160, 160), (101, 67, 33)],       # metal grey, wood brown
    "ore_coal": [(30, 30, 30), (90, 90, 90)],       # black coal flecks
    "ore_iron": [(180, 140, 110), (140, 100, 80)],  # rust/tan iron flecks
    "ore_gold": [(230, 190, 60), (200, 160, 40)],   # gold flecks
    "station_enchant": [(122, 70, 176), (42, 23, 69)],
    "station_table": [(150, 105, 60), (110, 75, 40)],   # wood brown chips
    "station_furnace": [(90, 90, 90), (255, 140, 30)],  # stone grey + ember
    "station_anvil": [(70, 70, 80), (150, 150, 160)],   # dark iron grey
    "chest": [(150, 105, 60), (200, 170, 60)],          # wood brown + brass latch
    "torch": [(255, 170, 40), (90, 60, 30)],            # flame orange, charred wood
    "bell": [(235, 200, 90), (190, 150, 50)],            # brass chips
    "cobweb": [(236, 236, 242), (176, 178, 190)],       # silk threads
    "lever": [(120, 120, 125), (90, 60, 40)],           # stone base, wood handle
    "fence": [(150, 105, 60), (110, 75, 45)],           # plank brown, darker post
    "crimson_fence": [(126, 42, 60), (86, 28, 44)],
    "fortress_fence": [(110, 40, 50), (66, 22, 32)],
    "wall_smooth_nether": [(70, 30, 36), (100, 45, 52)],
    "smooth_nether_fence": [(70, 30, 36), (100, 45, 52)],
    "crimson_door": [(126, 42, 60), (86, 28, 44)],
    "fortress_door": [(126, 42, 60), (143, 143, 143)],
    "stone_fence": [(118, 118, 124), (84, 84, 90)],     # rough stone grey chips
    "smooth_stone_fence": [(150, 152, 156), (112, 114, 120)],  # pale polished stone chips
    "lectern": [(150, 105, 60), (110, 75, 45)],         # lectern: wood chips
    "table": [(165, 120, 70), (120, 80, 45)],           # furniture (world/furniture.py): wood chips
    "tablecloth_table": [(180, 60, 70), (165, 120, 70)],
    "chair": [(150, 100, 60), (105, 70, 40)],
    "throne_king": [(225, 175, 40), (190, 60, 70)],     # gold + red velvet
    "throne_queen": [(225, 175, 40), (130, 70, 170)],   # gold + purple velvet
    "carpet": [(180, 55, 70), (225, 175, 40)],          # carpet fluff
    "campfire": [(255, 140, 40), (90, 60, 30)],
    "cauldron": [(120, 110, 125), (70, 60, 80)],      # iron-pot chips         # flame orange, charred wood
    "sapling_planted": [(80, 160, 60), (60, 140, 60)],  # young leaf green
    "wheat_young": [(110, 170, 60), (80, 140, 50)],      # young wheat green
    "wheat_ripe": [(222, 184, 70), (190, 150, 50)],      # ripe wheat gold
    "sugar_young": [(120, 190, 90), (90, 160, 70)],      # young cane green
    "sugar_ripe": [(150, 205, 100), (120, 175, 80)],     # ripe cane green
    "bookshelf": [(150, 105, 60), (140, 60, 50)],        # wood chips + book spines
    "floor_farmland": [(110, 70, 42), (84, 52, 30)],     # tilled soil
    "door": [(140, 95, 55), (90, 60, 35)],              # wood plank brown
    "dungeon_door": [(75, 75, 85), (40, 40, 45)],        # dark iron bars
    "floor_wood": [(140, 95, 55), (100, 70, 40)],        # wood plank brown
    "floor_stone": [(140, 140, 145), (100, 100, 105)],   # light stone grey
    "floor_grass": [(90, 150, 60), (60, 110, 40)],       # grass green
    "floor_sand": [(210, 190, 140), (180, 160, 110)],    # sandy tan
    "floor_road": [(170, 140, 90), (140, 110, 70)],      # packed dirt/road tan-brown
    "floor_dirt": [(117, 72, 40), (99, 61, 33)],         # dirt brown
    "floor_netherrack": [(104, 36, 38), (72, 22, 26)],   # Netherfall ground blocks
    "floor_nylium": [(24, 138, 142), (18, 104, 112)],
    "floor_soul_sand": [(100, 84, 68), (76, 62, 52)],
    "floor_basalt": [(60, 60, 72), (42, 42, 50)],
    "floor_nether_brick": [(84, 32, 40), (58, 20, 28)],
    "floor_crimson": [(122, 36, 70), (88, 24, 52)],
    "water_splash": [(120, 180, 255), (210, 235, 255)],  # swimming splash
    "lava_ember": [(255, 150, 30), (255, 214, 80), (230, 90, 20)],   # lava pop / spark
    "lava_splash": [(255, 120, 20), (255, 200, 60)],     # something fell into lava
    "burn": [(255, 214, 80), (255, 130, 25), (215, 60, 20)],         # flames on a burning entity
    "smoke": [(70, 70, 76), (110, 110, 116), (150, 150, 156)],       # water hit lava / object burnt
    "ore_obsidian": [(24, 12, 40), (74, 40, 118), (132, 92, 186)],   # obsidian chips
    "fertilize": [(120, 220, 90), (190, 245, 120), (70, 170, 60)],   # bone meal / harvest: green sparkle
    "compost": [(138, 118, 60), (118, 134, 56), (96, 116, 48)],      # something dropped into a composter
    # Hit effects (ParticleSystem.spawn_hit): what flies off a creature when it is struck.
    "hit": [(172, 24, 28), (214, 52, 52), (120, 14, 20)],            # player / elves / animals / most mobs
    "hit_slime": [(96, 190, 70), (150, 225, 110), (60, 140, 50)],    # slime goo
    "hit_undead": [(88, 112, 72), (62, 82, 56), (150, 160, 130)],    # rotten flesh and bone dust
}

from dungeonscraft.world.plants import PLANT_PARTICLE_COLORS
PARTICLE_COLORS.update(PLANT_PARTICLE_COLORS)   # mushroom / flower petals

from dungeonscraft.world import flags as _flags
PARTICLE_COLORS.update({
    "tree_crimson": [(92, 20, 56), (176, 40, 70)],      # crimson stem + fungus cap (Netherfall)
    "wall_crimson": [(88, 24, 52), (140, 48, 84)],
    "wall_nether_rock": [(42, 20, 24), (86, 44, 48)],      # dark nether rock chips
    "wall_fortress":    [(84, 32, 40), (140, 62, 72)],     # nether-brick chips
    "hit_magma":    [(255, 150, 40), (210, 50, 20)],     # magma slime hit
})
PARTICLE_COLORS.update(_flags.PARTICLE_COLORS)   # cloth scraps of a broken wall flag

# Base (display_scale=1) pixel size for break-effect particles — no size
# randomization, retro block-break particles are uniform little flecks,
# not varied debris. Multiplied by scale in ParticleSystem. Kept as its
# own constant, separate from FIRE_PARTICLE_SIZE below, so debris and
# fire can be tuned independently — they used to share one constant,
# which meant shrinking one always shrank the other too.
DEBRIS_PARTICLE_SIZE = 1

# Base (display_scale=1) pixel size for a normal (non-ember) fire
# particle — see FireParticleSystem.spawn_continuous for the ember
# variant, which is smaller still.
FIRE_PARTICLE_SIZE = 2

# Base (display_scale=1) downward acceleration for break-effect
# particles, px/sec^2. Tuned relative to the launch speeds in
# spawn_burst() so a particle spends only its first ~1/4-1/3 of life
# climbing and the clear majority actually falling — the previous
# 320 let the fastest particles spend their ENTIRE life still rising
# (see spawn_burst's comment), which read as an aggressive upward
# shove with no visible "comes back down" half at all.
GRAVITY = 480.0

# Chance that a mote of someone ELSE's invisibility aura is drawn at all (see
# FireParticleSystem.spawn_effect). ~0.15 of a ~0.7/s trickle = one mote every ~10 s.
INVISIBLE_OBSERVER_MOTE_CHANCE = 0.15

# How many discrete steps a break-effect particle's life is divided
# into for the flicker-then-vanish behavior (no smooth alpha fade).
_FLICKER_STEPS = 4

# Fire-specific palette — richer than PARTICLE_COLORS' 2-tone break
# palette on purpose: real fire reads as fire because it cycles through
# several hues (deep ember red -> orange -> bright yellow), not because
# any single tone is "fire-colored". Shared by furnace/campfire/torch so
# all three look like the same flame material at different scales.
FIRE_PARTICLE_COLORS: list[tuple[int, int, int]] = [
    (255, 200, 60),   # bright yellow-orange (core of the flame)
    (255, 140, 30),    # mid orange
    (220, 70, 20),     # deep ember red-orange
]

# Rising-smoke/ember tone for the last particle in a fire burst — sparse
# on purpose, just enough to suggest a wisp without turning the effect
# into a smoke simulator.
FIRE_EMBER_COLOR: tuple[int, int, int] = (90, 90, 90)


class Particle:
    """
    A single chunky square particle, retro/8-bit style:
      - fixed pixel size, snapped to integer coordinates (no smooth
        sub-pixel motion blur)
      - simple stepped gravity arc, like Minecraft's block-break particles
      - no alpha fade — instead it flickers (blinks on/off) for its last
        few frames, then disappears outright, like an old console sprite
      - stops falling once it reaches GROUND (the height it spawned
        at — see `y` vs `_ground_y` below) instead of sinking straight
        through the floor for the rest of its life. Once landed it
        just sits there (vy zeroed) until it flickers out — no bounce,
        since these are meant to read as small debris chips settling,
        not bouncy balls.

    `gravity` is passed in already scaled (see ParticleSystem) rather
    than read from a module constant, since it has to vary per-system
    instance instead of being a single fixed number.
    """
    __slots__ = ("x", "y", "vx", "vy", "color", "life", "max_life",
                 "gravity", "_ground_y")

    def __init__(self, x: float, y: float, vx: float, vy: float,
                 color: tuple[int, int, int], life: float, gravity: float):
        self.x = x
        self.y = y
        self.vx = vx
        self.vy = vy
        self.color = color
        self.life = life
        self.max_life = life
        self.gravity = gravity
        # Particles spawn at roughly the broken block's position, i.e.
        # already at "ground" — the height they should stop falling
        # back to, not the screen's y=0. Using the SPAWN height rather
        # than some fixed world floor also means this works the same
        # whether the break happened at screen-top or screen-bottom,
        # indoors or out, with zero extra tile/collision lookups.
        self._ground_y = y

    def update(self, dt: float) -> bool:
        """Advance the particle. Returns False once it should be removed."""
        self.vy += self.gravity * dt
        self.x += self.vx * dt
        self.y += self.vy * dt
        if self.y >= self._ground_y:
            # Landed — clamp to ground and stop falling. No bounce: a
            # tiny debris chip settling reads better here than a
            # bouncing ball, and it directly addresses "hits ground
            # but doesn't keep flying down a lot" rather than trading
            # one kind of excess motion for another.
            self.y = self._ground_y
            self.vy = 0.0
        self.life -= dt
        return self.life > 0

    def visible(self) -> bool:
        """
        Retro flicker: solid for the first ~60% of life, then blinks
        on/off every other frame-step for the remainder, instead of a
        smooth fade. Matches the chunky on/off look of old sprite-based
        particle effects rather than a modern alpha gradient.
        """
        frac = self.life / self.max_life
        if frac > 0.4:
            return True
        step = int(frac * _FLICKER_STEPS * 2)
        return step % 2 == 0


class ParticleSystem:
    """Holds all active break-effect particles and updates/draws them
    each frame."""

    def __init__(self, scale: int = 1):
        self.particles: list[Particle] = []
        # Every spawn_burst() call below multiplies its base constants
        # by this — see the module docstring for why.
        self.scale = scale
        self._size = max(1, DEBRIS_PARTICLE_SIZE * scale)
        self.hearts: list[dict] = []          # love particles (see spawn_hearts)

    def spawn_burst(self, cx: float, cy: float, kind: str, count: int = 8):
        """
        Spawn a small burst of particles at (cx, cy) for the given
        breakable kind. Called on every hit (smaller burst implied by
        caller using a smaller count) and on the final break (bigger).

        Motion is a small, controlled upward "hop" with a narrow
        horizontal spread — closer to Minecraft's block-break particles
        (which barely clear the block itself) than a wide radial
        firework spray or an aggressive multi-tile launch. See GRAVITY's
        comment above for why the launch speed and gravity are tuned
        together, not independently.
        """
        s = self.scale
        colors = PARTICLE_COLORS.get(kind, [(200, 200, 200)])
        for _ in range(count):
            vx = random.uniform(-35, 35) * s
            vy = -random.uniform(35, 70) * s  # small upward pop, gravity pulls it back down well within its life
            color = random.choice(colors)
            life = random.choice((0.35, 0.45, 0.55))  # quantized lifespans, not continuous random
            self.particles.append(Particle(cx, cy, vx, vy, color, life, GRAVITY * s))

    def spawn_hit(self, cx: float, cy: float, kind: str = "hit", damage: int = 1,
                  away=None, ground_y: float | None = None):
        """The hit effect: a spray of chips thrown off a struck creature, in place of the old
        blink / alpha flash. It is Minecraft's damage-particle idea -- more damage, more
        particles -- and the chips fly AWAY from whatever hit (`away` is a vector pointing
        from the attacker to the victim; None = lava, unknown, ... = no preferred side),
        pop up a little and drop to `ground_y` (the victim's feet) before they vanish.
        Nothing here changes how the victim is drawn or protects it from anything."""
        s = self.scale
        colors = PARTICLE_COLORS.get(kind) or PARTICLE_COLORS["hit"]
        ax = ay = 0.0
        if away is not None:
            length = math.hypot(away[0], away[1])
            if length > 0:
                ax, ay = away[0] / length, away[1] / length
        count = max(4, min(14, 4 + 2 * int(damage)))
        for _ in range(count):
            push = random.uniform(20, 75) * s if away is not None else 0.0
            vx = ax * push + random.uniform(-30, 30) * s
            vy = ay * push * 0.4 - random.uniform(40, 85) * s       # small hop, gravity pulls it back
            life = random.choice((0.35, 0.45, 0.55))
            p = Particle(cx + random.uniform(-3, 3) * s, cy + random.uniform(-3, 3) * s,
                         vx, vy, random.choice(colors), life, GRAVITY * s)
            if ground_y is not None:
                p._ground_y = max(ground_y, p.y)
            self.particles.append(p)

    # A tiny pixel heart (7x6), like Minecraft's love particle: R = red, D = dark edge, L = highlight.
    _HEART_PIXELS = (
        ".DD.DD.",
        "DRRDRRD",
        "DRLRRRD",
        "DRRRRRD",
        ".DRRRD.",
        "..DRD..",
        "...D...",
    )
    _HEART_COLORS = {"R": (222, 38, 56), "D": (140, 14, 34), "L": (255, 160, 170)}

    def _heart_surface(self):
        import pygame
        if getattr(self, "_heart_img", None) is None:
            px = max(1, self.scale)                  # one heart "pixel" = one display pixel
            rows = self._HEART_PIXELS
            surf = pygame.Surface((len(rows[0]) * px, len(rows) * px), pygame.SRCALPHA)
            for y, row in enumerate(rows):
                for x, ch in enumerate(row):
                    col = self._HEART_COLORS.get(ch)
                    if col:
                        pygame.draw.rect(surf, col, (x * px, y * px, px, px))
            self._heart_img = surf
        return self._heart_img

    def spawn_hearts(self, cx: float, cy: float, count: int = 5):
        """Minecraft's 'love' particles: small heart-shaped particles that drift up from
        (cx, cy), wobble a little and fade out."""
        image = self._heart_surface()
        s = self.scale
        for _ in range(count):
            self.hearts.append({
                "x": cx + random.uniform(-10, 10) * s, "y": cy + random.uniform(-4, 4) * s,
                "vx": random.uniform(-8, 8) * s, "vy": -random.uniform(22, 38) * s,
                "life": random.uniform(0.9, 1.4), "max": 1.4, "img": image,
                "delay": random.uniform(0.0, 0.35), "ph": random.uniform(0, math.tau)})

    def update(self, dt: float):
        self.particles = [p for p in self.particles if p.update(dt)]
        alive = []
        for h in self.hearts:
            if h["delay"] > 0:
                h["delay"] -= dt
                alive.append(h)
                continue
            h["life"] -= dt
            h["ph"] += dt * 6.0
            h["x"] += (h["vx"] + math.sin(h["ph"]) * 10 * self.scale) * dt
            h["y"] += h["vy"] * dt
            if h["life"] > 0:
                alive.append(h)
        self.hearts = alive

    def shift(self, dx: float, dy: float):
        """Move every live particle by (dx, dy) pixels.  Particles live in the same sliding
        local frame as the player: when the chunk grid slides, call this with the same delta
        the player got, or they are drawn at the wrong place until they expire."""
        for p in self.particles:
            p.x += dx
            p.y += dy
            p._ground_y += dy
        for h in self.hearts:
            h["x"] += dx
            h["y"] += dy

    def clear(self):
        """Drop every currently active particle immediately — used on
        depth transitions (overworld<->dungeon<->deep dungeon) so a
        break-effect burst still animating from the depth just left
        doesn't keep drawing for its remaining ~0.35-0.55s lifetime
        once the new depth is already on screen. Nothing here is worth
        preserving across a transition (a burst has no meaning outside
        the moment it was triggered), so this is a hard reset rather
        than anything gradual."""
        self.particles = []
        self.hearts = []

    def draw(self, screen, camera_offset_x: int, camera_offset_y: int):
        import pygame
        for h in self.hearts:
            if h["delay"] > 0:
                continue
            img = h["img"]
            if img is None:
                continue
            a = max(0.0, min(1.0, h["life"] / 0.5))        # fade over the last half second
            img = img.copy()
            img.set_alpha(int(255 * a))
            screen.blit(img, (int(h["x"] - camera_offset_x) - img.get_width() // 2,
                              int(h["y"] - camera_offset_y) - img.get_height() // 2))
        size = self._size
        half = size // 2
        for p in self.particles:
            if not p.visible():
                continue
            # Snap to whole pixels — no smooth sub-pixel placement, true
            # to a chunky retro look.
            px = int(p.x - camera_offset_x) - half
            py = int(p.y - camera_offset_y) - half
            pygame.draw.rect(screen, p.color, (px, py, size, size))


class FireParticle:
    """
    A single rising fire particle. Same flat, hard-edged square and
    on/off flicker as Particle (see its docstring) — for a retro game a
    soft blended glow reads as a different, more modern art style than
    the rest of the pixel art, so fire uses the exact same chunky-pixel
    treatment as break-debris instead of its own smoother one. What
    sets fire apart is motion (rises and sways instead of falling with
    gravity) and color (warm palette), not how each particle is drawn.

    `size` is expected to already be scaled for the current display
    scale (see FireParticleSystem) — this class has no scale-awareness
    of its own, it just animates itself at whatever size/speed it was
    constructed with.
    """
    __slots__ = ("x", "y", "_base_x", "vx", "vy", "color", "life",
                 "max_life", "size", "_sway_phase", "_sway_speed")

    def __init__(self, x: float, y: float, vx: float, vy: float,
                 color: tuple[int, int, int], life: float, size: int):
        self.x = x
        self._base_x = x
        self.y = y
        self.vx = vx
        self.vy = vy
        self.color = color
        self.life = life
        self.max_life = life
        self.size = size
        # Each particle sways at its own phase/speed so a cluster of
        # them (a torch, a furnace) doesn't all wobble in lockstep —
        # a little per-particle randomization is what sells "flickering
        # flame" instead of "one shape wobbling back and forth".
        self._sway_phase = random.uniform(0.0, math.tau)
        self._sway_speed = random.uniform(5.0, 9.0)

    def update(self, dt: float) -> bool:
        """Advance the particle. Returns False once it should be removed."""
        # Gentle upward drift that eases off — a real flame's particles
        # decelerate as they rise and cool, they don't climb at a
        # constant rate. No gravity at all; this never falls back down.
        DRIFT_DAMPING = 0.90
        self.vx *= (DRIFT_DAMPING ** (dt * 60))
        self.vy *= (DRIFT_DAMPING ** (dt * 60))
        self._base_x += self.vx * dt
        self.y += self.vy * dt
        self._sway_phase += self._sway_speed * dt
        # Sway is a fixed-amplitude offset from the drifting base
        # position, not an accumulated velocity — keeps the wobble a
        # predictable fraction of the particle's own (already-scaled)
        # size instead of wandering further out over a long lifetime.
        self.x = self._base_x + math.sin(self._sway_phase) * (self.size * 0.5)
        self.life -= dt
        return self.life > 0

    def current_size(self) -> int:
        """Shrinks over its lifetime — starts at self.size, tapers to 1px
        just before vanishing, so it reads as a flame lick dying out
        rather than a chunk simply disappearing."""
        frac = max(0.0, self.life / self.max_life)
        return max(1, int(self.size * frac))

    def visible(self) -> bool:
        """Same retro on/off flicker as Particle.visible — see there for
        why. Shared thresholds (_FLICKER_STEPS) so fire and debris blink
        at the same cadence instead of looking like two different effects."""
        frac = self.life / self.max_life
        if frac > 0.4:
            return True
        step = int(frac * _FLICKER_STEPS * 2)
        return step % 2 == 0


class BrewParticle(FireParticle):
    """Bubble / steam from a cauldron: FireParticle's motion with far less
    damping, so it actually climbs off the pot instead of stalling after a
    pixel or two the way a flame lick does."""
    __slots__ = ()

    def update(self, dt: float) -> bool:
        DAMP = 0.985
        self.vx *= (DAMP ** (dt * 60))
        self.vy *= (DAMP ** (dt * 60))
        self._base_x += self.vx * dt
        self.y += self.vy * dt
        self._sway_phase += self._sway_speed * dt
        self.x = self._base_x + math.sin(self._sway_phase) * (self.size * 0.6)
        self.life -= dt
        return self.life > 0


class FireParticleSystem:
    """
    Continuous fire/ember particles for furnace (while burning), campfire,
    and torch — holds its own particle list, entirely separate from
    ParticleSystem's break-effect particles, since fire is spawned
    continuously from a standing source rather than as a one-off burst
    triggered by a single event (a hit or a break).

    Renders each particle the same flat, flickering square as
    ParticleSystem — see FireParticle's docstring for why fire doesn't
    get different rendering treatment despite being a different system.
    """

    def __init__(self, scale: int = 1):
        self.particles: list[FireParticle] = []
        # Fractional spawn accumulator per source position, so
        # spawn_continuous can be called every frame with a small dt and
        # still spawn at a steady, framerate-independent rate instead of
        # spawning 0 particles on cheap frames and a burst on expensive
        # ones. Also doubles as "which sources were active as of the
        # last call" for sync_sources — see that method.
        self._spawn_accumulator: dict[tuple, float] = {}
        self._brew_acc: dict[tuple, float] = {}
        self._fx_acc: dict[tuple, float] = {}
        self.scale = scale

    def spawn_continuous(self, cx: float, cy: float, dt: float,
                         source_pos: tuple, rate: float = 10.0):
        """
        Call every frame a fire source (furnace/campfire/torch) is
        active. `source_pos` is that source's own tile/identity key —
        NOT the same as (cx, cy) — used only to keep each source's
        fractional spawn timing independent of every other source, so a
        room full of torches doesn't have them all popping particles in
        lockstep on the same frame.

        `rate` is particles per second; kept low (10/sec default) since
        this fires every frame for every active source — a whole dungeon
        room of torches must stay cheap, not just a single test case.
        Rate itself isn't scaled by display_scale — it's a particle
        COUNT, not a pixel quantity, so a bigger flame at higher scale
        reads as denser (each particle is bigger and travels further)
        without needing more particles to look right.
        """
        s = self.scale
        acc = self._spawn_accumulator.get(source_pos, 0.0) + dt * rate
        to_spawn = int(acc)
        self._spawn_accumulator[source_pos] = acc - to_spawn

        for _ in range(to_spawn):
            # Narrow horizontal jitter, gentle upward velocity — a small
            # flame lick, not a wide firework spray.
            vx = random.uniform(-8, 8) * s
            vy = -random.uniform(18, 32) * s
            if random.random() < 0.12:
                color = FIRE_EMBER_COLOR
                size = max(1, 1 * s)
                life = random.choice((0.5, 0.6))
            else:
                color = random.choice(FIRE_PARTICLE_COLORS)
                size = max(1, FIRE_PARTICLE_SIZE * s)
                life = random.choice((0.25, 0.35, 0.45))
            # Small random offset from the exact source point so
            # particles don't all originate from one pixel.
            ox = random.uniform(-3, 3) * s
            self.particles.append(FireParticle(cx + ox, cy, vx, vy, color, life, size))

    def spawn_brew(self, cx: float, cy: float, dt: float, source_pos: tuple,
                   color: tuple[int, int, int], rate: float = 10.0):
        """Bubbles + steam rising from a brewing cauldron. Same flat pixel
        look as fire, but they climb much further and slower (BrewParticle
        damps far less than flames do). `color` is the potion's liquid
        colour; roughly 1 in 4 particles is pale steam instead of a bubble."""
        s = self.scale
        acc = self._brew_acc.get(source_pos, 0.0) + dt * rate
        n = int(acc)
        self._brew_acc[source_pos] = acc - n
        for _ in range(n):
            if random.random() < 0.25:                    # steam puff
                col = random.choice(((235, 235, 240), (205, 210, 220)))
                size, life = max(2, 3 * s), random.uniform(0.7, 1.1)
                vy = -random.uniform(10, 16) * s
            else:                                         # coloured bubble
                lift = random.choice((0, 0, 30, 60))      # some bubbles are lighter
                col = tuple(min(255, c + lift) for c in color)
                size, life = max(1, 2 * s), random.uniform(0.5, 0.9)
                vy = -random.uniform(16, 26) * s
            vx = random.uniform(-5, 5) * s
            ox = random.uniform(-6, 6) * s
            self.particles.append(BrewParticle(cx + ox, cy, vx, vy, col, life, size))

    def spawn_effect(self, cx: float, cy: float, dt: float, source_pos: tuple,
                     color: tuple[int, int, int], rate: float = 9.0,
                     half_w: float = 7.0, half_h: float = 9.0, faint: bool = False,
                     viewer_is_self: bool = True):
        """Potion-effect aura: little coloured motes that drift up around the
        body centred on (cx, cy), like Minecraft's potion swirls. Same flat
        pixel look as fire/brew (BrewParticle motion: slow, long rise).
        `faint` (invisibility) uses fewer, smaller, paler motes so the player
        is hinted at rather than outlined. `half_w/half_h` are 1x-scale pixels.

        `viewer_is_self` is for multiplayer: each client spawns the aura of every
        player it can see. For a faint (invisible) aura seen by SOMEONE ELSE only
        INVISIBLE_OBSERVER_MOTE_CHANCE of the motes are spawned, so an observer
        only now and then catches a single mote, while the invisible player
        sees their own aura as usual."""
        s = self.scale
        acc = self._fx_acc.get(source_pos, 0.0) + dt * rate
        n = int(acc)
        self._fx_acc[source_pos] = acc - n
        for _ in range(n):
            if faint and not viewer_is_self and random.random() > INVISIBLE_OBSERVER_MOTE_CHANCE:
                continue                                   # others almost never see it
            lift = random.choice((0, 0, 40, 80))          # some motes lighter than others
            col = tuple(min(255, c + lift) for c in color)
            size = max(1, (1 if faint else random.choice((1, 2))) * s)
            if faint:      # invisibility: a rare, slow, tiny mote that is easy to miss
                life = random.uniform(1.4, 2.0)
                vy = -random.uniform(2, 5) * s
                vx = random.uniform(-1.5, 1.5) * s
            else:
                life = random.uniform(0.6, 1.1)
                vy = -random.uniform(6, 14) * s
                vx = random.uniform(-3, 3) * s
            ox = random.uniform(-half_w, half_w) * s
            oy = random.uniform(-half_h, half_h) * s
            self.particles.append(BrewParticle(cx + ox, cy + oy, vx, vy, col, life, size))

    def clear_source(self, source_pos: tuple):
        """
        Drop the spawn-timing accumulator for a source that's no longer
        active (furnace ran out of fuel, torch was broken, etc.) — not
        strictly required for correctness (an unused key just sits idle
        harmlessly), but keeps the dict from slowly accumulating stale
        entries over a long play session as things get placed and broken.
        """
        self._spawn_accumulator.pop(source_pos, None)

    def sync_sources(self, dt: float, active_sources: dict):
        """
        Per-frame driver for every continuously-burning source: spawn
        from each position in `active_sources` (source key -> (cx, cy)
        pixel center) and clear_source() any position that was active
        as of the previous call but isn't in `active_sources` now (fuel
        ran out, the object was broken, or it scrolled out of view).

        The caller doesn't need to track "was this active last frame"
        itself — this system already knows, since _spawn_accumulator
        only ever holds keys spawned into on some previous call, so
        whatever's left after this call's spawns is exactly the set
        that just dropped out.
        """
        for pos, src in active_sources.items():
            # A source is (cx, cy) or (cx, cy, rate): lets a calmer fire,
            # like the campfire under a cauldron, emit fewer particles.
            cx, cy = src[0], src[1]
            rate = src[2] if len(src) > 2 else 10.0
            self.spawn_continuous(cx, cy, dt, pos, rate=rate)
        stale = self._spawn_accumulator.keys() - active_sources.keys()
        for pos in stale:
            self.clear_source(pos)

    def update(self, dt: float):
        self.particles = [p for p in self.particles if p.update(dt)]

    def shift(self, dx: float, dy: float):
        """Move every live flame/ember/bubble by (dx, dy) pixels (see ParticleSystem.shift).
        Without this, crossing into the next chunk left flames of the old torches/campfires
        drawn at their OLD coordinates for their remaining ~0.1-0.6 s."""
        for p in self.particles:
            p.x += dx
            p._base_x += dx
            p.y += dy

    def clear(self):
        """Drop every currently active particle AND every source's
        spawn-timing accumulator immediately — used on depth
        transitions (overworld<->dungeon<->deep dungeon) so flame
        particles still animating from a torch/campfire/furnace in the
        depth just left don't keep drawing for their remaining
        ~0.25-0.6s lifetime once the new depth is already on screen.
        Clearing _spawn_accumulator too (not just self.particles) means
        every source in the new depth starts its fractional spawn
        timing fresh at 0.0 rather than potentially carrying over a
        stray accumulated value from an old-depth source that happened
        to reuse the same (tx, ty) key (active_sources is keyed by
        local tile coordinates, not by depth or world position — see
        _tick_fire_particles) — harmless either way since accumulator
        values are just fractional counts, not particle state itself,
        but there's no reason to keep it when a full reset is already
        happening anyway."""
        self.particles = []
        self._spawn_accumulator = {}
        self._brew_acc = {}
        self._fx_acc = {}

    def draw(self, screen, camera_offset_x: int, camera_offset_y: int):
        import pygame
        for p in self.particles:
            if not p.visible():
                continue
            size = p.current_size()
            half = size // 2
            # Snap to whole pixels, same as ParticleSystem.draw — no
            # smooth sub-pixel placement, true to a chunky retro look.
            px = int(p.x - camera_offset_x) - half
            py = int(p.y - camera_offset_y) - half
            pygame.draw.rect(screen, p.color, (px, py, size, size))