"""Structure spacing, wall-mounted torches, and wild sugar cane."""
import itertools

import pytest

from dungeonscraft.worldgen.dungeon_generator import (
    MINE_SPACING,
    STRONGHOLD_SPACING,
    _SALT_MINESHAFT,
    _SALT_STRONGHOLD,
    _structure_slot,
    generate_dungeon_chunk,
)
from dungeonscraft.worldgen.seed_generator import SeededRNG


@pytest.mark.parametrize("salt,radius", [
    (_SALT_MINESHAFT, MINE_SPACING),
    (_SALT_STRONGHOLD, STRONGHOLD_SPACING),
])
def test_structure_anchors_are_spaced(salt, radius):
    """No two chunks inside each other's spacing window may both win the hash."""
    anchors = [(x, y) for y in range(-10, 11) for x in range(-10, 11)
               if _structure_slot(x, y, 2024, salt, radius)]
    assert anchors
    for a, b in itertools.combinations(anchors, 2):
        assert max(abs(a[0] - b[0]), abs(a[1] - b[1])) > radius


def test_every_mineshaft_has_a_minecart_on_its_rails():
    """A mineshaft leaves one rideable minecart on its main rail line by default."""
    from dungeonscraft.world.object_registry import RAIL_SYMBOLS

    shafts = carts = 0
    for cx in range(-12, 13):
        for cy in range(-12, 13):
            chunk = generate_dungeon_chunk(SeededRNG(f"dungeon{cx}_{cy}"), cx, cy, world_seed=777)
            if not chunk.cart_placements:
                continue
            shafts += 1
            carts += len(chunk.cart_placements)
            for (x, y) in chunk.cart_placements:
                assert chunk.objects.get((x, y)) in RAIL_SYMBOLS, "cart is not on a rail"
                assert chunk.rows[y][x] in "MNO", "cart is not on a walkable mineshaft floor"
    assert shafts > 0
    assert carts == shafts          # exactly one default cart per mineshaft


def test_dungeon_torches_are_wall_mounted():
    """Torches/levers move onto an adjacent wall when one exists."""
    wall = floor = 0
    for cx in range(8):
        for cy in range(6):
            chunk = generate_dungeon_chunk(SeededRNG(f"dungeon{cx}_{cy}"), cx, cy, world_seed=777)
            wall += len(chunk.wall_torches)
            floor += sum(1 for sym in chunk.objects.values() if sym in ("L", "Lv"))
            for (x, y), sym in chunk.wall_torches.items():
                assert sym in ("L", "Lv")
                # A wall is either a natural wall tile or a placed wall block
                # (strongholds mount theirs on smooth-stone "Wm" posts).
                assert (chunk.rows[y][x] in ("#", "S", "Q")
                        or chunk.objects.get((x, y)) in ("Wr", "Ws", "Ww", "Wm", "Wo"))
    assert wall > 0
    assert wall > floor        # most torches found a wall; only the odd one had none


def test_wall_objects_and_distant_walls_are_valid_mounts():
    """A smooth-stone post counts as a wall, and a torch that starts a tile
    away from the nearest wall still ends up mounted (never left on the
    floor) — that was the stronghold bug."""
    from dungeonscraft.worldgen.dungeon_generator import _mount_wall_objects

    rows = ["#########"] + ["#.....#.#"] * 5 + ["#########"]

    # Torch beside a placed smooth-stone wall block ("Wm"): mounts on it.
    objects = {(3, 3): "L", (2, 3): "Wm"}
    mounted = _mount_wall_objects(rows, objects)
    assert mounted == {(2, 3): "L"}
    assert (3, 3) not in objects

    # Torch in the middle of the floor, more than one tile from the wall
    # column at x=6: still mounted instead of being left on the ground.
    objects = {(3, 3): "L"}
    mounted = _mount_wall_objects(rows, objects)
    assert list(mounted.values()) == ["L"]
    (mx, my), = mounted
    assert rows[my][mx] == "#"
    assert (3, 3) not in objects


def test_relocated_lever_keeps_its_door():
    """A lever moved for wall-mounting must still toggle the same iron door."""
    from dungeonscraft.worldgen.dungeon_generator import (
        _mount_wall_objects,
        _nearest_iron_door,
    )

    rows = ["#########"] + ["#.....#.#"] * 5 + ["#########"]
    objects = {(3, 3): "Lv", (3, 4): "Id"}
    before = _nearest_iron_door(objects, (3, 3))
    mounted = _mount_wall_objects(rows, objects)
    assert mounted, "lever was not mounted"
    (lx, ly), sym = next(iter(mounted.items()))
    assert sym == "Lv"
    assert _nearest_iron_door(objects, (lx, ly)) == before


def test_sugar_cane_generates_beside_fresh_water():
    from dungeonscraft.world.world_state import WorldState

    ws = WorldState(SeededRNG(424242))
    found = 0
    for cx in range(-2, 4):
        for cy in range(-2, 4):
            chunk = ws.get_chunk(cx, cy, 0)
            h, w = len(chunk.rows), len(chunk.rows[0])
            for (x, y), sym in chunk.objects.items():
                if sym not in ("Sc1", "Sc2"):
                    continue
                found += 1
                assert any(
                    0 <= x + dx < w and 0 <= y + dy < h
                    and chunk.rows[y + dy][x + dx] == "~"
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))
                )
    assert found > 0
