"""
breakables.py
-------------
Sandbox-mode "break objects with your attack" system, plus ore mining.

Pieces:
  1. BREAKABLE_HP    — how many hits each object type takes to break
  2. BREAK_DROPS      — what item (and how many) you get when it breaks
  3. TOOL_TIERS        — pickaxe tier ordering, used to gate which ores
                         can be mined with which pickaxe (Minecraft-style)

The particle engine (break-effect bursts AND continuous fire) used to
live at the bottom of this file — it's now in particles.py instead,
since it has nothing to do with breaking/mining specifically (fire
particles for a burning furnace are the clearest example) and doesn't
belong buried in a file named after an unrelated system. Import
ParticleSystem / FireParticleSystem from particles, not from here.

Object symbols (from object_registry / dungeon_generator):
  "T"                         — tree
  "Wr", "Ws", "Ww"            — sandbox wall objects: rock / stone / wood
  "F", "Sf", "Smf"            — fences: wooden / stone / smooth stone.
                                 All are pickaxe- or axe-category for the
                                 mining speed bonus; the stone ones are
                                 never tool-gated (a pickaxe is simply the
                                 fast way through them).
  "#"                         — map-tile wall (rock/stone/wood depending
                                 on the local wall_type — see game_panel's
                                 _local_wall_type_at)
  "g", "i", "b"               — map-tile ORE walls: gold / iron / coal.
                                 Require a pickaxe equipped to damage at
                                 all, and a minimum pickaxe tier per ore
                                 (see ORE_MIN_TIER) — hitting one with the
                                 wrong tool, or no pickaxe, does nothing.
  rail symbols (rH, rV, rHL,
  rHM, rHR, rVT, rVM, rVB,
  rTL, rTR, rBL, rBR)         — rails, all collapse to the same "rail" type

Wall kinds are distinct: "wall_rock", "wall_stone", "wall_wood" each have
their own drop item, matching how the wall actually looked (a stone wall
drops stone, not rock — same idea as wood dropping wood, not rock).

Anything not listed here is NOT breakable by attacking (doors, houses,
coins, potions stay exactly as they are — see the module docstring
below for why). Crafting Table / Furnace / Anvil / Chest ARE breakable
(see _STATION_KIND / _CONTAINER_KIND below) — hit one enough times and
it drops back into an item, same as chopping it out in Minecraft.
Furnace and Anvil additionally require a pickaxe to break at all (same
gating idea as ore), since they're stone/metal, not wood. The Torch
breaks in a single hit, same as real Minecraft. Sign also breaks in a
single hit, both the free-standing ("Sg") and wall-mounted ("Sw")
forms — see _DECOR_KIND.

Sugar cane ("Sc1" short / "Sc2" tall, see game_panel.SUGAR_STAGES) is a
one-hit plant like wheat: a short stalk gives its cane back, a fully grown
one always gives three.  It is not solid and drops itself.
"""

from __future__ import annotations

from dungeonscraft.world.object_registry import RAIL_SYMBOLS
from dungeonscraft.world import furniture
from dungeonscraft.world import flags
from dungeonscraft.world.composting import COMPOSTER_SYMBOLS
from dungeonscraft.world.plants import PLANT_KIND_BY_SYMBOL, PLANT_HP, PLANT_DROPS

# Sandbox wall object symbol -> wall kind suffix
_WALL_OBJECT_KIND = {"Wr": "wall_rock", "Ws": "wall_stone", "Ww": "wall_wood",
                     "Wm": "wall_smooth", "Wq": "wall_smooth_nether", "Wo": "wall_obsidian",
                     "Wn": "wall_crimson",      # Netherfall: a wall of crimson planks
                     "Wk": "wall_nether_rock",  # Netherfall: the red rock outcrops
                     "Wf": "wall_fortress"}     # Netherfall: nether-brick fortress wall

# Map-tile ore wall symbol -> ore kind
# "Q" = obsidian (water met a lava source, see lava.py): mined like an ore, but only with an IRON pickaxe
_ORE_TILE_KIND = {"g": "ore_gold", "i": "ore_iron", "b": "ore_coal", "Q": "ore_obsidian"}

# Map-tile FLOOR symbol -> floor kind — wood/stone floor tiles the player
# can dig up with a shovel, same idea as ore needing a pickaxe. "N"/"O"
# are used both by player-placed floor and by naturally-generated wood/
# stone floor (mineshaft, the special house/stronghold rooms) — no
# distinction is made between the two, same as walls already don't
# distinguish "natural rock" from "player-placed rock wall".
_FLOOR_TILE_KIND = {
    "N": "floor_wood", "O": "floor_stone",
    ".": "floor_grass", "x": "floor_sand",
    # "9" (road) isn't placed from an item — it's tilled in place with a
    # shovel (RMB on grass/dirt) — so digging it back up (LMB) drops
    # nothing either, same "undo a tool action, not a placed block"
    # logic as Minecraft farmland.
    "9": "floor_road",
    # "f" (farmland) is tilled with a hoe, so digging it up with a shovel gives plain dirt back and
    # drops nothing (same "undo a tool action" logic as the road above).
    "f": "floor_farmland", "w": "floor_farmland",     # dry / watered farmland
    # "M" (plain dirt) is dug with a shovel too — but unlike every other
    # floor it doesn't reveal anything underneath: it leaves a HOLE ("H").
    # Hole tiles are solid and drawn with autotiled shores (see
    # shore_autotile.py); pour a dirt item back into one to fill it in.
    "M": "floor_dirt",
    # Netherfall's own ground blocks (netherfall/floors.py) -- they follow their overworld analogs' rules.
    "\ue100": "floor_netherrack",   # base layer: dug -> a hole, gives netherrack
    "\ue101": "floor_nylium", "\ue102": "floor_soul_sand", "\ue103": "floor_basalt",
    "\ue104": "floor_nether_brick", "\ue105": "floor_crimson",
}

