"""
crafting.py
-----------
Minecraft-style crafting, smelting, and armor system.

Recipe roster strictly follows what actually exists in
DungeonsCraft_Tiles1.png (Tiles1_pos.txt) — no invented tiers. Notably:
  - Pickaxe: wood, stone, iron        (no gold pickaxe)
  - Axe:     stone, iron              (no wood axe, no gold axe)
  - Sword:   wood, stone, iron, gold  (full set)
  - Hoe:     stone, iron              (craftable, no functional use yet)
  - Shovel:  iron only                (craftable, no functional use yet)
  - Armor:   iron, gold only          (helmet/chestplate/leggings/boots)

Three crafting surfaces:
  CRAFTING_RECIPES_BASIC — always available from the inventory's 2x2 grid
      (sticks, wood planks, torch — simple no-table recipes)
  CRAFTING_RECIPES_TABLE — needs a placed Crafting Table, 3x3 grid
      (wood tier, stone tier, and the placeable stations — crafting
      table, furnace, anvil)
  CRAFTING_RECIPES_ANVIL — needs a placed Anvil, 3x3 grid
      (every iron and gold tool/armor recipe — metal gear can only be
      forged at the anvil, never at a bare crafting table)

A recipe is shape-aware (like real Minecraft) — ingredients must be
placed in the correct relative grid positions, not just "have N of X".
Shapes are given as a list of rows, each row a list of item names (or
None for an empty cell), anchored to the top-left of whichever grid
size the recipe needs. Shape matching ignores extra empty rows/columns
around the pattern (the player can place the shape anywhere in the
grid, same as real Minecraft).
"""

from __future__ import annotations

from dungeonscraft.gameplay import books
from dungeonscraft.gameplay import maps

# ── Tool tiers ──────────────────────────────────────────────────────────────
# Mirrors breakables.TOOL_TIERS ordering for pickaxe mining-gate checks.
PICKAXE_TIERS = ["wood", "stone", "iron"]          # no gold pickaxe
AXE_TIERS     = ["stone", "iron"]                  # no wood or gold axe
SWORD_TIERS   = ["wood", "stone", "iron", "gold"]   # full set
HOE_TIERS     = ["stone", "iron"]
SHOVEL_TIERS  = ["iron"]
ARMOR_TIERS   = ["iron", "gold"]

# Item name for a given tool+tier, e.g. tool_item_name("pickaxe","stone") -> "stone_pickaxe"
def tool_item_name(tool: str, tier: str) -> str:
    return f"{tier}_{tool}"


# ── Stack limits ─────────────────────────────────────────────────────────────
# Minecraft rule: tools and armor never stack (max 1 per slot); everything
# else stacks to 64. Rather than hand-maintain a second list that could
# drift out of sync with the recipes above, the non-stackable set is
# derived straight from the tool-tier tables and the armor list, so any
# new tool tier or armor recipe added above is automatically covered.
_ALL_TOOL_NAMES: frozenset[str] = frozenset(
    tool_item_name(tool, tier)
    for tool, tiers in (
        ("pickaxe", PICKAXE_TIERS),
        ("axe",     AXE_TIERS),
        ("sword",   SWORD_TIERS),
        ("hoe",     HOE_TIERS),
        ("shovel",  SHOVEL_TIERS),
    )
    for tier in tiers
)

# Ranged weapon (see gameplay/ranged.py): the bow is a non-stacking, wearing-out item; arrows are
# its ammunition and stack to 64 like everything else.
BOW = "bow"
ARROW = "arrow"
MINECART = "minecart"      # a placeable vehicle: never stacks, like in Minecraft

DEFAULT_STACK_LIMIT   = 64
NON_STACKABLE_LIMIT    = 1

# ── Soups (Minecraft stews, served in a bowl) ────────────────────────────────
# Eating one restores SOUP_HUNGER and hands the empty bowl back. A SUSPICIOUS
# soup also gives the eater one random potion-style effect (same effect keys as
# POTION_EFFECTS) -- but a VILLAGER that eats one dies (see
# village_manager.VillageManager.eat_drop).
SOUP_ITEMS = frozenset({"mushroom_soup", "suspicious_soup"})
SUS_SOUP = "suspicious_soup"
SOUP_HUNGER = 6            # 3 icons, same as Minecraft's mushroom stew
SUS_SOUP_EFFECTS = (       # (effect key, seconds) -- one is picked at random
    ("speed", 15.0), ("strength", 15.0), ("night", 30.0),
    ("regen", 8.0), ("invis", 15.0),
)
# The bad one: -1 HP every 1.5s, never kills (stops at 1 HP).
SUS_SOUP_POISON = ("poison", 10.0)
# Chance that a Suspicious Stew gives POISON instead of one of the good effects above.
# 0.5 = half the time. Set to 1.0 to ALWAYS get poison (handy for testing), 0.0 for never.
SUS_SOUP_POISON_CHANCE = 0.5

def stack_limit_for(item_name: str) -> int:
    """
    Max items allowed in a single slot for this item name, Minecraft-style:
    tools and armor pieces are always 1 (they're never fungible — a
    stone_pickaxe with 40 durability left isn't interchangeable with a
    fresh one, so stacking would be meaningless even before durability
    is modeled), everything else stacks to 64.
    """
    if item_name in _ALL_TOOL_NAMES or item_name in ARMOR_POINTS:
        return NON_STACKABLE_LIMIT
    if item_name in ("water_bucket", "milk_bucket", "lava_bucket"):
        return NON_STACKABLE_LIMIT      # Minecraft: a full bucket never stacks
    if item_name == "bucket":
        return 16                       # Minecraft: empty buckets stack to 16
    if item_name in SOUP_ITEMS:
        return NON_STACKABLE_LIMIT      # Minecraft: stews never stack
    if item_name in (BOW, MINECART) or item_name.endswith("_tome"):
        return NON_STACKABLE_LIMIT      # a bow wears out like a tool, a minecart is a vehicle: neither stacks
    if books.is_book(item_name):
        return NON_STACKABLE_LIMIT      # every written book carries its own text, so none are alike
    if maps.is_map(item_name):
        return NON_STACKABLE_LIMIT      # every explorer map has its own target
    return DEFAULT_STACK_LIMIT


def merge_stack(target, name: str, cnt: int, cap: int | None = None):
    """
    Merge `cnt` of `name` (the item currently held/dragged) onto
    `target` (whatever's already in the destination slot, or None),
    respecting stack_limit_for so tools/armor never combine past 1 and
    regular items never exceed 64.

    `cap` overrides that per-item limit when a particular *slot* holds
    less than the item normally stacks to — a bookshelf slot holds one
    book even though books stack to 64 in a chest. None keeps the
    normal per-item limit.

    Returns (new_target, leftover_in_hand):
      - new_target: what the destination slot should become
      - leftover_in_hand: how much of `name` is still being dragged
        after the merge (0 if it all fit)

    Same semantics as a real Minecraft stack merge: if the slot is
    already full, or already holds a different item, nothing moves and
    the full `cnt` stays in hand — callers that need "reject entirely
    on a type mismatch" should check target[0] == name themselves
    before calling this (this helper assumes the caller already
    decided merging is the right move, e.g. same-name or empty-slot
    cases).

    Used by every inventory-like click handler in this project — the
    player's own inventory (inventory.Inventory.handle_click), and the
    chest/crafting-table/anvil handlers that stay in game_panel.py
    (those are world-object interaction, not part of the player's own
    inventory system — see inventory.py's module docstring) — which is
    why this lives here as a plain function rather than being owned by
    either of those two.
    """
    cap = stack_limit_for(name) if cap is None else cap
    if target is None:
        take = min(cap, cnt)
        new_target = (name, take) if take > 0 else None
        return new_target, cnt - take
    existing_name, existing_cnt = target
    if existing_name != name:
        # Different item already there — nothing merges, caller should
        # have already routed this to a swap instead.
        return target, cnt
    space = cap - existing_cnt
    if space <= 0:
        return target, cnt   # already full — nothing moves
    take = min(space, cnt)
    return (name, existing_cnt + take), cnt - take


