"""
doors.py
--------
Hand-operated doors: every CLOSED door symbol and its OPEN twin, in one place.

    "|"   wooden door, closed (solid)        "D"    wooden door, open (walkable)
    "Cd"  castle door, closed (solid)        "Cdo"  castle door, open (walkable)

They behave identically (right-click / E toggles them, villagers open them on their way and shut
them behind, monsters never open them, arrows stop at a closed one); only the art differs.  The
castle door (Tiles1 c10,r13 closed / c11,r13 open) is NOT craftable and not breakable: it is only
placed by the city generator, on noble mansions, the keep and the castle barracks.

The iron-bars dungeon door ("Id"/"Io") is NOT here: it answers to levers only.
"""
from __future__ import annotations

WOOD_DOOR, WOOD_DOOR_OPEN = "|", "D"
CASTLE_DOOR, CASTLE_DOOR_OPEN = "Cd", "Cdo"

OPEN_OF = {WOOD_DOOR: WOOD_DOOR_OPEN, CASTLE_DOOR: CASTLE_DOOR_OPEN}        # closed -> its open twin
CLOSED_OF = {v: k for k, v in OPEN_OF.items()}                               # open -> its closed twin

CLOSED_DOORS = frozenset(OPEN_OF)
OPEN_DOORS = frozenset(CLOSED_OF)
ALL_DOORS = CLOSED_DOORS | OPEN_DOORS
