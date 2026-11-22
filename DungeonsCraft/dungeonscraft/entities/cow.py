import pygame

from dungeonscraft.core.image_loader import load_image
from dungeonscraft.entities.animal import Animal


class Cow(Animal):
    """
    Passive cow -- Minecraft-style, and the milk source.  A sibling of Sheep (both are
    Animals): same wandering / fleeing / lead / wheat lure / breeding, with
      * its own sprites (animal/cow1..12.png: 3 walk frames per direction),
      * a bit tougher and slower than a sheep,
      * SOUND_KIND = "cow" (moo / hurt sounds),
      * milking: RMB with an empty bucket (GamePanel._try_milk_cow) -- adults only.
    Drops (raw beef + leather) are handled by GamePanel._try_spawn_sheep_drops.
    """

    SPECIES = "cow"
    SOUND_KIND = "cow"
    DEATH_SPRITE = "cow"          # animal/cow_death1..4.png
    DEFAULT_MAX_HP = 8            # was 5
    BASE_SPEED = 28
    BASE_FLEE_SPEED = 70
    IDLE_SOUND_MIN_S = 10.0       # cows moo a little less often than sheep bleat
    IDLE_SOUND_MAX_S = 26.0

    # animal/cow{N}.png -> which direction the cow faces in that frame.
    # The two side views are told apart by where the pink muzzle and the eye
    # are: on the right in cow4-6 (faces right), on the left in cow10-12.
    FRAME_FILES = {
        "down":  (1, 2, 3),
        "right": (4, 5, 6),
        "up":    (7, 8, 9),
        "left":  (10, 11, 12),
    }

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