# ── Damage dealt per tool tier (used for combat, separate from mining) ─────
# Sword damage scales with tier; axe/pickaxe deal their existing flat
# damage already in game_panel — this table is reserved for future use
# if you want tiered weapon damage later. Currently informational only.
SWORD_DAMAGE = {"wood": 1, "stone": 1, "iron": 2, "gold": 2}


# ── Armor ───────────────────────────────────────────────────────────────────
# Armor points per piece, matching real Minecraft's own published values
# exactly (https://minecraft.wiki/w/Armor) rather than any bespoke numbers
# of this project's own — armor POINTS alone mean nothing without the same
# diminishing-returns FORMULA Minecraft runs them through, which is what
# apply_armor_reduction below actually implements; this table is only half
# of "work like Minecraft".
#
# (helmet, chestplate, leggings, boots) sum to each material's real total:
# leather=7, gold=11, chainmail=12, iron=15, diamond/netherite=20. Only
# iron and gold currently exist as craftable armor in this project — the
# other rows are commented out for reference, ready to uncomment (with a
# matching item name, e.g. "diamond_helmet") the moment this project adds
# that material, so a future addition needs only a table entry here, never
# a formula change.
ARMOR_POINTS = {
    "iron_helmet": 2, "iron_chestplate": 6, "iron_leggings": 5, "iron_boots": 2,
    "gold_helmet": 2, "gold_chestplate": 5, "gold_leggings": 3, "gold_boots": 1,
    # "leather_helmet": 1, "leather_chestplate": 3, "leather_leggings": 2, "leather_boots": 1,
    # "chainmail_helmet": 2, "chainmail_chestplate": 5, "chainmail_leggings": 4, "chainmail_boots": 1,
    # "diamond_helmet": 3, "diamond_chestplate": 8, "diamond_leggings": 6, "diamond_boots": 3,
    # "netherite_helmet": 3, "netherite_chestplate": 8, "netherite_leggings": 6, "netherite_boots": 3,
}

# Armor TOUGHNESS per piece — a second, separate stat real Minecraft only
# gives to diamond (2 each, 8 for a full set) and netherite (3 each, 12 for
# a full set); every other material, including both iron and gold that
# currently exist here, has zero. It does NOT add flat extra reduction —
# see apply_armor_reduction's own docstring for what it actually does
# (keeps armor points from losing effectiveness against BIG hits). Kept as
# its own table rather than a second number in ARMOR_POINTS' tuples since
# most materials never need an entry here at all.
ARMOR_TOUGHNESS = {
    # "diamond_helmet": 2, "diamond_chestplate": 2, "diamond_leggings": 2, "diamond_boots": 2,
    # "netherite_helmet": 3, "netherite_chestplate": 3, "netherite_leggings": 3, "netherite_boots": 3,
}

# Max durability per armor piece — how many hits of wear (see
# game_panel._consume_armor_durability for what counts as "a hit" and how
# much wear one costs) a piece survives before breaking. Real Minecraft's
# own published values (https://minecraft.wiki/w/Durability#Armor), NOT
# derived from ARMOR_POINTS above — durability and defense are unrelated
# stats in Minecraft (gold has LOW armor points but is NOT correspondingly
# fragile in a way that tracks points; it's simply worse on both axes than
# iron), so this needed its own verified table rather than a formula off
# the points one. Same per-item-name shape and the same "only iron and
# gold exist here yet, other rows ready to uncomment" situation as
# ARMOR_POINTS above.
ARMOR_DURABILITY = {
    "iron_helmet": 165, "iron_chestplate": 240, "iron_leggings": 225, "iron_boots": 195,
    "gold_helmet": 77, "gold_chestplate": 112, "gold_leggings": 105, "gold_boots": 91,
    # "leather_helmet": 55, "leather_chestplate": 80, "leather_leggings": 75, "leather_boots": 65,
    # "chainmail_helmet": 165, "chainmail_chestplate": 240, "chainmail_leggings": 225, "chainmail_boots": 195,
    # "diamond_helmet": 363, "diamond_chestplate": 528, "diamond_leggings": 495, "diamond_boots": 429,
    # "netherite_helmet": 407, "netherite_chestplate": 592, "netherite_leggings": 555, "netherite_boots": 481,
}

ARMOR_SLOTS = ["helmet", "chestplate", "leggings", "boots"]


def armor_slot_for_item(item_name: str) -> str | None:
    """Return which equip slot an armor item belongs in, or None if it's
    not an armor piece at all."""
    for slot in ARMOR_SLOTS:
        if item_name.endswith(slot):
            return slot
    return None


def total_armor_points(equipped: dict[str, str | None]) -> tuple[int, int]:
    """Sum armor points and armor toughness across every equipped armor
    slot — the two raw inputs apply_armor_reduction needs. Armor points
    are capped at 20 total, matching Minecraft's own armor attribute cap
    (reachable there via commands past a full netherite set; nothing
    currently craftable in this project can reach it on its own, since
    a full iron set alone totals 15) — seeapply_armor_reduction's own
    docstring for exactly where that cap matters in the formula."""
    points = 0
    toughness = 0
    for item in equipped.values():
        if item:
            points += ARMOR_POINTS.get(item, 0)
            toughness += ARMOR_TOUGHNESS.get(item, 0)
    return min(points, 20), toughness


