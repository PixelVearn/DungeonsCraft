"""
shadow.py
---------
Shared "blob shadow" renderer for world entities (player, monsters, and any
future NPCs). Classic top-down retro look: a flat, low-alpha black ellipse
drawn on the ground directly under an entity's feet, *before* the entity
sprite itself is blitted on top of it.

Usage (from anywhere already drawing an entity with a camera offset):

    from shadow import draw_shadow

    draw_shadow(screen, self.rect.centerx, self.rect.bottom,
                self.tile_size, camera_offset)

`self.rect` on both Player and Monster already has its `bottom` sitting at
the entity's feet (see player.py / monster.py), so centerx/bottom is the
correct anchor with no extra bookkeeping needed.
"""
from __future__ import annotations

import pygame

# Cache built shadow surfaces per (width, height, alpha) so we're not
# allocating + drawing an ellipse every single call for every entity, every
# frame. Shadows only take a handful of distinct sizes (tile_size scales in
# discrete steps), so this cache stays tiny for the lifetime of the process.
_shadow_cache: dict[tuple[int, int, int], pygame.Surface] = {}


# A shadow is a flat mark on the GROUND, so it must never be painted onto a wall face.
# WorldMap.draw() tells us, every frame, which tiles are walls (see set_wall_test).
_wall_test = None        # (tx, ty) -> bool: "this tile is a wall"
_wall_ts = 0             # tile size the test works in (world pixels)


def set_wall_test(fn, tile_size: int) -> None:
    global _wall_test, _wall_ts
    _wall_test, _wall_ts = fn, int(tile_size)


# Optional hook: (feet_x, feet_y) -> 0..1 multiplier for ENTITY shadows (e.g. no shadow inside ripe
# wheat, see wheat_look.shadow_factor).  Only applies to callers passing the world tile size (entities);
# item drops pass a smaller size and keep their shadow.
_ground_fade = None


def set_ground_fade(fn) -> None:
    global _ground_fade
    _ground_fade = fn


def _get_shadow_surface(width: int, height: int, alpha: int) -> pygame.Surface | None:
    if width <= 0 or height <= 0:
        return None
    key = (width, height, alpha)
    surf = _shadow_cache.get(key)
    if surf is None:
        # A little padding so the ellipse's anti-aliased-looking edge (from
        # scaling) isn't clipped by the surface bounds.
        surf = pygame.Surface((width, height), pygame.SRCALPHA)
        pygame.draw.ellipse(surf, (0, 0, 0, alpha), surf.get_rect())
        _shadow_cache[key] = surf
    return surf


def draw_shadow(
    screen: pygame.Surface,
    feet_x: float,
    feet_y: float,
    tile_size: int,
    camera_offset: pygame.Vector2,
    width_ratio: float = 0.55,
    height_ratio: float = 0.30,
    alpha: int = 50,
    y_offset: int = -2,
    scale: float = 1.0,
) -> None:
    """Draw a flattened, low-alpha black ellipse under an entity's feet.

    feet_x, feet_y  — world-pixel position of the entity's feet (typically
                       rect.centerx / rect.bottom).
    tile_size       — current tile size in px, used to scale the shadow so
                       it stays consistent across display-scale changes.
    camera_offset   — the same offset used to blit the entity's own sprite.
    width_ratio / height_ratio — shadow size relative to tile_size. Height
                       is smaller than width for the classic squashed-oval
                       look rather than a plain circle.
    alpha           — 0-255. Kept low (default 50) so it reads as a soft
                       contact shadow, not a black smear.
    y_offset        — small upward nudge (in px, pre-scale) so the shadow
                       sits *under* the feet instead of centered on them.
    scale           — extra multiplier on top of width_ratio/height_ratio,
                       for callers that need the shadow to grow/shrink
                       dynamically (e.g. a bouncing item drop's shadow
                       shrinking while airborne). 1.0 = no change.
    """
    if alpha <= 0 or scale <= 0:
        return
    if _ground_fade is not None and tile_size == _wall_ts:
        alpha = int(alpha * _ground_fade(feet_x, feet_y))
        if alpha < 8:                    # the quantiser below would bump it back up to 15
            return
    width = max(2, int(tile_size * width_ratio * scale))
    height = max(2, int(tile_size * height_ratio * scale))
    # Quantize alpha to steps of 15 so fast fades (e.g. a monster's death
    # animation) reuse a handful of cached surfaces instead of generating a
    # new one on almost every frame.
    quantized_alpha = min(255, max(15, (alpha // 15) * 15))
    shadow_surf = _get_shadow_surface(width, height, quantized_alpha)
    if shadow_surf is None:
        return

    draw_x = int(feet_x - width / 2 - camera_offset.x)
    draw_y = int(feet_y - height / 2 + y_offset - camera_offset.y)

    test, ts = _wall_test, _wall_ts
    if test is not None and ts > 0:
        cam_x, cam_y = int(camera_offset.x), int(camera_offset.y)
        wx0, wy0 = draw_x + cam_x, draw_y + cam_y          # back to world pixels
        tx0, tx1 = wx0 // ts, (wx0 + width - 1) // ts
        ty0, ty1 = wy0 // ts, (wy0 + height - 1) // ts
        tiles = [(tx, ty) for ty in range(ty0, ty1 + 1) for tx in range(tx0, tx1 + 1)]
        if any(test(tx, ty) for tx, ty in tiles):
            # Part of it lies on a wall: paint it only on the ground tiles it covers.
            old = screen.get_clip()
            for tx, ty in tiles:
                if test(tx, ty):
                    continue
                cell = pygame.Rect(tx * ts - cam_x, ty * ts - cam_y, ts, ts)
                screen.set_clip(cell.clip(old))
                screen.blit(shadow_surf, (draw_x, draw_y))
            screen.set_clip(old)
            return
    screen.blit(shadow_surf, (draw_x, draw_y))