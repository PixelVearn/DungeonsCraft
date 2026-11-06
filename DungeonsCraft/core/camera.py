import pygame


class Camera:
    """
    Smooth camera that follows the player.

    For infinite overworld: NO clamping — the world is always larger than
    the screen so we never hit an edge, and clamping during chunk transitions
    was causing the one-frame position pull/snap bug.

    For bounded dungeons: clamp is still applied when clamp=True is passed.
    """

    def __init__(self, screen_w: int, screen_h: int):
        self.screen_w = screen_w
        self.screen_h = screen_h
        self.offset = pygame.Vector2(0, 0)

    def update(self, target_rect: pygame.Rect,
               world_px_w: int, world_px_h: int,
               clamp: bool = False,
               screen_w: int = 0, screen_h: int = 0):
        # Accept live screen dimensions each frame so fullscreen/resize
        # changes are picked up immediately without any restart.
        if screen_w > 0:
            self.screen_w = screen_w
        if screen_h > 0:
            self.screen_h = screen_h

        ox = target_rect.centerx - self.screen_w // 2
        oy = target_rect.centery - self.screen_h // 2

        if clamp:
            ox = max(0, min(ox, world_px_w  - self.screen_w))
            oy = max(0, min(oy, world_px_h - self.screen_h))

        self.offset.update(ox, oy)