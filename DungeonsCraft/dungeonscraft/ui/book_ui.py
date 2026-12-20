"""
book_ui.py
----------
The open-book screen, modelled on Minecraft's book GUI: a leather-bound book lying open,
two pages side by side with a spine between them.

    +==============================================+
    ||  Page text ...      |||    Page text ...   ||
    ||                     |||                    ||
    ||  [<]          1     |||    2          [>]  ||
    +==============================================+
                    [ Done ]  [ Sign ]

On a narrow window it falls back to one page at a time.

Two modes
  edit  Opened by right-clicking a LECTERN while holding a plain Book or ANY written book.
        Type to write; the text flows from the left page onto the right page and on to new
        pages, as many as you like. PageUp/PageDown or the arrows turn the spread.
        "Done" saves. "Sign" (or "Title" on an already signed book) names the book.
        A signed book is NOT locked: come back to a lectern any time to add more.
  read  Opened by right-clicking while HOLDING a written book. No lectern needed.

Data lives in gameplay/books.py. This file only handles input and drawing; game_panel.py
just forwards events / draw calls and the "open" requests.
As in the sign editor, the cursor always sits at the END of the page being written.
"""
from __future__ import annotations

import pygame

from dungeonscraft.gameplay import books

# ── fixed geometry (text wrapping must not depend on the window size, or a page saved on one
#    screen could overflow on another) ───────────────────────────────────────────────────────
TEXT_W = 280
PAD_X = 28
PAD_TOP = 26
PAD_BOTTOM = 40            # room for the page number and the turn arrows
PAGE_W = TEXT_W + 2 * PAD_X
GUTTER = 18                # the spine between the two pages
COVER_PAD = 14             # leather border around the pages
SPREAD_W = 2 * PAGE_W + GUTTER + 2 * COVER_PAD
BTN_W, BTN_H = 110, 32

# ── palette ─────────────────────────────────────────────────────────────────────────────────
PAPER = (221, 199, 152)
PAPER_DARK = (168, 136, 92)       # shading toward the spine
PAPER_LINE = (196, 170, 122)
EDGE = [(200, 178, 132), (176, 150, 106), (150, 124, 86)]   # stacked page edges
LEATHER = (101, 62, 38)
LEATHER_HI = (138, 92, 58)
LEATHER_LO = (66, 38, 22)
SPINE = (74, 44, 26)
OUTLINE = (36, 20, 12)
INK = (52, 34, 22)
MUTED = (122, 98, 70)
BTN = (176, 124, 82)
BTN_HOVER = (206, 160, 112)
BTN_OFF = (150, 138, 118)


def _mix(a, b, t: float):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def wrap_text(text: str, font: pygame.font.Font, width: int) -> list[str]:
    """Word-wrap `text` to `width` pixels. Honors "\\n"; hard-breaks words wider than a whole
    line. Always returns at least one (maybe empty) line."""
    lines: list[str] = []
    for para in text.split("\n"):
        cur = ""
        for word in para.split(" "):
            trial = word if not cur else cur + " " + word
            if font.size(trial.rstrip())[0] <= width:
                cur = trial
                continue
            if cur:
                lines.append(cur)
                cur = ""
            while word and font.size(word)[0] > width:
                k = len(word)
                while k > 1 and font.size(word[:k])[0] > width:
                    k -= 1
                lines.append(word[:k])
                word = word[k:]
            cur = word
        lines.append(cur)
    return lines