# Placed crafting-station object symbol -> station kind
_STATION_KIND = {"Tc": "station_table", "Fu": "station_furnace", "An": "station_anvil", "En": "station_enchant"}

# Other placeable object symbols that are breakable but aren't "stations"
# (no crafting grid attached to them).
# "c" is the CLOSED chest sprite only — you can't attack while a chest's
# UI is open (chest_open pauses attacking), so "C" (open) never needs an
# entry here. "cm"/"cs" are the mineshaft/stronghold loot-table variants —
# visually identical to "c", same HP/drop/particles, they just remember
# which loot table to roll from when first opened or broken unopened.
_CONTAINER_KIND = {"c": "chest", "cm": "chest", "cs": "chest", "ct": "chest", "Bk": "bookshelf"}
_LIGHT_KIND = {"L": "torch"}
# Simple placeable decorations with no special mechanics of their own —
# lever can ALSO be wall-mounted (see game_panel.py's wall_torches dict,
# which stores "Lv" the exact same way it stores "L"), so this same kind
# lookup has to work whether the "Lv" symbol is found in world.objects
# (free-standing) or world.wall_torches (wall-mounted).
#
# Sign is similar but uses TWO distinct symbols instead of one shared
# symbol like lever: "Sg" (free-standing, in world.objects) and "Sw"
# (wall-mounted, in world.wall_torches) each map to their own sprite —
# see object_registry.py — since the two forms need to actually look
# different (post vs. no-pillar), unlike a lever which looks the same
# either way. Both symbols share this one "sign" kind here since
# breaking either one is identical in every other respect (same HP,
# same drop, same text-state cleanup — see game_panel.py's
# _hit_breakable_objects).
_DECOR_KIND = {"Lv": "lever", "F": "fence", "Sf": "stone_fence",
               "Smf": "smooth_stone_fence", "Nf": "crimson_fence",
               "Ff": "fortress_fence", "Qf": "smooth_nether_fence", "K": "campfire", "Bd": "bed",
               "Sg": "sign", "Sw": "sign",
               # Cauldron-on-campfire: breaks into the cauldron item and
               # leaves the campfire behind (see game_panel break branch).
               "Ck": "cauldron",
               # Composter: plain solid furniture (farmer job block).
               **{s: "composter" for s in COMPOSTER_SYMBOLS},   # every fill level (see composting.py)
               # "Le": the plain lectern elf-village houses are furnished with.
               # Simple furniture -- NOT a crafting station (no UI, no craft
               # grid). Breakable so it isn't an immovable prop.
               "Le": "lectern",
               # Bell: wall-mounted only (stored in wall_torches, like a
               # torch/lever). Hitting it RINGS it; it only breaks when
               # hit with a pickaxe (see game_panel._hit_breakable_objects).
               "Bl": "bell",
               # Cobweb: 4 variants (same art, flipped). Not solid; slows whoever is inside (game_panel).
               **{f"Cw{i}": "cobweb" for i in range(4)}}
# A planted-but-still-growing sapling — breakable (gives the sapling
# back, same as Minecraft) so a misplaced one isn't stuck forever.
# Distinct from the "sapling" ITEM you hold/place; this is the KIND for
# the "Y" object symbol it becomes once planted (see game_panel.py's
# _place_block/_tick_sapling_growth).
_SAPLING_KIND = {"Y": "sapling_planted"}
# Wheat crop (see game_panel._tick_sapling_growth): stages 1-3 are still growing (breaking one just
# gives the seed back), stage 4 is ripe (wheat + seeds).  Not solid, 1 hit like any plant.
_WHEAT_KIND = {"Wh1": "wheat_young", "Wh2": "wheat_young", "Wh3": "wheat_young", "Wh4": "wheat_ripe"}
# Sugar cane (see game_panel.SUGAR_STAGES): a short stalk gives its cane back, a fully
# grown one always gives three (see BREAK_DROPS below).
_SUGAR_KIND = {"Sc1": "sugar_young", "Sc2": "sugar_ripe"}
# "|" is the CLOSED door only — same reasoning as chest: you can't attack
# while a door is being toggled, and breaking an open door doesn't make
# much sense anyway (close it first, same as everything else here).
_DOOR_KIND = {"|": "door", "Nd": "crimson_door", "Fd": "fortress_door"}
# The iron-bars "Dungeon Door" — a tougher, metal-tier door. Same closed-
# only reasoning as the wood door above.
_DUNGEON_DOOR_KIND = {"Id": "dungeon_door"}

