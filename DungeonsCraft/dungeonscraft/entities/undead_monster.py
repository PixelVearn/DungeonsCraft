"""
undead_monster.py
-----------------
Undead: always hostile, tougher than a slime, and fights with its weapon
instead of touching you. See melee_monster.py for how it swings and
positions itself.

Art: monster/undead/move/undead1-12.png            (down, right, up, left x 3 frames)
     monster/undead/attack/undead_att_d&u1-6.png   (1-3 down, 4-6 up)
     monster/undead/attack/undead_att_l&r1-6.png   (1-3 left, 4-6 right)
     monster/undead/death/undead_death1-4.png
     monster/undead/stan/undead_stan1-2.png        (the hit flinch; see HURT_ART_FOLDER)
"""
from dungeonscraft.entities.melee_monster import MeleeMonster


class Undead(MeleeMonster):
    SPRITE_NAME = "undead"
    HIT_PARTICLES = "hit_undead"
    DIRECTIONAL_MOVE = True
    MOVE_FRAME_COUNT = 12
    DEATH_FRAME_COUNT = 4
    # The flinch uses the dedicated "stand" art instead of the first two death frames.
    HURT_ART_FOLDER = "stan"
    HURT_ART_FRAME_COUNT = 2

    MAX_HP = 5
    SPEED = 50
    AGGRO_TILES = 9

    # Its main loot is bones: ALWAYS 1-2 of them. The usual coin-or-potion drop only comes
    # now and then (25% of kills -> a coin on about 17% of kills, a potion on about 8%).
    DROPS = (("bone", 1, 2),)
    LOOT_CHANCE = 0.25

    ATTACK_DAMAGE = 3
    # Slow, heavy swing: long wind-up so it can be seen coming.
    ATTACK_FRAME_TIMES = (0.30, 0.12, 0.18)
    ATTACK_COOLDOWN = 0.85
    # In the left/right art the slash arc is already on screen from the very
    # first frame, but the hit used to wait for frame 2 (0.30s) -- so the sword
    # visibly swung and only then did it hurt. Land it shortly after the swing
    # starts for sideways swings (a swing aimed nearest to left / right). Up/down art
    # shows its arc on frame 2, so those already line up and keep the default.
    ATTACK_HIT_START = {"left": 0.10, "right": 0.10}
    # Its weapon sweeps a wide arc but only reaches 1 tile from the body centre in EVERY direction
    # (left = right = up = down), an 80 degree slice aimed straight at its target, from any angle
    # -- see melee_monster.py.
    ATTACK_REACH_TILES = 1.0
    ATTACK_ARC_DEGREES = 80.0