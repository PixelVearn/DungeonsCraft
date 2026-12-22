"""
map_ui.py  --  the explorer-map screen (RMB with a map in hand).

A plain parchment that shows only two things: the target (X for treasure, castle for a stronghold)
and you.  The target is in the middle; when you are too far to fit, your marker waits on the edge
on your side.  No terrain, villages or cities.

Same lifecycle as ui/book_ui.py: `open`, `reset()`, `handle_event()`, `draw()`.
"""
from __future__ import annotations

import math
import random

import pygame

from dungeonscraft.gameplay import maps

IW, IH = maps.IW, maps.IH

_INK = (58, 36, 22)
_RED = (172, 30, 28)
_PAPER = (196, 164, 108)          # same tan as the map item icons
_GRID = 64                        # the parchment is drawn 64x64 and scaled up, for crisp pixels
_SPAN = 220                       # world tiles from one side of the map to the other
_FADE_MS = 180

_CASTLE = ("#.##.#", "######", "######", "##..##", "##..##")


def _parchment() -> pygame.Surface:
    rng = random.Random(7)
    surf = pygame.Surface((_GRID, _GRID))
    for y in range(_GRID):
        for x in range(_GRID):
            edge = min(x, y, _GRID - 1 - x, _GRID - 1 - y)
            d = rng.choice((-4, 0, 0, 0, 4)) - max(0, 7 - edge) * 7
            surf.set_at((x, y), tuple(max(0, v + d) for v in _PAPER))
    pygame.draw.rect(surf, _INK, surf.get_rect(), 1)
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
        if maps.get(name) is None:
            return
        gp = self.gp
        self.name = name
        self.open = True
        self._opened_at = pygame.time.get_ticks()
        # one modal at a time, like the book screen
        gp._close_inventory()
        gp.chest_open = False
        gp.crafting_table_open = False
        gp.anvil_open = False
        gp.furnace_open = False
        try:
            gp.sound.play_open_inventory()
        except Exception:
            pass

    def close(self) -> None:
        self.open = False
        self.name = None

    # ── input ─────────────────────────────────────────────────────────────────

    def handle_event(self, event) -> bool:
        if not self.open:
            return False
        if event.type == pygame.KEYDOWN:
            if event.key in (pygame.K_ESCAPE, pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_e, pygame.K_SPACE):
                self.close()
            return True
        if event.type == pygame.MOUSEBUTTONDOWN:
            self.close()
            return True
        if event.type == pygame.MOUSEWHEEL:
            return True
        return False

    # ── drawing ───────────────────────────────────────────────────────────────

    def _player_tile(self):
        try:
            _fx, _fy, wx, wy = self.gp._player_world_tile()
            return float(wx), float(wy)
        except Exception:
            return None

    def draw(self, screen: pygame.Surface, sw: int, sh: int) -> None:
        m = maps.get(self.name) if self.name else None
        if m is None:
            self.close()
            return
        ui = self.gp.ui
        now = pygame.time.get_ticks()
        t = min(1.0, (now - self._opened_at) / _FADE_MS)
        ease = 1 - (1 - t) ** 3

        shade = pygame.Surface((sw, sh), pygame.SRCALPHA)
        shade.fill((0, 0, 0, int(150 * ease)))
        screen.blit(shade, (0, 0))

        unit = max(4, min(sw - 40, sh - 110) * 8 // (10 * _GRID))   # screen pixels per map pixel
        size = unit * _GRID
        rect = pygame.Rect((sw - size) // 2, (sh - size) // 2 + int((1 - ease) * 40), size, size)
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
        player = self._player_tile()
        if player is not None:
            scale = size / _SPAN
            dx, dy = (player[0] - m["wx"]) * scale, (player[1] - m["wy"]) * scale
            limit = size / 2 - 5 * unit
            far = max(abs(dx), abs(dy)) / limit
            if far > 1:
                dx, dy = dx / far, dy / far
            r = unit * (1.6 if far > 1 else 2.2) + unit * 0.3 * math.sin(now / 300.0)
            pos = (round(cx + dx), round(cy + dy))
            pygame.draw.circle(screen, _INK, pos, round(r + unit * 0.7))
            pygame.draw.circle(screen, (255, 255, 255), pos, round(r))

        n = ui.font_big.render("N", True, _INK)
        screen.blit(n, (rect.centerx - n.get_width() // 2, rect.y + 2 * unit))

        title = ui.font_big.render(maps.display_name(self.name), True, (240, 224, 186))
        screen.blit(title, (rect.centerx - title.get_width() // 2, rect.y - title.get_height() - 8))
        line = ui.font.render(self._line(m, player), True, (240, 224, 186))
        screen.blit(line, (rect.centerx - line.get_width() // 2, rect.bottom + 10))

    def _line(self, m, player) -> str:
        if player is None:
            return ""
        dx, dy = m["wx"] - player[0], m["wy"] - player[1]
        dist = round(math.hypot(dx, dy))
        if dist <= 2:
            return "You are here."
        ns = "south" if dy > 0 else "north"
        ew = "east" if dx > 0 else "west"
        if abs(dx) > 2 * abs(dy):
            way = ew
        elif abs(dy) > 2 * abs(dx):
            way = ns
        else:
            way = f"{ns}-{ew}"
        return f"{dist} tiles {way}"