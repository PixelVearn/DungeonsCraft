import pygame
from pathlib import Path

from dungeonscraft.gameplay import magic
from dungeonscraft.core.fonts import legacy_font
from dungeonscraft.liquids import lava
from dungeonscraft.world.plants import plant_icon_for_item, PLANT_ITEM_NAMES, PLANT_ITEM_HINTS, PLANT_ITEMS
from dungeonscraft.world import furniture
from dungeonscraft.world import flags
from dungeonscraft.netherfall import items as nether_items
from dungeonscraft.gameplay.nomads import ITEM_NAMES as NOMAD_ITEM_NAMES, ITEM_HINTS as NOMAD_ITEM_HINTS
from dungeonscraft.gameplay import books
from dungeonscraft.gameplay import maps

_DEPTH_NAMES  = {0: "", 1: "Dungeon", 2: "Deep Dungeon", 4: "Netherfall"}
_DEPTH_COLORS = {1: (200, 160, 100), 2: (140, 120, 200), 4: (230, 80, 60)}

# ── Inventory layout constants ────────────────────────────────────────────────
HOTBAR_SLOTS = 9
INV_ROWS     = 3
INV_COLS     = 9
CHEST_ROWS   = 3
CHEST_COLS   = 9
SLOT_SIZE    = 40
SLOT_PAD     = 4
SLOT_OUTER   = SLOT_SIZE + SLOT_PAD
# The game draws a crosshair-style custom cursor at the exact mouse position.
# A dragged item icon centered on that same point buries the crosshair
# completely — so the dragged icon is drawn offset down-right instead,
# leaving the actual cursor tip visible.
DRAG_ICON_OFFSET = 14

# Crafting grids
CRAFT_BASIC_SIZE = 2   # 2x2, always available
CRAFT_TABLE_SIZE = 3   # 3x3, needs a placed Crafting Table
CRAFT_ANVIL_SIZE = 3   # 3x3, needs a placed Anvil

# Item name → (col, row) cell in DungeonsCraft_Tiles1.png (16px cells).
# Coordinates verified against Tiles1_pos.txt against the actual artwork.
# key/shield/pot were removed — no matching art exists for them.
# Tool/armor roster strictly matches what's actually drawn — no invented
# tiers (e.g. there is no wood axe or gold pickaxe in the sheet).
_ITEM_TILES1_CELL = {
    "potion":     (16, 10),   # Red potion
    "coin":       (17, 10),   # Coin
    "torch":      (15, 10),   # Torch — the actual craftable/placeable item
    "sapling":    (14, 6),    # Sapling — dropped by trees, plantable on dirt/grass
    "wheat_seeds": (0, 3),    # Wheat Seeds — hoe a grass tile; plant on farmland
    "wheat":       (4, 3),    # Wheat — harvested from fully grown crops (uses the grown-wheat sprite)
    "sugar_cane":  (5, 3),    # Sugar Cane — harvest wild cane, plant beside water
    "paper":       (15, 12),  # Paper — 3 sugar cane in a row
    "book":        (14, 12),  # Book — 3 paper + 1 leather
    "bookshelf":   (12, 12),  # Bookshelf — the stronghold shelf sprite
    "fence":      (9, 11),    # Wooden fence — placeable, blocks movement but not sight
    "stone_fence": (13, 13),  # Stone fence — same, stone; a pickaxe breaks it fastest
    "smooth_stone_fence": (12, 13),  # Smooth stone fence — refined stone variant
    "bell":       (8, 12),    # Bell — wall-mounted alarm, rings for the village
    "cobweb":     (16, 12),   # Cobweb — placeable, slows whoever is stuck in it
    "string":     (17, 12),   # String — from cobwebs (see breakables.cobweb_drop)
    "bow":        (6, 13),    # Bow — hold LMB to draw, release to shoot (gameplay/ranged.py)
    "arrow":      (7, 13),    # Arrow — the bow's ammunition
    "feather":    (8, 13),    # Feather — dropped by chickens
    "egg":        (9, 13),    # Egg — laid by chickens; RMB throws it
    "lead":       (9, 12),    # Lead — c9,r12 on the sheet
    "lever":      (10, 11),   # Lever — placeable, toggles the nearest iron dungeon door
    "campfire":   (11, 11),   # Campfire — placeable light/heat source, animated

    # Sandbox placeable blocks — icon is just the placed tile's own texture
    "wood":       (11, 8),    # Log
    "rock":       (7, 6),     # Rock wall
    "stone":      (8, 6),     # Stone wall
    "smooth_stone": (8, 5),   # Smooth stone (smelted rock)
    "wood_block": (8, 7),     # wood wall
    "wood_floor": (11, 6),    # wood floor tile (same art the world uses for "N")
    "stone_floor": (12, 6),   # stone floor tile (same art the world uses for "O")
    "grass":      (13, 7),    # grass tile (same art the world uses for ".")
    "sand":       (16, 7),    # sand tile (same art the world uses for "x")
    "dirt":       (14, 7),    # dirt tile (same art the world uses for "M") — dug from dirt, refills holes
    "rail":       (6, 11),    # Rail icon

    # ── Glass / potion brewing (cauldron) ──
    "glass":        (7, 12),
    "empty_bottle": (6, 12),
    "bucket":       (10, 12),   # empty bucket
    "water_bucket": (11, 12),   # bucket full of water
    "milk_bucket":  (11, 12),   # water bucket art, liquid recoloured to milk (see _ITEM_TINT)
    "lava_bucket":  (11, 12),   # water bucket art, liquid recoloured to lava (see _ITEM_TINT)
    "obsidian":     (7, 5),     # Obsidian (c7,r5) in Tiles1
    "cauldron":     (16, 11),
    "composter":    (17, 11),
    "lectern":      (10, 6),     # lectern (furniture). NOT the Crafting Table at 9,7
    # Filled bottles reuse the red-potion art, recolored at load time by
    # _ITEM_TINT below (one sprite, one liquid colour per potion).
    "water_bottle":    (16, 10),
    "potion_speed":    (16, 10),
    "potion_strength": (16, 10),
    "potion_night":    (16, 10),
    "potion_regen":    (16, 10),
    "potion_invis":    (16, 10),
    "potion_fire":     (16, 10),

    # ── Ores (raw, mined from walls) ──
    "raw_gold":   (6, 8),
    "raw_iron":   (7, 8),
    "coal":       (9, 8),

    # ── Smelting byproducts ──
    "charcoal":   (8, 8),
    "iron_ingot": (13, 8),
    "gold_ingot": (14, 8),

    # ── Basic crafting materials ──
    "stick":      (10, 8),
    "wood_plank": (12, 8),

    # ── Tools — wood tier ──
    "wood_sword":    (9, 9),
    "wood_pickaxe":  (10, 9),

    # ── Tools — stone tier ──
    "stone_pickaxe": (6, 9),
    "stone_axe":     (7, 9),
    "stone_sword":   (8, 9),
    "stone_hoe":     (11, 9),

    # ── Tools — iron tier ──
    "iron_pickaxe":  (15, 8),
    "iron_axe":      (16, 8),
    "iron_sword":    (17, 8),
    "iron_hoe":      (12, 9),
    "iron_shovel":   (13, 9),

    # ── Tools — gold tier ──
    "gold_sword":    (14, 9),

    # ── Armor — iron ──
    "iron_helmet":     (15, 9),
    "iron_chestplate": (16, 9),
    "iron_leggings":   (17, 9),
    "iron_boots":      (6, 10),

    # ── Armor — gold ──
    "gold_helmet":     (7, 10),
    "gold_chestplate": (8, 10),
    "gold_leggings":   (9, 10),
    "gold_boots":      (10, 10),

    # ── Placeable stations ──
    "crafting_table": (9, 7),
    "furnace":        (9, 6),
    "anvil":          (10, 7),
    "enchanting_table": (6, 14),
    "chest":          (7, 11),
    "door":           (11, 10),
    "dungeon_door":   (13, 10),

    # ── Farming / animal drops ──
    "raw_mutton":    (0, 1),
    "cooked_mutton": (1, 1),
    "raw_beef":      (6, 1),
    "cooked_beef":   (7, 1),
    "raw_chicken":   (10, 1),    # Raw Chicken (c10,r1)
    "cooked_chicken": (11, 1),   # Cooked Chicken (c11,r1)
    "leather":       (8, 1),
    "bread":         (9, 1),    # Bread - 3 wheat in a row (crafting table), RMB: eat
    "wool":          (2, 1),
    "bone":          (0, 2),    # Bone — an undead drop (c0,r2)
    "bone_meal":     (2, 2),    # Bone meal (c2,r2)
    "slime_ball":    (1, 2),    # Slime ball — a slime drop, and the lead recipe's binder (c1,r2)
    "apple":         (3, 1),   # Apple — occasional tree-break drop
    "bowl":          (4, 1),   # Bowl
    "mushroom_soup": (5, 1),   # Soup
    "suspicious_soup": (5, 1), # Soup sprite, recolored (see _ITEM_TINT_BASE)

    # ── Furniture ──
    "bed": (13, 11),
    # Sign — inventory icon always shows the free-standing/post sprite
    # regardless of which way it ends up placed (floor or wall); the
    # WALL-mounted world sprite (14, 11) is looked up separately by
    # symbol ("Sw") once actually placed — see object_registry.py. This
    # mirrors how torch/lever also have exactly one inventory icon each
    # despite having two different in-world placement forms.
    "sign": (15, 6),
}

# Tile-shaped items (dug-up ground: dirt / grass / sand / wood / stone floors,
# plus "road" for when a road item exists — today a road is tilled in place and
# can't be carried, so it never matches) store a plain 16x16 texture as their
# icon. Without a frame they read as loose coloured swatches next to the
# hand-drawn item art, so those names get a 1px black outline drawn on the 16x16
# cell BEFORE scaling — the frame then grows with the icon and stays crisp
# instead of being a thin hairline in big slots.
_TILE_ITEM_OUTLINE = frozenset({"dirt", "road", "grass", "sand",
                                "netherrack", "nylium", "soul_sand", "basalt", "nether_brick_floor", "crimson_floor",
                                "wood_floor", "stone_floor"})


def _outline_tile_item(raw: pygame.Surface, name: str) -> pygame.Surface:
    """Draw the black frame from _TILE_ITEM_OUTLINE onto a 16x16 texture cell."""
    if name in _TILE_ITEM_OUTLINE:
        pygame.draw.rect(raw, (0, 0, 0), raw.get_rect(), 1)
    return raw


# Liquid recolors for the potion family. The red potion sprite uses exactly two
# liquid colours; each entry swaps them for a (main, shade) pair.
_POTION_LIQUID = ((172, 50, 50), (156, 45, 45))
_ITEM_TINT = {
    "water_bottle":    ((96, 156, 232), (74, 130, 208)),
    "potion_speed":    ((110, 206, 236), (84, 180, 216)),
    "potion_strength": ((228, 132, 40),  (202, 108, 30)),
    "potion_night":    ((84, 70, 196),   (62, 50, 160)),
    "potion_regen":    ((238, 112, 192), (212, 90, 168)),
    "potion_invis":    ((214, 220, 240), (186, 194, 222)),   # pale, ghostly
    "potion_fire":     ((244, 98, 32),   (214, 74, 22)),     # molten orange-red
    "suspicious_soup": ((164, 190, 82),  (112, 84, 160)),    # sickly green + purple swirl
    "milk_bucket":     ((250, 250, 246), (224, 228, 236)),   # milk white
    "lava_bucket":     ((255, 150, 30),  (238, 96, 18)),     # molten orange
}
# Which two colours the tint replaces. The potion sprite is the default; the soup
# sprite has its own broth colours.
_ITEM_TINT_BASE = {
    "suspicious_soup": ((241, 183, 135), (240, 136, 62)),
    "milk_bucket":     ((69, 196, 222), (54, 185, 212)),      # the water bucket's two liquid colours
    "lava_bucket":     ((69, 196, 222), (54, 185, 212)),
}

# Potion-effect key -> (item whose icon represents it, HUD label)
EFFECT_DISPLAY = {
    "speed":    ("potion_speed",    "Swiftness"),
    "strength": ("potion_strength", "Strength"),
    "night":    ("potion_night",    "Night Vision"),
    "regen":    ("potion_regen",    "Regeneration"),
    "invis":    ("potion_invis",    "Invisibility"),
    "fire":     ("potion_fire",     "Fire Resistance"),
    "poison":   ("suspicious_soup", "Poison"),      # only from Suspicious Stew
}


def _tint_item_surface(raw: pygame.Surface, name: str) -> pygame.Surface:
    """Recolor the liquid of a 16x16 potion cell for tinted items (no-op otherwise)."""
    tint = _ITEM_TINT.get(name)
    if tint is None:
        return raw
    base = _ITEM_TINT_BASE.get(name, _POTION_LIQUID)
    out = raw.copy()
    for y in range(out.get_height()):
        for x in range(out.get_width()):
            c = out.get_at((x, y))
            rgb = (c.r, c.g, c.b)
            if c.a > 0 and rgb == base[0]:
                out.set_at((x, y), (*tint[0], c.a))
            elif c.a > 0 and rgb == base[1]:
                out.set_at((x, y), (*tint[1], c.a))
    return out


# Minecraft-style HP heart icons, from DungeonsCraft_Tiles1.png (16px cells).
# Row 0: c0 = empty heart, c1 = half heart, c2 = full heart.
_HEART_TILES1_CELL = {
    "empty": (0, 0),
    "half":  (1, 0),
    "full":  (2, 0),
}

# Hunger icons, same row/sheet as the hearts (c3-c5, r0).
_HUNGER_TILES1_CELL = {
    "empty": (3, 0),
    "half":  (4, 0),
    "full":  (5, 0),
}

# Energy (stamina) icons, same row/sheet as hearts + hunger (c6-c8, r0).
_ENERGY_TILES1_CELL = {
    "empty": (6, 0),
    "half":  (7, 0),
    "full":  (8, 0),
}

# Short names shown in tooltip
ITEM_NAMES = {
    "potion":     "Healing Potion",
    "coin":       "Coin",
    "torch":      "Torch",
    "sapling":    "Sapling",
    "wheat_seeds": "Wheat Seeds",
    "wheat":       "Wheat",
    "sugar_cane":  "Sugar Cane",
    "paper":       "Paper",
    "book":        "Book",
    "bookshelf":   "Bookshelf",
    "fence":      "Fence",
    "stone_fence": "Stone Fence",
    "smooth_stone_fence": "Smooth Stone Fence",
    "lever":      "Lever",
    "bell":       "Bell",
    "cobweb":     "Cobweb",
    "string":     "String",
    "bow":        "Bow",
    "arrow":      "Arrow",
    "feather":    "Feather",
    "egg":        "Egg",
    "campfire":   "Campfire",
    "wood":       "Wood",
    "rock":       "Rock",
    "stone":      "Stone Wall",
    "smooth_stone": "Smooth Stone",
    "wood_block": "Wood Wall",
    "wood_floor": "Wood Floor",
    "stone_floor": "Stone Floor",
    "grass":      "Grass",
    "sand":       "Sand",
    "dirt":       "Dirt",
    "rail":       "Rail",
    "minecart":   "Minecart",
    "glass":        "Glass",
    "empty_bottle": "Empty Bottle",
    "bucket":       "Bucket",
    "water_bucket": "Water Bucket",
    "milk_bucket":  "Milk Bucket",
    "lava_bucket":  "Lava Bucket",
    "obsidian":     "Obsidian",
    "water_bottle": "Water Bottle",
    "cauldron":     "Cauldron",
    "composter":    "Composter",
    "lectern":      "Lectern",
    "potion_speed":    "Potion of Swiftness",
    "potion_strength": "Potion of Strength",
    "potion_night":    "Potion of Night Vision",
    "potion_regen":    "Potion of Regeneration",
    "potion_invis":    "Potion of Invisibility",
    "potion_fire":     "Potion of Fire Resistance",

    "raw_gold":   "Raw Gold",
    "raw_iron":   "Raw Iron",
    "coal":       "Coal",

    "charcoal":   "Charcoal",
    "iron_ingot": "Iron Ingot",
    "gold_ingot": "Gold Ingot",

    "stick":      "Stick",
    "wood_plank": "Wood Plank",

    "wood_sword":    "Wooden Sword",
    "wood_pickaxe":  "Wooden Pickaxe",

    "stone_pickaxe": "Stone Pickaxe",
    "stone_axe":     "Stone Axe",
    "stone_sword":   "Stone Sword",
    "stone_hoe":     "Stone Hoe",

    "iron_pickaxe":  "Iron Pickaxe",
    "iron_axe":      "Iron Axe",
    "iron_sword":    "Iron Sword",
    "iron_hoe":      "Iron Hoe",
    "iron_shovel":   "Iron Shovel",

    "gold_sword":    "Golden Sword",

    "iron_helmet":     "Iron Helmet",
    "iron_chestplate": "Iron Chestplate",
    "iron_leggings":   "Iron Leggings",
    "iron_boots":      "Iron Boots",

    "gold_helmet":     "Golden Helmet",
    "gold_chestplate": "Golden Chestplate",
    "gold_leggings":   "Golden Leggings",
    "gold_boots":      "Golden Boots",

    "crafting_table": "Crafting Table",
    "furnace":        "Furnace",
    "anvil":          "Anvil",
    "enchanting_table": "Enchanting Table",
    "chest":          "Chest",
    "door":           "Door",
    "dungeon_door":   "Dungeon Door",

    "raw_mutton":    "Raw Mutton",
    "cooked_mutton": "Cooked Mutton",
    "raw_beef":      "Raw Beef",
    "cooked_beef":   "Cooked Beef",
    "raw_chicken":   "Raw Chicken",
    "cooked_chicken": "Cooked Chicken",
    "leather":       "Leather",
    "bread":         "Bread",
    "wool":          "Wool",
    "bone":          "Bone",
    "bone_meal":     "Bone Meal",
    "slime_ball":    "Slime Ball",
    "apple":         "Apple",
    "bowl":          "Bowl",
    "mushroom_soup": "Mushroom Stew",
    "suspicious_soup": "Suspicious Stew",
    "bed":           "Bed",
    "sign":          "Sign",
}

