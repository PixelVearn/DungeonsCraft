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
