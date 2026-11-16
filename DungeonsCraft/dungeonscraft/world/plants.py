"""
plants.py
---------
Mushrooms and flowers: the small, walk-through ground plants.

The Tiles1 sheet packs several varieties into a single 16x16 cell:

  Mushrooms (c16,r6): 2 varieties, one above the other
      top    -> dull red-brown cap   ("Brown Mushroom")
      bottom -> bright red cap       ("Red Mushroom")
  Flowers   (c17,r6): 4 varieties, one per 8x8 quadrant
      top-left     -> small yellow   ("Dandelion")
      top-right    -> big orange     ("Marigold")
      bottom-left  -> blue           ("Cornflower")
      bottom-right -> red            ("Poppy")

Each variety becomes its own object symbol, its own breakable kind, and its
own inventory item. The sprite is cut out of its quadrant and drawn as a
little patch (2-3 copies) in a fresh 16x16 tile, so it reads as a tuft of
flowers rather than one lonely pixel cluster in a corner.

Everything about plants lives here so the rest of the game only needs a few
one-line hooks:
  object_registry -> build_plant_images()
  breakables      -> PLANT_KIND_BY_SYMBOL / PLANT_HP / PLANT_DROPS
  particles       -> PLANT_PARTICLE_COLORS
  ui              -> plant_icon_16()
  game_panel      -> can_plant(), eating, spawn on break
  world_state     -> scatter_plants(), scatter_sugar_cane()
  crafting        -> PLANT_CAULDRON_RECIPES
"""

from __future__ import annotations

import pygame

_CELL = 16

# ── Variety table ───────────────────────────────────────────────────────
# symbol -> definition. `rect` is the sub-area of the sheet cell the sprite
# lives in. `centers` are where copies of the sprite are drawn inside the
# new 16x16 tile (pixel centres, chosen so copies never overlap).
_SMALL_PATCH = [(4, 11), (11, 8), (7, 4)]
_BIG_PATCH = [(4, 10), (11, 5)]

PLANTS: dict[str, dict] = {
    # ── Mushrooms ──────────────────────────────────────────────────────
    "m1": dict(item="mushroom_brown", name="Brown Mushroom", group="mushroom",
               cell=(16, 6), rect=(0, 0, 16, 8), centers=_SMALL_PATCH,
               colors=[(165, 60, 60), (205, 115, 105)],
               hint="RMB: Place (cook into Stew to eat)"),
    "m2": dict(item="mushroom_red", name="Red Mushroom", group="mushroom",
               cell=(16, 6), rect=(0, 8, 16, 8), centers=_SMALL_PATCH,
               colors=[(200, 10, 10), (240, 60, 60)],
               hint="RMB: Place (cook into Stew to eat)"),
    # ── Flowers ────────────────────────────────────────────────────────
    "f1": dict(item="flower_dandelion", name="Dandelion", group="flower",
               cell=(17, 6), rect=(0, 0, 8, 8), centers=_SMALL_PATCH,
               colors=[(250, 205, 20), (255, 235, 70)],
               hint="RMB: Place | Brews Healing"),
    "f2": dict(item="flower_marigold", name="Marigold", group="flower",
               cell=(17, 6), rect=(8, 0, 8, 8), centers=_BIG_PATCH,
               colors=[(230, 140, 10), (250, 205, 25)],
               hint="RMB: Place | Brews Swiftness"),
    "f3": dict(item="flower_cornflower", name="Cornflower", group="flower",
               cell=(17, 6), rect=(0, 8, 8, 8), centers=_SMALL_PATCH,
               colors=[(20, 170, 210), (225, 235, 70)],
               hint="RMB: Place | Brews Night Vision"),
    "f4": dict(item="flower_poppy", name="Poppy", group="flower",
               cell=(17, 6), rect=(8, 8, 8, 8), centers=_SMALL_PATCH,
               colors=[(240, 75, 95), (240, 240, 70)],
               hint="RMB: Place | Brews Strength"),
}

PLANT_SYMBOLS: frozenset[str] = frozenset(PLANTS)

# Lookups the other modules use ------------------------------------------
PLANT_ITEM_TO_SYMBOL: dict[str, str] = {d["item"]: s for s, d in PLANTS.items()}
PLANT_ITEMS: frozenset[str] = frozenset(PLANT_ITEM_TO_SYMBOL)
PLANT_ITEM_NAMES: dict[str, str] = {d["item"]: d["name"] for d in PLANTS.values()}
PLANT_ITEM_HINTS: dict[str, str] = {d["item"]: d["hint"] for d in PLANTS.values()}

