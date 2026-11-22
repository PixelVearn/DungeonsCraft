import pygame

from dungeonscraft.core.image_loader import load_image
from dungeonscraft.entities.animal import Animal


class Sheep(Animal):
    """Passive sheep.  Everything shared with the cow (wandering, fleeing, lead,
    wheat lure, breeding, babies) lives in Animal; this only adds its sprites.
    Drops (wool + raw mutton) are handled by GamePanel._try_spawn_sheep_drops."""

    SPECIES = "sheep"
    SOUND_KIND = "sheep"
    DEATH_SPRITE = "sheep"        # animal/sheep_death1..4.png
    DEFAULT_MAX_HP = 6            # was 4
    BASE_SPEED = 32
    BASE_FLEE_SPEED = 78
    IDLE_SOUND_MIN_S = 8.0
    IDLE_SOUND_MAX_S = 20.0

    def _load_sprites(self) -> dict[str, list]:
        # 3 walk frames/direction: sheep_down1/2/3.png etc.
        frames = {}
        for direction in ("down", "up", "left", "right"):
            raw = [load_image(self.assets_dir / f"sheep_{direction}{n}.png")
                   for n in (1, 2, 3)]
            frames[direction] = [
                pygame.transform.scale(
                    img, (img.get_width() * self.scale, img.get_height() * self.scale)
                )
                for img in raw
            ]
        return frames