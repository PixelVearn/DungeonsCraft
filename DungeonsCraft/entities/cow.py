from pathlib import Path

import pygame

from dungeonscraft.core.image_loader import load_image
from dungeonscraft.entities.sheep import Sheep


class Cow(Sheep):
    """
    Passive wandering cow — Minecraft-style, and the milk source.

    Behaves exactly like a Sheep (idle wander, flees from the player when
    hit, same hit-flash / fade-out death, same chunk residency, save/load,
    collision and rescale handling), so it simply lives in the same
    `GamePanel.sheep` list -- that list is really "passive animals". The
    differences are only:

      * its own sprites (animal/cow1..12.png: 3 walk frames per direction),
      * a bit tougher and slower than a sheep,
      * SOUND_KIND = "cow", which game_panel/sound_manager use to pick the
        moo / hurt sounds instead of the sheep's bleat,
      * it can be milked: RMB with an empty bucket (see
        GamePanel._try_milk_cow), after which it moos.

    Drops (raw beef) are not handled here, same as Sheep -- see
    GamePanel._try_spawn_sheep_drops.
    """

    SOUND_KIND = "cow"

    # animal/cow{N}.png -> which direction the cow faces in that frame.
    # The two side views are told apart by where the pink muzzle and the eye
    # are: on the right in cow4-6 (faces right), on the left in cow10-12.
    FRAME_FILES = {
        "down":  (1, 2, 3),
        "right": (4, 5, 6),
        "up":    (7, 8, 9),
        "left":  (10, 11, 12),
    }

    def __init__(self, pos_px, tile_size: int, assets_dir: Path,
                 scale: int = 1, max_hp: int = 5):
        super().__init__(pos_px, tile_size, assets_dir, scale=scale, max_hp=max_hp)

        # A touch slower than a sheep, both ambling and fleeing.
        self.speed = 28 * max(1, scale)
        self.flee_speed = 70 * max(1, scale)

        # Cows moo a little less often than sheep bleat.
        self.IDLE_SOUND_MIN_S = 10.0
        self.IDLE_SOUND_MAX_S = 26.0
        self._idle_sound_t = self._rng.uniform(self.IDLE_SOUND_MIN_S, self.IDLE_SOUND_MAX_S)

    def _load_sprites(self) -> dict[str, list]:
        frames = {}
        for direction, numbers in self.FRAME_FILES.items():
            raw = [load_image(self.assets_dir / f"cow{n}.png") for n in numbers]
            frames[direction] = [
                pygame.transform.scale(
                    img, (img.get_width() * self.scale, img.get_height() * self.scale)
                )
                for img in raw
            ]
        return frames

    def on_milked(self) -> None:
        """Called when the player fills a bucket from this cow: it moos
        (game_panel plays the sound on its next update, same hook as the
        random idle moo, so it is positional and volume-scaled)."""
        if not self.dying:
            self.wants_idle_sound = True