def apply_armor_reduction(damage: float, equipped: dict[str, str | None]) -> int:
    """
    Reduce `damage` by the player's currently equipped armor using
    Minecraft's own real damage-reduction formula, rather than a flat
    per-piece subtraction — see https://minecraft.wiki/w/Armor for the
    reference this is taken from:

        EPF = min(20, max(armor / 5, armor - 4*damage / (toughness + 8)))
        final_damage = damage * (1 - EPF / 25)

    armor/5 is the floor that governs small hits: each armor POINT is
    worth up to 4% reduction, so 20 points caps out at 80% — exactly
    Minecraft's own "80% is the maximum possible armor reduction, ever"
    rule, which is what guarantees armor alone can never make a player
    immune to damage. The other term inside max() is what makes armor
    progressively less effective against BIGGER hits unless toughness
    (only diamond/netherite currently have any — see ARMOR_TOUGHNESS
    above) holds the EPF up closer to the full armor value regardless of
    hit size. Both terms are kept in their real Minecraft shape rather
    than simplified away, since that shape is the actual mechanism that
    stops even top-tier armor from trivializing a strong attack while
    still meaningfully softening a weak one.

    Why this replaces a flat subtraction entirely: a flat "armor value
    subtracted straight from incoming damage" — this project's previous
    approach — can only ever do one of two wrong things once the
    subtraction reaches or exceeds the hit's own size: block 100% of it
    (reported: a single iron helmet made every monster touch deal zero
    damage, since contact damage was 1 point and a helmet's flat value
    was also 1), or, if clamped to prevent that, block some fixed amount
    that doesn't scale down against bigger hits the way real armor must.
    A percentage-based reduction with a hard ceiling below 100% cannot
    produce either failure: no currently-craftable armor (iron tops out
    at 15 points, gold at 11) can ever fully block a hit, and a bigger
    hit always gets through more, in absolute terms, than a smaller one
    would.

    Result is rounded to the nearest whole point — this project tracks
    health in whole numbers, not Minecraft's half-hearts — with a floor
    of 1 whenever the pre-armor damage was positive. That floor matters:
    without it, a plain round() would still occasionally recreate this
    project's own version of the reported bug purely through rounding —
    a small integer hit's 20%-remaining tail (the most armor can ever
    leave) rounds down to 0 on its own for any hit under about 2.5
    damage, which every source in this project currently is. The floor
    is the discrete-integer-health equivalent of the exact same
    guarantee the 80%-reduction cap already gives Minecraft's own
    continuous, half-heart-granular health.
    """
    if damage <= 0:
        return 0
    armor, toughness = total_armor_points(equipped)
    epf = min(20, max(armor / 5, armor - 4 * damage / (toughness + 8)))
    reduced = damage * (1 - epf / 25)
    return max(1, round(reduced))


# ── Off-hand (Minecraft-style: one extra equip slot alongside armor,
# separate from both the hotbar and the armor pieces) ──────────────────
# Deliberately its own small function rather than folded into
# armor_slot_for_item above — a torch isn't armor, it doesn't
# contribute to total_armor_points/apply_armor_reduction, and it has its
# own effect entirely (see game_panel._active_light_sources, which checks
# self.equipped.get("offhand") to make an equipped torch follow the
# player as a light source). Kept as a plain set + membership check
# rather than a suffix-matching convention like armor_slot_for_item,
# since there's currently exactly one valid off-hand item and a
# suffix rule would be over-engineering for that; add more names to
# OFFHAND_ITEMS directly if more light-giving carried items show up
# later.
OFFHAND_ITEMS = {"torch"}


def is_offhand_item(item_name: str) -> bool:
    """True if item_name can be equipped in the off-hand slot (torches + spell tomes)."""
    if item_name in OFFHAND_ITEMS:
        return True
    from dungeonscraft.gameplay import magic
    return item_name in magic.SPELLS


# ── Smelting (furnace) ──────────────────────────────────────────────────────
# input_item -> (output_item, output_count, seconds_per_item)
SMELT_RECIPES: dict[str, tuple[str, int, float]] = {
    "raw_iron":   ("iron_ingot",    1, 4.0),
    "raw_gold":   ("gold_ingot",    1, 4.0),
    "wood":       ("charcoal",      1, 3.0),   # wood can also be smelted into charcoal (fuel)
    "raw_mutton": ("cooked_mutton", 1, 4.0),
    "raw_beef":   ("cooked_beef",   1, 4.0),
    "raw_chicken": ("cooked_chicken", 1, 4.0),
    "sand":       ("glass",         1, 3.0),   # burn sand -> glass (for empty bottles)
    "nether_rock": ("smooth_nether_rock", 1, 4.0),
    "rock":       ("smooth_stone",  1, 4.0),   # burn rock -> smooth stone (placeable wall)
}

# Fuel items -> how many seconds of smelting they power per use
FUEL_BURN_SECONDS: dict[str, float] = {
    "coal":       8.0,
    "charcoal":   6.0,
    "wood":       2.0,
    "wood_plank": 1.0,   # half a log's worth, same ratio the cauldron uses (24 : 12)
}


def is_valid_fuel(item_name: str) -> bool:
    return item_name in FUEL_BURN_SECONDS


def is_smeltable(item_name: str) -> bool:
    return item_name in SMELT_RECIPES


# ── Cauldron (potion brewing) ───────────────────────────────────────────────
# The cauldron sits ON a campfire and is heated by feeding it wood-type
# fuel only (NOT coal — the pot needs a slow, steady wood fire).
# fuel item -> seconds of heat per unit
CAULDRON_FUEL: dict[str, float] = {
    "wood":       24.0,   # log
    "wood_plank": 12.0,
    "charcoal":   36.0,
}

# Brewing flow (Minecraft-inspired, cauldron instead of a brewing stand):
#   1. craft glass bottles:  sand --(furnace)--> glass --(table)--> empty_bottle x3
#   2. RMB an empty_bottle on a water tile -> water_bottle
#   3. put water bottles + ONE ingredient + fuel in the cauldron
#   4. strictly 1:1 — each brew cycle uses 1 ingredient + 1 water bottle and
#      makes 1 potion (so a stack of potions costs a stack of ingredients)
CAULDRON_BATCH = 1

# ingredient -> (potion item, brew seconds)
CAULDRON_RECIPES: dict[str, tuple[str, float]] = {
    "apple":    ("potion",          10.0),   # Healing (existing red potion)
    "raw_gold": ("potion_speed",    14.0),   # Swiftness
    "raw_iron": ("potion_strength", 14.0),   # Strength
    "coal":     ("potion_night",    14.0),   # Night Vision
    "sapling":  ("potion_regen",    14.0),   # Regeneration
    "glass":    ("potion_invis",    14.0),   # Invisibility (see-through ingredient)
    "obsidian": ("potion_fire",     14.0),   # Fire Resistance (obsidian = water met lava)
}

# potion item -> (effect key, duration seconds)
POTION_EFFECTS: dict[str, tuple[str, float]] = {
    "potion_speed":    ("speed",    90.0),
    "potion_strength": ("strength", 90.0),
    "potion_night":    ("night",   150.0),
    "potion_regen":    ("regen",    30.0),
    "potion_invis":    ("invis",   180.0),   # 3:00, like Minecraft
    "potion_fire":     ("fire",    180.0),   # Fire Resistance: immune to lava + burning (see lava.py)
}

# Flowers are brewing ingredients too (Dandelion -> Healing, Marigold -> Swiftness,
# Cornflower -> Night Vision, Poppy -> Strength). See plants.py.
from dungeonscraft.world.plants import PLANT_CAULDRON_RECIPES
CAULDRON_RECIPES.update(PLANT_CAULDRON_RECIPES)

CAULDRON_ACCEPTS_BOTTLES = "water_bottle"


def is_cauldron_fuel(item_name: str) -> bool:
    return item_name in CAULDRON_FUEL


def is_cauldron_ingredient(item_name: str) -> bool:
    return item_name in CAULDRON_RECIPES


# ── Recipe data structure ───────────────────────────────────────────────────
class Recipe:
    __slots__ = ("output", "output_count", "shape", "grid_size")

    def __init__(self, output: str, output_count: int, shape: list[list[str | None]]):
        self.output = output
        self.output_count = output_count
        self.shape = shape
        rows = len(shape)
        cols = max((len(r) for r in shape), default=0)
        self.grid_size = (cols, rows)

    def ingredient_counts(self) -> dict[str, int]:
        """Total ingredients needed regardless of position (used for a
        quick "can I even afford this" pre-check before shape-matching)."""
        counts: dict[str, int] = {}
        for row in self.shape:
            for cell in row:
                if cell:
                    counts[cell] = counts.get(cell, 0) + 1
        return counts


