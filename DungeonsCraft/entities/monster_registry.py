"""
monster_registry.py
-------------------
The one place that maps a monster's name (as stored in chunk
`monster_placements`, spawn tables, ...) to its class. To add a new monster,
create its class and add one line here -- nothing else needs to know.
"""
from dungeonscraft.entities.slime_monster import Slime
from dungeonscraft.entities.undead_monster import Undead

MONSTER_CLASSES = {
    "slime":  Slime,
    "undead": Undead,
}
