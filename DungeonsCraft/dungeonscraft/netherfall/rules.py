"""Netherfall's dimension rules, Minecraft-Nether style.  Kept as plain data so they are easy to tweak."""

# item -> message shown when you try to place it here
BLOCKED_PLACEMENTS = {
    "bed": "Beds can't be placed in Netherfall.",
    "sapling": "Nothing grows in Netherfall.",
    "wheat_seeds": "Nothing grows in Netherfall.",
    "sugar_cane": "Nothing grows in Netherfall.",
}
WATER_MESSAGE = "The water evaporates in Netherfall!"
NETHER_LAVA_STEP = 0.5      # lava flows 3x faster than in the overworld (Minecraft: 10 ticks vs 30)
OVERWORLD_LAVA_STEP = 1.5
NETHER_DARKNESS = 105       # dim and red-lit instead of the pitch-black dungeon alpha (245)

# Portals work like Minecraft's: you have to STAND in the gate for a few seconds (the screen turns violet
# and wobbles), step out and the charge drains away again.  Nothing happens the instant you touch it.
PORTAL_CHARGE_TIME = 4.0    # seconds standing in an open gate before it takes you through
PORTAL_DECAY_RATE = 2.0     # the charge drains this many times faster than it fills once you step out