def _r(*rows: list) -> list[list]:
    return [list(r) for r in rows]


# Always available — no table needed. 2x2 grid.
CRAFTING_RECIPES_BASIC: list[Recipe] = [
    Recipe("stick", 8, _r(
        ["wood"],
        ["wood"],
    )),
    Recipe("wood_plank", 4, _r(
        ["wood"],
    )),
    Recipe("crimson_plank", 4, _r(          # Netherfall wood
        ["crimson_stem"],
    )),
    Recipe("torch", 4, _r(
        ["coal"],
        ["stick"],
    )),
    # (Stone/wood WALLS and FLOORS need the 3x3 grid, so they live in
    #  CRAFTING_RECIPES_TABLE below.)
    # Craftable without a table — otherwise nobody could ever make the
    # first one (a table requiring a table is an impossible bootstrap).
    # PLANKS ONLY, like real Minecraft: 4 planks (= 1 log, or 1 wall + 1
    # floor recovered from a mineshaft).  No log / block recipe.
    Recipe("crafting_table", 1, _r(
        ["wood_plank", "wood_plank"],
        ["wood_plank", "wood_plank"],
    )),

    # ── Wood recovery (mineshaft survival) ─────────────────────────────
    # A player trapped somewhere whose only wood is mineshaft walls/floors
    # has NO log, and logs used to be the only way into planks, sticks and
    # the first crafting table.  Two additions fix that without opening a
    # duplication loop:
    #
    # 1. Deconstruct building blocks back into planks at EXACTLY the ratio
    #    they are built at (enforced by tests/test_wood_recovery.py):
    #       wall  : 9 planks -> 3 walls  => 1 wall  = 3 planks
    #       floor : 3 planks -> 3 floors => 1 floor = 1 plank
    #    Build -> deconstruct is therefore always break-even.
    Recipe("wood_plank", 3, _r(["wood_block"])),
    Recipe("wood_plank", 1, _r(["wood_floor"])),
    # Netherfall's crimson floor breaks down exactly like the wood floor
    # (1 floor = 1 plank, the same ratio it is built at below).
    Recipe("crimson_plank", 1, _r(["crimson_floor"])),
    # 2. Sticks from PLANKS too, like real Minecraft (2 planks -> 4 sticks).
    #    The log stick recipe above stays.
    Recipe("stick", 4, _r(
        ["wood_plank"],
        ["wood_plank"],
    )),
]

# Requires a placed Crafting Table — full 3x3 grid.
# NOTE: no iron/gold recipes live here on purpose — every metal tool and
# every piece of metal armor, and every other metalwork item such as the
# cauldron, requires the Anvil (CRAFTING_RECIPES_ANVIL below). This list only
# holds the wood/stone tier plus the stations (the anvil itself is forged here).
CRAFTING_RECIPES_TABLE: list[Recipe] = [
    # ── Wood tier ──
    Recipe("wood_sword", 1, _r(
        ["wood_plank"],
        ["wood_plank"],
        ["stick"],
    )),
    Recipe("wood_pickaxe", 1, _r(
        ["wood_plank", "wood_plank", "wood_plank"],
        [None,         "stick",      None],
        [None,         "stick",      None],
    )),

    # ── Stone tier ──
    Recipe("stone_sword", 1, _r(
        ["rock"],
        ["rock"],
        ["stick"],
    )),
    Recipe("stone_pickaxe", 1, _r(
        ["rock", "rock", "rock"],
        [None,   "stick", None],
        [None,   "stick", None],
    )),
    Recipe("stone_axe", 1, _r(
        ["rock", "rock"],
        ["rock", "stick"],
        [None,   "stick"],
    )),
    Recipe("stone_hoe", 1, _r(
        ["rock", "rock"],
        [None,   "stick"],
        [None,   "stick"],
    )),

    # ── Building blocks (need the 3x3 grid) ──
    # WALLS: a full 3x3 square of material (9) -> 3 wall blocks.
    #   stone wall = 9 SMOOTH STONE (rock -> furnace -> smooth stone -> wall)
    #   wood wall  = 9 PLANKS       (log -> planks -> wall)
    # FLOORS: a single row of 3 -> 3 floor tiles (1:1).
    # Raw "rock" is no longer an ingredient for any of these; it is placed
    # as the rough rock wall itself.  A row of 3 and a full square are
    # different shapes, so the matcher never confuses a floor with a wall.
    Recipe("stone", 3, _r(
        ["smooth_stone", "smooth_stone", "smooth_stone"],
        ["smooth_stone", "smooth_stone", "smooth_stone"],
        ["smooth_stone", "smooth_stone", "smooth_stone"],
    )),
    Recipe("wood_block", 3, _r(
        ["wood_plank", "wood_plank", "wood_plank"],
        ["wood_plank", "wood_plank", "wood_plank"],
        ["wood_plank", "wood_plank", "wood_plank"],
    )),
    Recipe("crimson_wall", 3, _r(           # Netherfall wood wall
        ["crimson_plank", "crimson_plank", "crimson_plank"],
        ["crimson_plank", "crimson_plank", "crimson_plank"],
        ["crimson_plank", "crimson_plank", "crimson_plank"],
    )),
    Recipe("stone_floor", 3, _r(
        ["smooth_stone", "smooth_stone", "smooth_stone"],
    )),
    Recipe("wood_floor", 3, _r(
        ["wood_plank", "wood_plank", "wood_plank"],
    )),
    Recipe("crimson_floor", 3, _r(         # Netherfall wood floor
        ["crimson_plank", "crimson_plank", "crimson_plank"],
    )),

    # ── Placeable stations (crafting_table lives in BASIC — see above) ──
    Recipe("furnace", 1, _r(
        ["rock", "rock", "rock"],
        ["rock", None,   "rock"],
        ["rock", "rock", "rock"],
    )),
    Recipe("chest", 1, _r(
        ["wood_plank", "wood_plank", "wood_plank"],
        ["wood_plank", None,         "wood_plank"],
        ["wood_plank", "wood_plank", "wood_plank"],
    )),
    Recipe("door", 1, _r(
        ["wood_plank", "wood_plank"],
        ["wood_plank", "wood_plank"],
        ["wood_plank", "wood_plank"],
    )),
    # Fence — same plank/stick/plank shape as the real game, x2 rows.
    # Gives 3 per craft, same as the real game, since a fence is only
    # useful placed in a row.
    Recipe("fence", 4, _r(
        ["wood", "stick", "wood"],
        ["wood", "stick", "wood"],
    )),
    # Same fence from PLANKS so wood recovered from mineshaft blocks is
    # enough; the log version above is kept.  Costs 3 rows (6 planks +
    # 3 sticks) because 4 planks would make a fence 4x cheaper than the
    # log recipe (4 logs = 16 planks); a 3x3 grid can't hold more.
    Recipe("fence", 4, _r(
        ["wood_plank", "stick", "wood_plank"],
        ["wood_plank", "stick", "wood_plank"],
        ["wood_plank", "stick", "wood_plank"],
    )),
    # Stone fences — Minecraft's wall shape (a 2x3 block of the material),
    # 6 per craft. The stone fence is built from STONE WALLS (the crafted
    # "stone" block, itself 9 smooth stone) so it is exactly as tough as
    # the wall it comes from. The smooth-stone fence uses the raw
    # smooth-stone block: one tier lighter, but still far stronger than
    # the wooden fence.
    Recipe("stone_fence", 6, _r(
        ["stone", "stone", "stone"],
        ["stone", "stone", "stone"],
    )),
    Recipe("smooth_stone_fence", 6, _r(
        ["smooth_stone", "smooth_stone", "smooth_stone"],
        ["smooth_stone", "smooth_stone", "smooth_stone"],
    )),
    # Netherfall fences: same shapes and yields as the wood / stone fences.
    Recipe("crimson_fence", 4, _r(
        ["crimson_stem", "stick", "crimson_stem"],
        ["crimson_stem", "stick", "crimson_stem"],
    )),
    Recipe("crimson_fence", 4, _r(
        ["crimson_plank", "stick", "crimson_plank"],
        ["crimson_plank", "stick", "crimson_plank"],
        ["crimson_plank", "stick", "crimson_plank"],
    )),
    Recipe("fortress_fence", 6, _r(
        ["fortress_wall", "fortress_wall", "fortress_wall"],
        ["fortress_wall", "fortress_wall", "fortress_wall"],
    )),
    Recipe("smooth_nether_fence", 6, _r(
        ["smooth_nether_rock", "smooth_nether_rock", "smooth_nether_rock"],
        ["smooth_nether_rock", "smooth_nether_rock", "smooth_nether_rock"],
    )),
    # Smooth nether rock works like smooth stone: walls and floor.
    Recipe("fortress_wall", 3, _r(
        ["smooth_nether_rock", "smooth_nether_rock", "smooth_nether_rock"],
        ["smooth_nether_rock", "smooth_nether_rock", "smooth_nether_rock"],
        ["smooth_nether_rock", "smooth_nether_rock", "smooth_nether_rock"],
    )),
    Recipe("nether_brick_floor", 3, _r(
        ["smooth_nether_rock", "smooth_nether_rock", "smooth_nether_rock"],
    )),
    # Netherfall door (the fortress door, like the castle door, has no recipe).
    Recipe("crimson_door", 1, _r(
        ["crimson_plank", "crimson_plank"],
        ["crimson_plank", "crimson_plank"],
        ["crimson_plank", "crimson_plank"],
    )),
    # Lever — stick on cobblestone (this game's "rock"), single column.
    Recipe("lever", 1, _r(
        ["stick"],
        ["rock"],
    )),
    # Campfire — sticks around a coal, planks underneath standing in for
    # the log base (this game has no separate "log" item — wood_plank is
    # the closest equivalent already in the ingredient vocabulary).
    Recipe("campfire", 1, _r(
        [None,   "stick", None],
        ["stick", "coal",  "stick"],
        ["wood_plank", "wood_plank", "wood_plank"],
    )),
    # Composter — 7 planks in a U, same as the real game.
    Recipe("composter", 1, _r(
        ["wood_plank", None,         "wood_plank"],
        ["wood_plank", None,         "wood_plank"],
        ["wood_plank", "wood_plank", "wood_plank"],
    )),
    # Glass bottles — same V shape as the real game: 3 glass -> 3 bottles.
    # Glass itself is made by smelting sand in a furnace.
    Recipe("empty_bottle", 3, _r(
        ["glass", None,    "glass"],
        [None,    "glass", None],
    )),
    # The anvil itself is forged at the table (bootstrap problem — it
    # can't require itself), from iron ingots in a classic anvil shape.
    Recipe("anvil", 1, _r(
        ["iron_ingot", "iron_ingot", "iron_ingot"],
        [None,         "iron_ingot", None],
        ["iron_ingot", "iron_ingot", "iron_ingot"],
    )),
    # Lectern — plain decor furniture (NOT the Crafting Table station): a
    # plank top with two stick legs. Needs the 3-wide grid.
    Recipe("lectern", 1, _r(
        ["wood_plank", "wood_plank", "wood_plank"],
        ["stick",      None,         "stick"],
    )),
    # Bed — same shape as real Minecraft: wool across the top, planks
    # across the bottom. Needs the table's 3-wide grid (this game only
    # has one wool item, so there's no color/dye choice to make).
    Recipe("bed", 1, _r(
        ["wool",       "wool",       "wool"],
        ["wood_plank", "wood_plank", "wood_plank"],
    )),
    # Sign — exact real-Minecraft shape: 6 planks filling the top two
    # rows, 1 stick centered in the bottom row. Needs the table's 3-wide
    # grid (can't be crafted in the plain 2x2, same as the real game).
    # Yields 3, matching vanilla.
    Recipe("sign", 3, _r(
        ["wood_plank", "wood_plank", "wood_plank"],
        ["wood_plank", "wood_plank", "wood_plank"],
        [None,         "stick",      None],
    )),
]

