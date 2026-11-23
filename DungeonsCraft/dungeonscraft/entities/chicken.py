import pygame

from dungeonscraft.core.image_loader import load_image
from dungeonscraft.entities.animal import Animal


class Chicken(Animal):
    """
    Passive chicken -- a third sibling of Sheep and Cow (all Animals): same wandering /
    fleeing / lead / breeding, with
      * its own sprites (animal/chicken1..12.png, 3 walk frames per direction) and death strip,
      * small and fragile, a little quicker than a sheep and chatty (clucks often),
      * SOUND_KIND = "chicken" (calm clucks / hurt),
      * it eats and breeds on WHEAT SEEDS, not wheat (BREED_FOOD),
      * it lays an egg every EGG_MIN_S..EGG_MAX_S seconds: when the timer runs out
        `wants_to_lay` is raised and GamePanel drops the egg item and plays the plop sound
        (the same "the animal asks, the panel does it" hook as `wants_idle_sound`).
    Babies never lay. Drops (feathers) are handled by GamePanel._try_spawn_sheep_drops.
    """

    SPECIES = "chicken"
    SOUND_KIND = "chicken"
    DEATH_SPRITE = "chicken"          # animal/chicken_death1..4.png
    DEFAULT_MAX_HP = 3
    BASE_SPEED = 30
    BASE_FLEE_SPEED = 82
    IDLE_SOUND_MIN_S = 5.0
    IDLE_SOUND_MAX_S = 15.0
    BREED_FOOD = "wheat_seeds"

    HITBOX_TILES = (0.35, 0.25)
    HURTBOX_TILES = (0.5, 0.5)

    EGG_MIN_S = 90.0                  # seconds between eggs (Minecraft: 5-10 minutes; a game
    EGG_MAX_S = 210.0                 # day here is much shorter, so it is quicker)

    # Same layout as the cow's strip: the two side views are told apart by the beak / comb --
    # chicken4-6 face right, chicken10-12 face left.
    FRAME_FILES = {
        "down":  (1, 2, 3),
        "right": (4, 5, 6),
        "up":    (7, 8, 9),
        "left":  (10, 11, 12),
    }

    wants_to_lay: bool = False
    egg_t: float = 0.0

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.wants_to_lay = False
        self.egg_t = self._next_egg_delay()

    def _next_egg_delay(self) -> float:
        return self._rng.uniform(self.EGG_MIN_S, self.EGG_MAX_S)

    def _load_sprites(self) -> dict[str, list]:
        frames = {}
        for direction, numbers in self.FRAME_FILES.items():
            raw = [load_image(self.assets_dir / f"chicken{n}.png") for n in numbers]
            frames[direction] = [
                pygame.transform.scale(
                    img, (img.get_width() * self.scale, img.get_height() * self.scale)
                )
                for img in raw
            ]
        return frames

    def update(self, dt, *args, **kwargs):
        super().update(dt, *args, **kwargs)
        if self.dying or self.is_baby:
            return
        self.egg_t -= dt
        if self.egg_t <= 0:
            self.wants_to_lay = True
            self.egg_t = self._next_egg_delay()
