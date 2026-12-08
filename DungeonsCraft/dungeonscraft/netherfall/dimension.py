"""
dimension.py -- everything Netherfall needs from GamePanel, as one mixin (class GamePanel(NetherfallMixin)).

  * art swap          the recoloured tile sheet / object sheet while you are in Netherfall
  * skull gate        placing / taking back Cursed Skulls, opening the gate, stepping through
  * enter / leave     deep dungeon <-> Netherfall (no way back before Vearn is dead, like the End)
  * rules             no water, no beds, nothing grows, faster lava, dim red light, own music
  * Vearn             spawned in his Sanctum, spells hurt you, minions, defeat -> loot + the gate home
  * magma slimes      flames while they hop about, burning touch
"""
from __future__ import annotations

import math
import random

import pygame

from dungeonscraft.entities.monster_registry import MONSTER_CLASSES
from dungeonscraft.gameplay import crafting
from dungeonscraft.liquids import lava
from dungeonscraft.netherfall import constants as C
from dungeonscraft.netherfall import rules
from dungeonscraft.netherfall import skull_gate as gate
from dungeonscraft.netherfall.vearn import Vearn
from dungeonscraft.rendering.lighting import LightKind
from dungeonscraft.rendering.particles import FireParticle, FIRE_PARTICLE_COLORS, FIRE_PARTICLE_SIZE
from dungeonscraft.world.world_state import (DEPTH_OVERWORLD, DEPTH_DEEP, DEPTH_NETHER,
                                             CHUNK_W, CHUNK_H, wall_type_for_depth)


_STATE_DEFAULT = {"vearn_defeated": False, "entered": False, "credits_seen": False}


