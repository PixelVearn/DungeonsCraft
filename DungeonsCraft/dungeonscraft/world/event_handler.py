"""
event_handler.py
----------------
Three-level dungeon system — no houses.

Dungeon chain:
  Outdoor  ──[d stair]──► Dungeon (rock walls)
  Dungeon  ──[d stair]──► Deep Dungeon (stone walls)
  Deep     ──[d stair]──► Mineshaft (wood walls, rails)

Each level has a [u stair] to go back up one level.

wall_type per context:
  outdoor     → "rock"
  dungeon L1  → "rock"
  dungeon L2  → "stone"
  mineshaft   → "wood"
"""

from __future__ import annotations
from typing import TYPE_CHECKING

from dungeonscraft.world.doors import ALL_DOORS

if TYPE_CHECKING:
    from dungeonscraft.game.game_panel import GamePanel

# Dungeon depth constants
_DEPTH_OUTDOOR  = 0
_DEPTH_DUNGEON  = 1   # rock walls
_DEPTH_DEEP     = 2   # stone walls
_DEPTH_MINE     = 3   # wood walls

_WALL_FOR_DEPTH = {
    _DEPTH_OUTDOOR: "rock",
    _DEPTH_DUNGEON: "rock",
    _DEPTH_DEEP:    "stone",
    _DEPTH_MINE:    "wood",
}


