"""Crimson floor is Netherfall's wood-floor equivalent: it must be craftable, break back down,
place as its own ground tile, and drop itself when dug up -- just like the oak wood floor."""
from dungeonscraft.gameplay import crafting as C
from dungeonscraft.netherfall import floors as F
from dungeonscraft.world.breakables import BREAK_DROPS, break_kind_for_symbol


def _match(grid, recipes):
    return C.find_matching_recipe(grid, recipes)


# ── crafting ────────────────────────────────────────────────────────────────

def test_crimson_floor_crafts_from_three_crimson_planks_at_the_table():
    r = _match([["crimson_plank"] * 3 + [None] * 6], C.CRAFTING_RECIPES_TABLE)
    assert r is not None
    assert (r.output, r.output_count) == ("crimson_floor", 3)


def test_crimson_planks_never_make_an_oak_floor():
    # The automatic "nether wood twin" of the oak floor recipe used to turn
    # crimson planks into an OAK wood floor. It must now make a crimson one.
    r = _match([["crimson_plank"] * 3 + [None] * 6], C.CRAFTING_RECIPES_TABLE)
    assert r is not None and r.output == "crimson_floor"
    assert not any(
        rec.output == "wood_floor" and "crimson_plank" in rec.ingredient_counts()
        for rec in C.CRAFTING_RECIPES_TABLE_FULL
    )


def test_oak_floor_recipe_is_untouched():
    r = _match([["wood_plank"] * 3 + [None] * 6], C.CRAFTING_RECIPES_TABLE)
    assert r is not None and r.output == "wood_floor"


def test_crimson_floor_deconstructs_back_into_one_plank():
    r = _match([["crimson_floor"] + [None] * 3], C.CRAFTING_RECIPES_BASIC)
    assert r is not None
    assert (r.output, r.output_count) == ("crimson_plank", 1)


def test_crimson_floor_sits_in_the_building_tab():
    assert C.RECIPE_CATEGORY["crimson_floor"] == "building"


# ── world wiring ────────────────────────────────────────────────────────────

def test_crimson_floor_is_a_real_placeable_nether_tile():
    assert "crimson_floor" in F.KIND_ITEMS
    assert F.CHAR_OF_ITEM["crimson_floor"] == F.CRIMSON_FLOOR


def test_crimson_floor_breaks_back_into_itself():
    assert break_kind_for_symbol(F.CRIMSON_FLOOR) == "floor_crimson"
    assert BREAK_DROPS["floor_crimson"] == ("crimson_floor", 1)