# Requires a placed Anvil — full 3x3 grid. Every iron/gold tool and
# armor piece lives here — this is what makes metal gear require the
# anvil rather than a bare crafting table — plus a small number of
# other iron-heavy items (dungeon_door, rail, cauldron) that this project treats
# as "needs the anvil because it needs a lot of iron", even though real
# Minecraft crafts rail at a plain table. That's a deliberate departure
# from vanilla for this project specifically, not an oversight — see
# rail's own comment below.
CRAFTING_RECIPES_ANVIL: list[Recipe] = [
    # ── Iron tier ──
    Recipe("iron_sword", 1, _r(
        ["iron_ingot"],
        ["iron_ingot"],
        ["stick"],
    )),
    Recipe("iron_pickaxe", 1, _r(
        ["iron_ingot", "iron_ingot", "iron_ingot"],
        [None,         "stick",      None],
        [None,         "stick",      None],
    )),
    Recipe("iron_axe", 1, _r(
        ["iron_ingot", "iron_ingot"],
        ["iron_ingot", "stick"],
        [None,         "stick"],
    )),
    Recipe("iron_hoe", 1, _r(
        ["iron_ingot", "iron_ingot"],
        [None,         "stick"],
        [None,         "stick"],
    )),
    Recipe("iron_shovel", 1, _r(
        ["iron_ingot"],
        ["stick"],
        ["stick"],
    )),
    # Armor sets: every piece takes one leather lining in its empty center slot.
    Recipe("iron_helmet", 1, _r(
        ["iron_ingot", "iron_ingot", "iron_ingot"],
        ["iron_ingot", "leather",    "iron_ingot"],
    )),
    Recipe("iron_chestplate", 1, _r(
        ["iron_ingot", "leather",    "iron_ingot"],
        ["iron_ingot", "iron_ingot", "iron_ingot"],
        ["iron_ingot", "iron_ingot", "iron_ingot"],
    )),
    Recipe("iron_leggings", 1, _r(
        ["iron_ingot", "iron_ingot", "iron_ingot"],
        ["iron_ingot", "leather",    "iron_ingot"],
        ["iron_ingot", None,         "iron_ingot"],
    )),
    Recipe("iron_boots", 1, _r(
        ["iron_ingot", "leather",    "iron_ingot"],
        ["iron_ingot", None,         "iron_ingot"],
    )),
    Recipe("dungeon_door", 1, _r(
        ["iron_ingot", "iron_ingot"],
        ["iron_ingot", "iron_ingot"],
        ["iron_ingot", "iron_ingot"],
    )),
    # Rail — real-Minecraft shape: iron ingots fill the left and right
    # columns (6 total), a single stick sits in the center of the
    # middle row. Placed here on the ANVIL rather than the table on
    # explicit request — real vanilla Minecraft actually crafts rail at
    # a plain crafting table (the anvil there is only for repairing/
    # renaming/enchanting, never for crafting tools from scratch), but
    # this project already uses its own anvil as a dedicated "metal
    # crafting station" instead, and rail is 6/7ths iron by ingredient
    # count — squarely in that spirit, same reasoning dungeon_door right
    # above already follows despite being a door, not a tool or armor
    # piece. Yields 16, matching vanilla's real, strongly-confirmed
    # yield (one isolated source claimed a 1:1 yield, but every other
    # independent source agrees on 16 for 6 iron + 1 stick).
    Recipe("rail", 16, _r(
        ["iron_ingot", None,    "iron_ingot"],
        ["iron_ingot", "stick", "iron_ingot"],
        ["iron_ingot", None,    "iron_ingot"],
    )),

    # Cauldron — an iron pot (7 iron ingots, classic U shape like the real
    # game). It's pure metalwork, so like the rail and the metal gear it needs
    # the anvil rather than a bare crafting table. It only works when placed on
    # top of a campfire.
    Recipe("cauldron", 1, _r(
        ["iron_ingot", None,         "iron_ingot"],
        ["iron_ingot", None,         "iron_ingot"],
        ["iron_ingot", "iron_ingot", "iron_ingot"],
    )),

    # Bucket — 2 planks + 1 iron ingot in a V (planks on the sides, iron at the
    # point). Has iron in it, so it is forged at the anvil. Picks up / pours
    # water (water.py).
    Recipe("bucket", 1, _r(
        ["wood_plank", None,         "wood_plank"],
        [None,         "iron_ingot", None],
    )),

    # Arrow — an iron ingot for the head, a stick for the shaft and a feather to fly straight:
    # 1 ingot makes 4 arrows (Minecraft's flint-arrow ratio). It has iron in it, so like the
    # bucket it is forged at the ANVIL, never at a bare table.
    Recipe("arrow", 4, _r(
        ["iron_ingot"],
        ["stick"],
        ["feather"],
    )),

    # Minecart — an iron box (5 ingots in a U: the sides and the bottom) with a wooden rim and
    # floor (4 planks fill the rest of the grid). Iron, so it is forged at the ANVIL.
    Recipe("minecart", 1, _r(
        ["wood_plank", "wood_plank", "wood_plank"],
        ["iron_ingot", "wood_plank", "iron_ingot"],
        ["iron_ingot", "iron_ingot", "iron_ingot"],
    )),

    # Bell — gold-heavy, so (like the gold gear) it needs the anvil. Real
    # Minecraft's shape: 3 sticks across the top, then a gold "dome"
    # (3 ingots) over a single gold ingot clapper.
    Recipe("bell", 1, _r(
        ["stick",      "stick",      "stick"],
        ["gold_ingot", "gold_ingot", "gold_ingot"],
        [None,         "iron_ingot", None],
    )),

    # ── Gold tier ──
    Recipe("gold_sword", 1, _r(
        ["gold_ingot"],
        ["gold_ingot"],
        ["stick"],
    )),
    Recipe("gold_helmet", 1, _r(
        ["gold_ingot", "gold_ingot", "gold_ingot"],
        ["gold_ingot", "leather",    "gold_ingot"],
    )),
    Recipe("gold_chestplate", 1, _r(
        ["gold_ingot", "leather",    "gold_ingot"],
        ["gold_ingot", "gold_ingot", "gold_ingot"],
        ["gold_ingot", "gold_ingot", "gold_ingot"],
    )),
    Recipe("gold_leggings", 1, _r(
        ["gold_ingot", "gold_ingot", "gold_ingot"],
        ["gold_ingot", "leather",    "gold_ingot"],
        ["gold_ingot", None,         "gold_ingot"],
    )),
    Recipe("gold_boots", 1, _r(
        ["gold_ingot", "leather",    "gold_ingot"],
        ["gold_ingot", None,         "gold_ingot"],
    )),
]

