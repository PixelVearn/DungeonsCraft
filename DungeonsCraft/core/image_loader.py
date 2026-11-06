from pathlib import Path

import pygame


# Asset-loading helpers.
# Keeping this in a separate file lets the rest of the game stay focused on gameplay.


def load_image(path: Path, size=None):
    """Load an image from disk.

    - If `size` is provided, the image is scaled to that size.
    - If the file can't be loaded, we return a magenta placeholder surface so the
      game can still run.
    """
    try:
        img = pygame.image.load(str(path)).convert_alpha()
        if size is not None:
            img = pygame.transform.scale(img, size)
        return img
    except Exception:
        # Placeholder (magenta) makes missing assets very visible.
        if size is None:
            size = (32, 32)
        surf = pygame.Surface(size, pygame.SRCALPHA)
        surf.fill((255, 0, 255, 255))
        return surf


# Decoded + scaled sprite strips, shared between every instance of a monster
# type. A monster spawns with up to ~30 frames; without this cache each of the
# dozens of monsters in a chunk would re-read and re-scale the same PNGs.
# Cached surfaces are SHARED, so callers must never modify them in place
# (copy() first before set_alpha / flip, as Monster.draw does).
_FRAME_CACHE: dict = {}


def load_frames(directory: Path, template: str, indices, scale: int = 1) -> list:
    """Load a numbered strip of sprite frames.

    `template` is a filename with one `{}` placeholder, filled in with each
    value of `indices` -- e.g. load_frames(dir, "elf{}.png", range(1, 4)).
    Frames are listed explicitly by number instead of globbed so they can
    never end up in the wrong order (a plain sort puts elf10 before elf2).

    Each frame is enlarged by the integer factor `scale` (pixel-art friendly).
    A missing file becomes load_image's magenta placeholder, so a typo in a
    filename is obvious in-game rather than crashing the whole game.
    """
    frames = []
    for i in indices:
        path = Path(directory) / template.format(i)
        key = (str(path), scale)
        img = _FRAME_CACHE.get(key)
        if img is None:
            img = load_image(path)
            if scale != 1:
                img = pygame.transform.scale(
                    img, (img.get_width() * scale, img.get_height() * scale))
            _FRAME_CACHE[key] = img
        frames.append(img)
    return frames
