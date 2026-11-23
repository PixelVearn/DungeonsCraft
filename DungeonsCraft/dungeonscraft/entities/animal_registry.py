"""Every passive animal species, by its save-file name (mirrors monster_registry)."""
from dungeonscraft.entities.chicken import Chicken
from dungeonscraft.entities.cow import Cow
from dungeonscraft.entities.sheep import Sheep

ANIMAL_CLASSES = {cls.SPECIES: cls for cls in (Sheep, Cow, Chicken)}