"""
menu.py — DungeonsCraft
-----------------------
Full game menu system. Mouse-first: every screen is fully clickable.
Keyboard still works as fallback but mouse is the primary input.

Screens:
  - Main Menu
  - Slot Picker (New Game / Load)
  - Confirm New Game
  - Settings  (volume sliders, fullscreen, scale, layout, controls)
  - Controls / Rebind Keys
  - Pause Menu
"""
from __future__ import annotations
from typing import Optional
import pygame

from dungeonscraft.core.fonts          import legacy_font
from dungeonscraft.game.save_manager   import SaveManager, NUM_SLOTS
from dungeonscraft.core.settings_manager import SettingsManager, FPS_LIMITS

# ── colours ───────────────────────────────────────────────────────────────────
C_BG        = (10,  10,  20)
C_TITLE     = (255, 220, 80)
C_SELECT    = (255, 255, 255)
C_NORMAL    = (160, 160, 180)
C_DIM       = (80,  80,  100)
C_ACCENT    = (100, 200, 255)
C_WARN      = (255, 100, 80)
C_BAR_BG    = (50,  50,  70)
C_BAR_FILL  = (80,  180, 255)
C_SLOT_BG   = (25,  25,  40)
C_SLOT_LINE = (60,  60,  90)
C_OVERLAY   = (0,   0,   0,  180)
C_HOVER_BG  = (30,  30,  55)

VOLUME_STEP          = 0.05
SCALE_MIN, SCALE_MAX = 1, 4


# ── tiny hit-rect helper ──────────────────────────────────────────────────────
def _hit(rect: pygame.Rect) -> bool:
    return rect.collidepoint(pygame.mouse.get_pos())


