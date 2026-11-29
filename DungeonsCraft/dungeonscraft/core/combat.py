"""
combat.py
---------
Geometry for free-aim (360 degree) melee combat, shared by the player, the monsters and the
village guards.

A swing is no longer "a rectangle in front of whoever faces up / down / left / right": it is a
SECTOR (a pizza slice) -- an origin, an aim angle, a reach and an arc width -- so anything can
strike in any direction, diagonals included.  The player aims with the mouse (the aim arrow
drawn around them points along that angle); a monster or guard aims straight at its target.
The 4-way sprites are only the *picture* of the swing: where it actually lands is decided here.

Angles
------
Everything uses SCREEN space and RADIANS: 0 = right, +pi/2 = DOWN (pygame's y axis points
down), so angles grow clockwise on screen.  `unit(angle)` turns one into a direction vector.
"""
from __future__ import annotations

import math

import pygame

# ── Tunables ────────────────────────────────────────────────────────────────
# The player's swing.  Reach is measured from the aim origin (the player's torso, see
# Player.aim_origin) to the nearest point of whatever is being hit.
PLAYER_ATTACK_REACH_TILES = 1.4
PLAYER_ATTACK_ARC_DEGREES = 80.0

# Each weapon has its own swing shape: (reach in tiles, arc width in degrees).  The sword is the
# widest and longest (1.4 tiles, 80 degrees); the rest are narrower and shorter, in three steps:
#   axe                      1.2 tiles, 60 degrees
#   pickaxe / shovel / hoe   1.1 tiles, 60 degrees (all three share one shape)
#   fist                     1.0 tile,  50 degrees: you must be close and aim well
# Any other held item (a block, food, a torch ...) punches like a bare hand.
WEAPON_HITBOXES = {
    "sword":   (PLAYER_ATTACK_REACH_TILES, PLAYER_ATTACK_ARC_DEGREES),
    "axe":     (1.20, 60.0),
    "pickaxe": (1.10, 60.0),
    "shovel":  (1.10, 60.0),
    "hoe":     (1.10, 60.0),
    "fist":    (1.00, 50.0),
}


def weapon_hitbox(kind: str | None) -> tuple[float, float]:
    """(reach in tiles, arc in degrees) of the swing for a weapon kind; unknown kinds punch."""
    return WEAPON_HITBOXES.get(kind or "fist", WEAPON_HITBOXES["fist"])

# The aim arrow that orbits the player (rendering/combat_fx.py): Hunger Dungeon's small chunky
# arrowhead with a dotted trail, rotated so its tip points at the mouse. Sizes are in art pixels
# (16 per tile).
AIM_ARROW_ORBIT_TILES = 1.5        # distance from the player's torso to the middle of the arrow
AIM_ARROW_LENGTH_TILES = 0.42      # ~6.5 art pixels (Hunger Dungeon's is tiny)
AIM_ARROW_WIDTH_TILES = 0.38       # ~6 art pixels

# Monsters show where a swing is about to land while they wind up (a red wedge on the ground),
# so a swing in ANY direction can still be read and dodged.
SHOW_ENEMY_TELEGRAPH = True

# The wind-up wedge and slash crescent monsters draw are DEBUG-ONLY, like the player's swing arc:
# GamePanel sets this every frame from the debug overlay (F3 + F3+A, attack hitboxes), so during
# normal play no monster splash is drawn.
SHOW_ENEMY_FX = False

# ── Hit reaction: knockback, hit stun and the attack lunge ──────────────────────────────────
# Modelled on what Hunger Dungeon's patch notes describe (its real numbers are not published, so
# these are tuned by feel): a basic attack steps the attacker forward a little, a hit pushes the
# target only lightly, and the real control comes from short status effects -- a hit target first
# slides (can't act), then is "paralysed" (can still move, can't attack) for a moment.
#
# Knockback is (strength in tiles/s, duration in s): the push is strength * duration tiles.
KNOCKBACK_SCALE = 1.12             # EVERY shove in the game (player hits, mob hits, guards, animals,
                                   # arrows) is stretched by this.  1.0 = the numbers below as written.
KNOCKBACK_SWING_WEIGHT = 0.65      # how much of a push follows the SWING direction (the rest is
                                   # straight away from the attacker's centre)
MOB_KNOCKBACK = (4.0, 0.12)        # player hits a mob / animal: 0.48 tile  (was 4.5 -> 0.54)
PLAYER_KNOCKBACK = (3.1, 0.15)     # a mob hits the player:       0.465 tile (was 3.5 -> 0.525)
# "Paralysis": seconds after a hit during which the target can't START an attack. Counted from
# the hit, so it includes the slide. Guards are exempt (they must keep fighting back).
HIT_STUN_MONSTER_S = 0.45
HIT_STUN_PLAYER_S = 0.30
# The hit FLINCH animation (entities/hurt_anim.py) is derived from the stun so the two can't drift
# apart: the flinch is the stun minus a short recovery beat. The player has none (you can swing
# again the instant the flinch ends); a mob gets HURT_RECOVERY_MONSTER_S of standing straight up
# again before it may attack. Retune a stun and its flinch follows (the animation never outlasts
# the stun, and never drops below HURT_ANIM_MIN_S).
HURT_RECOVERY_PLAYER_S = 0.0
# Animals have no attack to lock out: a weapon hit just makes them stand staggered this long
# (the knockback slide counts toward it) before they bolt. Kept under the player's 0.25 s swing
# interval so a sheep can't be frozen in place forever by repeated hits.
HIT_STAGGER_ANIMAL_S = 0.20
HURT_RECOVERY_MONSTER_S = 0.15
HURT_ANIM_MIN_S = 0.10


