"""The Minecraft rules of lava, tested on a real WorldMap (no game loop needed)."""
import pygame

from dungeonscraft.liquids import lava


class Dummy:
    """Minimal living thing: a rect, HP and take_damage()."""
    def __init__(self, tx, ty, hp=10):
        self.tile_size = 32
        self.rect = pygame.Rect(tx * 32 + 8, ty * 32 + 8, 16, 16)
        self.hp, self.hits = hp, []
        self.swimming, self.swim_mult, self.swim_t = False, 1.0, 0.0

    def take_damage(self, n, attacker=None):
        self.hp -= n
        self.hits.append(n)
        return True


def noop(*_):
    pass


def test_flow_reaches_three_tiles_and_no_further(make_world):
    w = make_world([(10, 10, "A")] + [(x, 10, "H") for x in range(11, 16)])
    sim = lava.LavaSim()
    sim.adopt(w)
    assert w.lava_flow == {(11, 10): 3, (12, 10): 2, (13, 10): 1}


def test_lava_flows_one_ring_per_1_5_seconds(make_world):
    w = make_world([(10, 10, "A")])
    sim = lava.LavaSim()
    sim.update(w, 0.01, noop)
    for x in range(11, 16):
        w.set_tile(x, 10, "H")
    sim.poke()
    reached, t = {}, 0.0
    while t < 6.0:
        sim.update(w, 0.1, noop)
        t += 0.1
        reached.setdefault(len(w.lava_flow), round(t, 1))
    assert reached[1] >= 1.4 and reached[2] >= 2.9 and reached[3] >= 4.4   # slow, like Minecraft
    assert len(w.lava_flow) == 3


def test_removing_the_source_drains_the_flow_there_is_no_infinite_lava(make_world):
    w = make_world([(10, 10, "A")] + [(x, 10, "H") for x in range(11, 14)])
    sim = lava.LavaSim()
    sim.adopt(w)
    w.set_tile(10, 10, "H")                      # bucket took the source
    sim.poke()
    for _ in range(80):
        sim.update(w, 0.1, noop)
    assert w.lava_flow == {}


def test_lava_is_walkable_but_blocks_the_ai(make_world):
    w = make_world([(10, 10, "A")])
    assert not w.colliders_for_rect(pygame.Rect(10 * 32 + 4, 10 * 32 + 4, 8, 8))   # you can wade in
    assert w.is_wall_tile(10, 10)                                                  # mobs path around


def test_water_on_a_lava_source_makes_obsidian(make_world):
    w = make_world([(10, 10, "A"), (11, 10, "~")])
    ev = lava.LavaSim().update(w, 0.3, lambda x, y, c: w.set_tile(x, y, c))
    assert w.rows[10][10] == "Q" and ("obsidian", 10, 10) in ev
    assert "Q" in w.solid_tiles


def test_water_on_flowing_lava_makes_cobblestone(make_world):
    w = make_world([(10, 10, "A"), (11, 10, "H"), (12, 10, "H"), (13, 10, "~")])
    sim = lava.LavaSim()
    sim.adopt(w)
    for _ in range(10):
        sim.update(w, 0.3, lambda x, y, c: w.set_tile(x, y, c))
    assert w.rows[10][12] == "#"


def test_lava_hurts_every_half_second_and_sets_you_on_fire(make_world):
    w = make_world([(10, 10, "A")])
    lava.LavaSim().adopt(w)
    e, events = Dummy(10, 10), []
    for _ in range(30):                           # 3 s standing in lava
        events += lava.update_entity(e, w, 0.1)
    assert 5 <= e.hits.count(lava.LAVA_HIT_DAMAGE) <= 7
    assert events.count("enter") == 1 and e.burn_t > 0 and "flame" in events
    assert e.swim_mult <= lava.LAVA_SPEED_MULT + 1e-9          # wading is slow


def test_you_keep_burning_after_leaving_lava(make_world):
    w = make_world([(10, 10, "A")])
    lava.LavaSim().adopt(w)
    e = Dummy(10, 10)
    for _ in range(10):
        lava.update_entity(e, w, 0.1)
    e.rect.center = (14 * 32 + 16, 14 * 32 + 16)
    hp, burned = e.hp, []
    for _ in range(60):
        burned += lava.update_entity(e, w, 0.1)
    assert e.hp < hp and "burn" in burned


def test_water_puts_the_fire_out(make_world):
    w = make_world([(12, 10, "~")])
    e = Dummy(12, 10)
    e.burn_t = 5.0
    assert "extinguish" in lava.update_entity(e, w, 0.1) and e.burn_t == 0


def test_fire_resistance_makes_you_immune(make_world):
    w = make_world([(10, 10, "A")])
    lava.LavaSim().adopt(w)
    e = Dummy(10, 10)
    for _ in range(30):
        lava.update_entity(e, w, 0.1, immune=True)
    assert e.hp == 10 and e.burn_t == 0


def test_big_pools_use_few_lights_but_single_tiles_still_glow(make_world):
    big = make_world([(x, y, "A") for x in range(8, 13) for y in range(8, 13)])
    sim = lava.LavaSim()
    sim.adopt(big)
    assert 4 <= len(sim.lamps(big)) <= 9 < len(sim.cells_for(big))
    one = make_world([(10, 10, "A")])
    sim = lava.LavaSim()
    sim.adopt(one)
    assert len(sim.lamps(one)) == 1


def test_lava_burns_trees_but_never_chests(make_world):
    w = make_world([(10, 10, "A")])
    w.objects[(11, 10)] = "T"
    w.objects[(9, 10)] = "c"
    sim = lava.LavaSim()
    sim.adopt(w)
    sim.rng.seed(5)
    burnt = []
    for _ in range(400):
        for ev in sim.tick_fire(w, 0.1):
            if ev[0] == "burnt":
                burnt.append(ev)
                w.objects.pop((ev[1], ev[2]))
    assert burnt and (11, 10) not in w.objects and (9, 10) in w.objects
