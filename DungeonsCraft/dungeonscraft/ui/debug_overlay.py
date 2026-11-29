"""
debug_overlay.py — DungeonsCraft
----------------------------------
Minecraft-style F3 debug screen.

Press F3 to toggle.  Shows:

LEFT PANEL — system & world info
  • FPS (colour-coded: green=60+, yellow=40+, red=<40)
  • Frame time (ms)
  • World position (wx, wy)  and  chunk (cx, cy)
  • Depth / zone name
  • Seed
  • Day count and time-of-day (Minecraft-style Day N + clock/phase)
  • Entities in scene + breakdown by type
  • Player HP / max_hp, hunger, energy  and  speed
  • Player state (attacking, invuln, knockback …)
  • Village reputation (standing, price effect, earned-by-source, nearby trader)
  • Autosave timer countdown
  • Pygame version / display info

RIGHT PANEL — controls reminder
  Shows every debug toggle key and what it does.

IN-WORLD OVERLAYS (each toggled individually or all at once via F3):
  F3        — toggle everything
  F3+H      — player hitbox
  F3+M      — monster hitboxes + HP bars + state
  F3+A      — player attack hitbox (when attacking)
  F3+T      — tile grid
  F3+C      — chunk borders
  F3+P      — pathfinding paths of nearby monsters
  F3+E      — entity list panel (names + distance)
  F3+V      — velocity / knockback vectors
  F3+B      — full bright (disables the night/dungeon darkness overlay)
"""
from __future__ import annotations
import math
import time
import pygame
from dungeonscraft.core.profiler import PHASES as _PROF_PHASES
from typing import TYPE_CHECKING

from dungeonscraft.core.fonts import pixel_font
from dungeonscraft.core import combat

if TYPE_CHECKING:
    from dungeonscraft.game.game_panel import GamePanel

# ── colour palette ────────────────────────────────────────────────────────────
_BG        = (0,   0,   0,  160)   # panel background (semi-transparent)
_WHITE     = (255, 255, 255)
_YELLOW    = (255, 220,  60)
_GREEN     = ( 80, 220,  80)
_RED       = (255,  80,  80)
_ORANGE    = (255, 160,  40)
_CYAN      = ( 60, 220, 220)
_MAGENTA   = (220,  60, 220)
_GREY      = (140, 140, 140)
_DKGREY    = ( 60,  60,  60)
_LIME      = (160, 255,  80)
_PINK      = (255, 140, 180)
_SKY       = (100, 180, 255)

# Zone colours
_ZONE_COL  = {0: _GREEN, 1: _ORANGE, 2: _RED}
_ZONE_NAME = {0: "Overworld", 1: "Dungeon", 2: "Deep"}

# Hit-box colours
_COL_PLAYER_BOX  = ( 80, 255,  80, 180)
_COL_PLAYER_ATK  = (255,  80,  80, 200)
_COL_MONSTER_BOX = (255, 160,  40, 180)
_COL_MONSTER_WINDUP = (255, 220,  60, 120)   # a monster's swing area before its strike frame
_COL_TILE_GRID   = ( 60,  60, 120,  90)
_COL_CHUNK_LINE  = (  0, 200, 255, 120)
_COL_PATH        = (220, 220,  60, 200)
_COL_VEL         = (255,  60, 255, 220)


def _fps_colour(fps: float):
    if fps >= 55: return _GREEN
    if fps >= 40: return _YELLOW
    if fps >= 25: return _ORANGE
    return _RED


def _dist(a_rect: pygame.Rect, b_rect: pygame.Rect) -> float:
    dx = a_rect.centerx - b_rect.centerx
    dy = a_rect.centery - b_rect.centery
    return math.sqrt(dx*dx + dy*dy)