# Pickaxe tool tiers, ordered weakest to strongest for DISPLAY/RANK
# comparisons only (e.g. "is this tool an upgrade over that one").
# Deliberately NOT what ore-mining gates check — see MINING_LEVEL
# below for that. Gold sits at the end here because it IS the
# strongest material by simple linear reputation/crafting-cost
# ordering, but its actual mining capability is much weaker than that
# position implies — real Minecraft's golden pickaxe has "mining
# level 0, the same as a wooden pickaxe" (can mine stone/coal, but
# NOT iron or gold ore), despite being fast and expensive. A single
# linear list can't represent both "gold is the priciest/rank-highest
# material" and "gold can't mine what iron can" at once, so this file
# keeps them as two separate concepts entirely.
TOOL_TIERS = ["wood", "stone", "iron", "gold"]


def tool_tier_rank(tier: str | None) -> int:
    """Index of a pickaxe tier in TOOL_TIERS, or -1 if not a recognised
    tier / no pickaxe at all. Used for simple "is A better than B"
    comparisons (damage, durability) — NOT for ore-mining gates, which
    use MINING_LEVEL/can_mine_ore below instead, since gold's real
    mining capability doesn't follow this same linear order (see this
    list's own comment above)."""
    if tier is None or tier not in TOOL_TIERS:
        return -1
    return TOOL_TIERS.index(tier)


# Real Minecraft mining LEVEL per pickaxe tier — a SEPARATE concept
# from TOOL_TIERS' linear rank, specifically because gold doesn't fit
# that single ordering (see TOOL_TIERS' own comment). Confirmed
# directly from the golden pickaxe's own wiki page: "mining level of
# 0, the same as a wooden pickaxe" — gold and wood share the bottom
# mining level despite gold outranking wood in TOOL_TIERS. This is
# what ORE_MIN_TIER/can_mine_ore below actually check now, fixing a
# real pre-existing bug in this file: the OLD single-list model let a
# golden pickaxe mine gold ore (since gold ranked >= iron in
# TOOL_TIERS), when real Minecraft explicitly cannot.
MINING_LEVEL: dict[str, int] = {"wood": 0, "gold": 0, "stone": 1, "iron": 2}


def mining_level_rank(tier: str | None) -> int:
    """Mining LEVEL of a pickaxe tier (not its TOOL_TIERS rank — see
    MINING_LEVEL's own comment), or -1 for no pickaxe / unrecognised
    tier."""
    if tier is None or tier not in MINING_LEVEL:
        return -1
    return MINING_LEVEL[tier]


# Minimum pickaxe MINING LEVEL required to mine each ore (Minecraft-
# style gating), expressed as the tier whose mining_level_rank is the
# floor — kept as tier names (not raw ints) so the rest of this file's
# gating functions read the same way they always did; can_mine_ore
# below is what actually compares mining_level_rank(), not
# tool_tier_rank(), so a golden pickaxe genuinely can't mine iron/gold
# ore now, matching vanilla, even though "gold" still sorts after
# "iron" in the separate TOOL_TIERS display list:
#   gold ore   needs at least a stone pickaxe (mining level 1) -- house rule: vanilla
#              Minecraft asks for iron here, this game lets a stone pickaxe do it
#   iron ore   needs at least a stone pickaxe (mining level 1)
#   coal ore   needs at least a wood pickaxe (mining level 0, i.e. ANY
#              pickaxe including gold — real Minecraft doesn't even
#              require a pickaxe at all for coal in survival terms
#              that matter here, but this project already modeled
#              "no pickaxe = no ore drops at all" as the simpler rule,
#              so "wood" (mining level 0) is the effective floor for
#              every ore, same as before this fix)
ORE_MIN_TIER: dict[str, str] = {
    "ore_coal": "wood",
    "ore_iron": "stone",
    "ore_gold": "stone",
    "ore_obsidian": "iron",     # Minecraft: obsidian needs the best pickaxe
}


def can_mine_ore(ore_kind: str, held_pickaxe_tier: str | None) -> bool:
    """True if a pickaxe of the given tier (None = no pickaxe held) is
    strong enough to mine this ore kind. Compares MINING LEVEL, not
    TOOL_TIERS rank — see MINING_LEVEL's own comment for why gold
    specifically needs this distinction (a golden pickaxe would
    otherwise incorrectly be able to mine iron/gold ore, since gold
    ranks above iron in the simple display-order TOOL_TIERS list)."""
    required = ORE_MIN_TIER.get(ore_kind)
    if required is None:
        return False
    return mining_level_rank(held_pickaxe_tier) >= mining_level_rank(required)


# Minimum shovel tier required to dig up each floor kind. Only
# "iron_shovel" exists right now, so in practice any shovel at all works
# for either — this stays forward-compatible if wood/stone shovel tiers
# ever get added.
FLOOR_MIN_TIER: dict[str, str] = {
    "floor_wood": "wood",
    "floor_stone": "wood",
    "floor_grass": "wood",
    "floor_sand": "wood",
    "floor_road": "wood",
    "floor_dirt": "wood",
    "floor_farmland": "wood",
    "floor_netherrack": "wood", "floor_nylium": "wood", "floor_soul_sand": "wood",
    "floor_basalt": "wood", "floor_nether_brick": "wood", "floor_crimson": "wood",
}


def is_floor_kind(kind: str) -> bool:
    return kind in FLOOR_MIN_TIER


