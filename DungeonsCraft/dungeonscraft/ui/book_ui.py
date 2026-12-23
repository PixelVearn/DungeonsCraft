"""
book_ui.py
----------
The book screen: a full OPEN book (leather cover with gold corner guards, two pages with stacked
page edges, a shaded spine and a red ribbon), with Minecraft's black text, blinking "_" cursor,
pixel page-turn arrows and grey Done / Sign buttons underneath.

Two modes
  edit  Opened by right-clicking a LECTERN while holding a plain Book or ANY written book.
        Type to write. Use the "Add Page" button to append one page to the end (costs 1
        paper and flips to it); that is the ONLY way pages are created. A page you added
        stays in the book even if you leave it blank. Typing stops when the current page
        is full, and PageUp/PageDown or the arrows only turn through pages that already
        exist. "Done" saves. "Sign" (or "Title" on an already signed book) names the book
        and does NOT lock it: come back to a lectern any time to add more.
  read  Opened by right-clicking while HOLDING a written book. No lectern needed.

Data lives in gameplay/books.py. This file only handles input and drawing; game_panel.py just
forwards events / draw calls and the "open" requests.
As in the sign editor, the cursor always sits at the END of the page being written.

Drawing: the whole book is drawn on an off-screen canvas at its design size and then placed on
screen (scaled down only when the window is too small), so layout never depends on the window.
"""
from __future__ import annotations

import random

import pygame

from dungeonscraft.core import clipboard
from dungeonscraft.gameplay import books

# ── geometry. Wrapping uses fixed pixel sizes so a page saved on one screen can never overflow
#    on another. Art is built from 3x3 "pixels" like Minecraft's scaled GUI textures. ─────────
PX = 3
TEXT_W = 280
LP, RP, PW = 12, 130, 109          # left page x, right page x, page width (art pixels)
SPINE_W = RP - (LP + PW)           # 9 art pixels between the pages
ART_W = 251                        # book width in art pixels
FADE = 30                          # how far (art pixels) the shading creeps in from the spine
TOP_M = 30                         # page top -> first text line (screen px)
BOT_M = 48                         # last text line -> page bottom (page number + arrows)
OUT_M, IN_M = 18, 30               # text margin on the outer / the spine side of a page
BTN_W, BTN_H, BTN_GAP = 150, 36, 12

# ── palette ─────────────────────────────────────────────────────────────────────────────────
OUTLINE = (30, 18, 10)
LEATHER = (104, 64, 38)
LEATHER_HI = (144, 98, 62)
LEATHER_LO = (64, 37, 21)
GRAIN = [(92, 56, 32), (116, 74, 45), (98, 60, 36)]
GROOVE = (46, 27, 16)
PAPER = (232, 214, 168)
PAPER_SPECK = (220, 201, 155)
SHADE = (168, 136, 92)
GOLD, GOLD_HI, GOLD_LO = (214, 172, 76), (246, 214, 120), (146, 104, 42)
STACK_V = [(150, 124, 84), (226, 208, 162), (192, 168, 122), (236, 220, 176), (176, 150, 106), (222, 203, 158)]
STACK_H = [(244, 232, 196), (204, 182, 136), (236, 220, 178), (186, 162, 116), (222, 204, 160)]
SPINE_DARK = (62, 38, 23)
RIBBON = [(206, 58, 54), (172, 36, 36), (172, 36, 36), (172, 36, 36), (118, 22, 24)]
INK = (22, 16, 10)                 # Minecraft book text is plain black
GREY = (110, 100, 88)

ARROW = [                          # "next page" arrow; the previous arrow is its mirror
    ".....##......",
    ".....#o##....",
    "#####ooo##...",
    "#ooooooooo##.",
    "#oooooooooo##",
    "#ooooooooo##.",
    "#####ooo##...",
    ".....#o##....",
    ".....##......",
]
ARROW_W, ARROW_H = len(ARROW[0]) * PX, len(ARROW) * PX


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


# ── pixel-art builders (cached) ───────────────────────────────────────────────────────────────

_ART_CACHE: dict = {}


