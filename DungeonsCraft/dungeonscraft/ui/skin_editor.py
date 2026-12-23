"""
skin_editor.py
--------------
The "Player Skin" screen (main menu and pause menu): re-colour the hero's cape, skin, hair, eyes,
tunic, pants and boots. Everything you pick shows at once on an animated preview, and the same
colours are used in EVERY animation in the game (see core/skin.py for how).

Left   : the parts of the hero.
Middle : the hero, walking, in the four directions (click a small one to look at that side).
Right  : the colour of the selected part -- pick on the square + hue bar, drag the R / G / B
         sliders, type a hex code, or click a ready-made colour. A part with several shades
         (the cape has 4) lets you edit each shade; "Link shades" keeps them in step with the
         main one so the cloth keeps its shading.
Left, under the parts: "My Skins" -- keep as many named skins as you like, load one later and
         keep changing it (see _run_library).
Bottom : Reset Part / Reset All / Random / Save / Cancel  (Esc = Cancel).
"""
from __future__ import annotations

import colorsys

import pygame

from dungeonscraft.core import clipboard
from dungeonscraft.core import skin

C_BG        = (10, 10, 20)
C_PANEL     = (18, 18, 30)
C_LINE      = (60, 60, 90)
C_TITLE     = (255, 220, 80)
C_TEXT      = (200, 200, 215)
C_DIM       = (110, 110, 135)
C_SELECT    = (255, 255, 255)
C_ACCENT    = (100, 200, 255)
C_HOVER     = (30, 30, 55)
C_OVERLAY   = (0, 0, 0, 200)
C_WARN      = (255, 100, 80)

DIRS = ("down", "left", "up", "right")
SV_N = 24                     # resolution of the saturation / value square before it is stretched
HEX_DIGITS = "0123456789abcdefABCDEF"


def _contrast(rgb):
    """Black or white text, whichever reads on top of `rgb`."""
    return (20, 20, 25) if (0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]) > 140 else (245, 245, 250)


def _to_hex(rgb) -> str:
    return "#%02X%02X%02X" % tuple(rgb)


def _parse_hex(text: str):
    t = text.strip().lstrip("#")
    if len(t) == 3:
        t = "".join(ch * 2 for ch in t)
    if len(t) != 6:
        return None
    try:
        return (int(t[0:2], 16), int(t[2:4], 16), int(t[4:6], 16))
    except ValueError:
        return None