def can_dig_floor(floor_kind: str, held_shovel_tier: str | None) -> bool:
    """True if a shovel of the given tier (None = no shovel held) is
    strong enough to dig up this floor kind. No shovel at all = the
    attack does nothing, same as swinging at ore with no pickaxe.
    Uses mining_level_rank for the same reason can_mine_ore does — see
    MINING_LEVEL's comment — even though every FLOOR_MIN_TIER entry is
    currently "wood" (mining level 0), so this makes no practical
    difference today; it's future-proofing against a second shovel
    tier ever being added, at which point the gold-vs-iron distinction
    would start to matter here too."""
    required = FLOOR_MIN_TIER.get(floor_kind)
    if required is None:
        return False
    return mining_level_rank(held_shovel_tier) >= mining_level_rank(required)


# Minimum pickaxe tier required to break a generic (non-ore) wall.
# THE ACTUAL BUG THIS SYSTEM FIXES: "wall_rock"/"wall_stone" used to
# have NO gating classification at all — is_ore_kind only covers
# actual ore (gold/iron/coal), is_station_kind only covers placed
# stations/the dungeon door, so a plain rock or stone wall fell
# through _hit_breakable_objects' gating entirely and could be broken
# bare-handed, same as punching through solid rock with your fist.
# Real Minecraft explicitly requires a pickaxe for stone (confirmed
# directly from the wiki's own Breaking article: tools "are not
# required" for wood/dirt/plants, but stone genuinely IS pickaxe-only
# — no pickaxe means no drop at all, exactly matching how ore already
# worked in this file). "wall_wood" is deliberately absent — a WOOD
# wall is axe-territory the same way a tree is (see TREE_MIN_TIER
# below and _hit_breakable_objects' axe-efficiency handling), not
# pickaxe-territory; gating it here would be wrong.
# Wall hardness ladder (weakest -> strongest):
#   rock wall  : any pickaxe
#   smooth stone: stone pickaxe or better  (a refined, denser block)
#   STONE WALL : IRON pickaxe only          (the strongest wall in the game)
# Mining LEVEL is compared (see MINING_LEVEL), so a gold pickaxe - level 0 -
# can never break smooth stone or a stone wall, same as in Minecraft.
WALL_MIN_TIER: dict[str, str] = {
    "wall_rock": "wood",
    "wall_smooth": "stone",
    "wall_smooth_nether": "stone",
    "wall_stone": "iron",
    "wall_obsidian": "iron",     # like the natural obsidian tile: iron pickaxe only
    "wall_nether_rock": "wood",  # Netherfall: same hardness as the overworld rock / stone walls
    "wall_fortress": "iron",
}


def is_wall_kind(kind: str) -> bool:
    return kind in WALL_MIN_TIER


def can_break_wall(wall_kind: str, held_pickaxe_tier: str | None) -> bool:
    """True if the held pickaxe (None = bare hand / non-pickaxe item)
    is strong enough to break this generic wall kind. Every entry here
    only requires "wood" (mining level 0, i.e. ANY pickaxe at all) —
    real Minecraft doesn't gate plain stone behind anything higher
    than "some pickaxe", the way it does for iron/gold/diamond ore —
    so in practice this just means "you need A pickaxe, any pickaxe,
    full stop", same shape as ORE_MIN_TIER["ore_coal"]."""
    required = WALL_MIN_TIER.get(wall_kind)
    if required is None:
        return True
    return mining_level_rank(held_pickaxe_tier) >= mining_level_rank(required)


# ══════════════════════════════════════════════════════════════════════
# Mining SPEED multiplier — the general mechanism real Minecraft
# actually uses everywhere (confirmed directly from the wiki's own
# "Breaking#Speed" formula and independently corroborated by several
# mining-speed calculator sites that all agree on the same numbers):
# a tool's tier speed bonus (wood=2, stone=4, iron=6, gold=12 — yes,
# gold is genuinely the FASTEST tier for mining despite its
# durability being the worst) applies ONLY when the tool TYPE matches
# the block's category (pickaxe for stone-family blocks, axe for
# wood). Bring the WRONG type — a sword on stone, a pickaxe on wood,
# bare hands on anything — and Minecraft quietly treats it as
# multiplier 1, identical to bare hands, no partial credit for having
# *some* tool. This is the exact mechanism that makes "axe breaks a
# tree fast, sword/pickaxe/hoe/bare-hand all break it at the same slow
# baseline speed" a real, precise Minecraft rule rather than a house
# preference — the same formula also governs pickaxe-vs-stone/ore,
# which previously only had a binary can/cannot gate in this file
# (see MINING_LEVEL above) with no speed differentiation once past
# that gate at all.
MINING_SPEED_MULTIPLIER: dict[str, int] = {"wood": 2, "stone": 4, "iron": 6, "gold": 12}

