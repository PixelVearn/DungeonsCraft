"""Where lava is generated -- and proof that adding it changed nothing else about a seed's world."""
import collections

import pytest

from dungeonscraft.worldgen import lava_gen
from dungeonscraft.worldgen.seed_generator import SeededRNG
from dungeonscraft.world.world_state import WorldState

AREA = [(cx, cy) for cy in range(-6, 6) for cx in range(-6, 6)]


def _chunks(seed, depth):
    ws = WorldState(SeededRNG(seed))
    return ws, {(cx, cy): ws.get_chunk(cx, cy, depth) for cx, cy in AREA}


def _lava(chunk):
    return sum(r.count("A") for r in chunk.rows)


def test_overworld_lava_only_in_deserts():
    ws, chunks = _chunks(12345, 0)
    biomes = collections.Counter(ws.get_chunk_biome(*k) for k, c in chunks.items() if _lava(c))
    assert set(biomes) <= {"desert"}


def test_desert_lava_is_rare():
    tot = lav = 0
    for seed in (101, 202, 303, 404):
        ws = WorldState(SeededRNG(seed))
        for cx, cy in AREA:
            if ws.get_chunk_biome(cx, cy) == "desert":
                tot += 1
                lav += _lava(ws.get_chunk(cx, cy, 0)) > 0
    assert tot > 50 and 0 < lav / tot < 0.25


def test_deeper_dungeons_have_more_lava():
    _, l1 = _chunks(777, 1)
    _, l2 = _chunks(777, 2)
    real = lambda cs: [c for c in cs.values() if sum(r.count("M") for r in c.rows) > 150]
    rate = lambda cs: sum(_lava(c) > 0 for c in cs) / len(cs)
    assert rate(real(l2)) > rate(real(l1)) > 0


@pytest.mark.parametrize("depth", [0, 1, 2])
def test_lava_is_purely_additive(depth, monkeypatch):
    """Same seed with lava switched off: every non-lava tile, object and monster is identical."""
    _, with_lava = _chunks(4242, depth)
    monkeypatch.setattr(lava_gen, "DUNGEON_CHANCE", {1: 0.0, 2: 0.0})
    monkeypatch.setattr(lava_gen, "DESERT_CHANCE", 0.0)
    _, without = _chunks(4242, depth)
    for key, a in with_lava.items():
        b = without[key]
        for ra, rb in zip(a.rows, b.rows):
            assert all(ca == cb or ca == "A" for ca, cb in zip(ra, rb))
        assert a.objects == b.objects and a.monster_placements == b.monster_placements


def test_generation_is_deterministic():
    _, a = _chunks(99, 2)
    _, b = _chunks(99, 2)
    assert all(a[k].rows == b[k].rows for k in a)
