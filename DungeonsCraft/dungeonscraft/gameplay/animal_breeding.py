"""
animal_breeding.py
------------------
Minecraft-style breeding and the wheat "magnet" for the passive animals
(sheep and cows -- everything in GamePanel.sheep).

  * LURE      holding WHEAT makes animals within LURE_RANGE_TILES walk up to you.
  * FEED      right-click an adult with wheat: it goes "in love" for LOVE_SECONDS
              (hearts) and uses one wheat.  Right-click a baby: it grows up faster.
  * MATE      two in-love animals of the SAME kind walk to each other; when they
              touch, a baby appears between them and both go on a
              BREED_COOLDOWN_S cooldown (they can't be fed / bred meanwhile).
  * GROW UP   a baby is smaller, gives no loot or milk, and becomes an adult after
              BABY_GROW_S.

The animals' own state (baby_t / love_t / breed_cd / seek_pos) lives on
entities.animal.Animal; this module only holds the rules, as plain functions
over a list of animals, so they can be tested without booting the game.
GamePanel calls prepare() before it updates the animals each frame, resolve()
after, and feed() when the player right-clicks an animal with wheat.
"""

from __future__ import annotations

import math

FOOD = "wheat"                 # what sheep and cows eat (Animal.BREED_FOOD default)
FOODS = frozenset({"wheat", "wheat_seeds"})   # every item some animal takes (chickens: seeds)

LOVE_SECONDS = 30.0            # how long a fed animal looks for a mate
BREED_COOLDOWN_S = 300.0       # 5 min before a parent can be fed / bred again
BABY_GROW_S = 1200.0           # 20 min from baby to adult
BABY_FEED_SPEEDUP = 0.10       # feeding a baby removes this fraction of its remaining time

LURE_RANGE_TILES = 8.0         # animals this close notice you holding wheat
LURE_STOP_TILES = 1.4          # ...and stop this close to you
PARTNER_RANGE_TILES = 10.0     # an in-love animal looks for a mate this far away
PARTNER_STOP_TILES = 0.7       # walk right up to the mate (must be < MATE_DISTANCE_TILES)
MATE_DISTANCE_TILES = 1.1      # centres this close = they mate
FEED_REACH_TILES = 2.5         # how close you must be to feed one
BREED_POPULATION_CAP = 30      # no new babies while this many animals are loaded
HEART_INTERVAL_S = 0.9         # a love heart drifts up from every in-love animal this often


def _dist_tiles(a, b, ts: int) -> float:
    return math.hypot(a.rect.centerx - b.rect.centerx,
                      a.rect.centery - b.rect.centery) / max(1, ts)


def _alive(a) -> bool:
    return not a.is_dying() and not a.is_dead()


def food_of(a) -> str:
    """The item animal `a` is lured by / bred with."""
    return getattr(a, "BREED_FOOD", FOOD)


def is_food(item_name) -> bool:
    """True for any item that some animal eats (cheap pre-check before looking for an animal)."""
    return item_name in FOODS


def accepts(a, item_name) -> bool:
    """Does animal `a` eat `item_name`?  (Chickens: wheat seeds. Sheep / cows: wheat.)"""
    return item_name is not None and item_name == food_of(a)


def can_enter_love(a) -> bool:
    return (_alive(a) and not a.is_baby and a.love_t <= 0 and a.breed_cd <= 0)


def feed(a) -> str | None:
    """Feed one wheat to animal `a`.  Returns "love" (adult now in love), "grow"
    (baby sped up) or None (nothing happened -- the wheat must NOT be used up)."""
    if not _alive(a):
        return None
    if a.is_baby:
        a.baby_t = max(0.5, a.baby_t * (1.0 - BABY_FEED_SPEEDUP))
        return "grow"
    if not can_enter_love(a):
        return None
    a.love_t = LOVE_SECONDS
    return "love"


def _same_kind(a, b) -> bool:
    return a.SPECIES == b.SPECIES


def _nearest_mate(a, animals, ts: int):
    best, best_d = None, PARTNER_RANGE_TILES
    for b in animals:
        if b is a or not _alive(b) or b.is_baby or b.love_t <= 0 or not _same_kind(a, b):
            continue
        d = _dist_tiles(a, b, ts)
        if d <= best_d:
            best, best_d = b, d
    return best


def prepare(animals, player_center, holding_food, ts: int) -> None:
    """Before the animals update: decide where each one wants to walk this frame
    (its mate, or the player holding its food) by setting `seek_pos`.

    `holding_food` is the NAME of the item in hand (each animal only follows its own food), or
    a plain bool meaning "holding the food of every animal"."""
    px, py = player_center
    for a in animals:
        a.seek_pos = None
        if not _alive(a) or a.leashed:
            continue
        if not a.is_baby and a.love_t > 0:
            mate = _nearest_mate(a, animals, ts)
            if mate is not None:
                a.seek_pos = mate.rect.center
                a.seek_stop_tiles = PARTNER_STOP_TILES
                continue
        lured = (accepts(a, holding_food) if isinstance(holding_food, str) else bool(holding_food))
        if lured:
            d = math.hypot(a.rect.centerx - px, a.rect.centery - py) / max(1, ts)
            if d <= LURE_RANGE_TILES:
                a.seek_pos = (px, py)
                a.seek_stop_tiles = LURE_STOP_TILES


def resolve(animals, ts: int, dt: float, particles=None, population_cap: int = BREED_POPULATION_CAP):
    """After the animals update: pair up in-love animals that are touching.  Returns
    [(parent_a, parent_b), ...] -- one tuple per baby to create.  Both parents leave
    love mode and start their cooldown.  Also drifts love hearts off every in-love
    animal when `particles` (anything with spawn_hearts) is given."""
    if particles is not None:
        for a in animals:
            if a.love_t > 0 and _alive(a):
                a._heart_t = getattr(a, "_heart_t", 0.0) - dt
                if a._heart_t <= 0:
                    a._heart_t = HEART_INTERVAL_S
                    particles.spawn_hearts(a.rect.centerx, a.rect.top, 1)

    births = []
    if len(animals) >= population_cap:
        return births
    used = set()
    lovers = [a for a in animals if a.love_t > 0 and _alive(a) and not a.is_baby]
    for i, a in enumerate(lovers):
        if id(a) in used:
            continue
        for b in lovers[i + 1:]:
            if id(b) in used or not _same_kind(a, b):
                continue
            if _dist_tiles(a, b, ts) <= MATE_DISTANCE_TILES:
                used.add(id(a))
                used.add(id(b))
                for p in (a, b):
                    p.love_t = 0.0
                    p.breed_cd = BREED_COOLDOWN_S
                births.append((a, b))
                break
    return births


def make_baby_like(parent, mate):
    """Create the baby of `parent` and `mate`: same kind, standing between them."""
    cls = type(parent)                     # a Sheep makes a Sheep, a Cow makes a Cow
    baby = cls((0, 0), parent.tile_size, parent.assets_dir, scale=parent.scale)
    baby.make_baby(BABY_GROW_S)
    baby.spawn_dry_check = False          # its parents stand on dry ground
    mid = ((parent.rect.centerx + mate.rect.centerx) // 2,
           (parent.rect.centery + mate.rect.centery) // 2)
    baby.rect.center = mid
    baby.pos.update(baby.rect.topleft)
    baby._world_px, baby._world_py = float(baby.pos.x), float(baby.pos.y)
    return baby