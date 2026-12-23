"""magic.py -- spell books: right click casts, costs energy, wears the book, earns magic XP."""
from __future__ import annotations

import math
import random

import pygame

from dungeonscraft.entities.monster import PLAYER as PLAYER_TARGET, Monster

# item: name, unlock level, energy, cooldown s, uses, base power, colour, ingredients beside the book
SPELLS = {
    "fire_tome":  ("Fire Tome",    1, 25, 0.8, 40, 5, (255, 120, 40),  ("coal", "gold_ingot")),
    "heal_tome":  ("Healing Tome", 1, 40, 2.0, 20, 4, (110, 230, 120), ("apple", "gold_ingot")),
    "frost_tome": ("Frost Tome",   2, 35, 3.0, 30, 2, (140, 210, 255), ("iron_ingot", "coal")),
    "storm_tome": ("Storm Tome",   3, 50, 2.5, 25, 8, (255, 240, 90),  ("iron_ingot", "gold_ingot")),
}
MAX_LEVEL = 10
RANGE = 7          # tiles
REGEN = 5.0        # energy per second


class Magic:
    def __init__(self, data: dict | None = None):
        data = data or {}
        self.level = int(data.get("level", 1))
        self.xp = int(data.get("xp", 0))
        self.energy = float(data.get("energy", self.max_energy))
        self.cooldown = 0.0
        self.effects: list = []          # [time left, colour, kind, world points, radius]

    def to_save(self) -> dict:
        return {"level": self.level, "xp": self.xp, "energy": round(self.energy, 1)}

    @property
    def max_energy(self) -> int:
        return 100 + 10 * (self.level - 1)

    @property
    def xp_needed(self) -> int:
        return 30 * self.level

    def update(self, dt: float) -> None:
        self.cooldown = max(0.0, self.cooldown - dt)
        self.energy = min(self.max_energy, self.energy + REGEN * dt)
        for fx in self.effects:
            fx[0] -= dt
        self.effects = [fx for fx in self.effects if fx[0] > 0]

    def _gain(self, gp, amount: int) -> None:
        if self.level >= MAX_LEVEL:
            return
        self.xp += amount
        while self.level < MAX_LEVEL and self.xp >= self.xp_needed:
            self.xp -= self.xp_needed
            self.level += 1
            self.energy = self.max_energy
            _say(gp, f"Magic level {self.level}!")

    def cast(self, gp, item: str) -> bool:
        _name, need, cost, cooldown, _uses, power, colour, _ing = SPELLS[item]
        if self.cooldown > 0:
            return False
        if self.level < need:
            _say(gp, f"Needs magic level {need}")
            return False
        if self.energy < cost:
            _say(gp, "Not enough energy")
            return False
        ts = gp.tile_size
        me = gp.player.rect.center
        mx, my = gp.input_manager.mouse_pos()
        aim = (mx + int(gp.camera.offset.x), my + int(gp.camera.offset.y))
        d = math.dist(me, aim)
        if d > RANGE * ts:
            aim = tuple(a + (b - a) * RANGE * ts / d for a, b in zip(me, aim))
        power *= 1 + 0.1 * (self.level - 1)
        hits = 0

        if item == "heal_tome":
            if gp.player.hp >= gp.player.max_hp:
                _say(gp, "Already at full health")
                return False
            gp.player.hp = min(gp.player.max_hp, gp.player.hp + round(power))
            self.effects.append([0.5, colour, "ring", [me], ts])
        else:
            if item == "fire_tome":            # blast where you aim (stops at walls)
                aim = _wall_stop(gp, me, aim)
                centre, radius = aim, 1.5 * ts
                self.effects.append([0.25, colour, "bolt", [me, aim], 0])
            elif item == "frost_tome":         # ring around you, holds monsters still
                centre, radius = me, 3 * ts
            else:                              # storm: the monster nearest the aim point
                centre, radius = aim, 2 * ts
            targets = [m for m in gp.monsters
                       if math.dist(m.rect.center, centre) <= radius
                       and math.dist(_wall_stop(gp, centre, m.rect.center), m.rect.center) < 1]
            if item == "storm_tome":
                targets = sorted(targets, key=lambda m: math.dist(m.rect.center, aim))[:1]
                if not targets:
                    _say(gp, "Aim at a monster")
                    return False
                self.effects.append([0.3, colour, "bolt", [me, targets[0].rect.center], 0])
            else:
                self.effects.append([0.4, colour, "ring", [centre], radius])
            for m in targets:
                if item == "frost_tome":
                    m.magic_frozen = 3.0
                if m.take_damage(round(power), attacker=PLAYER_TARGET):
                    hits += 1
                    gp.sound.play_at("hit", m.rect.centerx, m.rect.centery)

        self.energy -= cost
        self.cooldown = cooldown
        gp._consume_tool_durability(gp._selected_slot)
        # healing counts as a success; an attack that hits nothing teaches nothing
        if item == "heal_tome" or hits:
            self._gain(gp, 5 + 3 * hits)
        return True

    def draw(self, gp, screen) -> None:
        ox, oy = int(gp.camera.offset.x), int(gp.camera.offset.y)
        for left, colour, kind, pts, radius in self.effects:
            pts = [(x - ox, y - oy) for x, y in pts]
            if kind == "ring":
                pygame.draw.circle(screen, colour, pts[0], int(radius * (1 - left)), 3)
            else:
                (ax, ay), (bx, by) = pts
                path = [(ax + (bx - ax) * i / 6 + random.randint(-6, 6) * (0 < i < 6),
                         ay + (by - ay) * i / 6 + random.randint(-6, 6) * (0 < i < 6))
                        for i in range(7)]
                pygame.draw.lines(screen, colour, False, path, 4)

        # coloured gem on each tome in the hotbar (they share the book sprite)
        for rect, slot in zip(gp.ui.hotbar_rects(*screen.get_size()), gp._slots):
            if slot and slot[0] in SPELLS:
                pygame.draw.circle(screen, SPELLS[slot[0]][6], (rect.right - 8, rect.top + 8), 5)

        held = gp._held_item_name()
        if held not in SPELLS and self.energy >= self.max_energy:
            return
        x, y, w = 10, 10, 160
        pygame.draw.rect(screen, (24, 20, 32), (x - 6, y - 6, 250, 70), border_radius=4)
        pygame.draw.rect(screen, (20, 16, 30), (x, y, w, 14))
        pygame.draw.rect(screen, (90, 120, 255), (x, y, int(w * self.energy / self.max_energy), 14))
        xp = "MAX" if self.level >= MAX_LEVEL else f"{self.xp}/{self.xp_needed} XP"
        lines = [f"Energy {int(self.energy)}/{self.max_energy}", f"Magic Lv {self.level}  {xp}"]
        if held in SPELLS:
            lines.append(f"{SPELLS[held][0]}: {SPELLS[held][2]} energy, level {SPELLS[held][1]}")
        for i, text in enumerate(lines):
            screen.blit(gp.ui.font_small.render(text, True, (235, 230, 255)), (x, y + 17 + i * 16))


def _wall_stop(gp, a, b):
    """The furthest point from a toward b before something solid."""
    steps = max(1, int(math.dist(a, b) / 8))
    last = a
    for i in range(1, steps + 1):
        p = (a[0] + (b[0] - a[0]) * i / steps, a[1] + (b[1] - a[1]) * i / steps)
        probe = pygame.Rect(int(p[0]) - 1, int(p[1]) - 1, 2, 2)
        if any(r.colliderect(probe) for r in gp.world.colliders_for_rect(probe)):
            return last
        last = p
    return last


def _say(gp, text: str) -> None:
    gp.villages._push_toast(text, (200, 190, 255), key="magic", category="hints")