def flinch_for_stun(stun_s: float, recovery_s: float = 0.0) -> float:
    """Length of the hit flinch for a creature stunned `stun_s` seconds by a hit."""
    return max(HURT_ANIM_MIN_S, min(stun_s, stun_s - recovery_s))
# Attack lunge: how far (tiles) the attacker steps along its swing while swinging.
PLAYER_LUNGE_TILES = 0.30          # spread over the wind-up + strike frames of a player swing
MONSTER_LUNGE_TILES = 0.22         # spread over a monster's strike frame

CARDINALS = ("right", "down", "left", "up")          # clockwise from angle 0


# ── Angles ──────────────────────────────────────────────────────────────────

def unit(angle: float) -> pygame.Vector2:
    """Unit vector pointing along `angle`."""
    return pygame.Vector2(math.cos(angle), math.sin(angle))


def angle_of(vx: float, vy: float) -> float:
    """Angle (radians, screen space) of the vector (vx, vy)."""
    return math.atan2(vy, vx)


def angle_diff(a: float, b: float) -> float:
    """Signed shortest turn from `a` to `b`, in (-pi, pi]."""
    d = (b - a + math.pi) % math.tau - math.pi
    return math.pi if d == -math.pi else d


def facing_from_vector(vx: float, vy: float, current: str | None = None, ratio: float = 1.0) -> str:
    """Which of the four sprite directions a vector points closest to.

    `current` + `ratio` add hysteresis: once facing along an axis the vector has to be `ratio`
    times stronger on the other axis before the facing flips, so a mouse (or a target) sitting
    near a 45 degree diagonal does not make the sprite flicker between two poses.
    """
    ax, ay = abs(vx), abs(vy)
    if current in ("left", "right"):
        horizontal = not (ay > ax * ratio)
    elif current in ("up", "down"):
        horizontal = ax > ay * ratio
    else:
        horizontal = ax >= ay
    if horizontal:
        return "right" if vx >= 0 else "left"
    return "down" if vy >= 0 else "up"


def facing_from_angle(angle: float, current: str | None = None, ratio: float = 1.0) -> str:
    return facing_from_vector(math.cos(angle), math.sin(angle), current, ratio)


_FACING_ANGLES = {"right": 0.0, "down": math.pi / 2, "left": math.pi, "up": -math.pi / 2}


def facing_angle(facing: str) -> float:
    """The angle of one of the four sprite directions (the reverse of facing_from_angle)."""
    return _FACING_ANGLES.get(facing, math.pi / 2)


# ── Sector tests ────────────────────────────────────────────────────────────

def sector_hits_rect(origin, angle: float, radius: float, arc: float, rect: pygame.Rect) -> bool:
    """True if the sector (origin, aim `angle`, reach `radius`, total width `arc` radians)
    overlaps `rect`.

    The rectangle counts as soon as ANY part of it is inside the slice: the nearest point, the
    centre, corners and edge midpoints are tried, plus a fan of points through the slice itself
    (so a big box straddling one edge of the arc is still found).
    """
    ox, oy = float(origin[0]), float(origin[1])
    left, right, top, bottom = rect.left, rect.right, rect.top, rect.bottom
    nx = min(max(ox, left), right)
    ny = min(max(oy, top), bottom)
    r2 = radius * radius
    if (nx - ox) ** 2 + (ny - oy) ** 2 > r2:
        return False                         # out of reach altogether
    if nx == ox and ny == oy:
        return True                          # the origin is inside the box

    half = arc / 2.0
    ax, ay = math.cos(angle), math.sin(angle)
    cos_half = math.cos(half)

    def inside(px: float, py: float) -> bool:
        vx, vy = px - ox, py - oy
        d2 = vx * vx + vy * vy
        if d2 > r2:
            return False
        if d2 == 0.0:
            return True
        return ax * vx + ay * vy >= cos_half * math.sqrt(d2)

    cx, cy = (left + right) / 2.0, (top + bottom) / 2.0
    pts = [(nx, ny), (cx, cy),
           (left, top), (right, top), (left, bottom), (right, bottom),
           (cx, top), (cx, bottom), (left, cy), (right, cy)]
    for px, py in pts:
        if inside(px, py):
            return True
    # A fan of points through the slice: catches a box that is big or sits across an edge.
    for k in (-1.0, -0.5, 0.0, 0.5, 1.0):
        a = angle + k * half
        dx, dy = math.cos(a), math.sin(a)
        for f in (0.2, 0.4, 0.6, 0.8, 1.0):
            px, py = ox + dx * radius * f, oy + dy * radius * f
            if left <= px <= right and top <= py <= bottom:
                return True
    return False


def hit_push_direction(origin, swing_angle: float, target_center,
                       swing_weight: float = KNOCKBACK_SWING_WEIGHT) -> pygame.Vector2:
    """Which way a hit pushes its target: mostly ALONG the swing (so a blow aimed down the cone's
    edge doesn't spin the target sideways), partly straight away from the attacker's centre.
    Falls back to the pure swing direction when the two coincide / cancel out."""
    swing = unit(swing_angle)
    away = pygame.Vector2(float(target_center[0]) - float(origin[0]),
                          float(target_center[1]) - float(origin[1]))
    if away.length_squared() < 1e-9:
        return swing
    push = swing * swing_weight + away.normalize() * (1.0 - swing_weight)
    return push if push.length_squared() > 1e-9 else swing


def sector_polygon(origin, angle: float, radius: float, arc: float, steps: int = 10) -> list:
    """Outline of a sector as a list of (x, y) points (for drawing / the F3 debug overlay)."""
    ox, oy = float(origin[0]), float(origin[1])
    half = arc / 2.0
    pts = [(ox, oy)]
    for i in range(steps + 1):
        a = angle - half + arc * i / steps
        pts.append((ox + math.cos(a) * radius, oy + math.sin(a) * radius))
    return pts