"""Shared Netherfall constants (kept import-light: no pygame here)."""
from dungeonscraft.world.world_state import DEPTH_NETHER, CHUNK_W, CHUNK_H   # noqa: F401

# -- Vearn's Obsidian Sanctum: chunk (0, 0) of the Netherfall depth ---------------------------
ARENA_CHUNK = (0, 0)
ARENA_CENTER = (20, 15)          # chunk-local tile (lx, ly) of the middle of the arena
ARENA_RADIUS = 7.6               # walkable floor radius, in tiles (a 20x14-tile screen shows the whole floor)
ARRIVAL_LOCAL = (20, 21)         # where you appear after the skull gate: INSIDE the sealed arena, south of the middle

# -- skull gate tile characters (ground tiles; Greek letters are free: see world/furniture.py) --
GATE_FRAME_EMPTY = "\u03a9"      # Omega  frame, no skull yet
GATE_FRAME_SKULL = "\u03a8"      # Psi    frame holding a cursed skull
GATE_FRAME_LIT   = "\u039b"      # Lambda frame whose gate is complete (eyes glow)
GATE_CORE        = "\u039e"      # Xi     the 3x3 floor inside the ring while it is still dormant
GATE_OPEN        = "\u03a6"      # Phi    the swirling, open gate -- step on it to travel
GATE_CHARS = frozenset({GATE_FRAME_EMPTY, GATE_FRAME_SKULL, GATE_FRAME_LIT, GATE_CORE, GATE_OPEN})
GATE_FRAME_CHARS = frozenset({GATE_FRAME_EMPTY, GATE_FRAME_SKULL, GATE_FRAME_LIT})

SKULL_ITEM = "cursed_skull"
NETHER_WOOD_ITEMS = ("crimson_stem", "crimson_plank", "crimson_wall")

# -- Vearn ----------------------------------------------------------------------------------
VEARN_MAX_HP = 150

SEAL_RING_WIDTH = 1.3            # the obsidian ring is sealed out to ARENA_RADIUS + this (see nether_gen._stamp_sanctum)