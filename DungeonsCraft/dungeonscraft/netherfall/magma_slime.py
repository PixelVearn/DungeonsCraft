"""
magma_slime.py -- the red fire slime of Netherfall.

A recoloured, tougher slime: it hurts MORE than a green slime, SETS YOU ON FIRE when it touches you,
is immune to lava and fire, and trails flames and embers while it hops about.
Art: monster/magma_slime/move/magma_slime1-3.png, death/magma_slime_death1-5.png
     (generated from the green slime by tools/make_netherfall_assets.py)
"""
from dungeonscraft.entities.slime_monster import Slime
from dungeonscraft.rendering.lighting import LightKind


class MagmaSlime(Slime):
    SPRITE_NAME = "magma_slime"
    LIGHT = LightKind.MAGMA_SLIME      # its fiery body glows (dimmer than a torch)

    MAX_HP = 8              # green slime: 5
    SPEED = 52              # green slime: 45
    AGGRO_TILES = 8
    DROPS = (("coal", 1, 2), ("slime_ball", 1, 1))

    # touch damage (green slime = Panel.MONSTER_TOUCH_DAMAGE = 2) + the fire it carries
    TOUCH_DAMAGE = 3
    IGNITE_SECONDS = 4.0    # the player burns this long after being touched (1 dmg / 1.5 s)
    TOUCH_ATTACK_COOLDOWN = 1.2

    fire_immune = True      # lava.update_entity: never burns, never takes lava damage
    fire_magic_immune = True     # the Fire Tome does nothing to it
    FIRE_AURA = True        # game_panel keeps flame particles rising off it
    FIRE_AURA_RATE = 9.0

    HIT_PARTICLES = "hit_magma"