class SkinEditor:
    def __init__(self, menu):
        self.m = menu
        self._raw = None              # {dir: [3 raw frames]}, loaded once
        self._sv_cache = (None, None)  # ((hue key, w, h), surface)
        self._hue_cache = (None, None)

    # ── data ──────────────────────────────────────────────────────────────────

    def _load_raw(self) -> dict:
        folder = self.m._assets_dir / "player"
        raw = {}
        for d in DIRS:
            frames = []
            for i in range(3):
                try:
                    frames.append(skin.load_image(folder / f"{d}{i}.png"))
                except Exception:
                    frames.append(pygame.Surface((16, 16), pygame.SRCALPHA))
            raw[d] = frames
        # the bare-hand poses (the hands are only visible in these and in the tool / bow poses)
        self._raw_hands = {}
        for d in DIRS:
            frames = []
            for i in (1, 2, 3):
                try:
                    frames.append(skin.load_image(folder / f"main_{d}_hand{i}.png"))
                except Exception:
                    pass
            self._raw_hands[d] = frames or list(raw[d])
        return raw

    def _build_preview(self, big: int, small: int) -> dict:
        """{dir: ([big frames], small idle frame, [big frames with the hands showing])},
        recoloured with the colours being edited."""
        mapping = skin.active_mapping()
        out = {}
        for d, frames in self._raw.items():
            rec = [skin.recolor(f, mapping) for f in frames]
            bigs = [pygame.transform.scale(f, (f.get_width() * big, f.get_height() * big)) for f in rec]
            sm = pygame.transform.scale(rec[0], (rec[0].get_width() * small, rec[0].get_height() * small))
            hrec = [skin.recolor(f, mapping) for f in self._raw_hands.get(d, frames)]
            hbigs = [pygame.transform.scale(f, (f.get_width() * big, f.get_height() * big)) for f in hrec]
            out[d] = (bigs, sm, hbigs)
        return out

    # ── colour pickers (cached gradients) ─────────────────────────────────────

    def _sv_surface(self, hue: float, w: int, h: int) -> pygame.Surface:
        key = (round(hue * 360), w, h)
        if self._sv_cache[0] == key:
            return self._sv_cache[1]
        small = pygame.Surface((SV_N, SV_N))
        for yy in range(SV_N):
            v = 1.0 - yy / (SV_N - 1)
            for xx in range(SV_N):
                r, g, b = colorsys.hsv_to_rgb(hue, xx / (SV_N - 1), v)
                small.set_at((xx, yy), (int(r * 255), int(g * 255), int(b * 255)))
        surf = pygame.transform.smoothscale(small, (max(1, w), max(1, h)))
        self._sv_cache = (key, surf)
        return surf

    def _hue_surface(self, w: int, h: int) -> pygame.Surface:
        key = (w, h)
        if self._hue_cache[0] == key:
            return self._hue_cache[1]
        small = pygame.Surface((96, 2))
        for xx in range(96):
            r, g, b = colorsys.hsv_to_rgb(xx / 96.0, 1.0, 1.0)
            for yy in range(2):
                small.set_at((xx, yy), (int(r * 255), int(g * 255), int(b * 255)))
        surf = pygame.transform.smoothscale(small, (max(1, w), max(1, h)))
        self._hue_cache = (key, surf)
        return surf

    # ── small button helpers (compact, so the labels always fit) ────────────

    def _button(self, rect, text, hot=False, warn=False, disabled=False):
        m = self.m
        hov = rect.collidepoint(pygame.mouse.get_pos()) and not disabled
        col = C_WARN if warn else (C_DIM if disabled else (C_SELECT if (hov or hot) else C_TEXT))
        if (hov or hot) and not disabled:
            pygame.draw.rect(m.screen, C_HOVER, rect, border_radius=6)
            pygame.draw.rect(m.screen, col, rect, 2, border_radius=6)
        t = m._r(text, m.font_small, col)
        m.screen.blit(t, (rect.centerx - t.get_width() // 2, rect.centery - t.get_height() // 2))

    def _bar(self, labels, y, h, warn=(), disabled=()):
        """A centred row of buttons that shrinks its padding until it fits the window."""
        m = self.m
        fs = m.font_small
        widths = [fs.size(t)[0] for t in labels]
        gap, padx = 6, 14
        room = m.sw - 2 * max(6, m.sh // 60)
        while padx > 3 and sum(widths) + 2 * padx * len(labels) + gap * (len(labels) - 1) > room:
            padx -= 1
        total = sum(widths) + 2 * padx * len(labels) + gap * (len(labels) - 1)
        x = (m.sw - total) // 2
        rects = []
        for t, w in zip(labels, widths):
            r = pygame.Rect(x, y, w + 2 * padx, h)
            self._button(r, t, warn=(t in warn), disabled=(t in disabled))
            rects.append(r)
            x += r.w + gap
        return rects

    # ── My Skins: save / load named skins ────────────────────────────────────

    def _run_library(self, bg_snap) -> bool:
        """Lists the saved skins. Returns True if one was LOADED into the editor."""
        m = self.m
        sel, scroll = 0, 0
        typing = None                  # None | ["new" | "rename", text]
        msg, msg_t = "", 0.0
        confirm = None                 # name asked "really delete?"
        loaded = False
        blink = 0.0
        ts = max(2, min(5, m.sh // 140))             # thumbnail scale
        thumbs, thumbs_for = {}, None

        def say(text):
            nonlocal msg, msg_t
            msg, msg_t = text, 3.0

        while True:
            m.clock.tick(60)
            dt = 1.0 / 60.0
            blink += dt
            msg_t = max(0.0, msg_t - dt)
            sw, sh = m.sw, m.sh
            fs, fb = m.font_small, m.font_big
            lh = fs.get_linesize()
            pad = max(6, sh // 60)
            names = skin.library_names()
            sel = max(0, min(sel, len(names) - 1)) if names else 0

            bar_h = lh + pad * 2
            bar_y = sh - pad - bar_h
            top = pad + fb.get_height() + pad
            list_bottom = bar_y - pad - lh - pad
            row_h = max(16 * ts + 8, lh + 14)
            panel_w = min(sw - 2 * pad, int(sw * 0.70))
            panel = pygame.Rect(sw // 2 - panel_w // 2, top, panel_w, max(row_h, list_bottom - top))
            visible = max(1, panel.h // row_h)
            scroll = max(0, min(scroll, max(0, len(names) - visible)))
            if sel < scroll:
                scroll = sel
            if sel >= scroll + visible:
                scroll = sel - visible + 1

            clicked, click_pos = False, (0, 0)
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    return loaded
                if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                    clicked, click_pos = True, event.pos
                if event.type == getattr(pygame, "MOUSEWHEEL", -1) and typing is None:
                    scroll -= event.y
                if event.type == pygame.KEYDOWN:
                    if typing is not None:
                        if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                            kind, text = typing
                            typing = None
                            if kind == "new":
                                name = skin.unique_name(text)
                                if skin.library_save(name):
                                    sel = skin.library_names().index(name)
                                    say(f"Saved as {name}")
                                else:
                                    say("The list is full - delete a skin first")
                            elif kind == "rename" and names:
                                new = skin.clean_name(text)
                                if new == names[sel]:
                                    pass
                                elif skin.library_rename(names[sel], new):
                                    sel = skin.library_names().index(new)
                                    say(f"Renamed to {new}")
                                else:
                                    say("That name is empty or already used")
                        elif event.key == pygame.K_ESCAPE:
                            typing = None
                        elif clipboard.is_paste(event):
                            typing[1] = (typing[1] + clipboard.get_line())[:skin.MAX_NAME]
                        elif event.key == pygame.K_BACKSPACE:
                            typing[1] = typing[1][:-1]
                        elif event.unicode and event.unicode.isprintable() and len(typing[1]) < skin.MAX_NAME:
                            typing[1] += event.unicode
                    elif event.key == pygame.K_ESCAPE:
                        m._play(m._snd_back)
                        return loaded
                    elif event.key == pygame.K_UP and names:
                        sel = max(0, sel - 1)
                        confirm = None
                    elif event.key == pygame.K_DOWN and names:
                        sel = min(len(names) - 1, sel + 1)
                        confirm = None

            # the list may have changed in the events above (save / rename): read it again
            names = skin.library_names()
            sel = max(0, min(sel, len(names) - 1)) if names else 0
            if thumbs_for != names:                  # (re)build the little previews
                thumbs = {}
                for n in names:
                    rec = skin.recolor(self._raw["down"][0], skin.mapping_for(skin.library_colors(n), skin.library_linked(n)))
                    thumbs[n] = pygame.transform.scale(rec, (rec.get_width() * ts, rec.get_height() * ts))
                thumbs_for = list(names)
            scroll = max(0, min(scroll, max(0, len(names) - visible)))

            # ── draw ──
            if bg_snap is not None:
                m.screen.blit(bg_snap, (0, 0))
                ov = pygame.Surface((sw, sh), pygame.SRCALPHA)
                ov.fill(C_OVERLAY)
                m.screen.blit(ov, (0, 0))
            else:
                m.screen.fill(C_BG)
            scr = m.screen
            title = m._r("My Skins", fb, C_TITLE)
            scr.blit(title, (sw // 2 - title.get_width() // 2, pad))
            pygame.draw.rect(scr, C_PANEL, panel, border_radius=8)
            pygame.draw.rect(scr, C_LINE, panel, 2, border_radius=8)

            mp = pygame.mouse.get_pos()
            row_rects = []
            if not names:
                t = m._r("No saved skins yet.  Press 'Save New' to keep the look you are editing.", fs, C_DIM)
                scr.blit(t, (panel.centerx - t.get_width() // 2, panel.centery - t.get_height() // 2))
            for k in range(visible):
                idx = scroll + k
                if idx >= len(names):
                    break
                n = names[idx]
                r = pygame.Rect(panel.x + 4, panel.y + k * row_h, panel.w - 8, row_h - 2)
                row_rects.append((idx, r))
                hov = r.collidepoint(mp)
                if idx == sel or hov:
                    pygame.draw.rect(scr, C_HOVER, r, border_radius=6)
                    pygame.draw.rect(scr, C_ACCENT if idx == sel else C_LINE, r, 2, border_radius=6)
                img = thumbs.get(n)
                if img is not None:
                    scr.blit(img, img.get_rect(midleft=(r.x + 8, r.centery)))
                    tx = r.x + 8 + img.get_width() + 10
                else:
                    tx = r.x + 10
                nt = m._r(n, fs, C_SELECT if idx == sel else C_TEXT)
                scr.blit(nt, (tx, r.centery - nt.get_height() // 2))
                # a strip of the colours of this skin
                cols = skin.library_colors(n)
                sq = max(8, min(r.h - 12, 20))
                x = r.right - 8 - len(skin.PART_IDS) * (sq + 2)
                if x > tx + nt.get_width() + 12:
                    for pid in skin.PART_IDS:
                        pygame.draw.rect(scr, cols[pid][0], (x, r.centery - sq // 2, sq, sq), border_radius=3)
                        x += sq + 2
            if len(names) > visible:
                hint = m._r(f"{scroll + 1}-{min(len(names), scroll + visible)} of {len(names)}  (mouse wheel)", fs, C_DIM)
                scr.blit(hint, (panel.right - hint.get_width() - 6, panel.bottom + 2))

            if msg_t > 0 and msg:
                mt = m._r(msg, fs, C_ACCENT)
                scr.blit(mt, (sw // 2 - mt.get_width() // 2, bar_y - pad - lh))

            have = bool(names)
            labels = ["Load", "Save Over", "Save New", "Rename",
                      "Really delete?" if (confirm is not None and have and confirm == names[sel]) else "Delete",
                      "Back"]
            rects = self._bar(labels, bar_y, bar_h,
                              warn=("Really delete?",),
                              disabled=() if have else ("Load", "Save Over", "Rename", "Delete"))

            if typing is not None:                      # name box on top of everything
                bw, bh = min(sw - 2 * pad, int(sw * 0.6)), lh * 3 + pad * 4
                box = pygame.Rect(sw // 2 - bw // 2, sh // 2 - bh // 2, bw, bh)
                pygame.draw.rect(scr, (14, 14, 26), box, border_radius=8)
                pygame.draw.rect(scr, C_ACCENT, box, 2, border_radius=8)
                prompt = m._r("Name this skin:" if typing[0] == "new" else "New name:", fs, C_TEXT)
                scr.blit(prompt, (box.x + pad, box.y + pad))
                caret = "_" if int(blink * 2) % 2 == 0 and len(typing[1]) < skin.MAX_NAME else ""
                tt = m._r(typing[1] + caret, fs, C_SELECT)
                scr.blit(tt, (box.x + pad, box.y + pad * 2 + lh))
                tip = m._r("Enter = OK     Esc = cancel", fs, C_DIM)
                scr.blit(tip, (box.x + pad, box.bottom - pad - lh))

            m._cursor()
            pygame.display.flip()

            if not clicked:
                continue
            if typing is not None:
                continue
            for idx, r in row_rects:
                if r.collidepoint(click_pos):
                    m._play(m._snd_move)
                    sel = idx
                    confirm = None
            for lab, r in zip(labels, rects):
                if not r.collidepoint(click_pos):
                    continue
                if lab == "Back":
                    m._play(m._snd_back)
                    return loaded
                if lab == "Save New":
                    m._play(m._snd_confirm)
                    if len(names) >= skin.MAX_SKINS:
                        say("The list is full - delete a skin first")
                    else:
                        typing = ["new", skin.unique_name(f"Skin {len(names) + 1}")]
                    confirm = None
                elif not have:
                    pass
                elif lab == "Load":
                    m._play(m._snd_confirm)
                    skin.library_load(names[sel])
                    return True
                elif lab == "Save Over":
                    m._play(m._snd_confirm)
                    if skin.library_save(names[sel]):
                        thumbs_for = None
                        say(f"Saved over {names[sel]}")
                    confirm = None
                elif lab == "Rename":
                    m._play(m._snd_confirm)
                    typing = ["rename", names[sel]]
                    confirm = None
                elif lab in ("Delete", "Really delete?"):
                    m._play(m._snd_confirm)
                    if confirm == names[sel]:
                        gone = names[sel]
                        skin.library_delete(gone)
                        confirm = None
                        say(f"Deleted {gone}")
                    else:
                        confirm = names[sel]

    # ── the screen ────────────────────────────────────────────────────────────

    def run(self, overlay: bool = False) -> None:
        m = self.m
        skin.ensure_loaded(m.settings._path.parent / "skin.json")
        if self._raw is None:
            self._raw = self._load_raw()
        backup = skin.snapshot()
        bg_snap = m.screen.copy() if overlay else None

        part_i = 0
        shade_i = 0
        dir_i = 0
        hsv = [0.0, 0.0, 1.0]
        drag = None                    # None | "sv" | "hue" | "r" | "g" | "b"
        hex_edit = False
        hex_text = ""
        hex_fresh = False              # just opened: the first key typed replaces the old code
        anim_t = 0.0
        preview = None
        preview_key = None
        dirty = True

        def cur_pid():
            return skin.PART_IDS[part_i]

        def cur_rgb():
            return tuple(skin.get_colors(cur_pid())[shade_i])

        def sync_hsv():
            r, g, b = cur_rgb()
            h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
            if s > 0.004 and v > 0.004:
                hsv[0] = h                       # a grey has no hue: keep the one we had
            if v > 0.004:
                hsv[1] = s
            hsv[2] = v

        def set_rgb(rgb, resync=True):
            nonlocal dirty
            skin.set_shade(cur_pid(), shade_i, rgb)
            dirty = True
            if resync:
                sync_hsv()

        def set_from_hsv():
            r, g, b = colorsys.hsv_to_rgb(hsv[0] % 1.0, max(0.0, min(1.0, hsv[1])), max(0.0, min(1.0, hsv[2])))
            set_rgb((r * 255, g * 255, b * 255), resync=False)

        def finish_hex():
            nonlocal hex_edit
            rgb = _parse_hex(hex_text)
            if rgb is not None:
                set_rgb(rgb)
            hex_edit = False

        sync_hsv()

        while True:
            m.clock.tick(60)
            dt = 1.0 / 60.0
            anim_t += dt
            sw, sh = m.sw, m.sh
            fs, fm, fb = m.font_small, m.font_mid, m.font_big
            lh = fs.get_linesize()
            pad = max(6, sh // 60)

            # ── layout ──
            title_h = fb.get_height()
            top = pad + title_h + pad
            bottom = sh - (lh + pad * 3)
            content_h = max(60, bottom - top - pad)
            left_w = int(sw * 0.24)
            right_w = int(sw * 0.38)
            left = pygame.Rect(pad, top, left_w, content_h)
            right = pygame.Rect(sw - pad - right_w, top, right_w, content_h)
            mid = pygame.Rect(left.right + pad, top, max(40, right.left - pad - (left.right + pad)), content_h)

            pid = cur_pid()
            pid_label = skin.PARTS[part_i][1]
            shade_names = skin.PARTS[part_i][3]
            n_shades = len(shade_names)

            # left: part rows
            row_h = min(content_h // len(skin.PARTS), lh + pad * 2)
            part_rects = [pygame.Rect(left.x, left.y + i * (row_h + 2), left.w, row_h)
                          for i in range(len(skin.PARTS))]

            lib_h = lh + pad * 2
            lib_rect = pygame.Rect(left.x + 6, max(part_rects[-1].bottom + 6, left.bottom - lib_h - 6),
                                   left.w - 12, lib_h)

            # right: controls, flowing top to bottom
            ix = right.x + pad
            iw = right.w - pad * 2
            y = right.y + pad
            chip_rects = []
            link_rect = None
            if n_shades > 1:
                cw = iw // n_shades
                chip_rects = [pygame.Rect(ix + i * cw, y, cw - 2, lh + 8) for i in range(n_shades)]
                y += lh + 8 + pad // 2
            if n_shades > 1 or pid == "hands":
                link_rect = pygame.Rect(ix, y, iw, lh + 4)
                y += lh + 4 + pad // 2
            presets = skin.presets_for(pid)
            cols = 8
            ps = max(10, (iw - (cols - 1) * 3) // cols)
            prow = (len(presets) + cols - 1) // cols
            hue_h = max(10, sh // 45)
            slider_h = lh + 6
            hex_h = lh + 10
            fixed = hue_h + pad + 3 * (slider_h + 2) + pad + hex_h + pad
            presets_h = prow * (ps + 3)
            sq = min(iw, right.bottom - pad - y - fixed - presets_h - pad)
            show_presets = True
            if sq < 56:                      # a small window: drop the ready-made colours
                show_presets = False
                sq = min(iw, right.bottom - pad - y - fixed)
            sq = max(40, sq)
            sv_rect = pygame.Rect(ix, y, iw, sq)
            y += sq + 4
            hue_rect = pygame.Rect(ix, y, iw, hue_h)
            y += hue_h + pad
            lab_w = fs.size("W")[0] + 6
            val_w = fs.size("255")[0] + 6
            slider_rects = []
            for _ in range(3):
                slider_rects.append(pygame.Rect(ix + lab_w, y, iw - lab_w - val_w, slider_h))
                y += slider_h + 2
            y += pad
            hex_swatch = pygame.Rect(ix, y, hex_h, hex_h)
            hex_rect = pygame.Rect(ix + hex_h + 6, y, iw - hex_h - 6, hex_h)
            y += hex_h + pad
            preset_rects = []
            if show_presets:
                for i in range(len(presets)):
                    preset_rects.append(pygame.Rect(ix + (i % cols) * (ps + 3), y + (i // cols) * (ps + 3), ps, ps))

            # middle: preview
            dir_h = max(24, min(mid.w // 4, int(sh * 0.11)))
            big_area = pygame.Rect(mid.x, mid.y, mid.w, mid.h - dir_h - pad)
            big_scale = max(1, min(big_area.w // 18, (big_area.h - lh - pad) // 18))
            small_scale = max(1, (dir_h - 6) // 16)
            dir_rects = [pygame.Rect(mid.x + i * (mid.w // 4), mid.bottom - dir_h, mid.w // 4 - 4, dir_h)
                         for i in range(4)]

            # bottom buttons
            by = sh - pad - (lh + pad * 2) // 2

            # ── events ──
            clicked = False
            click_pos = (0, 0)
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    skin.restore(backup)
                    return
                if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                    clicked, click_pos = True, event.pos
                if event.type == pygame.MOUSEBUTTONUP and event.button == 1:
                    drag = None
                if event.type == pygame.KEYDOWN:
                    if hex_edit:
                        if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                            finish_hex()
                        elif event.key == pygame.K_ESCAPE:
                            hex_edit = False
                        elif clipboard.is_paste(event):
                            code = "".join(c for c in clipboard.get_line() if c in HEX_DIGITS)[:6].upper()
                            if code:
                                hex_text, hex_fresh = code, False
                                if len(code) == 6 and _parse_hex(code) is not None:
                                    set_rgb(_parse_hex(code))
                                    hex_fresh = True
                        elif event.key == pygame.K_BACKSPACE:
                            hex_text = "" if hex_fresh else hex_text[:-1]
                            hex_fresh = False
                        elif event.unicode and event.unicode in HEX_DIGITS:
                            if hex_fresh:
                                hex_text = ""
                                hex_fresh = False
                            if len(hex_text) < 6:
                                hex_text += event.unicode.upper()
                            if len(hex_text) == 6:         # complete code: show it at once
                                rgb_typed = _parse_hex(hex_text)
                                if rgb_typed is not None:
                                    set_rgb(rgb_typed)
                                    hex_fresh = True       # the next key starts a new code
                    elif event.key == pygame.K_ESCAPE:
                        m._play(m._snd_back)
                        skin.restore(backup)
                        return

            mp = pygame.mouse.get_pos()

            # ── press: what was clicked? ──
            if clicked:
                if hex_edit and not hex_rect.collidepoint(click_pos):
                    finish_hex()
                if sv_rect.collidepoint(click_pos):
                    drag = "sv"
                elif hue_rect.collidepoint(click_pos):
                    drag = "hue"
                else:
                    for i, r in enumerate(slider_rects):
                        if r.inflate(0, 6).collidepoint(click_pos):
                            drag = "rgb"[i]
                    if drag is None:
                        for i, r in enumerate(part_rects):
                            if r.collidepoint(click_pos):
                                m._play(m._snd_move)
                                part_i, shade_i = i, 0
                                hex_edit = False
                                sync_hsv()
                        for i, r in enumerate(chip_rects):
                            if r.collidepoint(click_pos):
                                m._play(m._snd_move)
                                shade_i = i
                                hex_edit = False
                                sync_hsv()
                        if lib_rect.collidepoint(click_pos):
                            m._play(m._snd_confirm)
                            if self._run_library(bg_snap):          # a saved skin was loaded
                                shade_i = 0
                                dirty = True
                                hex_edit = False
                                sync_hsv()
                        if link_rect is not None and link_rect.collidepoint(click_pos):
                            m._play(m._snd_confirm)
                            skin.set_linked(pid, not skin.is_linked(pid))
                            if pid != "hands" and skin.is_linked(pid):
                                skin.set_shade(pid, 0, skin.get_colors(pid)[0])   # re-derive the shades
                            dirty = True
                            sync_hsv()
                        if hex_rect.collidepoint(click_pos):
                            if not hex_edit:
                                hex_text = _to_hex(cur_rgb())[1:]
                            hex_edit = True
                            hex_fresh = True               # the next key replaces what is shown
                        for i, r in enumerate(preset_rects):
                            if r.collidepoint(click_pos):
                                m._play(m._snd_move)
                                set_rgb(presets[i])
                        for i, r in enumerate(dir_rects):
                            if r.collidepoint(click_pos):
                                m._play(m._snd_move)
                                dir_i = i
                        # bottom buttons are tested after they are drawn (below)

            # ── dragging a picker ──
            if drag is not None and pygame.mouse.get_pressed()[0]:
                if drag == "sv":
                    hsv[1] = (mp[0] - sv_rect.x) / max(1, sv_rect.w)
                    hsv[2] = 1.0 - (mp[1] - sv_rect.y) / max(1, sv_rect.h)
                    hsv[1] = max(0.0, min(1.0, hsv[1]))
                    hsv[2] = max(0.0, min(1.0, hsv[2]))
                    set_from_hsv()
                elif drag == "hue":
                    hsv[0] = max(0.0, min(0.999, (mp[0] - hue_rect.x) / max(1, hue_rect.w)))
                    set_from_hsv()
                elif drag in ("r", "g", "b"):
                    idx = "rgb".index(drag)
                    tr = slider_rects[idx]
                    val = max(0.0, min(1.0, (mp[0] - tr.x) / max(1, tr.w))) * 255
                    rgb = list(cur_rgb())
                    rgb[idx] = val
                    set_rgb(tuple(rgb))
            elif drag is not None:
                drag = None

            # ── preview frames (rebuilt only when colours or sizes change) ──
            key = (big_scale, small_scale)
            if dirty or preview is None or key != preview_key:
                preview = self._build_preview(big_scale, small_scale)
                preview_key = key
                dirty = False

            # ══ draw ══
            if bg_snap is not None:
                m.screen.blit(bg_snap, (0, 0))
                ov = pygame.Surface((sw, sh), pygame.SRCALPHA)
                ov.fill(C_OVERLAY)
                m.screen.blit(ov, (0, 0))
            else:
                m.screen.fill(C_BG)
            scr = m.screen

            title = m._r("Player Skin", fb, C_TITLE)
            scr.blit(title, (sw // 2 - title.get_width() // 2, pad))

            for rect in (left, mid, right):
                pygame.draw.rect(scr, C_PANEL, rect, border_radius=8)
                pygame.draw.rect(scr, C_LINE, rect, 2, border_radius=8)

            # left: parts
            for i, r in enumerate(part_rects):
                sel = (i == part_i)
                hov = r.collidepoint(mp)
                if sel or hov:
                    pygame.draw.rect(scr, C_HOVER, r, border_radius=6)
                    pygame.draw.rect(scr, C_ACCENT if sel else C_LINE, r, 2, border_radius=6)
                sw_sz = max(8, r.h - 10)
                main = skin.get_colors(skin.PART_IDS[i])[0]
                sw_r = pygame.Rect(r.x + 6, r.y + (r.h - sw_sz) // 2, sw_sz, sw_sz)
                pygame.draw.rect(scr, main, sw_r, border_radius=3)
                pygame.draw.rect(scr, C_LINE, sw_r, 1, border_radius=3)
                lab = m._r(skin.PARTS[i][1], fs, C_SELECT if (sel or hov) else C_TEXT)
                scr.blit(lab, (sw_r.right + 8, r.y + (r.h - lab.get_height()) // 2))

            self._button(lib_rect, "My Skins")
            pygame.draw.rect(scr, C_LINE, lib_rect, 1, border_radius=6)

            # middle: preview
            bigs, _sm, hbigs = preview[DIRS[dir_i]]
            if pid == "hands" and hbigs:            # the hands only show in these poses
                bigs = hbigs
            frame = bigs[int(anim_t / 0.16) % len(bigs)]
            ground = pygame.Rect(0, 0, int(frame.get_width() * 0.9), max(4, frame.get_height() // 7))
            ground.center = (big_area.centerx, big_area.centery + frame.get_height() // 2 - ground.h // 2 + lh // 2)
            pygame.draw.ellipse(scr, (30, 30, 46), ground)
            scr.blit(frame, frame.get_rect(center=(big_area.centerx, big_area.centery - lh // 2)))
            dl = m._r(DIRS[dir_i].capitalize(), fs, C_DIM)
            scr.blit(dl, (big_area.centerx - dl.get_width() // 2, big_area.bottom - dl.get_height() - 2))
            for i, r in enumerate(dir_rects):
                sel = (i == dir_i)
                if sel or r.collidepoint(mp):
                    pygame.draw.rect(scr, C_HOVER, r, border_radius=6)
                    pygame.draw.rect(scr, C_ACCENT if sel else C_LINE, r, 2, border_radius=6)
                img = preview[DIRS[i]][1]
                scr.blit(img, img.get_rect(center=r.center))

            # right: colour of the selected part
            for i, r in enumerate(chip_rects):
                col = skin.get_colors(pid)[i]
                pygame.draw.rect(scr, col, r, border_radius=4)
                pygame.draw.rect(scr, C_ACCENT if i == shade_i else C_LINE, r, 3 if i == shade_i else 1, border_radius=4)
                t = m._r(shade_names[i], fs, _contrast(col))
                scr.blit(t, (r.centerx - t.get_width() // 2, r.centery - t.get_height() // 2))
            if link_rect is not None:
                box = pygame.Rect(link_rect.x, link_rect.y + 2, lh, lh)
                pygame.draw.rect(scr, C_HOVER, box, border_radius=3)
                pygame.draw.rect(scr, C_LINE if not link_rect.collidepoint(mp) else C_SELECT, box, 2, border_radius=3)
                if skin.is_linked(pid):
                    pygame.draw.rect(scr, C_ACCENT, box.inflate(-6, -6), border_radius=2)
                lt = m._r("Same color as face" if pid == "hands" else "Link shades (keeps the shading)",
                          fs, C_TEXT)
                scr.blit(lt, (box.right + 6, link_rect.y + 2))

            sv = self._sv_surface(hsv[0] % 1.0, sv_rect.w, sv_rect.h)
            scr.blit(sv, sv_rect)
            pygame.draw.rect(scr, C_LINE, sv_rect, 1)
            cx = sv_rect.x + int(hsv[1] * sv_rect.w)
            cy = sv_rect.y + int((1.0 - hsv[2]) * sv_rect.h)
            pygame.draw.circle(scr, (255, 255, 255), (cx, cy), max(4, sq // 28) + 1, 2)
            pygame.draw.circle(scr, (0, 0, 0), (cx, cy), max(4, sq // 28) + 3, 1)

            scr.blit(self._hue_surface(hue_rect.w, hue_rect.h), hue_rect)
            pygame.draw.rect(scr, C_LINE, hue_rect, 1)
            hx = hue_rect.x + int((hsv[0] % 1.0) * hue_rect.w)
            pygame.draw.rect(scr, (255, 255, 255), (hx - 2, hue_rect.y - 2, 4, hue_rect.h + 4), border_radius=2)
            pygame.draw.rect(scr, (0, 0, 0), (hx - 2, hue_rect.y - 2, 4, hue_rect.h + 4), 1, border_radius=2)

            rgb = cur_rgb()
            for i, tr in enumerate(slider_rects):
                letter = "RGB"[i]
                scr.blit(m._r(letter, fs, C_TEXT), (ix, tr.y + (tr.h - lh) // 2))
                pygame.draw.rect(scr, (40, 40, 60), tr, border_radius=4)
                lo = list(rgb)
                hi = list(rgb)
                lo[i], hi[i] = 0, 255
                half = pygame.Rect(tr.x, tr.y + tr.h // 3, tr.w, max(3, tr.h // 3))
                steps = 16
                for s_i in range(steps):          # a small gradient strip from low to high
                    t0 = s_i / steps
                    colr = tuple(int(lo[k] + (hi[k] - lo[k]) * t0) for k in range(3))
                    pygame.draw.rect(scr, colr, (half.x + int(half.w * t0), half.y,
                                                 int(half.w / steps) + 1, half.h))
                kx = tr.x + int(rgb[i] / 255.0 * tr.w)
                pygame.draw.rect(scr, (255, 255, 255), (kx - 3, tr.y, 6, tr.h), border_radius=3)
                pygame.draw.rect(scr, (0, 0, 0), (kx - 3, tr.y, 6, tr.h), 1, border_radius=3)
                vt = m._r(str(int(rgb[i])), fs, C_TEXT)
                scr.blit(vt, (tr.right + 6, tr.y + (tr.h - vt.get_height()) // 2))

            pygame.draw.rect(scr, rgb, hex_swatch, border_radius=4)
            pygame.draw.rect(scr, C_LINE, hex_swatch, 1, border_radius=4)
            pygame.draw.rect(scr, C_HOVER, hex_rect, border_radius=4)
            pygame.draw.rect(scr, C_ACCENT if hex_edit else C_LINE, hex_rect, 2, border_radius=4)
            ht = ("#" + hex_text + ("_" if (int(anim_t * 2) % 2 == 0 and len(hex_text) < 6) else "")) \
                if hex_edit else _to_hex(rgb)
            hs = m._r(ht, fs, C_SELECT)
            scr.blit(hs, (hex_rect.x + 8, hex_rect.y + (hex_rect.h - hs.get_height()) // 2))
            if not hex_edit or hex_fresh:
                tip = m._r("type a code" if hex_edit else "click to type", fs, C_DIM)
                if hex_rect.w > hs.get_width() + tip.get_width() + 24:
                    scr.blit(tip, (hex_rect.right - tip.get_width() - 8,
                                   hex_rect.y + (hex_rect.h - tip.get_height()) // 2))

            for i, r in enumerate(preset_rects):
                pygame.draw.rect(scr, presets[i], r, border_radius=3)
                hov = r.collidepoint(mp)
                pygame.draw.rect(scr, C_SELECT if hov else C_LINE, r, 2 if hov else 1, border_radius=3)

            # bottom buttons
            labels = ("Reset Part", "Reset All", "Random", "Save", "Cancel")
            rects = self._bar(labels, sh - pad - (lh + pad * 2), lh + pad * 2, warn=("Cancel",))

            m._cursor()
            pygame.display.flip()

            if clicked:
                for lab, r in zip(labels, rects):
                    if not r.collidepoint(click_pos):
                        continue
                    if lab == "Save":
                        m._play(m._snd_confirm)
                        skin.commit()
                        return
                    if lab == "Cancel":
                        m._play(m._snd_back)
                        skin.restore(backup)
                        return
                    m._play(m._snd_confirm)
                    if lab == "Reset Part":
                        skin.reset_part(pid)
                    elif lab == "Reset All":
                        skin.reset_all()
                    elif lab == "Random":
                        skin.randomize()
                    shade_i = 0
                    dirty = True
                    hex_edit = False
                    sync_hsv()