# Breakables (kind == item name, which keeps everything easy to follow).
PLANT_KIND_BY_SYMBOL: dict[str, str] = {s: d["item"] for s, d in PLANTS.items()}
PLANT_HP: dict[str, int] = {d["item"]: 1 for d in PLANTS.values()}   # one hit, like Minecraft
PLANT_DROPS: dict[str, tuple[str, int]] = {d["item"]: (d["item"], 1) for d in PLANTS.values()}
PLANT_PARTICLE_COLORS: dict[str, list[tuple[int, int, int]]] = {
    d["item"]: d["colors"] for d in PLANTS.values()
}

# Cauldron ingredients: flower -> (potion item, brew seconds). These reuse the
# existing potions, so no new effect code is needed.
PLANT_CAULDRON_RECIPES: dict[str, tuple[str, float]] = {
    "flower_dandelion":  ("potion",          12.0),   # Healing
    "flower_marigold":   ("potion_speed",    14.0),   # Swiftness
    "flower_cornflower": ("potion_night",    14.0),   # Night Vision
    "flower_poppy":      ("potion_strength", 14.0),   # Strength
}

# ── Eating ──────────────────────────────────────────────────────────────
# Mushrooms can NOT be eaten raw: plant them, or cook them into Mushroom Stew
# (see crafting.py). There is deliberately no mushroom-food table any more.


def is_plant_item(name: str | None) -> bool:
    return name in PLANT_ITEMS


def can_plant(item_name: str, ground_char: str, depth: int) -> bool:
    """Where may this item be placed?
    Flowers: overworld grass or dirt only (they need daylight).
    Mushrooms: grass or dirt at ANY depth -- they love dark caves too."""
    d = PLANTS.get(PLANT_ITEM_TO_SYMBOL.get(item_name, ""))
    if d is None:
        return False
    if ground_char not in (".", "M"):
        return False
    if d["group"] == "flower" and depth != 0:
        return False
    return True


# ── Sprite building ─────────────────────────────────────────────────────

def _cut_sprite(sheet: pygame.Surface, d: dict) -> pygame.Surface | None:
    """Cut the variety's sprite out of its cell, trimmed to its pixels."""
    col, row = d["cell"]
    rx, ry, rw, rh = d["rect"]
    region = pygame.Surface((rw, rh), pygame.SRCALPHA)
    region.blit(sheet, (0, 0), pygame.Rect(col * _CELL + rx, row * _CELL + ry, rw, rh))
    bbox = region.get_bounding_rect()
    if bbox.w == 0 or bbox.h == 0:
        return None
    sprite = pygame.Surface(bbox.size, pygame.SRCALPHA)
    sprite.blit(region, (0, 0), bbox)
    return sprite