# Which BREAKABLE_HP kind belongs to which tool TYPE category, for
# deciding whether MINING_SPEED_MULTIPLIER even applies at all (wrong
# type = multiplier 1, exactly like vanilla). "pickaxe" covers every
# stone/ore/metal-station kind already gated elsewhere in this file;
# "axe" covers BOTH wood kinds this project has — "tree" (a standing
# tree, never gated at all — see can_break_wall's absence for
# wall_wood below) AND "wall_wood" (a built wood wall, correctly
# absent from WALL_MIN_TIER/is_wall_kind since it needs no pickaxe
# gate, but that's a SEPARATE question from whether an axe should
# still mine it faster — this entry is what actually answers that
# second question; an earlier version of this file answered the gate
# question correctly for wall_wood but forgot to also add it here,
# so an axe got no speed bonus against a wood wall at all, identical
# to bare hands, which was a real bug). Deliberately excludes floor
# kinds (shovel territory, already has its own simpler always-"wood"-
# tier gate via FLOOR_MIN_TIER/can_dig_floor — floors don't need a
# speed multiplier on top since there's currently only one shovel
# tier in this project's item roster) and decor kinds like torch/
# lever/sign/bed (single-hit instant-break objects, per BREAKABLE_HP,
# where a speed multiplier has no meaningful effect to model at all).
MINING_TOOL_CATEGORY: dict[str, str] = {
    "wall_rock": "pickaxe", "wall_stone": "pickaxe", "wall_smooth": "pickaxe", "wall_smooth_nether": "pickaxe", "wall_obsidian": "pickaxe",
    "wall_nether_rock": "pickaxe", "wall_fortress": "pickaxe",
    "ore_coal": "pickaxe", "ore_iron": "pickaxe", "ore_gold": "pickaxe",
    "ore_obsidian": "pickaxe",
    "station_furnace": "pickaxe", "station_anvil": "pickaxe", "station_enchant": "pickaxe",
    "dungeon_door": "pickaxe", "bell": "pickaxe",
    "tree": "axe", "wall_wood": "axe",
    "tree_crimson": "axe", "wall_crimson": "axe",
    # Wooden furniture is axe territory too (like Minecraft).
    "station_table": "axe", "chest": "axe", "door": "axe",
    "crimson_door": "axe", "fortress_door": "axe",
    "fence": "axe", "crimson_fence": "axe", "fortress_fence": "pickaxe", "smooth_nether_fence": "pickaxe", "lectern": "axe", "composter": "axe",
    "bookshelf": "axe",
    # Stone fences are pickaxe territory: bare hands still work, but a
    # pickaxe's tier multiplier is what makes them quick to take down.
    "stone_fence": "pickaxe", "smooth_stone_fence": "pickaxe",
    # Floors / dirt-type blocks are shovel territory.
    "floor_wood": "shovel", "floor_stone": "shovel",
    "floor_grass": "shovel", "floor_sand": "shovel", "floor_dirt": "shovel",
    "floor_netherrack": "shovel", "floor_nylium": "shovel", "floor_soul_sand": "shovel",
    "floor_basalt": "shovel", "floor_nether_brick": "shovel", "floor_crimson": "shovel",
}

# How long (ms) you can stop hitting a block before its damage heals back to
# full - Minecraft resets break progress the moment you stop mining.
BREAK_PROGRESS_RESET_MS = 2000


def mining_speed_multiplier(target_kind: str, held_tool_type: str | None,
                             held_tier: str | None) -> int:
    """
    The actual per-hit speed multiplier for `target_kind` given
    `held_tool_type` ("pickaxe"/"axe"/"shovel"/"sword"/"hoe"/None) and
    its `held_tier`. Returns 1 (baseline, identical to bare hands) if
    the tool type doesn't match this target's category at all — a
    sword on stone, an axe on stone, a pickaxe on wood, or genuinely
    empty hands all fall into this same "1" case, matching vanilla's
    own "wrong tool is exactly as slow as no tool" rule precisely,
    with no partial credit for holding *some* tool. Returns the real
    tier multiplier (2/4/6/12) only when the type actually matches.

    Any target_kind not in MINING_TOOL_CATEGORY at all (a decor/
    instant-break object, or a floor kind) always returns 1 — this
    function is only ever meaningful for the kinds actually listed
    there; callers for other kinds shouldn't be applying a speed
    multiplier in the first place (see _held_mining_damage in
    game_panel.py, which only calls this for tree/wall targets).
    """
    required_type = MINING_TOOL_CATEGORY.get(target_kind)
    if required_type is None or held_tool_type != required_type:
        return 1
    return MINING_SPEED_MULTIPLIER.get(held_tier, 1)


# ══════════════════════════════════════════════════════════════════════
# Durability — how many uses a tool/weapon/torch gets before breaking
# ══════════════════════════════════════════════════════════════════════
#
# Real Minecraft's own current max-durability values per material tier
# (confirmed against multiple independent wiki mirrors, not guessed):
# wood=59, gold=32, stone=131, iron=250. Diamond/netherite don't exist
# in this project so aren't included. These are used AS-IS (not
# rescaled the way combat damage was) since durability is a pure "uses
# remaining" counter with no interaction with this project's own
# smaller HP-pool numbers the way combat damage needed rescaling for —
# a 250-use iron pickaxe feels right regardless of how much damage a
# single swing happens to deal elsewhere.
TOOL_DURABILITY: dict[str, int] = {"wood": 59, "gold": 32, "stone": 131, "iron": 250,
                                   "bow": 250}   # the bow: arrows shot before it breaks

