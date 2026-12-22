"""
map_ui.py  --  the explorer-map screen (RMB with a map in hand).

A parchment with a chart of the area: one coloured square per chunk (grass, desert, sea, coast), the
villages and cities, a red X on the target, and a blinking dot for YOU -- so you can walk until the
dot sits on the X.  When you are further away than the chart reaches, an arrow at its edge points
the way.  Underneath: how far and which direction, and what to do there.

Same lifecycle as ui/book_ui.py: `open`, `reset()`, `handle_event()` (returns True when it ate the
event), `draw()`.  Any click, Esc, E or Enter puts the map away.
"""
from __future__ import annotations

import math

import pygame

from dungeonscraft.gameplay import maps

IW, IH = maps.IW, maps.IH

_PARCHMENT = (228, 208, 160)
_PARCHMENT_DARK = (198, 170, 112)
_INK = (74, 48, 26)
_RED = (196, 38, 34)

# chart size in chunks: always at least this much around the target, never more than this
_MIN_CHUNKS = (7, 5)
_MAX_CHUNKS = (19, 11)


def _biome_color(biome: str) -> tuple[int, int, int]:
    if biome.startswith("sea"):
        return (86, 134, 184)
    if biome == "desert":
        return (222, 200, 136)
    if biome.startswith("coast"):
        return (146, 182, 120)
    return (122, 168, 92)


def _shade(c, d):
    return tuple(max(0, min(255, v + d)) for v in c)


