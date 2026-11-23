"""Cobwebs are fragile: flowing water reaches them and washes them away (fragile.py)."""
from dungeonscraft.liquids import fragile, water


def noop(*_):
    pass


def test_cobwebs_are_fragile_for_both_liquids():
    washes = fragile.water_washes()
    assert {f"Cw{i}" for i in range(4)} <= washes
    assert {f"Cw{i}" for i in range(4)} <= fragile.lava_destroys()


def test_water_flows_into_a_cobweb_and_washes_it(make_world):
    w = make_world([(10, 10, "~"), (11, 10, "H")])
    w.objects[(11, 10)] = "Cw0"
    sim = water.WaterSim()
    sim.adopt(w)
    assert (11, 10) in sim.flow            # the web no longer blocks the water

    washed = []
    sim.update(w, 1.0, noop, wash=lambda x, y, sym: washed.append((x, y, sym)))
    assert washed == [(11, 10, "Cw0")]


def test_solid_objects_still_block_water(make_world):
    w = make_world([(10, 10, "~"), (11, 10, "H")])
    w.objects[(11, 10)] = "cm"             # a chest is solid
    sim = water.WaterSim()
    sim.adopt(w)
    assert (11, 10) not in sim.flow
