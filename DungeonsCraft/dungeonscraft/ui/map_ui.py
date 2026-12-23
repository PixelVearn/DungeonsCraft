"""
map_ui.py  --  the explorer-map screen (RMB with a map in hand).

A plain parchment that shows only two things: the target (X for treasure, castle for a stronghold)
and you.  The target is in the middle; when you are too far to fit, your marker waits on the edge
on your side.  No terrain, villages or cities.

Both kinds know their layer (a treasure is buried in the overworld, a stronghold is in the deep
layer), so above or below it the map says which way to go instead of "You are here".  In Netherfall
the map cannot place you at all.

It is held, not a screen: you keep walking with it out.  RMB or Esc puts it away, and so does
switching to another item or opening an inventory.
"""
from __future__ import annotations

import math
import random

import pygame

from dungeonscraft.gameplay import maps
from dungeonscraft.world.world_state import DEPTH_OVERWORLD, DEPTH_DEEP, DEPTH_NETHER

IW, IH = maps.IW, maps.IH

_INK = (58, 36, 22)
_RED = (172, 30, 28)
_PAPER = (196, 164, 108)          # same tan as the map item icons
_GRID = 64                        # the parchment is drawn 64x64 and scaled up, for crisp pixels
_SPAN = 220                       # world tiles from one side of the map to the other
_FADE_MS = 180
_WHITE = (255, 255, 255)

# your marker, pointing north: "#" white, "o" outline
_ARROW = ("...o...",
          "..o#o..",
          "..o#o..",
          ".o###o.",
          ".o###o.",
          "o##o##o",
          "ooo.ooo")
_TURNS = {"up": 0, "left": 90, "down": 180, "right": 270}

_CASTLE = ("#.##.#", "######", "######", "##..##", "##..##")


def _parchment() -> pygame.Surface:
    """The map item icon, drawn large: a tan sheet between two rolled ends."""
    rng = random.Random(7)
    surf = pygame.Surface((_GRID, _GRID), pygame.SRCALPHA)
    edge, light, mid, dark = (20, 14, 10), (214, 184, 126), (170, 132, 80), (138, 104, 62)

    # the sheet, narrower than the rolls
    for y in range(8, _GRID - 8):
        for x in range(4, _GRID - 4):
            d = rng.choice((-4, 0, 0, 0, 4))
            if y < 12:
                d -= (12 - y) * 9                 # shadow under the top roll
            if x >= _GRID - 8:
                d -= 14                           # shaded right side
            surf.set_at((x, y), tuple(max(0, v + d) for v in _PAPER))
        for x in (2, 3, _GRID - 4, _GRID - 3):
            surf.set_at((x, y), edge)

    # the rolls: outline, highlight, body, underside
    for top in (0, _GRID - 9):
        pygame.draw.rect(surf, edge, (0, top, _GRID, 9), border_radius=3)
        surf.fill(light, (2, top + 1, _GRID - 4, 3))
        surf.fill(mid, (2, top + 4, _GRID - 4, 2))
        surf.fill(dark, (2, top + 6, _GRID - 4, 2))
    return surf