class MapUI:
    def __init__(self, gp):
        self.gp = gp
        self.reset()

    def reset(self) -> None:
        self.open = False
        self.name: str | None = None
        self._terrain: pygame.Surface | None = None
        self._terrain_key = None

    # ── opening / closing ─────────────────────────────────────────────────────

    def open_map(self, name: str) -> None:
        if maps.get(name) is None:
            return
        gp = self.gp
        self.name = name
        self.open = True
        self._terrain = None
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
        self._terrain = None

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

    # ── chart geometry ────────────────────────────────────────────────────────

    def _player_tile(self):
        try:
            _fx, _fy, wx, wy = self.gp._player_world_tile()
            return int(wx), int(wy)
        except Exception:
            return None

    def _bounds(self, m, player):
        """Chunk rectangle (cx0, cx1, cy0, cy1) the chart shows."""
        half_w, half_h = _MIN_CHUNKS[0] // 2, _MIN_CHUNKS[1] // 2
        cx0, cx1 = m["cx"] - half_w, m["cx"] + half_w
        cy0, cy1 = m["cy"] - half_h, m["cy"] + half_h
        if player is not None:
            pcx, pcy = player[0] // IW, player[1] // IH
            nx0, nx1 = min(cx0, pcx - 1), max(cx1, pcx + 1)
            ny0, ny1 = min(cy0, pcy - 1), max(cy1, pcy + 1)
            if nx1 - nx0 + 1 <= _MAX_CHUNKS[0] and ny1 - ny0 + 1 <= _MAX_CHUNKS[1]:
                cx0, cx1, cy0, cy1 = nx0, nx1, ny0, ny1        # you are on the chart too
        return cx0, cx1, cy0, cy1

    def _build_terrain(self, bounds, cell: int) -> pygame.Surface:
        ws = self.gp.world_state
        cx0, cx1, cy0, cy1 = bounds
        surf = pygame.Surface(((cx1 - cx0 + 1) * cell, (cy1 - cy0 + 1) * cell))
        for cy in range(cy0, cy1 + 1):
            for cx in range(cx0, cx1 + 1):
                base = _biome_color(ws.get_chunk_biome(cx, cy))
                col = _shade(base, 7 if (cx + cy) % 2 else -7)
                r = pygame.Rect((cx - cx0) * cell, (cy - cy0) * cell, cell, cell)
                surf.fill(col, r)
        # chunk grid, faint
        for i in range(cx1 - cx0 + 2):
            pygame.draw.line(surf, _shade(_PARCHMENT_DARK, -40), (i * cell, 0), (i * cell, surf.get_height()), 1)
        for j in range(cy1 - cy0 + 2):
            pygame.draw.line(surf, _shade(_PARCHMENT_DARK, -40),
                             (0, j * cell), (surf.get_width(), j * cell), 1)
        # villages and cities
        for cy in range(cy0, cy1 + 1):
            for cx in range(cx0, cx1 + 1):
                x, y = (cx - cx0) * cell + cell // 2, (cy - cy0) * cell + cell // 2
                if ws.city_planner.center_of(cx, cy) is not None:
                    pygame.draw.rect(surf, _INK, (x - 5, y - 4, 11, 9))
                    pygame.draw.rect(surf, (210, 190, 150), (x - 4, y - 3, 9, 7))
                    pygame.draw.rect(surf, _INK, (x - 5, y - 7, 3, 3))
                    pygame.draw.rect(surf, _INK, (x + 3, y - 7, 3, 3))
                elif ws.village_planner.is_village_chunk(cx, cy):
                    pygame.draw.polygon(surf, _INK, [(x - 5, y), (x, y - 5), (x + 5, y)])
                    pygame.draw.rect(surf, _INK, (x - 4, y, 9, 5))
                    pygame.draw.rect(surf, (210, 190, 150), (x - 3, y + 1, 7, 3))
        return surf

    # ── drawing ───────────────────────────────────────────────────────────────

    def draw(self, screen: pygame.Surface, sw: int, sh: int) -> None:
        m = maps.get(self.name) if self.name else None
        if m is None:
            self.close()
            return
        ui = self.gp.ui
        shade = pygame.Surface((sw, sh), pygame.SRCALPHA)
        shade.fill((0, 0, 0, 150))
        screen.blit(shade, (0, 0))

        pw, ph = min(sw - 40, max(780, int(sw * 0.58))), min(sh - 40, max(560, int(sh * 0.68)))
        panel = pygame.Rect((sw - pw) // 2, (sh - ph) // 2, pw, ph)
        pygame.draw.rect(screen, _PARCHMENT_DARK, panel.inflate(10, 10), border_radius=10)
        pygame.draw.rect(screen, _PARCHMENT, panel, border_radius=8)
        pygame.draw.rect(screen, _INK, panel, width=2, border_radius=8)

        title = maps.display_name(self.name)
        t = ui.font_big.render(title, True, _INK)
        screen.blit(t, (panel.centerx - t.get_width() // 2, panel.y + 10))

        foot_h = 78
        chart = pygame.Rect(panel.x + 18, panel.y + 16 + t.get_height(), pw - 36,
                            ph - 16 - t.get_height() - foot_h - 10)
        player = self._player_tile()
        bounds = self._bounds(m, player)
        cx0, cx1, cy0, cy1 = bounds
        ncx, ncy = cx1 - cx0 + 1, cy1 - cy0 + 1
        cell = max(6, min(chart.w // ncx, chart.h // ncy))
        ox = chart.x + (chart.w - ncx * cell) // 2
        oy = chart.y + (chart.h - ncy * cell) // 2
        key = (bounds, cell)
        if self._terrain is None or self._terrain_key != key:
            self._terrain = self._build_terrain(bounds, cell)
            self._terrain_key = key
        screen.blit(self._terrain, (ox, oy))
        frame = pygame.Rect(ox, oy, ncx * cell, ncy * cell)
        pygame.draw.rect(screen, _INK, frame.inflate(4, 4), width=3)

        def to_px(wx: float, wy: float):
            return (ox + (wx + 0.5 - cx0 * IW) / IW * cell,
                    oy + (wy + 0.5 - cy0 * IH) / IH * cell)

        # the X
        tx, ty = to_px(m["wx"], m["wy"])
        if m.get("found"):
            pygame.draw.circle(screen, (40, 120, 50), (int(tx), int(ty)), 9, 3)
        else:
            arm = 8
            pulse = 1 + int(1.5 * (0.5 + 0.5 * math.sin(pygame.time.get_ticks() / 260.0)))
            for off in (-1, 0, 1):
                pygame.draw.line(screen, _RED, (tx - arm, ty - arm + off), (tx + arm, ty + arm + off), 3)
                pygame.draw.line(screen, _RED, (tx - arm, ty + arm + off), (tx + arm, ty - arm + off), 3)
            pygame.draw.circle(screen, _RED, (int(tx), int(ty)), arm + 4 + pulse, 1)

        # you
        if player is not None:
            px_, py_ = to_px(player[0], player[1])
            if frame.collidepoint(px_, py_):
                if (pygame.time.get_ticks() // 350) % 2 == 0:
                    pygame.draw.circle(screen, (255, 255, 255), (int(px_), int(py_)), 6)
                    pygame.draw.circle(screen, (30, 90, 220), (int(px_), int(py_)), 4)
            else:                                           # off the chart: an arrow at the edge, towards the X
                ang = math.atan2(ty - py_, tx - px_)
                cxm, cym = frame.center
                # the arrow sits on the chart's edge on YOUR side and points in, towards the X
                dirx, diry = -math.cos(ang), -math.sin(ang)
                k = min((frame.w / 2 - 14) / max(abs(dirx), 1e-6), (frame.h / 2 - 14) / max(abs(diry), 1e-6))
                ax, ay = cxm + dirx * k, cym + diry * k
                tip = (ax - dirx * 10, ay - diry * 10)
                left = (ax + (diry) * 7, ay - (dirx) * 7)
                right = (ax - (diry) * 7, ay + (dirx) * 7)
                pygame.draw.polygon(screen, (30, 90, 220), [tip, left, right])
                pygame.draw.polygon(screen, (255, 255, 255), [tip, left, right], 1)

        # compass
        cr = (frame.right - 26, frame.y + 28)
        pygame.draw.circle(screen, _PARCHMENT, cr, 18)
        pygame.draw.circle(screen, _INK, cr, 18, 2)
        pygame.draw.polygon(screen, _RED, [(cr[0], cr[1] - 14), (cr[0] - 5, cr[1] + 2), (cr[0] + 5, cr[1] + 2)])
        pygame.draw.polygon(screen, _INK, [(cr[0], cr[1] + 14), (cr[0] - 5, cr[1] - 2), (cr[0] + 5, cr[1] - 2)])
        n = ui.font_small.render("N", True, _INK)
        screen.blit(n, (cr[0] - n.get_width() // 2, cr[1] - 33))

        # text underneath
        lines = self._lines(m, player)
        y = panel.bottom - foot_h
        for text, color in lines:
            img = ui.font.render(text, True, color)
            screen.blit(img, (panel.centerx - img.get_width() // 2, y))
            y += img.get_height() + 3

    def _lines(self, m, player):
        kind = m["kind"]
        out = []
        if player is not None:
            dx, dy = m["wx"] - player[0], m["wy"] - player[1]
            if abs(dx) <= 2 and abs(dy) <= 2:
                out.append(("You are standing right on the X.", (150, 30, 30)))
            else:
                parts = []
                if abs(dx) > 2:
                    parts.append(f"{abs(dx)} tiles {'east' if dx > 0 else 'west'}")
                if abs(dy) > 2:
                    parts.append(f"{abs(dy)} tiles {'south' if dy > 0 else 'north'}")
                out.append(("The X is " + " and ".join(parts) + ".", _INK))
        if kind == maps.KIND_TREASURE:
            if m.get("found"):
                out.append(("You dug up this treasure already.", (40, 110, 50)))
            else:
                out.append(("Something is buried under the X. Dig the grass, then the dirt.", _INK))
        else:
            out.append(("A stronghold lies deep beneath the X: find stairs down.", _INK))
        out.append(("Click or press Esc to put the map away.", (120, 96, 64)))
        return out
