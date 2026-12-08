"""End-to-end: boot the real GamePanel, run its real main loop, and put the player in lava."""
import os
from pathlib import Path

import pygame
import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def game(tmp_path):
    # a scratch project dir: real (read-only) assets, but its own empty saves/ so tests never touch yours
    try:
        os.symlink(ROOT / "assets", tmp_path / "assets")
    except OSError:
        # Windows without the symlink privilege: a directory junction needs no elevation
        # and behaves the same for this read-only use.
        import subprocess
        subprocess.run(["cmd", "/c", "mklink", "/J",
                        str(tmp_path / "assets"), str(ROOT / "assets")],
                       check=True, capture_output=True)
    (tmp_path / "saves" / "maps").mkdir(parents=True)
    from dungeonscraft.core.settings_manager import SettingsManager
    from dungeonscraft.game.game_panel import GamePanel
    from dungeonscraft.game.save_manager import SaveManager
    settings, saves = SettingsManager(tmp_path), SaveManager(tmp_path)
    ts = 16 * settings.display_scale
    screen = pygame.display.set_mode((ts * 20, ts * 14))
    real_clock = pygame.time.Clock()
    gp = GamePanel(tmp_path, screen=screen, settings=settings, save_manager=saves, clock=real_clock)
    gp.new_seed_restart(seed=4242)
    saves.set_active_slot(0)
    return gp, saves, real_clock, tmp_path


def _run(gp, real_clock, script, frames):
    """Drive gp.run() for `frames` frames; script(frame) runs at the start of each one."""
    state = {"f": 0}

    class Clock:
        def tick(self, fps=0):
            state["f"] += 1
            script(state["f"])
            if state["f"] >= frames:
                pygame.event.post(pygame.event.Event(pygame.QUIT))
            return 33

        def __getattr__(self, name):
            return getattr(real_clock, name)

    gp.clock = Clock()
    assert gp.run(menu=None, current_slot=0) == "quit"


