"""
input_manager.py — DungeonsCraft
---------------------------------
Central input system:
  - Keyboard layout: QWERTY or AZERTY
  - Fully rebindable keys per action
  - Mouse: custom cursor, attack direction from mouse angle, LMB attack
  - Mouse hover/click for menu items

Keyboard layouts
----------------
QWERTY (default):  WASD move  SPACE attack  X interact  E inventory
AZERTY (French):   ZQSD move  SPACE attack  X interact  E inventory

The layout only changes the MOVEMENT keys. All other keys are layout-neutral
(they use the same physical position on both keyboards).

Rebinding
---------
Settings are saved in saves/settings.json under "keybindings".
Each binding is stored as a pygame key constant integer so it's portable.
"""
from __future__ import annotations

import math
import os
from pathlib import Path
from typing import Optional, TYPE_CHECKING

import pygame

if TYPE_CHECKING:
    from dungeonscraft.game.game_panel import GamePanel


# ── Layout presets ────────────────────────────────────────────────────────────
LAYOUT_QWERTY = "qwerty"
LAYOUT_AZERTY = "azerty"

_QWERTY_MOVE = {
    "up":    pygame.K_w,
    "down":  pygame.K_s,
    "left":  pygame.K_a,
    "right": pygame.K_d,
}
_AZERTY_MOVE = {
    "up":    pygame.K_z,
    "down":  pygame.K_s,
    "left":  pygame.K_q,
    "right": pygame.K_d,
}

# All rebindable actions with their default QWERTY key
DEFAULT_BINDINGS_QWERTY: dict[str, int] = {
    "move_up":    pygame.K_w,
    "move_down":  pygame.K_s,
    "move_left":  pygame.K_a,
    "move_right": pygame.K_d,
    "run":        pygame.K_LSHIFT,
    "attack":     "mouse_1",    # LMB = attack
    "interact":   "mouse_3",    # RMB = interact (chest/door) OR use held item
    "inventory":  pygame.K_e,
    "use_potion": pygame.K_f,   # quick-use potion (legacy)
    "pause":      pygame.K_p,
    "drop_item":  pygame.K_q,   # drop the currently held/selected item — Q is Minecraft's real default
    "village_standing": pygame.K_v,   # open the village-standing page (how each village sees you)
    "dismount":   pygame.K_LCTRL,    # get out of a minecart / bed (Minecraft's sneak-to-exit); RMB stays free
}

DEFAULT_BINDINGS_AZERTY: dict[str, int] = {
    **DEFAULT_BINDINGS_QWERTY,
    "move_up":   pygame.K_z,
    "move_left": pygame.K_q,
    "drop_item": pygame.K_a,   # A sits where Q is on QWERTY: same finger, same spot
}


def fit_to_layout(bindings: dict, layout: str) -> None:
    """Move layout-dependent keys to `layout`. Keys the player rebound to something else are kept."""
    new = DEFAULT_BINDINGS_AZERTY if layout == LAYOUT_AZERTY else DEFAULT_BINDINGS_QWERTY
    for action in ("move_up", "move_down", "move_left", "move_right", "drop_item"):
        presets = {DEFAULT_BINDINGS_QWERTY[action], DEFAULT_BINDINGS_AZERTY[action]}
        if action == "drop_item":
            presets.add(pygame.K_g)          # the old drop key
        if bindings.get(action) in presets:
            bindings[action] = new[action]


def detect_layout(scancode: int, key: int) -> Optional[str]:
    """Compare WHERE a key is (scancode) with the letter the system says it is (key)."""
    azerty = {(pygame.KSCAN_Q, pygame.K_a), (pygame.KSCAN_A, pygame.K_q), (pygame.KSCAN_W, pygame.K_z)}
    qwerty = {(pygame.KSCAN_Q, pygame.K_q), (pygame.KSCAN_A, pygame.K_a), (pygame.KSCAN_W, pygame.K_w)}
    if (scancode, key) in azerty:
        return LAYOUT_AZERTY
    if (scancode, key) in qwerty:
        return LAYOUT_QWERTY
    return None