# RMB action text for held items
_ITEM_USE_HINT = {
    "potion":         "RMB: Drink",
    "torch":          "RMB: Place",
    "sugar_cane":     "RMB: Place beside Water",
    "bookshelf":      "RMB: Place (holds up to 6 books)",
    "rock":           "RMB: Place",
    "stone":          "RMB: Place",
    "smooth_stone":   "RMB: Place",
    "obsidian":       "RMB: Place",
    "wood_block":     "RMB: Place",
    "fence":          "RMB: Place",
    "stone_fence":    "RMB: Place (made from stone walls; a pickaxe breaks it fastest)",
    "smooth_stone_fence": "RMB: Place (a pickaxe breaks it fastest)",
    "wood_floor":     "RMB: Place",
    "stone_floor":    "RMB: Place",
    "grass":          "RMB: Place",
    "sand":           "RMB: Place",
    "dirt":           "RMB: Fill a Hole",
    "rail":           "RMB: Place",
    "minecart":       "RMB on a rail: place. RMB on it: ride (RMB again: get off)",
    "cauldron":       "RMB: Place on Campfire",
    "composter":      "RMB: Place",
    "bone_meal":      "RMB: Fertilize",
    "lectern":        "RMB: Place",
    "empty_bottle":   "RMB: Fill at Water",
    "bucket":         "RMB: Scoop Up Water / Lava / Milk a Cow",
    "water_bucket":   "RMB: Pour into a Hole",
    "lava_bucket":    "RMB: Pour into a Hole (burns!)",
    "milk_bucket":    "RMB: Drink (removes all effects)",
    "water_bottle":   "Brew in a Cauldron",
    "potion_speed":    "RMB: Drink",
    "potion_strength": "RMB: Drink",
    "potion_night":    "RMB: Drink",
    "potion_regen":    "RMB: Drink",
    "potion_invis":    "RMB: Drink",
    "potion_fire":     "RMB: Drink (lava stops hurting)",
    "crafting_table": "RMB: Place",
    "furnace":        "RMB: Place",
    "anvil":          "RMB: Place",
    "enchanting_table": "RMB: Place (turns books into spell tomes)",
    "chest":          "RMB: Place",
    "door":           "RMB: Place",
    "dungeon_door":   "RMB: Place",
    "raw_mutton":     "RMB: Eat",
    "cooked_mutton":  "RMB: Eat",
    "raw_beef":       "RMB: Eat",
    "cooked_beef":    "RMB: Eat",
    "raw_chicken":    "RMB: Eat",
    "cooked_chicken": "RMB: Eat",
    "apple":          "RMB: Eat",
    "bread":          "RMB: Eat",
    "mushroom_soup":  "RMB: Eat",
    "suspicious_soup": "RMB: Eat (looks suspicious...)",
    "bed":            "RMB: Place",
    "sign":           "RMB: Place",
    "bell":           "RMB: Place on a wall",
    "cobweb":         "RMB: Place (slows anyone inside)",
    "bow":            "Hold LMB: draw, release to shoot (needs arrows)",
    "arrow":          "Ammunition for the Bow",
    "egg":            "RMB: Throw",
}

# Armor slot labels shown in empty equip slots
ITEM_NAMES.update(PLANT_ITEM_NAMES)
ITEM_NAMES.update(NOMAD_ITEM_NAMES)
ITEM_NAMES.update(furniture.ITEM_NAMES)
ITEM_NAMES.update(flags.ITEM_NAMES)
ITEM_NAMES.update(nether_items.ITEM_NAMES)
_ITEM_USE_HINT.update(nether_items.ITEM_HINTS)
_ITEM_USE_HINT.update(PLANT_ITEM_HINTS)
_ITEM_USE_HINT.update(NOMAD_ITEM_HINTS)
_ITEM_USE_HINT.update(furniture.ITEM_HINTS)
_ITEM_USE_HINT.update(flags.ITEM_HINTS)

# Written books are unique items ("written_book_<id>", see gameplay/books.py), so their
# name, hint and icon can't be fixed dictionary entries. These wrappers answer for any
# such name on the fly and behave exactly like a plain dict for everything else.
_ITEM_TILES1_CELL_BOOK = _ITEM_TILES1_CELL["book"]   # a written book uses the plain book's sprite


class _BookAwareDict(dict):
    def __init__(self, base, book_value):
        super().__init__(base)
        self._book_value = book_value

    def get(self, key, default=None):
        if isinstance(key, str) and key.startswith(books.PREFIX):
            return self._book_value(key)
        return super().get(key, default)


ITEM_NAMES.update({k: v[0] for k, v in magic.SPELLS.items()})
_BOOK_CELLS = {"fire_tome": (8, 14), "frost_tome": (9, 14), "heal_tome": (10, 14),  # own cover per family
               "storm_tome": (13, 14), "shadow_tome": (12, 14),
               "light_tome": (11, 14), "arcane_tome": (7, 14)}
dict.update(_ITEM_TILES1_CELL, {k: _BOOK_CELLS[magic.family_of(k)] for k in magic.SPELLS})
_ITEM_USE_HINT.update({k: f"SPACE: Cast ({v.energy:g} energy) - {magic.ABILITIES[v.kind][v.level - 1]}"
                       for k, v in magic.SPELLS.items()})
ITEM_NAMES = _BookAwareDict(ITEM_NAMES, books.display_name)
_ITEM_USE_HINT = _BookAwareDict(_ITEM_USE_HINT, books.use_hint)
_ITEM_TILES1_CELL = _BookAwareDict(_ITEM_TILES1_CELL, lambda _n: _ITEM_TILES1_CELL_BOOK)

# Explorer maps ("explorer_map_<id>", gameplay/maps.py) are unique items just like written books: every
# one has its own target.  The two names the librarian's trade table lists (a map is made when the
# trade goes through) are ordinary entries.  A map with no registry data shows the faded sprite.
_CELL_FADED_MAP = (15, 13)
_CELL_STRONGHOLD_MAP = (16, 13)
_CELL_TREASURE_MAP = (17, 13)
ITEM_NAMES.update({maps.TEMPLATE_TREASURE: "Treasure Map", maps.TEMPLATE_STRONGHOLD: "Stronghold Map"})
dict.update(_ITEM_TILES1_CELL, {maps.TEMPLATE_TREASURE: _CELL_TREASURE_MAP,
                                maps.TEMPLATE_STRONGHOLD: _CELL_STRONGHOLD_MAP})


def _map_cell(name):
    m = maps.get(name)
    if m is None:
        return _CELL_FADED_MAP
    # a portal stronghold looks like a plain stronghold map
    return _CELL_TREASURE_MAP if m["kind"] == maps.KIND_TREASURE else _CELL_STRONGHOLD_MAP


class _MapAwareDict(dict):
    def __init__(self, base, map_value):
        super().__init__(base)
        self._map_value = map_value

    def get(self, key, default=None):
        if isinstance(key, str) and key.startswith(maps.PREFIX):
            return self._map_value(key)
        return super().get(key, default)


ITEM_NAMES = _MapAwareDict(ITEM_NAMES, maps.display_name)
_ITEM_USE_HINT = _MapAwareDict(_ITEM_USE_HINT, maps.use_hint)
_ITEM_TILES1_CELL = _MapAwareDict(_ITEM_TILES1_CELL, _map_cell)

_EQUIP_SLOT_LABEL = {"helmet": "Head", "chestplate": "Chest",
                     "leggings": "Legs", "boots": "Feet", "offhand": "Hand"}
EQUIP_SLOTS = ["helmet", "chestplate", "leggings", "boots", "offhand"]

# Armor items, for the equip-slot UI — maps item name to which slot it fills.
_ARMOR_ITEMS = {
    "iron_helmet": "helmet", "iron_chestplate": "chestplate",
    "iron_leggings": "leggings", "iron_boots": "boots",
    "gold_helmet": "helmet", "gold_chestplate": "chestplate",
    "gold_leggings": "leggings", "gold_boots": "boots",
}


def _make_placeholder(size):
    s = pygame.Surface(size, pygame.SRCALPHA)
    s.fill((180, 60, 180, 200))
    return s


def _draw_slot(surf, rect, selected=False, hover=False):
    bg = (60, 60, 60) if not hover else (80, 80, 80)
    bd = (255, 200, 0) if selected else ((150, 150, 150) if hover else (100, 100, 100))
    pygame.draw.rect(surf, bg, rect, border_radius=4)
    pygame.draw.rect(surf, bd, rect, 2 if selected else 1, border_radius=4)


def _draw_craft_arrow(surf, from_rect, to_rect, color=(180, 180, 180)):
    """Simple '->' arrow between a crafting grid and its output slot.
    The tip stops exactly at to_rect's left edge (never inside it) so
    it can't be painted over by the output slot's background, regardless
    of draw order between this call and the slot itself."""
    y = (from_rect.centery + to_rect.centery) // 2
    x1 = from_rect.right + 4
    x2 = to_rect.left - 4
    if x2 <= x1:
        return
    pygame.draw.line(surf, color, (x1, y), (x2, y), 3)
    pygame.draw.polygon(surf, color, [
        (x2 - 8, y - 6), (x2 - 8, y + 6), (x2, y),
    ])


