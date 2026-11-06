"""
seed_manager.py
---------------
Manages the world seed and outdoor map generation.
Dungeon generation is handled directly by world_state via dungeon_generator.
"""

from __future__ import annotations

import random
from pathlib import Path

from dungeonscraft.worldgen.seed_generator import SeededRNG
from dungeonscraft.worldgen.map_generator import generate_outdoor_map, DEFAULT_W, DEFAULT_H
from dungeonscraft.worldgen.world_generator import generate_world_layout, WorldLayout
from dungeonscraft.worldgen.map_fixer import fix_map


class SeedManager:
    def __init__(self, project_dir: Path):
        self.project_dir = project_dir
        self.seed_file = project_dir / "saves" / "maps" / "seed.txt"

        self.seed: int | None = None
        self._root_rng: SeededRNG | None = None

        self.outdoor_rows: list[str] | None = None
        self.layout: WorldLayout | None = None

        # (dungeon generation handled directly by world_state via dungeon_generator)

    # ------------------------------------------------------------------
    # Seed I/O
    # ------------------------------------------------------------------

    def load_or_create_seed(self, forced_seed: int | str | None = None) -> int:
        if forced_seed is not None:
            self.seed = _to_int_seed(forced_seed)
        elif self.seed_file.exists():
            try:
                text = self.seed_file.read_text(encoding="utf-8").strip()
                self.seed = int(text)
            except (ValueError, IOError):
                self.seed = _random_seed()
        else:
            self.seed = _random_seed()

        self._write_seed()
        self._root_rng = SeededRNG(self.seed)
        return self.seed

    def _write_seed(self):
        try:
            self.seed_file.parent.mkdir(parents=True, exist_ok=True)
            self.seed_file.write_text(str(self.seed), encoding="utf-8")
        except IOError:
            pass

    def set_seed(self, new_seed: int | str):
        self.seed = _to_int_seed(new_seed)
        self._write_seed()
        self._root_rng = SeededRNG(self.seed)
        self.outdoor_rows = None
        self.layout = None

    # ------------------------------------------------------------------
    # World generation
    # ------------------------------------------------------------------

    def generate_world(self, w: int = DEFAULT_W, h: int = DEFAULT_H):
        assert self._root_rng is not None, "Call load_or_create_seed() first."

        map_rng = self._root_rng.branch("outdoor_map")
        self.outdoor_rows, tree_objects = generate_outdoor_map(map_rng, w, h)
        self.outdoor_rows = fix_map(self.outdoor_rows)

        layout_rng = self._root_rng.branch("world_layout")
        self.layout = generate_world_layout(layout_rng, self.outdoor_rows)

        for pos, sym in tree_objects.items():
            if pos not in self.layout.objects:
                self.layout.objects[pos] = sym

    # ------------------------------------------------------------------
    # Convenience
    # ------------------------------------------------------------------

    def seed_display(self) -> str:
        return str(self.seed) if self.seed is not None else "???"


def _random_seed() -> int:
    return random.randint(0, 2**31 - 1)


def _to_int_seed(s: int | str) -> int:
    if isinstance(s, int):
        return s
    try:
        return int(s)
    except ValueError:
        import hashlib
        h = hashlib.sha256(str(s).encode()).digest()
        return int.from_bytes(h[:4], "big")