# ── Angle → direction ─────────────────────────────────────────────────────────
def angle_to_dir(angle_deg: float) -> str:
    """
    Convert an angle (degrees, 0=right, CCW positive) to a cardinal direction.
    Used to set player facing from mouse position.

    Zones (45° each side of cardinal):
      right: -45..45
      up:     45..135   (pygame Y is inverted so "up" = negative dy)
      left:  135..225
      down:  225..315  (or -135..-45)
    """
    a = angle_deg % 360
    if a < 45 or a >= 315:
        return "right"
    elif a < 135:
        return "up"
    elif a < 225:
        return "left"
    else:
        return "down"


# ── Custom cursor ─────────────────────────────────────────────────────────────
# Menus and every other non-gameplay screen draw the cursor at a FIXED x4 (16px art -> 64px).
# Only the gameplay view follows the "display scale" setting (1..4): draw(..., scaled=True).
CURSOR_SCALE = 4


class GameCursor:
    """
    Loads Mouse_Cursor1.png from the objects folder and draws it at the
    real mouse position every frame.  Falls back to a simple arrow drawn
    with pygame primitives if the file is missing.
    """

    def __init__(self, objects_dir: Path, scale: int = CURSOR_SCALE):
        # `scale` = the display scale: used ONLY for the in-game cursor (draw(scaled=True)).
        self._img: Optional[pygame.Surface] = None          # fixed x4 (menus, everything else)
        self._hotspot = (0, 0)   # pixel offset from image top-left to the tip
        self._img_game: Optional[pygame.Surface] = None     # follows the display scale (gameplay)
        self._hotspot_game = (0, 0)
        self._scale = scale

        cursor_path = objects_dir / "Mouse_Cursor1.png"
        if cursor_path.exists():
            try:
                raw = pygame.image.load(str(cursor_path)).convert_alpha()
                src_w = raw.get_width()   # original pixels (16)
                src_h = raw.get_height()  # original pixels (16)
                dst_w = src_w * CURSOR_SCALE
                dst_h = src_h * CURSOR_SCALE
                self._img = pygame.transform.scale(raw, (dst_w, dst_h))
                # This is a crosshair — the aiming point is dead centre.
                # Centre of a 16x16 image = pixel 7 (0-based), scaled up.
                self._hotspot = (dst_w // 2, dst_h // 2)
                gs = max(1, int(scale))
                gw, gh = src_w * gs, src_h * gs
                self._img_game = (self._img if gs == CURSOR_SCALE
                                  else pygame.transform.scale(raw, (gw, gh)))
                self._hotspot_game = (gw // 2, gh // 2)
            except Exception as e:
                print(f"[Cursor] failed to load {cursor_path}: {e}")

        # Hide the system cursor — we draw our own
        pygame.mouse.set_visible(False)

    def draw(self, surface: pygame.Surface, scaled: bool = False):
        """scaled=True (gameplay view): size follows the display scale.  Default (menus and
        everything else): fixed x4."""
        mx, my = pygame.mouse.get_pos()
        if self._img:
            img, hot = ((self._img_game, self._hotspot_game) if scaled
                        else (self._img, self._hotspot))
            # Subtract the hotspot (the crosshair centre) so the click point lines up.
            surface.blit(img, (mx - hot[0], my - hot[1]))
        else:
            # Fallback arrow — tip is exactly at (mx, my)
            pts = [
                (mx,      my),        # tip  ← click point
                (mx,      my + 16),
                (mx + 4,  my + 11),
                (mx + 7,  my + 18),
                (mx + 9,  my + 17),
                (mx + 6,  my + 10),
                (mx + 13, my + 10),
            ]
            pygame.draw.polygon(surface, (240, 240, 240), pts)
            pygame.draw.polygon(surface, (0,   0,   0),   pts, 1)


# ── InputManager ─────────────────────────────────────────────────────────────
class InputManager:
    """
    Single source of truth for all player input.

    Usage (game_panel calls these every frame/event):
        input_mgr.process_event(event)      — feed pygame events
        dx, dy, running = input_mgr.movement()
        facing = input_mgr.mouse_facing(player_screen_pos)
        if input_mgr.attack_pressed():  ...
        input_mgr.draw_cursor(screen)   — last thing in _draw_frame
    """

    def __init__(self, settings_data: dict, objects_dir: Path, scale: int = 1):
        self._settings = settings_data   # live reference to settings dict
        self._scale    = scale
        self._objects_dir = objects_dir

        # Load bindings from settings (or use defaults)
        layout = settings_data.get("keyboard_layout", LAYOUT_QWERTY)
        saved  = settings_data.get("keybindings", {})

        defaults = (DEFAULT_BINDINGS_AZERTY
                    if layout == LAYOUT_AZERTY
                    else DEFAULT_BINDINGS_QWERTY)

        def _load_binding(v):
            """Load a binding: keep string mouse_N as-is, convert others to int."""
            if isinstance(v, str) and v.startswith("mouse_"):
                return v
            try:
                return int(v)
            except (TypeError, ValueError):
                return v

        self.bindings: dict = {**defaults, **{
            k: _load_binding(v) for k, v in saved.items() if k in defaults
        }}

        # ── Migrate stale saved bindings ──────────────────────────────────
        # If a saved binding was the OLD default for an action that has since
        # been reassigned, reset it to the new default so the controls screen
        # doesn't show wrong keys after an update.
        # Format: action -> set of old stale values that should be replaced
        _STALE = {
            # "interact" was K_x → now mouse_3 (RMB)
            "interact":   {pygame.K_x},
            # "use_potion" was K_1 (49) → now K_f
            "use_potion": {pygame.K_1},
        }
        for action, stale_vals in _STALE.items():
            if self.bindings.get(action) in stale_vals:
                self.bindings[action] = defaults[action]
        fit_to_layout(self.bindings, layout)   # also repairs saves where AZERTY still dropped on Q
        self.layout_notice: Optional[str] = None

        self.cursor = GameCursor(objects_dir, scale)

        # State flags consumed by game_panel
        self._attack_pressed   = False   # set by mouse LMB or space, cleared each frame
        self._interact_pressed  = False
        self._inventory_toggle  = False
        self._use_potion        = False
        self._pause_pressed     = False
        self._standing_toggle   = False
        self._dismount_pressed  = False
        self._drop_item_pressed = False
        self._drop_item_held    = False  # true for as long as the key is down (for repeat-while-held)
        self._scroll_delta      = 0      # mouse wheel: +1 scroll down, -1 scroll up
        self._hotbar_slot_keys  = []     # list of slot index from 1-9 key presses

        # Mouse position (screen coords)
        self._mouse_pos = (0, 0)

    # ── Public API ────────────────────────────────────────────────────

    def process_event(self, event: pygame.event.Event):
        """Feed a single pygame event. Call for every event in the loop."""
        if event.type == pygame.MOUSEMOTION:
            self._mouse_pos = event.pos

        elif event.type == pygame.MOUSEWHEEL:
            # Scroll down (y < 0) → next slot (+1); scroll up (y > 0) → prev slot (−1)
            self._scroll_delta += -event.y

        elif event.type == pygame.MOUSEBUTTONDOWN:
            mb = f"mouse_{event.button}"
            for action, binding in self.bindings.items():
                if binding == mb:
                    if action == "attack":     self._attack_pressed   = True
                    elif action == "interact": self._interact_pressed = True
                    elif action == "inventory":self._inventory_toggle = True
                    elif action == "use_potion":self._use_potion      = True
                    elif action == "pause":    self._pause_pressed    = True
                    elif action == "village_standing": self._standing_toggle = True
                    elif action == "dismount": self._dismount_pressed = True
                    elif action == "drop_item":
                        self._drop_item_pressed = True
                        self._drop_item_held    = True

        elif event.type == pygame.MOUSEBUTTONUP:
            mb = f"mouse_{event.button}"
            if self.bindings.get("drop_item") == mb:
                self._drop_item_held = False

        elif event.type == pygame.KEYDOWN:
            k = event.key
            # Auto-detect, until the player picks a layout in Settings. Runs BEFORE the
            # bindings are matched, so this very key press already uses the right keys.
            if not self._settings.get("layout_chosen", False):
                found = detect_layout(getattr(event, "scancode", 0), k)
                if found and found != self._settings.get("keyboard_layout", LAYOUT_QWERTY):
                    self.apply_layout(found)
                    self.layout_notice = (f"{found.upper()} keyboard detected: move with "
                                          + ("ZQSD, drop with A" if found == LAYOUT_AZERTY
                                             else "WASD, drop with Q"))
            # 1-9 keys → select hotbar slot directly
            _slot_keys = [pygame.K_1, pygame.K_2, pygame.K_3,
                          pygame.K_4, pygame.K_5, pygame.K_6,
                          pygame.K_7, pygame.K_8, pygame.K_9]
            if k in _slot_keys:
                self._hotbar_slot_keys.append(_slot_keys.index(k))
            for action, binding in self.bindings.items():
                if binding == k:
                    if action == "attack":     self._attack_pressed   = True
                    elif action == "interact": self._interact_pressed = True
                    elif action == "inventory":self._inventory_toggle = True
                    elif action == "use_potion":self._use_potion      = True
                    elif action == "pause":    self._pause_pressed    = True
                    elif action == "village_standing": self._standing_toggle = True
                    elif action == "dismount": self._dismount_pressed = True
                    elif action == "drop_item":
                        self._drop_item_pressed = True
                        self._drop_item_held    = True

        elif event.type == pygame.KEYUP:
            if self.bindings.get("drop_item") == event.key:
                self._drop_item_held = False

    def movement(self) -> tuple[int, int, bool]:
        """Return (dx, dy, running) from current keyboard state."""
        keys = pygame.key.get_pressed()
        dx = 0
        dy = 0
        if keys[self.bindings["move_left"]]  or keys[pygame.K_LEFT]:
            dx -= 1
        if keys[self.bindings["move_right"]] or keys[pygame.K_RIGHT]:
            dx += 1
        if keys[self.bindings["move_up"]]    or keys[pygame.K_UP]:
            dy -= 1
        if keys[self.bindings["move_down"]]  or keys[pygame.K_DOWN]:
            dy += 1
        running = keys[self.bindings["run"]]
        return dx, dy, bool(running)

    def mouse_facing(self, player_screen_center: tuple[int, int]) -> str:
        """
        Return the cardinal direction the player should face based on
        the angle from player center → mouse cursor (like Hades/Moonlighter).
        """
        mx, my = self._mouse_pos
        px, py = player_screen_center
        dx = mx - px
        dy = py - my     # invert Y: pygame Y increases downward
        if dx == 0 and dy == 0:
            return None   # mouse is exactly on player — don't change facing
        angle = math.degrees(math.atan2(dy, dx))
        return angle_to_dir(angle)

    def mouse_aim_angle(self, pivot: tuple[float, float]) -> Optional[float]:
        """
        Free aim: the exact angle (radians, SCREEN space: 0 = right, pi/2 = down) from `pivot`
        (the player's torso, in screen pixels) to the mouse cursor -- every direction, diagonals
        included. None when the cursor sits exactly on the pivot (keep the old aim).
        Use core.combat.facing_from_angle() to get the 4-way sprite direction from it.
        """
        dx = self._mouse_pos[0] - pivot[0]
        dy = self._mouse_pos[1] - pivot[1]
        if dx == 0 and dy == 0:
            return None
        return math.atan2(dy, dx)

    def mouse_pos(self) -> tuple[int, int]:
        return self._mouse_pos

    # ── Consume flags (read once then clear) ──────────────────────────

    def attack_held(self) -> bool:
        """Is the attack button (LMB, or whatever key it is rebound to) held down RIGHT NOW?
        Polled, not event-driven, so it can never get stuck "down" after a missed button-up.
        The bow uses it: hold to draw, let go to shoot."""
        b = self.bindings.get("attack")
        try:
            if isinstance(b, str) and b.startswith("mouse_"):
                idx = int(b.split("_", 1)[1]) - 1
                buttons = pygame.mouse.get_pressed(num_buttons=5)
                return 0 <= idx < len(buttons) and bool(buttons[idx])
            if b is not None:
                return bool(pygame.key.get_pressed()[b])
        except Exception:
            pass
        return False

    def consume_attack(self) -> bool:
        v = self._attack_pressed
        self._attack_pressed = False
        return v

    def consume_interact(self) -> bool:
        v = self._interact_pressed
        self._interact_pressed = False
        return v

    def consume_standing_toggle(self) -> bool:
        v = self._standing_toggle
        self._standing_toggle = False
        return v

    def consume_dismount(self) -> bool:
        v = self._dismount_pressed
        self._dismount_pressed = False
        return v

    def consume_inventory_toggle(self) -> bool:
        v = self._inventory_toggle
        self._inventory_toggle = False
        return v

    def consume_use_potion(self) -> bool:
        v = self._use_potion
        self._use_potion = False
        return v

    def consume_pause(self) -> bool:
        v = self._pause_pressed
        self._pause_pressed = False
        return v

    def consume_drop_item(self) -> bool:
        v = self._drop_item_pressed
        self._drop_item_pressed = False
        return v

    def is_drop_item_held(self) -> bool:
        """True for as long as the drop-item key/button is held down —
        used to repeat the drop action while held, not just once per
        press."""
        return self._drop_item_held


    def consume_scroll(self) -> int:
        """Returns accumulated scroll delta and resets it. +1=next, -1=prev."""
        v = self._scroll_delta
        self._scroll_delta = 0
        return v

    def consume_hotbar_slot_keys(self) -> list:
        """Returns list of slot indices pressed this frame (0-based) and clears."""
        v = list(self._hotbar_slot_keys)
        self._hotbar_slot_keys.clear()
        return v

    def draw_cursor(self, surface: pygame.Surface, scaled: bool = False):
        self.cursor.draw(surface, scaled)

    # ── Rebinding ─────────────────────────────────────────────────────

    def apply_layout(self, layout: str):
        """Switch movement and drop keys to the QWERTY or AZERTY preset."""
        fit_to_layout(self.bindings, layout)
        self._settings["keyboard_layout"] = layout
        self._save_bindings()

    def reset_bindings(self):
        """Reset every rebindable action back to the default for the current
        keyboard layout (QWERTY/AZERTY), without changing that layout."""
        layout = self._settings.get("keyboard_layout", LAYOUT_QWERTY)
        defaults = (DEFAULT_BINDINGS_AZERTY
                    if layout == LAYOUT_AZERTY
                    else DEFAULT_BINDINGS_QWERTY)
        self.bindings = dict(defaults)
        self._save_bindings()

    def rebind(self, action: str, new_binding):
        """
        Rebind an action to a keyboard key (int) or mouse button (str "mouse_N").
        new_binding is either a pygame key int or a string like "mouse_1".
        """
        if action not in self.bindings:
            return
        self.bindings[action] = new_binding
        self._save_bindings()

    def _save_bindings(self):
        # Mouse buttons stored as "mouse_N" strings, keyboard as ints
        self._settings["keybindings"] = {
            k: v for k, v in self.bindings.items()
        }

    def get_key_name(self, action: str) -> str:
        """Return a human-readable name for the key/button bound to action."""
        binding = self.bindings.get(action)
        if binding is None:
            return "?"
        if isinstance(binding, str) and binding.startswith("mouse_"):
            btn = binding.split("_")[1]
            names = {"1": "LMB", "2": "RMB", "3": "MMB",
                     "4": "Mouse 4", "5": "Mouse 5"}
            return names.get(btn, f"Mouse {btn}")
        try:
            name = pygame.key.name(int(binding))
            return name.upper() if len(name) == 1 else name.title()
        except Exception:
            return str(binding)

    def action_display_names(self) -> dict[str, str]:
        return {action: self.get_key_name(action)
                for action in self.bindings}