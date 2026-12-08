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
# An arrow that hits anything solid (wall, tree, door, fence, chest ...) -- or runs out of range and
# falls -- STAYS where it is, stuck, until it despawns. Walk up to it before then and you get it
# back with a 50 % chance (otherwise it breaks), like Minecraft.
ARROW_RECOVER_CHANCE = 0.5
ARROW_STUCK_LIFETIME_S = 60.0     # Minecraft: an arrow in a block despawns after 1 minute
ARROW_STUCK_MAX = 48              # at most this many stuck arrows at once (the oldest vanish first)
ARROW_PICKUP_RADIUS_TILES = 0.85  # how close the player has to get to pick one up
ARROW_EMBED_TILES = 0.5           # fallback depth (tiles from the surface) when the block hit is unknown;
                                  # normally the arrow is buried to the CENTRE of the block it hit
ARROW_HEAD_HIDDEN_ART_PX = 3      # art pixels of the arrowhead that are "inside" the wall
ARROW_PICKUP_CHANCE_HIT = 0.35    # an arrow that hit a creature (never sticks): it may drop, or break

# ── what stops a flying arrow / egg ──────────────────────────────────────────
# Only WALLS, DOORS and TREES stop it (it sticks in them). Every other solid object -- chests,
# crafting table, furnace, anvil, fence, campfire, bed, sign, composter, ... -- is flown over.
# Water, holes and lava are flown over too. (Open doors are not solid, so they let it through.)
ARROW_BLOCK_TILES = frozenset({"#", "V", "S", "g", "i", "b", "Q"})   # wall, void, stone, ore walls, obsidian
ARROW_BLOCK_OBJECTS = frozenset({
    "Wr", "Ws", "Ww", "Wm", "Wq", "Wo", "Wn", "Wk", "Wf",     # placed wall objects (rock / dungeon / wood / smooth stone / obsidian)
    "h",                              # a house block
    "|", "Cd", "Fd", "Nd", "Id",                  # closed wooden / castle door, closed dungeon (iron bars) door
    "T",                              # tree
})


# A tree only stops an arrow that goes through its TRUNK -- a small square in the middle of the
# tree's tile. An arrow passing the edges or corners of the tile flies on by.
ARROW_TREE_OBJECTS = frozenset({"T"})
ARROW_TREE_HIT_TILES = 0.36       # side of the trunk's hit area, as a fraction of a tile


def tree_trunk_box(tx: int, ty: int, tile_size: int) -> tuple[int, int, int]:
    """(left, top, side) in pixels of the centred trunk hit area of the tree on cell (tx, ty)."""
    side = max(2, int(tile_size * ARROW_TREE_HIT_TILES)) // 2 * 2     # even, so it centres exactly
    left = tx * tile_size + (tile_size - side) // 2
    top = ty * tile_size + (tile_size - side) // 2
    return left, top, side


def arrow_blocks(tile_char, object_symbol) -> bool:
    """Does the map tile `tile_char` / the placed object `object_symbol` on a cell stop an arrow?"""
    return tile_char in ARROW_BLOCK_TILES or object_symbol in ARROW_BLOCK_OBJECTS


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