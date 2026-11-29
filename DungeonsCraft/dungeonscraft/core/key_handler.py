"""
Key Handler Module — updated for seed system.

Added: N key → new random seed + restart
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pygame

from dungeonscraft.world.doors import ALL_DOORS

if TYPE_CHECKING:
    from dungeonscraft.game.game_panel import GamePanel


class KeyAction:
    QUIT            = "quit"
    PAUSE           = "pause"
    RESTART         = "restart"
    NEW_SEED        = "new_seed"
    TOGGLE_INVENTORY = "toggle_inventory"
    USE_POTION      = "use_potion"
    ATTACK          = "attack"
    INTERACT        = "interact"


class KeyBindings:
    def __init__(self):
        self.quit_keys             = {pygame.K_ESCAPE}
        self.pause_keys            = {pygame.K_p}
        self.restart_keys          = {pygame.K_r}
        self.new_seed_keys         = {pygame.K_n}
        self.inventory_toggle_keys = {pygame.K_e}
        self.use_potion_keys       = {pygame.K_1}
        self.attack_keys           = {pygame.K_SPACE}
        self.interact_keys         = {pygame.K_x}
        self.move_up_keys          = {pygame.K_w, pygame.K_UP}
        self.move_down_keys        = {pygame.K_s, pygame.K_DOWN}
        self.move_left_keys        = {pygame.K_a, pygame.K_LEFT}
        self.move_right_keys       = {pygame.K_d, pygame.K_RIGHT}
        self.run_keys              = {pygame.K_LSHIFT, pygame.K_RSHIFT}

    def get_action_for_key(self, key: int) -> str | None:
        if key in self.quit_keys:             return KeyAction.QUIT
        if key in self.pause_keys:            return KeyAction.PAUSE
        if key in self.restart_keys:          return KeyAction.RESTART
        if key in self.new_seed_keys:         return KeyAction.NEW_SEED
        if key in self.inventory_toggle_keys: return KeyAction.TOGGLE_INVENTORY
        if key in self.use_potion_keys:       return KeyAction.USE_POTION
        if key in self.attack_keys:           return KeyAction.ATTACK
        if key in self.interact_keys:         return KeyAction.INTERACT
        return None


class KeyHandler:
    def __init__(self, game_panel: "GamePanel"):
        self.gp = game_panel
        self.bindings = KeyBindings()

    def handle_keydown(self, key: int) -> bool:
        action = self.bindings.get_action_for_key(key)
        if action is None:
            return False

        if action == KeyAction.QUIT:
            return "pause"   # ESC now opens pause/menu instead of quitting
        elif action == KeyAction.PAUSE:
            self._handle_pause()
        elif action == KeyAction.RESTART:
            self._handle_restart()
        elif action == KeyAction.NEW_SEED:
            self._handle_new_seed()
        elif action == KeyAction.TOGGLE_INVENTORY:
            self._handle_inventory_toggle()
        elif action == KeyAction.USE_POTION:
            self._handle_use_potion()
        elif action == KeyAction.ATTACK:
            self._handle_attack()
        elif action == KeyAction.INTERACT:
            self._handle_interact()
        return False

    def _handle_pause(self):
        if not self.gp.game_over:
            self.gp.paused = not self.gp.paused

    def _handle_restart(self):
        if self.gp.game_over:
            self.gp.respawn_after_death()

    def _handle_new_seed(self):
        """Generate a brand-new random seed and restart."""
        self.gp.new_seed_restart()

    def _handle_inventory_toggle(self):
        if self.gp.inventory_open:
            self.gp.inventory_open = False
        elif not self.gp.game_over and not self.gp.paused:
            self.gp.inventory_open = True
            self.gp.sound.play_open_inventory()

    def _handle_use_potion(self):
        """Legacy quick-use: find first potion in any slot and drink it."""
        gp = self.gp
        if gp.game_over or gp.paused:
            return
        if gp.player.hp <= 0:
            return
        from dungeonscraft.ui.ui import HOTBAR_SLOTS, INV_ROWS, INV_COLS
        total = HOTBAR_SLOTS + INV_ROWS * INV_COLS
        for i in range(total):
            if gp._slots[i] and gp._slots[i][0] == "potion":
                gp._drink_health_potion(i)
                return

    def _handle_attack(self):
        if self.gp.game_over or self.gp.paused or self.gp.inventory_open:
            return
        if self.gp.player.start_attack():
            self.gp.sound.play_swing()

    def _handle_interact(self):
        gp = self.gp
        if gp.game_over or gp.paused or gp.inventory_open or gp.chest_open:
            return
        # Closed chest → open chest UI
        chest = gp._adjacent_object_tile({"c"})
        if chest is not None:
            gp._open_chest(chest)
            return
        # Door interaction — no key needed, just toggle open/closed
        door = gp._adjacent_object_tile(set(ALL_DOORS))
        if door is not None:
            gp._toggle_door(door)

    def get_control_hints(self) -> dict[str, str]:
        return {
            "movement":  "WASD/Arrows move | Shift run",
            "actions":   "LMB attack | X interact | RMB use held item",
            "inventory": "E open/close | 1-9 select slot | Scroll wheel cycle",
            "system":    "P pause | R restart | N new seed | Esc menu",
        }

    def is_movement_key(self, key: int) -> bool:
        return (
            key in self.bindings.move_up_keys
            or key in self.bindings.move_down_keys
            or key in self.bindings.move_left_keys
            or key in self.bindings.move_right_keys
        )