def _mix(a, b, t: float):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _round_rect(s, color, x, y, w, h, cut, under):
    """Filled rect with Minecraft-style rounded corners (corner pixels painted `under`)."""
    pygame.draw.rect(s, color, (x, y, w, h))
    for cx, cy, dx, dy in ((x, y, 1, 1), (x + w - 1, y, -1, 1),
                           (x, y + h - 1, 1, -1), (x + w - 1, y + h - 1, -1, -1)):
        s.set_at((cx, cy), under)
        if cut >= 2:
            s.set_at((cx + dx, cy), under)
            s.set_at((cx, cy + dy), under)


def _open_book_art(hp: int) -> pygame.Surface:
    """The open book, `hp` art-pixels of page height, scaled up with nearest-neighbour."""
    key = ("open", hp)
    if key in _ART_CACHE:
        return _ART_CACHE[key]
    W, H = ART_W, hp + 18
    s = pygame.Surface((W, H + 8), pygame.SRCALPHA)
    clear = (0, 0, 0, 0)
    rng = random.Random(11)

    # leather cover: outline, bevel, grain, stitched seam
    _round_rect(s, OUTLINE, 0, 0, W, H, 2, clear)
    _round_rect(s, LEATHER, 1, 1, W - 2, H - 2, 1, OUTLINE)
    for _ in range(W * H // 8):
        x, y = rng.randrange(1, W - 1), rng.randrange(1, H - 1)
        if s.get_at((x, y))[:3] == LEATHER:
            s.set_at((x, y), rng.choice(GRAIN))
    pygame.draw.line(s, LEATHER_HI, (3, 1), (W - 4, 1))
    pygame.draw.line(s, LEATHER_HI, (1, 3), (1, H - 4))
    pygame.draw.line(s, LEATHER_LO, (3, H - 2), (W - 4, H - 2))
    pygame.draw.line(s, LEATHER_LO, (W - 2, 3), (W - 2, H - 4))
    for x in range(8, W - 8, 3):
        s.set_at((x, 3), LEATHER_LO)
        s.set_at((x, H - 4), LEATHER_LO)
    for y in range(8, H - 8, 3):
        s.set_at((3, y), LEATHER_LO)
        s.set_at((W - 4, y), LEATHER_LO)

    # dark groove the pages sit in
    pygame.draw.rect(s, GROOVE, (5, 5, W - 10, H - 10))
    bot = 7 + hp                                    # first row below the pages

    # page stacks: 6 staggered sheets on each side, 5 along the bottom
    for i, c in enumerate(STACK_V):
        top, end = 8 + (i % 3), bot + 4 - (i % 2)
        pygame.draw.line(s, c, (6 + i, top), (6 + i, end))
        pygame.draw.line(s, c, (W - 7 - i, top), (W - 7 - i, end))
        for y in range(top + 5 + i, end, 7):        # a hint of separate sheets
            s.set_at((6 + i, y), _mix(c, (120, 92, 60), 0.35))
            s.set_at((W - 7 - i, y), _mix(c, (120, 92, 60), 0.35))
    for k, c in enumerate(STACK_H):
        o = (k % 2) * 2
        pygame.draw.line(s, c, (8 + o, bot + k), (LP + PW - 1, bot + k))
        pygame.draw.line(s, c, (RP, bot + k), (W - 9 - o, bot + k))

    # the two pages (only the outer TOP corners are rounded)
    for px in (LP, RP):
        pygame.draw.rect(s, PAPER, (px, 7, PW, hp))
    for cx, dx in ((LP, 1), (RP + PW - 1, -1)):
        for p in ((cx, 7), (cx + dx, 7), (cx, 8)):
            s.set_at(p, GROOVE)
    for _ in range(W * hp // 50):                   # paper grain
        x, y = rng.randrange(LP + 1, W - LP - 1), rng.randrange(8, hp + 6)
        if s.get_at((x, y))[:3] == PAPER:
            s.set_at((x, y), PAPER_SPECK)
    # Smooth shading toward the spine: every column is blended a little more than the one before
    # (no banding), ending exactly on the colour where the spine groove starts.
    def shade_at(i):                                # i = distance from the spine edge, 0 = closest
        return 0.9 * ((FADE - i) / FADE) ** 2.4
    for i in range(FADE):
        t = shade_at(i)
        for x in (LP + PW - 1 - i, RP + i):
            for y in range(8, hp + 6):
                base = s.get_at((x, y))[:3]
                if base != GROOVE:
                    s.set_at((x, y), _mix(base, SHADE, t))
    lift = _mix(PAPER, (255, 248, 226), 0.55)       # light rim where a page lifts off its stack
    for y in range(10, hp + 4):
        s.set_at((LP, y), lift)
        s.set_at((RP + PW - 1, y), lift)
    pygame.draw.line(s, (124, 96, 62), (LP + 2, 7), (LP + PW - 1, 7))
    pygame.draw.line(s, (124, 96, 62), (RP, 7), (RP + PW - 3, 7))

    # spine groove: a smooth V from the page shading down to the dark centre and back up
    edge = _mix(PAPER, SHADE, shade_at(0))
    half = SPINE_W // 2
    for j in range(SPINE_W):
        d = abs(j - half) / half                    # 0 at the centre, 1 at the page edge
        pygame.draw.line(s, _mix(SPINE_DARK, edge, d ** 1.3), (LP + PW + j, 7), (LP + PW + j, bot + 4))

    # gold corner guards
    def guard(cx, cy, dx, dy):
        for k in range(7):
            s.set_at((cx + dx * k, cy), GOLD)
            s.set_at((cx + dx * k, cy + dy), GOLD_HI if k < 6 else GOLD)
            s.set_at((cx, cy + dy * k), GOLD)
            s.set_at((cx + dx, cy + dy * k), GOLD_HI if k < 6 else GOLD)
        for k in range(2, 8):
            s.set_at((cx + dx * k, cy + dy * 2), GOLD_LO)
            s.set_at((cx + dx * 2, cy + dy * k), GOLD_LO)
    guard(1, 1, 1, 1)
    guard(W - 2, 1, -1, 1)
    guard(1, H - 2, 1, -1)
    guard(W - 2, H - 2, -1, -1)

    # red ribbon bookmark hanging out of the spine, with a swallow-tail end
    mid = LP + PW + SPINE_W // 2
    y0, y1 = hp - 4, H + 7
    for i, c in enumerate(RIBBON):
        x = mid - 2 + i
        for y in range(y0, y1 + 1):
            if (y == H + 6 and x == mid) or (y == H + 7 and mid - 1 <= x <= mid + 1):
                continue
            s.set_at((x, y), c)
    for y in range(y0 + 1, y1 - 1, 4):
        for x in (mid - 1, mid + 1):
            s.set_at((x, y), _mix(RIBBON[1], (255, 255, 255), 0.12))

    big = pygame.transform.scale(s, (s.get_width() * PX, s.get_height() * PX))
    _ART_CACHE[key] = big
    return big


def _arrow_art(direction: int, hover: bool) -> pygame.Surface:
    key = ("arrow", direction, hover)
    if key in _ART_CACHE:
        return _ART_CACHE[key]
    fill = (255, 250, 232) if hover else (233, 218, 176)
    s = pygame.Surface((len(ARROW[0]), len(ARROW)), pygame.SRCALPHA)
    for y, row in enumerate(ARROW):
        for x, ch in enumerate(row):
            if ch != ".":
                s.set_at((x, y), OUTLINE if ch == "#" else fill)
    if direction < 0:
        s = pygame.transform.flip(s, True, False)
    big = pygame.transform.scale(s, (s.get_width() * PX, s.get_height() * PX))
    _ART_CACHE[key] = big
    return big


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
        self.page = 0                      # the page being written / shown on the left or right
        self.signing = False
        self.title = ""
        self.original_pages = 1            # pages the book had on open (free); extra pages need paper
        self._paper_spent = 0              # paper already taken for pages added in this edit session
        self._notice_until = 0             # ms timestamp for the hint flash
        self._notice_text = ""             # hint shown while _notice_until is in the future

    @property
    def _font(self) -> pygame.font.Font:
        return self.gp.ui.font

    @property
    def _small(self) -> pygame.font.Font:
        return self.gp.ui.font_small

    def _line_h(self) -> int:
        return self._font.get_linesize() + 6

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
        self.original_pages = len(self.pages)
        self.page = 0
        self.signing = False
        self._paper_spent = 0
        self._notice_until = 0
        self._notice_text = ""
        b = books.get(name)
        self.title = b.get("title", "") if (b and b.get("signed")) else ""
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

    # ── page logic (two pages per spread: left = even index, right = odd) ────

    def _base(self) -> int:
        """Index of the left page of the spread being shown."""
        return self.page - (self.page % 2)

    def _fits(self, text: str) -> bool:
        return len(wrap_text(text, self._font, TEXT_W)) <= books.PAGE_LINES

    def _paper_count(self) -> int:
        """Paper available in the inventory right now (the modal editor freezes it)."""
        inv = getattr(self.gp, "inv_system", None)
        if inv is None or not hasattr(inv, "count_item"):
            return 0
        try:
            return int(inv.count_item("paper"))
        except Exception:
            return 0

    def _max_pages(self) -> int:
        """Existing pages are free; every page beyond that needs one paper."""
        return min(books.MAX_PAGES,
                   self.original_pages + self._paper_spent + self._paper_count())

    def _notice(self, text: str, sound: str | None = None) -> None:
        self._notice_until = pygame.time.get_ticks() + 1600
        self._notice_text = text
        if sound:
            self._sfx(sound)

    def _need_paper(self) -> None:
        self._notice("Need paper to add more pages!", "play_damage")

    def _need_add_page(self) -> None:
        self._notice("Page is full — use Add Page to add a page", "play_damage")

    def _take_paper(self, count: int = 1) -> bool:
        """Deduct paper right when a page is created, so paper is never spent on nothing."""
        if count <= 0:
            return True
        if self._paper_count() < count:
            self._need_paper()
            return False
        inv = getattr(self.gp, "inv_system", None)
        take = getattr(inv, "remove_items_by_name", None)
        if not callable(take):
            self._need_paper()
            return False
        try:
            removed = int(take("paper", count))
        except Exception:
            removed = 0
        if removed != count:
            if removed > 0:                       # put back a partial removal
                self._refund_paper(removed)
            self._need_paper()
            return False
        self._paper_spent += count
        return True

    def _refund_paper(self, count: int) -> None:
        """Give back paper for an added page that was deleted or trimmed on save."""
        if count <= 0:
            return
        inv = getattr(self.gp, "inv_system", None)
        add = getattr(inv, "add_item", None)
        if callable(add):
            try:
                left = add("paper", count)
                if not left:
                    return
                count = left
            except Exception:
                pass
        fallback = getattr(self.gp, "_add_item", None)
        if callable(fallback):
            try:
                left = fallback("paper", count)
                if left:
                    toss = getattr(self.gp, "_toss_item_in_front", None)
                    if callable(toss):
                        toss("paper", left)
            except Exception:
                pass

    def _reconcile_paper(self) -> None:
        """Keep paper spent equal to pages beyond the original count."""
        extra = max(0, len(self.pages) - self.original_pages)
        if self._paper_spent > extra:
            self._refund_paper(self._paper_spent - extra)
            self._paper_spent = extra

    def _can_add_page(self) -> bool:
        return (self.mode == "edit" and not self.signing
                and len(self.pages) < self._max_pages())

    def _add_page(self) -> bool:
        """Append ONE new page to the end, flip to it, and pay 1 paper for it."""
        if self.mode != "edit" or self.signing:
            return False
        if len(self.pages) >= self._max_pages():
            self._need_paper()
            return False
        if not self._take_paper(1):
            return False
        self.pages.append("")
        self.page = len(self.pages) - 1
        return True

    def _has_prev(self) -> bool:
        return self._base() > 0

    def _has_next(self) -> bool:
        return self._base() + 2 < len(self.pages)

    def _flip(self, direction: int) -> None:
        base = self._base()
        if direction < 0:
            if base > 0:
                self.page = base - 2
            return
        target = base + 2
        if target < len(self.pages):
            self.page = target

    def _type(self, ch: str) -> None:
        cur = self.pages[self.page]
        if ch == " " and not cur:
            return                                   # no leading spaces on a page
        if self._fits(cur + ch):
            self.pages[self.page] = cur + ch
            return
        if ch != " ":
            self._need_add_page()                    # pages are only created by Add Page

    def _backspace(self) -> None:
        cur = self.pages[self.page]
        if cur:
            self.pages[self.page] = cur[:-1]
        elif self.page > 0 and len(self.pages) > 1:
            del self.pages[self.page]
            self.page -= 1
            self._reconcile_paper()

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
        """Save what was written, then close. Plain book + no text = nothing happens
        (any paper spent on added pages is refunded). Added pages are kept even if blank:
        paper was already taken as each page was created."""
        gp = self.gp
        if not books.is_book(self.src_name) and not self._has_text():
            if self._paper_spent:
                self._refund_paper(self._paper_spent)
                self._paper_spent = 0
            self.close()
            return
        pages = books.clean_pages(self.pages)
        extra = max(0, len(pages) - self.original_pages)
        if self._paper_spent > extra:
            self._refund_paper(self._paper_spent - extra)
        self._paper_spent = extra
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

    def _design(self) -> dict:
        """Everything in DESIGN pixels (the canvas the book is drawn on)."""
        lh = self._line_h()
        hp = -(-(TOP_M + books.PAGE_LINES * lh + BOT_M) // PX)       # page height in art px
        art_w, art_h = ART_W * PX, (hp + 18 + 8) * PX
        page_y, page_h = 7 * PX, hp * PX
        left = pygame.Rect(LP * PX, page_y, PW * PX, page_h)
        right = pygame.Rect(RP * PX, page_y, PW * PX, page_h)
        text_h = books.PAGE_LINES * lh
        text_l = pygame.Rect(left.x + OUT_M, page_y + TOP_M, TEXT_W, text_h)
        text_r = pygame.Rect(right.x + IN_M, page_y + TOP_M, TEXT_W, text_h)
        ay = left.bottom - 12 - ARROW_H
        prev_r = pygame.Rect(left.x + 12, ay, ARROW_W, ARROW_H)
        next_r = pygame.Rect(right.right - 12 - ARROW_W, ay, ARROW_W, ARROW_H)
        row_y = art_h + 8
        cx = art_w // 2
        buttons: dict[str, pygame.Rect] = {}
        if self.mode == "read":
            buttons["close"] = pygame.Rect(cx - BTN_W // 2, row_y, BTN_W, BTN_H)
        elif self.signing:
            buttons["confirm"] = pygame.Rect(cx - BTN_W - BTN_GAP // 2, row_y, BTN_W, BTN_H)
            buttons["cancel"] = pygame.Rect(cx + BTN_GAP // 2, row_y, BTN_W, BTN_H)
        else:                                       # Sign on the left, Add Page in the middle, Done on the right
            total_w = 3 * BTN_W + 2 * BTN_GAP
            x0 = cx - total_w // 2
            buttons["sign"] = pygame.Rect(x0, row_y, BTN_W, BTN_H)
            buttons["add_page"] = pygame.Rect(x0 + BTN_W + BTN_GAP, row_y, BTN_W, BTN_H)
            buttons["done"] = pygame.Rect(x0 + 2 * (BTN_W + BTN_GAP), row_y, BTN_W, BTN_H)
        hint_h = 24 if (self.mode == "edit" and not self.signing) else 0
        return {"hp": hp, "w": art_w, "h": row_y + BTN_H + 4 + hint_h, "art_h": art_h, "line_h": lh,
                "left": left, "right": right, "text_l": text_l, "text_r": text_r,
                "prev": prev_r, "next": next_r, "buttons": buttons}

    @staticmethod
    def _xform(sw: int, sh: int, d: dict):
        """Scale (only ever shrinks, for small windows) and offset of the canvas on screen."""
        k = max(0.4, min(1.0, (sw - 16) / d["w"], (sh - 8) / d["h"]))
        return k, (sw - d["w"] * k) / 2, max(4.0, (sh - d["h"] * k) / 2)

    def _layout(self, sw: int, sh: int) -> dict:
        """The same rects in SCREEN pixels, for hit-testing."""
        d = self._design()
        k, ox, oy = self._xform(sw, sh, d)

        def T(r: pygame.Rect) -> pygame.Rect:
            return pygame.Rect(round(ox + r.x * k), round(oy + r.y * k),
                               max(1, round(r.w * k)), max(1, round(r.h * k)))
        return {"left": T(d["left"]), "right": T(d["right"]),
                "prev": T(d["prev"]), "next": T(d["next"]),
                "book": T(pygame.Rect(0, 0, d["w"], d["art_h"])),
                "buttons": {key: T(r) for key, r in d["buttons"].items()}}

    def _btn_enabled(self, key: str) -> bool:
        if key == "sign":
            return self._has_text()
        if key == "confirm":
            return self.title.strip() != ""
        if key == "add_page":
            return self._can_add_page()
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
                elif event.y < 0 and self._base() + 2 < len(self.pages):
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
            elif clipboard.is_paste(event):
                self.title = (self.title + clipboard.get_line())[:books.MAX_TITLE]
            elif k == pygame.K_BACKSPACE:
                self.title = self.title[:-1]
            elif event.unicode and event.unicode.isprintable() and len(self.title) < books.MAX_TITLE:
                self.title += event.unicode
            return

        if clipboard.is_paste(event):
            for ch in clipboard.get_text():
                before = self.pages[self.page]
                self._type(ch)
                if ch != " " and self.pages[self.page] == before:
                    break                                      # page is full
        elif k == pygame.K_ESCAPE:
            self._commit(sign=False)                           # Esc = Done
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
        lay = self._layout(self.gp.screen.get_width(), self.gp.screen.get_height())
        for key, rect in lay["buttons"].items():
            if rect.collidepoint(pos):
                if key == "add_page":
                    if not self._can_add_page():
                        self._need_paper()                 # still give feedback when out of paper
                        return
                    self._add_page()
                    return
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
        if self.signing:
            return
        if lay["prev"].inflate(12, 12).collidepoint(pos) and self._has_prev():
            self._flip(-1)
            return
        if lay["next"].inflate(12, 12).collidepoint(pos) and self._has_next():
            self._flip(1)
            return
        if self.mode == "edit":                                 # click a page to write on it
            base = self._base()
            if lay["left"].collidepoint(pos) and base < len(self.pages):
                self.page = base
            elif lay["right"].collidepoint(pos):
                if base + 1 < len(self.pages):
                    self.page = base + 1
                elif base + 1 == len(self.pages) and self.pages[base].strip():
                    self._notice("Use Add Page to create a new page")

    # ── drawing ──────────────────────────────────────────────────────────────

    def draw(self, screen: pygame.Surface, sw: int, sh: int) -> None:
        if not self.open:
            return
        dim = pygame.Surface((sw, sh), pygame.SRCALPHA)
        dim.fill((8, 8, 8, 190))                                # Minecraft darkens the world behind GUIs
        screen.blit(dim, (0, 0))

        d = self._design()
        k, ox, oy = self._xform(sw, sh, d)
        canvas = pygame.Surface((d["w"], d["h"]), pygame.SRCALPHA)
        canvas.blit(_open_book_art(d["hp"]), (0, 0))
        mx, my = pygame.mouse.get_pos()
        mouse = ((mx - ox) / k, (my - oy) / k)                  # mouse in design pixels
        font, small, lh = self._font, self._small, d["line_h"]
        blink = (pygame.time.get_ticks() // 500) % 2 == 0

        base = self._base()
        for side in (0, 1):
            idx = base + side
            prect = d["left"] if side == 0 else d["right"]
            trect = d["text_l"] if side == 0 else d["text_r"]
            if self.signing and side == 1:
                self._draw_title_page(canvas, trect, blink)
                continue
            if idx >= len(self.pages):
                continue                                         # no such page yet: blank paper
            lines = wrap_text(self.pages[idx], font, TEXT_W)
            for i, ln in enumerate(lines[:books.PAGE_LINES]):
                if ln:
                    canvas.blit(font.render(ln, False, INK), (trect.x, trect.y + i * lh))
            if self.mode == "edit" and idx == self.page and blink and not self.signing:
                li = min(len(lines), books.PAGE_LINES) - 1      # Minecraft's blinking "_" cursor
                canvas.blit(font.render("_", False, INK), (trect.x + font.size(lines[li])[0], trect.y + li * lh))
            num = small.render(str(idx + 1), False, GREY)
            canvas.blit(num, (prect.centerx - num.get_width() // 2, prect.bottom - 12 - ARROW_H // 2 - num.get_height() // 2))

        if not self.signing:
            if self._has_prev():
                canvas.blit(_arrow_art(-1, d["prev"].inflate(12, 12).collidepoint(mouse)), d["prev"].topleft)
            if self._has_next():
                canvas.blit(_arrow_art(1, d["next"].inflate(12, 12).collidepoint(mouse)), d["next"].topleft)

        signed = self._signed_src()
        labels = {"close": "Done", "done": "Done", "sign": "Title" if signed else "Sign",
                  "add_page": "Add Page",
                  "confirm": "Save Title" if signed else "Sign and Close", "cancel": "Cancel"}
        for key, rect in d["buttons"].items():
            on = self._btn_enabled(key)
            self._draw_button(canvas, rect, labels[key], on, on and rect.collidepoint(mouse))

        if self.mode == "edit" and not self.signing:
            now = pygame.time.get_ticks()
            if now < self._notice_until:
                hint, color = self._notice_text, (150, 40, 30)
            else:
                hint = f"Add Page costs 1 paper  (paper: {self._paper_count()})"
                color = GREY
            hs = small.render(hint, False, color)
            canvas.blit(hs, ((d["w"] - hs.get_width()) // 2,
                             d["h"] - 20))

        if k < 1.0:
            canvas = pygame.transform.smoothscale(canvas, (max(1, int(d["w"] * k)), max(1, int(d["h"] * k))))
        screen.blit(canvas, (round(ox), round(oy)))

    def _draw_title_page(self, canvas, text: pygame.Rect, blink: bool) -> None:
        """The title page (right-hand page), laid out like Minecraft's."""
        font, small = self._font, self._small
        cx = text.centerx
        label = font.render("Enter Book Title:", False, INK)
        canvas.blit(label, (cx - label.get_width() // 2, text.y + 6))
        title = font.render(self.title + ("_" if blink and len(self.title) < books.MAX_TITLE else ""), False, INK)
        canvas.blit(title, (cx - title.get_width() // 2, text.y + 44))
        by = font.render(f"by {self._author()}", False, GREY)
        canvas.blit(by, (cx - by.get_width() // 2, text.y + 74))
        note = ("This only renames the book. You can keep writing in it at any lectern."
                if self._signed_src() else
                "Note! Signing names your book. You can still add more pages at a lectern.")
        for i, ln in enumerate(wrap_text(note, small, TEXT_W)):
            canvas.blit(small.render(ln, False, INK), (text.x, text.y + 118 + i * (small.get_linesize() + 3)))

    def _draw_button(self, surf, rect: pygame.Rect, label: str, enabled: bool, hover: bool) -> None:
        """Minecraft's grey stone button: black outline, lit top-left edge, shaded bottom-right."""
        if not enabled:
            face, hi, lo, txt = (58, 58, 58), (80, 80, 80), (34, 34, 34), (150, 150, 150)
        elif hover:
            face, hi, lo, txt = (112, 118, 170), (170, 176, 228), (62, 66, 104), (255, 255, 160)
        else:
            face, hi, lo, txt = (112, 112, 112), (172, 172, 172), (62, 62, 62), (255, 255, 255)
        pygame.draw.rect(surf, (0, 0, 0), rect)
        inner = rect.inflate(-4, -4)
        pygame.draw.rect(surf, face, inner)
        pygame.draw.rect(surf, hi, (inner.x, inner.y, inner.width, 3))
        pygame.draw.rect(surf, hi, (inner.x, inner.y, 3, inner.height))
        pygame.draw.rect(surf, lo, (inner.x, inner.bottom - 3, inner.width, 3))
        pygame.draw.rect(surf, lo, (inner.right - 3, inner.y, 3, inner.height))
        font = self._font
        shadow = font.render(label, False, (56, 56, 56) if enabled else (40, 40, 40))
        lab = font.render(label, False, txt)
        pos = (rect.centerx - lab.get_width() // 2, rect.centery - lab.get_height() // 2)
        surf.blit(shadow, (pos[0] + 2, pos[1] + 2))
        surf.blit(lab, pos)