# Held-torch "durability" — burns down only while EQUIPPED IN THE
# OFF-HAND SLOT specifically (see game_panel._active_light_sources,
# which already finds a lit off-hand torch there — that pre-existing
# mechanic is what this hooks into), never while merely sitting in
# inventory or placed in the world as a light source. IMPORTANT
# HONESTY NOTE, same spirit as this project's other deliberate
# departures from real Minecraft (documented elsewhere — e.g. solid
# free-standing signs): real vanilla Minecraft torches have NO
# durability at all, held or placed — an infinite, non-consumable
# item. A held torch that burns down over time has been independently
# suggested and built as a MOD by multiple people over the years
# (found several forum threads proposing exactly this while
# researching), but it has never been vanilla behavior. This project
# adds it anyway because it's a reasonable, internally-consistent
# design and was explicitly requested — it should just never be
# mistaken for "how Minecraft actually works". Placed torches (in
# world.objects / wall_torches) are completely unaffected — those stay
# permanent light sources exactly as they already are, matching the
# explicit request that placing one should "work forever like it is
# now".
HELD_TORCH_DURATION_SECONDS = 120.0   # 2 minutes of continuous
                                      # off-hand equip time per torch —
                                      # a round, easy-to-reason-about
                                      # number; real Minecraft has no
                                      # equivalent value to anchor this
                                      # to since the mechanic itself
                                      # doesn't exist there (see the
                                      # honesty note directly above)

# Minimum pickaxe tier required to break each crafting station.
# The Crafting Table is wood — breakable with anything, no gate (it's
# absent from this dict, same as "tree" or "rail"). The Furnace and
# Anvil are stone/metal — they need at least a wood pickaxe (i.e. ANY
# pickaxe) to take damage at all, same idea as ore requiring a tool.
STATION_MIN_TIER: dict[str, str] = {
    "station_furnace": "wood",
    "station_anvil": "wood", "station_enchant": "wood",
    "dungeon_door": "stone",   # iron-tier — needs at least a stone pickaxe
}


def is_station_kind(kind: str) -> bool:
    """True for crafting stations AND anything else that's pickaxe-gated
    via STATION_MIN_TIER (e.g. the iron dungeon door) — the name is a
    holdover, but the check just needs to catch "does this kind's break
    attempt need a pickaxe-tier gate at all"."""
    return kind in _STATION_KIND.values() or kind in STATION_MIN_TIER


def can_break_station(station_kind: str, held_pickaxe_tier: str | None) -> bool:
    """True if the held pickaxe (None = bare hand / non-pickaxe item) is
    strong enough to break this station. Stations with no entry in
    STATION_MIN_TIER (the crafting table) can always be broken. Uses
    mining_level_rank rather than tool_tier_rank — same fix as
    can_mine_ore, for the same reason (see MINING_LEVEL's comment): a
    golden pickaxe used to be able to break the stone-tier dungeon
    door under the old buggy model (gold outranked stone in the
    linear TOOL_TIERS list), when real Minecraft's actual gold mining
    level (0, same as wood) means it shouldn't be able to."""
    required = STATION_MIN_TIER.get(station_kind)
    if required is None:
        return True
    return mining_level_rank(held_pickaxe_tier) >= mining_level_rank(required)


def break_kind_for_symbol(symbol: str, wall_material: str | None = None) -> str | None:
    """
    Return the breakable "kind" for an object symbol OR a map tile
    character, or None if it isn't breakable by attacking.

    `wall_material` is required to disambiguate a "#" map-tile wall,
    since the character alone doesn't say whether it's rock, stone, or
    wood — the caller (game_panel) already knows this from wall_type /
    _local_wall_type, so it's passed in rather than guessed here.
    For "Wr"/"Ws"/"Ww" sandbox wall objects the material is encoded in
    the symbol itself, so `wall_material` is ignored for those.
    """
    if symbol == "T":
        return "tree"
    if symbol == "Tn":
        return "tree_crimson"       # Netherfall's crimson tree
    if symbol in _WALL_OBJECT_KIND:
        return _WALL_OBJECT_KIND[symbol]
    if symbol in _ORE_TILE_KIND:
        return _ORE_TILE_KIND[symbol]
    if symbol in _FLOOR_TILE_KIND:
        return _FLOOR_TILE_KIND[symbol]
    if symbol in _STATION_KIND:
        return _STATION_KIND[symbol]
    if symbol in _CONTAINER_KIND:
        return _CONTAINER_KIND[symbol]
    if symbol in _LIGHT_KIND:
        return _LIGHT_KIND[symbol]
    if symbol in _DECOR_KIND:
        return _DECOR_KIND[symbol]
    if symbol in _SAPLING_KIND:
        return _SAPLING_KIND[symbol]
    if symbol in _WHEAT_KIND:
        return _WHEAT_KIND[symbol]
    if symbol in _SUGAR_KIND:
        return _SUGAR_KIND[symbol]
    if symbol in PLANT_KIND_BY_SYMBOL:
        return PLANT_KIND_BY_SYMBOL[symbol]   # mushrooms / flowers
    if symbol in _DOOR_KIND:
        return _DOOR_KIND[symbol]
    if symbol in _DUNGEON_DOOR_KIND:
        return _DUNGEON_DOOR_KIND[symbol]
    if symbol == "#":
        return f"wall_{wall_material}" if wall_material in ("rock", "stone", "wood") else "wall_rock"
    fk = furniture.break_kind(symbol)       # tables, chairs, thrones (objects) and carpets (ground chars)
    if fk is not None:
        return fk
    fk = flags.break_kind(symbol)           # wall flags (wall-mounted, live in wall_torches)
    if fk is not None:
        return fk
    if symbol in RAIL_SYMBOLS:
        return "rail"
    return None


