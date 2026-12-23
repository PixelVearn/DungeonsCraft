"""
world_select.py -- DungeonsCraft
--------------------------------
The Minecraft-style "Select World" screen: a scrolling list of save slots, a details pane with a
thumbnail, and Play / Create / Rename / Copy / Re-create / Delete / Restore buttons, plus the small
modal dialogs they open (text fields, confirmations, messages).

Everything is laid out from the window size, so it works at display scale x1 (320x224) as well as
x4 or fullscreen: font sizes step up with the window, the button bar wraps onto a second row when it
does not fit, and the details pane only appears when there is room for it.

Mouse first (click, double-click, wheel) with full keyboard support:
    Up/Down/PgUp/PgDn/Home/End select    Enter  primary action      F2  rename
    Delete  erase                         Esc    back / close dialog  Tab switches dialog fields

The screen never changes a save by itself except through SaveManager's slot operations; starting a
world or loading one is returned to the caller as an action dict:
    {"action": "load_game", "slot": i}
    {"action": "new_game", "slot": i, "seed": <str|None>, "world_name": <str>}
    {"action": "quit"}
or None when the player goes back.
"""
from __future__ import annotations

from typing import Optional

import pygame

from dungeonscraft.core import clipboard
from dungeonscraft.core.fonts import pixel_font
from dungeonscraft.game.save_manager import SaveSlotInfo

# palette (same family as menu.py)
C_BG        = (10, 10, 20)
C_PANEL     = (18, 18, 30)
C_TITLE     = (255, 220, 80)
C_SELECT    = (255, 255, 255)
C_NORMAL    = (190, 190, 210)
C_DIM       = (110, 110, 135)
C_ACCENT    = (100, 200, 255)
C_WARN      = (255, 100, 80)
C_OK        = (120, 220, 140)
C_ROW       = (25, 25, 40)
C_ROW_HOVER = (32, 32, 56)
C_ROW_SEL   = (36, 48, 78)
C_LINE      = (60, 60, 90)
C_OVERLAY   = (0, 0, 0, 190)

DOUBLE_CLICK_MS = 420


# ── small text helpers ────────────────────────────────────────────────────────
def fit_text(font: pygame.font.Font, text: str, max_w: int) -> str:
    """`text`, shortened with an ellipsis so it is at most max_w pixels wide."""
    if max_w <= 0:
        return ""
    if font.size(text)[0] <= max_w:
        return text
    ell = "..."
    while text and font.size(text + ell)[0] > max_w:
        text = text[:-1]
    return (text + ell) if text else ""


def wrap_text(font: pygame.font.Font, text: str, max_w: int) -> list[str]:
    lines: list[str] = []
    for para in text.split("\n"):
        words, cur = para.split(" "), ""
        for w in words:
            trial = (cur + " " + w).strip()
            if font.size(trial)[0] <= max_w or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = w
        lines.append(cur)
    return lines


def ui_fonts(sh: int):
    """(title, body, small) fonts for a window `sh` pixels high -- steps of the 8-px pixel font grid."""
    if sh < 300:
        t, b, s = 24, 16, 16
    elif sh < 520:
        t, b, s = 32, 24, 16
    elif sh < 800:
        t, b, s = 40, 32, 24
    else:
        t, b, s = 48, 40, 32
    return pixel_font(t), pixel_font(b), pixel_font(s)