class BookUI:
    def __init__(self, gp):
        self.gp = gp
        self.reset()

    # ── state ────────────────────────────────────────────────────────────────

    def reset(self) -> None:
        self.open = False
        self.mode = "read"                 # "edit" | "read"
        self.src_name: str | None = None   # "book" (blank) or an existing written_book_<id>
        self.slot = 0                      # hotbar slot the book was in when opened
        self.pages: list[str] = [""]
        self.page = 0                      # the page being written / the first page shown
        self.signing = False
        self.title = ""
        self.spread_mode = True            # two pages per screen (False on a narrow window)

    @property
    def _font(self) -> pygame.font.Font:
        return self.gp.ui.font

    @property
    def _small(self) -> pygame.font.Font:
        return self.gp.ui.font_small

    def _line_h(self) -> int:
        return self._font.get_linesize() + 5

    def _page_h(self) -> int:
        return PAD_TOP + books.PAGE_LINES * self._line_h() + PAD_BOTTOM

    @staticmethod
    def _spread_fits(sw: int) -> bool:
        return sw >= SPREAD_W + 24

    def _signed_src(self) -> bool:
        return books.is_signed(self.src_name)

    # ── opening ──────────────────────────────────────────────────────────────

    def open_read(self, name: str) -> None:
        b = books.get(name)
        if b is None:
            return
        self._begin("read", name, list(b["pages"]))

    def open_edit(self, name: str) -> None:
        """`name` is the plain "book" item or any written book (signed or not)."""
        if name == "book":
            pages = [""]
        else:
            b = books.get(name)
            if b is None:
                return
            pages = list(b["pages"])
        self._begin("edit", name, pages)

    def _begin(self, mode: str, name: str, pages: list[str]) -> None:
        gp = self.gp
        self.mode = mode
        self.src_name = name
        self.slot = gp._selected_slot
        self.pages = pages or [""]
        self.page = 0
        self.signing = False
        b = books.get(name)
        self.title = (b or {}).get("title", "") if (b and b.get("signed")) else ""
        self.spread_mode = self._spread_fits(gp.screen.get_width())
        self.open = True
        # one modal at a time, same as the sign editor
        gp._close_inventory()
        gp.chest_open = False
        gp.crafting_table_open = False
        gp.anvil_open = False
        gp.furnace_open = False
        self._sfx("play_open_inventory")

    def _sfx(self, method: str) -> None:
        fn = getattr(getattr(self.gp, "sound", None), method, None)
        if callable(fn):
            try:
                fn()
            except Exception:
                pass

    # ── page logic ───────────────────────────────────────────────────────────

    def _base(self) -> int:
        """Index of the first page on screen (the left page of the spread)."""
        return self.page - (self.page % 2) if self.spread_mode else self.page

    def _step(self) -> int:
        return 2 if self.spread_mode else 1

    def _fits(self, text: str) -> bool:
        return len(wrap_text(text, self._font, TEXT_W)) <= books.PAGE_LINES

    def _has_prev(self) -> bool:
        return self._base() > 0

    def _has_next(self) -> bool:
        target = self._base() + self._step()
        if target < len(self.pages):
            return True
        # writing: the arrow on the last spread always opens a fresh one
        return self.mode == "edit" and target < books.MAX_PAGES

    def _flip(self, direction: int) -> None:
        base, step = self._base(), self._step()
        if direction < 0:
            if base > 0:
                self.page = max(0, base - step)
            return
        target = base + step
        if target < len(self.pages):
            self.page = target
        elif self._has_next():
            while len(self.pages) <= target:          # add blank pages up to the new spread
                self.pages.append("")
            self.page = target

    def _type(self, ch: str) -> None:
        cur = self.pages[self.page]
        if ch == " " and not cur:
            return                                   # no leading spaces on a page
        if self._fits(cur + ch):
            self.pages[self.page] = cur + ch
            return
        if len(self.pages) >= books.MAX_PAGES or ch == " ":
            return
        # page is full: carry on at the top of the next page (the right-hand one in a spread)
        self.pages.insert(self.page + 1, "" if ch == "\n" else ch)
        self.page += 1

    def _backspace(self) -> None:
        cur = self.pages[self.page]
        if cur:
            self.pages[self.page] = cur[:-1]
        elif self.page > 0 and len(self.pages) > 1:
            del self.pages[self.page]
            self.page -= 1

    def _has_text(self) -> bool:
        return any(p.strip() for p in self.pages)

    # ── committing / closing ─────────────────────────────────────────────────

    def close(self) -> None:
        self.reset()

    def close_saving(self) -> None:
        """Close from outside the screen's own input handling without losing typed text."""
        if self.open and self.mode == "edit" and not self.signing:
            self._commit(sign=False)
        else:
            self.close()

    def _author(self) -> str:
        s = getattr(self.gp, "settings", None)
        return (getattr(s, "player_name", "") or "").strip() or books.DEFAULT_AUTHOR

    def _commit(self, sign: bool = False) -> None:
        """Save what was written, then close. Plain book + no text = nothing happens."""
        gp = self.gp
        pages = books.clean_pages(self.pages)
        changed = False
        if books.is_book(self.src_name):                       # an existing written book
            changed = books.update(self.src_name, pages, signed=True if sign else None,
                                   title=self.title, author=self._author())
        elif self._has_text():                                 # a blank book got written in
            new_name = books.create(pages, signed=sign, title=self.title.strip(),
                                    author=self._author())
            self._swap_held_book(new_name)
            changed = True
        self.close()
        if changed:
            if sign:
                self._sfx("play_place")
            try:
                gp.save_manager.autosave(gp, reason="book edit")
            except Exception:
                pass

    def _swap_held_book(self, new_name: str) -> None:
        """Replace ONE plain book in the slot it was opened from with `new_name`."""
        gp = self.gp
        inv = gp.inv_system
        slot = self.slot
        cur = inv.slots[slot] if 0 <= slot < len(inv.slots) else None
        if cur is not None and cur[0] == "book":
            gp._remove_item_from_slot(slot, 1)
            if inv.slots[slot] is None:                        # keep it in the same hotbar slot
                inv.slots[slot] = (new_name, 1)
                inv.inventory[new_name] = inv.inventory.get(new_name, 0) + 1
                return
        left = gp._add_item(new_name, 1)
        if left:
            gp._toss_item_in_front(new_name, 1)                # inventory full: drop it at your feet

    # ── layout ───────────────────────────────────────────────────────────────

    def _layout(self, sw: int, sh: int) -> dict:
        self.spread_mode = self._spread_fits(sw)
        page_h = self._page_h()
        n_cols = 2 if self.spread_mode else 1
        area_w = n_cols * PAGE_W + (GUTTER if self.spread_mode else 0)
        cover_h = page_h + 2 * COVER_PAD + 4
        group_h = cover_h + 14 + BTN_H + 14 + self._small.get_linesize()
        ax = (sw - area_w) // 2
        ay = max(8 + COVER_PAD, (sh - group_h) // 2 + COVER_PAD)
        left = pygame.Rect(ax, ay, PAGE_W, page_h)
        right = pygame.Rect(ax + PAGE_W + GUTTER, ay, PAGE_W, page_h) if self.spread_mode else None
        area = pygame.Rect(ax, ay, area_w, page_h)
        cover = area.inflate(2 * COVER_PAD, 2 * COVER_PAD)
        cover.height += 4
        last = right or left
        line_h = self._line_h()
        text_l = pygame.Rect(left.x + PAD_X, left.y + PAD_TOP, TEXT_W, books.PAGE_LINES * line_h)
        text_r = pygame.Rect(right.x + PAD_X, right.y + PAD_TOP, TEXT_W, books.PAGE_LINES * line_h) if right else None
        prev_r = pygame.Rect(left.x + 12, left.bottom - 32, 44, 24)
        next_r = pygame.Rect(last.right - 12 - 44, last.bottom - 32, 44, 24)

        row_y = cover.bottom + 14
        cx = sw // 2
        buttons: dict[str, pygame.Rect] = {}
        if self.mode == "read":
            buttons["close"] = pygame.Rect(cx - BTN_W // 2, row_y, BTN_W, BTN_H)
        elif self.signing:
            buttons["confirm"] = pygame.Rect(cx - BTN_W - 8, row_y, BTN_W, BTN_H)
            buttons["cancel"] = pygame.Rect(cx + 8, row_y, BTN_W, BTN_H)
        else:
            buttons["done"] = pygame.Rect(cx - BTN_W - 8, row_y, BTN_W, BTN_H)
            buttons["sign"] = pygame.Rect(cx + 8, row_y, BTN_W, BTN_H)
        return {"cover": cover, "area": area, "left": left, "right": right,
                "text_l": text_l, "text_r": text_r, "prev": prev_r, "next": next_r,
                "buttons": buttons, "hint_y": row_y + BTN_H + 12}

    def _btn_enabled(self, key: str) -> bool:
        if key == "sign":
            return self._has_text()
        if key == "confirm":
            return self.title.strip() != ""
        return True

    # ── input ────────────────────────────────────────────────────────────────

    def handle_event(self, event) -> bool:
        """Returns True if the event was consumed (the caller must `continue`)."""
        if not self.open:
            return False
        if event.type == pygame.KEYDOWN:
            self._on_key(event)
            return True
        if event.type == pygame.MOUSEBUTTONDOWN:
            if event.button == 1:
                self._on_click(event.pos)
            return True
        if event.type == pygame.MOUSEWHEEL:
            if not self.signing:
                if event.y > 0:
                    self._flip(-1)
                elif event.y < 0 and self.page + self._step() < len(self.pages):
                    self._flip(1)                 # the wheel never creates new pages
            return True
        return False

    def _on_key(self, event) -> None:
        k = event.key
        if self.mode == "read":
            if k in (pygame.K_ESCAPE, pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_e):
                self.close()
            elif k in (pygame.K_LEFT, pygame.K_a, pygame.K_PAGEUP):
                self._flip(-1)
            elif k in (pygame.K_RIGHT, pygame.K_d, pygame.K_PAGEDOWN):
                self._flip(1)
            return

        if self.signing:                                       # typing the title
            if k == pygame.K_ESCAPE:
                self.signing = False
            elif k in (pygame.K_RETURN, pygame.K_KP_ENTER):
                if self.title.strip():
                    self._commit(sign=True)
            elif k == pygame.K_BACKSPACE:
                self.title = self.title[:-1]
            elif event.unicode and event.unicode.isprintable() and len(self.title) < books.MAX_TITLE:
                self.title += event.unicode
            return

        if k == pygame.K_ESCAPE:
            self._commit(sign=False)                           # like the sign editor: Esc = done
        elif k == pygame.K_PAGEUP:
            self._flip(-1)
        elif k == pygame.K_PAGEDOWN:
            self._flip(1)
        elif k == pygame.K_BACKSPACE:
            self._backspace()
        elif k in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self._type("\n")
        elif event.unicode and event.unicode.isprintable():
            self._type(event.unicode)

    def _on_click(self, pos) -> None:
        sw, sh = self.gp.screen.get_width(), self.gp.screen.get_height()
        lay = self._layout(sw, sh)
        for key, rect in lay["buttons"].items():
            if rect.collidepoint(pos):
                if not self._btn_enabled(key):
                    return
                if key == "close":
                    self.close()
                elif key == "done":
                    self._commit(sign=False)
                elif key == "sign":
                    self.signing = True                         # (title is pre-filled if signed)
                elif key == "confirm":
                    self._commit(sign=True)
                elif key == "cancel":
                    self.signing = False
                return
        if not self.signing:
            if lay["prev"].collidepoint(pos) and self._has_prev():
                self._flip(-1)
                return
            if lay["next"].collidepoint(pos) and self._has_next():
                self._flip(1)
                return
            if self.mode == "edit":                             # click a page to write on it
                base = self._base()
                if lay["left"].collidepoint(pos) and base < len(self.pages):
                    self.page = base
                    return
                if lay["right"] is not None and lay["right"].collidepoint(pos):
                    if base + 1 < len(self.pages):
                        self.page = base + 1
                    elif base + 1 == len(self.pages) and self.pages[base].strip():
                        self.pages.append("")
                        self.page = base + 1
                    return
        if not lay["cover"].collidepoint(pos) and not self.signing:
            # click outside the book: read = close, edit = save & close (like the sign editor)
            if self.mode == "read":
                self.close()
            else:
                self._commit(sign=False)

    # ── drawing ──────────────────────────────────────────────────────────────

    def draw(self, screen: pygame.Surface, sw: int, sh: int) -> None:
        if not self.open:
            return
        dim = pygame.Surface((sw, sh), pygame.SRCALPHA)
        dim.fill((0, 0, 0, 150))
        screen.blit(dim, (0, 0))

        lay = self._layout(sw, sh)
        cover, left, right = lay["cover"], lay["left"], lay["right"]
        font, small = self._font, self._small
        line_h = self._line_h()
        blink = (pygame.time.get_ticks() // 500) % 2 == 0
        mouse = pygame.mouse.get_pos()

        self._draw_book_body(screen, lay)

        base = self._base()
        sides = [("left" if right else "single", left, lay["text_l"], base)]
        if right:
            sides.append(("right", right, lay["text_r"], base + 1))
        for side, prect, trect, idx in sides:
            if self.signing and side in ("right", "single"):
                self._draw_sign_stage(screen, prect, blink)
                continue
            if idx >= len(self.pages):
                continue                                         # no such page yet: blank paper
            lines = wrap_text(self.pages[idx], font, TEXT_W)
            for i, ln in enumerate(lines[:books.PAGE_LINES]):
                if ln:
                    screen.blit(font.render(ln, True, INK), (trect.x, trect.y + i * line_h))
            if self.mode == "edit" and idx == self.page and blink and not self.signing:
                li = min(len(lines), books.PAGE_LINES) - 1
                cx = trect.x + font.size(lines[li])[0] + 1
                cy = trect.y + li * line_h
                pygame.draw.line(screen, INK, (cx, cy + 2), (cx, cy + line_h - 5), 2)
            num = small.render(str(idx + 1), True, MUTED)
            screen.blit(num, (prect.centerx - num.get_width() // 2, prect.bottom - 26))

        # page-turn arrows
        if not self.signing:
            if self._has_prev():
                self._draw_arrow(screen, lay["prev"], -1, lay["prev"].collidepoint(mouse))
            if self._has_next():
                self._draw_arrow(screen, lay["next"], 1, lay["next"].collidepoint(mouse))

        # buttons (below the book, like Minecraft's Done button)
        signed = self._signed_src()
        labels = {"close": "Close", "done": "Done", "sign": "Title" if signed else "Sign",
                  "confirm": "Sign" if not signed else "Save", "cancel": "Cancel"}
        for key, rect in lay["buttons"].items():
            on = self._btn_enabled(key)
            hov = on and rect.collidepoint(mouse)
            pygame.draw.rect(screen, OUTLINE, rect.inflate(4, 4), border_radius=4)
            pygame.draw.rect(screen, (BTN_HOVER if hov else BTN) if on else BTN_OFF, rect, border_radius=3)
            pygame.draw.line(screen, _mix(BTN, (255, 235, 200), 0.5), (rect.x + 3, rect.y + 2), (rect.right - 4, rect.y + 2))
            lab = small.render(labels[key], True, INK if on else MUTED)
            screen.blit(lab, (rect.centerx - lab.get_width() // 2, rect.centery - lab.get_height() // 2))

        # hint
        total = len(books.clean_pages(self.pages))
        if self.mode == "read":
            b = books.get(self.src_name) or {}
            who = (f"{b.get('title') or 'Written Book'} - by {b.get('author', books.DEFAULT_AUTHOR)}"
                   if b.get("signed") else "Unsigned book")
            hint = f"{who}   |   {total} page{'s' if total != 1 else ''}   |   Left/Right: turn   |   Esc: close"
        elif self.signing:
            hint = "Type a title  |  Enter: confirm  |  Esc: back"
        else:
            hint = f"Type to write  |  PageUp/PageDown: turn page  |  Esc: done   ({len(self.pages)} page{'s' if len(self.pages) != 1 else ''})"
        hs = small.render(hint, True, (230, 230, 230))
        screen.blit(hs, (sw // 2 - hs.get_width() // 2, lay["hint_y"]))

    def _draw_book_body(self, screen, lay) -> None:
        cover, area, left, right = lay["cover"], lay["area"], lay["left"], lay["right"]
        # soft drop shadow
        sh = pygame.Surface((cover.width + 16, cover.height + 16), pygame.SRCALPHA)
        pygame.draw.rect(sh, (0, 0, 0, 95), sh.get_rect(), border_radius=10)
        screen.blit(sh, (cover.x - 4, cover.y + 6))
        # leather cover with bevel
        pygame.draw.rect(screen, LEATHER, cover, border_radius=6)
        pygame.draw.rect(screen, LEATHER_HI, cover.inflate(-4, -4), 2, border_radius=5)
        pygame.draw.line(screen, LEATHER_LO, (cover.x + 4, cover.bottom - 3), (cover.right - 5, cover.bottom - 3), 2)
        pygame.draw.rect(screen, OUTLINE, cover, 3, border_radius=6)
        # corner studs
        for cx, cy in (cover.topleft, cover.topright, cover.bottomleft, cover.bottomright):
            dx = 7 if cx == cover.x else -7
            dy = 7 if cy == cover.y else -7
            pygame.draw.circle(screen, LEATHER_HI, (cx + dx, cy + dy), 3)
            pygame.draw.circle(screen, OUTLINE, (cx + dx, cy + dy), 3, 1)
        # stacked page edges along the bottom
        for k, col in enumerate(EDGE):
            pygame.draw.rect(screen, col, (area.x + 1 + k, area.bottom + k, area.width - 2 - 2 * k, 1))
        # the spine
        if right is not None:
            gut = pygame.Rect(left.right, area.y, right.x - left.right, area.height)
            pygame.draw.rect(screen, SPINE, gut)
            pygame.draw.line(screen, LEATHER_HI, (gut.centerx, gut.y), (gut.centerx, gut.bottom), 1)
        # pages, shaded toward the spine like a real open book
        singles = right is None
        for prect, side in ((left, "single" if singles else "left"), (right, "right")):
            if prect is None:
                continue
            pygame.draw.rect(screen, PAPER, prect)
            if not singles:
                for i in range(34):
                    t = (1 - i / 34) ** 2 * 0.55
                    x = prect.right - 1 - i if side == "left" else prect.x + i
                    pygame.draw.line(screen, _mix(PAPER, PAPER_DARK, t), (x, prect.y), (x, prect.bottom - 1))
            pygame.draw.rect(screen, PAPER_LINE, prect.inflate(-10, -10), 1)   # faint printed border
            pygame.draw.rect(screen, OUTLINE, prect, 1)

    def _draw_sign_stage(self, screen, prect: pygame.Rect, blink: bool) -> None:
        font, small = self._font, self._small
        signed = self._signed_src()
        label = font.render("Enter Book Title:", True, INK)
        screen.blit(label, (prect.centerx - label.get_width() // 2, prect.y + PAD_TOP + 8))
        box = pygame.Rect(prect.x + PAD_X + 20, prect.y + PAD_TOP + 52, TEXT_W - 40, 36)
        pygame.draw.rect(screen, (240, 226, 190), box)
        pygame.draw.rect(screen, OUTLINE, box, 2)
        shown = self.title + ("|" if blink and len(self.title) < books.MAX_TITLE else "")
        ts = font.render(shown, True, INK)
        screen.blit(ts, (box.x + 8, box.centery - ts.get_height() // 2))
        count = small.render(f"{len(self.title)}/{books.MAX_TITLE}", True, MUTED)
        screen.blit(count, (box.right - count.get_width(), box.bottom + 4))
        by = small.render(f"By {self._author()}", True, INK)
        screen.blit(by, (prect.centerx - by.get_width() // 2, box.bottom + 30))
        note = ("This only renames the book. You can keep writing in it at any lectern."
                if signed else
                "Signing names your book. You can still add more pages at a lectern.")
        for i, ln in enumerate(wrap_text(note, small, TEXT_W)):
            surf = small.render(ln, True, MUTED)
            screen.blit(surf, (prect.centerx - surf.get_width() // 2,
                               box.bottom + 56 + i * (small.get_linesize() + 2)))

    @staticmethod
    def _draw_arrow(screen, rect, direction: int, hover: bool) -> None:
        fill = (250, 236, 196) if hover else (236, 220, 178)
        x, y, w, h = rect
        # a fat page-turn arrow: shaft + head
        if direction > 0:
            pts = [(x + 2, y + 7), (x + w - 18, y + 7), (x + w - 18, y + 1), (x + w - 2, y + h // 2),
                   (x + w - 18, y + h - 1), (x + w - 18, y + h - 7), (x + 2, y + h - 7)]
        else:
            pts = [(x + w - 2, y + 7), (x + 18, y + 7), (x + 18, y + 1), (x + 2, y + h // 2),
                   (x + 18, y + h - 1), (x + 18, y + h - 7), (x + w - 2, y + h - 7)]
        pygame.draw.polygon(screen, fill, pts)
        pygame.draw.polygon(screen, OUTLINE, pts, 2)