# Item names that can only ever come out of the anvil — derived straight
# from the recipe list above so it can never drift out of sync.
ANVIL_ONLY_ITEMS: frozenset[str] = frozenset(r.output for r in CRAFTING_RECIPES_ANVIL)

# What the Crafting Table screen actually checks against: BASIC recipes
# still work in the bigger 3x3 grid (exactly like real Minecraft — the
# table's grid is a strict superset of the inventory's 2x2, not a
# separate, disjoint recipe set), PLUS the table-only wood/stone tier
# and stations.
# Lead (see nomads.py): right-click a villager or a sheep / cow with it to put them on a lead.
# 3 leather + 1 slime ball make 2 leads, from the inventory's 2x2 grid (Minecraft: string + slime ball).
CRAFTING_RECIPES_BASIC.append(Recipe("lead", 2, [["leather", "leather"], ["leather", "slime_ball"]]))
# 1 bone makes 3 bone meal (Minecraft). A composter gives it too.
CRAFTING_RECIPES_BASIC.append(Recipe("bone_meal", 3, [["bone"]]))

# Lead, string version (Minecraft's own recipe is string + slime ball): 3 string + 1 slime ball
# make 2 leads, from the 2x2 grid. The leather recipe above still works.
CRAFTING_RECIPES_BASIC.append(Recipe("lead", 2, [["string", "string"], ["string", "slime_ball"]]))

# Bow — Minecraft's shape: three sticks down the bow's wooden arc, three strings for the
# bowstring. Wood and string only (no metal), so a plain crafting table is enough.
CRAFTING_RECIPES_TABLE.append(Recipe("bow", 1, _r(
    [None,    "stick", "string"],
    ["stick", None,    "string"],
    [None,    "stick", "string"],
)))

# Bowl — Minecraft's V of planks (3 planks -> 4 bowls). Needs the table's 3-wide grid.
CRAFTING_RECIPES_TABLE.append(Recipe("bowl", 4, _r(
    ["wood_plank", None,         "wood_plank"],
    [None,         "wood_plank", None],
)))

# Bread — Minecraft's recipe: 3 wheat in a row -> 1 bread.  Needs the table's 3-wide grid.
CRAFTING_RECIPES_TABLE.append(Recipe("bread", 1, _r(
    ["wheat", "wheat", "wheat"],
)))

# Paper — 3 sugar cane in a row -> 3 paper (Minecraft). Needs a 3-wide grid.
CRAFTING_RECIPES_TABLE.append(Recipe("paper", 3, _r(
    ["sugar_cane", "sugar_cane", "sugar_cane"],
)))

# Book — 3 paper + 1 leather (Minecraft's shapeless book, laid out the obvious
# way on the table: a paper row with the leather centred underneath).
CRAFTING_RECIPES_TABLE.append(Recipe("book", 1, _r(
    ["paper", "paper", "paper"],
    [None,    "leather", None],
)))

# Enchanting table (spell tomes are made on it, see ui/enchant_ui.py).
CRAFTING_RECIPES_TABLE.append(Recipe("enchanting_table", 1, _r(
    [None,          "book",     None],
    ["gold_ingot",  "obsidian", "gold_ingot"],
    ["obsidian",    "obsidian", "obsidian"],
)))