class EventHandler:
    def __init__(self, gp: "GamePanel"):
        self.gp = gp
        self._initialize_state()

    def _initialize_state(self):
        # Current dungeon depth (0 = outdoor)
        self._depth: int = _DEPTH_OUTDOOR

        # Which cave index we're in at each depth
        self._cave_index: int | None = None     # L1 dungeon index
        self._deep_index: int | None = None     # L2 deep index
        self._mine_index: int | None = None     # L3 mine index

        # Saved outdoor state for returning
        self._return_outdoor_rows: list[str] | None = None
        self._return_outdoor_layout = None
        self._return_spawn_tile: tuple[int, int] | None = None

        # Saved dungeon state for returning to L1 from L2
        self._return_dungeon_rows: list[str] | None = None
        self._return_dungeon_objects: dict | None = None
        self._return_dungeon_spawn: tuple[int, int] | None = None

        # Saved deep state for returning to L2 from L3
        self._return_deep_rows: list[str] | None = None
        self._return_deep_objects: dict | None = None
        self._return_deep_spawn: tuple[int, int] | None = None

        # Stair cooldown to prevent immediate re-trigger
        self._on_stair = False

        # Map wilderness stair tiles to unique cave indices
        self._wilderness_stair_to_cave: dict[tuple[int, int], int] = {}
        self._next_cave_index = 10000

        # Saved object states per cave (so chest states persist)
        self._saved_cave_objects:  dict[int, dict] = {}
        self._saved_deep_objects:  dict[int, dict] = {}
        self._saved_mine_objects:  dict[int, dict] = {}

        self._pending_map_delta = 0

    def reset(self):
        self._initialize_state()

    # ------------------------------------------------------------------
    # Public queries
    # ------------------------------------------------------------------

    @property
    def in_interior(self) -> bool:
        return self._depth > _DEPTH_OUTDOOR

    @property
    def in_cave(self) -> bool:
        return self._depth >= _DEPTH_DUNGEON

    @property
    def depth(self) -> int:
        return self._depth

    # ------------------------------------------------------------------
    # Key-event interactions
    # ------------------------------------------------------------------

    def handle_key_event(self, key: int) -> bool:
        import pygame
        if key == pygame.K_x:
            return self._handle_interact()
        return False

    def _handle_interact(self) -> bool:
        gp = self.gp

        # Closed chest → open chest UI
        chest = gp._adjacent_object_tile({"c"})
        if chest is not None:
            gp._open_chest(chest)
            return True

        # Door — no key needed, just toggle open/closed
        door = gp._adjacent_object_tile(set(ALL_DOORS))
        if door is not None:
            gp._toggle_door(door)
            return True

        return False

    # ------------------------------------------------------------------
    # Per-frame tile checks
    # ------------------------------------------------------------------

    def update(self):
        gp = self.gp
        tile = gp._tile_under_player()
        if tile is None:
            return

        tx, ty = tile
        t   = gp.world.rows[ty][tx]
        obj = gp.world.objects.get((tx, ty))

        stair_sym = None
        if t in ("u", "d"):
            stair_sym = t
        elif obj in ("u", "d"):
            stair_sym = obj

        is_stair = stair_sym is not None

        if not is_stair:
            self._on_stair = False
        elif not self._on_stair:
            self._on_stair = True
            self._handle_stair(stair_sym, (tx, ty))

    def flush_pending(self):
        if self._pending_map_delta == 0:
            return
        delta = self._pending_map_delta
        self._pending_map_delta = 0
        gp = self.gp
        if delta > 0:
            self._load_outdoor_map_by_index(gp.current_map_index + 1, spawn_on="d")
        else:
            self._load_outdoor_map_by_index(gp.current_map_index - 1, spawn_on="u")

    def _handle_stair(self, sym: str, tile: tuple[int, int]):
        depth = self._depth

        if sym == "u":
            self._go_up(tile)
        elif sym == "d":
            self._go_down(tile)

    # ------------------------------------------------------------------
    # Stair navigation
    # ------------------------------------------------------------------

    def _go_down(self, tile: tuple[int, int]):
        """Descend one level deeper."""
        depth = self._depth

        if depth == _DEPTH_OUTDOOR:
            # Outdoor → Dungeon L1
            cave_idx = self._get_or_create_cave(tile)
            self._enter_dungeon(cave_idx)

        elif depth == _DEPTH_DUNGEON:
            # Dungeon L1 → Deep Dungeon L2
            deep_idx = self._cave_index  # same index chain
            self._enter_deep(deep_idx)

        elif depth == _DEPTH_DEEP:
            # Deep Dungeon L2 → Mineshaft L3
            mine_idx = self._deep_index
            self._enter_mine(mine_idx)

        # Mineshaft has no down stair — do nothing

    def _go_up(self, tile: tuple[int, int]):
        """Ascend one level."""
        depth = self._depth

        if depth == _DEPTH_DUNGEON:
            self._exit_to_outdoor()
        elif depth == _DEPTH_DEEP:
            self._exit_to_dungeon()
        elif depth == _DEPTH_MINE:
            self._exit_to_deep()
        # Outdoor has no up stair

    # ------------------------------------------------------------------
    # Level transitions
    # ------------------------------------------------------------------

    def _enter_dungeon(self, cave_idx: int):
        """Outdoor → Dungeon L1 (rock walls)."""
        gp = self.gp
        gp._fade("out")

        # Save outdoor state
        self._return_outdoor_rows   = gp.raw_rows
        self._return_outdoor_layout = gp.seed_manager.layout
        self._return_spawn_tile     = gp._tile_under_player()

        self._depth      = _DEPTH_DUNGEON
        self._cave_index = cave_idx

        rows, objects = gp.seed_manager.get_cave_interior(cave_idx)
        if cave_idx in self._saved_cave_objects:
            objects = self._saved_cave_objects[cave_idx]

        cave_spawn  = _find_stair_spawn(objects, rows, stair="u")
        cave_monsters = _cave_monster_placements(
            gp.seed_manager._root_rng, cave_idx, len(rows[0]), len(rows), depth=1
        )

        gp.raw_rows = rows
        gp._reset_game_with_data(
            rows=rows,
            objects=objects,
            player_spawn=cave_spawn,
            monster_placements=cave_monsters,
            spawn_tile=cave_spawn,
            wall_type="rock",
        )
        gp._fade("in")
        gp.sound.play_cave_music()

    def _exit_to_outdoor(self):
        """Dungeon L1 → Outdoor."""
        gp = self.gp
        gp._fade("out")

        if self._cave_index is not None:
            self._saved_cave_objects[self._cave_index] = dict(gp.world.objects)

        layout     = self._return_outdoor_layout or gp.seed_manager.layout
        spawn_tile = self._return_spawn_tile

        gp.raw_rows = self._return_outdoor_rows or gp.seed_manager.outdoor_rows

        self._depth                 = _DEPTH_OUTDOOR
        self._cave_index            = None
        self._return_outdoor_rows   = None
        self._return_outdoor_layout = None
        self._return_spawn_tile     = None

        gp._reset_game_with_data(
            rows=gp.raw_rows,
            objects=layout.objects if layout else {},
            player_spawn=layout.player_spawn if layout else (2, 2),
            monster_placements=layout.monster_placements if layout else [],
            spawn_tile=spawn_tile,
            wall_type="rock",
        )
        gp._fade("in")
        gp.sound.play_music()

    def _enter_deep(self, deep_idx: int):
        """Dungeon L1 → Deep Dungeon L2 (stone walls)."""
        gp = self.gp
        gp._fade("out")

        if self._cave_index is not None:
            self._saved_cave_objects[self._cave_index] = dict(gp.world.objects)

        # Save L1 state
        self._return_dungeon_rows    = gp.raw_rows
        self._return_dungeon_objects = dict(gp.world.objects)
        self._return_dungeon_spawn   = gp._tile_under_player()

        self._depth      = _DEPTH_DEEP
        self._deep_index = deep_idx

        rows, objects = gp.seed_manager.get_deep_dungeon(deep_idx)
        if deep_idx in self._saved_deep_objects:
            objects = self._saved_deep_objects[deep_idx]

        spawn = _find_stair_spawn(objects, rows, stair="u")
        monsters = _cave_monster_placements(
            gp.seed_manager._root_rng, deep_idx, len(rows[0]), len(rows), depth=2
        )

        gp.raw_rows = rows
        gp._reset_game_with_data(
            rows=rows,
            objects=objects,
            player_spawn=spawn,
            monster_placements=monsters,
            spawn_tile=spawn,
            wall_type="stone",
        )
        gp._fade("in")
        gp.sound.play_cave_music()

    def _exit_to_dungeon(self):
        """Deep Dungeon L2 → Dungeon L1."""
        gp = self.gp
        gp._fade("out")

        if self._deep_index is not None:
            self._saved_deep_objects[self._deep_index] = dict(gp.world.objects)

        rows    = self._return_dungeon_rows
        objects = self._return_dungeon_objects or {}
        spawn   = self._return_dungeon_spawn

        self._depth                  = _DEPTH_DUNGEON
        self._deep_index             = None
        self._return_dungeon_rows    = None
        self._return_dungeon_objects = None
        self._return_dungeon_spawn   = None

        gp.raw_rows = rows
        gp._reset_game_with_data(
            rows=rows,
            objects=objects,
            player_spawn=spawn or (2, 2),
            monster_placements=[],
            spawn_tile=spawn,
            wall_type="rock",
        )
        gp._fade("in")
        gp.sound.play_cave_music()

    def _enter_mine(self, mine_idx: int):
        """Deep Dungeon L2 → Mineshaft L3 (wood walls)."""
        gp = self.gp
        gp._fade("out")

        if self._deep_index is not None:
            self._saved_deep_objects[self._deep_index] = dict(gp.world.objects)

        # Save L2 state
        self._return_deep_rows    = gp.raw_rows
        self._return_deep_objects = dict(gp.world.objects)
        self._return_deep_spawn   = gp._tile_under_player()

        self._depth      = _DEPTH_MINE
        self._mine_index = mine_idx

        rows, objects = gp.seed_manager.get_mineshaft(mine_idx)
        if mine_idx in self._saved_mine_objects:
            objects = self._saved_mine_objects[mine_idx]

        spawn = _find_stair_spawn(objects, rows, stair="u")
        monsters = _cave_monster_placements(
            gp.seed_manager._root_rng, mine_idx, len(rows[0]), len(rows), depth=3
        )

        gp.raw_rows = rows
        gp._reset_game_with_data(
            rows=rows,
            objects=objects,
            player_spawn=spawn,
            monster_placements=monsters,
            spawn_tile=spawn,
            wall_type="wood",
        )
        gp._fade("in")
        gp.sound.play_cave_music()

    def _exit_to_deep(self):
        """Mineshaft L3 → Deep Dungeon L2."""
        gp = self.gp
        gp._fade("out")

        if self._mine_index is not None:
            self._saved_mine_objects[self._mine_index] = dict(gp.world.objects)

        rows    = self._return_deep_rows
        objects = self._return_deep_objects or {}
        spawn   = self._return_deep_spawn

        self._depth               = _DEPTH_DEEP
        self._mine_index          = None
        self._return_deep_rows    = None
        self._return_deep_objects = None
        self._return_deep_spawn   = None

        gp.raw_rows = rows
        gp._reset_game_with_data(
            rows=rows,
            objects=objects,
            player_spawn=spawn or (2, 2),
            monster_placements=[],
            spawn_tile=spawn,
            wall_type="stone",
        )
        gp._fade("in")
        gp.sound.play_cave_music()

    def _load_outdoor_map_by_index(self, new_index: int, spawn_on: str | None):
        gp = self.gp
        new_index = max(0, min(new_index, len(gp.map_files) - 1))
        if new_index == gp.current_map_index:
            return

        gp._fade("out")
        gp.current_map_index = new_index

        layout = gp.seed_manager.layout
        gp.raw_rows = gp.seed_manager.outdoor_rows

        spawn_tile = None
        if spawn_on is not None:
            spawn_tile = gp._find_tile(spawn_on)

        gp._reset_game_with_data(
            rows=gp.raw_rows,
            objects=layout.objects,
            player_spawn=layout.player_spawn,
            monster_placements=layout.monster_placements,
            spawn_tile=spawn_tile,
            wall_type="rock",
        )
        gp._fade("in")

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _get_or_create_cave(self, stair_tile: tuple[int, int]) -> int:
        if stair_tile not in self._wilderness_stair_to_cave:
            self._wilderness_stair_to_cave[stair_tile] = self._next_cave_index
            self._next_cave_index += 1
        return self._wilderness_stair_to_cave[stair_tile]

    def _get_house_index_for_tile(self, tile: tuple[int, int]) -> int:
        return 0  # houses removed


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _cave_monster_placements(
    root_rng,
    cave_index: int,
    w: int,
    h: int,
    depth: int = 1,
) -> list[tuple[str, int, int]]:
    """Stronger monsters at deeper levels."""
    rng = root_rng.branch(f"cave_monsters_{cave_index}_d{depth}")
    placements = []

    if depth == 1:
        num   = rng.randint(3, 6)
        types = ["slime", "undead", "slime", "undead"]
    elif depth == 2:
        num   = rng.randint(4, 7)
        types = ["undead", "undead", "slime", "undead"]
    else:  # mineshaft — fewer but tougher
        num   = rng.randint(3, 5)
        types = ["undead", "undead", "slime"]

    for _ in range(num * 5):
        if len(placements) >= num:
            break
        tx = rng.randint(3, w - 3)
        ty = rng.randint(3, h - 3)
        if tx < 5 and ty < 5:
            continue
        mtype = rng.choice(types)
        placements.append((mtype, tx, ty))
    return placements


def _find_stair_spawn(
    objects: dict[tuple[int, int], str],
    rows: list[str],
    stair: str = "u",
) -> tuple[int, int]:
    h = len(rows)
    w = len(rows[0]) if h > 0 else 0

    for (tx, ty), sym in objects.items():
        if sym == stair:
            for dx, dy in ((0, 1), (1, 0), (-1, 0), (0, -1)):
                nx, ny = tx + dx, ty + dy
                if 0 <= nx < w and 0 <= ny < h and rows[ny][nx] not in ("#",):
                    return (nx, ny)
            return (tx, ty)

    cx, cy = w // 2, h // 2
    for r in range(max(w, h)):
        for dx in range(-r, r + 1):
            for dy in range(-r, r + 1):
                nx, ny = cx + dx, cy + dy
                if 0 <= nx < w and 0 <= ny < h and rows[ny][nx] not in ("#",):
                    return (nx, ny)
    return (2, 2)