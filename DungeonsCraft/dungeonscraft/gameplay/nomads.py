"""
nomads.py
---------
Villagers who leave their village and live at the player's base, Minecraft-style.

  * LEAD   - an item. Right-click a villager with it to put him on a lead; he follows you.
             Right-click him again to let go (you get the lead back). If you let go far
             enough from his village he SETTLES where you are: he becomes a "nomad".
  * A nomad is no longer tied to his village's generated houses. Like a Minecraft villager
    he claims the nearest free BED (one the player placed, never one inside a village) and
    the WORKSTATION block for his profession (composter, anvil, crafting table, cauldron,
    furnace). (Village villagers work the same way now -- see VillageManager's claims -- they
    just look inside their own village.) With both he sleeps in the bed and works / trades at the block; without a
    workstation he cannot trade ("Needs a <block> nearby").
  * His old village bed is left vacant, so the village can raise a new child into it
    (see VillageManager._life_cycle).

Everything that is pure data or pure drawing lives here; the game logic that needs the world
(claiming blocks, saving, spawning) is in VillageManager, the following behaviour in VillagerElf.
"""

from __future__ import annotations

import pygame

from dungeonscraft.world.composting import COMPOSTER_SYMBOLS

LEAD = "lead"

# Leash behaviour (tiles)
LEASH_SLACK_TILES = 2.5      # closer than this the villager just stands by you
LEASH_RUN_TILES = 6.0        # further than this he hurries to catch up
LEASH_RUN_MUL = 1.6
LEASH_BREAK_TILES = 14.0     # the lead snaps if you get further away than this

# Settling
NOMAD_FAR_TILES = 12         # let go more than this far outside his village -> he settles here
NOMAD_CLAIM_RADIUS = 24      # beds within this many tiles of him can be claimed
NOMAD_JOB_RADIUS = 20        # his workstation must be within this many tiles of his bed
NOMAD_KEY_BASE = 1000        # nomad record keys are "<cx>,<cy>#<1000+n>" (origin village + number)
NOMAD_RETRY_S = 2.0          # a homeless nomad looks for a bed / workstation this often

# profession -> (job-site object symbol, what the player calls it)
JOBSITE_BY_PROFESSION: dict[str, tuple[str, str]] = {
    "farmer":     ("Co", "composter"),
    "smith":      ("An", "anvil"),
    "builder":    ("Tc", "crafting table"),
    "alchemist":  ("Ck", "cauldron"),
    "prospector": ("Fu", "furnace"),
    "librarian":  ("Le", "lectern"),
}

ITEM_NAMES = {LEAD: "Lead"}
ITEM_HINTS = {LEAD: "RMB villager / animal: Leash"}


def jobsite_symbol(profession: str) -> str | None:
    e = JOBSITE_BY_PROFESSION.get(profession)
    return e[0] if e else None


def jobsite_symbols(profession: str) -> set[str]:
    """EVERY object symbol that counts as `profession`'s workstation. Usually just one, but a
    composter changes symbol as it fills (Co, Co1..Co7) and is the farmer's job block at every level."""
    e = JOBSITE_BY_PROFESSION.get(profession)
    if not e:
        return set()
    return set(COMPOSTER_SYMBOLS) if e[0] == "Co" else {e[0]}


def is_jobsite(profession: str, symbol) -> bool:
    return symbol in jobsite_symbols(profession)


def jobsite_name(profession: str) -> str | None:
    e = JOBSITE_BY_PROFESSION.get(profession)
    return e[1] if e else None


def with_article(noun: str) -> str:
    """'an anvil', 'a furnace'."""
    return ("an " if noun[:1].lower() in "aeiou" else "a ") + noun


class NomadSpec:
    """Stands in for a VillagerSpec for a villager who is not one of the village generator's
    residents: a nomad at the player's base, or a baby born in a village. Its claims live on the
    saved record (world coordinates), so this is just a view of it."""
    extra = True
    bed = (0, 0)             # never used: a nomad's bed is bed_w
    home_stand = None
    work_stand = None
    jobsite = None

    def __init__(self, rec):
        self._rec = rec
        self.key = rec.key

    @property
    def nomad(self) -> bool:
        return self._rec.nomad

    @property
    def profession(self) -> str:
        return self._rec.profession

    @property
    def name(self) -> str:
        return self._rec.name

    @property
    def bed_w(self):
        return self._rec.bed_w

    @property
    def stand_w(self):
        return self._rec.bed_stand_w

    @property
    def jobsite_symbol(self) -> str | None:
        return jobsite_symbol(self._rec.profession)