def is_ore_kind(kind: str) -> bool:
    return kind in ORE_MIN_TIER


# How many attack hits it takes to break each kind of object.
#
# HP is expressed in "hits": every swing removes MINING_SPEED_MULTIPLIER[tier]
# HP when the tool TYPE matches the block (pickaxe on stone, axe on wood,
# shovel on floors), otherwise exactly 1 (bare hands / wrong tool).  So
#     swings to break = ceil(HP / tier multiplier)
# with multipliers wood=2, stone=4, iron=6 (gold=12, but there is no gold
# pickaxe/axe).  The numbers below are chosen so that:
#     bare hands  : tree / wood wall = 6 swings  (about 2.5s - slow, like MC)
#     stone tool  : a few swings, NEVER a one-hitter
#     iron tool   : the first tier that can one-hit the soft blocks
#   rock wall   HP  6 -> wood pick 3, stone pick 2, iron pick 1
#   smooth      HP 12 -> (needs stone pick) stone 3, iron 2
#   STONE WALL  HP 24 -> (needs IRON pick)  iron 4   <- strongest wall
#   coal 8 / iron ore 12 / gold ore 12, furnace 12, anvil 18, ...
# Soft kinds that are not tool-gated (torch, lever, sign, bed, plants) stay
# at 1 and break instantly, like Minecraft, without wearing the tool.
BREAKABLE_HP: dict[str, int] = {
    "tree": 6,
    "tree_crimson": 6,
    "wall_crimson": 6,
    "wall_rock": 6,
    "wall_smooth": 12,
    "wall_smooth_nether": 12,
    "wall_obsidian": 40,         # same as the natural obsidian tile
    "wall_stone": 24,
    "wall_nether_rock": 6,
    "wall_fortress": 24,
    "wall_wood": 6,
    "rail": 2,
    "ore_coal": 8,
    "ore_iron": 12,
    "ore_gold": 12,
    "ore_obsidian": 40,          # slow to mine, like Minecraft
    "station_table": 6,
    "station_furnace": 12,
    "station_anvil": 18, "station_enchant": 18,
    "chest": 6,
    "bookshelf": 6,
    "torch": 1,
    "sapling_planted": 1,
    "wheat_young": 1,
    "wheat_ripe": 1,
    "sugar_young": 1,
    "sugar_ripe": 1,
    "lever": 1,
    "bell": 9,    # metal: needs a pickaxe, a few hits (see _hit_breakable_objects)
    "fence": 4,
    # Stone fences mirror the walls they are made from: the stone fence is
    # as tough as a STONE WALL (24 HP) and the smooth-stone fence as tough
    # as a smooth-stone wall (12 HP) -- both far stronger than wood (4).
    # Neither is pickaxe-gated: bare hands can still chip them down, a
    # pickaxe is just the fast way (stone fence: bare 24, wood 12, stone 6,
    # iron 4, gold 2 swings).
    "stone_fence": 24,
    "smooth_stone_fence": 12,
    "crimson_fence": 4,
    "fortress_fence": 24,
    "smooth_nether_fence": 12,
    "campfire": 2,
    "cauldron": 3,
    "composter": 6,
    "bed": 1,
    "lectern": 6,   # plain village furniture lectern
    "sign": 1,   # single hit, same as torch/lever — a thin wooden board
    "cobweb": 2,   # two swings; not tool-gated. Drops STRING; only an iron sword keeps the web intact
    "door": 6,
    "crimson_door": 6,
    "fortress_door": 12,
    "dungeon_door": 30,
    "floor_wood": 6,
    "floor_stone": 6,
    "floor_grass": 4,
    "floor_sand": 4,
    "floor_road": 1,
    "floor_farmland": 1,
    # Dirt is deliberately tougher than the other surface floors: with the
    # iron shovel's 6x mining multiplier, 8 HP takes exactly two swings
    # (ceil(8 / 6) = 2) instead of the single swing that 4 HP gave. It still
    # breaks in one hit for anything that skips the multiplier, and the
    # 2s BREAK_PROGRESS_RESET_MS heal window is long enough to land both.
    "floor_dirt": 8,
    "floor_netherrack": 8,          # the base layer: as tough as dirt (two swings with an iron shovel)
    "floor_nylium": 4, "floor_soul_sand": 4, "floor_basalt": 4,
    "floor_nether_brick": 6, "floor_crimson": 6,
}

# ── Cobweb -> string ────────────────────────────────────────────────────────
# Cutting a cobweb down gives STRING, not the web itself -- unless it is cut with an IRON SWORD,
# which takes it down cleanly and hands back the cobweb item (so it can be re-placed). Water
# washing a web away is not an iron sword either, so that gives string too. (Minecraft's version
# of this is shears / Silk Touch; this game has neither, so the iron sword stands in.)
STRING_PER_COBWEB = 2                       # strings one broken web falls apart into
COBWEB_CLEAN_TOOLS = frozenset({"iron_sword"})


