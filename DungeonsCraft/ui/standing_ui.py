"""
standing_ui.py
--------------
The village-standing page: opened with its own key (V by default, rebindable), it lists every
village the player has been to, how that village sees them, and what could still raise it.

    +-------------------------------------------------------------+
    | Village Standing                                            |
    +-------------------------------------------------------------+
    | Dawnford  you are here                            Trading open
    | Friend                      [#########-----]  next: Hero of the Village
    |   Could still help:  Slay monsters inside the village . Spend a night in a bed here
    |   Buying costs 7% less, selling pays 7% more.                |
    | Dunmere                                           No trading |
    | Outlaw                      [###-----------]  back to Stranger   (amber bar)
    |   No trading - they deal with you again in about 4 days.     |
    +-------------------------------------------------------------+

It is a normal player-facing screen, so it never shows the raw standing number or the caps: the
label, a bar, and plain-language lines. A good name shows a bar toward the NEXT tier (the top tier
fills toward "Maximum standing"), what could still raise it and what it earns you in prices. A bad
name shows the ROAD BACK instead (an amber bar toward "Stranger") with how many days until the
guards stand down, trading resumes and it is forgiven, plus what it costs you in prices.
All data comes from VillageManager.standing_rows(); this file only draws and hit-tests.
The exact numbers stay in the F3 debug overlay (admin-only later).
"""
from __future__ import annotations

import pygame

from dungeonscraft.core.fonts import pixel_font

HEADER_H = 52
FOOTER_H = 30
ROW_H = 176
TITLE_PX = 32
BODY_PX = 24
SMALL_PX = 16

COL_GOOD = (150, 235, 160)
COL_BAD = (240, 150, 130)
COL_NEUTRAL = (205, 205, 220)
COL_BACK = (232, 172, 92)            # the road-back bar for a bad name
NOTE_COLORS = {"good": (150, 200, 170), "bad": (240, 150, 130),
               "tip": (200, 190, 150), "note": (150, 142, 176)}


def _wrap(font, text: str, width: int) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        trial = (cur + " " + word).strip()
        if font.size(trial)[0] <= width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


