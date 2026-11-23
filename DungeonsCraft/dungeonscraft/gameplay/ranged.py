"""
ranged.py
---------
The numbers and rules of the BOW (and of thrown eggs), as plain functions so they can be tested
without booting the game. GamePanel owns the state machine (draw -> release -> cooldown); the
projectile itself lives in entities/projectile.py.

How the bow plays (hold the attack button with a bow selected and arrows in the bag):
  * hold    -> the bow is drawn; the 4 draw frames (bow_<dir>1..4) play over FULL_DRAW_S and you
               walk slower while you hold it.
  * release -> an arrow leaves along the EXACT mouse angle (360 degrees, not just 4 directions);
               the sprite shows the 5th "released" frame for RELEASE_ANIM_S.
  * a tap shorter than MIN_DRAW_S only lowers the bow: no arrow is spent.
  * power (0..1) = how far it was drawn: it scales damage, speed and range.
"""
from __future__ import annotations

import math

# ── drawing the bow ──────────────────────────────────────────────────────────
MIN_DRAW_S = 0.25            # shorter than this and releasing just lowers the bow (no arrow used)
FULL_DRAW_S = 0.90           # drawn this long = full power (Minecraft: 1 s)
RELEASE_ANIM_S = 0.16        # the "string let go" frame stays on screen this long
COOLDOWN_S = 0.20            # after a shot before the next draw can start
DRAW_MOVE_MULT = 0.55        # walking speed while the bow is drawn
DRAW_FRAMES = 4              # bow_<dir>1..4 = drawing; bow_<dir>5 = released

# ── arrows ───────────────────────────────────────────────────────────────────
ARROW_DAMAGE_MAX = 4         # a full-power arrow hits as hard as an iron sword
ARROW_DAMAGE_MIN = 1
ARROW_SPEED_TILES_MIN = 7.0  # tiles / second at the lightest drawn shot ...
ARROW_SPEED_TILES_MAX = 17.0  # ... and at full draw
ARROW_RANGE_TILES_MIN = 5.0  # how far it flies before it drops
ARROW_RANGE_TILES_MAX = 15.0
ARROW_KNOCKBACK = 5.0
ARROW_PICKUP_CHANCE_WALL = 0.75   # an arrow that stuck in a wall / ground can be picked up again
ARROW_PICKUP_CHANCE_HIT = 0.35    # one that hit a creature: it often breaks

# ── thrown eggs ──────────────────────────────────────────────────────────────
EGG_SPEED_TILES = 9.0
EGG_RANGE_TILES = 7.0
EGG_HATCH_CHANCE = 1.0 / 8.0      # Minecraft: 1 in 8 eggs hatches a chick ...
EGG_QUADRUPLE_CHANCE = 1.0 / 32.0  # ... and 1 in 32 of those hatches four
EGG_THROW_COOLDOWN_S = 0.35


def clamp01(x: float) -> float:
    return 0.0 if x <= 0.0 else 1.0 if x >= 1.0 else x


def draw_power(held_s: float) -> float:
    """0..1 power for a bow held drawn `held_s` seconds; 0.0 = too short to shoot."""
    if held_s < MIN_DRAW_S:
        return 0.0
    return clamp01(held_s / FULL_DRAW_S)


def draw_frame_index(held_s: float) -> int:
    """Which of the 4 draw frames (0..3) to show after `held_s` seconds of drawing."""
    f = clamp01(held_s / FULL_DRAW_S)
    return min(DRAW_FRAMES - 1, int(f * DRAW_FRAMES))


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def arrow_damage(power: float, strength_mult: float = 1.0) -> int:
    """Damage of an arrow shot at `power` (strength potion multiplies it, like a sword)."""
    base = lerp(ARROW_DAMAGE_MIN, ARROW_DAMAGE_MAX, clamp01(power))
    return max(ARROW_DAMAGE_MIN, int(round(base * strength_mult)))


def arrow_speed_tiles(power: float) -> float:
    return lerp(ARROW_SPEED_TILES_MIN, ARROW_SPEED_TILES_MAX, clamp01(power))


def arrow_range_tiles(power: float) -> float:
    return lerp(ARROW_RANGE_TILES_MIN, ARROW_RANGE_TILES_MAX, clamp01(power))


def facing_for_angle(angle: float) -> str:
    """The nearest of the 4 sprite directions for an aim angle (radians; 0 = right, screen y
    points DOWN so +90 degrees = down). The bow art only exists in 4 directions -- the arrow
    itself still leaves at the exact angle."""
    dx, dy = math.cos(angle), math.sin(angle)
    if abs(dx) >= abs(dy):
        return "right" if dx >= 0 else "left"
    return "down" if dy >= 0 else "up"


def egg_hatch_count(roll_a: float, roll_b: float) -> int:
    """How many chicks a thrown egg hatches, from two uniform [0,1) rolls (injected so tests
    are deterministic): usually 0, 1 time in 8 one chick, 1 time in 32 of those four."""
    if roll_a >= EGG_HATCH_CHANCE:
        return 0
    return 4 if roll_b < EGG_QUADRUPLE_CHANCE else 1
