"""
trade_ui.py
-----------
The villager trading window (Minecraft-style).

    +--------------------------------------------------------------+
    | Aelwen the Smith                              coin x 24  [ESC]|
    +-----------------------------------+--------------------------+
    | [6 apple]        -> [1 coin]  12/12 | portrait                 |
    | [2 coin]         -> [stone_sword] ...| Smith - Journeyman       |
    | ...                                 | XP ####-----  14/25      |
    |                                     | Standing: Friend (+31)   |
    +-----------------------------------+--------------------------+
    | message line / hovered-offer details                          |
    +--------------------------------------------------------------+

Left click an offer to trade once, Shift+left click to trade as many times as
you can. Mouse wheel scrolls long lists. All the rules live in
village_manager.VillageManager.execute_trade / trading.py; this file only
draws and hit-tests.
"""
from __future__ import annotations

import pygame

from dungeonscraft.gameplay import trading
from dungeonscraft.core.fonts import pixel_font

ROW_H = 50          # one offer row (was 42 - the trading window is bigger now)
HEADER_H = 56       # title bar
FOOTER_H = 62       # message line + hint line
SLOT = 38           # item slot box inside a row
ICON = 32           # item icon inside a slot

# Trading window text sizes (pixels, see fonts.py - 16/24/32 are the sharp ones)
TITLE_PX = 32
BODY_PX = 24
SMALL_PX = 16

PROFESSION_BLURB = {
    "farmer": "Grows food and saplings. Buys apples, wool, wheat, mushrooms, meat and leather. Sells bone meal.",
    "smith": "Forges tools and armor. Buys ingots.",
    "alchemist": "Brews potions. Buys flowers, glass, bones and slime balls.",
    "builder": "Sells building materials. Buys wood, planks and stone.",
    "prospector": "Sells mining gear and torches. Buys rock, coal, ore and obsidian.",
    "librarian": "Sells paper, books, bookshelves, lecterns and treasure maps. Buys sugar cane, paper, leather and books.",
}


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


def item_label(name: str) -> str:
    return name.replace("_", " ").title()