class NetherfallMixin:

    # ── setup ────────────────────────────────────────────────────────────────────────────
    def _nf_init(self) -> None:
        self.netherfall_state = dict(_STATE_DEFAULT)
        self._art_main = None
        self._art_nether = None
        self._nf_gate_cd = 0.0
        self._nf_portal_t = 0.0            # seconds spent standing in an open gate (0 .. PORTAL_CHARGE_TIME)
        self._nf_vearn_ref = None
        self._nf_fire_acc: dict = {}
        self._nf_clock = 0.0

    def netherfall_save(self) -> dict:
        return dict(getattr(self, "netherfall_state", {}))

    def netherfall_load(self, data) -> None:
        self._nf_init() if not hasattr(self, "netherfall_state") else None
        self.netherfall_state = dict(_STATE_DEFAULT)
        if isinstance(data, dict):
            self.netherfall_state.update({k: bool(v) for k, v in data.items() if k in self.netherfall_state})
        self._nf_vearn_ref = None

    def _nf_reset_for_new_world(self) -> None:
        self.netherfall_state = dict(_STATE_DEFAULT)
        self._nf_vearn_ref = None
        if hasattr(self, "_spawned_chunks_d4"):
            self._spawned_chunks_d4.clear()
        lava.STEP = rules.OVERWORLD_LAVA_STEP

    def _nf_in_nether(self) -> bool:
        return self.current_depth == DEPTH_NETHER

    def _nf_toast(self, text: str, secs: float = 2.5) -> None:
        self._save_toast_text = text
        self._save_toast_timer = secs

    # ── art ──────────────────────────────────────────────────────────────────────────────
    def _nf_reset_art(self) -> None:
        """Display scale changed: self.tileset / object_registry were just rebuilt (main art)."""
        self._art_main = (self.tileset, self.object_registry)
        self._art_nether = None
        self._apply_dimension_art()

    def _apply_dimension_art(self) -> None:
        if not hasattr(self, "_art_main"):
            self._nf_init()
        if self._art_main is None:
            self._art_main = (self.tileset, self.object_registry)
        if self.current_depth == DEPTH_NETHER:
            if self._art_nether is None:
                from dungeonscraft.rendering.tileset import TileSet
                from dungeonscraft.world.object_registry import ObjectRegistry
                sheet = "netherfall/DungeonsCraft_Tiles_Nether.png"
                self._art_nether = (
                    TileSet(self.project_dir / "assets" / "tiles", self.display_scale, sheet_name=sheet),
                    ObjectRegistry(self.project_dir, self.display_scale, sheet_name=sheet))
            self.tileset, self.object_registry = self._art_nether
        else:
            self.tileset, self.object_registry = self._art_main

    # ── tile helpers ─────────────────────────────────────────────────────────────────────
    def _nf_char(self, x: int, y: int) -> str:
        w = self.world
        if w is None or not (0 <= y < w.h and 0 <= x < w.w):
            return "#"
        return w.rows[y][x]

    def _nf_set_char(self, x: int, y: int, ch: str) -> None:
        self.world.set_tile(x, y, ch)
        self._record_tile_edit(x, y, ch)

    def _nf_arena_center_tile(self):
        """Composite-grid tile of the middle of Vearn's arena, or None if that chunk isn't loaded."""
        r, IW, IH = self._viewport_r, self._viewport_iw, self._viewport_ih
        dcx, dcy = C.ARENA_CHUNK[0] - self._cx, C.ARENA_CHUNK[1] - self._cy
        if abs(dcx) > r or abs(dcy) > r:
            return None
        ox, oy = 1 + (dcx + r) * IW, 1 + (dcy + r) * IH
        return ox + C.ARENA_CENTER[0] - 1, oy + C.ARENA_CENTER[1] - 1

    # ── the sealed arena ─────────────────────────────────────────────────────────────────
    def _nf_tile_sealed(self, tx: int, ty: int) -> bool:
        """True for an obsidian tile of Vearn's wall while he is alive: sealed with magic, can't be mined."""
        if self.current_depth != DEPTH_NETHER or self.netherfall_state.get("vearn_defeated"):
            return False
        if self._nf_char(tx, ty) != "Q":
            return False
        c = self._nf_arena_center_tile()
        if c is None:
            return False
        return math.hypot(tx - c[0], ty - c[1]) <= C.ARENA_RADIUS + C.SEAL_RING_WIDTH + 0.01

    def _nf_sealed_hit(self, tx: int, ty: int) -> None:
        """Feedback for hitting the sealed wall: violet sparks and a message, nothing breaks."""
        ts = self.tile_size
        self.particles.spawn_burst(tx * ts + ts // 2, ty * ts + ts // 2, "ore_obsidian", 3)
        self._nf_toast("The obsidian is sealed by dark magic. Defeat Vearn!", 2.0)

    def _nf_draw_seal(self) -> None:
        """A pulsing violet glow over the sealed wall (only the visible part of it, ~40 tiles)."""
        if self.current_depth != DEPTH_NETHER or self.netherfall_state.get("vearn_defeated"):
            return
        c = self._nf_arena_center_tile()
        if c is None or self.world is None:
            return
        ts, off = self.tile_size, self.camera.offset
        if getattr(self, "_nf_seal_surf_ts", None) != ts:
            self._nf_seal_surf = pygame.Surface((ts, ts), pygame.SRCALPHA)
            self._nf_seal_surf.fill((170, 110, 255, 255))
            self._nf_seal_surf_ts = ts
        surf = self._nf_seal_surf
        surf.set_alpha(int(70 + 45 * math.sin(self._nf_clock * 3.0)))
        sw, sh = self.screen.get_size()
        x0, y0 = int(off.x) // ts, int(off.y) // ts
        rmax = C.ARENA_RADIUS + C.SEAL_RING_WIDTH + 0.01
        rows = self.world.rows
        for ty in range(max(0, y0), min(self.world.h, y0 + sh // ts + 2)):
            if abs(ty - c[1]) > rmax:
                continue
            row = rows[ty]
            for tx in range(max(0, x0), min(self.world.w, x0 + sw // ts + 2)):
                if row[tx] == "Q" and math.hypot(tx - c[0], ty - c[1]) <= rmax:
                    self.screen.blit(surf, (tx * ts - int(off.x), ty * ts - int(off.y)))

    # ── skull gate: place / take back ────────────────────────────────────────────────────
    def _nf_try_skull_interact(self) -> bool:
        """RMB on a gate frame.  True if the click was used up here."""
        if self.world is None or self.player is None:
            return False
        tile = self._reachable_tile_under_mouse()
        if tile is None:
            return False
        tx, ty = tile
        ch = self._nf_char(tx, ty)
        if ch not in C.GATE_FRAME_CHARS:
            return False
        held = self._held_item_name()
        center = gate.find_gate_center(self._nf_char, tx, ty)
        if center is None:
            return False
        if ch == C.GATE_FRAME_EMPTY:
            if held != C.SKULL_ITEM:
                self._nf_toast("A Cursed Skull fits here.")
                return True
            self._remove_item_from_slot(self._selected_slot, 1)
            self._nf_set_char(tx, ty, C.GATE_FRAME_SKULL)
            self.sound.play_vearn("portal_skull_place", tx * self.tile_size, ty * self.tile_size)
            self.player.start_placing()
            n = gate.count_skulls(self._nf_char, *center)
            if n == gate.FRAME_COUNT:
                self._nf_open_gate(*center)
            else:
                self._nf_toast(f"Cursed Skulls: {n}/{gate.FRAME_COUNT}", 1.8)
            return True
        # a seated skull: take it back (this closes an open gate again)
        if self._add_item(C.SKULL_ITEM, 1) > 0:
            self._nf_toast("No room in your inventory")
            return True
        if ch == C.GATE_FRAME_LIT:
            gate.set_open(self._nf_set_char, center[0], center[1], False)
        self._nf_set_char(tx, ty, C.GATE_FRAME_EMPTY)
        self.sound.play_vearn("portal_skull_place", tx * self.tile_size, ty * self.tile_size, 0.7)
        self.player.start_placing()
        n = gate.count_skulls(self._nf_char, *center)
        self._nf_toast(f"Cursed Skulls: {n}/{gate.FRAME_COUNT}", 1.8)
        return True

    def _nf_open_gate(self, cx: int, cy: int) -> None:
        gate.set_open(self._nf_set_char, cx, cy, True)
        self.sound.play_vearn("portal_open", cx * self.tile_size, cy * self.tile_size)
        self._nf_toast("The gate to Netherfall opens...", 3.5)

    # ── enter / leave ────────────────────────────────────────────────────────────────────
    def _nf_check_gate_step(self, dt: float) -> None:
        """Minecraft-style portal: stand in an open gate for PORTAL_CHARGE_TIME seconds to travel.
        Stepping out lets the charge drain; arriving somewhere gives a short grace period."""
        if self._nf_gate_cd > 0:
            self._nf_gate_cd -= dt
            self._nf_portal_t = 0.0
            return
        on_gate = False
        if not self.game_over and self.player is not None and self.world is not None \
                and self.current_depth in (DEPTH_DEEP, DEPTH_NETHER):
            ts = self.tile_size
            tx, ty = self.player.rect.centerx // ts, self.player.rect.centery // ts
            on_gate = self._nf_char(tx, ty) == C.GATE_OPEN
        if not on_gate:
            self._nf_portal_t = max(0.0, self._nf_portal_t - dt * rules.PORTAL_DECAY_RATE)
            return
        if self._nf_portal_t <= 0.0:
            self.sound.play_vearn("portal_enter", volume=0.55)       # the portal starts to hum louder
        self._nf_portal_t += dt
        if self._nf_portal_t < rules.PORTAL_CHARGE_TIME:
            return
        self._nf_portal_t = 0.0
        if self.current_depth == DEPTH_DEEP:
            self._enter_netherfall()
        else:
            self._leave_netherfall()

    def _enter_netherfall(self) -> None:
        self.sound.play_vearn("portal_enter")
        self._save_chunk_objects()
        self._fade("out")
        self._stash_mobs(self.current_depth)
        self.monsters, self.sheep = [], []
        self._cx = self._cy = 0
        self.current_depth = DEPTH_NETHER
        self.wall_type = wall_type_for_depth(DEPTH_NETHER)
        self._nav_stack.clear()
        lx, ly = C.ARRIVAL_LOCAL[0] - 1, C.ARRIVAL_LOCAL[1] - 1
        self.world_state.update_player_pos(lx, ly, DEPTH_NETHER)
        self._load_dungeon_at_tile(depth=DEPTH_NETHER, tile_lx=lx, tile_ly=ly)
        self._nudge_player_off_blocked_tile()
        self._sync_player_world_pos()
        lava.STEP = rules.NETHER_LAVA_STEP
        self.netherfall_state["entered"] = True
        self._fade("in")
        self.sound.play_nether_music()
        self._nf_gate_cd = 1.5
        self._nf_toast("You are sealed in Vearn's sanctum. Defeat him to find the way home.", 4.5)
        self.save_manager.autosave(self, reason="entered Netherfall")

    def _leave_netherfall(self) -> None:
        self.sound.play_vearn("portal_enter")
        self._save_chunk_objects()
        self._fade("out")
        self._stash_mobs(DEPTH_NETHER)
        self.monsters, self.sheep = [], []
        lava.STEP = rules.OVERWORLD_LAVA_STEP
        self._nf_roll_credits_once()
        spawn = getattr(self, "player_spawn_point", None)
        if spawn is not None and spawn[2] != DEPTH_NETHER:
            self._respawn_at_world_tile(spawn[0], spawn[1], spawn[2])
        else:
            self._init_world()
        self._fade("in")
        self.sound.play_music() if self.current_depth == DEPTH_OVERWORLD else self.sound.play_cave_music()
        self._nf_gate_cd = 1.5
        self._nf_toast("You made it home.", 3.0)
        self.save_manager.autosave(self, reason="left Netherfall")

    def _nf_roll_credits_once(self) -> None:
        """Like the End in Minecraft: the first trip home after the boss is dead rolls the credits
        (Esc / Back skips them), then you wake up at your spawn point."""
        st = self.netherfall_state
        if not st.get("vearn_defeated") or st.get("credits_seen"):
            return
        st["credits_seen"] = True                    # set first: a crash/quit in the credits won't repeat them
        menu = getattr(self, "_menu_ref", None)
        if menu is None or not hasattr(menu, "_run_credits"):
            return
        try:
            self.sound.stop_portal_ambience()
            menu._run_credits(overlay=False, victory=True)
        except Exception:
            pass
        self.clock.tick()                            # don't let the credits' time become one huge dt

    # ── rules ────────────────────────────────────────────────────────────────────────────
    def _nf_blocks_placement(self, item_name: str) -> bool:
        """True (and a message shown) if this item can't be placed in the current dimension."""
        if self.current_depth != DEPTH_NETHER:
            return False
        msg = rules.BLOCKED_PLACEMENTS.get(item_name)
        if msg is None:
            return False
        self._nf_toast(msg)
        return True

    def _nf_evaporate_water(self) -> None:
        """Pouring a water bucket in Netherfall: it hisses away and the bucket stays full."""
        tile = self._reachable_tile_under_mouse()
        if tile is not None:
            cx = tile[0] * self.tile_size + self.tile_size // 2
            cy = tile[1] * self.tile_size + self.tile_size // 2
            self.particles.spawn_burst(cx, cy, "smoke", 14)
            self.sound.play_lava_hiss()
        self.player.start_placing()
        self._nf_toast(rules.WATER_MESSAGE)

    def _nf_night_alpha_cap(self, alpha: float) -> float:
        return min(alpha, rules.NETHER_DARKNESS) if self.current_depth == DEPTH_NETHER else alpha

    # ── per-frame ────────────────────────────────────────────────────────────────────────
    def _nf_tick(self, dt: float) -> None:
        if not hasattr(self, "_art_main"):
            self._nf_init()
        if self.world is None or self.player is None:
            return
        self._nf_clock += dt
        # music follows the dimension (also after dying in Netherfall and respawning elsewhere)
        zone = getattr(self.sound, "_current_zone", None)
        if self.current_depth == DEPTH_NETHER:
            if zone != "nether":
                self.sound.play_nether_music()
        elif zone == "nether":
            self.sound.play_music() if self.current_depth == DEPTH_OVERWORLD else self.sound.play_cave_music()
            lava.STEP = rules.OVERWORLD_LAVA_STEP
        lava.STEP = rules.NETHER_LAVA_STEP if self.current_depth == DEPTH_NETHER else rules.OVERWORLD_LAVA_STEP
        self._nf_check_gate_step(dt)
        self._nf_tick_portal_hum(dt)
        self._nf_tick_fire_auras(dt)
        if self.current_depth == DEPTH_NETHER:
            self._nf_tick_boss(dt)

    def _nf_tick_portal_hum(self, dt: float) -> None:
        """Loop portal_hum_loop.wav quietly around the nearest open gate (fades with distance).

        Only a box a little wider than the hum's max range is scanned -- a gate farther than
        that is silent anyway -- so this stays cheap even in a 5x5-chunk viewport."""
        ts = self.tile_size
        px, py = self.player.rect.center
        ptx, pty = px // ts, py // ts
        radius = int(self.sound.PORTAL_HUM_MAX_RANGE_TILES) + 1
        best = None
        rows = self.world.rows
        for ty in range(max(0, pty - radius), min(self.world.h, pty + radius + 1)):
            row = rows[ty]
            if C.GATE_OPEN not in row:          # whole row has no open gate: skip its ~25 tile checks
                continue
            for tx in range(max(0, ptx - radius), min(self.world.w, ptx + radius + 1)):
                if row[tx] != C.GATE_OPEN:
                    continue
                dx = (tx * ts + ts * 0.5 - px) / ts
                dy = (ty * ts + ts * 0.5 - py) / ts
                d = (dx * dx + dy * dy) ** 0.5
                if best is None or d < best[0]:
                    best = (d, dx)
        if best is None:
            self.sound.update_portal_ambience(dt, None)
        else:
            self.sound.update_portal_ambience(dt, best[0], best[1])

    def _nf_tick_fire_auras(self, dt: float) -> None:
        ts = self.tile_size
        s = self.display_scale
        seen = set()
        for m in self.monsters:
            if not getattr(m, "FIRE_AURA", False) or m.is_dying():
                continue
            key = id(m)
            seen.add(key)
            acc = self._nf_fire_acc.get(key, 0.0) + dt * m.FIRE_AURA_RATE
            n = int(acc)
            self._nf_fire_acc[key] = acc - n
            # The hitbox only covers the feet, so measure from the SPRITE to hit the middle of the body.
            body_h = m._base_size[1]
            body_y = m.rect.bottom - body_h * 0.45
            for _ in range(n):
                ox = random.uniform(-0.3, 0.3) * ts
                oy = random.uniform(-0.2, 0.15) * body_h
                self.fire_particles.particles.append(FireParticle(
                    m.rect.centerx + ox, body_y + oy,
                    random.uniform(-8, 8) * s, -random.uniform(8, 15) * s,   # slower, shorter rise than a torch's flame
                    random.choice(FIRE_PARTICLE_COLORS), random.choice((0.3, 0.4, 0.5)),
                    max(1, FIRE_PARTICLE_SIZE * s)))
        for k in [k for k in self._nf_fire_acc if k not in seen]:
            del self._nf_fire_acc[k]

    def _nf_find_vearn(self):
        for m in self.monsters:
            if isinstance(m, Vearn):
                return m
        return None

    def _nf_vearn_exists_anywhere(self) -> bool:
        if self._nf_find_vearn() is not None:
            return True
        for entries in self._chunk_mobs.values():
            for e in entries:
                if isinstance(e[1], Vearn):
                    return True
        return False

    def _nf_tick_boss(self, dt: float) -> None:
        ts = self.tile_size
        state = self.netherfall_state
        center = self._nf_arena_center_tile()
        if state["vearn_defeated"]:
            self._nf_vearn_ref = None
            self.monsters = [m for m in self.monsters if not isinstance(m, Vearn)]   # he stays dead
            return
        vearn = self._nf_find_vearn()
        # spawn him in the middle of the Sanctum when its chunk is loaded and he is nowhere
        if vearn is None and center is not None and not self._nf_vearn_exists_anywhere() \
                and not (self._nf_vearn_ref is not None and self._nf_vearn_ref.is_dead()):
            px, py = center[0] * ts, center[1] * ts
            vearn = Vearn((px, py), ts, self.project_dir / "assets" / "monster", scale=self.display_scale)
            vearn._world_px, vearn._world_py = float(vearn.pos.x), float(vearn.pos.y)
            self.monsters.append(vearn)
        if vearn is not None:
            self._nf_vearn_ref = vearn
            if center is not None:
                vearn.home_px = (center[0] * ts + ts // 2, center[1] * ts + ts // 2)
                vearn.arena_radius_px = (C.ARENA_RADIUS + 0.4) * ts
            else:
                vearn.home_px = None            # arena chunk not loaded: no centre to clamp to
            vearn.alive_minions = sum(1 for m in self.monsters
                                      if type(m).__name__ == "MagmaSlime" and not m.is_dying())
            self._nf_drain_vearn(vearn)
        ref = self._nf_vearn_ref
        if ref is not None and ref.is_dead() and not ref.defeated_reported:
            ref.defeated_reported = True
            self._nf_vearn_defeated(ref)

    def _nf_drain_vearn(self, v: Vearn) -> None:
        for name, x, y in v.sound_events:
            self.sound.play_vearn(name, x, y)
        v.sound_events.clear()
        for kind, x, y in v.pending_summons:
            cls = MONSTER_CLASSES.get(kind)
            if cls is not None:
                m = cls((x - self.tile_size // 2, y - self.tile_size // 2), self.tile_size,
                        self.project_dir / "assets" / "monster", scale=self.display_scale)
                m._world_px, m._world_py = float(m.pos.x), float(m.pos.y)
                self.monsters.append(m)
        v.pending_summons.clear()
        for dmg, burn, src, knock in v.player_hits:
            if self.player.hp <= 0 or self.game_over:
                break
            reduced = crafting.apply_armor_reduction(dmg, self.equipped)
            if self.player.take_damage(reduced, attacker=v):
                self._consume_armor_durability(dmg)
                self.sound.play_damage()
                if burn > 0 and self._effects.get("fire", 0.0) <= 0.0:
                    self.player.burn_t = max(getattr(self.player, "burn_t", 0.0), burn)
                push = pygame.Vector2(self.player.rect.center) - pygame.Vector2(src)
                if push.length_squared() == 0:
                    push = pygame.Vector2(0, 1)
                self.player.apply_knockback(push, *((9.0, 0.2) if knock else (5.0, 0.12)))
                self.player.hit_stun()
        v.player_hits.clear()

    def _nf_vearn_defeated(self, v: Vearn) -> None:
        self.netherfall_state["vearn_defeated"] = True
        self.sound.play_fanfare()
        cx, cy = v.rect.centerx, v.rect.centery
        for name, n in (("coin", 40), ("potion", 3), ("gold_ingot", 4), ("obsidian", 4)):
            self._spawn_item_drop(name, n, cx + random.randint(-12, 12), cy + random.randint(-12, 12))
        center = self._nf_arena_center_tile()
        if center is not None:
            gx, gy = center
            # Like the End's exit portal: just the swirling 3x3 portal, no skull frame around it.
            for dx, dy in gate.CORE_OFFSETS:
                self._nf_set_char(gx + dx, gy + dy, C.GATE_OPEN)
            self.sound.play_vearn("portal_open", gx * self.tile_size, gy * self.tile_size)
        self._nf_toast("Vearn has fallen. The gate home is open!", 5.0)
        self.save_manager.autosave(self, reason="Vearn defeated")

    # ── light ────────────────────────────────────────────────────────────────────────────
    GATE_OPEN_LIGHT = LightKind.NETHER_GATE_OPEN      # the swirling gate glows violet
    GATE_LIT_LIGHT = LightKind.NETHER_GATE_LIT        # glowing red eyes of a complete gate
    VEARN_LIGHT = LightKind.NETHER_VEARN              # (all three are pre-built at startup: lighting.prewarm)

    def _nf_light_sources(self, x0: int, x1: int, y0: int, y1: int) -> list:
        out = []
        if self.world is None:
            return out
        ts = self.tile_size
        rows = self.world.rows
        seen_open = []
        for ty in range(max(0, y0), min(self.world.h, y1 + 1)):
            row = rows[ty]
            if C.GATE_OPEN not in row and C.GATE_FRAME_LIT not in row:
                continue
            for tx in range(max(0, x0), min(self.world.w, x1 + 1)):
                ch = row[tx]
                if ch == C.GATE_OPEN:
                    seen_open.append((tx, ty))
                elif ch == C.GATE_FRAME_LIT:
                    out.append((tx * ts + ts // 2, ty * ts + ts // 2, self.GATE_LIT_LIGHT))
        if seen_open:     # one light for the whole 3x3 core (its centre), not nine
            xs = [p[0] for p in seen_open]
            ys = [p[1] for p in seen_open]
            out.append((((min(xs) + max(xs)) / 2 + 0.5) * ts, ((min(ys) + max(ys)) / 2 + 0.5) * ts,
                        self.GATE_OPEN_LIGHT))
        if self.current_depth == DEPTH_NETHER:
            v = self._nf_find_vearn()
            if v is not None and not v.dying:
                out.append((v.rect.centerx, v.rect.centery, self.VEARN_LIGHT))
        return out

    # ── drawing ──────────────────────────────────────────────────────────────────────────
    def _nf_draw_world_fx(self) -> None:
        """Animated open gates (they are ground tiles, which are cached, so the swirl is drawn live)
        and Vearn's ground telegraphs."""
        if self.world is None:
            return
        frames = getattr(self.tileset, "gate_open_frames", None)
        ts, off = self.tile_size, self.camera.offset
        if frames:
            sw, sh = self.screen.get_size()
            x0, y0 = int(off.x) // ts, int(off.y) // ts
            idx = int(self._nf_clock * 8) % len(frames)
            rows = self.world.rows
            for ty in range(max(0, y0), min(self.world.h, y0 + sh // ts + 2)):
                row = rows[ty]
                for tx in range(max(0, x0), min(self.world.w, x0 + sw // ts + 2)):
                    if row[tx] == C.GATE_OPEN:
                        self.screen.blit(frames[idx], (tx * ts - int(off.x), ty * ts - int(off.y)))
        self._nf_draw_seal()
        v = self._nf_find_vearn()
        if v is not None:
            v.draw_ground_fx(self.screen, off)

    def _nf_draw_air_fx(self) -> None:
        v = self._nf_find_vearn()
        if v is not None:
            v.draw_air_fx(self.screen, self.camera.offset)

    def _nf_boss_bar_offset(self) -> int:
        """Height the boss bar takes at the top of the screen, so toasts can sit below it."""
        v = self._nf_find_vearn() if self.current_depth == DEPTH_NETHER else None
        if v is None:
            return 0
        return v.hud_height(self.screen, getattr(self.ui, "font_small", None))

    def _nf_draw_portal_overlay(self) -> None:
        """Violet, pulsing screen tint that deepens while you stand in a gate (Minecraft's nausea)."""
        t = getattr(self, "_nf_portal_t", 0.0)
        if t <= 0.0:
            return
        p = min(1.0, t / rules.PORTAL_CHARGE_TIME)
        sw, sh = self.screen.get_size()
        ov = getattr(self, "_nf_portal_surf", None)
        if ov is None or ov.get_size() != (sw, sh):
            ov = self._nf_portal_surf = pygame.Surface((sw, sh))
            ov.fill((110, 40, 190))
        pulse = 0.5 + 0.5 * math.sin(self._nf_clock * (5.0 + 6.0 * p))
        ov.set_alpha(int(215 * (p ** 1.4) * (0.78 + 0.22 * pulse)))
        self.screen.blit(ov, (0, 0))

    def _nf_draw_hud(self) -> None:
        self._nf_draw_portal_overlay()
        v = self._nf_find_vearn()
        if v is not None:
            v.draw_hud(self.screen, getattr(self.ui, "font_small", None))