class StandingPanel:
    def __init__(self, gp):
        self.gp = gp
        self.scroll = 0
        self._rect = pygame.Rect(0, 0, 0, 0)
        self._list_rect = pygame.Rect(0, 0, 0, 0)
        self._title_font = pixel_font(TITLE_PX)
        self._body_font = pixel_font(BODY_PX)
        self._small_font = pixel_font(SMALL_PX)
        self._n_rows = 0

    # ── state ───────────────────────────────────────────────────────────

    def open(self) -> None:
        self.scroll = 0

    # ── layout / input ──────────────────────────────────────────────────

    def _layout(self, sw: int, sh: int) -> None:
        w = min(sw - 24, 720)
        h = min(sh - 40, 520)
        self._rect = pygame.Rect((sw - w) // 2, (sh - h) // 2, w, h)
        self._list_rect = pygame.Rect(self._rect.x + 12, self._rect.y + HEADER_H,
                                      w - 24, h - HEADER_H - FOOTER_H)

    def _max_scroll(self, n: int) -> int:
        return max(0, n * ROW_H - self._list_rect.height)

    def handle_wheel(self, dy: int) -> None:
        self.scroll = max(0, min(self._max_scroll(self._n_rows), self.scroll - dy * 36))

    def handle_click(self, pos, button: int) -> str | None:
        """Returns 'close' when the click should close the page (outside it, or right click)."""
        if button in (4, 5):                                   # wheel as buttons (older pygame)
            self.handle_wheel(1 if button == 4 else -1)
            return None
        if not self._rect.collidepoint(pos) or button == 3:
            return "close"
        return None

    # ── drawing ─────────────────────────────────────────────────────────

    def draw(self, screen: pygame.Surface, key_name: str = "V") -> None:
        mgr = self.gp.villages
        sw, sh = screen.get_size()
        self._layout(sw, sh)
        body, small = self._body_font, self._small_font
        rows = mgr.standing_rows()
        self._n_rows = len(rows)

        veil = pygame.Surface((sw, sh), pygame.SRCALPHA)
        veil.fill((8, 6, 14, 150))
        screen.blit(veil, (0, 0))
        r = self._rect
        pygame.draw.rect(screen, (30, 25, 44), r, border_radius=12)
        pygame.draw.rect(screen, (118, 96, 158), r, width=2, border_radius=12)

        title = self._title_font.render("Village Standing", True, (255, 240, 206))
        screen.blit(title, (r.x + 16, r.y + (HEADER_H - title.get_height()) // 2))
        esc = small.render(f"ESC or {key_name} to close", True, (130, 122, 152))
        screen.blit(esc, (r.right - 14 - esc.get_width(), r.bottom - esc.get_height() - 6))
        if any(row.get("mode") == "back" for row in rows):
            legend = small.render("Amber bar: the road back to good standing", True, COL_BACK)
            screen.blit(legend, (r.x + 16, r.bottom - legend.get_height() - 6))

        lr = self._list_rect
        pygame.draw.rect(screen, (22, 18, 34), lr, border_radius=8)
        if not rows:
            y = lr.y + 14
            for line in _wrap(body, "You haven't been to a village yet.", lr.width - 28):
                screen.blit(body.render(line, True, (170, 160, 190)), (lr.x + 14, y))
                y += body.get_height() + 2
            y += 6
            for line in _wrap(small, "Elf villages are scattered across the overworld. Talk to the villagers: "
                                     "what you do there decides how they treat you.", lr.width - 28):
                screen.blit(small.render(line, True, (150, 142, 176)), (lr.x + 14, y))
                y += small.get_height() + 2
            return

        self.scroll = max(0, min(self._max_scroll(len(rows)), self.scroll))
        prev_clip = screen.get_clip()
        screen.set_clip(lr.inflate(-2, -2))
        y = lr.y + 3 - self.scroll
        for row in rows:
            card = pygame.Rect(lr.x + 4, y, lr.width - 16, ROW_H - 6)
            y += ROW_H
            if card.bottom < lr.y or card.top > lr.bottom:
                continue
            self._draw_row(screen, row, card)
        screen.set_clip(prev_clip)

        total = len(rows) * ROW_H
        if total > lr.height:
            bar_h = max(24, int(lr.height * lr.height / total))
            bar_y = lr.y + int((lr.height - bar_h) * (self.scroll / max(1, self._max_scroll(len(rows)))))
            pygame.draw.rect(screen, (90, 76, 120), (lr.right - 9, bar_y, 6, bar_h), border_radius=3)

    def _draw_row(self, screen: pygame.Surface, row: dict, card: pygame.Rect) -> None:
        body, small = self._body_font, self._small_font
        pygame.draw.rect(screen, (38, 32, 56) if row["here"] else (30, 25, 44), card, border_radius=8)
        pygame.draw.rect(screen, (150, 120, 190) if row["here"] else (70, 60, 96), card, width=1, border_radius=8)

        name = body.render(row["name"], True, (255, 240, 206))
        screen.blit(name, (card.x + 12, card.y + 6))
        if row["here"]:
            tag = small.render("you are here", True, (190, 170, 225))
            screen.blit(tag, (card.x + 12 + name.get_width() + 10, card.y + 6 + name.get_height() - tag.get_height() - 2))
        # Can you actually trade with this village right now? (top right)
        if row["hostile"]:
            status, scol = "Guards hostile", COL_BAD
        elif row["refuses"]:
            status, scol = "No trading", COL_BAD
        else:
            status, scol = "Trading open", NOTE_COLORS["good"]
        chip = small.render(status, True, scol)
        screen.blit(chip, (card.right - 12 - chip.get_width(), card.y + 10))

        sign = row["rep_sign"]
        bad = row["label"] in ("Distrusted", "Outlaw", "Enemy of the Village")
        good = row["label"] in ("Welcome", "Friend", "Hero of the Village")
        col = COL_GOOD if good else (COL_BAD if bad else COL_NEUTRAL)
        label = body.render(row["label"], True, col)
        ly = card.y + 6 + name.get_height() + 2
        screen.blit(label, (card.x + 12, ly))

        # bar: toward the NEXT tier for a good name, the ROAD BACK to "Stranger" for a bad one
        back = row.get("mode") == "back"
        if back:
            nxt = f"back to {row['next']}"
        else:
            nxt = f"next: {row['next']}" if row["next"] else "highest standing"
        nt_w = small.size("next: Maximum standing")[0] + 12
        bx = card.x + 12 + max(label.get_width() + 16, 190)
        bw = max(60, card.right - 12 - bx - nt_w)
        bar = pygame.Rect(bx, ly + (label.get_height() - 12) // 2, bw, 12)
        pygame.draw.rect(screen, (40, 34, 58), bar, border_radius=5)
        if row["frac"] > 0:
            pygame.draw.rect(screen, COL_BACK if back else COL_GOOD,
                             (bar.x, bar.y, max(4, int(bar.width * row["frac"])), bar.height), border_radius=5)
        pygame.draw.rect(screen, (96, 84, 124), bar, width=1, border_radius=5)
        nt = small.render(nxt, True, (160, 152, 182))
        screen.blit(nt, (bar.right + 8, bar.centery - nt.get_height() // 2))

        # plain-language lines: what it costs / earns you and how it can change
        y = ly + label.get_height() + 6
        for text, tone in row["notes"]:
            col = NOTE_COLORS.get(tone, NOTE_COLORS["note"])
            for line in _wrap(small, text, card.width - 24)[:2]:
                if y + small.get_height() > card.bottom - 2:
                    return
                screen.blit(small.render(line, True, col), (card.x + 12, y))
                y += small.get_height() + 2
            y += 2