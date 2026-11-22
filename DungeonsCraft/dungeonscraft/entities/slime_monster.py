"""
slime_monster.py
----------------
Slime: slow, weak and simple. It has no weapon -- it hurts you just by
touching you (the touch-damage check in game_panel), exactly like the old
green slime did.

Art: monster/slime/move/slime1-3.png         (3 frames, used for every direction)
     monster/slime/death/slime_death1-5.png  (5 frames)
"""
from dungeonscraft.entities.monster import Monster


class Slime(Monster):
    SPRITE_NAME = "slime"
    MOVE_FRAME_COUNT = 3
    DEATH_FRAME_COUNT = 5

    MAX_HP = 5      # was 3: one stone sword hit killed it; now it takes two
    SPEED = 45
    AGGRO_TILES = 7

    # A slime drops ONLY slime balls (always 1-2): no coin or potion. LOOT_CHANCE 0 switches the
    # usual coin-or-potion drop off (see Monster.LOOT_CHANCE).
    DROPS = (("slime_ball", 1, 2),)
    LOOT_CHANCE = 0.0

    # Slimes keep squishing even when standing still.
    ALWAYS_ANIMATE = True
    ANIM_FRAME_TIME = 0.18

    DEATH_FRAME_TIME = 0.10
    # Death frames 4 and 5 are the loose droplets left after the slime
    # bursts -- no blob left on the ground, so no shadow under them either.
    NO_SHADOW_DEATH_FRAMES = (4, 5)
    FLIP_DEATH_WHEN_LEFT = False    # a blob has no facing: always show the art as drawn

    # deals_touch_damage stays True (inherited from Monster).
    # Like a Minecraft zombie: after it hits, it waits this long before it can hit again.
    TOUCH_ATTACK_COOLDOWN = 1.0
    HIT_PARTICLES = "hit_slime"      # green goo flies off instead of blood