# Bookshelf — Minecraft's shape: a 3x3 with planks on the top and bottom rows
# and a row of books in the middle.  Six planks + three books.
CRAFTING_RECIPES_TABLE.append(Recipe("bookshelf", 1, _r(
    ["wood_plank", "wood_plank", "wood_plank"],
    [None,       None,       None],
    ["wood_plank", "wood_plank", "wood_plank"],
)))

# Stews — 2x2 grid, no table needed (like Minecraft's stews).
#   Mushroom Stew    = brown mushroom + red mushroom + bowl
#   Suspicious Stew  = the same + ANY flower (one recipe per flower, so a new
#                      flower in plants.py works automatically; the recipe book
#                      shows just one row for it)
CRAFTING_RECIPES_BASIC.append(Recipe("mushroom_soup", 1, [
    ["mushroom_brown", "mushroom_red"],
    ["bowl",           None],
]))
for _flower in PLANT_CAULDRON_RECIPES:
    CRAFTING_RECIPES_BASIC.append(Recipe("suspicious_soup", 1, [
        ["mushroom_brown", "mushroom_red"],
        [_flower,          "bowl"],
    ]))

# ── Furniture (see world/furniture.py) ─────────────────────────────────────────
# Carpets and their recolours fit the 2x2 inventory grid; the table, chair, tablecloth table and
# the two thrones need a crafting table's 3x3 grid (the king's and queen's thrones are gold).
from dungeonscraft.world import furniture as _furniture
for _out, _n, _shape in _furniture.recipes():
    _rc = Recipe(_out, _n, _shape)
    (CRAFTING_RECIPES_BASIC if max(_rc.grid_size) <= 2 and _out != _furniture.ITEM_CHAIR
     else CRAFTING_RECIPES_TABLE).append(_rc)

# ── Netherfall wood works like any other wood (Minecraft: every log / plank type is interchangeable) ──
# Every recipe that needs logs ("wood") or planks ("wood_plank") gets a crimson twin that needs crimson
# stems / crimson planks instead -- the same "several recipes, one output" mechanism the suspicious soup
# uses, so matching, the recipe book, auto-fill and shift-click all work with no special cases.
# Left out on purpose: the log->planks and planks->wall recipes (they already have their own crimson
# versions, and an oak plank must never come out of a crimson stem).
NETHER_WOOD_SUBSTITUTES = {"wood": "crimson_stem", "wood_plank": "crimson_plank"}
# wood_floor is excluded too: its crimson twin must make a CRIMSON floor, not another oak floor
# (that dedicated recipe lives in CRAFTING_RECIPES_TABLE above).
_NO_NETHER_TWIN = frozenset({"wood_plank", "wood_block", "wood_floor", "crimson_plank", "crimson_wall", "fence", "door"})


def _add_nether_wood_twins(recipes: list) -> None:
    twins = []
    for r in recipes:
        if r.output in _NO_NETHER_TWIN:
            continue
        if not any(k in NETHER_WOOD_SUBSTITUTES for k in r.ingredient_counts()):
            continue
        twins.append(Recipe(r.output, r.output_count,
                            [[NETHER_WOOD_SUBSTITUTES.get(c, c) if c else c for c in row] for row in r.shape]))
    recipes.extend(twins)


for _list in (CRAFTING_RECIPES_BASIC, CRAFTING_RECIPES_TABLE, CRAFTING_RECIPES_ANVIL):
    _add_nether_wood_twins(_list)
# Nether rock crafts everything rock does (stone tools, furnace, lever).
for _list in (CRAFTING_RECIPES_BASIC, CRAFTING_RECIPES_TABLE, CRAFTING_RECIPES_ANVIL):
    _list.extend([Recipe(r.output, r.output_count,
                         [["nether_rock" if c == "rock" else c for c in row] for row in r.shape])
                  for r in _list if "rock" in r.ingredient_counts()])

CRAFTING_RECIPES_TABLE_FULL: list[Recipe] = CRAFTING_RECIPES_BASIC + CRAFTING_RECIPES_TABLE


def _shape_matches_grid(shape: list[list], grid: list[list]) -> bool:
    """
    True if `shape` appears in `grid` at some offset, with everything
    else in the grid empty. `grid` is a 2D list (rows of item names or
    None) representing exactly what's currently placed in the crafting
    grid — same convention as `shape`.
    """
    grid_h = len(grid)
    grid_w = len(grid[0]) if grid_h else 0
    shape_h = len(shape)
    shape_w = max((len(r) for r in shape), default=0)

    if shape_h > grid_h or shape_w > grid_w:
        return False

    for off_y in range(grid_h - shape_h + 1):
        for off_x in range(grid_w - shape_w + 1):
            if _matches_at(shape, grid, off_x, off_y, grid_w, grid_h):
                return True
    return False


def _matches_at(shape, grid, off_x, off_y, grid_w, grid_h) -> bool:
    shape_h = len(shape)
    shape_w = max((len(r) for r in shape), default=0)

    for gy in range(grid_h):
        for gx in range(grid_w):
            in_shape_y = off_y <= gy < off_y + shape_h
            in_shape_x = off_x <= gx < off_x + shape_w
            shape_cell = None
            if in_shape_y and in_shape_x:
                row = shape[gy - off_y]
                sx = gx - off_x
                shape_cell = row[sx] if sx < len(row) else None
            grid_cell = grid[gy][gx]
            if shape_cell != grid_cell:
                return False
    return True


def find_matching_recipe(grid: list[list], recipes: list[Recipe]) -> Recipe | None:
    """Return the first recipe whose shape matches the current grid
    contents exactly (extra filled cells outside the shape = no match,
    same as real Minecraft crafting)."""
    for recipe in recipes:
        if _shape_matches_grid(recipe.shape, grid):
            return recipe
    return None


def find_matching_recipe_and_offset(
    grid: list[list], recipes: list[Recipe]
) -> tuple[Recipe | None, tuple[int, int] | None]:
    """
    Same match as find_matching_recipe, but also returns the (off_x, off_y)
    the shape matched at within the grid — needed to know exactly which
    cells to consume one item from when the player takes the crafted
    result (the shape can be placed anywhere in a larger grid).
    """
    for recipe in recipes:
        shape = recipe.shape
        grid_h = len(grid)
        grid_w = len(grid[0]) if grid_h else 0
        shape_h = len(shape)
        shape_w = max((len(r) for r in shape), default=0)
        if shape_h > grid_h or shape_w > grid_w:
            continue
        for off_y in range(grid_h - shape_h + 1):
            for off_x in range(grid_w - shape_w + 1):
                if _matches_at(shape, grid, off_x, off_y, grid_w, grid_h):
                    return recipe, (off_x, off_y)
    return None, None


def grid_names_2d(flat_grid: list, size: int) -> list:
    """Flat row-major (name,count)|None slot list -> 2D list of item
    names (or None), the shape-matching format find_matching_recipe*
    above expects. Used by both the player's own always-available basic
    craft grid (see inventory.Inventory) and every world-object crafting
    station's grid (table, anvil — see game_panel._handle_station_click)
    — this needs no state beyond the grid list itself, so it's a plain
    function here rather than living on either of those two classes."""
    return [
        [(flat_grid[r * size + c][0] if flat_grid[r * size + c] else None)
         for c in range(size)]
        for r in range(size)
    ]


