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
from pathlib import Path
from typing import Optional
import pygame

from dungeonscraft.core.fonts          import legacy_font
from dungeonscraft.game.save_manager   import SaveManager
from dungeonscraft.ui.world_select      import WorldSelect
from dungeonscraft.ui.skin_editor       import SkinEditor
from dungeonscraft.core.settings_manager import SettingsManager, FPS_LIMITS, NOTIFY_OPTIONS
from dungeonscraft.ui import credits as _credits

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
        self._assets_dir = Path(sound_dir).parent      # <project>/assets (the skin editor reads the hero art)
        self._input_manager = input_manager

        pygame.font.init()
        self._rebuild_fonts()

        self._snd_move    = self._load_sfx(sound_dir / "cursor1.wav")
        self._snd_confirm = self._load_sfx(sound_dir / "cursor2.wav")
        self._snd_back    = self._load_sfx(sound_dir / "cursor3.wav")
        self._apply_sfx_volume()
        self._skin_editor = SkinEditor(self)    # Player Skin screen (colour editor)
        self._worlds = WorldSelect(self)      # the Minecraft-style world list + its dialogs

    def set_input_manager(self, input_manager):
        """
        Point this Menu at a different InputManager. Needed because
        GamePanel.apply_display_scale() builds a brand-new InputManager
        (see game_panel.py) whenever display scale changes -- without this,
        this Menu would keep talking to the old, discarded one, so a
        keyboard-layout change made afterward would silently apply to
        nothing and look like it needs a restart to take effect.
        """
        self._input_manager = input_manager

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

            # Rebuild state each frame so the Continue label is always fresh.  Continue resolves
            # to a real numbered slot (the most recently played one).
            continue_slot = self.saves.resolve_continue_slot()
            continue_info = (self.saves.slot_info(continue_slot)
                              if continue_slot is not None else None)
            if continue_info is not None and not continue_info.playable:
                continue_info = None                      # a damaged slot is dealt with in the world list
            has_autosave  = self.saves.autosave_info() is not None  # legacy fallback only
            has_slot_save = any(s.exists for s in self.saves.all_slots())
            has_save      = (continue_info is not None) or (has_autosave and not has_slot_save)

            if continue_info is not None:
                cont_lbl = f"Continue  [{continue_info.display_name}]"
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
            m     = max(6, self.sh // 40)

            # Five buttons spread over whatever height is left, so the menu fits at x1 (224 px) too.
            hint = self._r("click to select", self.font_small, C_DIM)
            show_hint = self.sh >= 300
            head_h = title.get_height() + 2 + sub.get_height() + m * 2    # title + tagline + breathing room
            bot  = self.sh - m - (hint.get_height() if show_hint else 0)
            n = 7
            gap = max(self.font_big.get_linesize() + 4,
                      min(self.font_big.get_linesize() + 22, (bot - (m + head_h)) // n))
            # Centre the WHOLE block (title + buttons) in the window instead of hugging the top.
            block_h = head_h + gap * n
            ty  = max(m, (bot + m - block_h) // 2)
            top = ty + head_h
            self._cx(title, ty)
            self._cx(sub,   ty + title.get_height() + 2)
            cx = self.sw // 2
            y0 = top + gap // 2

            r_new   = self._btn("New Game",  self.font_big, cx, y0)
            r_cont  = self._btn(cont_lbl,    self.font_big, cx, y0 + gap,   disabled=not has_save)
            r_world = self._btn("Worlds",    self.font_big, cx, y0 + gap*2, disabled=not has_slot_save)
            r_skin  = self._btn("Player Skin", self.font_big, cx, y0 + gap*3)
            r_sett  = self._btn("Settings",  self.font_big, cx, y0 + gap*4)
            r_cred  = self._btn("Credits",   self.font_big, cx, y0 + gap*5)
            r_quit  = self._btn("Quit",      self.font_big, cx, y0 + gap*6)

            if show_hint:
                self._cx(hint, self.sh - hint.get_height() - 4)

            self._cursor()
            pygame.display.flip()

            if clicked:
                if r_new.collidepoint(click_pos):
                    self._play(self._snd_confirm)
                    result = self._worlds.run(start_create=True)
                    if result: return result
                elif r_cont.collidepoint(click_pos) and has_save:
                    self._play(self._snd_confirm)
                    if continue_info is not None:
                        return {"action": "load_game", "slot": continue_slot}
                    return {"action": "load_autosave"}      # legacy shared autosave.json
                elif r_world.collidepoint(click_pos) and has_slot_save:
                    self._play(self._snd_confirm)
                    result = self._worlds.run()
                    if result: return result
                elif r_skin.collidepoint(click_pos):
                    self._play(self._snd_confirm)
                    self._skin_editor.run()
                elif r_sett.collidepoint(click_pos):
                    self._play(self._snd_confirm)
                    self._run_settings()
                elif r_cred.collidepoint(click_pos):
                    self._play(self._snd_confirm)
                    self._run_credits()
                elif r_quit.collidepoint(click_pos):
                    self._play(self._snd_confirm)
                    return {"action": "quit"}

    # ═════════════════════════════════════════════════════════════════════════
    # CREDITS  (data lives in ui/credits.py)
    # ═════════════════════════════════════════════════════════════════════════

    def _victory_banner(self, heading: str, lines, max_w: int) -> pygame.Surface:
        """The "Vearn has fallen" block of the victory credits: a framed crimson-and-gold plate with a
        glowing title, so it can't be mistaken for an ordinary credits line."""
        GOLD, GOLD_HI, GOLD_LO = (255, 214, 70), (255, 245, 170), (150, 105, 20)
        EMBER, PLATE, CREAM = (255, 96, 40), (34, 8, 14), (255, 232, 205)
        pad = max(8, self.sh // 36)

        def wrap(text, font, width):
            out, line = [], ""
            for w in text.split():
                t = (line + " " + w).strip()
                if line and font.size(t)[0] > width:
                    out.append(line); line = w
                else:
                    line = t
            return out + ([line] if line else [])

        inner_w = max(60, max_w - pad * 4)
        title_lines = wrap(heading.upper(), self.font_big, inner_w) or [""]
        # a title line = dark outline + ember glow + gold face
        def title_surf(text):
            face = self._r(text, self.font_big, GOLD)
            glow = self._r(text, self.font_big, EMBER)
            dark = self._r(text, self.font_big, (20, 4, 6))
            o = 3
            s = pygame.Surface((face.get_width() + o * 2, face.get_height() + o * 2), pygame.SRCALPHA)
            for dx in (-2, 0, 2):
                for dy in (-2, 0, 2):
                    if dx or dy:
                        s.blit(glow, (o + dx, o + dy))
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1), (1, 1)):
                s.blit(dark, (o + dx, o + dy))
            s.blit(face, (o, o))
            return s
        titles = [title_surf(t) for t in title_lines]
        subs = []
        for ln in lines:
            for t in wrap(ln, self.font_mid, inner_w):
                subs.append(self._r(t, self.font_mid, CREAM))
        banner_label = self._r("- VICTORY -", self.font_small, EMBER)

        gap = max(4, self.font_small.get_linesize() // 3)
        content_h = banner_label.get_height() + gap
        content_h += sum(t.get_height() for t in titles) + gap * 2
        content_h += sum(t.get_height() for t in subs) + gap * max(0, len(subs) - 1)
        w = min(max_w, max([t.get_width() for t in titles] + [t.get_width() for t in subs]
                           + [banner_label.get_width()]) + pad * 4)
        h = content_h + pad * 2
        surf = pygame.Surface((w, h), pygame.SRCALPHA)
        pygame.draw.rect(surf, (*PLATE, 235), surf.get_rect(), border_radius=8)
        # soft ember glow rising from the bottom edge
        glow = pygame.Surface((w, h), pygame.SRCALPHA)           # own layer: blit blends, draw.line would overwrite alpha
        for i in range(h // 2):
            a = int(70 * (1 - i / (h / 2)) ** 2)
            pygame.draw.line(glow, (200, 50, 20, a), (4, h - 3 - i), (w - 5, h - 3 - i))
        surf.blit(glow, (0, 0))
        pygame.draw.rect(surf, GOLD, surf.get_rect(), 3, border_radius=8)             # outer gold frame
        pygame.draw.rect(surf, GOLD_LO, surf.get_rect().inflate(-10, -10), 1, border_radius=5)
        for cx_, cy_ in ((6, 6), (w - 7, 6), (6, h - 7), (w - 7, h - 7)):             # corner diamonds
            pygame.draw.polygon(surf, GOLD_HI, [(cx_, cy_ - 5), (cx_ + 5, cy_), (cx_, cy_ + 5), (cx_ - 5, cy_)])
        y = pad
        surf.blit(banner_label, ((w - banner_label.get_width()) // 2, y)); y += banner_label.get_height() + gap
        for t in titles:
            surf.blit(t, ((w - t.get_width()) // 2, y)); y += t.get_height()
        y += gap
        pygame.draw.line(surf, GOLD, (pad * 2, y), (w - pad * 2, y), 2)                 # rule under the title
        y += gap
        for t in subs:
            surf.blit(t, ((w - t.get_width()) // 2, y)); y += t.get_height() + gap
        return surf

    def _credits_rows(self, max_w: int, victory: bool = False):
        """Flatten ui/credits.py into drawable (surface, extra_space_after) rows."""
        rows = []
        gap = self.font_small.get_linesize() // 2

        def wrap(text, font):
            words, line, out = text.split(), "", []
            for w in words:
                t = (line + " " + w).strip()
                if line and font.size(t)[0] > max_w:
                    out.append(line); line = w
                else:
                    line = t
            if line:
                out.append(line)
            return out or [""]

        if victory:
            for heading, lines in _credits.VICTORY:
                rows.append((self._victory_banner(heading, lines, max_w), 0))
                rows.append((None, gap * 3))
        for heading, lines in _credits.CREDITS:
            for t in wrap(heading, self.font_mid):
                rows.append((self._r(t, self.font_mid, C_ACCENT), 0))
            for ln in lines:
                for t in wrap(ln, self.font_small):
                    rows.append((self._r(t, self.font_small, C_SELECT), 0))
            rows.append((None, gap * 2))                     # blank gap between sections
        for t in wrap(_credits.THANKS, self.font_mid):
            rows.append((self._r(t, self.font_mid, C_TITLE), 0))
        return rows

    def _run_credits(self, overlay=False, victory=False):
        """Endless credits roll: the text rises from the bottom by itself, fading in and out
        at the edges, and the end flows straight back into the beginning with no stop and no
        jump. Hold Down / Space / the mouse button to speed up, Up to pause, mouse wheel to
        nudge (either way, it wraps). Esc or Back closes."""
        bg_snap = self.screen.copy() if overlay else None
        m = max(6, self.sh // 40)
        rows = self._credits_rows(max(80, int(self.sw * 0.9)), victory=victory)
        # y offset of every row inside the strip, and the strip's total height
        ys, y = [], 0
        for surf, extra in rows:
            ys.append(y)
            y += (surf.get_height() + 2 if surf is not None else 0) + extra
        strip_h = y                                  # one full pass of the credits
        # No empty stretch: the next pass follows the closing line with just the normal space
        # between two sections, so the text never runs out.
        loop_gap = self.font_small.get_linesize() * 2
        period = strip_h + loop_gap                  # distance after which the roll repeats

        base_speed = max(26.0, self.sh * 0.07)      # px per second
        pos = 0.0               # how far the strip has risen (0 = it starts just below the view)
        FADE = max(16, self.sh // 7)

        while True:
            dt = self.clock.tick(60) / 1000.0
            clicked, click_pos, nudge = False, None, 0.0
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    pygame.event.post(pygame.event.Event(pygame.QUIT)); return
                if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                    clicked, click_pos = True, event.pos
                if event.type == pygame.MOUSEWHEEL:
                    nudge += event.y * 30
                if event.type == pygame.KEYDOWN and event.key in (pygame.K_ESCAPE, pygame.K_BACKSPACE):
                    self._play(self._snd_back); return

            keys = pygame.key.get_pressed()
            fast = keys[pygame.K_DOWN] or keys[pygame.K_SPACE] or keys[pygame.K_s] \
                or pygame.mouse.get_pressed()[0]
            slow = keys[pygame.K_UP] or keys[pygame.K_w]
            mult = 4.0 if fast else (0.0 if slow else 1.0)

            if overlay and bg_snap:
                self.screen.blit(bg_snap, (0, 0))
                ov = pygame.Surface((self.sw, self.sh), pygame.SRCALPHA)
                ov.fill((0, 0, 0, 215))
                self.screen.blit(ov, (0, 0))
            else:
                self.screen.fill(C_BG)

            title = self._r(f"{_credits.GAME_TITLE} - Credits" if not victory else "Victory!", self.font_big, C_TITLE)
            self._cx(title, m)
            back_cy = self.sh - m - self.font_mid.get_linesize() // 2 - 8
            r_back = self._btn("Back", self.font_mid, self.sw // 2, back_cy)
            top = m + title.get_height() + m
            view = pygame.Rect(0, top, self.sw, max(20, r_back.top - m - top))

            pos = (pos + base_speed * mult * dt - nudge) % period     # endless: wraps around

            prev_clip = self.screen.get_clip()
            self.screen.set_clip(view)
            copies = int(view.height / period) + 2       # enough passes to cover the view
            for c in range(-copies, 2):                  # passes above the current one too
                for (surf, _), ry in zip(rows, ys):
                    if surf is None:
                        continue
                    sy = view.bottom - pos + ry + c * period
                    if sy > view.bottom or sy + surf.get_height() < view.top:
                        continue
                    mid = sy + surf.get_height() / 2         # fade near the top / bottom edge
                    edge = min(mid - view.top, view.bottom - mid)
                    a = int(255 * max(0.0, min(1.0, edge / FADE)))
                    img = surf
                    if a < 255:
                        img = surf.copy(); img.set_alpha(a)
                    self.screen.blit(img, (self.sw // 2 - surf.get_width() // 2, int(sy)))
            self.screen.set_clip(prev_clip)

            hint = self._r("hold Down: faster", self.font_small, C_DIM)
            if self.sh >= 260:
                self.screen.blit(hint, (self.sw - hint.get_width() - m, self.sh - hint.get_height() - 2))

            self._cursor()
            pygame.display.flip()

            if clicked and r_back.collidepoint(click_pos):
                self._play(self._snd_back)
                return

    def show_message(self, title: str, lines: list):
        """A modal OK box (used by the app for load failures)."""
        self._worlds._dlg_message(title, lines)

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
            row_h   = max(56, self.font_mid.get_linesize() + 18)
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

            # ── Aim Arrow ── (the arrow that circles the player and points at the mouse)
            aa_lbl = "Aim Arrow:  " + ("ON" if self.settings.show_aim_arrow else "OFF")
            r_aa   = self._btn(aa_lbl, self.font_mid, self.sw // 2, y + 14)
            y += row_h

            # ── Villager Icons ── (the profession badge floating above a villager's head)
            vi_lbl = "Villager Icons:  " + ("ON" if self.settings.show_villager_icons else "OFF")
            r_vi   = self._btn(vi_lbl, self.font_mid, self.sw // 2, y + 14)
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

            # ── Notifications ── (opens the on/off list for toasts and hints)
            r_notif = self._btn("Notifications  >", self.font_mid, self.sw // 2, y + 14)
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

            # Aim Arrow toggle
            elif r_aa.collidepoint(mp):
                self._play(self._snd_confirm)
                self.settings.show_aim_arrow = not self.settings.show_aim_arrow
                self.settings.save()

            # Villager Icons toggle
            elif r_vi.collidepoint(mp):
                self._play(self._snd_confirm)
                self.settings.show_villager_icons = not self.settings.show_villager_icons
                self.settings.save()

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

            # Notifications
            elif r_notif.collidepoint(mp):
                self._play(self._snd_confirm)
                self._run_notification_settings(overlay=overlay)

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
    # NOTIFICATIONS  (Settings > Notifications)
    # ═════════════════════════════════════════════════════════════════════════

    def ask_keyboard_layout(self):
        """Asked when a new world is created. Applies and saves the choice, so the keys fit
        without opening Settings. Returns False if the player backed out (Esc)."""
        while True:
            self.clock.tick(60)
            click_pos = None
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    return False
                if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                    self._play(self._snd_back)
                    return False
                if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                    click_pos = event.pos

            self.screen.fill(C_BG)
            cx, gap = self.sw // 2, self.font_mid.get_linesize() * 2
            current = self.settings.keyboard_layout
            self._cx(self._r("Choose your keyboard", self.font_big, C_TITLE), self.sh // 5)
            y = self.sh // 2 - gap
            r_qw = self._btn("QWERTY  (move WASD, drop Q)", self.font_mid, cx, y,
                             selected=current == "qwerty")
            r_az = self._btn("AZERTY  (move ZQSD, drop A)", self.font_mid, cx, y + gap,
                             selected=current == "azerty")
            self._cx(self._r("You can change this later in Settings", self.font_small, C_DIM),
                     y + gap * 2)
            self._cursor()
            pygame.display.flip()

            if click_pos is None:
                continue
            for layout, rect in (("qwerty", r_qw), ("azerty", r_az)):
                if rect.collidepoint(click_pos):
                    self._play(self._snd_confirm)
                    if self._input_manager:
                        self._input_manager.apply_layout(layout)
                    self.settings.keyboard_layout = layout
                    self.settings.save()
                    return True

    def _run_notification_settings(self, overlay=False):
        """On/Off list for the on-screen notifications. The first switch turns them ALL off;
        the others pick which kinds you still want (village, hints, recipes, status)."""
        bg_snap = self.screen.copy() if overlay else None
        while True:
            self.clock.tick(60)
            clicked, click_pos = False, None
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    self.settings.save(); return
                if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                    clicked, click_pos = True, event.pos
                if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                    self._play(self._snd_back)
                    self.settings.save(); return

            if bg_snap is not None:
                self.screen.blit(bg_snap, (0, 0))
                ov = pygame.Surface((self.sw, self.sh), pygame.SRCALPHA)
                ov.fill(C_OVERLAY)
                self.screen.blit(ov, (0, 0))
            else:
                self.screen.fill(C_BG)

            title = self._r("Notifications", self.font_big, C_TITLE)
            self._cx(title, 18)
            row_h = max(56, self.font_mid.get_linesize() + 18)
            y = 18 + title.get_height() + 30

            master_on = self.settings.notify_all
            r_all = self._btn("All Notifications:  " + ("ON" if master_on else "OFF"),
                              self.font_mid, self.sw // 2, y + 14)
            y += row_h + 8

            rects = []
            for key, label in NOTIFY_OPTIONS:
                on = bool(self.settings.raw().get(key, True))
                txt = f"{label}:  " + ("ON" if on else "OFF")
                # greyed out while the master switch is off (they have no effect then)
                rects.append((key, self._btn(txt, self.font_mid, self.sw // 2, y + 14,
                                             disabled=not master_on)))
                y += row_h
            y += 8
            r_back = self._btn("<< Back", self.font_mid, self.sw // 2, y + 14)

            self._cursor()
            pygame.display.flip()

            if not clicked or click_pos is None:
                continue
            if r_all.collidepoint(click_pos):
                self._play(self._snd_confirm)
                self.settings.notify_all = not self.settings.notify_all
                self.settings.save()
                continue
            hit = False
            for key, rect in rects:
                if rect.collidepoint(click_pos):
                    self._play(self._snd_confirm)
                    self.settings.toggle_notify(key)
                    self.settings.save()
                    hit = True
                    break
            if hit:
                continue
            if r_back.collidepoint(click_pos):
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
            ("cast_magic", "Cast Magic"),
            ("interact",   "Interact / Use Item (RMB)"),
            ("inventory",  "Open / Close Inventory"),
            ("use_potion", "Quick-Use Potion"),
            ("drop_item",  "Drop Held Item"),
            ("village_standing", "Village Standing"),
            ("dismount",   "Get Out of Minecart / Bed"),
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
            r_reset = self._btn("Reset to Default", self.font_mid, int(self.sw * 0.30), back_y + 14, warn=True)
            r_back  = self._btn("<< Back", self.font_mid, int(self.sw * 0.70), back_y + 14)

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
                if r_reset.collidepoint(click_pos):
                    if self._worlds._dlg_confirm(
                            "Reset Controls",
                            ["Reset all keybindings to their defaults?",
                             "This cannot be undone."],
                            "Reset", danger=True):
                        self._input_manager.reset_bindings()
                        self.settings.keybindings = self._input_manager.bindings
                        self.settings.save()
                        self._play(self._snd_confirm)
                    continue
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

            items = ["Resume", "Player Skin", "Settings", "Main Menu", "Quit"]
            note_txt = "Progress is saved automatically"

            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    return {"action": "quit"}
                if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                    clicked   = True
                    click_pos = event.pos
                if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                    self._play(self._snd_back)
                    return {"action": "resume"}

            # Panel geometry, sized from the content and clamped to the window so every button is
            # reachable at display scale x1 (224 px high) too.  Equal padding above the title and
            # below the note, so the panel looks centred on its content.
            pm   = max(6, self.sh // 40)
            ttl  = self.font_big.get_height()
            note_h = self.font_small.get_height()
            n_it = len(items)
            gap  = max(self.font_mid.get_linesize() + 6,
                       min(self.font_mid.get_linesize() + 20,
                           (self.sh - 2 * pm - ttl - note_h - 5 * pm) // n_it))
            widest = max(self.font_mid.size(t)[0] for t in items + [note_txt]) + 56
            pw = min(self.sw - 2 * pm, max(int(self.sw * 0.42), widest))
            ph = min(self.sh - 2 * pm, pm + ttl + pm + gap * n_it + pm + note_h + pm)
            px, py = self.sw//2 - pw//2, self.sh//2 - ph//2

            self.screen.blit(bg_snap, (0, 0))
            ov = pygame.Surface((self.sw, self.sh), pygame.SRCALPHA)
            ov.fill(C_OVERLAY)
            self.screen.blit(ov, (0, 0))

            pygame.draw.rect(self.screen, (18, 18, 30), (px, py, pw, ph), border_radius=10)
            pygame.draw.rect(self.screen, C_SLOT_LINE,  (px, py, pw, ph), 2, border_radius=10)

            title = self._r("PAUSED", self.font_big, C_TITLE)
            self._cx(title, py + pm)

            cx_p  = self.sw // 2
            by    = py + pm + title.get_height() + pm + gap // 2

            r_res  = self._btn(items[0], self.font_mid, cx_p, by)
            r_skin = self._btn(items[1], self.font_mid, cx_p, by + gap)
            r_set  = self._btn(items[2], self.font_mid, cx_p, by + gap*2)
            r_menu = self._btn(items[3], self.font_mid, cx_p, by + gap*3)
            r_quit = self._btn(items[4], self.font_mid, cx_p, by + gap*4, warn=True)

            note = self._r(note_txt, self.font_small, C_DIM)
            self._cx(note, py + ph - pm - note.get_height())

            self._cursor()
            pygame.display.flip()

            if clicked and click_pos:
                mp = click_pos
                if r_res.collidepoint(mp):
                    self._play(self._snd_confirm)
                    return {"action": "resume"}
                elif r_skin.collidepoint(mp):
                    self._play(self._snd_confirm)
                    self.screen.blit(bg_snap, (0, 0))
                    self._skin_editor.run(overlay=True)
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