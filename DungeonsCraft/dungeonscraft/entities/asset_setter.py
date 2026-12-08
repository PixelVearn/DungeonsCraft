"""
asset_setter.py
---------------
Replaces the old hardcoded-per-map-name approach with a seed-driven one.

spawn_entities_from_layout() is the new main entry point.
The old spawn_entities_from_map() is kept as a thin compatibility shim
but now delegates to the seed system.
"""

from __future__ import annotations

from pathlib import Path

from dungeonscraft.entities.monster_registry import MONSTER_CLASSES
from dungeonscraft.entities.player import Player


def create_player(
    project_dir: Path,
    tile_size: int,
    display_scale: int,
    spawn_tile: tuple[int, int] = (2, 2),
) -> "Player":
    """
    Create the player object exactly once at game start.
    Never call this again after that — reposition the existing player instead.
    """
    player_assets_dir = project_dir / "assets" / "player"
    player_pos = (spawn_tile[0] * tile_size, spawn_tile[1] * tile_size)
    return Player(player_pos, tile_size, player_assets_dir, scale=display_scale)


def spawn_entities_from_layout(
    project_dir: Path,
    rows: list[str],
    objects: dict[tuple[int, int], str],
    tile_size: int,
    display_scale: int,
    player_spawn: tuple[int, int],
    monster_placements: list[tuple[str, int, int]],
    spawn_tile: tuple[int, int] | None = None,
):
    """
    Spawn monsters from world-generator data. Never creates a Player —
    the caller repositions the existing player object instead.

    Args:
        rows               — tile rows (already generated)
        objects            — object layer dict (houses, stairs, etc.)
        player_spawn       — (tx, ty) default spawn from world layout
        monster_placements — list of (type_str, tx, ty) from world layout
        spawn_tile         — override player spawn (used on map transitions)

    Returns:
        (cleaned_rows, spawn_pos, monsters, objects)
        where spawn_pos is the (tx, ty) tile the caller should move the player to.
    """
    h = len(rows)
    w = len(rows[0]) if h > 0 else 0

    def in_bounds(tx, ty):
        return 0 <= tx < w and 0 <= ty < h

    # Water tile symbol — none of these can be occupied by player or monster.
    # Flat retro tile model: water is always '~', no shore/corner variants.
    _SOLID_TILES = {"#", "V", "~", "H", "g", "i", "b"}

    # Objects that are physically solid (player and monsters cannot occupy them)
    # Non-solid objects like coins "$", potions "p", rails, stairs "u"/"d" are allowed
    _SOLID_OBJECTS = {"#", "h", "Le", "|", "Nd", "Fd", "c", "C", "Wr", "Ws", "Ww", "Wm", "Wq", "Wo", "Wn", "Wk", "Wf",
                      "F", "Sf", "Smf", "Nf", "Ff", "Qf"}

    def is_blocked(nx, ny):
        """True if this tile cannot be occupied by player or monster."""
        if not in_bounds(nx, ny):
            return True
        if rows[ny][nx] in _SOLID_TILES:
            return True
        obj = objects.get((nx, ny))
        if obj in _SOLID_OBJECTS:
            return True
        return False

    def find_clear(sx, sy, max_radius=8):
        """Walk outward from (sx,sy) to find nearest non-blocked tile."""
        for radius in range(max_radius):
            for dy in range(-radius, radius + 1):
                for dx in range(-radius, radius + 1):
                    nx, ny = sx + dx, sy + dy
                    if not is_blocked(nx, ny):
                        return (nx, ny)
        return (sx, sy)  # fallback — best effort

    # ── Player spawn ──────────────────────────────────────────────
    spawn = spawn_tile if (spawn_tile and in_bounds(*spawn_tile)) else player_spawn
    if not in_bounds(*spawn):
        spawn = (2, 2)
    spawn = find_clear(*spawn)

    # ── Monsters ──────────────────────────────────────────────────
    monsters_dir = project_dir / "assets" / "monster"
    monsters = []
    for mtype, tx, ty in monster_placements:
        cls = MONSTER_CLASSES.get(mtype)
        if cls is None:
            continue
        nx, ny = find_clear(tx, ty, max_radius=4)
        pos_px = (nx * tile_size, ny * tile_size)
        monsters.append(cls(pos_px, tile_size, monsters_dir, scale=display_scale))

    return rows, spawn, monsters, objects


# ---------------------------------------------------------------------------
# Legacy shim  (game_panel still calls this in some code paths, so keep it)
# ---------------------------------------------------------------------------

def spawn_entities_from_map(
    project_dir: Path,
    rows: list[str],
    tile_size: int,
    display_scale: int,
    map_name: str,
    spawn_tile: tuple[int, int] | None = None,
    *,
    objects: dict[tuple[int, int], str] | None = None,
    player_spawn: tuple[int, int] = (2, 2),
    monster_placements: list[tuple[str, int, int]] | None = None,
):
    """Backwards-compatible wrapper."""
    return spawn_entities_from_layout(
        project_dir=project_dir,
        rows=rows,
        objects=objects or {},
        tile_size=tile_size,
        display_scale=display_scale,
        player_spawn=player_spawn,
        monster_placements=monster_placements or [],
        spawn_tile=spawn_tile,
    )