class UI:
    def __init__(self, tiles_dir: Path | None = None):
        self.font       = legacy_font(22)
        self.font_small = legacy_font(16)
        self.font_big   = legacy_font(48)
        self.font_tip   = legacy_font(19)
        # Used only for the recipe book's tab labels on a narrow panel
        # (see draw_recipe_book) — at the panel's minimum width, 5 tabs
        # sharing that space don't have room for font_small's own size
        # without "Building"/"Furniture" colliding into their
        # neighbors; this smaller size was measured to fit all 5
        # category labels within the panel's actual floor width.
        self.font_tiny  = legacy_font(13)

        # Cache of item_name → scaled Surface
        self._item_images: dict[str, pygame.Surface] = {}
        self._tiles_dir: Path | None = tiles_dir
        self._tiles1_sheet: pygame.Surface | None = None

        # Chest panel shape/title. GamePanel swaps these when it opens a
        # bookshelf (1x6, "Bookshelf") instead of a normal 3x9 chest; the
        # rects, panel bounds and click handling all read them.
        self.chest_rows = CHEST_ROWS
        self.chest_cols = CHEST_COLS
        self.chest_title = "Chest  (E to close)"

    def set_tiles_dir(self, tiles_dir: Path):
        """Called by GamePanel after pygame is initialised."""
        self._tiles_dir = tiles_dir
        self._tiles1_sheet = None
        self._item_images.clear()   # reload if dir changes
        self._world_item_images = {}

    # Kept for backward compatibility with any old call sites.
    def set_objects_dir(self, objects_dir: Path):
        self.set_tiles_dir(objects_dir.parent / "tiles" if objects_dir.name == "objects" else objects_dir)

    def _get_tiles1_sheet(self) -> pygame.Surface | None:
        if self._tiles1_sheet is not None:
            return self._tiles1_sheet
        if self._tiles_dir is None:
            return None
        path = self._tiles_dir / "DungeonsCraft_Tiles1.png"
        try:
            self._tiles1_sheet = pygame.image.load(str(path)).convert_alpha()
            lava.paint_art(self._tiles1_sheet)       # obsidian icon lives in a painted cell
        except Exception:
            self._tiles1_sheet = None
        return self._tiles1_sheet

    def _minecart_raw(self):
        """16x16 icon of the minecart item: the side-on frame of assets/objects/minecart_sheet_16x16.png
        (the item has no cell on Tiles1). None if the file cannot be read."""
        raw = getattr(self, "_minecart_raw_img", False)
        if raw is False:
            raw = None
            try:
                if self._tiles_dir is not None:
                    sheet = pygame.image.load(
                        str(self._tiles_dir.parent / "objects" / "minecart_sheet_16x16.png")).convert_alpha()
                    raw = pygame.Surface((16, 16), pygame.SRCALPHA)
                    raw.blit(sheet, (0, 0), pygame.Rect(16, 0, 16, 16))
            except Exception:
                raw = None
            self._minecart_raw_img = raw
        return raw

    def _furniture_raw(self, name: str):
        """16x16 art of a furniture / carpet item (assets/tiles/props), cached; None for any other item."""
        if name not in furniture.ALL_ITEMS and name not in flags.SYMBOL_OF_ITEM \
                and name not in nether_items.NETHER_ITEMS:   # (wall flags + Netherfall items share this cache)
            return None
        cache = getattr(self, "_furniture_raw_cache", None)
        if cache is None:
            cache = self._furniture_raw_cache = {}
        if name not in cache:
            raw = None
            try:
                if self._tiles_dir is not None:
                    root = self._tiles_dir.parent.parent
                    if name in nether_items.NETHER_ITEMS:
                        raw = nether_items.item_icon(root, name)
                    else:
                        raw = flags.item_icon(root, name) if name in flags.SYMBOL_OF_ITEM else furniture.item_icon(root, name)
            except Exception:
                raw = None
            cache[name] = raw
        return cache[name]

    def _get_item_image(self, name: str) -> pygame.Surface | None:
        """Crop and cache the Tiles1 icon for an item name. Returns a
        placeholder if the item has no registered cell or the sheet
        can't be loaded."""
        if name in self._item_images:
            return self._item_images[name]
        if name in magic.SPELLS and magic.SPELLS[name].level > 1:    # family cover + level pips
            img = self._get_item_image(magic.family_of(name)).copy()
            px = max(2, img.get_width() // 10)
            for i in range(magic.SPELLS[name].level):
                pip = pygame.Rect(1 + i * (px + 2), img.get_height() - px - 2, px, px)
                pygame.draw.rect(img, (30, 16, 8), pip.inflate(2, 2))
                pygame.draw.rect(img, (255, 214, 90), pip)
            self._item_images[name] = img
            return img

        icon_size = (SLOT_SIZE - 8, SLOT_SIZE - 8)

        cell = _ITEM_TILES1_CELL.get(name)
        sheet = self._get_tiles1_sheet()
        plant_icon = plant_icon_for_item(sheet, name)
        if plant_icon is not None:   # mushroom / flower: drawn or cut from a shared cell
            self._item_images[name] = pygame.transform.scale(plant_icon, icon_size)
            return self._item_images[name]
        if name == "minecart" and self._minecart_raw() is not None:
            self._item_images[name] = pygame.transform.scale(self._minecart_raw(), icon_size)
            return self._item_images[name]
        furn = self._furniture_raw(name)          # table / chair / throne / carpet (props art)
        if furn is not None:
            if name in _TILE_ITEM_OUTLINE:        # Netherfall ground blocks: same black frame as the overworld's
                furn = _outline_tile_item(furn.copy(), name)
            self._item_images[name] = pygame.transform.scale(furn, icon_size)
            return self._item_images[name]
        if cell is None or sheet is None:
            self._item_images[name] = _make_placeholder(icon_size)
            return self._item_images[name]

        col, row = cell
        try:
            raw = pygame.Surface((16, 16), pygame.SRCALPHA)
            raw.blit(sheet, (0, 0), pygame.Rect(col * 16, row * 16, 16, 16))
            raw = _outline_tile_item(_tint_item_surface(raw, name), name)
            img = pygame.transform.scale(raw, icon_size)
            self._item_images[name] = img
        except Exception:
            self._item_images[name] = _make_placeholder(icon_size)

        return self._item_images[name]

    def _get_heart_image(self, state: str, out_px: int) -> pygame.Surface | None:
        """Crop and cache a heart icon ('empty' | 'half' | 'full') from
        Tiles1, scaled to out_px. Same crop mechanics as _get_item_image,
        cached per (state, out_px) so different HUD scales don't collide."""
        cache = getattr(self, "_heart_images", None)
        if cache is None:
            cache = self._heart_images = {}
        key = (state, out_px)
        if key in cache:
            return cache[key]

        cell = _HEART_TILES1_CELL.get(state)
        sheet = self._get_tiles1_sheet()
        if cell is None or sheet is None:
            cache[key] = _make_placeholder((out_px, out_px))
            return cache[key]

        col, row = cell
        try:
            raw = pygame.Surface((16, 16), pygame.SRCALPHA)
            raw.blit(sheet, (0, 0), pygame.Rect(col * 16, row * 16, 16, 16))
            img = pygame.transform.scale(raw, (out_px, out_px))
            cache[key] = img
        except Exception:
            cache[key] = _make_placeholder((out_px, out_px))
        return cache[key]

    def _get_hunger_image(self, state: str, out_px: int) -> pygame.Surface | None:
        """Same crop/cache mechanics as _get_heart_image, reading the
        hunger row (_HUNGER_TILES1_CELL) instead of the heart row."""
        cache = getattr(self, "_hunger_images", None)
        if cache is None:
            cache = self._hunger_images = {}
        key = (state, out_px)
        if key in cache:
            return cache[key]

        cell = _HUNGER_TILES1_CELL.get(state)
        sheet = self._get_tiles1_sheet()
        if cell is None or sheet is None:
            cache[key] = _make_placeholder((out_px, out_px))
            return cache[key]

        col, row = cell
        try:
            raw = pygame.Surface((16, 16), pygame.SRCALPHA)
            raw.blit(sheet, (0, 0), pygame.Rect(col * 16, row * 16, 16, 16))
            img = pygame.transform.scale(raw, (out_px, out_px))
            cache[key] = img
        except Exception:
            cache[key] = _make_placeholder((out_px, out_px))
        return cache[key]

    def _get_energy_image(self, state: str, out_px: int) -> pygame.Surface | None:
        """Energy icon ('empty' | 'half' | 'full') from Tiles1 c6-c8,r0, same
        crop/cache mechanics as the heart/hunger icons. While that part of the
        sheet is still blank (art not drawn yet) a plain lightning-bolt stand-in
        is drawn instead, so the bar works now and switches to the real art
        automatically as soon as it is on the sheet."""
        cache = getattr(self, "_energy_images", None)
        if cache is None:
            cache = self._energy_images = {}
        key = (state, out_px)
        if key in cache:
            return cache[key]

        cell = _ENERGY_TILES1_CELL.get(state)
        sheet = self._get_tiles1_sheet()
        if cell is None or sheet is None:
            cache[key] = _make_placeholder((out_px, out_px))
            return cache[key]

        col, row = cell
        try:
            raw = pygame.Surface((16, 16), pygame.SRCALPHA)
            raw.blit(sheet, (0, 0), pygame.Rect(col * 16, row * 16, 16, 16))
            if pygame.mask.from_surface(raw).count() == 0:     # art not on the sheet yet
                raw = self._fallback_energy_icon(state)
            cache[key] = pygame.transform.scale(raw, (out_px, out_px))
        except Exception:
            cache[key] = _make_placeholder((out_px, out_px))
        return cache[key]

    @staticmethod
    def _fallback_energy_icon(state: str) -> pygame.Surface:
        """Temporary 16x16 lightning bolt: yellow = full, left half yellow = half, grey = empty."""
        bolt = [(9, 1), (4, 9), (7, 9), (6, 15), (12, 6), (9, 6), (11, 1)]
        def layer(fill, outline):
            s = pygame.Surface((16, 16), pygame.SRCALPHA)
            pygame.draw.polygon(s, fill, bolt)
            pygame.draw.polygon(s, outline, bolt, 1)
            return s
        empty = layer((58, 52, 44), (24, 20, 16))
        if state == "empty":
            return empty
        full = layer((255, 214, 56), (120, 78, 8))
        if state == "full":
            return full
        half = empty.copy()
        half.blit(full, (0, 0), pygame.Rect(0, 0, 8, 16))
        return half

    def get_world_item_icon(self, name: str, out_px: int) -> pygame.Surface | None:
        """Same source art as _get_item_image, but scaled to an arbitrary
        pixel size — used for ground-item drops, which render at whatever
        size the world/camera zoom calls for rather than the fixed
        inventory slot size. Cached per (name, out_px) pair."""
        cache = getattr(self, "_world_item_images", None)
        if cache is None:
            cache = self._world_item_images = {}
        key = (name, out_px)
        if key in cache:
            return cache[key]

        cell = _ITEM_TILES1_CELL.get(name)
        sheet = self._get_tiles1_sheet()
        plant_icon = plant_icon_for_item(sheet, name)
        if plant_icon is not None:   # mushroom / flower
            cache[key] = pygame.transform.scale(plant_icon, (out_px, out_px))
            return cache[key]
        if name == "minecart" and self._minecart_raw() is not None:
            cache[key] = pygame.transform.scale(self._minecart_raw(), (out_px, out_px))
            return cache[key]
        furn = self._furniture_raw(name)
        if furn is not None:
            if name in _TILE_ITEM_OUTLINE:        # (dropped items on the ground use this path)
                furn = _outline_tile_item(furn.copy(), name)
            cache[key] = pygame.transform.scale(furn, (out_px, out_px))
            return cache[key]
        if cell is None or sheet is None:
            cache[key] = _make_placeholder((out_px, out_px))
            return cache[key]

        col, row = cell
        try:
            raw = pygame.Surface((16, 16), pygame.SRCALPHA)
            raw.blit(sheet, (0, 0), pygame.Rect(col * 16, row * 16, 16, 16))
            raw = _outline_tile_item(_tint_item_surface(raw, name), name)
            img = pygame.transform.scale(raw, (out_px, out_px))
            cache[key] = img
        except Exception:
            cache[key] = _make_placeholder((out_px, out_px))
        return cache[key]

    def _draw_item(self, surf, rect, name: str, count: int, durability=None):
        """
        durability, if given, is (remaining, max_uses) — draws a thin
        Minecraft-style bar directly under the icon, matching the
        real wiki spec precisely: starts green, shifts through yellow
        and orange to red as it depletes, the colored portion shrinks
        right-to-left leaving a gray empty remainder, and — critically
        — "unused items do not display a durability bar" at all, so
        durability=None (the default, used by every pre-existing call
        site unmodified) or a remaining/max_uses ratio of 1.0 (a
        never-yet-used tool) draws nothing extra here at all.
        """
        img = self._get_item_image(name)
        if img:
            # Centre the icon inside the slot
            ix = rect.x + (rect.width  - img.get_width())  // 2
            iy = rect.y + (rect.height - img.get_height()) // 2
            surf.blit(img, (ix, iy))
        if count > 1:
            cs = self.font_small.render(str(count), True, (255, 255, 255))
            # White text with dark shadow for readability
            shadow = self.font_small.render(str(count), True, (0, 0, 0))
            sx = rect.right  - cs.get_width()  - 3
            sy = rect.bottom - cs.get_height() - 2
            surf.blit(shadow, (sx + 1, sy + 1))
            surf.blit(cs,     (sx,     sy))

        if durability is not None:
            remaining, max_uses = durability
            if max_uses > 0 and remaining < max_uses:
                frac = max(0.0, min(1.0, remaining / max_uses))
                bar_w = rect.width - 6
                bar_h = 2
                bar_x = rect.x + 3
                bar_y = rect.bottom - 4
                # Gray empty-remainder track drawn first, full width —
                # the colored portion below is drawn shorter and left-
                # aligned over it, so the uncovered right portion of
                # THIS gray track is what actually reads as "the empty
                # part", matching the wiki's own "leaving an empty gray
                # part" description exactly.
                pygame.draw.rect(surf, (50, 50, 50), (bar_x, bar_y, bar_w, bar_h))
                filled_w = max(1, int(bar_w * frac))
                # Real Minecraft's exact 4-stop green -> yellow ->
                # orange -> red gradient, confirmed from the wiki
                # (durability page explicitly names all four stops in
                # that order, not just "green to red").
                if frac > 0.66:
                    color = (100, 220, 60)     # green
                elif frac > 0.33:
                    color = (230, 210, 40)     # yellow
                elif frac > 0.15:
                    color = (230, 140, 30)     # orange
                else:
                    color = (220, 40, 40)      # red
                pygame.draw.rect(surf, color, (bar_x, bar_y, filled_w, bar_h))

    # ── HUD ──────────────────────────────────────────────────────────────────

    HEART_SIZE   = SLOT_SIZE - 4   # sized to match the hotbar/inventory icons
    HEART_GAP    = 4               # gap between adjacent hearts
    HEARTS_PER_ROW = 10            # wrap to a new row after this many (Minecraft does the same)
    HUNGER_POINTS_PER_ICON = 4     # see draw_hunger's docstring for why this isn't 2
    HEART_HOTBAR_MARGIN = 10       # gap between the heart row and the hotbar below it
    ENERGY_POINTS_PER_ICON = 2     # like the hearts: max_energy 10 -> 5 icons

    def draw_hearts(self, screen, x, y, player_hp, player_max_hp):
        """
        Draw a Minecraft-style heart row: player_hp/player_max_hp are HP
        points where each heart = 2 points (so max_hp=10 -> 5 hearts,
        matching Minecraft's max_hp=20 -> 10 hearts convention). Handles
        odd HP correctly (half hearts) and any max_hp, wrapping to
        additional rows past HEARTS_PER_ROW.

        (x, y) is the TOP-LEFT of the heart row. Use hearts_rect() first
        if you want it centered above the hotbar instead.

        Returns (width, height) of the area drawn, so callers can lay
        out anything that needs to sit below/beside it.
        """
        player_hp     = max(0, player_hp)
        player_max_hp = max(0, player_max_hp)
        total_hearts  = (player_max_hp + 1) // 2   # ceil, so an odd max_hp still gets a heart
        full_hearts   = player_hp // 2
        has_half      = (player_hp % 2) == 1

        step = self.HEART_SIZE + self.HEART_GAP
        rows = max(1, (total_hearts + self.HEARTS_PER_ROW - 1) // self.HEARTS_PER_ROW) if total_hearts else 1

        for i in range(total_hearts):
            if i < full_hearts:
                state = "full"
            elif i == full_hearts and has_half:
                state = "half"
            else:
                state = "empty"
            img = self._get_heart_image(state, self.HEART_SIZE)
            if img is None:
                continue
            col = i % self.HEARTS_PER_ROW
            row = i // self.HEARTS_PER_ROW
            screen.blit(img, (x + col * step, y + row * step))

        width  = min(total_hearts, self.HEARTS_PER_ROW) * step - self.HEART_GAP if total_hearts else 0
        height = rows * step - self.HEART_GAP
        return max(0, width), max(0, height)

    def draw_hunger(self, screen, x, y, player_hunger, player_max_hunger):
        """
        Draw a Minecraft-style hunger row. Two differences from
        draw_hearts:
          - within each row, icon 0 sits at the RIGHTMOST slot rather
            than the leftmost, so the bar empties right-to-left and
            eats toward the screen centre — the same direction the
            (left-to-right) heart row empties toward — instead of both
            bars eating away from each other.
          - HUNGER_POINTS_PER_ICON (4, not hearts' 2) — real Minecraft
            gives hunger the same 20-point/10-icon scale as health, but
            this game's own health is already compressed to 10
            points/5 hearts, so a genuine 10-icon hunger row next to a
            5-icon heart row made hunger alone almost as wide as the
            entire hotbar — anchoring each row just outside the hotbar
            (see hearts_rect/hunger_rect) then put a full hotbar-width
            of empty space between them. 4 points/icon gives hunger 5
            icons too, matching hearts' width so they frame the hotbar
            symmetrically instead. player.hunger itself is untouched
            (still the real 0-20 value everything else reads) — this
            only changes how coarse the row LOOKS: a part-full icon can
            only show "half" (no quarter-icon art exists), so two
            hunger values up to 2 points apart can render identically.

        (x, y) is the TOP-LEFT of the icon row's bounding box (not
        necessarily where the first icon is drawn, since fill order is
        reversed). Use hunger_rect() first to get it right-aligned above
        the hotbar.
        """
        player_hunger     = max(0, player_hunger)
        player_max_hunger = max(0, player_max_hunger)
        ppi = self.HUNGER_POINTS_PER_ICON
        total_icons  = (player_max_hunger + ppi - 1) // ppi if player_max_hunger else 0
        full_icons   = player_hunger // ppi
        has_half     = (player_hunger % ppi) != 0

        step = self.HEART_SIZE + self.HEART_GAP
        per_row = self.HEARTS_PER_ROW
        rows = max(1, (total_icons + per_row - 1) // per_row) if total_icons else 1

        for i in range(total_icons):
            if i < full_icons:
                state = "full"
            elif i == full_icons and has_half:
                state = "half"
            else:
                state = "empty"
            img = self._get_hunger_image(state, self.HEART_SIZE)
            if img is None:
                continue
            row = i // per_row
            col_in_row = i % per_row
            icons_in_this_row = min(per_row, total_icons - row * per_row)
            col = icons_in_this_row - 1 - col_in_row
            screen.blit(img, (x + col * step, y + row * step))

        width  = min(total_icons, per_row) * step - self.HEART_GAP if total_icons else 0
        height = rows * step - self.HEART_GAP
        return max(0, width), max(0, height)

    def draw_energy(self, screen, x, y, player_energy, player_max_energy, denied=False):
        """Energy row: left-to-right like the hearts, 2 points per icon (a half icon =
        1 point). `denied` tints it red for a moment after a swing was refused.
        (x, y) is the top-left of the row; use energy_rect() to centre it above the
        hotbar, between the hearts and the hunger bar."""
        player_energy     = max(0, int(player_energy))          # whole points only
        player_max_energy = max(0, player_max_energy)
        ppi = self.ENERGY_POINTS_PER_ICON
        total_icons = (player_max_energy + ppi - 1) // ppi if player_max_energy else 0
        full_icons  = player_energy // ppi
        has_half    = (player_energy % ppi) != 0
        step = self.HEART_SIZE + self.HEART_GAP
        for i in range(total_icons):
            if i < full_icons:
                state = "full"
            elif i == full_icons and has_half:
                state = "half"
            else:
                state = "empty"
            img = self._get_energy_image(state, self.HEART_SIZE)
            if img is None:
                continue
            if denied:
                img = img.copy()
                img.fill((140, 0, 0, 0), special_flags=pygame.BLEND_RGB_ADD)
            screen.blit(img, (x + i * step, y))
        width = total_icons * step - self.HEART_GAP if total_icons else 0
        return max(0, width), self.HEART_SIZE

    def energy_rect(self, screen_w, screen_h, player_max_energy):
        """Top-left (x, y) + (width, height) of the energy row: centred above the hotbar,
        on the same line as the hearts (hotbar's left) and hunger (hotbar's right)."""
        player_max_energy = max(0, player_max_energy)
        ppi = self.ENERGY_POINTS_PER_ICON
        total_icons = (player_max_energy + ppi - 1) // ppi if player_max_energy else 0
        step   = self.HEART_SIZE + self.HEART_GAP
        width  = total_icons * step - self.HEART_GAP if total_icons else 0
        height = self.HEART_SIZE
        hotbar_rects = self.hotbar_rects(screen_w, screen_h)
        centre_x = (hotbar_rects[0].left + hotbar_rects[-1].right) // 2
        x = centre_x - width // 2
        y = hotbar_rects[0].y - self.HEART_HOTBAR_MARGIN - height
        return x, y, width, height

    def hearts_rect(self, screen_w, screen_h, player_max_hp):
        """
        Top-left (x, y) + (width, height) for the heart row, sitting
        directly above the hotbar and ENDING exactly at the hotbar's own
        left edge (i.e. entirely to its left) — mirrors hunger_rect(),
        which starts exactly at the hotbar's right edge (entirely to its
        right). Deliberately anchored OUTSIDE the hotbar's own span
        rather than aligned to sit inside it: at this icon size, 10
        hunger icons alone (see hunger_rect) are nearly as wide as the
        whole 9-slot hotbar, so lining either row up to start AT a
        hotbar edge and extend inward put them almost entirely on top of
        each other. Anchoring outward instead guarantees no overlap with
        the hotbar OR with each other, regardless of icon count.
        """
        player_max_hp = max(0, player_max_hp)
        total_hearts  = (player_max_hp + 1) // 2
        step  = self.HEART_SIZE + self.HEART_GAP
        rows  = max(1, (total_hearts + self.HEARTS_PER_ROW - 1) // self.HEARTS_PER_ROW) if total_hearts else 1
        width = min(total_hearts, self.HEARTS_PER_ROW) * step - self.HEART_GAP if total_hearts else 0
        height = rows * step - self.HEART_GAP

        hotbar_rects = self.hotbar_rects(screen_w, screen_h)
        hotbar_y     = hotbar_rects[0].y

        x = hotbar_rects[0].x - width
        y = hotbar_y - self.HEART_HOTBAR_MARGIN - height
        return x, y, width, height

    def hunger_rect(self, screen_w, screen_h, player_max_hunger):
        """
        Top-left (x, y) + (width, height) for the hunger row, sitting
        directly above the hotbar and STARTING exactly at the hotbar's
        own right edge (entirely to its right). See hearts_rect()'s
        docstring for why this is anchored outward rather than inward.
        """
        player_max_hunger = max(0, player_max_hunger)
        ppi = self.HUNGER_POINTS_PER_ICON
        total_icons = (player_max_hunger + ppi - 1) // ppi if player_max_hunger else 0
        step  = self.HEART_SIZE + self.HEART_GAP
        rows  = max(1, (total_icons + self.HEARTS_PER_ROW - 1) // self.HEARTS_PER_ROW) if total_icons else 1
        width = min(total_icons, self.HEARTS_PER_ROW) * step - self.HEART_GAP if total_icons else 0
        height = rows * step - self.HEART_GAP

        hotbar_rects = self.hotbar_rects(screen_w, screen_h)
        hotbar_y     = hotbar_rects[0].y
        hotbar_right = hotbar_rects[-1].right

        x = hotbar_right
        y = hotbar_y - self.HEART_HOTBAR_MARGIN - height
        return x, y, width, height

    HUD_BG_COLOR        = (10, 10, 14, 150)    # dark, see-through panel behind the status bars
    HUD_BG_COLOR_DENIED = (70, 0, 0, 170)      # same panel, reddish, while a swing is refused
    HUD_BG_PAD_X = 12
    HUD_BG_PAD_Y = 8

    def _draw_hud_backdrop(self, screen, x, y, w, h, pad_left=None, pad_right=None, danger=False):
        """One soft dark rounded panel behind the whole bottom HUD (hearts, energy, hunger
        and the hotbar) so the icons stay readable on any background (bright grass, lava,
        snow...). Drawn before the icons/hotbar, which sit on top of it."""
        if w <= 0 or h <= 0:
            return
        pl = self.HUD_BG_PAD_X if pad_left  is None else pad_left
        pr = self.HUD_BG_PAD_X if pad_right is None else pad_right
        py = self.HUD_BG_PAD_Y
        bw, bh = w + pl + pr, h + 2 * py
        color = self.HUD_BG_COLOR_DENIED if danger else self.HUD_BG_COLOR
        cache = getattr(self, "_hud_bg_cache", None)
        if cache is None:
            cache = self._hud_bg_cache = {}
        key = (bw, bh, color)
        surf = cache.get(key)
        if surf is None:
            surf = pygame.Surface((bw, bh), pygame.SRCALPHA)
            pygame.draw.rect(surf, color, surf.get_rect(), border_radius=12)
            pygame.draw.rect(surf, (255, 255, 255, 28), surf.get_rect(), width=1, border_radius=12)
            cache[key] = surf
        screen.blit(surf, (x - pl, y - py))

    def draw_hud(self, screen, player_hp, player_max_hp,
                 seed_display="", depth=0, coords="",
                 screen_w=None, screen_h=None,
                 player_hunger=None, player_max_hunger=None,
                 player_energy=None, player_max_energy=None, player_energy_denied=False):
        if screen_w is None:
            screen_w = screen.get_width()
        if screen_h is None:
            screen_h = screen.get_height()
        hx, hy, hw, hh = self.hearts_rect(screen_w, screen_h, player_max_hp)
        parts = [pygame.Rect(hx, hy, hw, hh)]
        if player_max_hunger is not None:
            parts.append(pygame.Rect(*self.hunger_rect(screen_w, screen_h, player_max_hunger)))
        if player_max_energy is not None:
            parts.append(pygame.Rect(*self.energy_rect(screen_w, screen_h, player_max_energy)))
        hb = self.hotbar_rects(screen_w, screen_h)
        parts.append(hb[0].unionall(hb[1:]))
        parts.append(self.offhand_indicator_rect(screen_w, screen_h))
        panel = parts[0].unionall(parts[1:])
        self._draw_hud_backdrop(screen, panel.x, panel.y, panel.w, panel.h)

        self.draw_hearts(screen, hx, hy, player_hp, player_max_hp)

        if player_max_hunger is not None:
            ux, uy, _, _ = self.hunger_rect(screen_w, screen_h, player_max_hunger)
            self.draw_hunger(screen, ux, uy, player_hunger or 0, player_max_hunger)

        if player_max_energy is not None:
            ex, ey, _, _ = self.energy_rect(screen_w, screen_h, player_max_energy)
            self.draw_energy(screen, ex, ey, player_energy or 0, player_max_energy, player_energy_denied)

        # Top-right info stack (seed / depth / coordinates). Line pitch is
        # the font height plus a small gap so the lines get a little room
        # instead of touching; draw_effects starts below this stack using
        # the same pitch (see hud_line_pitch).
        pitch = self.hud_line_pitch()
        if seed_display:
            surf = self.font_small.render(f"Seed: {seed_display}",
                                          True, (225, 225, 225))
            self._draw_hud_label(screen, surf, 8)

        depth_name = _DEPTH_NAMES.get(depth, "")
        if depth_name:
            color = _DEPTH_COLORS.get(depth, (255, 255, 255))
            ds = self.font_small.render(depth_name, True, color)
            self._draw_hud_label(screen, ds, 8 + pitch, border=color)

        if coords:
            cs = self.font_small.render(coords, True, (215, 232, 255))
            self._draw_hud_label(screen, cs, 8 + 2 * pitch)

    def _draw_hud_label(self, screen, text_surf, y, border=None):
        """Seed / depth / coordinates sit on a dark translucent plate (with a thin border in the
        depth's colour for the depth line) so they stay readable on any ground -- snow, sand, lava."""
        pad_x, pad_y = 6, 1
        w, h = text_surf.get_width() + pad_x * 2, text_surf.get_height() + pad_y * 2
        x = screen.get_width() - 8 + pad_x - w + 2          # text keeps its old right edge (8 px)
        plate = pygame.Surface((w, h), pygame.SRCALPHA)
        pygame.draw.rect(plate, (10, 10, 16, 180), plate.get_rect(), border_radius=4)
        if border is not None:
            pygame.draw.rect(plate, (*border, 200), plate.get_rect(), 1, border_radius=4)
        screen.blit(plate, (x, y - pad_y))
        screen.blit(text_surf, (x + pad_x, y))

    HUD_LINE_GAP = 5   # px of breathing room between the top-right HUD lines

    def hud_line_pitch(self) -> int:
        """Vertical distance between consecutive top-right HUD lines."""
        return self.font_small.get_height() + self.HUD_LINE_GAP

    # ── Slot layout helpers ───────────────────────────────────────────────────

    def hotbar_rects(self, screen_w, screen_h):
        total_w = HOTBAR_SLOTS * SLOT_OUTER - SLOT_PAD
        x0 = screen_w // 2 - total_w // 2
        y0 = screen_h - SLOT_SIZE - 10
        return [pygame.Rect(x0 + i * SLOT_OUTER, y0, SLOT_SIZE, SLOT_SIZE)
                for i in range(HOTBAR_SLOTS)]

    def offhand_indicator_rect(self, screen_w, screen_h):
        """Small always-visible slot just left of the hotbar showing
        whatever's equipped in the off-hand, so the player can see it
        during normal play without opening the full inventory screen —
        same placement Minecraft uses for its own off-hand slot. Only
        meaningful during the hotbar-only draw path (inventory closed);
        the full inventory screen already shows the off-hand slot as
        part of the Gear column instead (see equip_rects)."""
        hb = self.hotbar_rects(screen_w, screen_h)
        first = hb[0]
        return pygame.Rect(first.x - SLOT_OUTER - 14, first.y, SLOT_SIZE, SLOT_SIZE)

    def inv_rects(self, screen_w, screen_h):
        total_w = INV_COLS * SLOT_OUTER - SLOT_PAD
        x0 = screen_w // 2 - total_w // 2
        hotbar_y = screen_h - SLOT_SIZE - 10
        y0 = hotbar_y - (INV_ROWS * SLOT_OUTER) - 28
        rects = []
        for row in range(INV_ROWS):
            for col in range(INV_COLS):
                rects.append(pygame.Rect(
                    x0 + col * SLOT_OUTER,
                    y0 + row * SLOT_OUTER,
                    SLOT_SIZE, SLOT_SIZE,
                ))
        return rects

    def chest_inv_rects(self, screen_w, screen_h):
        """Slot rects for the chest panel (drawn above the player inventory)."""
        cols, rows = self.chest_cols, self.chest_rows
        total_w = cols * SLOT_OUTER - SLOT_PAD
        x0 = screen_w // 2 - total_w // 2
        hotbar_y = screen_h - SLOT_SIZE - 10
        # player inv top: hotbar_y - INV_ROWS*SLOT_OUTER - 28
        player_inv_top = hotbar_y - INV_ROWS * SLOT_OUTER - 28
        # chest panel sits above player inv with a 36px gap for the label
        y0 = player_inv_top - rows * SLOT_OUTER - 36
        rects = []
        for row in range(rows):
            for col in range(cols):
                rects.append(pygame.Rect(
                    x0 + col * SLOT_OUTER,
                    y0 + row * SLOT_OUTER,
                    SLOT_SIZE, SLOT_SIZE,
                ))
        return rects

    def equip_rects(self, screen_w, screen_h):
        """5 vertical equip slots to the left of the inventory panel:
        helmet, chestplate, leggings, boots, then off-hand (top to
        bottom) — see EQUIP_SLOTS for the authoritative order.

        Anchored to the HOTBAR from the bottom, not to the inventory
        panel's top row: there are 5 equip slots but the inventory grid
        is only INV_ROWS (3) rows tall, so the equip column is taller
        than the inventory panel. Anchoring to the panel's top (the old
        behaviour) let that extra height silently overflow downward,
        past the panel and into the hotbar, which is exactly what was
        hiding the Defense label. Anchoring to the hotbar instead
        guarantees the Defense label's clearance is always correct by
        construction — the column simply extends upward from a fixed
        safe point, into the (otherwise empty) space above the
        inventory panel's top row, which has nothing else drawn there
        except the "Gear" title.
        """
        inv_r = self.inv_rects(screen_w, screen_h)
        px = inv_r[0].x - 8
        x0 = px - SLOT_OUTER - 10

        hotbar_y    = screen_h - SLOT_SIZE - 10
        label_h     = 22   # room reserved below the slots for "Defense: N"
        equip_col_h = len(EQUIP_SLOTS) * SLOT_OUTER - SLOT_PAD
        bottom_margin = 14  # clearance between the Defense label and the hotbar

        y_bottom = hotbar_y - bottom_margin - label_h
        y0 = y_bottom - equip_col_h
        return [pygame.Rect(x0, y0 + i * SLOT_OUTER, SLOT_SIZE, SLOT_SIZE)
                for i in range(len(EQUIP_SLOTS))]

    def craft_basic_rects(self, screen_w, screen_h):
        """2x2 always-available crafting grid, top-right of the inventory panel."""
        inv_r = self.inv_rects(screen_w, screen_h)
        total_w = INV_COLS * SLOT_OUTER - SLOT_PAD
        px = inv_r[0].x - 8
        py = inv_r[0].y - 28
        x0 = px + total_w + 16 + 24
        y0 = py + 30
        rects = []
        for row in range(CRAFT_BASIC_SIZE):
            for col in range(CRAFT_BASIC_SIZE):
                rects.append(pygame.Rect(
                    x0 + col * SLOT_OUTER, y0 + row * SLOT_OUTER,
                    SLOT_SIZE, SLOT_SIZE,
                ))
        return rects

    def craft_basic_output_rect(self, screen_w, screen_h):
        grid_r = self.craft_basic_rects(screen_w, screen_h)
        x0 = grid_r[0].x + CRAFT_BASIC_SIZE * SLOT_OUTER + 28
        y0 = grid_r[0].y + (CRAFT_BASIC_SIZE * SLOT_OUTER - SLOT_PAD) // 2 - SLOT_SIZE // 2
        return pygame.Rect(x0, y0, SLOT_SIZE, SLOT_SIZE)

    def station_craft_rects(self, screen_w, screen_h, size):
        """NxN crafting grid for a station screen (Crafting Table / Anvil),
        positioned above the player inventory panel like the chest UI."""
        total_w = size * SLOT_OUTER - SLOT_PAD
        combined_w = total_w + 24 + SLOT_SIZE + 40   # grid + gap + output + margin
        hotbar_y = screen_h - SLOT_SIZE - 10
        player_inv_top = hotbar_y - INV_ROWS * SLOT_OUTER - 28
        y0 = player_inv_top - size * SLOT_OUTER - 36
        x0 = screen_w // 2 - combined_w // 2
        rects = []
        for row in range(size):
            for col in range(size):
                rects.append(pygame.Rect(
                    x0 + col * SLOT_OUTER, y0 + row * SLOT_OUTER,
                    SLOT_SIZE, SLOT_SIZE,
                ))
        return rects

    def station_output_rect(self, screen_w, screen_h, size):
        grid_r = self.station_craft_rects(screen_w, screen_h, size)
        total_h = size * SLOT_OUTER - SLOT_PAD
        x0 = grid_r[0].x + size * SLOT_OUTER + 24
        y0 = grid_r[0].y + total_h // 2 - SLOT_SIZE // 2
        return pygame.Rect(x0, y0, SLOT_SIZE, SLOT_SIZE)

    # ── Recipe book (crafting table & anvil) ────────────────────────────

    RECIPE_BOOK_ROWS_VISIBLE = 6   # how many recipe entries fit in the
                                   # list at once before scrolling kicks in

    def recipe_book_layout(self, screen_w, screen_h, size, num_categories, num_recipes):
        """
        All click/draw geometry for the recipe book, in one place —
        same "hit-testing and drawing must agree, so compute it exactly
        once" reasoning as every other panel's own *_rects() method
        here, and the same lesson the sign editor's _sign_editor_layout
        learned the hard way (see game_panel.py's history on that).

        Returns a dict with:
          "button"     — the small book-icon toggle rect, positioned
                         just left of the crafting grid's own panel
                         edge, vertically centered on the grid — this
                         exists and is clickable REGARDLESS of whether
                         the book is currently open (it's the same
                         button that opens AND closes it).
          "panel"      — the full book panel bounds, tall and narrow,
                         sitting immediately left of "button". Callers
                         should only read/use this when the book is
                         actually open.
          "tabs"       — one rect per category tab, a horizontal strip
                         across the top of the panel.
          "rows"       — up to RECIPE_BOOK_ROWS_VISIBLE rects for
                         recipe entries, stacked in the panel body below
                         the tabs. This is a FIXED-length list (always
                         RECIPE_BOOK_ROWS_VISIBLE rects) regardless of
                         num_recipes — the caller maps these onto
                         whichever recipes are actually visible at the
                         current scroll offset; a scroll offset near the
                         end with fewer remaining recipes than rows
                         means the caller simply doesn't use every row.
          "scroll_up"/"scroll_down" — small arrow-button rects, only
                         meaningful (and only drawn) when num_recipes
                         exceeds RECIPE_BOOK_ROWS_VISIBLE.
        """
        grid_r = self.station_craft_rects(screen_w, screen_h, size)
        total_h = size * SLOT_OUTER - SLOT_PAD
        grid_left = grid_r[0].x - 8   # matches station_panel_bounds' own cx0
        grid_top = grid_r[0].y - 28   # matches station_panel_bounds' own cy0

        button_size = 34
        button = pygame.Rect(
            grid_left - button_size - 14,
            grid_top + total_h // 2 - button_size // 2,
            button_size, button_size,
        )

        # Panel width shrinks on a narrow screen rather than staying a
        # fixed 340 and running off the left edge — an earlier version
        # used a flat 340 unconditionally and it clipped clean off
        # screen at 800px wide (a very ordinary window size, not an
        # edge case), cutting off entire tabs and every recipe row.
        # 220 is the floor: below that, tab labels like "Furniture"
        # stop fitting no matter what (see draw_recipe_book's tab-width
        # math), so this trades "smaller" for "still usable" rather
        # than shrinking indefinitely toward unusable.
        ideal_panel_w = 340
        available_left = button.x - 10   # space between screen edge and the button
        panel_w = max(220, min(ideal_panel_w, available_left - 10))

        # panel_h is DERIVED from the actual content below (tab strip +
        # every row + a dedicated strip for the scroll arrows + margins)
        # rather than a fixed guess — an earlier version hardcoded 360,
        # which left a real ~80px gap of nothing at the bottom (the
        # last row only reached tab_h + 8 + ROWS_VISIBLE*row_h ≈ 278px
        # down), looking exactly like unused list space even though
        # every row was already showing — the list wasn't hiding
        # content below the fold, the panel itself was just taller than
        # its own content for no reason. Computing it from
        # tab_h/row_h/ROWS_VISIBLE/arrow_size directly means the two
        # can't drift apart like that again.
        tab_h = 24
        tab_rows = 2
        search_h = 24
        row_h = 40
        arrow_size = 20
        rows_top_offset = tab_h * tab_rows + 8 + search_h + 6
        arrow_strip_h = arrow_size + 10   # room for scroll_down below the
                                          # last row, even when this
                                          # category doesn't need
                                          # scrolling — keeps panel_h
                                          # constant across categories
                                          # rather than resizing the
                                          # whole panel depending on
                                          # which tab happens to have
                                          # more than ROWS_VISIBLE items
        bottom_margin = 8
        panel_h = (rows_top_offset + self.RECIPE_BOOK_ROWS_VISIBLE * row_h
                   + arrow_strip_h + bottom_margin)

        panel_x = max(10, button.x - panel_w - 10)
        panel_y = max(10, min(grid_top + total_h // 2 - panel_h // 2, screen_h - panel_h - 10))
        panel = pygame.Rect(panel_x, panel_y, panel_w, panel_h)

        per_row = max(1, -(-num_categories // tab_rows))
        tab_w = panel_w // per_row
        tabs = [
            pygame.Rect(panel.x + (i % per_row) * tab_w, panel.y + (i // per_row) * tab_h,
                        tab_w, tab_h)
            for i in range(num_categories)
        ]
        search = pygame.Rect(panel.x + 8, panel.y + tab_h * tab_rows + 6,
                             panel_w - arrow_size - 22, search_h)

        rows_top = panel.y + rows_top_offset
        rows = [
            pygame.Rect(panel.x + 8, rows_top + i * row_h, panel_w - 16, row_h - 4)
            for i in range(self.RECIPE_BOOK_ROWS_VISIBLE)
        ]

        rows_bottom = rows_top + self.RECIPE_BOOK_ROWS_VISIBLE * row_h
        scroll_up = pygame.Rect(panel.right - arrow_size - 6, search.y + 2,
                                 arrow_size, arrow_size)
        # Anchored to rows_bottom (the dedicated arrow_strip_h space
        # reserved above), not panel.bottom — keeps a consistent gap
        # below the last row regardless of panel_h's own margins,
        # rather than the arrow drifting relative to whatever the
        # bottom margin happens to be.
        scroll_down = pygame.Rect(panel.right - arrow_size - 6, rows_bottom + 8,
                                   arrow_size, arrow_size)

        return {
            "button": button, "panel": panel, "tabs": tabs, "search": search, "rows": rows,
            "scroll_up": scroll_up, "scroll_down": scroll_down,
        }

    def draw_recipe_book_button(self, screen, screen_w, screen_h, size, is_open):
        """The small book-icon toggle, drawn regardless of whether the
        book is open (same as a real Minecraft crafting screen always
        showing the book icon) — clicking it is what flips is_open via
        game_panel._toggle_recipe_book. No dedicated book sprite exists
        in this project's tileset, so this draws a simple closed/open
        book glyph from plain shapes rather than referencing a sprite
        that doesn't exist."""
        layout = self.recipe_book_layout(screen_w, screen_h, size, 1, 0)
        rect = layout["button"]
        mx, my = pygame.mouse.get_pos()
        hover = rect.collidepoint(mx, my)

        bg = (90, 66, 40) if hover else (70, 50, 30)
        pygame.draw.rect(screen, bg, rect, border_radius=4)
        pygame.draw.rect(screen, (160, 110, 50), rect, 2, border_radius=4)

        # Simple book glyph: two angled "pages" meeting at a spine —
        # recognizable as a book without needing real art.
        cx, cy = rect.center
        pygame.draw.polygon(screen, (230, 210, 180), [
            (cx - 11, cy - 8), (cx - 1, cy - 5), (cx - 1, cy + 9), (cx - 11, cy + 6),
        ])
        pygame.draw.polygon(screen, (230, 210, 180), [
            (cx + 11, cy - 8), (cx + 1, cy - 5), (cx + 1, cy + 9), (cx + 11, cy + 6),
        ])
        pygame.draw.line(screen, (120, 90, 60), (cx, cy - 6), (cx, cy + 8), 2)
        return rect

    def draw_recipe_book(self, screen, screen_w, screen_h, size,
                          categories, current_category,
                          recipes, unlocked_outputs, scroll,
                          craftable_outputs=(), search="", search_focus=False):
        """
        The book panel itself — only called while recipe_book_open is
        True. `categories` is BOOK_CATEGORIES (list of (id, label)
        pairs); `recipes` is the full, already-category-filtered,
        unlocked-first-sorted list for the CURRENT tab (see
        game_panel._recipe_book_visible_recipes) — this method only
        handles pagination (via `scroll`) and drawing, not filtering or
        sorting, so the two stay decided in exactly one place.

        `unlocked_outputs` is a set of output-item-names the player has
        actually unlocked. game_panel._recipe_book_visible_recipes now
        hides locked recipes entirely (same as real Minecraft), so every
        recipe passed in here is normally unlocked; the greyed-out
        lock-glyph branch below is kept only as a fallback.

        `craftable_outputs` is a set of output-item-names the player
        could fully craft RIGHT NOW (has every ingredient the shape
        needs, not just "unlocked") — unlocked-but-not-currently-
        craftable recipes still show their real name and icon (clicking
        one is still useful, it fills the grid with whatever's
        available per _apply_book_recipe_to_grid), just without the
        extra highlight this uses for "you could finish this right
        now".
        """
        layout = self.recipe_book_layout(screen_w, screen_h, size,
                                          len(categories), len(recipes))
        panel = layout["panel"]
        mx, my = pygame.mouse.get_pos()

        pygame.draw.rect(screen, (40, 34, 28), panel, border_radius=6)
        pygame.draw.rect(screen, (160, 110, 50), panel, 2, border_radius=6)

        for (cat_id, label), rect in zip(categories, layout["tabs"]):
            active = (cat_id == current_category) and not search.strip()
            bg = (70, 50, 30) if active else (48, 40, 32)
            pygame.draw.rect(screen, bg, rect)
            txt_color = (240, 220, 180) if active else (150, 135, 115)
            # Drop to the smaller tiny font only when needed — checked
            # against THIS tab's own rendered width at the normal size,
            # not a hardcoded pixel threshold, so this stays correct if
            # panel width, category count, or label text ever changes.
            tab_font = self.font_small
            test = tab_font.render(label, True, txt_color)
            if test.get_width() > rect.width - 6:
                tab_font = self.font_tiny
                test = tab_font.render(label, True, txt_color)
            screen.blit(test, (rect.centerx - test.get_width() // 2,
                               rect.centery - test.get_height() // 2))
        pygame.draw.line(screen, (160, 110, 50),
                         (panel.x, layout["tabs"][-1].bottom),
                         (panel.right, layout["tabs"][-1].bottom), 2)

        box = layout["search"]
        pygame.draw.rect(screen, (26, 22, 18), box, border_radius=3)
        pygame.draw.rect(screen, (230, 190, 110) if search_focus else (110, 90, 66), box, 1,
                         border_radius=3)
        caret = "|" if search_focus and (pygame.time.get_ticks() // 500) % 2 == 0 else ""
        typed = search + caret
        hint = not search and not search_focus
        surf = self.font_small.render("Search..." if hint else typed, True,
                                      (120, 108, 92) if hint else (240, 220, 180))
        clip = max(0, surf.get_width() - (box.width - 12))       # keep the end of long text visible
        screen.blit(surf, (box.x + 6, box.centery - surf.get_height() // 2),
                    pygame.Rect(clip, 0, box.width - 12, surf.get_height()))

        if not recipes and layout["rows"]:
            msg = self.font_small.render("No matches" if search.strip() else "No recipes discovered yet", True, (130, 118, 100))
            r0 = layout["rows"][0]
            screen.blit(msg, (r0.x + 8, r0.y + 8))

        visible = recipes[scroll: scroll + self.RECIPE_BOOK_ROWS_VISIBLE]
        for i, rect in enumerate(layout["rows"]):
            if i >= len(visible):
                break
            recipe = visible[i]
            unlocked = recipe.output in unlocked_outputs
            hover = unlocked and rect.collidepoint(mx, my)

            if hover:
                pygame.draw.rect(screen, (60, 48, 34), rect, border_radius=3)
            elif recipe.output in craftable_outputs:
                pygame.draw.rect(screen, (48, 44, 30), rect, border_radius=3)

            icon_rect = pygame.Rect(rect.x + 2, rect.y + 2, rect.height - 4, rect.height - 4)
            if unlocked:
                self._draw_item(screen, icon_rect, recipe.output, recipe.output_count)
                name = ITEM_NAMES.get(recipe.output, recipe.output.title())
                color = (230, 215, 190) if recipe.output in craftable_outputs else (170, 155, 135)
            else:
                pygame.draw.rect(screen, (35, 32, 28), icon_rect, border_radius=3)
                pygame.draw.rect(screen, (80, 74, 66), icon_rect, 1, border_radius=3)
                # Small lock glyph — a plain rect "body" with a thin
                # arc-like "shackle" made of two short lines, simple
                # shapes rather than needing dedicated lock art.
                lx, ly = icon_rect.center
                pygame.draw.rect(screen, (110, 100, 88),
                                 pygame.Rect(lx - 6, ly - 2, 12, 9), border_radius=1)
                pygame.draw.arc(screen, (110, 100, 88),
                                pygame.Rect(lx - 5, ly - 9, 10, 10), 0, 3.14159, 2)
                name = "???"
                color = (110, 100, 88)

            name_surf = self.font_small.render(name, True, color)
            screen.blit(name_surf, (icon_rect.right + 8,
                                    rect.centery - name_surf.get_height() // 2))

        if len(recipes) > self.RECIPE_BOOK_ROWS_VISIBLE:
            up_hover = layout["scroll_up"].collidepoint(mx, my)
            down_hover = layout["scroll_down"].collidepoint(mx, my)
            can_up = scroll > 0
            can_down = scroll + self.RECIPE_BOOK_ROWS_VISIBLE < len(recipes)
            up_color = (230, 210, 180) if (can_up and up_hover) else (140, 125, 105) if can_up else (70, 62, 54)
            down_color = (230, 210, 180) if (can_down and down_hover) else (140, 125, 105) if can_down else (70, 62, 54)
            au = layout["scroll_up"]
            pygame.draw.polygon(screen, up_color, [
                (au.centerx, au.y + 4), (au.x + 4, au.bottom - 4), (au.right - 4, au.bottom - 4),
            ])
            ad = layout["scroll_down"]
            pygame.draw.polygon(screen, down_color, [
                (ad.centerx, ad.bottom - 4), (ad.x + 4, ad.y + 4), (ad.right - 4, ad.y + 4),
            ])

    def furnace_rects(self, screen_w, screen_h, cauldron=False):
        """3 slots for the furnace screen: input (top), fuel (bottom-left
        under input), output (right). Returns dict with keys
        'input', 'fuel', 'output'.

        cauldron=True adds a 4th slot, 'bottles', right of the ingredient
        slot (the water bottles being brewed), and shifts the output over."""
        hotbar_y = screen_h - SLOT_SIZE - 10
        player_inv_top = hotbar_y - INV_ROWS * SLOT_OUTER - 28
        # Same margin pattern as station_craft_rects (2 slot-rows tall here
        # instead of 3) — leaves clear headroom above the Inventory panel
        # instead of the two panels overlapping.
        y0 = player_inv_top - 2 * SLOT_OUTER - 44
        cx = screen_w // 2
        input_rect  = pygame.Rect(cx - SLOT_OUTER - 40, y0, SLOT_SIZE, SLOT_SIZE)
        fuel_rect   = pygame.Rect(cx - SLOT_OUTER - 40, y0 + SLOT_OUTER, SLOT_SIZE, SLOT_SIZE)
        output_rect = pygame.Rect(cx + 40, y0 + SLOT_OUTER // 2, SLOT_SIZE, SLOT_SIZE)
        if cauldron:
            input_rect.x  -= 30
            fuel_rect.x   -= 30
            bottles_rect = pygame.Rect(input_rect.x + SLOT_OUTER + 22, y0, SLOT_SIZE, SLOT_SIZE)
            output_rect.x += 40
            return {"input": input_rect, "bottles": bottles_rect,
                    "fuel": fuel_rect, "output": output_rect}
        return {"input": input_rect, "fuel": fuel_rect, "output": output_rect}

    # ── Hotbar ───────────────────────────────────────────────────────────────

    def draw_hotbar(self, screen, screen_w, screen_h, hotbar, selected_slot,
                    equipped=None, hotbar_durability=None, item_stat_lines=None,
                    offhand_durability=None):
        """
        offhand_durability, if given, is (seconds_remaining, max_seconds)
        for a held-off-hand torch's burn-down (see
        game_panel._tick_torch_durability) — reuses _draw_item's
        generic (remaining, max) durability-bar parameter with TIME
        units standing in for USE-count units, since the bar itself
        only ever cares about the ratio between the two, not what
        they're actually counting.
        hotbar_durability, if given, is {slot_index: (remaining, max_uses)}
        — only slots with an entry get a durability bar drawn (see
        _draw_item's own "unused items do not display a durability
        bar" rule); a slot simply absent from this dict draws no bar
        at all, same as durability=None.

        item_stat_lines, if given, is a callable:
        (item_name, slot_idx) -> list[str] | None — called once for
        whichever hotbar slot is currently hovered, to build a
        Minecraft-style multi-line tooltip (name, then attack
        damage/speed, then durability) instead of the single-line
        item-name tooltip this method draws by default. Returning None
        from it (or passing None here at all) falls back to the plain
        name-only tooltip, so this stays fully backward compatible
        with any caller that doesn't care about stat lines at all.

        slot_idx is the ABSOLUTE index into the player's slot list
        (hotbar 0-8, then the main grid continuing from HOTBAR_SLOTS)
        — the same indexing game_panel's own durability tracking is
        keyed by. Passing it matters because durability lives per
        SLOT, not per item name: without it the callee can only
        search for the first slot holding that name and report ITS
        wear, so hovering a pristine tool while a worn one of the
        same kind sits in another slot would show the worn one's
        numbers.
        """
        mx, my = pygame.mouse.get_pos()
        rects   = self.hotbar_rects(screen_w, screen_h)
        tooltip = None

        for i, rect in enumerate(rects):
            selected = (i == selected_slot)
            hover    = rect.collidepoint(mx, my)
            _draw_slot(screen, rect, selected=selected, hover=hover)

            num = self.font_small.render(str(i + 1), True, (120, 120, 120))
            screen.blit(num, (rect.x + 3, rect.y + 3))

            item = hotbar[i] if i < len(hotbar) else None
            if item:
                name, count = item
                durability = hotbar_durability.get(i) if hotbar_durability else None
                self._draw_item(screen, rect, name, count, durability=durability)
                if hover:
                    stat_lines = item_stat_lines(name, i) if item_stat_lines else None
                    tooltip = stat_lines if stat_lines else ITEM_NAMES.get(name, name.title())

        # Off-hand indicator, just left of the hotbar (see
        # offhand_indicator_rect's docstring for why it lives here
        # rather than only in the full inventory screen). No number
        # badge like 1-9 get — it isn't a selectable/switchable slot,
        # so a number would incorrectly imply it's part of that same
        # 1-9 selection group.
        if equipped is not None:
            oh_rect = self.offhand_indicator_rect(screen_w, screen_h)
            oh_hover = oh_rect.collidepoint(mx, my)
            _draw_slot(screen, oh_rect, hover=oh_hover)
            oh_item = equipped.get("offhand")
            if oh_item:
                self._draw_item(screen, oh_rect, oh_item, 1, durability=offhand_durability)
                if oh_hover:
                    base_name = ITEM_NAMES.get(oh_item, oh_item.title())
                    # offhand_durability already drives the bar drawn
                    # just above — reusing it here means the tooltip
                    # text can never disagree with what the bar shows.
                    if offhand_durability:
                        secs, _max_secs = offhand_durability
                        tooltip = [base_name, f"Burns out in: {int(secs)}s"]
                    else:
                        tooltip = base_name
            elif oh_hover:
                tooltip = "Off-hand (empty)"

        if tooltip:
            self._draw_tooltip(screen, tooltip,
                               pygame.mouse.get_pos()[0],
                               rects[0].top - 6)

    # ── Full inventory ────────────────────────────────────────────────────────

    def draw_inventory(self, screen, screen_w, screen_h,
                       hotbar, inv_grid, selected_slot, dragging=None,
                       equipped=None, craft_grid=None, craft_result=None,
                       hotbar_durability=None, inv_durability=None,
                       item_stat_lines=None, equip_durability=None):
        """
        hotbar_durability/inv_durability: {slot_index: (remaining, max_uses)}
        for the hotbar row and main grid respectively — same shape and
        same "unused items don't display a bar" rule as draw_hotbar's
        own hotbar_durability parameter (see there for the full
        explanation); kept as two separate dicts rather than one
        combined lookup since the hotbar and main grid are indexed
        independently (slot 0 in each means something different).
        item_stat_lines: same callable as draw_hotbar's own parameter
        — used for BOTH the main grid and the hotbar row drawn here,
        since real Minecraft shows the exact same stat tooltip in
        either place.
        equip_durability: {slot_name: (remaining, max)} for the "Gear"
        column's five equip slots — keyed by name ("helmet"/
        "chestplate"/"leggings"/"boots"/"offhand"), unlike the index-
        keyed dicts above, since equip slots have names, not numbers.
        Same "absent = no bar" rule; units differ by slot (whole uses
        for armor, seconds for offhand, exactly like draw_hotbar's own
        offhand_durability) but _draw_item's bar only ever cares about
        the ratio, so one shape serves both.
        """
        # Dark overlay
        ov = pygame.Surface((screen_w, screen_h), pygame.SRCALPHA)
        ov.fill((0, 0, 0, 160))
        screen.blit(ov, (0, 0))

        mx, my  = pygame.mouse.get_pos()
        inv_r   = self.inv_rects(screen_w, screen_h)
        hb_r    = self.hotbar_rects(screen_w, screen_h)
        tooltip = None

        # ── Main grid panel ──
        total_w = INV_COLS * SLOT_OUTER - SLOT_PAD
        total_h = INV_ROWS * SLOT_OUTER - SLOT_PAD
        px = inv_r[0].x - 8
        py = inv_r[0].y - 28
        panel = pygame.Rect(px, py, total_w + 16, total_h + 36)
        pygame.draw.rect(screen, (30, 30, 30), panel, border_radius=6)
        pygame.draw.rect(screen, (80, 80, 80), panel, 1, border_radius=6)

        title = self.font.render("Inventory  (E to close)", True, (200, 200, 200))
        screen.blit(title, (screen_w // 2 - title.get_width() // 2, py + 6))

        for i, rect in enumerate(inv_r):
            hover = rect.collidepoint(mx, my) and dragging is None
            _draw_slot(screen, rect, hover=hover)
            item = inv_grid[i] if i < len(inv_grid) else None
            if item:
                name, count = item
                durability = inv_durability.get(i) if inv_durability else None
                self._draw_item(screen, rect, name, count, durability=durability)
                if hover:
                    # inv_durability is GRID-indexed (see this method's
                    # own docstring) but item_stat_lines wants the
                    # ABSOLUTE slot index, hence the offset here and
                    # not on the line above.
                    stat_lines = (item_stat_lines(name, HOTBAR_SLOTS + i)
                                  if item_stat_lines else None)
                    tooltip = stat_lines if stat_lines else ITEM_NAMES.get(name, name.title())

        # ── Armor equip slots (left of the grid panel) ──
        if equipped is not None:
            eq_r = self.equip_rects(screen_w, screen_h)
            for i, slot_name in enumerate(EQUIP_SLOTS):
                rect  = eq_r[i]
                hover = rect.collidepoint(mx, my) and dragging is None
                _draw_slot(screen, rect, hover=hover)
                item = equipped.get(slot_name)
                if item:
                    durability = equip_durability.get(slot_name) if equip_durability else None
                    self._draw_item(screen, rect, item, 1, durability=durability)
                    if hover:
                        base_name = ITEM_NAMES.get(item, item.title())
                        if durability:
                            remaining, _max_val = durability
                            # offhand's "durability" is seconds of burn
                            # time, not a discrete use count — the only
                            # equip slot where that's true (see
                            # draw_hotbar's own offhand_durability
                            # handling, phrased identically on purpose).
                            if slot_name == "offhand":
                                tooltip = [base_name, f"Burns out in: {int(remaining)}s"]
                            else:
                                tooltip = [base_name, f"Durability: {remaining} / {_max_val}"]
                        else:
                            tooltip = base_name
                else:
                    lbl = self.font_small.render(_EQUIP_SLOT_LABEL[slot_name], True, (110, 110, 110))
                    screen.blit(lbl, (rect.centerx - lbl.get_width() // 2,
                                      rect.centery - lbl.get_height() // 2))
            eq_title = self.font_small.render("Gear", True, (170, 170, 170))
            screen.blit(eq_title, (eq_r[0].x, eq_r[0].y - 18))
            from dungeonscraft.gameplay.crafting import total_armor_points
            points, toughness = total_armor_points(equipped)
            def_text = f"Defense: {points}" + (f" (+{toughness} toughness)" if toughness else "")
            def_lbl = self.font_small.render(def_text, True, (170, 200, 170))
            screen.blit(def_lbl, (eq_r[0].x, eq_r[-1].bottom + 6))

        # ── 2x2 basic crafting grid + output (right of the grid panel) ──
        if craft_grid is not None:
            cg_r  = self.craft_basic_rects(screen_w, screen_h)
            out_r = self.craft_basic_output_rect(screen_w, screen_h)
            for i, rect in enumerate(cg_r):
                hover = rect.collidepoint(mx, my) and dragging is None
                _draw_slot(screen, rect, hover=hover)
                item = craft_grid[i] if i < len(craft_grid) else None
                if item:
                    name, count = item
                    self._draw_item(screen, rect, name, count)
                    if hover:
                        tooltip = ITEM_NAMES.get(name, name.title())
            grid_span = pygame.Rect(cg_r[0].x, cg_r[0].y,
                                    CRAFT_BASIC_SIZE * SLOT_OUTER - SLOT_PAD,
                                    CRAFT_BASIC_SIZE * SLOT_OUTER - SLOT_PAD)
            out_hover = out_r.collidepoint(mx, my) and dragging is None
            _draw_slot(screen, out_r, hover=out_hover)
            _draw_craft_arrow(screen, grid_span, out_r)
            if craft_result:
                name, count = craft_result
                self._draw_item(screen, out_r, name, count)
                if out_hover:
                    tooltip = ITEM_NAMES.get(name, name.title())
            cg_title = self.font_small.render("Craft", True, (170, 170, 170))
            screen.blit(cg_title, (cg_r[0].x, cg_r[0].y - 18))

        # ── Hotbar panel ──
        hb_total_w = HOTBAR_SLOTS * SLOT_OUTER - SLOT_PAD
        hx = hb_r[0].x - 8
        hy = hb_r[0].y - 8
        hb_panel = pygame.Rect(hx, hy, hb_total_w + 16, SLOT_SIZE + 16)
        pygame.draw.rect(screen, (30, 30, 30), hb_panel, border_radius=6)
        pygame.draw.rect(screen, (80, 80, 80), hb_panel, 1, border_radius=6)

        for i, rect in enumerate(hb_r):
            selected = (i == selected_slot)
            hover    = rect.collidepoint(mx, my) and dragging is None
            _draw_slot(screen, rect, selected=selected, hover=hover)
            num = self.font_small.render(str(i + 1), True, (120, 120, 120))
            screen.blit(num, (rect.x + 3, rect.y + 3))
            item = hotbar[i] if i < len(hotbar) else None
            if item:
                name, count = item
                durability = hotbar_durability.get(i) if hotbar_durability else None
                self._draw_item(screen, rect, name, count, durability=durability)
                if hover:
                    stat_lines = item_stat_lines(name, i) if item_stat_lines else None
                    tooltip = stat_lines if stat_lines else ITEM_NAMES.get(name, name.title())

        # ── Dragged item follows cursor ──
        if dragging:
            name, count = dragging
            dr = pygame.Rect(mx + DRAG_ICON_OFFSET, my + DRAG_ICON_OFFSET,
                             SLOT_SIZE, SLOT_SIZE)
            self._draw_item(screen, dr, name, count)

        if tooltip:
            self._draw_tooltip(screen, tooltip, mx, my - 28)

    def inventory_panel_bounds(self, screen_w, screen_h) -> pygame.Rect:
        """
        Bounding box of every visible panel on the plain inventory screen
        (main grid panel, hotbar panel, equip column, basic craft grid) —
        used by game_panel.py to tell "clicked on empty space between
        slots, inside the inventory UI" apart from "clicked genuinely
        outside the inventory window, in the game world." Only the
        latter should drop the held item; the former should just do
        nothing, same as real Minecraft.
        """
        inv_r = self.inv_rects(screen_w, screen_h)
        hb_r  = self.hotbar_rects(screen_w, screen_h)

        total_w = INV_COLS * SLOT_OUTER - SLOT_PAD
        total_h = INV_ROWS * SLOT_OUTER - SLOT_PAD
        px = inv_r[0].x - 8
        py = inv_r[0].y - 28
        panel = pygame.Rect(px, py, total_w + 16, total_h + 36)

        hb_total_w = HOTBAR_SLOTS * SLOT_OUTER - SLOT_PAD
        hx = hb_r[0].x - 8
        hy = hb_r[0].y - 8
        hb_panel = pygame.Rect(hx, hy, hb_total_w + 16, SLOT_SIZE + 16)

        rects = [panel, hb_panel]

        eq_r = self.equip_rects(screen_w, screen_h)
        eq_panel = pygame.Rect(eq_r[0].x - 6, eq_r[0].y - 24,
                               SLOT_SIZE + 12,
                               len(EQUIP_SLOTS) * SLOT_OUTER - SLOT_PAD + 48)
        rects.append(eq_panel)

        cg_r  = self.craft_basic_rects(screen_w, screen_h)
        out_r = self.craft_basic_output_rect(screen_w, screen_h)
        cg_panel = pygame.Rect(cg_r[0].x - 6, cg_r[0].y - 24,
                               (out_r.right - cg_r[0].x) + 12,
                               CRAFT_BASIC_SIZE * SLOT_OUTER - SLOT_PAD + 30)
        rects.append(cg_panel)

        return rects[0].unionall(rects[1:])

    def chest_panel_bounds(self, screen_w, screen_h) -> pygame.Rect:
        """Bounding box of every visible panel on the chest screen (chest
        panel, player inventory panel, hotbar panel). Same purpose as
        inventory_panel_bounds() — see that docstring."""
        chest_r = self.chest_inv_rects(screen_w, screen_h)
        inv_r   = self.inv_rects(screen_w, screen_h)
        hb_r    = self.hotbar_rects(screen_w, screen_h)

        chest_w = self.chest_cols * SLOT_OUTER - SLOT_PAD
        cx0 = chest_r[0].x - 8
        cy0 = chest_r[0].y - 28
        chest_panel = pygame.Rect(cx0, cy0, chest_w + 16,
                                  self.chest_rows * SLOT_OUTER + 36)

        total_w = INV_COLS * SLOT_OUTER - SLOT_PAD
        total_inv_h = INV_ROWS * SLOT_OUTER - SLOT_PAD
        px = inv_r[0].x - 8
        py = inv_r[0].y - 28
        inv_panel = pygame.Rect(px, py, total_w + 16, total_inv_h + 36)

        hb_total_w = HOTBAR_SLOTS * SLOT_OUTER - SLOT_PAD
        hx = hb_r[0].x - 8
        hy = hb_r[0].y - 8
        hb_panel = pygame.Rect(hx, hy, hb_total_w + 16, SLOT_SIZE + 16)

        return chest_panel.unionall([inv_panel, hb_panel])

    def station_panel_bounds(self, screen_w, screen_h, size) -> pygame.Rect:
        """Bounding box of every visible panel on the crafting-table/anvil
        screen (craft panel, player inventory panel, hotbar panel). Same
        purpose as inventory_panel_bounds() — see that docstring."""
        grid_r = self.station_craft_rects(screen_w, screen_h, size)
        out_r  = self.station_output_rect(screen_w, screen_h, size)
        inv_r  = self.inv_rects(screen_w, screen_h)
        hb_r   = self.hotbar_rects(screen_w, screen_h)

        total_h = size * SLOT_OUTER - SLOT_PAD
        cx0 = grid_r[0].x - 8
        cy0 = grid_r[0].y - 28
        panel_w = (out_r.right + 16) - cx0
        craft_panel = pygame.Rect(cx0, cy0, panel_w, total_h + 36)

        total_w     = INV_COLS * SLOT_OUTER - SLOT_PAD
        total_inv_h = INV_ROWS * SLOT_OUTER - SLOT_PAD
        px = inv_r[0].x - 8
        py = inv_r[0].y - 28
        inv_panel = pygame.Rect(px, py, total_w + 16, total_inv_h + 36)

        hb_total_w = HOTBAR_SLOTS * SLOT_OUTER - SLOT_PAD
        hx = hb_r[0].x - 8
        hy = hb_r[0].y - 8
        hb_panel = pygame.Rect(hx, hy, hb_total_w + 16, SLOT_SIZE + 16)

        return craft_panel.unionall([inv_panel, hb_panel])

    def furnace_panel_bounds(self, screen_w, screen_h, cauldron=False) -> pygame.Rect:
        """Bounding box of every visible panel on the furnace screen
        (furnace panel, player inventory panel, hotbar panel). Same
        purpose as inventory_panel_bounds() — see that docstring."""
        f_r   = self.furnace_rects(screen_w, screen_h, cauldron=cauldron)
        inv_r = self.inv_rects(screen_w, screen_h)
        hb_r  = self.hotbar_rects(screen_w, screen_h)

        panel = pygame.Rect(f_r["input"].x - 60, f_r["input"].y - 28,
                            (f_r["output"].right + 60) - (f_r["input"].x - 60),
                            SLOT_OUTER * 2 + 36)

        total_w     = INV_COLS * SLOT_OUTER - SLOT_PAD
        total_inv_h = INV_ROWS * SLOT_OUTER - SLOT_PAD
        px = inv_r[0].x - 8
        py = inv_r[0].y - 28
        inv_panel = pygame.Rect(px, py, total_w + 16, total_inv_h + 36)

        hb_total_w = HOTBAR_SLOTS * SLOT_OUTER - SLOT_PAD
        hx = hb_r[0].x - 8
        hy = hb_r[0].y - 8
        hb_panel = pygame.Rect(hx, hy, hb_total_w + 16, SLOT_SIZE + 16)

        return panel.unionall([inv_panel, hb_panel])

    # ── Chest + Player inventory (split-screen) ───────────────────────────────

    def _player_slot_tooltip(self, name, abs_idx, durability, item_stat_lines):
        """Tooltip for one of the PLAYER's own slots on a station/chest screen: the same stat lines
        (damage/speed/durability) the plain inventory shows, else a bare 'Durability: X / Y' for
        gear with no stat tooltip (armor), else just the name. abs_idx is the ABSOLUTE slot index
        (hotbar 0..8, grid HOTBAR_SLOTS + i), which is what item_stat_lines wants."""
        stat_lines = item_stat_lines(name, abs_idx) if item_stat_lines else None
        if stat_lines:
            return stat_lines
        if durability:
            return [ITEM_NAMES.get(name, name.title()), f"Durability: {durability[0]} / {durability[1]}"]
        return ITEM_NAMES.get(name, name.title())

    def draw_chest_inventory(self, screen, screen_w, screen_h,
                             chest_slots, hotbar, inv_grid,
                             selected_slot, dragging=None,
                             drag_src_area=None,
                             hotbar_durability=None, inv_durability=None,
                             item_stat_lines=None,
                             chest_durability=None, chest_stat_lines=None):
        """
        Two-panel chest UI:
          TOP    — chest slots  (3×9, can take/put items)
          BOTTOM — player hotbar + inventory

        drag_src_area: "chest" | "player" | None  (which panel the drag started in)
        """
        # Full dark overlay
        ov = pygame.Surface((screen_w, screen_h), pygame.SRCALPHA)
        ov.fill((0, 0, 0, 180))
        screen.blit(ov, (0, 0))

        mx, my  = pygame.mouse.get_pos()
        tooltip = None

        chest_r = self.chest_inv_rects(screen_w, screen_h)
        inv_r   = self.inv_rects(screen_w, screen_h)
        hb_r    = self.hotbar_rects(screen_w, screen_h)

        total_w = self.chest_cols * SLOT_OUTER - SLOT_PAD

        # ── Chest panel ──
        cx0 = chest_r[0].x - 8
        cy0 = chest_r[0].y - 28
        chest_panel = pygame.Rect(cx0, cy0,
                                  total_w + 16,
                                  self.chest_rows * SLOT_OUTER + 36)
        pygame.draw.rect(screen, (50, 35, 20), chest_panel, border_radius=6)
        pygame.draw.rect(screen, (160, 110, 50), chest_panel, 2, border_radius=6)

        chest_title = self.font.render(self.chest_title, True, (220, 180, 100))
        screen.blit(chest_title,
                    (screen_w // 2 - chest_title.get_width() // 2, cy0 + 6))

        for i, rect in enumerate(chest_r):
            hover = rect.collidepoint(mx, my) and dragging is None
            _draw_slot(screen, rect, hover=hover)
            item = chest_slots[i] if i < len(chest_slots) else None
            if item:
                # a chest slot is (name, count) or (name, count, wear) -- see game_panel's
                # "Wear inside a chest"; worn items keep their durability bar and tooltip here
                name, count = item[0], item[1]
                wear = item[2] if len(item) > 2 else None
                durability = chest_durability.get(i) if chest_durability else None
                self._draw_item(screen, rect, name, count, durability=durability)
                if hover:
                    lines = chest_stat_lines(name, wear) if chest_stat_lines else None
                    if lines:
                        tooltip = lines
                    elif durability:
                        tooltip = [ITEM_NAMES.get(name, name.title()),
                                   f"Durability: {int(durability[0])} / {int(durability[1])}"]
                    else:
                        tooltip = ITEM_NAMES.get(name, name.title())

        # ── Player inventory panel ──
        inv_w = INV_COLS * SLOT_OUTER - SLOT_PAD
        total_inv_h = INV_ROWS * SLOT_OUTER - SLOT_PAD
        px = inv_r[0].x - 8
        py = inv_r[0].y - 28
        inv_panel = pygame.Rect(px, py, inv_w + 16, total_inv_h + 36)
        pygame.draw.rect(screen, (30, 30, 30), inv_panel, border_radius=6)
        pygame.draw.rect(screen, (80, 80, 80), inv_panel, 1, border_radius=6)

        inv_title = self.font.render("Inventory", True, (200, 200, 200))
        screen.blit(inv_title,
                    (screen_w // 2 - inv_title.get_width() // 2, py + 6))

        for i, rect in enumerate(inv_r):
            hover = rect.collidepoint(mx, my) and dragging is None
            _draw_slot(screen, rect, hover=hover)
            item = inv_grid[i] if i < len(inv_grid) else None
            if item:
                name, count = item
                durability = inv_durability.get(i) if inv_durability else None
                self._draw_item(screen, rect, name, count, durability=durability)
                if hover:
                    tooltip = self._player_slot_tooltip(name, HOTBAR_SLOTS + i, durability, item_stat_lines)

        # ── Hotbar panel ──
        hb_total_w = HOTBAR_SLOTS * SLOT_OUTER - SLOT_PAD
        hx = hb_r[0].x - 8
        hy = hb_r[0].y - 8
        hb_panel = pygame.Rect(hx, hy, hb_total_w + 16, SLOT_SIZE + 16)
        pygame.draw.rect(screen, (30, 30, 30), hb_panel, border_radius=6)
        pygame.draw.rect(screen, (80, 80, 80), hb_panel, 1, border_radius=6)

        for i, rect in enumerate(hb_r):
            selected = (i == selected_slot)
            hover    = rect.collidepoint(mx, my) and dragging is None
            _draw_slot(screen, rect, selected=selected, hover=hover)
            num = self.font_small.render(str(i + 1), True, (120, 120, 120))
            screen.blit(num, (rect.x + 3, rect.y + 3))
            item = hotbar[i] if i < len(hotbar) else None
            if item:
                name, count = item
                durability = hotbar_durability.get(i) if hotbar_durability else None
                self._draw_item(screen, rect, name, count, durability=durability)
                if hover:
                    tooltip = self._player_slot_tooltip(name, i, durability, item_stat_lines)

        # ── Dragged item follows cursor ──
        if dragging:
            name, count = dragging
            dr = pygame.Rect(mx + DRAG_ICON_OFFSET, my + DRAG_ICON_OFFSET,
                             SLOT_SIZE, SLOT_SIZE)
            self._draw_item(screen, dr, name, count)

        if tooltip:
            self._draw_tooltip(screen, tooltip, mx, my - 28)

    # ── Crafting station (Crafting Table / Anvil) + player inventory ──────────

    def draw_crafting_station(self, screen, screen_w, screen_h,
                              title, size, craft_grid, craft_result,
                              hotbar, inv_grid, selected_slot,
                              dragging=None, drag_src_area=None,
                              accent=(160, 110, 50),
                              hotbar_durability=None, inv_durability=None,
                              item_stat_lines=None, grid_durability=None,
                              result_durability=None, result_tooltip=None,
                              hint=None):
        """
        Two-panel station UI (Crafting Table or Anvil):
          TOP    — NxN crafting grid + arrow + output slot
          BOTTOM — player hotbar + inventory
        `accent` tints the top panel border (brown for table, steel-blue
        for anvil) so the two stations feel visually distinct.

        The remaining keyword arguments exist for the anvil's REPAIR feature
        (the crafting table leaves them all None, so it draws exactly as
        before) -- worn gear has to be readable at a glance while you pick
        what to fix:
          hotbar_durability / inv_durability  {slot: (remaining, max)} for the
                                              player's slots, same shapes as
                                              draw_inventory's own parameters
          item_stat_lines                     callable(name, absolute_slot) ->
                                              tooltip lines, as in draw_inventory
          grid_durability                     {cell: (remaining, max)} for the
                                              item(s) sitting in the station grid
          result_durability                   (remaining, max) of the item in the
                                              output slot when it is a repair
          result_tooltip                      tooltip lines for the output slot
          hint                                a short line of help text drawn
                                              just above the panel
        """
        ov = pygame.Surface((screen_w, screen_h), pygame.SRCALPHA)
        ov.fill((0, 0, 0, 180))
        screen.blit(ov, (0, 0))

        mx, my  = pygame.mouse.get_pos()
        tooltip = None

        grid_r = self.station_craft_rects(screen_w, screen_h, size)
        out_r  = self.station_output_rect(screen_w, screen_h, size)
        inv_r  = self.inv_rects(screen_w, screen_h)
        hb_r   = self.hotbar_rects(screen_w, screen_h)

        # ── Crafting panel ──
        total_h = size * SLOT_OUTER - SLOT_PAD
        cx0 = grid_r[0].x - 8
        cy0 = grid_r[0].y - 28
        panel_w = (out_r.right + 16) - cx0
        craft_panel = pygame.Rect(cx0, cy0, panel_w, total_h + 36)
        pygame.draw.rect(screen, (40, 34, 28), craft_panel, border_radius=6)
        pygame.draw.rect(screen, accent, craft_panel, 2, border_radius=6)

        ctitle = self.font.render(f"{title}  (E to close)", True, (230, 210, 180))
        screen.blit(ctitle, (screen_w // 2 - ctitle.get_width() // 2, cy0 + 6))

        if hint:
            hint_surf = self.font_small.render(hint, True, (150, 165, 185))
            screen.blit(hint_surf, (screen_w // 2 - hint_surf.get_width() // 2,
                                    cy0 - hint_surf.get_height() - 6))

        ghost = getattr(self, "station_ghost", None)
        for i, rect in enumerate(grid_r):
            hover = rect.collidepoint(mx, my) and dragging is None
            _draw_slot(screen, rect, hover=hover)
            item = craft_grid[i] if i < len(craft_grid) else None
            # Ghost preview: faded ingredient in each still-empty cell of the
            # recipe the player picked in the book (Minecraft behaviour).
            if not item and ghost and i < len(ghost) and ghost[i]:
                # A tuple = several items are accepted in this cell (e.g. any flower):
                # cycle through them once a second and list them all in the tooltip.
                opts = ghost[i] if isinstance(ghost[i], (tuple, list)) else (ghost[i],)
                shown = opts[(pygame.time.get_ticks() // 1000) % len(opts)]
                gimg = self._get_item_image(shown)
                if gimg is not None:
                    faded = gimg.copy()
                    faded.set_alpha(95)
                    screen.blit(faded, faded.get_rect(center=rect.center))
                    if hover:
                        if len(opts) > 1:
                            tooltip = (["Any ONE of these:"]
                                       + [ITEM_NAMES.get(o, o.title()) for o in opts])
                        else:
                            tooltip = [ITEM_NAMES.get(shown, shown.title()),
                                       "Needed for this recipe"]
            if item:
                name, count = item
                durability = grid_durability.get(i) if grid_durability else None
                self._draw_item(screen, rect, name, count, durability=durability)
                if hover:
                    base_name = ITEM_NAMES.get(name, name.title())
                    if durability:
                        tooltip = [base_name, f"Durability: {durability[0]} / {durability[1]}"]
                    else:
                        tooltip = base_name

        grid_span = pygame.Rect(grid_r[0].x, grid_r[0].y,
                                size * SLOT_OUTER - SLOT_PAD, total_h)

        out_hover = out_r.collidepoint(mx, my) and dragging is None
        _draw_slot(screen, out_r, hover=out_hover)
        _draw_craft_arrow(screen, grid_span, out_r, color=accent)
        if craft_result:
            name, count = craft_result
            self._draw_item(screen, out_r, name, count, durability=result_durability)
            if out_hover:
                tooltip = result_tooltip or ITEM_NAMES.get(name, name.title())

        # ── Player inventory panel ──
        total_w     = INV_COLS * SLOT_OUTER - SLOT_PAD
        total_inv_h = INV_ROWS * SLOT_OUTER - SLOT_PAD
        px = inv_r[0].x - 8
        py = inv_r[0].y - 28
        inv_panel = pygame.Rect(px, py, total_w + 16, total_inv_h + 36)
        pygame.draw.rect(screen, (30, 30, 30), inv_panel, border_radius=6)
        pygame.draw.rect(screen, (80, 80, 80), inv_panel, 1, border_radius=6)

        inv_title = self.font.render("Inventory", True, (200, 200, 200))
        screen.blit(inv_title, (screen_w // 2 - inv_title.get_width() // 2, py + 6))

        for i, rect in enumerate(inv_r):
            hover = rect.collidepoint(mx, my) and dragging is None
            _draw_slot(screen, rect, hover=hover)
            item = inv_grid[i] if i < len(inv_grid) else None
            if item:
                name, count = item
                durability = inv_durability.get(i) if inv_durability else None
                self._draw_item(screen, rect, name, count, durability=durability)
                if hover:
                    # inv_durability is GRID-indexed but item_stat_lines
                    # wants the ABSOLUTE slot index (same split as
                    # draw_inventory).
                    stat_lines = (item_stat_lines(name, HOTBAR_SLOTS + i)
                                  if item_stat_lines else None)
                    if stat_lines:
                        tooltip = stat_lines
                    elif durability:
                        # armor has no stat tooltip of its own; show its wear here
                        tooltip = [ITEM_NAMES.get(name, name.title()),
                                   f"Durability: {durability[0]} / {durability[1]}"]
                    else:
                        tooltip = ITEM_NAMES.get(name, name.title())

        # ── Hotbar panel ──
        hb_total_w = HOTBAR_SLOTS * SLOT_OUTER - SLOT_PAD
        hx = hb_r[0].x - 8
        hy = hb_r[0].y - 8
        hb_panel = pygame.Rect(hx, hy, hb_total_w + 16, SLOT_SIZE + 16)
        pygame.draw.rect(screen, (30, 30, 30), hb_panel, border_radius=6)
        pygame.draw.rect(screen, (80, 80, 80), hb_panel, 1, border_radius=6)

        for i, rect in enumerate(hb_r):
            selected = (i == selected_slot)
            hover    = rect.collidepoint(mx, my) and dragging is None
            _draw_slot(screen, rect, selected=selected, hover=hover)
            num = self.font_small.render(str(i + 1), True, (120, 120, 120))
            screen.blit(num, (rect.x + 3, rect.y + 3))
            item = hotbar[i] if i < len(hotbar) else None
            if item:
                name, count = item
                durability = hotbar_durability.get(i) if hotbar_durability else None
                self._draw_item(screen, rect, name, count, durability=durability)
                if hover:
                    stat_lines = item_stat_lines(name, i) if item_stat_lines else None
                    if stat_lines:
                        tooltip = stat_lines
                    elif durability:
                        tooltip = [ITEM_NAMES.get(name, name.title()),
                                   f"Durability: {durability[0]} / {durability[1]}"]
                    else:
                        tooltip = ITEM_NAMES.get(name, name.title())

        if dragging:
            name, count = dragging
            dr = pygame.Rect(mx + DRAG_ICON_OFFSET, my + DRAG_ICON_OFFSET, SLOT_SIZE, SLOT_SIZE)
            self._draw_item(screen, dr, name, count)

        if tooltip:
            self._draw_tooltip(screen, tooltip, mx, my - 28)

    # ── Furnace + player inventory ─────────────────────────────────────────────

    def draw_furnace(self, screen, screen_w, screen_h,
                     furnace_state, smelt_fraction, fuel_fraction,
                     hotbar, inv_grid, selected_slot,
                     dragging=None, drag_src_area=None,
                     hotbar_durability=None, inv_durability=None, item_stat_lines=None):
        """Furnace UI: input slot (top), fuel slot (bottom, with a flame
        fill indicator), output slot (right, filled once smelting is
        done), plus the player inventory below."""
        ov = pygame.Surface((screen_w, screen_h), pygame.SRCALPHA)
        ov.fill((0, 0, 0, 180))
        screen.blit(ov, (0, 0))

        mx, my  = pygame.mouse.get_pos()
        tooltip = None

        is_c  = furnace_state.get("kind") == "cauldron"
        f_r   = self.furnace_rects(screen_w, screen_h, cauldron=is_c)
        inv_r = self.inv_rects(screen_w, screen_h)
        hb_r  = self.hotbar_rects(screen_w, screen_h)

        panel = pygame.Rect(f_r["input"].x - 60, f_r["input"].y - 28,
                            (f_r["output"].right + 60) - (f_r["input"].x - 60),
                            SLOT_OUTER * 2 + 36)
        if is_c:
            pygame.draw.rect(screen, (28, 40, 38), panel, border_radius=6)
            pygame.draw.rect(screen, (90, 190, 170), panel, 2, border_radius=6)
            title = self.font.render("Cauldron  (E to close)", True, (160, 230, 210))
        else:
            pygame.draw.rect(screen, (45, 30, 25), panel, border_radius=6)
            pygame.draw.rect(screen, (200, 120, 60), panel, 2, border_radius=6)
            title = self.font.render("Furnace  (E to close)", True, (230, 180, 140))
        screen.blit(title, (screen_w // 2 - title.get_width() // 2, panel.y + 6))

        slot_keys = ("input", "bottles", "fuel", "output") if is_c else ("input", "fuel", "output")
        captions = {"input": "Item", "bottles": "Water", "fuel": "Fuel", "output": "Potions"}
        for key in slot_keys:
            rect  = f_r[key]
            hover = rect.collidepoint(mx, my) and dragging is None
            _draw_slot(screen, rect, hover=hover)
            if is_c:
                cap = self.font_small.render(captions[key], True, (120, 160, 150))
                if key in ("input", "fuel"):      # left of the slot
                    screen.blit(cap, (rect.x - cap.get_width() - 6, rect.centery - cap.get_height() // 2))
                else:                              # below the slot
                    screen.blit(cap, (rect.centerx - cap.get_width() // 2, rect.bottom + 1))
            item = furnace_state.get(key)
            if item:
                name, count = item
                self._draw_item(screen, rect, name, count)
                if hover:
                    tooltip = ITEM_NAMES.get(name, name.title())

        # Flame fill indicator over the fuel slot (bottom-up)
        if fuel_fraction > 0:
            fh = int((SLOT_SIZE - 4) * fuel_fraction)
            flame_rect = pygame.Rect(f_r["fuel"].x + 2, f_r["fuel"].bottom - 2 - fh,
                                     SLOT_SIZE - 4, fh)
            flame_surf = pygame.Surface(flame_rect.size, pygame.SRCALPHA)
            flame_surf.fill((255, 140, 30, 120))
            screen.blit(flame_surf, flame_rect.topleft)

        # Progress arrow between input and output, filling left-to-right
        arrow_y = (f_r["input"].centery + f_r["output"].centery) // 2
        x1 = (f_r["bottles"].right if is_c else f_r["input"].right) + 4
        x2 = f_r["output"].left - 4
        pygame.draw.line(screen, (90, 90, 90), (x1, arrow_y), (x2, arrow_y), 3)
        if smelt_fraction > 0 and x2 > x1:
            filled_x = x1 + int((x2 - x1) * smelt_fraction)
            pygame.draw.line(screen, (255, 170, 60), (x1, arrow_y), (filled_x, arrow_y), 3)
        pygame.draw.polygon(screen, (90, 90, 90), [
            (x2, arrow_y - 6), (x2, arrow_y + 6), (x2 + 8, arrow_y),
        ])

        # ── Player inventory + hotbar ──
        total_w     = INV_COLS * SLOT_OUTER - SLOT_PAD
        total_inv_h = INV_ROWS * SLOT_OUTER - SLOT_PAD
        px = inv_r[0].x - 8
        py = inv_r[0].y - 28
        inv_panel = pygame.Rect(px, py, total_w + 16, total_inv_h + 36)
        pygame.draw.rect(screen, (30, 30, 30), inv_panel, border_radius=6)
        pygame.draw.rect(screen, (80, 80, 80), inv_panel, 1, border_radius=6)

        inv_title = self.font.render("Inventory", True, (200, 200, 200))
        screen.blit(inv_title, (screen_w // 2 - inv_title.get_width() // 2, py + 6))

        for i, rect in enumerate(inv_r):
            hover = rect.collidepoint(mx, my) and dragging is None
            _draw_slot(screen, rect, hover=hover)
            item = inv_grid[i] if i < len(inv_grid) else None
            if item:
                name, count = item
                durability = inv_durability.get(i) if inv_durability else None
                self._draw_item(screen, rect, name, count, durability=durability)
                if hover:
                    tooltip = self._player_slot_tooltip(name, HOTBAR_SLOTS + i, durability, item_stat_lines)

        hb_total_w = HOTBAR_SLOTS * SLOT_OUTER - SLOT_PAD
        hx = hb_r[0].x - 8
        hy = hb_r[0].y - 8
        hb_panel = pygame.Rect(hx, hy, hb_total_w + 16, SLOT_SIZE + 16)
        pygame.draw.rect(screen, (30, 30, 30), hb_panel, border_radius=6)
        pygame.draw.rect(screen, (80, 80, 80), hb_panel, 1, border_radius=6)

        for i, rect in enumerate(hb_r):
            selected = (i == selected_slot)
            hover    = rect.collidepoint(mx, my) and dragging is None
            _draw_slot(screen, rect, selected=selected, hover=hover)
            num = self.font_small.render(str(i + 1), True, (120, 120, 120))
            screen.blit(num, (rect.x + 3, rect.y + 3))
            item = hotbar[i] if i < len(hotbar) else None
            if item:
                name, count = item
                durability = hotbar_durability.get(i) if hotbar_durability else None
                self._draw_item(screen, rect, name, count, durability=durability)
                if hover:
                    tooltip = self._player_slot_tooltip(name, i, durability, item_stat_lines)

        if dragging:
            name, count = dragging
            dr = pygame.Rect(mx + DRAG_ICON_OFFSET, my + DRAG_ICON_OFFSET, SLOT_SIZE, SLOT_SIZE)
            self._draw_item(screen, dr, name, count)

        if tooltip:
            self._draw_tooltip(screen, tooltip, mx, my - 28)

    # ── Active potion effects (top-right) ───────────────────────────────────

    def draw_effects(self, screen, screen_w, effects):
        """Small icon + countdown per active potion effect, stacked top-right.
        `effects` is {effect_key: seconds_remaining}."""
        if not effects:
            return
        x = screen_w - 10
        # Start below the 3-line Seed / depth / coordinates stack plus a gap.
        y = 8 + 3 * self.hud_line_pitch() + 6
        for key, secs in sorted(effects.items()):
            item, label = EFFECT_DISPLAY.get(key, (None, key.title()))
            if item is None:
                continue
            m, sec = divmod(int(secs + 0.99), 60)
            txt = self.font_small.render(f"{label} {m}:{sec:02d}", True, (235, 235, 235))
            bg = pygame.Rect(0, 0, txt.get_width() + 34, 26)
            bg.topright = (x, y)
            panel = pygame.Surface(bg.size, pygame.SRCALPHA)
            panel.fill((0, 0, 0, 150))
            screen.blit(panel, bg.topleft)
            icon = self._get_item_image(item)
            if icon:
                screen.blit(pygame.transform.scale(icon, (22, 22)), (bg.x + 2, bg.y + 2))
            screen.blit(txt, (bg.x + 28, bg.centery - txt.get_height() // 2))
            y += 30

    # ── Held item RMB hint ────────────────────────────────────────────────────

    def draw_held_item_label(self, screen, screen_w, screen_h, item_name):
        hint = _ITEM_USE_HINT.get(item_name)
        if not hint:
            return
        surf = self.font_tip.render(hint, True, (255, 230, 100))
        x = screen_w // 2 - surf.get_width() // 2
        y = screen_h - SLOT_SIZE - 10 - 18
        screen.blit(surf, (x, y))

    # ── Tooltip ───────────────────────────────────────────────────────────────

    def _draw_tooltip(self, screen, text, x, bottom_y):
        """
        Draw a hover tooltip that GROWS UPWARD from `bottom_y` (the
        BOTTOM edge of the box, not the top) — this is what every
        existing call site actually wants regardless of line count:
        "position this tooltip just above the hovered slot", where
        "just above" has to mean the box's bottom sits near that point
        and everything else extends upward from there. An earlier
        version treated the passed-in y as the TOP of the box and grew
        downward, which was invisible with the original single-line
        tooltips (one line is short enough that the difference barely
        showed) but became a real, visible bug the moment a multi-line
        stat tooltip (item_stat_lines) was introduced: a 4-line tooltip
        growing DOWNWARD from "just above the hotbar" reaches well
        past the hotbar's own top edge and overlaps the slots
        underneath instead of sitting cleanly above them.

        `text` can be a plain string (single line) or a list of
        strings (multiple lines, stacked top to bottom) — see this
        method's own history for why both are supported from one
        function.
        """
        lines = [text] if isinstance(text, str) else text
        surfs = [self.font_tip.render(line, True, (255, 255, 220)) for line in lines]
        pad = 5
        line_gap = 2
        box_w = max(s.get_width() for s in surfs) + pad * 2
        box_h = sum(s.get_height() for s in surfs) + line_gap * (len(surfs) - 1) + pad * 2
        box_top = bottom_y - box_h
        bg = pygame.Rect(x - pad, box_top, box_w, box_h)
        pygame.draw.rect(screen, (40, 40, 40), bg, border_radius=4)
        pygame.draw.rect(screen, (120, 120, 80), bg, 1, border_radius=4)

        line_y = box_top + pad
        for surf in surfs:
            screen.blit(surf, (x, line_y))
            line_y += surf.get_height() + line_gap

    # ── Game over / pause ─────────────────────────────────────────────────────

    def draw_game_over(self, screen, screen_w, screen_h):
        ov = pygame.Surface((screen_w, screen_h), pygame.SRCALPHA)
        ov.fill((0, 0, 0, 180))
        screen.blit(ov, (0, 0))

        title = self.font_big.render("YOU DIED", True, (200, 30, 30))
        screen.blit(title, (screen_w // 2 - title.get_width() // 2,
                             screen_h // 2 - 80))

        btn_w, btn_h = 220, 50
        bx = screen_w // 2 - btn_w // 2
        by = screen_h // 2 + 10
        btn_rect = pygame.Rect(bx, by, btn_w, btn_h)

        mx, my  = pygame.mouse.get_pos()
        hovered = btn_rect.collidepoint(mx, my)
        pygame.draw.rect(screen, (60, 60, 60) if hovered else (30, 30, 30),
                         btn_rect, border_radius=8)
        pygame.draw.rect(screen, (220, 220, 220) if hovered else (120, 120, 120),
                         btn_rect, 2, border_radius=8)
        lbl = self.font.render("Respawn", True, (255, 255, 255))
        screen.blit(lbl, (bx + btn_w // 2 - lbl.get_width() // 2,
                           by + btn_h // 2 - lbl.get_height() // 2))
        return btn_rect

    def draw_paused(self, screen, screen_w, screen_h):
        p1 = self.font.render("PAUSED", True, (255, 255, 255))
        screen.blit(p1, (screen_w // 2 - p1.get_width() // 2,
                          screen_h // 2))

    # ── Master draw ───────────────────────────────────────────────────────────

    def draw(self, screen, screen_w, screen_h,
             player_hp, player_max_hp,
             paused, game_over,
             inventory_open,
             hotbar, inv_grid, selected_slot,
             dragging=None,
             seed_display="", depth=0, coords="",
             chest_open=False, chest_slots=None,
             drag_src_area=None,
             equipped=None, craft_grid_basic=None, craft_result_basic=None,
             crafting_table_open=False, craft_grid_table=None, craft_result_table=None,
             anvil_open=False, craft_grid_anvil=None, craft_result_anvil=None,
             furnace_open=False, furnace_state=None,
             smelt_fraction=0.0, fuel_fraction=0.0,
             player_hunger=None, player_max_hunger=None,
             player_energy=None, player_max_energy=None, player_energy_denied=False,
             hotbar_durability=None, item_stat_lines=None, offhand_durability=None,
             inv_durability=None, equip_durability=None,
             anvil_grid_durability=None, anvil_result_durability=None,
             anvil_result_tooltip=None, anvil_hint=None,
             chest_durability=None, chest_stat_lines=None):
        self.draw_hud(screen, player_hp, player_max_hp, seed_display, depth, coords,
                      screen_w=screen_w, screen_h=screen_h,
                      player_hunger=player_hunger, player_max_hunger=player_max_hunger,
                      player_energy=player_energy, player_max_energy=player_max_energy,
                      player_energy_denied=player_energy_denied)

        if game_over:
            return self.draw_game_over(screen, screen_w, screen_h)

        if paused:
            self.draw_paused(screen, screen_w, screen_h)
            return None

        if crafting_table_open:
            self.draw_crafting_station(screen, screen_w, screen_h,
                                       "Crafting Table", CRAFT_TABLE_SIZE,
                                       craft_grid_table or [None] * (CRAFT_TABLE_SIZE ** 2),
                                       craft_result_table,
                                       hotbar, inv_grid, selected_slot, dragging,
                                       drag_src_area=drag_src_area,
                                       accent=(160, 110, 50),
                                       hotbar_durability=hotbar_durability,
                                       inv_durability=inv_durability,
                                       item_stat_lines=item_stat_lines)
        elif anvil_open:
            self.draw_crafting_station(screen, screen_w, screen_h,
                                       "Anvil", CRAFT_ANVIL_SIZE,
                                       craft_grid_anvil or [None] * (CRAFT_ANVIL_SIZE ** 2),
                                       craft_result_anvil,
                                       hotbar, inv_grid, selected_slot, dragging,
                                       drag_src_area=drag_src_area,
                                       accent=(120, 150, 190),
                                       # Repair support: worn gear must be readable
                                       # while choosing what to fix.
                                       hotbar_durability=hotbar_durability,
                                       inv_durability=inv_durability,
                                       item_stat_lines=item_stat_lines,
                                       grid_durability=anvil_grid_durability,
                                       result_durability=anvil_result_durability,
                                       result_tooltip=anvil_result_tooltip,
                                       hint=anvil_hint)
        elif furnace_open:
            self.draw_furnace(screen, screen_w, screen_h,
                              furnace_state or {}, smelt_fraction, fuel_fraction,
                              hotbar, inv_grid, selected_slot, dragging,
                              drag_src_area=drag_src_area,
                              hotbar_durability=hotbar_durability,
                              inv_durability=inv_durability,
                              item_stat_lines=item_stat_lines)
        elif chest_open and chest_slots is not None:
            self.draw_chest_inventory(screen, screen_w, screen_h,
                                      chest_slots, hotbar, inv_grid,
                                      selected_slot, dragging,
                                      drag_src_area=drag_src_area,
                                      hotbar_durability=hotbar_durability,
                                      inv_durability=inv_durability,
                                      item_stat_lines=item_stat_lines,
                                      chest_durability=chest_durability,
                                      chest_stat_lines=chest_stat_lines)
        elif inventory_open:
            self.draw_inventory(screen, screen_w, screen_h,
                                hotbar, inv_grid, selected_slot, dragging,
                                equipped=equipped, craft_grid=craft_grid_basic,
                                craft_result=craft_result_basic,
                                hotbar_durability=hotbar_durability,
                                inv_durability=inv_durability,
                                item_stat_lines=item_stat_lines,
                                equip_durability=equip_durability)
        else:
            self.draw_hotbar(screen, screen_w, screen_h, hotbar, selected_slot,
                             equipped=equipped, hotbar_durability=hotbar_durability,
                             item_stat_lines=item_stat_lines,
                             offhand_durability=offhand_durability)
            held = hotbar[selected_slot] if selected_slot < len(hotbar) else None
            if held:
                self.draw_held_item_label(screen, screen_w, screen_h, held[0])

        return None