"""Composter + bone meal (Minecraft rules): the rules, the sprites, the items, the farmer's job block,
and the two right-click actions."""
import random
import types
from unittest.mock import patch

import pygame

from dungeonscraft.world import composting as C
from dungeonscraft.world.world_map import WorldMap
from dungeonscraft.world.breakables import break_kind_for_symbol, BREAK_DROPS
from dungeonscraft.gameplay import crafting, nomads
from dungeonscraft.gameplay.village_manager import VillageManager, SYMBOL_PROFESSION
from dungeonscraft.game import game_panel as gpm
from dungeonscraft.game.game_panel import GamePanel
from dungeonscraft.ui import ui


# ── the rules ───────────────────────────────────────────────────────────────

def test_fill_levels_and_symbols():
    assert C.COMPOSTER_SYMBOLS == ("Co", "Co1", "Co2", "Co3", "Co4", "Co5", "Co6", "Co7")
    assert [C.composter_level(s) for s in C.COMPOSTER_SYMBOLS] == list(range(8))
    assert C.composter_level("Fu") is None and C.composter_level(None) is None
    assert C.composter_symbol(0) == "Co" and C.composter_symbol(7) == "Co7" and C.composter_symbol(99) == "Co7"


def test_compost_chances_are_minecrafts():
    assert C.compost_chance("wheat_seeds") == 0.30 and C.compost_chance("sapling") == 0.30
    assert C.compost_chance("wheat") == 0.65 and C.compost_chance("apple") == 0.65
    assert C.compost_chance("bread") == 0.85
    assert C.compost_chance("stick") is None and C.compost_chance("bone") is None


def test_an_item_is_always_used_up_but_only_sometimes_raises_the_level():
    assert C.try_compost(2, "wheat", 0.10) == (3, True)        # lucky roll: level up
    assert C.try_compost(2, "wheat", 0.90) == (2, True)        # unlucky: item gone, level the same
    assert C.try_compost(2, "wheat", 0.65) == (2, True)        # the chance is strict: roll < chance
    assert C.try_compost(2, "stick", 0.0) == (2, False)        # not compostable: nothing happens
    assert C.try_compost(7, "wheat", 0.0) == (7, False)        # a full composter takes nothing more


def test_filling_a_composter_takes_a_sensible_number_of_items():
    rng = random.Random(5)
    for item, lo, hi in (("bread", 7, 12), ("wheat", 8, 15), ("wheat_seeds", 17, 30)):
        counts = []
        for _ in range(400):
            level, used = 0, 0
            while level < C.COMPOSTER_MAX:
                level, _ = C.try_compost(level, item, rng.random()); used += 1
            counts.append(used)
        avg = sum(counts) / len(counts)
        assert lo <= avg <= hi, (item, avg)                    # 7 / 0.85 = 8.2, 7 / 0.65 = 10.8, 7 / 0.30 = 23.3


def test_bone_meal_rules():
    assert C.bonemeal_wheat_stage(0, 1) == 1 and C.bonemeal_wheat_stage(1, 2) == 3
    assert C.bonemeal_wheat_stage(2, 2) == 3                   # capped at ripe
    assert C.BONEMEAL_WHEAT_STEPS == (1, 2) and C.BONEMEAL_SAPLING_CHANCE == 0.45


# ── the sprites ─────────────────────────────────────────────────────────────

def test_fill_art_stays_inside_the_barrel_and_only_grows():
    assert C.overlay_pixels(0) == []
    interior = {(x, y) for y, (x0, x1) in C.INTERIOR.items() for x in range(x0, x1 + 1)}
    assert len(interior) == 38
    covered = [set((x, y) for x, y, _ in C.overlay_pixels(n)) for n in range(1, 8)]
    for i, cells in enumerate(covered):
        assert cells <= interior                                       # never paints the barrel's rim
        if i:
            assert covered[i - 1] < cells                              # every level fills strictly more
    assert covered[-1] == interior                                     # ready = completely full
    assert any(col == (236, 230, 206) for _, _, col in C.overlay_pixels(7))     # white specks only when ready
    assert not any(col == (236, 230, 206) for n in range(1, 7) for _, _, col in C.overlay_pixels(n))


def test_level_sprites_are_built_from_the_sheet():
    sheet = pygame.Surface((288, 256), pygame.SRCALPHA)
    sheet.fill((10, 20, 30, 255), pygame.Rect(17 * 16, 11 * 16, 16, 16))      # the composter cell
    imgs = C.build_composter_images(sheet, 64)                                # tile_px 64 = scale 4
    assert set(imgs) == {"Co1", "Co2", "Co3", "Co4", "Co5", "Co6", "Co7"}
    assert all(i.get_size() == (64, 64) for i in imgs.values())
    x, y, rgb = C.overlay_pixels(7)[0]
    assert tuple(imgs["Co7"].get_at((x * 4 + 1, y * 4 + 1)))[:3] == rgb      # painted, then scaled x4
    assert tuple(imgs["Co7"].get_at((0, 0)))[:3] == (10, 20, 30)             # the rest is the original art
    missing = C.build_composter_images(None, 32)                              # no sheet: placeholders
    assert set(missing) == set(imgs) and missing["Co3"].get_size() == (32, 32)