def plant_icon_16(sheet: pygame.Surface | None, symbol: str) -> pygame.Surface:
    """A native-resolution 16x16 tile: a small patch of the variety."""
    tile = pygame.Surface((_CELL, _CELL), pygame.SRCALPHA)
    d = PLANTS.get(symbol)
    if d is None or sheet is None:
        return tile
    sprite = _cut_sprite(sheet, d)
    if sprite is None:
        return tile
    w, h = sprite.get_size()
    for cx, cy in d["centers"]:
        x = max(0, min(_CELL - w, cx - w // 2))
        y = max(0, min(_CELL - h, cy - h // 2))
        tile.blit(sprite, (x, y))
    return tile


def plant_icon_for_item(sheet: pygame.Surface | None, item_name: str) -> pygame.Surface | None:
    """16x16 icon for an inventory/ground item, or None if not a plant item."""
    symbol = PLANT_ITEM_TO_SYMBOL.get(item_name)
    if symbol is None:
        return None
    return plant_icon_16(sheet, symbol)


def build_plant_images(sheet: pygame.Surface | None, tile_px: int) -> dict[str, pygame.Surface]:
    """symbol -> world image, scaled to tile_px. Used by ObjectRegistry."""
    out: dict[str, pygame.Surface] = {}
    for symbol in PLANTS:
        img = plant_icon_16(sheet, symbol)
        if tile_px != _CELL:
            img = pygame.transform.scale(img, (tile_px, tile_px))
        out[symbol] = img
    return out


# ── World generation ────────────────────────────────────────────────────
# Natural mushroom rarity (raise these for more, lower for fewer).
MUSHROOM_TREE_CHANCE = 0.025   # overworld: chance per tree to grow one beside it
CAVE_SPREAD_WALL = 0.40        # cave cluster: fill chance on wall-hugging tiles
CAVE_SPREAD_OPEN = 0.10        # cave cluster: fill chance on open floor

def scatter_plants(rows: list[str], objects: dict, rng,
                   skip_rect: tuple[int, int, int, int] | None = None) -> None:
    """
    Sprinkle flowers and mushrooms over a freshly generated overworld chunk.
    Mutates `objects` in place. Only touches empty grass ("."); never roads,
    sand, water, walls or tiles that already hold an object.

    Flowers grow in same-colour meadows (one variety per patch, occasionally
    a second one mixed in). Mushrooms grow in the shade: next to trees, with
    the dull brown one common and the poisonous red one rarer.
    """
    h = len(rows)
    w = len(rows[0]) if h else 0
    if w < 6 or h < 6:
        return

    def free(x: int, y: int) -> bool:
        if not (1 <= x < w - 1 and 1 <= y < h - 1):
            return False
        if rows[y][x] != "." or (x, y) in objects:
            return False
        if skip_rect is not None:
            x0, y0, x1, y1 = skip_rect
            if x0 - 1 <= x <= x1 + 1 and y0 - 1 <= y <= y1 + 1:
                return False
        return True

    # Flower meadows: 0-3 patches per chunk
    flower_syms = [s for s, d in PLANTS.items() if d["group"] == "flower"]
    for _ in range(rng.randint(0, 3)):
        cx, cy = rng.randint(3, w - 4), rng.randint(3, h - 4)
        radius = rng.randint(2, 4)
        main = rng.choice(flower_syms)
        other = rng.choice(flower_syms)
        for y in range(cy - radius, cy + radius + 1):
            for x in range(cx - radius, cx + radius + 1):
                if (x - cx) ** 2 + (y - cy) ** 2 > radius * radius:
                    continue
                if free(x, y) and rng.chance(0.30):
                    objects[(x, y)] = other if rng.chance(0.15) else main

    # A few lone flowers in open grass
    for _ in range(rng.randint(2, 7)):
        x, y = rng.randint(1, w - 2), rng.randint(1, h - 2)
        if free(x, y):
            objects[(x, y)] = rng.choice(flower_syms)

    # Mushrooms: beside trees
    trees = [p for p, s in list(objects.items()) if s == "T"]
    for (tx, ty) in trees:
        if not rng.chance(MUSHROOM_TREE_CHANCE):
            continue
        dx, dy = rng.choice([(-1, 0), (1, 0), (0, -1), (0, 1), (-1, 1), (1, 1)])
        x, y = tx + dx, ty + dy
        if free(x, y):
            objects[(x, y)] = "m2" if rng.chance(0.30) else "m1"


def scatter_sugar_cane(rows: list[str], objects: dict, rng,
                       skip_rect: tuple[int, int, int, int] | None = None) -> None:
    """
    Sprinkle wild sugar cane along the edge of fresh water in an overworld
    chunk. Mutates `objects` in place.

    Like Minecraft, cane only grows on grass, dirt or sand that directly
    touches water (here: a "~" water source tile). It grows in short clumps
    of 1-3 stalks, and each stalk is generated either fully grown ("Sc2") or
    still short ("Sc1", which the normal growth timer then finishes).
    """
    h = len(rows)
    w = len(rows[0]) if h else 0
    if w < 6 or h < 6:
        return

    def water_near(x: int, y: int) -> bool:
        return any(0 <= x + dx < w and 0 <= y + dy < h and rows[y + dy][x + dx] == "~"
                   for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)))

    def free(x: int, y: int) -> bool:
        if not (1 <= x < w - 1 and 1 <= y < h - 1):
            return False
        if rows[y][x] not in (".", "M", "x") or (x, y) in objects:
            return False
        if skip_rect is not None:
            x0, y0, x1, y1 = skip_rect
            if x0 - 1 <= x <= x1 + 1 and y0 - 1 <= y <= y1 + 1:
                return False
        return water_near(x, y)

    candidates = [(x, y) for y in range(1, h - 1) for x in range(1, w - 1) if free(x, y)]
    if not candidates:
        return

    # A couple of clumps per chunk at most -- cane should read as a shoreline
    # find, not a wall of greenery everywhere water touches land.
    for _ in range(rng.randint(0, 3)):
        if not candidates:
            break
        sx, sy = rng.choice(candidates)
        for i in range(rng.randint(1, 3)):
            x = sx + i
            if free(x, sy):
                objects[(x, sy)] = "Sc2" if rng.chance(0.55) else "Sc1"


def scatter_cave_mushrooms(rows: list[str], objects: dict, rng, depth: int) -> None:
    """
    Grow mushroom clusters on dungeon floors (depth 1 = dungeon, 2 = deep).
    Mutates `objects` in place. Only touches plain dirt floor ("M"), so the
    wood-floored house and stone-floored stronghold rooms stay clean, and
    never touches tiles that already hold an object (stairs, rails, chests).

    Mushrooms cluster in dark corners: each cluster is seeded on a floor tile
    that touches a wall, then spreads a couple of tiles around it.
      Dungeon: mostly the poisonous Red Mushroom, with the odd safe Brown one.
      Deep:    Red only (nothing safe to eat down there).
    """
    h = len(rows)
    w = len(rows[0]) if h else 0
    if w < 6 or h < 6:
        return

    def floor(x: int, y: int) -> bool:
        return 1 <= x < w - 1 and 1 <= y < h - 1 and rows[y][x] == "M"

    def near_stair(x: int, y: int) -> bool:
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if objects.get((x + dx, y + dy)) in ("u", "d"):
                    return True
        return False

    def open_tile(x: int, y: int) -> bool:
        return floor(x, y) and (x, y) not in objects and not near_stair(x, y)

    def touches_wall(x: int, y: int) -> bool:
        return any(rows[y + dy][x + dx] == "#"
                   for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)))

    corners = [(x, y) for y in range(1, h - 1) for x in range(1, w - 1)
               if open_tile(x, y) and touches_wall(x, y)]
    if not corners:
        return

    brown_chance = 0.20 if depth == 1 else 0.0
    n_clusters = rng.randint(0, 1) if depth == 1 else rng.randint(0, 2)
    for _ in range(n_clusters):
        cx, cy = rng.choice(corners)
        # one variety per cluster, like the flower meadows
        sym = "m1" if rng.chance(brown_chance) else "m2"
        for y in range(cy - 2, cy + 3):
            for x in range(cx - 2, cx + 3):
                if (x - cx) ** 2 + (y - cy) ** 2 > 4 or not open_tile(x, y):
                    continue
                # always seed the centre; spread thins out and favours walls
                p = 1.0 if (x, y) == (cx, cy) else (CAVE_SPREAD_WALL if touches_wall(x, y) else CAVE_SPREAD_OPEN)
                if rng.chance(p):
                    objects[(x, y)] = sym


