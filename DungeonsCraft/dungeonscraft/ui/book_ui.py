"""
book_ui.py
----------
The open-book screen, modelled on Minecraft's book GUI.

    +--------------------------------------+
    |              Page 2 of 3             |
    |                                      |
    |   The dungeon below the village is   |
    |   deeper than anyone remembers...|   |
    |                                      |
    |   [<]      [ Done ] [ Sign ]     [>] |
    +--------------------------------------+

Two modes
  edit  Opened by right-clicking a LECTERN while holding a plain Book or an
        unsigned written book. Type to write, PageUp/PageDown (or the arrows)
        to turn pages. "Done" keeps the book as an unsigned draft (still
        editable at a lectern). "Sign" asks for a title and locks it forever.
  read  Opened by right-clicking while HOLDING a written book. No lectern
        needed. Nothing can be typed.

Data lives in gameplay/books.py. This file only handles input and drawing;
game_panel.py just forwards events / draw calls and the two "open" requests.
Like the sign editor, the cursor always sits at the END of the current page.
"""
from __future__ import annotations

import pygame

from dungeonscraft.gameplay import books

# ── fixed geometry (text wrapping must not depend on the window size, or a
#    page saved on one screen could overflow on another) ─────────────────────
TEXT_W = 280
PAD_X = 40
BOOK_W = TEXT_W + 2 * PAD_X
HEADER_H = 40
FOOTER_H = 58

# ── palette (same warm browns as the sign editor) ────────────────────────────
PAPER = (232, 216, 176)
PAPER_EDGE = (214, 194, 150)
COVER = (112, 70, 44)
OUTLINE = (51, 28, 18)
SPINE = (170, 140, 100)
INK = (52, 34, 22)
MUTED = (130, 108, 82)
BTN = (176, 124, 82)
BTN_HOVER = (196, 151, 118)
BTN_OFF = (170, 160, 140)