# ── items ───────────────────────────────────────────────────────────────────

def test_bone_meal_item_and_recipe():
    assert ui._ITEM_TILES1_CELL["bone_meal"] == (2, 2)                       # Tiles1_pos: bone meal = c2,r2
    assert list(ui._ITEM_TILES1_CELL.values()).count((2, 2)) == 1
    assert ui.ITEM_NAMES["bone_meal"] == "Bone Meal"
    grid = [("bone", 2), None, None, None]                                   # the 2x2 inventory grid
    assert crafting.craft_preview(grid, 2, crafting.CRAFTING_RECIPES_BASIC) == ("bone_meal", 3)
    assert crafting.craft_consume(grid, 2, crafting.CRAFTING_RECIPES_BASIC) == ("bone_meal", 3)
    assert grid[0] == ("bone", 1)                                            # 1 bone -> 3 bone meal


# ── world rules: solid, breakable, the farmer's workstation ─────────────────

def test_every_fill_level_is_solid_and_breaks_like_a_composter():
    objects = {(i, 0): s for i, s in enumerate(C.COMPOSTER_SYMBOLS)}
    wm = WorldMap(["." * 10] * 3, 64, set("#~"), objects=objects)
    assert all(wm.is_blocked_tile(i, 0) for i in range(8))                   # can't walk through any level
    assert all(break_kind_for_symbol(s) == "composter" for s in C.COMPOSTER_SYMBOLS)
    assert BREAK_DROPS["composter"] == ("composter", 1)


def test_the_farmers_job_block_is_a_composter_at_any_fill_level():
    assert all(nomads.is_jobsite("farmer", s) for s in C.COMPOSTER_SYMBOLS)
    assert not nomads.is_jobsite("farmer", "An") and not nomads.is_jobsite("smith", "Co3")
    assert nomads.jobsite_symbols("smith") == {"An"} and nomads.jobsite_symbols("nobody") == set()
    assert all(SYMBOL_PROFESSION[s] == "farmer" for s in C.COMPOSTER_SYMBOLS)
    assert SYMBOL_PROFESSION["An"] == "smith"                                # the others are untouched
    for sym in C.COMPOSTER_SYMBOLS + ("An",):                               # has_job must not lose the farmer
        objs = {(3, 3): sym}
        gp = types.SimpleNamespace(_world_to_local=lambda x, y: (3, 3),
                                   world=types.SimpleNamespace(w=10, h=10, objects=objs))
        v = types.SimpleNamespace(record=types.SimpleNamespace(job_w=(1, 1), profession="farmer"))
        mgr = types.SimpleNamespace(gp=gp)
        assert VillageManager.has_job(mgr, v) == (sym != "An")


# ── right-click actions ─────────────────────────────────────────────────────

class _Fake:
    """Just enough of a game panel for the two composter / bone meal actions."""
    def __init__(self, objects, held=None, reach=(5, 5)):
        self.world = types.SimpleNamespace(objects=dict(objects), rebuild_blocked=lambda: setattr(self, "rebuilt", True))
        self.tile_size, self.rebuilt = 64, False
        self.held, self.reach = held, reach
        self.drops, self.bursts, self.removed, self.plays = [], [], [], 0
        self._sapling_growth, self._object_hp, self._selected_slot = {}, {(5, 5): 3}, 2
        self.particles = types.SimpleNamespace(spawn_burst=lambda x, y, kind, count=8: self.bursts.append(kind))
        self.sound = types.SimpleNamespace(play_place=lambda: setattr(self, "plays", self.plays + 1))
        self.player = types.SimpleNamespace(start_placing=lambda: None)
    def _held_item_name(self): return self.held
    def _remove_item_from_slot(self, slot, n): self.removed.append((slot, n))
    def _spawn_item_drop(self, name, count, x, y, **kw): self.drops.append((name, count))
    def _reachable_tile_under_mouse(self): return self.reach
    def _wkey(self, t): return t


def _compost(fake, roll):
    with patch.object(gpm.random, "random", return_value=roll):
        return GamePanel._interact_composter(fake, (5, 5))


def test_composting_an_item_always_uses_it_up_and_sometimes_fills_a_level():
    f = _Fake({(5, 5): "Co2"}, held="wheat")
    assert _compost(f, 0.10) is True                                # lucky
    assert f.world.objects[(5, 5)] == "Co3" and f.removed == [(2, 1)] and "compost" in f.bursts
    f = _Fake({(5, 5): "Co2"}, held="wheat")
    assert _compost(f, 0.99) is True                                # unlucky: the item is still gone
    assert f.world.objects[(5, 5)] == "Co2" and f.removed == [(2, 1)]