# ── Mushroom spreading (for farms) ──────────────────────────────────────
# Stateless: every MUSHROOM_SPREAD_INTERVAL_S the game samples a few random
# loaded mushrooms; each has a small chance to copy itself onto a free
# neighbouring grass/dirt tile. Spreading is blocked when the area is crowded,
# which is what keeps it from ever covering the map:
#   * local cap  - at most MUSHROOM_LOCAL_CAP mushrooms in the (2R+1)^2 box
#                  around the parent (Minecraft uses 5 in 9x9; a 7x7 box with 10
#                  gives a better farm yield and was tested not to creep outward)
#   * global cap - at most MUSHROOM_GLOBAL_CAP mushrooms in the loaded area
# Tune the numbers here; nothing else needs to change.
MUSHROOM_SYMBOLS: frozenset[str] = frozenset(s for s, d in PLANTS.items()
                                             if d["group"] == "mushroom")
MUSHROOM_SPREAD_INTERVAL_S = 20.0  # seconds between spread rolls (was 2.0 -- far too fast)
MUSHROOM_SPREAD_SAMPLES = 1        # mushrooms sampled per roll (was 3)
MUSHROOM_SPREAD_CHANCE = 0.08      # chance a sampled mushroom tries to spread (was 0.20)
MUSHROOM_LOCAL_RADIUS = 3          # 7x7 box
MUSHROOM_LOCAL_CAP = 5           # max mushrooms inside that box (was 10)
MUSHROOM_GLOBAL_CAP = 40          # max mushrooms in all loaded chunks (was 150)


def try_spread_mushroom(rows: list[str], objects: dict, depth: int, rng) -> tuple[int, int] | None:
    """One spread roll. `rng` is any object with .sample/.random/.choice
    (python's `random` module works). Returns the new tile or None."""
    mush = [p for p, s in objects.items() if s in MUSHROOM_SYMBOLS]
    if not mush or len(mush) >= MUSHROOM_GLOBAL_CAP:
        return None
    mush_set = set(mush)
    h = len(rows)
    w = len(rows[0]) if h else 0
    picks = rng.sample(mush, min(MUSHROOM_SPREAD_SAMPLES, len(mush)))
    for (px, py) in picks:
        if rng.random() > MUSHROOM_SPREAD_CHANCE:
            continue
        r = MUSHROOM_LOCAL_RADIUS
        crowd = sum(1 for (mx, my) in mush_set
                    if abs(mx - px) <= r and abs(my - py) <= r)
        if crowd >= MUSHROOM_LOCAL_CAP:
            continue          # too crowded -> this is the cap in action
        item = PLANTS[objects[(px, py)]]["item"]
        spots = []
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                x, y = px + dx, py + dy
                if (dx or dy) and 0 <= x < w and 0 <= y < h \
                        and (x, y) not in objects \
                        and can_plant(item, rows[y][x], depth):
                    spots.append((x, y))
        if spots:
            tile = rng.choice(spots)
            objects[tile] = objects[(px, py)]   # same variety as the parent
            return tile
    return None