def craft_preview(flat_grid: list, size: int, recipes: list):
    """Return (item_name, count) currently matched by the grid
    contents, or None — used to draw the output-slot preview without
    consuming anything. Same "no owning class" reasoning as
    grid_names_2d above."""
    grid2d = grid_names_2d(flat_grid, size)
    recipe = find_matching_recipe(grid2d, recipes)
    if recipe is None:
        return None
    return (recipe.output, recipe.output_count)


def craft_consume(flat_grid: list, size: int, recipes: list):
    """If the grid currently matches a recipe, consume exactly one set
    of its ingredients from the grid (in place) and return the crafted
    (item_name, count). Returns None if nothing matches. Same "no
    owning class" reasoning as grid_names_2d above."""
    grid2d = grid_names_2d(flat_grid, size)
    recipe, offset = find_matching_recipe_and_offset(grid2d, recipes)
    if recipe is None:
        return None
    off_x, off_y = offset
    for sy, row in enumerate(recipe.shape):
        for sx, cell in enumerate(row):
            if cell is None:
                continue
            idx = (off_y + sy) * size + (off_x + sx)
            slot = flat_grid[idx]
            if slot is None:
                return None  # shouldn't happen — grid changed mid-match
            new_count = slot[1] - 1
            flat_grid[idx] = (slot[0], new_count) if new_count > 0 else None
    return (recipe.output, recipe.output_count)


# ══════════════════════════════════════════════════════════════════════
# Recipe book (Minecraft-style crafting-table/anvil catalog)
# ══════════════════════════════════════════════════════════════════════
#
# Everything below here supports the recipe book UI and its "unlock by
# possession" mechanic — see game_panel._check_recipe_unlocks and
# game_panel.draw_recipe_book / _draw_recipe_book_toast for the
# consuming side. Kept in this file rather than game_panel.py because
# it's pure data/lookup logic about recipes themselves, same reasoning
# as grid_names_2d/craft_preview/craft_consume above already being
# plain functions here instead of methods on GamePanel.

# Real Minecraft's own recipe-book tabs are "All / Tools+Weapons+Armor /
# Building / Food+Misc / Redstone" — this game has no redstone
# equivalent and only two edible items total (nowhere near enough for
# their own tab), so the split below is the closest sensible mapping
# onto what this game's ~38 recipes actually are, not a verbatim copy
# of a list Minecraft uses for a much larger item set. "All" is added
# separately by the UI itself (see BOOK_CATEGORIES) rather than stored
# per-recipe here, since every recipe belongs to "All" by definition —
# storing that on each entry would just be repetition.
RECIPE_CATEGORY: dict[str, str] = {
    # ── Tools & Weapons ──
    "wood_sword": "tools", "wood_pickaxe": "tools",
    "stone_sword": "tools", "stone_pickaxe": "tools", "stone_axe": "tools",
    "stone_hoe": "tools",
    "iron_sword": "tools", "iron_pickaxe": "tools", "iron_axe": "tools",
    "iron_hoe": "tools", "iron_shovel": "tools",
    "gold_sword": "tools",
    # ── Armor ──
    "iron_helmet": "armor", "iron_chestplate": "armor",
    "iron_leggings": "armor", "iron_boots": "armor",
    "gold_helmet": "armor", "gold_chestplate": "armor",
    "gold_leggings": "armor", "gold_boots": "armor",
    # ── Building ──
    "stick": "building", "wood_plank": "building", "stone": "building",
    "smooth_stone": "building",
    "wood_block": "building", "wood_floor": "building",
    "crimson_stem": "building", "crimson_plank": "building", "crimson_wall": "building", "nether_rock": "building", "fortress_wall": "building",
    "netherrack": "building", "nylium": "building", "soul_sand": "building", "basalt": "building",
    "nether_brick_floor": "building", "crimson_floor": "building",
    "stone_floor": "building", "door": "building", "dungeon_door": "building",
    "fence": "building",
    "stone_fence": "building",
    "smooth_stone_fence": "building",
    "crimson_fence": "building",
    "crimson_door": "building",
    "fortress_door": "building",
    "fortress_fence": "building",
    "smooth_nether_rock": "building",
    "smooth_nether_fence": "building",
    "rail": "building",
    # ── Furniture & Utility (everything else — stations, light,
    #    storage, and decor) ──
    "torch": "furniture", "crafting_table": "furniture",
    "furnace": "furniture", "chest": "furniture", "lever": "furniture",
    "campfire": "furniture", "anvil": "furniture", "bed": "furniture",
    "cauldron": "furniture", "composter": "furniture", "lectern": "furniture",
    "empty_bottle": "building",
    "bucket": "tools",
    "bow": "tools", "arrow": "tools", "minecart": "tools",
    "sign": "furniture",
    "bell": "furniture",
    "paper": "building",
    "book": "furniture",
    "fire_tome": "tools", "heal_tome": "tools", "frost_tome": "tools", "storm_tome": "tools", "shadow_tome": "tools",
    "light_tome": "tools", "arcane_tome": "tools",
    "enchanting_table": "furniture",
    "bookshelf": "furniture",
    # ── Food & kitchen ──
    "bowl": "food", "mushroom_soup": "food", "suspicious_soup": "food",
    "bread": "food",
}

RECIPE_CATEGORY.update({_it: "furniture" for _it in _furniture.ALL_ITEMS})

# Display order and labels for the book's tab strip. "all" is
# synthesized by the UI (every recipe matches it) rather than listed as
# its own RECIPE_CATEGORY value — see that dict's comment above.
BOOK_CATEGORIES: list[tuple[str, str]] = [
    ("all", "All"),
    ("tools", "Tools"),
    ("armor", "Armor"),
    ("building", "Building"),
    ("furniture", "Furniture"),
    ("food", "Food"),
]


def all_book_recipes() -> list[Recipe]:
    """Every recipe the book can ever show, table and anvil combined,
    output-name deduplicated (TABLE_FULL already has no overlap with
    ANVIL — different tiers of the same tool live on different
    stations — but de-duplicating defensively here means this stays
    correct even if that ever changes, without the book needing its own
    separate awareness of which station a recipe belongs to)."""
    seen = set()
    combined = []
    for r in CRAFTING_RECIPES_TABLE_FULL + CRAFTING_RECIPES_ANVIL:
        if r.output not in seen:
            seen.add(r.output)
            combined.append(r)
    return combined


def all_recipe_variants() -> list[Recipe]:
    """Like all_book_recipes() but WITHOUT de-duplicating by output: every variant of every recipe
    (oak and crimson versions, one stew per flower...).  Used by the unlock check, which must notice
    that owning only crimson planks is enough to unlock the crafting table."""
    return CRAFTING_RECIPES_TABLE_FULL + CRAFTING_RECIPES_ANVIL


def recipe_by_output(output: str) -> Recipe | None:
    """Look up a single recipe by its result item name — used when the
    book needs to fetch one specific recipe's shape (e.g. the player
    clicked it) rather than the whole list. Recipe output names are
    unique within a station's own list by construction (each item has
    exactly one recipe), and all_book_recipes() above already
    deduplicates across stations, so a simple linear scan over that
    same deduplicated list is correct and, at 38 total recipes, cheap
    enough to not need a cached dict rebuilt on every recipe-list
    change."""
    for r in all_book_recipes():
        if r.output == output:
            return r
    return None