def test_composter_ignores_what_it_cannot_use_so_normal_use_still_works():
    for held in ("stick", None):                                    # a stick, or an empty hand
        f = _Fake({(5, 5): "Co"}, held=held)
        assert _compost(f, 0.0) is False
        assert f.world.objects[(5, 5)] == "Co" and f.removed == []
    f = _Fake({(5, 5): "F"}, held="wheat")                          # not a composter at all
    assert _compost(f, 0.0) is False and f.removed == []
    f = _Fake({(5, 5): "Co"}, held="apple")                         # an apple IS compostable: composter wins over eating
    assert _compost(f, 0.0) is True and f.world.objects[(5, 5)] == "Co1"


def test_a_ready_composter_gives_one_bone_meal_and_empties():
    for held in (None, "stick", "wheat"):                           # whatever is in hand, nothing is consumed
        f = _Fake({(5, 5): "Co7"}, held=held)
        assert _compost(f, 0.0) is True
        assert f.drops == [("bone_meal", 1)] and f.world.objects[(5, 5)] == "Co" and f.removed == []
        assert "fertilize" in f.bursts


def test_bone_meal_on_young_wheat_advances_1_or_2_stages():
    for start, steps, expect in (("Wh1", 1, "Wh2"), ("Wh1", 2, "Wh3"), ("Wh2", 2, "Wh4"), ("Wh3", 1, "Wh4"), ("Wh3", 2, "Wh4")):
        f = _Fake({(5, 5): start})
        with patch.object(gpm.random, "randint", return_value=steps):
            GamePanel._use_bone_meal(f)
        assert f.world.objects[(5, 5)] == expect and f.removed == [(2, 1)] and "fertilize" in f.bursts
        if expect == "Wh4":
            assert (5, 5) not in f._sapling_growth                   # ripe: no timer needed
        else:
            assert abs(f._sapling_growth[(5, 5)] - gpm.WHEAT_STAGES.index(expect) * gpm.WHEAT_GROW_SECONDS / 4) < 0.1


def test_bone_meal_on_a_sapling_is_a_45_percent_chance_and_used_up_either_way():
    f = _Fake({(5, 5): "Y"}); f._sapling_growth[(5, 5)] = 9.0
    with patch.object(gpm.random, "random", return_value=0.10):
        GamePanel._use_bone_meal(f)
    assert f.world.objects[(5, 5)] == "T" and f.removed == [(2, 1)] and f.rebuilt
    assert (5, 5) not in f._sapling_growth and (5, 5) not in f._object_hp
    f = _Fake({(5, 5): "Y"})
    with patch.object(gpm.random, "random", return_value=0.90):
        GamePanel._use_bone_meal(f)
    assert f.world.objects[(5, 5)] == "Y" and f.removed == [(2, 1)]


def test_bone_meal_is_not_wasted():
    for objects, reach in (({(5, 5): "Wh4"}, (5, 5)),               # already ripe
                           ({}, (5, 5)),                            # bare ground
                           ({(5, 5): "T"}, (5, 5)),                 # a grown tree
                           ({(5, 5): "Wh1"}, None)):                # nothing within reach
        f = _Fake(objects, reach=reach)
        GamePanel._use_bone_meal(f)
        assert f.removed == [] and f.bursts == [] and f.world.objects == objects


def test_game_growth_tick_keeps_the_stage_bone_meal_gave():
    """The real crop-growth tick must agree with the stage bone meal set, then ripen the plant on time."""
    from unittest.mock import MagicMock
    ground = ["w" * 10] * 3
    world = WorldMap(ground, 64, set("#~"), objects={(5, 1): "Wh1"})
    world.flow = {}
    g = MagicMock()
    g.world, g.current_depth, g._sapling_adopt_t = world, 0, 0.0
    g._sapling_growth, g._object_hp, g._wkey = {(5, 1): 0.0}, {}, lambda t: t
    g.tile_size, g._selected_slot = 64, 0
    g._reachable_tile_under_mouse = lambda: (5, 1)
    g._remove_item_from_slot = lambda *a: None
    with patch.object(gpm.random, "randint", return_value=2):
        GamePanel._use_bone_meal(g)                                  # Wh1 -> Wh3
    assert world.objects[(5, 1)] == "Wh3"
    GamePanel._tick_sapling_growth(g, 0.0)
    assert world.objects[(5, 1)] == "Wh3"                            # the tick did NOT knock it back
    for _ in range(int(gpm.WHEAT_GROW_SECONDS / 4) + 2):             # one more quarter of the grow time
        GamePanel._tick_sapling_growth(g, 1.0)
    assert world.objects[(5, 1)] == "Wh4"