class DebugOverlay:
    """
    Attach to GamePanel and call draw() inside _draw_frame() (before cursor).
    Toggle with F3.
    """

    def __init__(self, tile_size: int):
        self.tile_size   = tile_size
        self.active      = False   # master F3 toggle

        # Sub-toggles — all default ON when F3 is active
        self.show_player_box  = True   # F3+H
        self.show_monster_box = True   # F3+M
        self.show_attack_box  = True   # F3+A
        self.show_tile_grid   = False  # F3+T  (expensive, off by default)
        self.show_chunk_lines = True   # F3+C
        self.show_paths       = True   # F3+P
        self.show_entity_list = True   # F3+E
        self.show_vectors     = True   # F3+V
        self.full_bright      = False  # F3+B  (render-only; ignores night/dungeon darkness)

        # Combo key state: track if F3 is held
        self._f3_held = False

        pygame.font.init()
        sz = max(12, tile_size // 4)
        self._font = pixel_font(sz)
        self._lh   = self._font.get_linesize() + 1

        # Small caches that keep F3 cheap (it used to cost as much as the whole game).
        self._strips = {}          # (w, h) -> translucent chunk-border strip
        self._texts = {}           # (text, colour) -> rendered label
        self._left_cache = None    # (panel surface, built_at, (sw, sh))

    # ── cheap-overlay helpers ─────────────────────────────────────────

    def _strip(self, w, h):
        """A w×h translucent chunk-border colour strip, created once per size."""
        key = (w, h)
        s = self._strips.get(key)
        if s is None:
            if len(self._strips) > 8:
                self._strips.clear()
            s = pygame.Surface((w, h), pygame.SRCALPHA)
            s.fill(_COL_CHUNK_LINE)
            self._strips[key] = s
        return s

    def _text(self, text, col):
        """font.render() with a small cache, for labels that repeat from frame to frame."""
        key = (text, col)
        s = self._texts.get(key)
        if s is None:
            if len(self._texts) > 300:
                self._texts.clear()
            s = self._font.render(text, True, col)
            self._texts[key] = s
        return s

    # ── public API ────────────────────────────────────────────────────

    def handle_event(self, event: pygame.event.Event):
        """Feed every pygame event. Returns True if event was consumed."""
        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_F3:
                # Only check for actual gameplay modifiers (Shift/Ctrl/Alt),
                # NOT Num Lock or Caps Lock — those are always on for many users.
                gameplay_mods = pygame.key.get_mods() & (
                    pygame.KMOD_SHIFT | pygame.KMOD_CTRL | pygame.KMOD_ALT
                )
                if gameplay_mods == 0:
                    self.active = not self.active
                self._f3_held = True
                return True
            if self._f3_held:
                k = event.key
                if k == pygame.K_h: self.show_player_box  = not self.show_player_box;  return True
                if k == pygame.K_m: self.show_monster_box = not self.show_monster_box; return True
                if k == pygame.K_a: self.show_attack_box  = not self.show_attack_box;  return True
                if k == pygame.K_t: self.show_tile_grid   = not self.show_tile_grid;   return True
                if k == pygame.K_c: self.show_chunk_lines = not self.show_chunk_lines; return True
                if k == pygame.K_p: self.show_paths       = not self.show_paths;       return True
                if k == pygame.K_e: self.show_entity_list = not self.show_entity_list; return True
                if k == pygame.K_v: self.show_vectors     = not self.show_vectors;     return True
                if k == pygame.K_b: self.full_bright      = not self.full_bright;      return True

        if event.type == pygame.KEYUP:
            if event.key == pygame.K_F3:
                self._f3_held = False
        return False

    def draw(self, screen: pygame.Surface, gp: "GamePanel"):
        if not self.active:
            return

        cam  = gp.camera.offset
        sw   = screen.get_width()
        sh   = screen.get_height()
        ts   = self.tile_size

        # ── world overlays ────────────────────────────────────────────
        self._draw_world_overlays(screen, gp, cam, sw, sh, ts)

        # ── HUD panels ───────────────────────────────────────────────
        self._draw_left_panel(screen, gp, sw, sh)
        self._draw_right_panel(screen, sw, sh)

    # ── world-space overlays ──────────────────────────────────────────

    def _draw_world_overlays(self, screen, gp, cam, sw, sh, ts):
        ox, oy = int(cam.x), int(cam.y)

        # Tile grid
        if self.show_tile_grid and gp.world:
            surf = pygame.Surface((sw, sh), pygame.SRCALPHA)
            x0 = -(ox % ts)
            y0 = -(oy % ts)
            for gx in range(x0, sw + ts, ts):
                pygame.draw.line(surf, _COL_TILE_GRID, (gx, 0), (gx, sh))
            for gy in range(y0, sh + ts, ts):
                pygame.draw.line(surf, _COL_TILE_GRID, (0, gy), (sw, gy))
            screen.blit(surf, (0, 0))

        # Chunk borders — computed from viewport tile positions (IW-based),
        # not from CHUNK_W*ts camera offset (which would drift due to border stripping).
        if self.show_chunk_lines:
            from dungeonscraft.world.world_state import CHUNK_W, CHUNK_H
            IW  = CHUNK_W - 2   # interior tile width (38)
            IH  = CHUNK_H - 2   # interior tile height (28)
            r   = getattr(gp, "_viewport_r",  1)
            cx_ = getattr(gp, "_cx", 0)
            cy_ = getattr(gp, "_cy", 0)

            # Each border is one thin translucent strip. This used to draw the lines onto a
            # full-screen per-pixel-alpha surface, i.e. allocate ~8 MB and alpha-blend 2 million
            # pixels every frame at 1080p, just to show a few 2 px lines.
            v_strip = self._strip(2, sh)
            h_strip = self._strip(sw, 2)

            # Draw one vertical line per chunk column in the 3×3 viewport
            for dcx in range(-r, r + 2):   # +2 so we draw the right edge too
                # Left edge of this chunk column in viewport tile space
                vp_tile_x = 1 + (dcx + r) * IW
                screen_x  = vp_tile_x * ts - ox
                if -2 <= screen_x <= sw + 2:
                    screen.blit(v_strip, (screen_x - 1, 0))

            for dcy in range(-r, r + 2):
                vp_tile_y = 1 + (dcy + r) * IH
                screen_y  = vp_tile_y * ts - oy
                if -2 <= screen_y <= sh + 2:
                    screen.blit(h_strip, (0, screen_y - 1))

            # Label each chunk cell
            for dcx in range(-r, r + 1):
                for dcy in range(-r, r + 1):
                    vp_tile_x = 1 + (dcx + r) * IW
                    vp_tile_y = 1 + (dcy + r) * IH
                    lx = vp_tile_x * ts - ox + 4
                    ly = vp_tile_y * ts - oy + 4
                    if -200 < lx < sw and -20 < ly < sh:
                        lbl = self._text(f"({cx_+dcx},{cy_+dcy})", _COL_CHUNK_LINE[:3])
                        screen.blit(lbl, (lx, ly))

        if gp.player is None:
            return

        # Player hitbox
        if self.show_player_box:
            pr = gp.player.rect.move(-ox, -oy)
            self._draw_rect_alpha(screen, _COL_PLAYER_BOX, pr, 2)
            # Centre dot
            pygame.draw.circle(screen, _GREEN, pr.center, 3)

        # Player attack hitbox
        if self.show_attack_box and gp.player.attack_hitbox_active():
            org, ang, reach, arc = gp.player.attack_sector()
            pts = [(x - ox, y - oy) for x, y in combat.sector_polygon(org, ang, reach, arc)]
            self._draw_poly_alpha(screen, _COL_PLAYER_ATK, pts, 2)
            lbl = self._text("ATK", _RED)
            screen.blit(lbl, (pts[0][0] + 4, pts[0][1] - self._lh))

        # Monster (and sheep) boxes, HP bars, state, paths, vectors —
        # combined into one loop since every field read below is either
        # generic (rect, hp, max_hp) or already defensively guarded with
        # getattr/hasattr for fields Sheep doesn't have (is_aggroed,
        # _path), so this never crashes on a Sheep instance — it just
        # shows less state for it than for a chasing monster, correctly.
        for m in gp.monsters + gp.sheep:
            mr_world = m.rect
            mr       = mr_world.move(-ox, -oy)

            if self.show_monster_box:
                self._draw_rect_alpha(screen, _COL_MONSTER_BOX, mr, 2)
                # HP bar above box
                bar_w = mr.width
                bar_h = 5
                bx, by = mr.x, mr.y - bar_h - 3
                pygame.draw.rect(screen, _RED,   (bx, by, bar_w, bar_h))
                hp_frac = max(0, m.hp / max(1, m.max_hp))
                pygame.draw.rect(screen, _GREEN, (bx, by, int(bar_w * hp_frac), bar_h))
                pygame.draw.rect(screen, _WHITE, (bx, by, bar_w, bar_h), 1)

                # Monster type name
                mname = type(m).__name__
                nl = self._text(mname, _ORANGE)
                screen.blit(nl, (mr.x, mr.y - bar_h - self._lh - 2))

                # State label
                state_parts = []
                if getattr(m, "_knock_t", 0) > 0:    state_parts.append("KNOCK")
                if getattr(m, "is_aggroed", False):  state_parts.append("CHASE")
                if getattr(m, "attacking", False):   state_parts.append("SWING")
                if hasattr(m, "provoked"):           state_parts.append("ANGRY" if m.provoked else "CALM")
                if state_parts:
                    sl = self._font.render(" ".join(state_parts), True, _CYAN)
                    screen.blit(sl, (mr.x, mr.bottom + 2))

            # Melee swing area (undead / angry elf): dim while winding up,
            # bright (same colour as the player's) on the frame that can hurt.
            if self.show_attack_box and getattr(m, "attacking", False) and hasattr(m, "attack_sector"):
                live = m._attack_frame_index() == m.ATTACK_ACTIVE_FRAME
                org, ang, reach, arc = m.attack_sector()
                pts = [(x - ox, y - oy) for x, y in combat.sector_polygon(org, ang, reach, arc)]
                self._draw_poly_alpha(screen, _COL_PLAYER_ATK if live else _COL_MONSTER_WINDUP, pts, 2)

            # Knockback / velocity vector
            if self.show_vectors and getattr(m, "_knock_vel", None):
                kv = m._knock_vel
                if kv.length_squared() > 1:
                    cx_, cy_ = mr.center
                    scale = 0.12
                    ex = int(cx_ + kv.x * scale)
                    ey = int(cy_ + kv.y * scale)
                    pygame.draw.line(screen, _COL_VEL, (cx_, cy_), (ex, ey), 2)
                    pygame.draw.circle(screen, _COL_VEL, (ex, ey), 4)

            # A* path
            if self.show_paths and hasattr(m, "_path") and m._path:
                pts = [(int(tx * ts + ts//2 - ox), int(ty * ts + ts//2 - oy))
                       for tx, ty in m._path]
                if len(pts) >= 2:
                    pygame.draw.lines(screen, _COL_PATH[:3], False, pts, 2)
                for pt in pts:
                    pygame.draw.circle(screen, _COL_PATH[:3], pt, 3)

    # ── left HUD panel ────────────────────────────────────────────────

    def _draw_left_panel(self, screen, gp, sw, sh):
        # The panel is ~60 lines of freshly rendered text. Rebuilding it 5 times a second
        # (0.2 s is still fresh enough to read) instead of every frame removes most of F3's cost.
        now = time.monotonic()
        cached = self._left_cache
        if cached is not None and now - cached[1] < 0.2 and cached[2] == (sw, sh):
            screen.blit(cached[0], (2, 2))
            return

        lines = []   # list of (text, colour)

        def add(text, col=_WHITE):      lines.append((text, col))
        def sep():                      lines.append(("", _DKGREY))
        def head(text):                 lines.append(("── " + text + " ──", _YELLOW))

        # FPS
        fps = gp.clock.get_fps()
        ft  = gp.clock.get_time()
        add(f"FPS  {fps:5.1f}  ({ft}ms)", _fps_colour(fps))
        add(f"pygame {pygame.version.ver}   display {sw}×{sh}", _GREY)
        sep()

        # Frame-time breakdown (see core/profiler.py). Also copied to saves/frame_profile.txt.
        prof = getattr(gp, "profiler", None)
        avg = prof.averages() if prof is not None else {}
        if avg:
            head("FRAME  ms (avg of last 120)")
            game = sum(avg[k] for k in _PROF_PHASES) - avg["debug"]
            biggest = max((k for k in _PROF_PHASES if k != "debug"), key=lambda k: avg[k])
            for k in _PROF_PHASES:
                if k == "debug":
                    add(f"{k:<10}{avg[k]:6.2f}  (this overlay)", _GREY)
                else:
                    add(f"{k:<10}{avg[k]:6.2f}", _YELLOW if k == biggest else _WHITE)
            if game > 0:
                add(f"game      {game:6.2f}  (~{1000.0 / game:.0f} FPS max)", _fps_colour(1000.0 / game))
            add(f"idle      {avg['idle']:6.2f}  (waiting for fps cap)", _GREY)
            w_ms, w_phase = prof.worst()
            add(f"worst frame {w_ms:5.1f} ms ({w_phase})", _ORANGE if w_ms > 25 else _GREY)
            info = getattr(gp, "_prof_info", None)
            try:
                prof.dump_every(gp.project_dir / "saves" / "frame_profile.txt",
                                extra=f"display {sw}x{sh}  fps_limit {gp.settings.fps_limit}  "
                                      f"display_scale {gp.display_scale}  pygame {pygame.version.ver}"
                                      + (f"  night_alpha {info[0]:.0f}  lights {info[1]}" if info else ""))
            except Exception:
                pass
            sep()

        # World
        head("WORLD")
        wx = gp.world_state.player_wx
        wy = gp.world_state.player_wy
        cx = gp._cx
        cy = gp._cy
        depth  = gp.current_depth
        zone   = _ZONE_NAME.get(depth, "???")
        zcol   = _ZONE_COL.get(depth, _WHITE)
        add(f"Zone    {zone}", zcol)
        add(f"Pos     X:{wx}  Y:{wy}", _CYAN)
        add(f"Chunk   ({cx}, {cy})", _SKY)
        add(f"Depth   {depth}", zcol)
        add(f"Seed    {gp.seed_manager.seed}", _GREY)

        # Day/night cycle — see lighting.DayNightClock, the single
        # source of truth this reads from rather than re-deriving the
        # phase boundaries here. Time/phase shown is ALWAYS the real
        # surface time regardless of depth — dungeons sit at real
        # overworld coordinates and the clock never stops while you're
        # down there, so this always answers "what time is it really,"
        # never a placeholder.
        from dungeonscraft.rendering.lighting import DayNightClock
        from dungeonscraft.world.world_state import DEPTH_OVERWORLD
        playtime  = getattr(gp, "_playtime", 0.0)
        underground = depth != DEPTH_OVERWORLD
        day_num   = DayNightClock.day_number(playtime)
        phase     = DayNightClock.phase_name(playtime)
        frac      = DayNightClock.day_fraction(playtime)
        total_min = int(frac * 24 * 60) % (24 * 60)
        clock_h, clock_m = divmod(total_min, 60)
        _PHASE_COL = {"Night": _GREY, "Dawn": _ORANGE, "Day": _SKY, "Dusk": _ORANGE}
        # Own line, same as every other WORLD stat here — not merged
        # onto the Time line, since Minecraft's own historical F3 also
        # kept it as a distinct value (originally "(Day N)" tacked onto
        # the Local Difficulty line) rather than folding it into the
        # clock readout, and a separate line scans faster at a glance
        # than parsing two numbers out of one string.
        add(f"Day     {day_num + 1}", _WHITE)   # shown 1-based; the stored counter starts at 0
        add(f"Time    {clock_h:02d}:{clock_m:02d}  {phase}", _PHASE_COL.get(phase, _WHITE))
        add(f"Light   {'FULLBRIGHT (F3+B)' if self.full_bright else 'normal'}",
            _YELLOW if self.full_bright else _GREY)
        sep()

        # Player
        if gp.player:
            p = gp.player
            head("PLAYER")
            hp_col = _GREEN if p.hp > p.max_hp * 0.5 else (_YELLOW if p.hp > 1 else _RED)
            add(f"HP      {p.hp} / {p.max_hp}", hp_col)
            hu_col = _GREEN if p.hunger > 12 else (_YELLOW if p.hunger > p.SPRINT_MIN_HUNGER else _RED)
            add(f"Hunger  {p.hunger} / {p.max_hunger}", hu_col)
            if p.starve_countdown is not None:
                add(f"STARVING death in {p.starve_countdown:4.1f}s", _RED)
            en_col = _RED if p._energy_exhausted else (_YELLOW if p.energy < 3 else _CYAN)
            add(f"Energy  {p.energy:.1f} / {p.max_energy}" + ("  EXHAUSTED" if p._energy_exhausted else ""), en_col)
            DIR_NAMES = {"right": "East", "left": "West",
                          "up": "North", "down": "South"}
            facing_name = DIR_NAMES.get(p.direction, p.direction.title())
            add(f"Facing  {facing_name}", _WHITE)
            # wx_i/wy_i are the authoritative world tile from _player_world_tile()
            wx_debug = gp.world_state.player_wx
            wy_debug = gp.world_state.player_wy
            add(f"Tile    {wx_debug}, {wy_debug}", _GREY)

            state_flags = []
            if p.attacking:                        state_flags.append("ATTACKING")
            if getattr(p, "_protect_t", 0) > 0:   state_flags.append("PROTECTED")
            if getattr(p, "stun_t", 0) > 0:       state_flags.append("STUN")
            if getattr(p, "_knock_t",   0) > 0:    state_flags.append("KNOCKBACK")
            add("State   " + (", ".join(state_flags) if state_flags else "idle"),
                _MAGENTA if state_flags else _GREY)
            sep()

        # Entities
        head("ENTITIES")
        monsters  = gp.monsters + gp.sheep
        alive     = [m for m in monsters if not m.is_dead()]
        from collections import Counter
        counts = Counter(type(m).__name__ for m in alive)
        add(f"Total   {len(alive)} alive  ({len(monsters)} in scene)", _WHITE)
        for mtype, cnt in sorted(counts.items()):
            add(f"  {mtype:<14} ×{cnt}", _ORANGE)
        sep()

        # Entity list (nearest first)
        if self.show_entity_list and gp.player:
            head("NEAREST ENTITIES")
            by_dist = sorted(alive, key=lambda m: _dist(gp.player.rect, m.rect))
            for m in by_dist[:8]:
                d_px = _dist(gp.player.rect, m.rect)
                d_t  = d_px / max(1, self.tile_size)
                col  = _GREEN if d_t < 4 else (_YELLOW if d_t < 8 else _WHITE)
                add(f"  {type(m).__name__:<12} {d_t:5.1f}t  HP:{m.hp}/{m.max_hp}", col)
            if len(alive) > 8:
                add(f"  … +{len(alive)-8} more", _GREY)
            sep()

        # Village reputation (replaces the old debug inventory list)
        self._add_reputation_lines(gp, add, sep, head)

        # Save system
        head("SAVE")
        autosave_t = getattr(gp.save_manager, "_autosave_timer", 0)
        from dungeonscraft.game.save_manager import AUTO_SAVE_INTERVAL
        remaining  = max(0, AUTO_SAVE_INTERVAL - autosave_t)
        live       = getattr(gp.save_manager, "_live", {})
        has_live   = bool(live)
        # Position is always current in memory — show that clearly
        add("Position  LIVE (memory)",  _GREEN if has_live else _GREY)
        # Last ACTUAL write and why — this is what proves the
        # event-driven saves (furnace/chest close, chunk crossing,
        # stairs) are firing on their own, separately from the periodic
        # timer below. Without this line the only thing visible here
        # was the safety-net countdown, which made every save look like
        # it was on one fixed poll even once the event-driven ones
        # existed.
        last_at     = getattr(gp.save_manager, "_last_write_at", 0.0)
        last_reason = getattr(gp.save_manager, "_last_write_reason", "none yet")
        if last_at:
            ago = max(0.0, time.monotonic() - last_at)
            col = _GREEN if ago < 1.0 else _GREY
            add(f"Last write  {ago:4.1f}s ago ({last_reason})", col)
        else:
            add("Last write  (none yet)", _GREY)
        add(f"Next safety-net write  in {remaining:.1f}s",  _GREY)
        pt = getattr(gp, "_real_playtime", getattr(gp, "_playtime", 0))
        h  = int(pt // 3600); m_ = int((pt % 3600) // 60); s = int(pt % 60)
        add(f"Playtime     {h:02d}:{m_:02d}:{s:02d}", _GREY)

        # ── render panel ──
        pad   = 6
        panel_w = max(self._font.size(t)[0] for t, _ in lines if t) + pad * 2 + 8
        panel_h = self._lh * len(lines) + pad * 2

        panel = pygame.Surface((panel_w, panel_h), pygame.SRCALPHA)
        panel.fill(_BG)
        for i, (text, col) in enumerate(lines):
            if not text: continue
            panel.blit(self._font.render(text, True, col), (pad, pad + i * self._lh))
        self._left_cache = (panel, now, (sw, sh))
        screen.blit(panel, (2, 2))

    def _add_reputation_lines(self, gp, add, sep, head):
        """Village standing for the CURRENT player: where you are, how the village sees you,
        what that does to prices, and how much of each earning source is used up."""
        from dungeonscraft.gameplay import trading
        head("REPUTATION")
        vm = getattr(gp, "villages", None)
        if vm is None:
            add("  (villages not loaded)", _GREY)
            sep()
            return
        pid = vm._pid()
        ts = max(1, gp.tile_size)
        here = vm.village_at_tile(int(gp.player.rect.centerx // ts), int(gp.player.rect.centery // ts))
        add(f"Player id  {pid}", _GREY)
        if here is None:
            add("In village   no", _GREY)
        else:
            vid = here.rep_vid          # a city's nine districts share ONE standing
            rep = vm.get_rep(vid, pid)
            label = trading.reputation_label(rep)
            col = _GREEN if rep >= 25 else (_RED if rep <= trading.REP_REFUSE else
                                            (_ORANGE if rep < 0 else _WHITE))
            pct = int(round((1 - trading.reputation_multiplier(rep)) * 100))
            add(f"In village   {here.name}", _CYAN)
            add(f"Standing     {label}  ({rep:+d})", col)
            if rep <= trading.REP_REFUSE:
                add("Price effect n/a (they refuse to trade)", _GREY)
                add("Sell payout  n/a", _GREY)
                add("  villagers refuse to trade", _RED)
            else:
                add(f"Price effect {abs(pct)}% {'discount' if pct > 0 else 'surcharge' if pct < 0 else '(none)'}",
                    _GREEN if pct > 0 else (_RED if pct < 0 else _GREY))
                spct = int(round((trading.reward_multiplier(rep) - 1) * 100))
                add(f"Sell payout  {spct:+d}%", _GREEN if spct > 0 else (_RED if spct < 0 else _GREY))
            if rep <= trading.REP_HOSTILE:
                add("  guards attack on sight", _RED)
            # What the V page is showing for this village
            lab, nxt, frac = trading.tier_progress(rep)
            if rep <= trading.REP_FORGIVEN - 1:
                add(f"V page       road back {trading.recovery_progress(rep) * 100:.0f}% -> Stranger", _ORANGE)
            else:
                add(f"V page       {frac * 100:.0f}% -> {nxt or 'highest standing'}", _GREY)
            # Time healing: +REP_RECOVERY_PER_DAY each in-game day while negative (up to 0)
            step = max(1, vm.REP_RECOVERY_PER_DAY)
            try:
                today = vm.day()
            except Exception:
                today = "?"
            if rep < 0:
                add(f"Heal         +{step}/day  last healed day {vm._rep_day}  (today {today})", _GREY)
                def _d(target):
                    return max(0, -(-(target - rep) // step))
                if rep <= trading.REP_HOSTILE:
                    add(f"  guards stand down in {_d(trading.REP_HOSTILE + 1)} d", _GREY)
                if rep <= trading.REP_REFUSE:
                    add(f"  trading resumes in   {_d(trading.REP_REFUSE + 1)} d", _GREY)
                add(f"  forgiven in          {_d(trading.REP_FORGIVEN)} d", _GREY)
            earned = vm.earned.get(pid, {}).get(vid, {})
            for src in ("kill", "sleep", "trade"):
                got, cap = earned.get(src, 0), vm.REP_CAPS[src]
                add(f"  {src:<6} {got:>2}/{cap}  (+{vm.REP_PER[src]} each)",
                    _LIME if got < cap else _GREY)
            # Caps only count standing ABOVE 0, so the counters must never exceed it.
            booked, held = sum(earned.values()), max(0, rep)
            add(f"  caps booked {booked} / held {held}   {'ok' if booked <= held else 'LEAK (will self-repair on next deed)'}",
                _GREY if booked <= held else _RED)
            slept = vm.slept_day.get(pid, {}).get(vid)
            add(f"  last night counted: {'day ' + str(slept) if slept is not None else 'never'}", _GREY)
        # Trader under the cursor
        v = getattr(vm, "hovered", None)
        if v is not None and getattr(v, "trades", False) and getattr(v, "record", None) is not None:
            st = v.record.trade
            vrep = vm.vid_rep(v)
            add(f"Trader  {v.display_name} ({v.profession}) Lv{st.level} {st.level_name}", _SKY)
            add(f"  xp {st.xp}   demand steps {st.demand}", _GREY)
            if vrep <= trading.REP_REFUSE:
                add("  rep mult n/a (refuses to trade)", _GREY)
            else:
                add(f"  rep mult x{trading.reputation_multiplier(vrep):.2f}", _GREY)
        if here is not None and here.kind == "city":
            self._add_city_lines(vm, here, pid, add, head)
        # Every village this player has an opinion of
        book = vm.rep.get(pid, {})
        others = [(k, r) for k, r in sorted(book.items()) if here is None or k != here.rep_vid]
        if others:
            add("Other villages:", _GREY)
            for k, r in others[:6]:
                try:
                    cx, cy = vm._key_chunk(k)
                    nm = vm._village(cx, cy).name
                except Exception:
                    nm = k
                add(f"  {nm}: {trading.reputation_label(r)} ({r:+d})", _WHITE)
            if len(others) > 6:
                add(f"  … +{len(others) - 6} more", _GREY)
        sep()

    def _add_city_lines(self, vm, here, pid, add, head):
        """City debugger: which city / district you are in, the ONE standing key they share, and
        one row per district (residents, guards, any stray per-district score left in the book)."""
        head("CITY")
        add(f"City         {here.name}  [{here.city_id}]", _CYAN)
        add(f"District     {here.district or '?'}  (chunk {here.cx},{here.cy})", _WHITE)
        add(f"Standing key {here.rep_vid}  = ONE score for all 9 districts", _GREY)
        book = vm.rep.get(pid, {})
        ccx, ccy = (int(n) for n in here.city_id.split(","))
        live = [m for m in vm._live_villagers() if not m.dying]
        stray = []
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                cx, cy = ccx + dx, ccy + dy
                d = vm._village(cx, cy)
                pre = f"{cx},{cy}#"
                alive = [r for r in vm.records.values() if r.key.startswith(pre) and r.alive]
                guards = sum(1 for r in alive if r.profession == "guard")
                loaded = sum(1 for m in live if m.vid.startswith(pre))
                loaded_g = sum(1 for m in live if m.vid.startswith(pre) and m.is_guard)
                me = (cx, cy) == (here.cx, here.cy)
                role = (d.district if d is not None else "?") or "?"
                add(f"  {'>' if me else ' '} {role:<11} res {len(alive):>2}  guards {guards}  "
                    f"loaded {loaded} ({loaded_g}g)", _CYAN if me else _GREY)
                k = f"{cx},{cy}"
                if k != here.rep_vid and k in book:
                    stray.append((k, book[k]))
        if stray:
            for k, r in stray:
                add(f"  LEAK: district {k} has its own score {r:+d} (merges on load)", _RED)
        else:
            add("  per-district scores: none (ok)", _LIME)

    # ── right HUD panel (controls) ────────────────────────────────────

    def _draw_right_panel(self, screen, sw, sh):
        keys = [
            ("F3",    "Toggle debug overlay",            _YELLOW,  True),
            ("F3+H",  "Player hitbox",                   _GREEN,   self.show_player_box),
            ("F3+M",  "Monster boxes / HP",              _ORANGE,  self.show_monster_box),
            ("F3+A",  "Attack hitboxes (player+mobs)",   _RED,     self.show_attack_box),
            ("F3+T",  "Tile grid",                       _SKY,     self.show_tile_grid),
            ("F3+C",  "Chunk borders",                   _CYAN,    self.show_chunk_lines),
            ("F3+P",  "Pathfinding paths",               _LIME,    self.show_paths),
            ("F3+E",  "Entity distance list",            _WHITE,   self.show_entity_list),
            ("F3+V",  "Velocity vectors",                _MAGENTA, self.show_vectors),
            ("F3+B",  "Full bright (no darkness)",       _YELLOW,  self.full_bright),
        ]

        pad   = 6
        col_w = self._font.size("F3+H  ")[0]
        desc_max = max(self._font.size(d)[0] for _, d, _, _ in keys)
        panel_w  = col_w + desc_max + pad * 3 + 28
        panel_h  = self._lh * (len(keys) + 1) + pad * 2

        panel = pygame.Surface((panel_w, panel_h), pygame.SRCALPHA)
        panel.fill(_BG)
        px = sw - panel_w - 2
        screen.blit(panel, (px, 2))

        hdr = self._text("DEBUG KEYS", _YELLOW)
        screen.blit(hdr, (px + pad, 2 + pad))

        for i, (key, desc, col, on) in enumerate(keys):
            y = 2 + pad + (i + 1) * self._lh
            # Key badge
            ks   = self._text(key, col if on else _DKGREY)
            screen.blit(ks, (px + pad, y))
            # ON/OFF dot
            dot_x = px + pad + col_w + 8
            dot_col = col if on else _DKGREY
            pygame.draw.circle(screen, dot_col, (dot_x, y + self._lh // 2), 4)
            # Description
            ds = self._text(desc, _WHITE if on else _DKGREY)
            screen.blit(ds, (dot_x + 10, y))

    # ── helpers ───────────────────────────────────────────────────────

    @staticmethod
    def _draw_poly_alpha(surface, colour_rgba, pts, width=1):
        """Draw a polygon outline (an attack cone) with alpha."""
        x0 = int(min(p[0] for p in pts)) - 2
        y0 = int(min(p[1] for p in pts)) - 2
        w = int(max(p[0] for p in pts)) - x0 + 3
        h = int(max(p[1] for p in pts)) - y0 + 3
        if w <= 0 or h <= 0:
            return
        surf = pygame.Surface((w, h), pygame.SRCALPHA)
        pygame.draw.polygon(surf, colour_rgba, [(x - x0, y - y0) for x, y in pts], width)
        surface.blit(surf, (x0, y0))

    @staticmethod
    def _draw_rect_alpha(surface, colour_rgba, rect, width=1):
        """Draw a rectangle outline with alpha."""
        surf = pygame.Surface((rect.width, rect.height), pygame.SRCALPHA)
        r, g, b, a = colour_rgba
        if width == 0:
            surf.fill((r, g, b, a))
        else:
            pygame.draw.rect(surf, (r, g, b, a),
                             surf.get_rect(), width)
        surface.blit(surf, rect.topleft)