def test_player_in_lava_burns_items_burn_and_water_makes_obsidian(game):
    gp, saves, real_clock, tmp = game
    log = {}

    def script(f):
        w, p, T = gp.world, gp.player, gp.tile_size
        px, py = p.rect.centerx // T, p.rect.centery // T
        if f == 5:
            for dx in (3, 4):
                for dy in (-1, 0, 1):
                    w.set_tile(px + dx, py + dy, "A")
                    gp._record_tile_edit(px + dx, py + dy, "A")
            for dx in (5, 6, 7):
                w.set_tile(px + dx, py, "H")
            gp.lava.poke()
        if f == 20:
            gp.item_drops.spawn("coal", 1, (px + 3) * T + T // 2, py * T + T // 2)
            log["drops_before"] = len(gp.item_drops.drops)
        if f == 60:
            log["flowing"] = len(w.lava_flow)
            log["drops_after"] = len(gp.item_drops.drops)
            p.rect.center = ((px + 3) * T + T // 2, py * T + T // 2)
        if f == 100:
            log["hp"], log["burn"] = p.hp, p.burn_t
            log["lava_lights"] = sum(1 for s in gp._enumerate_fire_sources(lambda a, b: True) if len(s[2]) > 2)
            p.hp = p.max_hp
        if f == 105:
            w.set_tile(px + 4, py - 1, "~")
        if f == 140:
            log["obsidian"] = sum(r.count("Q") for r in w.rows)

    _run(gp, real_clock, script, 150)
    assert log["flowing"] >= 1                         # lava flowed into the dug holes
    assert log["drops_before"] == 1 and log["drops_after"] == 0   # the item burned up
    assert log["hp"] < 10 and log["burn"] > 0          # player was hurt and set on fire
    assert log["lava_lights"] >= 1                     # lava lights the scene
    assert log["obsidian"] >= 1                        # water met a lava source


def test_lava_survives_save_and_load(game):
    gp, saves, _, tmp = game
    w = gp.world
    for x in (8, 9):
        w.set_tile(x, 8, "A")
        gp._record_tile_edit(x, 8, "A")
    w.set_tile(10, 8, "Q")
    gp._record_tile_edit(10, 8, "Q")
    before = (sum(r.count("A") for r in w.rows), sum(r.count("Q") for r in w.rows))
    assert saves.save(0, gp)
    from dungeonscraft.game.game_panel import GamePanel
    gp2 = GamePanel(tmp, screen=gp.screen, settings=gp.settings, save_manager=saves, clock=gp.clock)
    assert saves.load(0, gp2)
    after = (sum(r.count("A") for r in gp2.world.rows), sum(r.count("Q") for r in gp2.world.rows))
    assert before == after and before[0] >= 2


def test_every_depth_spawn_guard_survives_save_and_load(game):
    """The per-depth "this chunk already placed its monsters" sets must round-trip.

    If a loadable depth's set is not saved (the Nether used to be the missing one), every
    load re-spawns that depth's baked monster placements while also restoring the saved
    live mobs -- so quitting and reopening grew the population at the same spots.
    """
    gp, saves, _, tmp = game
    gp._spawned_chunks = {(1, 2)}
    gp._spawned_chunks_d1 = {(3, 4)}
    gp._spawned_chunks_d2 = {(5, 6)}
    gp._spawned_chunks_d3 = {(7, 8)}
    gp._spawned_chunks_d4 = {(9, 10)}
    assert saves.save(0, gp)

    from dungeonscraft.game.game_panel import GamePanel
    gp2 = GamePanel(tmp, screen=gp.screen, settings=gp.settings, save_manager=saves, clock=gp.clock)
    assert saves.load(0, gp2)
    assert {(1, 2)} <= gp2._spawned_chunks          # the loaded viewport adds its own chunks
    assert gp2._spawned_chunks_d1 == {(3, 4)}
    assert gp2._spawned_chunks_d2 == {(5, 6)}
    assert gp2._spawned_chunks_d3 == {(7, 8)}
    assert gp2._spawned_chunks_d4 == {(9, 10)}


def _find_plain_grass(gp):
    """A loaded composite grass tile with nothing on it, near the player."""
    w = gp.world
    px, py = gp.player.rect.centerx // gp.tile_size, gp.player.rect.centery // gp.tile_size
    for radius in range(1, 16):
        for dy in range(-radius, radius + 1):
            for dx in range(-radius, radius + 1):
                x, y = px + dx, py + dy
                if (2 <= x < w.w - 2 and 2 <= y < w.h - 2
                        and w.rows[y][x] == "." and (x, y) not in w.objects):
                    return x, y
    raise AssertionError("no plain grass tile near the player")


def test_water_poured_on_grass_restores_the_grass_when_scooped(game):
    """A bucket poured on grass covers it with water; scooping it back must leave GRASS,
    not the dirt the old code always wrote (which silently destroyed the surface)."""
    gp, saves, _, tmp = game
    w = gp.world
    gx, gy = _find_plain_grass(gp)
    gp._reachable_tile_under_mouse = lambda: (gx, gy)
    gp._selected_slot = 0

    gp._pour_water()
    assert w.rows[gy][gx] == "~"
    assert gp._open_source_ground(gx, gy) == "."

    gp._scoop_water()
    assert w.rows[gy][gx] == "."

    # The remembered ground survives a save/load round-trip too.
    gp._pour_water()
    assert saves.save(0, gp)
    from dungeonscraft.game.game_panel import GamePanel
    gp2 = GamePanel(tmp, screen=gp.screen, settings=gp.settings, save_manager=saves, clock=gp.clock)
    assert saves.load(0, gp2)
    wx, wy = gp._local_to_world(gx, gy)
    gx2, gy2 = gp2._world_to_local(wx, wy)
    assert gp2.world.rows[gy2][gx2] == "~"
    assert gp2._open_source_ground(gx2, gy2) == "."
    gp2._reachable_tile_under_mouse = lambda: (gx2, gy2)
    gp2._selected_slot = 0
    gp2._scoop_water()
    assert gp2.world.rows[gy2][gx2] == "."