class WorldSelect:
    def __init__(self, menu):
        self.menu = menu
        self.saves = menu.saves
        self._thumb_cache: dict = {}      # path -> (mtime_ns, Surface)
        self._scroll = 0
        self._sel = 0                     # ROW index in the world list (not a slot number)
        self._n = 1                       # rows in the list; the list grows as worlds are added
        self._last_click = (-1, 0)        # (slot, ticks)
        self._banner = ""                 # one-line message under the title
        self._banner_col = C_DIM

    # ── plumbing shared with Menu ────────────────────────────────────────────
    @property
    def screen(self):
        return self.menu.screen

    def _refresh_fonts(self):
        self.f_title, self.f_body, self.f_small = ui_fonts(self.screen.get_height())

    def _play(self, which: str):
        m = self.menu
        m._play({"move": m._snd_move, "ok": m._snd_confirm, "back": m._snd_back}[which])

    def _cursor(self):
        self.menu._cursor()

    # ═════════════════════════════════════════════════════════════════════════
    # public entry points
    # ═════════════════════════════════════════════════════════════════════════
    def run(self, start_create: bool = False) -> Optional[dict]:
        """Show the world list.  Returns an action dict (see module doc) or None when the player backs out."""
        if start_create:
            return self._create_flow(self.saves.first_free_slot(), existing=None)

        slots = self.saves.all_slots()
        cont = self.saves.resolve_continue_slot()
        self._sel = next((i for i, s in enumerate(slots) if s.slot == cont), None)
        if self._sel is None:
            self._sel = next((i for i, s in enumerate(slots) if s.exists), 0)
        self._scroll = 0
        pending_scroll_to_sel = True

        while True:
            self.menu.clock.tick(60)
            self._refresh_fonts()
            slots = self.saves.all_slots()
            self._n = len(slots)
            self._sel = max(0, min(self._n - 1, self._sel))
            L = self._layout(slots)
            if pending_scroll_to_sel:
                self._ensure_visible(L)
                pending_scroll_to_sel = False
                L = self._layout(slots)
            info = slots[self._sel]
            buttons = self._buttons(info, slots)
            btn_rects = self._button_rects(L, buttons)

            act = None                                       # a button id chosen this frame
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    return {"action": "quit"}
                if event.type == pygame.MOUSEWHEEL:
                    self._scroll -= event.y * L["row_h"]
                    self._clamp_scroll(L)
                elif event.type == pygame.MOUSEBUTTONDOWN and event.button in (4, 5):   # old SDL wheel
                    self._scroll += (L["row_h"] if event.button == 5 else -L["row_h"])
                    self._clamp_scroll(L)
                elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                    act = self._click(event.pos, L, slots, buttons, btn_rects) or act
                elif event.type == pygame.KEYDOWN:
                    k = event.key
                    if k == pygame.K_ESCAPE:
                        self._play("back")
                        return None
                    if k in (pygame.K_UP, pygame.K_DOWN, pygame.K_PAGEUP, pygame.K_PAGEDOWN,
                             pygame.K_HOME, pygame.K_END):
                        step = {pygame.K_UP: -1, pygame.K_DOWN: 1, pygame.K_PAGEUP: -3,
                                pygame.K_PAGEDOWN: 3, pygame.K_HOME: -self._n, pygame.K_END: self._n}[k]
                        self._sel = max(0, min(self._n - 1, self._sel + step))
                        self._play("move")
                        pending_scroll_to_sel = True
                    elif k in (pygame.K_RETURN, pygame.K_KP_ENTER):
                        act = "primary"
                    elif k == pygame.K_DELETE and info.exists:
                        act = "delete"
                    elif k == pygame.K_F2 and info.playable:
                        act = "rename"

            if act == "back":
                self._play("back")
                return None
            if act:
                result = self._do(act, info, slots)
                if result is not None:
                    return result
                pending_scroll_to_sel = True
                continue

            self._draw(L, slots, buttons, btn_rects)
            self._cursor()
            pygame.display.flip()

    # ═════════════════════════════════════════════════════════════════════════
    # actions
    # ═════════════════════════════════════════════════════════════════════════
    def _buttons(self, info: SaveSlotInfo, slots) -> list:
        """[(id, label, enabled, danger)] for the selected slot."""
        if not info.exists:
            primary = ("primary", "Create", True, False)
        elif info.corrupt:
            primary = ("primary", "Restore", info.has_backup, False)
        else:
            primary = ("primary", "Play", True, False)
        return [
            primary,
            ("rename",   "Rename",    info.playable, False),
            ("copy",     "Copy",      info.playable, False),
            ("recreate", "Re-create", info.playable, False),
            ("delete",   "Delete",    info.exists, True),
            ("back",     "Back",      True, False),
        ]

    def _click(self, pos, L, slots, buttons, btn_rects):
        for (bid, _lbl, enabled, _d), rect in zip(buttons, btn_rects):
            if rect.collidepoint(pos):
                return bid if enabled else None
        if L["list"].collidepoint(pos):
            idx = (pos[1] - L["list"].y + self._scroll) // L["row_h"]
            if 0 <= idx < self._n:
                now = pygame.time.get_ticks()
                again = (self._last_click[0] == idx and now - self._last_click[1] <= DOUBLE_CLICK_MS)
                self._sel = idx
                self._last_click = (idx, 0 if again else now)
                self._play("move")
                if again:
                    return "primary"
        return None

    def _do(self, act: str, info: SaveSlotInfo, slots) -> Optional[dict]:
        """Run one button.  Returns an action dict to leave the screen, else None (stay)."""
        s = self.saves
        slot = info.slot
        s.last_error = ""
        if act == "primary":
            if not info.exists:
                self._play("ok")
                return self._create_flow(slot, existing=None)
            if info.corrupt:
                if info.has_backup:
                    self._play("ok")
                    if self._dlg_confirm("Restore backup",
                                         [f"Replace the damaged \"{info.display_name}\" with its backup?",
                                          "The damaged file is kept as slot_%d.json.broken." % slot],
                                         "Restore", danger=False):
                        if s.restore_backup(slot):
                            self._flash("Backup restored.", C_OK)
                        else:
                            self._dlg_message("Restore failed", [s.last_error or "Unknown error."])
                else:
                    self._dlg_message("Damaged save", ["This save cannot be read and has no backup.",
                                                       "You can delete it to get rid of it."])
                return None
            self._play("ok")
            return {"action": "load_game", "slot": slot}
        if act == "rename":
            res = self._dlg_fields("Rename world", [("World name", info.display_name, 24, "")], "Rename")
            if res is not None:
                if s.rename_slot(slot, res[0]):
                    self._flash("Renamed.", C_OK)
                else:
                    self._dlg_message("Could not rename", [s.last_error])
            return None
        if act == "copy":
            self._play("ok")
            dst = s.copy_slot(slot)
            if dst is None:
                self._dlg_message("Could not copy", [s.last_error or "Unknown error."])
            else:
                self._sel = next((i for i, x in enumerate(self.saves.all_slots()) if x.slot == dst), self._sel)
                self._flash("World copied.", C_OK)
            return None
        if act == "recreate":
            self._play("ok")
            return self._create_flow(slot, existing=info)
        if act == "delete":
            self._play("ok")
            name = info.display_name if not info.corrupt else "this damaged save"
            if self._dlg_confirm("Delete world",
                                 [f"Delete \"{name}\" forever?",
                                  "This erases the save, its backup and its picture. It cannot be undone."],
                                 "Delete", danger=True):
                if s.delete_slot(slot):
                    self._flash("World deleted.", C_OK)
                else:
                    self._dlg_message("Could not delete", [s.last_error or "Unknown error."])
            return None
        return None

    def _flash(self, text: str, col):
        self._banner, self._banner_col = text, col

    def _create_flow(self, slot: int, existing: Optional[SaveSlotInfo]) -> Optional[dict]:
        """The Create World dialog. Returns the new_game action or None if cancelled."""
        name = f"World {slot + 1}"
        seed_txt = ""
        warn = []
        if existing is not None:
            name = existing.display_name
            seed_txt = str(existing.seed)
            warn = [f"This REPLACES \"{existing.display_name}\". Its save is erased."]
        elif self.saves.slot_info(slot).exists:
            warn = ["This REPLACES an existing save."]
        res = self._dlg_fields(
            "Create new world" if existing is None else "Re-create world",
            [("World name", name, 24, ""), ("Seed (empty = random)", seed_txt, 20, "random")],
            "Create", warn=warn, danger=bool(warn))
        if res is None:
            return None
        return {"action": "new_game", "slot": slot,
                "seed": (res[1].strip() or None), "world_name": res[0].strip() or f"World {slot + 1}"}

    # ═════════════════════════════════════════════════════════════════════════
    # layout
    # ═════════════════════════════════════════════════════════════════════════
    def _layout(self, slots) -> dict:
        sw, sh = self.screen.get_size()
        m = max(6, sh // 40)
        tf, bf, sf = self.f_title, self.f_body, self.f_small
        title_h = tf.get_linesize() + m
        banner_h = sf.get_linesize() + 2

        # button bar: one row if it fits, else two
        btn_h = bf.get_linesize() + max(6, m)
        info = slots[self._sel]
        labels = [b[1] for b in self._buttons(info, slots)]
        pad = max(8, m)
        widths = [bf.size(t)[0] + pad * 2 for t in labels]
        one_row = sum(widths) + (len(widths) - 1) * m <= sw - 2 * m
        rows = 1 if one_row else 2
        foot_h = rows * btn_h + (rows - 1) * m + m * 2

        top = title_h + banner_h + m // 2
        content = pygame.Rect(m, top, sw - 2 * m, max(20, sh - top - foot_h))
        wide = sw >= 560 and content.h >= 120
        if wide:
            list_w = int(content.w * 0.52)
            list_r = pygame.Rect(content.x, content.y, list_w, content.h)
            det_r = pygame.Rect(list_r.right + m, content.y, content.w - list_w - m, content.h)
        else:
            list_r = content.copy()
            det_r = None
        row_h = max(sf.get_linesize() * 2 + 10, bf.get_linesize() + sf.get_linesize() + 8)
        return dict(sw=sw, sh=sh, m=m, title_h=title_h, banner_h=banner_h, list=list_r, detail=det_r,
                    row_h=row_h, btn_h=btn_h, rows=rows, widths=widths, pad=pad, foot_y=sh - foot_h,
                    foot_h=foot_h, one_row=one_row)

    def _button_rects(self, L, buttons) -> list:
        m, bh = L["m"], L["btn_h"]
        n = len(buttons)
        rects = []
        if L["one_row"]:
            total = sum(L["widths"]) + (n - 1) * m
            x = L["sw"] // 2 - total // 2
            y = L["foot_y"] + m
            for w in L["widths"]:
                rects.append(pygame.Rect(x, y, w, bh))
                x += w + m
        else:
            per = (n + 1) // 2
            for r, grp in enumerate((range(0, per), range(per, n))):
                idxs = list(grp)
                total = sum(L["widths"][i] for i in idxs) + (len(idxs) - 1) * m
                x = L["sw"] // 2 - total // 2
                y = L["foot_y"] + m + r * (bh + m)
                for i in idxs:
                    rects.append(pygame.Rect(x, y, L["widths"][i], bh))
                    x += L["widths"][i] + m
        return rects

    def _clamp_scroll(self, L):
        max_scroll = max(0, self._n * L["row_h"] - L["list"].h)
        self._scroll = max(0, min(max_scroll, self._scroll))

    def _ensure_visible(self, L):
        top = self._sel * L["row_h"]
        bot = top + L["row_h"]
        if top < self._scroll:
            self._scroll = top
        elif bot > self._scroll + L["list"].h:
            self._scroll = bot - L["list"].h
        self._clamp_scroll(L)

    # ═════════════════════════════════════════════════════════════════════════
    # drawing
    # ═════════════════════════════════════════════════════════════════════════
    def _draw(self, L, slots, buttons, btn_rects):
        scr = self.screen
        scr.fill(C_BG)
        tf, bf, sf = self.f_title, self.f_body, self.f_small
        m = L["m"]
        mx, my = pygame.mouse.get_pos()

        t = tf.render("Select World", True, C_TITLE)
        scr.blit(t, (L["sw"] // 2 - t.get_width() // 2, m // 2))
        if self._banner:
            b = sf.render(fit_text(sf, self._banner, L["sw"] - 2 * m), True, self._banner_col)
            scr.blit(b, (L["sw"] // 2 - b.get_width() // 2, L["title_h"]))

        # list
        lr = L["list"]
        pygame.draw.rect(scr, C_PANEL, lr, border_radius=4)
        prev_clip = scr.get_clip()
        scr.set_clip(lr)
        for i, info in enumerate(slots):
            ry = lr.y + i * L["row_h"] - self._scroll
            if ry + L["row_h"] < lr.y or ry > lr.bottom:
                continue
            row = pygame.Rect(lr.x + 2, ry + 1, lr.w - (10 if self._needs_bar(L) else 4), L["row_h"] - 2)
            self._draw_row(row, info, i == self._sel, row.collidepoint(mx, my) and lr.collidepoint(mx, my), L, i)
        scr.set_clip(prev_clip)
        pygame.draw.rect(scr, C_LINE, lr, 1, border_radius=4)
        if self._needs_bar(L):
            self._draw_scrollbar(L)

        # details
        if L["detail"] is not None:
            self._draw_details(L["detail"], slots[self._sel], L)

        # buttons
        for (bid, label, enabled, danger), rect in zip(buttons, btn_rects):
            hov = enabled and rect.collidepoint(mx, my)
            col = C_DIM if not enabled else (C_WARN if danger else (C_SELECT if hov else C_NORMAL))
            pygame.draw.rect(scr, C_ROW_HOVER if hov else C_ROW, rect, border_radius=5)
            pygame.draw.rect(scr, col if (hov or bid == "primary" and enabled) else C_LINE, rect, 2, border_radius=5)
            txt = bf.render(label, True, col)
            scr.blit(txt, (rect.centerx - txt.get_width() // 2, rect.centery - txt.get_height() // 2))

    def _needs_bar(self, L) -> bool:
        return self._n * L["row_h"] > L["list"].h

    def _draw_scrollbar(self, L):
        lr = L["list"]
        total = self._n * L["row_h"]
        track = pygame.Rect(lr.right - 7, lr.y + 2, 5, lr.h - 4)
        pygame.draw.rect(self.screen, C_ROW, track, border_radius=2)
        h = max(12, int(track.h * lr.h / total))
        y = track.y + int((track.h - h) * (self._scroll / max(1, total - lr.h)))
        pygame.draw.rect(self.screen, C_ACCENT, (track.x, y, track.w, h), border_radius=2)

    def _draw_row(self, row, info: SaveSlotInfo, selected: bool, hovered: bool, L, pos: int = 0):
        scr = self.screen
        bf, sf = self.f_body, self.f_small
        bg = C_ROW_SEL if selected else (C_ROW_HOVER if hovered else C_ROW)
        pygame.draw.rect(scr, bg, row, border_radius=4)
        if selected:
            pygame.draw.rect(scr, C_ACCENT, row, 2, border_radius=4)
        pad = 6
        inner_w = row.w - pad * 2
        tag = sf.render(f"#{pos + 1}", True, C_DIM)
        scr.blit(tag, (row.right - pad - tag.get_width(), row.y + 3))
        name_w = inner_w - tag.get_width() - 6
        if not info.exists:
            l1, c1 = "+ New world", C_SELECT if (selected or hovered) else C_DIM
            l2, c2 = "Create a new world here", C_DIM
        elif info.corrupt:
            l1, c1 = "Damaged save", C_WARN
            l2 = "Has a backup - press Restore" if info.has_backup else "Cannot be read - Delete it"
            c2 = C_WARN
        else:
            l1 = info.display_name
            c1 = C_SELECT if (selected or hovered) else C_NORMAL
            l2 = f"{info.depth_name()}  Day {info.day_number()}  {info.playtime_str()}"
            c2 = C_ACCENT if selected else C_DIM
        scr.blit(bf.render(fit_text(bf, l1, name_w), True, c1), (row.x + pad, row.y + 2))
        scr.blit(sf.render(fit_text(sf, l2, inner_w), True, c2),
                 (row.x + pad, row.y + 2 + bf.get_linesize()))

    def _thumb(self, info: SaveSlotInfo, max_w: int, max_h: int):
        p = info.thumb_path
        if p is None:
            return None
        try:
            mt = p.stat().st_mtime_ns
        except OSError:
            return None
        hit = self._thumb_cache.get(p)
        if hit is None or hit[0] != mt:
            try:
                surf = pygame.image.load(str(p)).convert()
            except Exception:
                return None
            self._thumb_cache[p] = hit = (mt, surf)
        surf = hit[1]
        k = min(max_w / surf.get_width(), max_h / surf.get_height())
        size = (max(1, int(surf.get_width() * k)), max(1, int(surf.get_height() * k)))
        return pygame.transform.smoothscale(surf, size) if size != surf.get_size() else surf

    def _draw_details(self, r: pygame.Rect, info: SaveSlotInfo, L):
        scr = self.screen
        bf, sf = self.f_body, self.f_small
        pygame.draw.rect(scr, C_PANEL, r, border_radius=4)
        pygame.draw.rect(scr, C_LINE, r, 1, border_radius=4)
        pad = 8
        y = r.y + pad
        if not info.exists:
            for line in wrap_text(sf, "Choose Create to generate a new world.", r.w - pad * 2):
                scr.blit(sf.render(line, True, C_DIM), (r.x + pad, y))
                y += sf.get_linesize()
            return
        scr.blit(bf.render(fit_text(bf, info.display_name if not info.corrupt else "Damaged save",
                                    r.w - pad * 2), True, C_WARN if info.corrupt else C_SELECT), (r.x + pad, y))
        y += bf.get_linesize() + 4
        if info.corrupt:
            lines = [("File", info.size_str()), ("Changed", info.saved_at),
                     ("Backup", "available" if info.has_backup else "none")]
        else:
            th = self._thumb(info, r.w - pad * 2, max(0, int(r.h * 0.42)))
            if th is not None:
                scr.blit(th, (r.x + pad, y))
                pygame.draw.rect(scr, C_LINE, (r.x + pad - 1, y - 1, th.get_width() + 2, th.get_height() + 2), 1)
                y += th.get_height() + 6
            lines = [("Place", f"{info.depth_name()}  X {info.wx}  Y {info.wy}"),
                     ("Day", f"{info.day_number()}   Played {info.playtime_str()}"),
                     ("Health", f"{info.hp}/{info.max_hp}"),
                     ("Seed", str(info.seed)),
                     ("Saved", info.saved_at or "-"),
                     ("File", info.size_str() + ("  + backup" if info.has_backup else ""))]
        for k, v in lines:
            if y + sf.get_linesize() > r.bottom - 2:
                break
            ks = sf.render(k, True, C_DIM)
            scr.blit(ks, (r.x + pad, y))
            vx = r.x + pad + max(ks.get_width() + 8, sf.size("Health ")[0] + 8)
            scr.blit(sf.render(fit_text(sf, v, r.right - pad - vx), True, C_NORMAL), (vx, y))
            y += sf.get_linesize()

    # ═════════════════════════════════════════════════════════════════════════
    # modal dialogs
    # ═════════════════════════════════════════════════════════════════════════
    def _dim_backdrop(self):
        return self.screen.copy()

    def _panel(self, backdrop, w, h, title, danger=False) -> pygame.Rect:
        scr = self.screen
        scr.blit(backdrop, (0, 0))
        ov = pygame.Surface(scr.get_size(), pygame.SRCALPHA)
        ov.fill(C_OVERLAY)
        scr.blit(ov, (0, 0))
        rect = pygame.Rect(0, 0, w, h)
        rect.center = (scr.get_width() // 2, scr.get_height() // 2)
        pygame.draw.rect(scr, C_PANEL, rect, border_radius=8)
        pygame.draw.rect(scr, C_WARN if danger else C_LINE, rect, 2, border_radius=8)
        t = self.f_title.render(title, True, C_WARN if danger else C_TITLE)
        scr.blit(t, (rect.centerx - t.get_width() // 2, rect.y + 6))
        return rect

    def _dlg_buttons(self, rect, labels, focus, danger_idx=None):
        """Draw a row of buttons along the bottom of `rect`; returns their rects."""
        bf = self.f_body
        m = max(6, self.screen.get_height() // 40)
        bh = bf.get_linesize() + m
        widths = [bf.size(t)[0] + m * 3 for t in labels]
        total = sum(widths) + (len(widths) - 1) * m
        x = rect.centerx - total // 2
        y = rect.bottom - bh - m
        mx, my = pygame.mouse.get_pos()
        out = []
        for i, (t, w) in enumerate(zip(labels, widths)):
            r = pygame.Rect(x, y, w, bh)
            hov = r.collidepoint(mx, my)
            col = C_WARN if i == danger_idx else (C_SELECT if (hov or i == focus) else C_NORMAL)
            pygame.draw.rect(self.screen, C_ROW_HOVER if (hov or i == focus) else C_ROW, r, border_radius=5)
            pygame.draw.rect(self.screen, col if (hov or i == focus) else C_LINE, r, 2, border_radius=5)
            ts = bf.render(t, True, col)
            self.screen.blit(ts, (r.centerx - ts.get_width() // 2, r.centery - ts.get_height() // 2))
            out.append(r)
            x += w + m
        return out

    def _dlg_message(self, title: str, lines: list[str]):
        self._refresh_fonts()
        self._dlg_confirm(title, lines, "OK", danger=False, cancel=None)

    def _dlg_confirm(self, title: str, lines: list[str], ok_label: str, danger: bool = False,
                     cancel: Optional[str] = "Cancel") -> bool:
        """Modal yes/no.  Focus starts on Cancel so a stray Enter never destroys anything."""
        self._refresh_fonts()
        back = self._dim_backdrop()
        labels = [cancel, ok_label] if cancel else [ok_label]
        focus = 0 if cancel else 0
        ok_idx = len(labels) - 1
        while True:
            self.menu.clock.tick(60)
            sw, sh = self.screen.get_size()
            m = max(6, sh // 40)
            w = min(sw - 2 * m, max(sw * 3 // 4, 200))
            sf = self.f_small
            body = []
            for ln in lines:
                body += wrap_text(sf, ln, w - 2 * m)
            h = min(sh - 2 * m, self.f_title.get_linesize() + 12 + len(body) * sf.get_linesize()
                    + self.f_body.get_linesize() + m * 4)
            rect = self._panel(back, w, h, title, danger=danger)
            y = rect.y + self.f_title.get_linesize() + 10
            for ln in body:
                s = sf.render(fit_text(sf, ln, w - 2 * m), True, C_NORMAL)
                self.screen.blit(s, (rect.x + m, y))
                y += sf.get_linesize()
            rects = self._dlg_buttons(rect, labels, focus, danger_idx=ok_idx if danger else None)
            self._cursor()
            pygame.display.flip()
            for e in pygame.event.get():
                if e.type == pygame.QUIT:
                    pygame.event.post(e)
                    return False
                if e.type == pygame.KEYDOWN:
                    if e.key == pygame.K_ESCAPE:
                        self._play("back")
                        return False if cancel else True
                    if e.key in (pygame.K_LEFT, pygame.K_RIGHT, pygame.K_TAB) and cancel:
                        focus = 1 - focus
                    if e.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                        return (focus == ok_idx)
                if e.type == pygame.MOUSEBUTTONDOWN and e.button == 1:
                    for i, r in enumerate(rects):
                        if r.collidepoint(e.pos):
                            self._play("ok" if i == ok_idx else "back")
                            return i == ok_idx

    def _dlg_fields(self, title: str, fields: list, ok_label: str, warn: Optional[list] = None,
                    danger: bool = False) -> Optional[list]:
        """Modal with text fields [(label, initial, max_len, hint)].  Returns the values or None."""
        self._refresh_fonts()
        back = self._dim_backdrop()
        values = [f[1] for f in fields]
        active = 0
        warn = warn or []
        while True:
            self.menu.clock.tick(60)
            sw, sh = self.screen.get_size()
            m = max(6, sh // 40)
            bf, sf = self.f_body, self.f_small
            w = min(sw - 2 * m, max(sw * 4 // 5, 220))
            warn_lines = []
            for ln in warn:
                warn_lines += wrap_text(sf, ln, w - 2 * m)
            field_h = bf.get_linesize() + 8
            h = (self.f_title.get_linesize() + 10 + len(fields) * (sf.get_linesize() + field_h + m)
                 + len(warn_lines) * sf.get_linesize() + bf.get_linesize() + m * 4)
            h = min(h, sh - 2 * m)
            rect = self._panel(back, w, h, title, danger=danger)
            y = rect.y + self.f_title.get_linesize() + 10
            field_rects = []
            blink = (pygame.time.get_ticks() // 500) % 2 == 0
            for i, (label, _init, maxlen, hint) in enumerate(fields):
                self.screen.blit(sf.render(label, True, C_DIM), (rect.x + m, y))
                y += sf.get_linesize()
                fr = pygame.Rect(rect.x + m, y, w - 2 * m, field_h)
                field_rects.append(fr)
                pygame.draw.rect(self.screen, (25, 25, 40), fr, border_radius=4)
                pygame.draw.rect(self.screen, C_ACCENT if i == active else C_LINE, fr, 2, border_radius=4)
                shown = values[i]
                if shown:
                    txt = shown + ("|" if (i == active and blink) else "")
                    col = C_SELECT
                else:
                    txt = ("|" if (i == active and blink) else "") or hint
                    col = C_SELECT if (i == active and blink) else C_DIM
                # keep the END of long text visible
                while bf.size(txt)[0] > fr.w - 12 and len(txt) > 1:
                    txt = txt[1:]
                self.screen.blit(bf.render(txt, True, col), (fr.x + 6, fr.y + 4))
                y += field_h + m
            for ln in warn_lines:
                self.screen.blit(sf.render(ln, True, C_WARN), (rect.x + m, y))
                y += sf.get_linesize()
            rects = self._dlg_buttons(rect, ["Cancel", ok_label], -1, danger_idx=1 if danger else None)
            self._cursor()
            pygame.display.flip()
            for e in pygame.event.get():
                if e.type == pygame.QUIT:
                    pygame.event.post(e)
                    return None
                if e.type == pygame.MOUSEBUTTONDOWN and e.button == 1:
                    for i, fr in enumerate(field_rects):
                        if fr.collidepoint(e.pos):
                            active = i
                    if rects[0].collidepoint(e.pos):
                        self._play("back")
                        return None
                    if rects[1].collidepoint(e.pos) and values[0].strip():
                        self._play("ok")
                        return values
                if e.type == pygame.KEYDOWN:
                    if e.key == pygame.K_ESCAPE:
                        self._play("back")
                        return None
                    if e.key in (pygame.K_TAB, pygame.K_DOWN):
                        active = (active + 1) % len(fields)
                    elif e.key == pygame.K_UP:
                        active = (active - 1) % len(fields)
                    elif e.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                        if active < len(fields) - 1:
                            active += 1
                        elif values[0].strip():
                            self._play("ok")
                            return values
                    elif clipboard.is_paste(e):
                        values[active] = (values[active] + clipboard.get_line())[:fields[active][2]]
                    elif e.key == pygame.K_BACKSPACE:
                        values[active] = values[active][:-1]
                    elif e.unicode and e.unicode.isprintable() and len(values[active]) < fields[active][2]:
                        values[active] += e.unicode