class MapUI:
    def __init__(self, gp):
        self.gp = gp
        self.reset()

    def reset(self) -> None:
        self.open = False
        self.name: str | None = None
        self._paper: pygame.Surface | None = None
        self._opened_at = 0

    # ── opening / closing ─────────────────────────────────────────────────────

    def open_map(self, name: str) -> None:
        if self.open and self.name == name:
            self.close()                     # RMB again puts it away
            return
        if maps.get(name) is None:
            return
        self.name = name
        self.open = True
        self._opened_at = pygame.time.get_ticks()
        try:
            self.gp.sound.play_open_inventory()
        except Exception:
            pass

    def close(self) -> None:
        self.open = False
        self.name = None

    # ── input ─────────────────────────────────────────────────────────────────

    def handle_event(self, event) -> bool:
        """Only Esc is taken (so it does not pause the game); everything else plays on."""
        if self.open and event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
            self.close()
            return True
        return False

    # ── drawing ───────────────────────────────────────────────────────────────

    def _player_tile(self):
        try:
            fx, fy, _wx, _wy = self.gp._player_world_tile()
            return float(fx) - 0.5, float(fy) - 0.5
        except Exception:
            return None

    def draw(self, screen: pygame.Surface, sw: int, sh: int) -> None:
        m = maps.get(self.name) if self.name else None
        gp = self.gp
        if m is None or gp._held_item_name() != self.name or gp._any_inventory_panel_open():
            self.close()
            return
        ui = self.gp.ui
        now = pygame.time.get_ticks()
        t = min(1.0, (now - self._opened_at) / _FADE_MS)
        ease = 1 - (1 - t) ** 3

        unit = max(3, int(sh * 0.36) // _GRID)          # screen pixels per map pixel
        size = unit * _GRID
        # held on the right-hand side, so the middle of the screen stays clear
        rect = pygame.Rect(sw - size - 16 + int((1 - ease) * (size + 16)), (sh - size) // 2, size, size)
        if self._paper is None or self._paper.get_width() != size:
            self._paper = pygame.transform.scale(_parchment(), (size, size))
        screen.blit(self._paper, rect)

        def block(x, y, w, h, color):
            pygame.draw.rect(screen, color, (round(x), round(y), w, h))

        # the target, always in the middle
        cx, cy = rect.center
        if m["kind"] == maps.KIND_TREASURE:
            color = (44, 110, 48) if m.get("found") else _RED
            for i in range(-3, 4):
                for j in (i, -i):
                    block(cx + (i - 0.5) * unit, cy + (j - 0.5) * unit, unit, unit, color)
        else:
            for row, line in enumerate(_CASTLE):
                for col, ch in enumerate(line):
                    if ch == "#":
                        block(cx + (col - 3) * unit, cy + (row - 2.5) * unit, unit, unit, _INK)

        # you: kept inside the border, on the side you really are
        depth = gp.current_depth
        player = None if depth == DEPTH_NETHER else self._player_tile()
        if player is not None:
            scale = size / _SPAN
            dx, dy = (player[0] - m["wx"]) * scale, (player[1] - m["wy"]) * scale
            lim_x, lim_y = size / 2 - 8 * unit, size / 2 - 13 * unit      # sides, rolls
            far = max(abs(dx) / lim_x, abs(dy) / lim_y)
            if far > 1:
                dx, dy = dx / far, dy / far
            x, y = cx + dx, cy + dy
            if far > 1:                                 # off the map: just a small dot on the edge
                block(x - 1.5 * unit, y - 1.5 * unit, 3 * unit, 3 * unit, _INK)
                block(x - 0.5 * unit, y - 0.5 * unit, unit, unit, _WHITE)
            else:                                       # on the map: an arrow facing your way
                arrow = pygame.Surface((7, 7), pygame.SRCALPHA)
                for row, cells in enumerate(_ARROW):
                    for col, ch in enumerate(cells):
                        if ch != ".":
                            arrow.set_at((col, row), _WHITE if ch == "#" else _INK)
                arrow = pygame.transform.rotate(arrow, _TURNS.get(getattr(gp.player, "direction", "up"), 0))
                arrow = pygame.transform.scale(arrow, (7 * unit, 7 * unit))
                screen.blit(arrow, arrow.get_rect(center=(round(x), round(y))))

        n = ui.font_small.render("N", True, _INK)
        screen.blit(n, (rect.centerx - n.get_width() // 2, rect.y + 11 * unit))

        title = ui.font.render(maps.display_name(self.name), True, (240, 224, 186))
        screen.blit(title, (rect.centerx - title.get_width() // 2, rect.y - title.get_height() - 8))
        y = rect.bottom + 10
        for text in self._lines(m, player, depth):
            line = ui.font.render(text, True, (240, 224, 186))
            x = min(rect.centerx - line.get_width() // 2, sw - line.get_width() - 8)   # stay on screen
            screen.blit(line, (x, y))
            y += line.get_height() + 2

    def _lines(self, m, player, depth: int) -> list[str]:
        """The text under the map: how far across, then how far up or down."""
        if depth == DEPTH_NETHER:
            return ["The map is useless here."]
        if player is None:
            return []
        goal = DEPTH_OVERWORLD if m["kind"] == maps.KIND_TREASURE else DEPTH_DEEP
        levels = goal - depth                # > 0: the target is below you
        climb = ""
        if levels:
            n = abs(levels)
            climb = f"{n} level{'s' if n > 1 else ''} {'down' if levels > 0 else 'up'}"

        dx, dy = m["wx"] - player[0], m["wy"] - player[1]
        dist = round(math.hypot(dx, dy))
        if dist <= 2:
            if not levels:
                return ["You are here."]
            return ["Right below you." if levels > 0 else "Right above you.", f"Go {climb}."]
        ns = "south" if dy > 0 else "north"
        ew = "east" if dx > 0 else "west"
        if abs(dx) > 2 * abs(dy):
            way = ew
        elif abs(dy) > 2 * abs(dx):
            way = ns
        else:
            way = f"{ns}-{ew}"
        across = f"{dist} tiles {way}"
        return [across, f"and {climb}"] if levels else [across]