class Menu:
    def __init__(self, screen, save_manager, settings, sound_dir,
                 clock, sound_manager=None, input_manager=None):
        self.screen   = screen
        self.saves    = save_manager
        self.settings = settings
        self.clock    = clock
        self.sw = screen.get_width()
        self.sh = screen.get_height()
        self._sound_manager = sound_manager
        self._input_manager = input_manager

        pygame.font.init()
        self._rebuild_fonts()

        self._snd_move    = self._load_sfx(sound_dir / "cursor1.wav")
        self._snd_confirm = self._load_sfx(sound_dir / "cursor2.wav")
        self._snd_back    = self._load_sfx(sound_dir / "cursor3.wav")
        self._apply_sfx_volume()

    # ── font / sound helpers ──────────────────────────────────────────────────

    def _rebuild_fonts(self):
        self.font_title = legacy_font(max(16, self.sh // 8))
        self.font_big   = legacy_font(max(14, self.sh // 14))
        self.font_mid   = legacy_font(max(12, self.sh // 18))
        self.font_small = legacy_font(max(10, self.sh // 24))

    def _load_sfx(self, path):
        try: return pygame.mixer.Sound(path)
        except: return None

    def _play(self, snd):
        if snd:
            try: snd.play()
            except: pass

    def _apply_sfx_volume(self):
        v = self.settings.sfx_volume
        for s in (self._snd_move, self._snd_confirm, self._snd_back):
            if s:
                try: s.set_volume(v)
                except: pass

    def _apply_music_volume(self):
        try: pygame.mixer.music.set_volume(self.settings.music_volume)
        except: pass

    def _apply_fullscreen(self):
        try:
            if self.settings.fullscreen:
                pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
            else:
                ts = 16 * self.settings.display_scale
                pygame.display.set_mode((ts * 20, ts * 14))
            self.screen = pygame.display.get_surface()
            self.sw = self.screen.get_width()
            self.sh = self.screen.get_height()
            self._rebuild_fonts()
        except Exception as e:
            print(f"[Menu] fullscreen failed: {e}")

    # ── draw helpers ──────────────────────────────────────────────────────────

    def _r(self, text, font, color):
        return font.render(text, True, color)

    def _cx(self, surf, y):
        """Blit surf horizontally centred at y."""
        self.screen.blit(surf, (self.sw // 2 - surf.get_width() // 2, y))
        return y + surf.get_height()

    def _bg(self, overlay=False):
        if overlay:
            ov = pygame.Surface((self.sw, self.sh), pygame.SRCALPHA)
            ov.fill(C_OVERLAY)
            self.screen.blit(ov, (0, 0))
        else:
            self.screen.fill(C_BG)

    def _cursor(self):
        if self._input_manager:
            self._input_manager.draw_cursor(self.screen)

    # ── button builder ────────────────────────────────────────────────────────

    def _btn(self, text, font, cx, cy, selected=False, warn=False, disabled=False):
        """
        Draw a centred button. Returns its pygame.Rect so callers can hit-test.
        Highlights if hovered with mouse OR if selected==True.
        """
        mx, my = pygame.mouse.get_pos()
        # measure
        tw, th = font.size(text)
        pad_x, pad_y = 24, 8
        w = tw + pad_x * 2
        h = th + pad_y * 2
        x = cx - w // 2
        y = cy - h // 2
        rect = pygame.Rect(x, y, w, h)

        hovered  = rect.collidepoint(mx, my)
        active   = selected or hovered

        if warn:
            col = C_WARN
        elif disabled:
            col = C_DIM
        elif active:
            col = C_SELECT
        else:
            col = C_NORMAL

        if active and not disabled:
            pygame.draw.rect(self.screen, C_HOVER_BG, rect, border_radius=6)
            pygame.draw.rect(self.screen, col, rect, 2, border_radius=6)

        surf = font.render(text, True, col)
        self.screen.blit(surf, (x + pad_x, y + pad_y))
        return rect

    def _btn_left(self, text, font, lx, cy, selected=False, warn=False, disabled=False):
        """Left-aligned button variant (for settings list)."""
        mx, my = pygame.mouse.get_pos()
        tw, th = font.size(text)
        pad_x, pad_y = 14, 6
        w = tw + pad_x * 2
        h = th + pad_y * 2
        x = lx
        y = cy - h // 2
        rect = pygame.Rect(x, y, w, h)

        hovered = rect.collidepoint(mx, my)
        active  = selected or hovered

        if warn:    col = C_WARN
        elif disabled: col = C_DIM
        elif active: col = C_SELECT
        else:        col = C_NORMAL

        if active and not disabled:
            pygame.draw.rect(self.screen, C_HOVER_BG, rect, border_radius=5)
            pygame.draw.rect(self.screen, col, rect, 1, border_radius=5)

        surf = font.render(text, True, col)
        self.screen.blit(surf, (x + pad_x, y + pad_y))
        return rect

    def _box_btn(self, text, font, cx, cy):
        """Small square button ("-" / "+") in the same always-visible boxed
        style as the volume sliders' ones (fill brightens on hover).
        Centred on (cx, cy); returns its Rect for hit-testing."""
        size = font.get_linesize() + 8
        rect = pygame.Rect(0, 0, size, size)
        rect.center = (cx, cy)
        pygame.draw.rect(self.screen, C_HOVER_BG if _hit(rect) else C_BAR_BG,
                         rect, border_radius=4)
        pygame.draw.rect(self.screen, C_NORMAL, rect, 1, border_radius=4)
        g = self._r(text, font, C_NORMAL)
        self.screen.blit(g, (rect.centerx - g.get_width() // 2,
                             rect.centery - g.get_height() // 2))
        return rect

    def _slider_height(self) -> int:
        """Pixel height of one _slider() (label line + button row)."""
        return self.font_small.get_height() + 4 + self.font_mid.get_linesize() + 8

    def _slider(self, label, value, lx, y, width, selected, row_h):
        """
        Draw a labelled horizontal slider. Returns (rect_minus, rect_bar, rect_plus).
        rect_bar can be clicked and dragged for direct value setting.

        Same look as the Display Scale row: the "-" / "+" are the shared boxed
        buttons (_box_btn), sized from the font, and the bar between them is
        centred on them with the same outline + hover style. The label sits on
        top-left and the percentage on top-right, so nothing overlaps the bar.
        """
        col = C_SELECT if selected else C_NORMAL
        ls  = self._r(label, self.font_small, col)
        self.screen.blit(ls, (lx, y))
        pct = self._r(f"{int(value * 100)}%", self.font_small, col)
        self.screen.blit(pct, (lx + width - pct.get_width(), y))

        btn_sz = self.font_mid.get_linesize() + 8          # exactly _box_btn's size
        gap    = max(8, self.font_mid.get_linesize() // 3)
        row_cy = y + ls.get_height() + 4 + btn_sz // 2

        rm = self._box_btn("-", self.font_mid, lx + btn_sz // 2, row_cy)
        rp = self._box_btn("+", self.font_mid, lx + width - btn_sz // 2, row_cy)

        bx    = lx + btn_sz + gap
        bw    = max(20, width - 2 * (btn_sz + gap))
        bar_h = max(14, btn_sz // 2)
        bar   = pygame.Rect(bx, row_cy - bar_h // 2, bw, bar_h)
        hover = _hit(bar.inflate(0, btn_sz - bar_h)) or selected
        pygame.draw.rect(self.screen, C_HOVER_BG if hover else C_BAR_BG, bar, border_radius=4)
        fill_w = int(bw * value)
        if fill_w > 0:
            pygame.draw.rect(self.screen, C_BAR_FILL,
                             (bx, bar.y, fill_w, bar_h), border_radius=4)
        pygame.draw.rect(self.screen, C_NORMAL, bar, 1, border_radius=4)
        # small handle at the fill end so it reads as draggable
        hx = min(bx + bw - 3, max(bx + 3, bx + fill_w))
        knob = pygame.Rect(0, 0, 6, bar_h + 6)
        knob.center = (hx, row_cy)
        pygame.draw.rect(self.screen, C_SELECT, knob, border_radius=3)

        # Whole button-height strip is grabbable, not just the thin bar.
        return rm, bar.inflate(0, btn_sz - bar_h), rp

    # ═════════════════════════════════════════════════════════════════════════
    # MAIN MENU
    # ═════════════════════════════════════════════════════════════════════════

    def run_main_menu(self) -> dict:
        if self._sound_manager:
            self._sound_manager.play_menu_music()   # Crystal Fantasy theme, loops

        while True:
            self.clock.tick(60)

            # Rebuild state each frame so Continue label is always fresh.
            # Continue now always resolves to a real numbered slot (the
            # most recently played one) instead of a separate shared file,
            # so it stays in sync with whatever Save Game last wrote.
            continue_slot = self.saves.resolve_continue_slot()
            continue_info = (self.saves.slot_info(continue_slot)
                              if continue_slot is not None else None)
            has_autosave  = self.saves.autosave_info() is not None  # legacy fallback only
            has_slot_save = any(s.exists for s in self.saves.all_slots())
            has_save      = (continue_info is not None) or has_autosave

            if continue_info is not None:
                dn = {0:"Overworld",1:"Dungeon",2:"Deep"}.get(continue_info.depth,"???")
                cont_lbl = (f"Continue  [Slot {continue_slot+1}  "
                            f"{dn}  {continue_info.playtime_str()}]")
            elif has_autosave:
                cont_lbl = "Continue"
            else:
                cont_lbl = "Continue"

            clicked   = False
            click_pos = None
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    return {"action": "quit"}
                if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                    clicked   = True
                    click_pos = event.pos

            # ── draw + hit test every frame ──
            self.screen.fill(C_BG)

            title = self._r("DungeonsCraft", self.font_title, C_TITLE)
            sub   = self._r("An infinite world awaits...", self.font_small, C_DIM)
            self._cx(title, self.sh // 8)
            self._cx(sub,   self.sh // 8 + title.get_height() + 6)

            cx     = self.sw // 2
            btn_y  = self.sh // 2 - 40
            gap    = self.font_big.get_linesize() + 22

            r_new  = self._btn("New Game",   self.font_big, cx, btn_y,        )
            r_cont = self._btn(cont_lbl,     self.font_big, cx, btn_y + gap,   disabled=not has_save)
            r_load = self._btn("Load Slot",  self.font_big, cx, btn_y + gap*2, disabled=not has_slot_save)
            r_sett = self._btn("Settings",   self.font_big, cx, btn_y + gap*3)
            r_quit = self._btn("Quit",       self.font_big, cx, btn_y + gap*4)

            hint = self._r("click to select", self.font_small, C_DIM)
            self._cx(hint, self.sh - hint.get_height() - 10)

            self._cursor()
            pygame.display.flip()

            if clicked:
                if r_new.collidepoint(click_pos):
                    self._play(self._snd_confirm)
                    result = self._run_slot_picker("new")
                    if result: return result
                elif r_cont.collidepoint(click_pos) and has_save:
                    self._play(self._snd_confirm)
                    if continue_info is not None:
                        # Normal case: resume the most recently played slot.
                        return {"action": "load_game", "slot": continue_slot}
                    else:
                        # Legacy fallback: an old shared autosave.json is
                        # still around (migration didn't run/failed) with
                        # no numbered slot to point at yet.
                        return {"action": "load_autosave"}
                elif r_load.collidepoint(click_pos) and has_slot_save:
                    self._play(self._snd_confirm)
                    result = self._run_slot_picker("load")
                    if result: return result
                elif r_sett.collidepoint(click_pos):
                    self._play(self._snd_confirm)
                    self._run_settings()
                elif r_quit.collidepoint(click_pos):
                    self._play(self._snd_confirm)
                    return {"action": "quit"}

    # ═════════════════════════════════════════════════════════════════════════
    # SLOT PICKER
    # ═════════════════════════════════════════════════════════════════════════

    def _run_slot_picker(self, mode: str) -> Optional[dict]:
        while True:
            self.clock.tick(60)
            slots = self.saves.all_slots()

            clicked   = False
            click_pos = None
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    return {"action": "quit"}
                if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                    clicked   = True
                    click_pos = event.pos
                if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                    self._play(self._snd_back)
                    return None

            self.screen.fill(C_BG)
            title_txt = "New Game — Choose Slot" if mode == "new" else "Load Game — Choose Slot"
            t = self._r(title_txt, self.font_big, C_TITLE)
            self._cx(t, 20)

            slot_h  = max(80, self.sh // 7)
            slot_w  = int(self.sw * 0.72)
            sx      = self.sw // 2 - slot_w // 2
            start_y = 20 + t.get_height() + 18
            slot_rects = []

            for i, info in enumerate(slots):
                sy   = start_y + i * (slot_h + 12)
                rect = pygame.Rect(sx, sy, slot_w, slot_h)
                slot_rects.append(rect)
                hovered = rect.collidepoint(pygame.mouse.get_pos())

                border = C_ACCENT if hovered else C_SLOT_LINE
                pygame.draw.rect(self.screen, C_HOVER_BG if hovered else C_SLOT_BG,
                                 rect, border_radius=8)
                pygame.draw.rect(self.screen, border, rect, 2, border_radius=8)

                if info.exists:
                    col  = C_SELECT if hovered else C_NORMAL
                    sub  = C_ACCENT if hovered else C_DIM
                    world_name = info.name if info.name else f"World {i+1}"
                    s1 = self._r(f"{world_name}  —  Slot {i+1}", self.font_mid, col)
                    s2 = self._r(info.label, self.font_small, sub)
                    s3 = self._r(f"Playtime: {info.playtime_str()}  |  Saved: {info.saved_at}",
                                 self.font_small, sub)
                    self.screen.blit(s1, (sx + 16, sy + 10))
                    self.screen.blit(s2, (sx + 16, sy + 10 + s1.get_height() + 2))
                    self.screen.blit(s3, (sx + 16, sy + 10 + s1.get_height() + s2.get_height() + 4))
                else:
                    ec  = C_NORMAL if hovered else C_DIM
                    em  = self._r(f"Slot {i+1}  —  Empty", self.font_mid, ec)
                    self.screen.blit(em, (sx + 16, sy + slot_h//2 - em.get_height()//2))

            back_y  = start_y + NUM_SLOTS * (slot_h + 12) + 8
            r_back  = self._btn("<< Back", self.font_mid, self.sw // 2, back_y + 16)

            self._cursor()
            pygame.display.flip()

            if clicked and click_pos:
                if r_back.collidepoint(click_pos):
                    self._play(self._snd_back)
                    return None
                for i, rect in enumerate(slot_rects):
                    if rect.collidepoint(click_pos):
                        self._play(self._snd_confirm)
                        if mode == "new":
                            confirmed, wname = self._run_confirm_new_game(i, slots[i])
                            if confirmed:
                                return {"action": "new_game", "slot": i,
                                        "seed": None, "world_name": wname}
                        else:
                            if slots[i].exists:
                                return {"action": "load_game", "slot": i}
                        break

    # ═════════════════════════════════════════════════════════════════════════
    # CONFIRM NEW GAME
    # ═════════════════════════════════════════════════════════════════════════

    def _run_confirm_new_game(self, slot_idx, slot_info) -> tuple:
        """Returns (confirmed: bool, world_name: str)."""
        slot_name  = f"Slot {slot_idx + 1}"
        has_warn   = slot_info.exists
        warning    = (f"WARNING: This will DELETE the save in {slot_name}!"
                      if has_warn else f"Start a new game in {slot_name}?")
        world_name = f"World {slot_idx + 1}"
        name_active = False

        while True:
            self.clock.tick(60)
            clicked   = False
            click_pos = None
            for event in pygame.event.get():
                if event.type == pygame.QUIT:  return False, ""
                if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                    clicked   = True
                    click_pos = event.pos
                if event.type == pygame.KEYDOWN:
                    if event.key == pygame.K_ESCAPE:
                        self._play(self._snd_back)
                        return False, ""
                    if name_active:
                        if event.key == pygame.K_BACKSPACE:
                            world_name = world_name[:-1]
                        elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                            name_active = False
                        elif event.unicode and len(world_name) < 24:
                            world_name += event.unicode

            self.screen.fill(C_BG)
            t = self._r("New Game", self.font_big, C_TITLE)
            self._cx(t, self.sh // 5)

            wc = C_WARN if has_warn else C_NORMAL
            ws = self._r(warning, self.font_mid, wc)
            self._cx(ws, self.sh // 5 + t.get_height() + 20)

            # World name input
            lbl     = self._r("World Name:", self.font_mid, C_NORMAL)
            field_w = int(self.sw * 0.4)
            field_h = self.font_mid.get_linesize() + 12
            fx = self.sw // 2 - field_w // 2
            fy = self.sh // 2 - 50
            field_rect = pygame.Rect(fx, fy, field_w, field_h)
            self.screen.blit(lbl, (fx, fy - lbl.get_height() - 4))
            bd = C_ACCENT if name_active else C_SLOT_LINE
            pygame.draw.rect(self.screen, (25, 25, 40), field_rect, border_radius=5)
            pygame.draw.rect(self.screen, bd, field_rect, 2, border_radius=5)
            ns = self._r(world_name + ("|" if name_active else ""), self.font_mid, C_SELECT)
            self.screen.blit(ns, (fx + 8, fy + 6))

            cx  = self.sw // 2
            cy  = self.sh // 2 + 20
            gap = self.font_big.get_linesize() + 20
            r_yes = self._btn("Yes, start new game", self.font_big, cx, cy, warn=has_warn)
            r_no  = self._btn("No, go back", self.font_big, cx, cy + gap)

            hint = self._r("Click name field to edit  |  ESC to cancel",
                           self.font_small, C_DIM)
            self._cx(hint, self.sh - hint.get_height() - 10)
            self._cursor()
            pygame.display.flip()

            if clicked and click_pos:
                name_active = field_rect.collidepoint(click_pos)
                if r_yes.collidepoint(click_pos):
                    self._play(self._snd_confirm)
                    return True, world_name.strip() or f"World {slot_idx+1}"
                if r_no.collidepoint(click_pos):
                    self._play(self._snd_back)
                    return False, ""

    # ═════════════════════════════════════════════════════════════════════════
    # SETTINGS
    # ═════════════════════════════════════════════════════════════════════════

    def _run_settings(self, overlay=False):
        bg_snap = self.screen.copy() if overlay else None
        slider_drag = None   # "music" | "sfx" | None

        while True:
            self.clock.tick(60)

            clicked   = False
            click_pos = None
            released  = False
            mx, my    = pygame.mouse.get_pos()

            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    self.settings.save(); return
                if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                    clicked   = True
                    click_pos = event.pos
                if event.type == pygame.MOUSEBUTTONUP and event.button == 1:
                    released = True
                    slider_drag = None
                if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                    self._play(self._snd_back)
                    self.settings.save(); return
                if event.type == pygame.MOUSEWHEEL:
                    # Handled inline below
                    pass

            # ── draw ──
            if overlay and bg_snap:
                self.screen.blit(bg_snap, (0, 0))
                ov = pygame.Surface((self.sw, self.sh), pygame.SRCALPHA)
                ov.fill(C_OVERLAY)
                self.screen.blit(ov, (0, 0))
            else:
                self.screen.fill(C_BG)

            title = self._r("Settings", self.font_big, C_TITLE)
            self._cx(title, 18)

            col_lx  = int(self.sw * 0.18)
            row_w   = int(self.sw * 0.64)
            row_h   = 64
            y       = 18 + title.get_height() + 20

            # ── Music Volume ──
            rm_m, bar_m, rp_m = self._slider(
                "Music Volume", self.settings.music_volume,
                col_lx, y, row_w, False, row_h)
            y += self._slider_height() + 16

            # ── SFX Volume ──
            rm_s, bar_s, rp_s = self._slider(
                "SFX Volume", self.settings.sfx_volume,
                col_lx, y, row_w, False, row_h)
            y += self._slider_height() + 20

            # ── Fullscreen ──
            fs_lbl = "Fullscreen:  " + ("ON" if self.settings.fullscreen else "OFF")
            r_fs   = self._btn(fs_lbl, self.font_mid, self.sw // 2, y + 14)
            y += row_h

            # ── Placement Highlight ──
            ph_lbl = "Placement Highlight:  " + ("ON" if self.settings.placement_highlight else "OFF")
            r_ph   = self._btn(ph_lbl, self.font_mid, self.sw // 2, y + 14)
            y += row_h

            # ── Display Scale ──   [-]   Display Scale:  3x   [+]
            # The two buttons sit just OUTSIDE the label's real edges. (They used
            # to be a fixed 80 px from the centre, which is narrower than the
            # text, so they landed on top of it.) The edges come from the WIDEST
            # label any scale can produce, so the buttons stay put while the digit
            # changes instead of shifting under the mouse.
            sc_lbl = f"Display Scale:  {self.settings.display_scale}x"
            sc_s   = self._r(sc_lbl, self.font_mid, C_NORMAL)
            sc_w   = max(self.font_mid.size(f"Display Scale:  {s}x")[0]
                         for s in range(SCALE_MIN, SCALE_MAX + 1))
            sc_btn = self.font_mid.get_linesize() + 8            # _box_btn's size
            sc_gap = max(10, self.font_mid.get_linesize() // 2)
            sc_off = sc_w // 2 + sc_gap + sc_btn // 2
            sc_cy  = y + 14
            r_sc_m = self._box_btn("-", self.font_mid, self.sw // 2 - sc_off, sc_cy)
            self._cx(sc_s, sc_cy - sc_s.get_height() // 2)
            r_sc_p = self._box_btn("+", self.font_mid, self.sw // 2 + sc_off, sc_cy)
            y += row_h

            # ── FPS Limit ── (click to cycle 30 / 60 / 120 / 144 / 240 / Unlimited)
            fl = self.settings.fps_limit
            fps_lbl = "FPS Limit:  " + ("Unlimited" if fl == 0 else str(fl))
            r_fps   = self._btn(fps_lbl, self.font_mid, self.sw // 2, y + 14)
            y += row_h

            # ── Keyboard Layout ──
            ly_lbl = f"Keyboard Layout:  {self.settings.keyboard_layout.upper()}"
            r_ly   = self._btn(ly_lbl, self.font_mid, self.sw // 2, y + 14)
            y += row_h

            # ── Controls ──
            r_ctrl = self._btn("Controls / Rebind Keys", self.font_mid, self.sw // 2, y + 14)
            y += row_h

            # ── Back ──
            r_back = self._btn("<< Back", self.font_mid, self.sw // 2, y + 14)

            self._cursor()
            pygame.display.flip()

            # ── click handling ──
            if not clicked or click_pos is None:
                # Slider drag while holding (no new click needed)
                if pygame.mouse.get_pressed()[0] and slider_drag:
                    if slider_drag == "music":
                        ratio = max(0.0, min(1.0, (mx - bar_m.x) / max(1, bar_m.width)))
                        self.settings.music_volume = round(ratio, 2)
                        self._apply_music_volume()
                        if self._sound_manager:
                            self._sound_manager.set_music_volume(self.settings.music_volume)
                    elif slider_drag == "sfx":
                        ratio = max(0.0, min(1.0, (mx - bar_s.x) / max(1, bar_s.width)))
                        self.settings.sfx_volume = round(ratio, 2)
                        self._apply_sfx_volume()
                        if self._sound_manager:
                            self._sound_manager.set_sfx_volume(self.settings.sfx_volume)
                continue

            mp = click_pos   # exact position from MOUSEBUTTONDOWN event

            # Volume - / + buttons — checked FIRST before slider bars
            if rm_m.collidepoint(mp):
                self.settings.music_volume = round(max(0.0, self.settings.music_volume - VOLUME_STEP), 2)
                self._apply_music_volume()
                if self._sound_manager: self._sound_manager.set_music_volume(self.settings.music_volume)
            elif rp_m.collidepoint(mp):
                self.settings.music_volume = round(min(1.0, self.settings.music_volume + VOLUME_STEP), 2)
                self._apply_music_volume()
                if self._sound_manager: self._sound_manager.set_music_volume(self.settings.music_volume)
            elif rm_s.collidepoint(mp):
                self.settings.sfx_volume = round(max(0.0, self.settings.sfx_volume - VOLUME_STEP), 2)
                self._apply_sfx_volume()
                if self._sound_manager: self._sound_manager.set_sfx_volume(self.settings.sfx_volume)
            elif rp_s.collidepoint(mp):
                self.settings.sfx_volume = round(min(1.0, self.settings.sfx_volume + VOLUME_STEP), 2)
                self._apply_sfx_volume()
                if self._sound_manager: self._sound_manager.set_sfx_volume(self.settings.sfx_volume)
            # Slider bar drag start — only if click is on the bar, not a button
            elif bar_m.collidepoint(mp):
                slider_drag = "music"
            elif bar_s.collidepoint(mp):
                slider_drag = "sfx"

            # Fullscreen toggle
            elif r_fs.collidepoint(mp):
                self._play(self._snd_confirm)
                self.settings.fullscreen = not self.settings.fullscreen
                self._apply_fullscreen()
                if overlay: bg_snap = None  # can't reuse old snap at new res

            # Placement Highlight toggle
            elif r_ph.collidepoint(mp):
                self._play(self._snd_confirm)
                self.settings.placement_highlight = not self.settings.placement_highlight

            # Display scale
            elif r_sc_m.collidepoint(mp):
                self.settings.display_scale = (
                    self.settings.display_scale - 1 - SCALE_MIN
                ) % (SCALE_MAX - SCALE_MIN + 1) + SCALE_MIN
            elif r_sc_p.collidepoint(mp):
                self.settings.display_scale = (
                    self.settings.display_scale + 1 - SCALE_MIN
                ) % (SCALE_MAX - SCALE_MIN + 1) + SCALE_MIN

            # FPS limit: next value in the cycle (takes effect immediately, in game too)
            elif r_fps.collidepoint(mp):
                self._play(self._snd_confirm)
                opts = FPS_LIMITS
                cur = self.settings.fps_limit
                self.settings.fps_limit = opts[(opts.index(cur) + 1) % len(opts)] if cur in opts else 60
                self.settings.save()

            # Keyboard layout
            elif r_ly.collidepoint(mp):
                self._play(self._snd_confirm)
                cur = self.settings.keyboard_layout
                nxt = "azerty" if cur == "qwerty" else "qwerty"
                if self._input_manager:
                    self._input_manager.apply_layout(nxt)
                self.settings.keyboard_layout = nxt
                self.settings.save()

            # Controls
            elif r_ctrl.collidepoint(mp):
                self._play(self._snd_confirm)
                self._run_controls()

            # Back
            elif r_back.collidepoint(mp):
                self._play(self._snd_back)
                self.settings.save()
                return

    # ═════════════════════════════════════════════════════════════════════════
    # CONTROLS / REBIND
    # ═════════════════════════════════════════════════════════════════════════

    def _run_controls(self):
        if not self._input_manager:
            return

        ACTIONS = [
            ("move_up",    "Move Up"),
            ("move_down",  "Move Down"),
            ("move_left",  "Move Left"),
            ("move_right", "Move Right"),
            ("run",        "Run (hold)"),
            ("attack",     "Attack (LMB)"),
            ("interact",   "Interact / Use Item (RMB)"),
            ("inventory",  "Open / Close Inventory"),
            ("use_potion", "Quick-Use Potion"),
            ("drop_item",  "Drop Held Item"),
            ("village_standing", "Village Standing"),
            ("pause",      "Pause"),
        ]
        waiting_for = None   # action_id being rebound, or None

        while True:
            self.clock.tick(60)
            clicked    = False
            click_pos  = None

            for event in pygame.event.get():
                if event.type == pygame.QUIT: return

                if event.type == pygame.MOUSEBUTTONDOWN:
                    if waiting_for:
                        # Any mouse button press = new binding
                        binding = f"mouse_{event.button}"
                        self._input_manager.rebind(waiting_for, binding)
                        self._input_manager._save_bindings()
                        self.settings.keybindings = self._input_manager.bindings
                        self.settings.save()
                        waiting_for = None
                    elif event.button == 1:
                        clicked   = True
                        click_pos = event.pos

                if event.type == pygame.KEYDOWN:
                    if waiting_for:
                        if event.key == pygame.K_ESCAPE:
                            waiting_for = None   # cancel rebind
                        else:
                            self._input_manager.rebind(waiting_for, event.key)
                            self._input_manager._save_bindings()
                            self.settings.keybindings = self._input_manager.bindings
                            self.settings.save()
                            waiting_for = None
                    elif event.key == pygame.K_ESCAPE:
                        self._play(self._snd_back)
                        return

            self.screen.fill(C_BG)
            title = self._r("Controls", self.font_big, C_TITLE)
            self._cx(title, 16)

            note = self._r("Click a binding to change it — then press any key or mouse button   |   ESC to cancel",
                           self.font_small, C_DIM)
            self._cx(note, 16 + title.get_height() + 4)

            row_h   = max(30, self.sh // 20)
            start_y = 16 + title.get_height() + note.get_height() + 16
            lx      = int(self.sw * 0.22)
            kx      = int(self.sw * 0.62)

            action_rects = []
            for i, (action_id, label) in enumerate(ACTIONS):
                y       = start_y + i * row_h
                is_wait = (waiting_for == action_id)

                ls = self._r(label, self.font_small, C_NORMAL)
                self.screen.blit(ls, (lx, y + row_h//2 - ls.get_height()//2))

                key_txt = "Press key..." if is_wait else self._input_manager.get_key_name(action_id)
                key_c   = C_WARN if is_wait else C_ACCENT
                kr = self._btn_left(key_txt, self.font_small, kx,
                                    y + row_h//2, warn=is_wait)
                action_rects.append((action_id, kr))

            back_y  = start_y + len(ACTIONS) * row_h + 10
            r_back  = self._btn("<< Back", self.font_mid, self.sw // 2, back_y + 14)

            lay_note = self._r(
                f"Keyboard Layout: {self.settings.keyboard_layout.upper()}  — change in Settings > Keyboard Layout",
                self.font_small, C_DIM)
            self._cx(lay_note, self.sh - lay_note.get_height() - 6)

            self._cursor()
            pygame.display.flip()

            if clicked and click_pos and not waiting_for:
                if r_back.collidepoint(click_pos):
                    self._play(self._snd_back)
                    return
                for action_id, kr in action_rects:
                    if kr.collidepoint(click_pos):
                        self._play(self._snd_confirm)
                        waiting_for = action_id
                        break

    # ═════════════════════════════════════════════════════════════════════════
    # PAUSE MENU
    # ═════════════════════════════════════════════════════════════════════════

    def run_pause_menu(self) -> dict:
        bg_snap = self.screen.copy()

        while True:
            self.clock.tick(60)
            clicked   = False
            click_pos = None

            active_slot = self.saves.active_slot()
            save_lbl = (f"Save Game  (Slot {active_slot + 1})"
                        if active_slot is not None else "Save Game")
            items = ["Resume", save_lbl, "Settings", "Main Menu", "Quit"]

            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    return {"action": "quit"}
                if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                    clicked   = True
                    click_pos = event.pos
                if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                    self._play(self._snd_back)
                    return {"action": "resume"}

            # Panel geometry — one row taller now that Save Game is in the list
            pw, ph = int(self.sw * 0.42), int(self.sh * 0.68)
            px, py = self.sw//2 - pw//2, self.sh//2 - ph//2

            self.screen.blit(bg_snap, (0, 0))
            ov = pygame.Surface((self.sw, self.sh), pygame.SRCALPHA)
            ov.fill(C_OVERLAY)
            self.screen.blit(ov, (0, 0))

            pygame.draw.rect(self.screen, (18, 18, 30), (px, py, pw, ph), border_radius=10)
            pygame.draw.rect(self.screen, C_SLOT_LINE,  (px, py, pw, ph), 2, border_radius=10)

            title = self._r("PAUSED", self.font_big, C_TITLE)
            self._cx(title, py + 18)

            cx_p  = self.sw // 2
            gap   = self.font_mid.get_linesize() + 20
            by    = py + 18 + title.get_height() + 28

            r_res  = self._btn(items[0], self.font_mid, cx_p, by)
            r_save = self._btn(items[1], self.font_mid, cx_p, by + gap,
                                disabled=(active_slot is None))
            r_set  = self._btn(items[2], self.font_mid, cx_p, by + gap*2)
            r_menu = self._btn(items[3], self.font_mid, cx_p, by + gap*3)
            r_quit = self._btn(items[4], self.font_mid, cx_p, by + gap*4, warn=True)

            self._cursor()
            pygame.display.flip()

            if clicked and click_pos:
                mp = click_pos
                if r_res.collidepoint(mp):
                    self._play(self._snd_confirm)
                    return {"action": "resume"}
                elif r_save.collidepoint(mp) and active_slot is not None:
                    self._play(self._snd_confirm)
                    return {"action": "save"}
                elif r_set.collidepoint(mp):
                    self._play(self._snd_confirm)
                    self.screen.blit(bg_snap, (0, 0))
                    self._run_settings(overlay=True)
                elif r_menu.collidepoint(mp):
                    self._play(self._snd_confirm)
                    return {"action": "main_menu"}
                elif r_quit.collidepoint(mp):
                    self._play(self._snd_confirm)
                    return {"action": "quit"}

    # ═════════════════════════════════════════════════════════════════════════
    # LEGACY (run_save_picker — no longer used but kept for compat)
    # ═════════════════════════════════════════════════════════════════════════

    def run_save_picker(self) -> Optional[int]:
        return None