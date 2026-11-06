"""Shared test setup: headless pygame (no window, no sound card) + importable project root."""
import os
import sys
from pathlib import Path

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pygame  # noqa: E402
import pytest  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _pygame():
    pygame.init()
    pygame.display.set_mode((640, 480))
    yield
    pygame.quit()


@pytest.fixture(scope="session")
def tileset():
    from dungeonscraft.rendering.tileset import TileSet
    return TileSet(ROOT / "assets" / "tiles", 2)


@pytest.fixture
def make_world(tileset):
    """make_world([(x, y, char), ...]) -> WorldMap: 30x20 dungeon room with a rock border."""
    from dungeonscraft.world.world_map import WorldMap

    def _make(edits=()):
        w, h = 30, 20
        grid = [list("#" * w)] + [list("#" + "M" * (w - 2) + "#") for _ in range(h - 2)] + [list("#" * w)]
        for x, y, c in edits:
            grid[y][x] = c
        return WorldMap(["".join(r) for r in grid], 32, tileset.solid_tiles, objects={})
    return _make
