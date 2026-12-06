"""
monster_registry.py
-------------------
The one place that maps a monster's name (as stored in chunk
`monster_placements`, spawn tables, ...) to its class. To add a new monster,
create its class and add one line here -- nothing else needs to know.
"""
from dungeonscraft.entities.slime_monster import Slime
from dungeonscraft.entities.undead_monster import Undead
from dungeonscraft.netherfall.magma_slime import MagmaSlime
from dungeonscraft.netherfall.vearn import Vearn

MONSTER_CLASSES = {
    "slime":  Slime,
    "undead": Undead,
    "magma_slime": MagmaSlime,    # Netherfall
    "vearn": Vearn,               # Netherfall boss
}