class TradePanel:
    def __init__(self, gp):
        self.gp = gp
        self.scroll = 0
        self._msg = ("", 0.0, (255, 255, 255))
        self._rows: list[tuple[pygame.Rect, int]] = []   # (screen rect, offer index)
        self._rect = pygame.Rect(0, 0, 0, 0)
        self._list_rect = pygame.Rect(0, 0, 0, 0)
        self._title_font = pixel_font(TITLE_PX)
        self._body_font = pixel_font(BODY_PX)
        self._small_font = pixel_font(SMALL_PX)
        self._hover_idx: int | None = None

    # ── state ───────────────────────────────────────────────────────────

    def open(self) -> None:
        self.scroll = 0
        self._msg = ("", 0.0, (255, 255, 255))
        self._hover_idx = None

    def set_message(self, text: str, ok: bool) -> None:
        self._msg = (text, 3.0, (150, 235, 160) if ok else (240, 150, 130))

    def tick(self, dt: float) -> None:
        t = self._msg
        if t[1] > 0:
            self._msg = (t[0], max(0.0, t[1] - dt), t[2])

    # ── layout ──────────────────────────────────────────────────────────

    def _layout(self, sw: int, sh: int) -> None:
        w = min(sw - 24, 840)
        h = min(sh - 40, 500)
        self._rect = pygame.Rect((sw - w) // 2, (sh - h) // 2, w, h)
        info_w = int(w * 0.34)
        self._list_rect = pygame.Rect(self._rect.x + 12, self._rect.y + HEADER_H,
                                      w - info_w - 30, h - HEADER_H - FOOTER_H)
        self._info_rect = pygame.Rect(self._list_rect.right + 8, self._rect.y + HEADER_H,
                                      info_w, h - HEADER_H - FOOTER_H)

    def _max_scroll(self, n: int) -> int:
        return max(0, n * ROW_H - self._list_rect.height)

    # ── input ───────────────────────────────────────────────────────────

    def handle_wheel(self, dy: int, v) -> None:
        offers = self.gp.villages.offers_for(v)
        self.scroll = max(0, min(self._max_scroll(len(offers)), self.scroll - dy * 36))

    def handle_click(self, pos, button: int, v, shift: bool) -> str | None:
        """Returns 'close' if the click should close the panel."""
        if button in (4, 5):                                   # wheel as buttons (older pygame)
            self.handle_wheel(1 if button == 4 else -1, v)
            return None
        if not self._rect.collidepoint(pos):
            return "close"
        if button == 3:
            return "close"
        if button != 1:
            return None
        for rect, idx in self._rows:
            if rect.collidepoint(pos) and self._list_rect.collidepoint(pos):
                res = self.gp.villages.execute_trade(v, idx, times=99 if shift else 1)
                self.set_message(res.message, res.ok)
                return None
        return None

    # ── drawing ─────────────────────────────────────────────────────────

    def draw(self, screen: pygame.Surface, v, mouse_pos) -> None:
        gp = self.gp
        mgr = gp.villages
        sw, sh = screen.get_size()
        self._layout(sw, sh)
        body, small = self._body_font, self._small_font

        veil = pygame.Surface((sw, sh), pygame.SRCALPHA)
        veil.fill((8, 6, 14, 150))
        screen.blit(veil, (0, 0))

        r = self._rect
        pygame.draw.rect(screen, (30, 25, 44), r, border_radius=12)
        pygame.draw.rect(screen, (118, 96, 158), r, width=2, border_radius=12)

        rec = v.record
        st = rec.trade
        prof = trading.PROFESSIONS[v.profession]

        # ── title bar ───────────────────────────────────────────────
        title = self._title_font.render(f"{v.display_name} the {prof.title}", True, (255, 240, 206))
        screen.blit(title, (r.x + 16, r.y + (HEADER_H - title.get_height()) // 2))
        coins = gp.inv_system.count_item(trading.CURRENCY)
        ci = mgr.icon(trading.CURRENCY, 28)
        ctext = self._title_font.render(f"x {coins}", True, (255, 226, 120))
        cx = r.right - 18 - 32 - ctext.get_width()
        if ci is not None:
            screen.blit(ci, (cx, r.y + (HEADER_H - 28) // 2))
        screen.blit(ctext, (cx + 32, r.y + (HEADER_H - ctext.get_height()) // 2))
        esc = small.render("ESC to close", True, (130, 122, 152))
        screen.blit(esc, (r.right - 14 - esc.get_width(), r.bottom - esc.get_height() - 6))

        # ── offers list ─────────────────────────────────────────────
        offers = mgr.offers_for(v)
        lr = self._list_rect
        pygame.draw.rect(screen, (22, 18, 34), lr, border_radius=8)
        self.scroll = max(0, min(self._max_scroll(len(offers)), self.scroll))
        self._rows = []
        prev_clip = screen.get_clip()
        screen.set_clip(lr.inflate(-2, -2))
        hover_idx = None
        y = lr.y + 3 - self.scroll
        for idx, offer in offers:
            row = pygame.Rect(lr.x + 4, y, lr.width - 16, ROW_H - 4)
            y += ROW_H
            if row.bottom < lr.y or row.top > lr.bottom:
                continue
            self._rows.append((row, idx))
            hovered = row.collidepoint(mouse_pos) and lr.collidepoint(mouse_pos)
            if hovered:
                hover_idx = idx
            self._draw_row(screen, mgr, v, idx, offer, row, hovered)
        screen.set_clip(prev_clip)
        self._hover_idx = hover_idx
        if not offers:
            t = body.render("Nothing to trade right now.", True, (170, 160, 190))
            screen.blit(t, (lr.x + 14, lr.y + 14))
        # scrollbar
        total = len(offers) * ROW_H
        if total > lr.height:
            bar_h = max(24, int(lr.height * lr.height / total))
            bar_y = lr.y + int((lr.height - bar_h) * (self.scroll / max(1, self._max_scroll(len(offers)))))
            pygame.draw.rect(screen, (90, 76, 120), (lr.right - 9, bar_y, 6, bar_h), border_radius=3)

        # ── info column ─────────────────────────────────────────────
        self._draw_info(screen, mgr, v, rec, st, prof)

        # ── bottom line ─────────────────────────────────────────────
        by = r.bottom - FOOTER_H + 4
        maxw = r.width - 32
        text, t, col = self._msg
        if t > 0 and text:
            img = self._fit(text, col, maxw)
        elif hover_idx is not None:
            img = self._fit(self._offer_sentence(mgr, v, hover_idx), (200, 205, 225), maxw)
        else:
            img = self._fit("Click an offer to trade   -   Shift+click: trade as many as you can",
                            (140, 132, 160), maxw)
        screen.blit(img, (r.x + 16, by))
        restock = "Restocks twice a day at their workstation"
        screen.blit(small.render(restock, True, (120, 112, 140)), (r.x + 16, by + 30))

    def _fit(self, text: str, color, max_w: int) -> pygame.Surface:
        """Render `text` in the body size, dropping to the small size if it would
        not fit in `max_w` pixels."""
        img = self._body_font.render(text, True, color)
        if img.get_width() > max_w:
            img = self._small_font.render(text, True, color)
        return img

    def _offer_sentence(self, mgr, v, idx) -> str:
        offer = trading.PROFESSIONS[v.profession].offers[idx]
        give, give2 = mgr.current_price(v, idx)
        get = mgr.current_get(v, idx)
        pay = f"{give[1]} {item_label(give[0])}" + (f" + {give2[1]} {item_label(give2[0])}" if give2 else "")
        return f"{pay}   ->   {get[1]} {item_label(get[0])}"

    def _count_text(self, screen, mgr, n: int, right: int, bottom: int, color=(255, 255, 255)) -> None:
        """Stack count, drawn with its bottom-right corner at (right, bottom)."""
        if n <= 1:
            return
        t = self._small_font.render(str(n), True, color)
        sh = self._small_font.render(str(n), True, (10, 8, 16))
        x, y = right - t.get_width(), bottom - t.get_height()
        for dx, dy in ((1, 1), (1, 0), (0, 1)):
            screen.blit(sh, (x + dx, y + dy))
        screen.blit(t, (x, y))

    def _draw_row(self, screen, mgr, v, idx, offer, row, hovered) -> None:
        st = v.record.trade
        left = trading.stock_left(offer, st.uses[idx])
        sold_out = left <= 0
        give, give2 = mgr.current_price(v, idx)
        get = mgr.current_get(v, idx)
        can = (not sold_out) and mgr.can_afford(v, idx)

        bg = (64, 54, 90) if (hovered and not sold_out) else ((44, 37, 62) if not sold_out else (30, 26, 40))
        pygame.draw.rect(screen, bg, row, border_radius=7)
        pygame.draw.rect(screen, (96, 82, 128) if can else (58, 50, 76), row, width=1, border_radius=7)

        def slot(name, count, x, afford_color) -> int:
            box = pygame.Rect(x, row.centery - SLOT // 2, SLOT, SLOT)
            pygame.draw.rect(screen, (18, 14, 28), box, border_radius=4)
            ic = mgr.icon(name, ICON)
            if ic is not None:
                if sold_out:
                    ic = ic.copy()
                    ic.set_alpha(100)
                screen.blit(ic, (box.x + (SLOT - ICON) // 2, box.y + (SLOT - ICON) // 2))
            self._count_text(screen, mgr, count, box.right - 1, box.bottom, afford_color)
            return box.right

        pay_ok = (255, 255, 255) if mgr._count(give[0]) >= give[1] else (255, 120, 110)
        x = slot(give[0], give[1], row.x + 8, pay_ok)
        if give2 is not None:
            plus = self._body_font.render("+", True, (200, 190, 220))
            screen.blit(plus, (x + 7, row.centery - plus.get_height() // 2))
            pay2_ok = (255, 255, 255) if mgr._count(give2[0]) >= give2[1] else (255, 120, 110)
            x = slot(give2[0], give2[1], x + 24, pay2_ok)
        ax = x + 12
        pygame.draw.polygon(screen, (210, 200, 230) if not sold_out else (90, 82, 110),
                            [(ax, row.centery - 7), (ax + 15, row.centery), (ax, row.centery + 7)])
        x = slot(get[0], get[1], ax + 25, (255, 255, 255))

        # better / worse than the base deal (green up = good for you, red down = bad)
        tr = trading.trend(offer, give, get)
        if tr < 0:
            pygame.draw.polygon(screen, (235, 110, 100), [(x + 14, row.centery - 5), (x + 24, row.centery - 5),
                                                            (x + 19, row.centery + 5)])
        elif tr > 0:
            pygame.draw.polygon(screen, (110, 220, 130), [(x + 14, row.centery + 5), (x + 24, row.centery + 5),
                                                            (x + 19, row.centery - 5)])

        # stock on the right
        if sold_out:
            txt = self._small_font.render("SOLD OUT", True, (235, 120, 110))
        else:
            txt = self._small_font.render(f"{left}/{offer.max_uses}", True,
                                          (190, 200, 220) if can else (140, 134, 160))
        screen.blit(txt, (row.right - txt.get_width() - 10, row.centery - txt.get_height() // 2))

    def _draw_info(self, screen, mgr, v, rec, st, prof) -> None:
        ir = self._info_rect
        pygame.draw.rect(screen, (22, 18, 34), ir, border_radius=8)

        # portrait
        frame = v.frames["down"][0]
        scale = 4
        pw, ph = frame.get_width() * scale // max(1, v.scale), frame.get_height() * scale // max(1, v.scale)
        portrait = pygame.transform.scale(frame, (pw, ph))
        pbox = pygame.Rect(ir.x + (ir.width - 88) // 2, ir.y + 10, 88, 88)
        pygame.draw.rect(screen, (44, 62, 70), pbox, border_radius=8)
        pygame.draw.rect(screen, (110, 96, 140), pbox, width=2, border_radius=8)
        screen.blit(portrait, (pbox.centerx - pw // 2, pbox.centery - ph // 2 + 2))

        small, body = self._small_font, self._body_font
        y = pbox.bottom + 8
        t = body.render(f"{prof.title}  -  {st.level_name}", True, (236, 228, 250))
        if t.get_width() > ir.width - 12:
            t = small.render(f"{prof.title}  -  {st.level_name}", True, (236, 228, 250))
        screen.blit(t, (ir.centerx - t.get_width() // 2, y))
        y += t.get_height() + 6

        # XP bar
        cur, need, frac = st.xp_progress()
        bar = pygame.Rect(ir.x + 14, y, ir.width - 28, 12)
        pygame.draw.rect(screen, (40, 34, 58), bar, border_radius=5)
        if frac > 0:
            pygame.draw.rect(screen, (110, 200, 130), (bar.x, bar.y, int(bar.width * frac), bar.height),
                             border_radius=5)
        pygame.draw.rect(screen, (96, 84, 124), bar, width=1, border_radius=5)
        label = "MAX LEVEL" if st.level >= trading.MAX_LEVEL else f"XP {cur}/{need}"
        lt = small.render(label, True, (190, 200, 215))
        screen.blit(lt, (ir.centerx - lt.get_width() // 2, y + 14))
        y += 40

        # reputation meter
        rep = mgr.vid_rep(v)
        nom = bool(v.record is not None and v.record.nomad)
        village = mgr.village_of(v)
        head = small.render("Trust of your settlers" if nom
                            else f"Standing in {village.name if village else 'village'}", True, (160, 152, 182))
        screen.blit(head, (ir.centerx - head.get_width() // 2, y))
        y += 19
        rb = pygame.Rect(ir.x + 14, y, ir.width - 28, 12)
        pygame.draw.rect(screen, (40, 34, 58), rb, border_radius=5)
        mid = rb.centerx
        span = rb.width // 2
        if rep >= 0:
            w = int(span * rep / trading.REP_MAX)
            pygame.draw.rect(screen, (110, 200, 130), (mid, rb.y, w, rb.height))
        else:
            w = int(span * (-rep) / abs(trading.REP_MIN))
            pygame.draw.rect(screen, (220, 100, 90), (mid - w, rb.y, w, rb.height))
        pygame.draw.line(screen, (200, 190, 220), (mid, rb.y - 2), (mid, rb.bottom + 2))
        pygame.draw.rect(screen, (96, 84, 124), rb, width=1, border_radius=5)
        lab = trading.reputation_label(rep)
        sign = "+" if rep > 0 else ""
        rt = small.render(f"{lab}  ({sign}{rep})", True,
                          (150, 235, 160) if rep >= 5 else ((240, 150, 130) if rep <= -15 else (200, 200, 215)))
        screen.blit(rt, (ir.centerx - rt.get_width() // 2, y + 15))
        y += 38
        pct = int(round((1 - trading.reputation_multiplier(rep, nom)) * 100))
        if pct != 0:
            note = f"{abs(pct)}% {'discount' if pct > 0 else 'surcharge'}"
            nt = small.render(note, True, (150, 235, 160) if pct > 0 else (240, 150, 130))
            screen.blit(nt, (ir.centerx - nt.get_width() // 2, y))
            y += 20
        spct = int(round((trading.reward_multiplier(rep, nom) - 1) * 100))
        if spct != 0:
            note = f"{abs(spct)}% {'better' if spct > 0 else 'worse'} selling prices"
            nt = small.render(note, True, (150, 235, 160) if spct > 0 else (240, 150, 130))
            screen.blit(nt, (ir.centerx - nt.get_width() // 2, y))
            y += 20
        blurb = PROFESSION_BLURB.get(v.profession)
        if blurb:
            y += 6
            pygame.draw.line(screen, (60, 52, 84), (ir.x + 14, y), (ir.right - 14, y))
            y += 8
            for line in _wrap(small, blurb, ir.width - 28):
                if y + small.get_height() > ir.bottom - 4:
                    break
                screen.blit(small.render(line, True, (150, 142, 176)), (ir.x + 14, y))
                y += small.get_linesize() + 2