def cobweb_drop(tool_name: str | None) -> tuple[str, int]:
    """(item_name, count) a cobweb gives when it is broken while `tool_name` is in hand
    (None / any non-tool = hands, a flowing liquid ...)."""
    if tool_name in COBWEB_CLEAN_TOOLS:
        return ("cobweb", 1)
    return ("string", STRING_PER_COBWEB)


# What you get when the object finally breaks — (item_name, count).
# These item names double as the "placeable block" names used by the
# sandbox placement system. Each wall material drops its own matching
# item — a stone wall gives stone, a wood wall gives wood, not all
# lumped together as generic "rock".
BREAK_DROPS: dict[str, tuple[str, int]] = {
    "tree": ("wood", 1),
    "tree_crimson": ("crimson_stem", 1),     # Netherfall wood: its own recoloured items
    "wall_crimson": ("crimson_wall", 1),
    "wall_rock": ("rock", 1),
    "wall_stone": ("stone", 1),
    "wall_nether_rock": ("nether_rock", 1),     # Netherfall walls drop their OWN items
    "wall_fortress": ("fortress_wall", 1),
    "wall_smooth": ("smooth_stone", 1),
    "wall_smooth_nether": ("smooth_nether_rock", 1),
    "smooth_nether_fence": ("smooth_nether_fence", 1),
    "wall_obsidian": ("obsidian", 1),
    "wall_wood": ("wood_block", 1),
    "rail": ("rail", 1),
    "ore_coal": ("coal", 1),
    "ore_iron": ("raw_iron", 1),
    "ore_gold": ("raw_gold", 1),
    "ore_obsidian": ("obsidian", 1),
    "station_table": ("crafting_table", 1),
    "station_furnace": ("furnace", 1),
    "station_anvil": ("anvil", 1),
    "station_enchant": ("enchanting_table", 1),
    "chest": ("chest", 1),
    "bookshelf": ("bookshelf", 1),
    "torch": ("torch", 1),
    "sapling_planted": ("sapling", 1),
    "wheat_young": ("wheat_seeds", 1),
    "wheat_ripe": ("wheat", 1),      # + 1-3 seeds, rolled in game_panel
    "sugar_young": ("sugar_cane", 1),
    "sugar_ripe": ("sugar_cane", 3),   # a fully grown stalk always gives 3
    "lever": ("lever", 1),
    "bell": ("bell", 1),
    "fence": ("fence", 1),
    "stone_fence": ("stone_fence", 1),
    "smooth_stone_fence": ("smooth_stone_fence", 1),
    "crimson_fence": ("crimson_fence", 1),
    "fortress_fence": ("fortress_fence", 1),
    "campfire": ("campfire", 1),
    "cauldron": ("cauldron", 1),
    "composter": ("composter", 1),
    "bed": ("bed", 1),
    "lectern": ("lectern", 1),   # furniture: drops itself so it can be re-placed (NOT a crafting table)
    "sign": ("sign", 1),
    "cobweb": ("string", STRING_PER_COBWEB),   # default; an iron sword keeps the web (cobweb_drop)
    "door": ("door", 1),
    "crimson_door": ("crimson_door", 1),
    "fortress_door": ("fortress_door", 1),
    "dungeon_door": ("dungeon_door", 1),
    "floor_wood": ("wood_floor", 1),
    "floor_stone": ("stone_floor", 1),
    "floor_grass": ("grass", 1),
    "floor_sand": ("sand", 1),
    "floor_dirt": ("dirt", 1),     # digging dirt leaves a hole ("H") and gives the dirt
    # Netherfall: its ground gives ITS OWN blocks, never the overworld's dirt / grass / sand / stone
    "floor_netherrack": ("netherrack", 1),
    "floor_nylium": ("nylium", 1),
    "floor_soul_sand": ("soul_sand", 1),
    "floor_basalt": ("basalt", 1),
    "floor_nether_brick": ("nether_brick_floor", 1),
    "floor_crimson": ("crimson_floor", 1),
    # floor_road deliberately has NO entry here — untilling a road tile
    # doesn't drop anything, since making it didn't consume an item
    # either (see game_panel._till_with_shovel).
}

# Mushrooms and flowers: one hit, no tool needed, drop themselves.
BREAKABLE_HP.update(PLANT_HP)

# Furniture (world/furniture.py): wooden pieces are axe territory; a carpet comes up in one hit
# by hand and gives its floor back (see GamePanel._break_carpet). Every kind drops itself.
BREAKABLE_HP.update(furniture.FURNITURE_HP)
BREAK_DROPS.update(furniture.FURNITURE_DROPS)
MINING_TOOL_CATEGORY.update({k: "axe" for k in furniture.FURNITURE_DROPS})
# ...except the cloth of a cloth table: it comes off by hand, like a carpet on the floor.
MINING_TOOL_CATEGORY.pop(furniture.KIND_CLOTH_TABLE, None)

# Wall flags (world/flags.py): cloth, taken down by hand in 2 hits; each colour drops itself.
BREAKABLE_HP.update(flags.FLAG_HP)
BREAK_DROPS.update(flags.FLAG_DROPS)
BREAK_DROPS.update(PLANT_DROPS)