def wrap_text(text: str, font: pygame.font.Font, width: int) -> list[str]:
    """Word-wrap `text` to `width` pixels. Honors "\\n"; hard-breaks words that
    are wider than a whole line. Always returns at least one (maybe empty) line."""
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
        self.mode = "read"            # "edit" | "read"
        self.src_name: str | None = None   # "book" (blank) or an existing written_book_<id>
        self.slot = 0                  # hotbar slot the book was in when opened
        self.pages: list[str] = [""]
        self.page = 0
        self.signing = False
        self.title = ""

    @property
    def _font(self) -> pygame.font.Font:
        return self.gp.ui.font

    @property
    def _small(self) -> pygame.font.Font:
        return self.gp.ui.font_small

    def _line_h(self) -> int:
        return self._font.get_linesize() + 2

    # ── opening ──────────────────────────────────────────────────────────────

    def open_read(self, name: str) -> None:
        b = books.get(name)
        if b is None:
            return
        self._begin("read", name, list(b["pages"]))

    def open_edit(self, name: str) -> None:
        """`name` is the plain "book" item or an UNSIGNED written book."""
        if name == "book":
            pages = [""]
        else:
            b = books.get(name)
            if b is None or b.get("signed"):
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
        self.title = ""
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

    def _fits(self, text: str) -> bool:
        return len(wrap_text(text, self._font, TEXT_W)) <= books.PAGE_LINES

    def _can_add_page(self) -> bool:
        return (self.mode == "edit" and self.pages[self.page].strip() != ""
                and len(self.pages) < books.MAX_PAGES)

    def _has_next(self) -> bool:
        return self.page < len(self.pages) - 1 or self._can_add_page()

    def _prev_page(self) -> None:
        if self.page > 0:
            self.page -= 1

    def _next_page(self, create: bool = True) -> None:
        if self.page < len(self.pages) - 1:
            self.page += 1
        elif create and self._can_add_page():
            self.pages.append("")
            self.page += 1

    def _type(self, ch: str) -> None:
        cur = self.pages[self.page]
        if ch == " " and not cur:
            return                                   # no leading spaces on a page
        if self._fits(cur + ch):
            self.pages[self.page] = cur + ch
            return
        if len(self.pages) >= books.MAX_PAGES or ch == " ":
            return
        # page is full: continue on a fresh page right after this one
        self.pages.insert(self.page + 1, "" if ch == "\n" else ch)
        self.page += 1

    def _backspace(self) -> None:
        cur = self.pages[self.page]
        if cur:
            self.pages[self.page] = cur[:-1]
        elif self.page > 0:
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
        if books.is_book(self.src_name):                       # editing an existing draft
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
        text_h = books.PAGE_LINES * self._line_h()
        book_h = HEADER_H + text_h + FOOTER_H
        bx = max(0, (sw - BOOK_W) // 2)
        by = max(8, (sh - book_h) // 2)
        book = pygame.Rect(bx, by, BOOK_W, book_h)
        text = pygame.Rect(bx + PAD_X, by + HEADER_H, TEXT_W, text_h)
        row_y = book.bottom - FOOTER_H + 12
        arrow_w, arrow_h, btn_w, btn_h = 34, 30, 92, 30
        prev_r = pygame.Rect(bx + 16, row_y, arrow_w, arrow_h)
        next_r = pygame.Rect(book.right - 16 - arrow_w, row_y, arrow_w, arrow_h)
        cx = book.centerx
        buttons: dict[str, pygame.Rect] = {}
        if self.mode == "read":
            buttons["close"] = pygame.Rect(cx - btn_w // 2, row_y, btn_w, btn_h)
        elif self.signing:
            buttons["confirm"] = pygame.Rect(cx - btn_w - 6, row_y, btn_w, btn_h)
            buttons["cancel"] = pygame.Rect(cx + 6, row_y, btn_w, btn_h)
        else:
            buttons["done"] = pygame.Rect(cx - btn_w - 6, row_y, btn_w, btn_h)
            buttons["sign"] = pygame.Rect(cx + 6, row_y, btn_w, btn_h)
        return {"book": book, "text": text, "prev": prev_r, "next": next_r, "buttons": buttons}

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
                    self._prev_page()
                elif event.y < 0:
                    self._next_page(create=False)
            return True
        return False

    def _on_key(self, event) -> None:
        k = event.key
        if self.mode == "read":
            if k in (pygame.K_ESCAPE, pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_e):
                self.close()
            elif k in (pygame.K_LEFT, pygame.K_a, pygame.K_PAGEUP):
                self._prev_page()
            elif k in (pygame.K_RIGHT, pygame.K_d, pygame.K_PAGEDOWN):
                self._next_page(create=False)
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
            self._prev_page()
        elif k == pygame.K_PAGEDOWN:
            self._next_page()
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
                if key in ("close",):
                    self.close()
                elif key == "done":
                    self._commit(sign=False)
                elif key == "sign":
                    self.signing = True
                    self.title = ""
                elif key == "confirm":
                    self._commit(sign=True)
                elif key == "cancel":
                    self.signing = False
                return
        if not self.signing:
            if lay["prev"].collidepoint(pos) and self.page > 0:
                self._prev_page()
                return
            if lay["next"].collidepoint(pos) and self._has_next():
                self._next_page()
                return
        if not lay["book"].collidepoint(pos) and not self.signing:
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
        book, text = lay["book"], lay["text"]
        font, small = self._font, self._small
        line_h = self._line_h()
        blink = (pygame.time.get_ticks() // 500) % 2 == 0

        # cover, page, spine
        pygame.draw.rect(screen, COVER, book.inflate(14, 14), border_radius=4)
        pygame.draw.rect(screen, OUTLINE, book.inflate(14, 14), 3, border_radius=4)
        pygame.draw.rect(screen, PAPER, book)
        pygame.draw.rect(screen, PAPER_EDGE, (book.x, book.y, book.width, 6))
        pygame.draw.rect(screen, SPINE, (book.x, book.y, 10, book.height))
        pygame.draw.line(screen, OUTLINE, (book.x + 10, book.y), (book.x + 10, book.bottom), 1)
        pygame.draw.rect(screen, OUTLINE, book, 2)

        if self.signing:
            self._draw_sign_stage(screen, lay, blink)
        else:
            # header: "Page 2 of 3"
            head = small.render(f"Page {self.page + 1} of {len(self.pages)}", True, MUTED)
            screen.blit(head, (book.centerx - head.get_width() // 2, book.y + 14))
            # body
            lines = wrap_text(self.pages[self.page], font, TEXT_W)
            for i, ln in enumerate(lines[:books.PAGE_LINES]):
                if ln:
                    screen.blit(font.render(ln, True, INK), (text.x, text.y + i * line_h))
            if self.mode == "edit" and blink:
                li = min(len(lines), books.PAGE_LINES) - 1
                cx = text.x + font.size(lines[li])[0] + 1
                cy = text.y + li * line_h
                pygame.draw.line(screen, INK, (cx, cy + 2), (cx, cy + line_h - 4), 2)

        # page-turn arrows
        mouse = pygame.mouse.get_pos()
        if not self.signing:
            if self.page > 0:
                self._draw_arrow(screen, lay["prev"], -1, lay["prev"].collidepoint(mouse))
            if self._has_next():
                self._draw_arrow(screen, lay["next"], 1, lay["next"].collidepoint(mouse))

        # buttons
        labels = {"close": "Close", "done": "Done", "sign": "Sign",
                  "confirm": "Sign", "cancel": "Cancel"}
        for key, rect in lay["buttons"].items():
            on = self._btn_enabled(key)
            hov = on and rect.collidepoint(mouse)
            pygame.draw.rect(screen, (BTN_HOVER if hov else BTN) if on else BTN_OFF, rect, border_radius=3)
            pygame.draw.rect(screen, OUTLINE, rect, 2, border_radius=3)
            lab = small.render(labels[key], True, INK if on else MUTED)
            screen.blit(lab, (rect.centerx - lab.get_width() // 2, rect.centery - lab.get_height() // 2))

        # hint under the book
        if self.mode == "read":
            if books.is_signed(self.src_name):
                b = books.get(self.src_name) or {}
                hint = f"{b.get('title') or 'Written Book'}  -  by {b.get('author', books.DEFAULT_AUTHOR)}"
            else:
                hint = "Unsigned book  -  write in it at a lectern"
            hint += "   |   Esc: close   |   Left/Right: turn page"
        elif self.signing:
            hint = "Type a title  |  Enter: sign  |  Esc: back"
        else:
            hint = "Type to write  |  PageUp/PageDown: turn page  |  Esc: done"
        hs = small.render(hint, True, (230, 230, 230))
        screen.blit(hs, (sw // 2 - hs.get_width() // 2, book.bottom + 16))

    def _draw_sign_stage(self, screen, lay, blink) -> None:
        book, text = lay["book"], lay["text"]
        font, small = self._font, self._small
        label = font.render("Enter Book Title:", True, INK)
        screen.blit(label, (book.centerx - label.get_width() // 2, text.y + 6))
        box = pygame.Rect(text.x + 20, text.y + 50, TEXT_W - 40, 36)
        pygame.draw.rect(screen, (245, 235, 205), box)
        pygame.draw.rect(screen, OUTLINE, box, 2)
        shown = self.title + ("|" if blink and len(self.title) < books.MAX_TITLE else "")
        ts = font.render(shown, True, INK)
        screen.blit(ts, (box.x + 8, box.centery - ts.get_height() // 2))
        count = small.render(f"{len(self.title)}/{books.MAX_TITLE}", True, MUTED)
        screen.blit(count, (box.right - count.get_width(), box.bottom + 4))
        note = "Note! When you sign the book, it will no longer be editable."
        for i, ln in enumerate(wrap_text(note, small, TEXT_W)):
            surf = small.render(ln, True, MUTED)
            screen.blit(surf, (book.centerx - surf.get_width() // 2, text.y + 120 + i * (small.get_linesize() + 2)))
        by = small.render(f"By {self._author()}", True, INK)
        screen.blit(by, (book.centerx - by.get_width() // 2, text.y + 100))

    @staticmethod
    def _draw_arrow(screen, rect, direction: int, hover: bool) -> None:
        col = INK if not hover else (150, 60, 30)
        cx, cy = rect.center
        if direction < 0:
            pts = [(cx + 9, cy - 11), (cx - 9, cy), (cx + 9, cy + 11)]
        else:
            pts = [(cx - 9, cy - 11), (cx + 9, cy), (cx - 9, cy + 11)]
        pygame.draw.polygon(screen, col, pts)
