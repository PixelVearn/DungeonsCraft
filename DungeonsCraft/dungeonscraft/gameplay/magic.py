"""magic.py -- spell books: right click casts, costs energy, wears the book, earns magic XP."""
from __future__ import annotations

import math
import random

import pygame

from dungeonscraft.entities.monster import PLAYER as PLAYER_TARGET
from dungeonscraft.netherfall.vearn import _Spells
from dungeonscraft.paths import ASSETS_DIR

# item: name, unlock level, energy, cooldown s, uses, base power, colour, ingredients beside the book
SPELLS = {
    "fire_tome":  ("Fire Tome",    1, 25, 0.8, 40, 5, (255, 120, 40),  ("coal", "gold_ingot")),
    "heal_tome":  ("Healing Tome", 1, 40, 2.0, 20, 4, (110, 230, 120), ("apple", "gold_ingot")),
    "frost_tome": ("Frost Tome",   2, 35, 3.0, 30, 2, (140, 210, 255), ("iron_ingot", "coal")),
    "storm_tome": ("Storm Tome",   3, 50, 2.5, 25, 8, (255, 240, 90),  ("iron_ingot", "gold_ingot")),
    "shadow_tome": ("Shadow Tome", 4, 45, 2.0, 25, 7, (170, 100, 230), ("bone", "coal")),
}
MAX_LEVEL = 10
SHADOW_DRAIN = 2   # hit points a landed shadow bolt gives back
RANGE = 14         # tiles: fireball and storm orb reach
FROST_RANGE = 12.0 # tiles: frost shards reach
REGEN = 5.0        # energy per second

# projectile: speed (tiles/s), range (tiles)
FLIGHT = {"fire": (10.0, RANGE), "frost": (13.0, FROST_RANGE), "storm": (8.5, RANGE), "shadow": (9.0, RANGE)}
BLAST_TILES = 1.5            # fireball explosion radius
FROST_SHARDS = 5
FROST_SPREAD = math.radians(48)
FREEZE_S = 3.0
CHAIN_JUMPS, CHAIN_TILES = 2, 3.0


def ingredients(tome: str) -> dict:
    """What the Enchanting Table takes for one tome: a Book plus its two ingredients."""
    need = {"book": 1}
    for item in SPELLS[tome][7]:
        need[item] = need.get(item, 0) + 1
    return need


class Magic:
    def __init__(self, data: dict | None = None):
        data = data or {}
        self.level = int(data.get("level", 1))
        self.xp = int(data.get("xp", 0))
        self.energy = float(data.get("energy", self.max_energy))
        self.cooldown = 0.0
        self.bolts: list[dict] = []      # projectiles in flight
        self.effects: list[dict] = []    # explosions, lightning arcs, rings
        self.sparks: list[list] = []     # [x, y, vx, vy, life, max life, colour, size]
        self.time = 0.0
        self._scope = None               # (world, depth) the projectiles belong to

    def to_save(self) -> dict:
        return {"level": self.level, "xp": self.xp, "energy": round(self.energy, 1)}

    @property
    def max_energy(self) -> int:
        return 100 + 10 * (self.level - 1)

    @property
    def xp_needed(self) -> int:
        return 30 * self.level

    def update(self, dt: float, gp) -> None:
        self.time += dt
        self.cooldown = max(0.0, self.cooldown - dt)
        self.energy = min(self.max_energy, self.energy + REGEN * dt)
        scope = (id(gp.world), gp.current_depth)
        if scope != self._scope:                 # stairs / portal: nothing follows you
            self._scope = scope
            self.bolts.clear(); self.effects.clear(); self.sparks.clear()
        for b in self.bolts:
            self._fly(gp, b, dt)
        self.bolts = [b for b in self.bolts if b["alive"]]
        for fx in self.effects:
            fx["left"] -= dt
        self.effects = [fx for fx in self.effects if fx["left"] > 0]
        for p in self.sparks:
            p[0] += p[2] * dt
            p[1] += p[3] * dt
            p[4] -= dt
        self.sparks = [p for p in self.sparks if p[4] > 0]

    def shift(self, dx: float, dy: float) -> None:
        """The loaded map window slid: move everything with it."""
        for b in self.bolts:
            b["x"] += dx; b["y"] += dy
        for fx in self.effects:
            fx["pts"] = [(x + dx, y + dy) for x, y in fx["pts"]]
        for p in self.sparks:
            p[0] += dx; p[1] += dy

    def rescale(self, ratio: float) -> None:
        for b in self.bolts:
            for k in ("x", "y", "vx", "vy", "left"):
                b[k] *= ratio
        self.effects.clear(); self.sparks.clear()

    def _spark(self, x, y, colour, ts, count=1, speed=1.0, life=0.35):
        for _ in range(count):
            a, v = random.uniform(0, math.tau), random.uniform(0.2, 1.0) * speed * ts
            t = random.uniform(0.5, 1.0) * life
            self.sparks.append([x, y, math.cos(a) * v, math.sin(a) * v, t, t, colour,
                                max(2, ts // 12)])

    def _effect(self, kind, pts, colour, life, radius=0.0):
        self.effects.append({"kind": kind, "pts": pts, "colour": colour,
                             "left": life, "life": life, "radius": radius})

    def _shoot(self, gp, kind, origin, angle, damage, colour, cast, target=None):
        speed, reach = FLIGHT[kind]
        ts = gp.tile_size
        self.bolts.append({"kind": kind, "x": origin[0], "y": origin[1],
                           "vx": math.cos(angle) * speed * ts, "vy": math.sin(angle) * speed * ts,
                           "left": reach * ts, "damage": damage, "colour": colour,
                           "cast": cast, "target": target, "alive": True})

    def _fly(self, gp, b, dt) -> None:
        ts = gp.tile_size
        speed = math.hypot(b["vx"], b["vy"])
        t = b["target"]
        if t is not None and not t.is_dying():        # storm orb curves toward its prey
            want = math.atan2(t.hurt_rect.centery - b["y"], t.hurt_rect.centerx - b["x"])
            now = math.atan2(b["vy"], b["vx"])
            turn = (want - now + math.pi) % math.tau - math.pi
            now += max(-6.0 * dt, min(6.0 * dt, turn))
            b["vx"], b["vy"] = math.cos(now) * speed, math.sin(now) * speed
        dist = min(speed * dt, b["left"])
        steps = max(1, math.ceil(dist / (ts * 0.2)))     # small steps: never skips a wall or a mob
        creatures = _creatures(gp)
        for _ in range(steps):
            px, py = b["x"], b["y"]
            b["x"] += b["vx"] / speed * dist / steps
            b["y"] += b["vy"] / speed * dist / steps
            tip = pygame.Rect(0, 0, max(2, ts // 3), max(2, ts // 3))
            tip.center = (int(b["x"]), int(b["y"]))
            if gp._projectile_colliders(tip):
                b["x"], b["y"] = px, py               # burst on the near side of the wall
                return self._impact(gp, b, None)
            for m in creatures:
                if m not in b["cast"]["struck"] and tip.colliderect(m.hurt_rect):
                    return self._impact(gp, b, m)
        b["left"] -= dist
        if b["kind"] == "fire":
            self._spark(b["x"], b["y"], random.choice(((255, 190, 60), (255, 90, 30))), ts, 2, 1.2)
        elif random.random() < 0.6:
            self._spark(b["x"], b["y"], b["colour"], ts, 1, 0.7, 0.25)
        if b["left"] <= 0.5:
            self._impact(gp, b, None)

    def _impact(self, gp, b, hit) -> None:
        b["alive"] = False
        ts, pos = gp.tile_size, (b["x"], b["y"])
        heading = pygame.Vector2(b["vx"], b["vy"])
        if b["kind"] == "fire":
            radius = BLAST_TILES * ts
            self._effect("blast", [pos], b["colour"], 0.35, radius)
            self._spark(*pos, (255, 160, 50), ts, 30, 5.0, 0.45)
            gp.sound.play_vearn("hellfire_impact", *pos, volume=0.7)
            for m in _creatures(gp):
                if (m is hit or math.dist(m.hurt_rect.center, pos) <= radius) and _clear(gp, pos, m.hurt_rect.center):
                    away = pygame.Vector2(m.rect.center) - pygame.Vector2(pos)
                    self._strike(gp, m, b, away if away.length_squared() else heading)
        elif b["kind"] == "frost":
            self._spark(*pos, (210, 240, 255), ts, 10, 3.0)
            if hit is not None and self._strike(gp, hit, b, None):
                if not hit.is_dying() and not getattr(hit, "is_boss", False):
                    hit.magic_frozen = FREEZE_S
        elif b["kind"] == "shadow":
            self._spark(*pos, b["colour"], ts, 22, 3.5, 0.5)
            self._effect("ring", [pos], b["colour"], 0.3, ts)
            if hit is not None and self._strike(gp, hit, b, heading):
                gp.player.hp = min(gp.player.max_hp, gp.player.hp + SHADOW_DRAIN)
        else:
            self._spark(*pos, b["colour"], ts, 18, 4.0)
            self._effect("ring", [pos], b["colour"], 0.25, ts)
            if hit is not None and self._strike(gp, hit, b, heading):
                self._chain(gp, b, hit)

    def _chain(self, gp, b, source) -> None:
        damage = max(1, round(b["damage"] * 0.6))
        for _ in range(CHAIN_JUMPS):
            here = source.hurt_rect.center
            near = [m for m in _creatures(gp) if m not in b["cast"]["struck"]
                    and math.dist(m.hurt_rect.center, here) <= CHAIN_TILES * gp.tile_size
                    and _clear(gp, here, m.hurt_rect.center)]
            if not near:
                return
            source = min(near, key=lambda m: math.dist(m.hurt_rect.center, here))
            self._effect("arc", [here, source.hurt_rect.center], b["colour"], 0.3)
            self._spark(*source.hurt_rect.center, b["colour"], gp.tile_size, 10, 3.0)
            self._strike(gp, source, b, None, damage)

    def _strike(self, gp, m, b, push, damage=None) -> bool:
        """Hurt any creature: monster, villager, elf, boss or animal."""
        cast = b["cast"]
        if m in cast["struck"]:
            return False
        cast["struck"].add(m)
        if b["kind"] == "fire" and getattr(m, "fire_magic_immune", False):
            return False
        damage = b["damage"] if damage is None else damage
        animal = m in gp.sheep
        landed = m.take_damage(damage) if animal else m.take_damage(damage, attacker=PLAYER_TARGET)
        if not landed:
            return False
        if push is not None and push.length_squared():
            m.apply_knockback(push.normalize(), 4.0, 0.12)
        if animal:
            dx = (m.rect.centerx - gp.player.rect.centerx) / gp.tile_size
            dy = (m.rect.centery - gp.player.rect.centery) / gp.tile_size
            gp.sound.play_animal_hurt(m.SOUND_KIND, math.hypot(dx, dy), dx)
        else:
            gp.sound.play_at("hit", m.rect.centerx, m.rect.centery)
        self._gain(gp, 3 if cast["rewarded"] else 8)     # casting at nothing teaches nothing
        cast["rewarded"] = True
        return True

    def _gain(self, gp, amount: int) -> None:
        if self.level >= MAX_LEVEL:
            return
        self.xp += amount
        while self.level < MAX_LEVEL and self.xp >= self.xp_needed:
            self.xp -= self.xp_needed
            self.level += 1
            self.energy = self.max_energy
            _say(gp, f"Magic level {self.level}!")

    def cast(self, gp, item: str, offhand: bool = False) -> bool:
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
        me = gp.player.aim_origin
        me = (float(me[0]), float(me[1]))
        mx, my = gp.input_manager.mouse_pos()
        aim = (mx + int(gp.camera.offset.x), my + int(gp.camera.offset.y))
        angle = math.atan2(aim[1] - me[1], aim[0] - me[0])
        power *= 1 + 0.1 * (self.level - 1)
        self._scope = (id(gp.world), gp.current_depth)
        shot = {"struck": set(), "rewarded": False}      # one cast hurts each creature once

        if item == "heal_tome":
            if gp.player.hp >= gp.player.max_hp:
                _say(gp, "Already at full health")
                return False
            gp.player.hp = min(gp.player.max_hp, gp.player.hp + round(power))
            self._effect("ring", [me], colour, 0.5, ts)
            self._spark(*me, colour, ts, 20, 2.0, 0.6)
            gp.sound.play_spell("nature")
            self._gain(gp, 5)
        elif item == "fire_tome":
            self._shoot(gp, "fire", me, angle, round(power), colour, shot)
            gp.sound.play_vearn("hellfire_orb_launch", *me, volume=0.7)
        elif item == "frost_tome":
            for i in range(FROST_SHARDS):
                off = FROST_SPREAD * (i / (FROST_SHARDS - 1) - 0.5)
                self._shoot(gp, "frost", me, angle + off, round(power), colour, shot)
            gp.sound.play_spell("frost")
        elif item == "shadow_tome":
            self._shoot(gp, "shadow", me, angle, round(power), colour, shot)
            gp.sound.play_spell("shadow")
        else:
            prey = [m for m in _creatures(gp) if math.dist(m.hurt_rect.center, aim) <= 3 * ts]
            target = min(prey, key=lambda m: math.dist(m.hurt_rect.center, aim), default=None)
            self._shoot(gp, "storm", me, angle, round(power), colour, shot, target)
            gp.sound.play_spell("holy")

        self.energy -= cost
        self.cooldown = cooldown
        if offhand:
            gp._consume_offhand_tome_durability(item)
        else:
            gp._consume_tool_durability(gp._selected_slot)
        return True

    def draw_world(self, gp, screen) -> None:
        """Projectiles, explosions, lightning and ice, drawn in the world (under the HUD)."""
        ox, oy = int(gp.camera.offset.x), int(gp.camera.offset.y)
        ts = gp.tile_size
        art = _Spells.get(ASSETS_DIR / "boss" / "Vearn" / "Vearn_spells", ts)

        for m in _creatures(gp):
            if getattr(m, "magic_frozen", 0) > 0:          # encased in ice
                r = m.hurt_rect.move(-ox, -oy)
                ice = pygame.Surface(r.size, pygame.SRCALPHA)
                pygame.draw.rect(ice, (150, 215, 255, 90), ice.get_rect(), border_radius=ts // 6)
                pygame.draw.rect(ice, (230, 250, 255, 210), ice.get_rect(), 2, border_radius=ts // 6)
                screen.blit(ice, r)

        for x, y, _vx, _vy, left, life, colour, size in self.sparks:
            d = max(1, int(size * left / life))
            screen.fill(colour, (int(x) - ox - d // 2, int(y) - oy - d // 2, d, d))

        for b in self.bolts:
            x, y = b["x"] - ox, b["y"] - oy
            d = pygame.Vector2(b["vx"], b["vy"]).normalize()
            side = pygame.Vector2(-d.y, d.x)
            here = pygame.Vector2(x, y)
            if b["kind"] == "fire":
                _glow(screen, here, ts * 0.9, (120, 50, 10))
                img = _orb_facing(art["orb"][int(self.time * 14) % len(art["orb"])],
                                  math.atan2(d.y, d.x))
                screen.blit(img, img.get_rect(center=(int(x), int(y))))
            elif b["kind"] == "frost":
                _glow(screen, here, ts * 0.45, (30, 70, 120))
                pts = [here + d * ts * 0.35, here + side * ts * 0.11,
                       here - d * ts * 0.35, here - side * ts * 0.11]
                pygame.draw.polygon(screen, b["colour"], pts)
                pygame.draw.line(screen, (255, 255, 255), here - d * ts * 0.25, pts[0], 2)
            elif b["kind"] == "shadow":
                _glow(screen, here, ts * 0.7, (70, 20, 110))
                pygame.draw.circle(screen, b["colour"], here, ts * 0.2)
                pygame.draw.circle(screen, (15, 6, 25), here, ts * 0.12)
            else:
                _glow(screen, here, ts * 0.8, (100, 90, 30))
                for _ in range(5):                          # crackling arms
                    a = random.uniform(0, math.tau)
                    end = here + pygame.Vector2(math.cos(a), math.sin(a)) * ts * 0.5
                    _lightning(screen, here, end, b["colour"], ts * 0.12, 2)
                pygame.draw.circle(screen, (255, 255, 235), here, ts * 0.16)

        for fx in self.effects:
            t = 1 - fx["left"] / fx["life"]                  # 0 -> 1
            pts = [pygame.Vector2(x - ox, y - oy) for x, y in fx["pts"]]
            if fx["kind"] == "arc":
                _lightning(screen, pts[0], pts[1], fx["colour"], ts * 0.3, 4)
                _lightning(screen, pts[0], pts[1], (255, 255, 255), ts * 0.2, 2)
                continue
            r = fx["radius"] * (0.3 + 0.7 * t)
            if fx["kind"] == "blast":
                _glow(screen, pts[0], fx["radius"] * 1.3, tuple(int(c * (1 - t) * 0.7) for c in fx["colour"]))
                img = art["impact"][min(len(art["impact"]) - 1, int(t * len(art["impact"])))]
                size = int(fx["radius"] * 2)
                img = pygame.transform.scale(img, (size, size))
                screen.blit(img, img.get_rect(center=(int(pts[0].x), int(pts[0].y))))
            pygame.draw.circle(screen, fx["colour"], pts[0], r, max(1, int(5 * (1 - t))))

    def draw(self, gp, screen) -> None:
        """The HUD: tome gems, energy bar, level."""
        held = gp._held_item_name()
        offhand = gp.equipped.get("offhand")
        if held not in SPELLS and offhand in SPELLS:
            held = offhand
        if held not in SPELLS and self.energy >= self.max_energy:
            return
        x, y, w = 10, 10, 160
        pygame.draw.rect(screen, (24, 20, 32), (x - 6, y - 6, 280, 70), border_radius=4)
        pygame.draw.rect(screen, (20, 16, 30), (x, y, w, 14))
        pygame.draw.rect(screen, (90, 120, 255), (x, y, int(w * self.energy / self.max_energy), 14))
        xp = "MAX" if self.level >= MAX_LEVEL else f"{self.xp}/{self.xp_needed} XP"
        lines = [f"Energy {int(self.energy)}/{self.max_energy}", f"Magic Lv {self.level}  {xp}"]
        if held in SPELLS:
            lines.append(f"{SPELLS[held][0]}: {SPELLS[held][2]} energy, level {SPELLS[held][1]}")
        if held in SPELLS:      # the book you are casting from
            screen.blit(gp.ui._get_item_image(held), (x + w + 40, y - 2))
        for i, text in enumerate(lines):
            screen.blit(gp.ui.font_small.render(text, True, (235, 230, 255)), (x, y + 17 + i * 16))


def _creatures(gp) -> list:
    """Everything alive that magic can hit (villagers and bosses live in monsters)."""
    return [m for m in (*gp.monsters, *gp.sheep) if not m.is_dying() and not m.is_dead()]


_GLOWS: dict = {}
_ORB_ROT: dict = {}


def _orb_facing(img, heading: float):
    """The hellfire orb art points right (tail trails left); turn it to fly along `heading`.
    Snapped to 45-degree steps so the pixel art stays crisp, and cached per frame + direction."""
    steps = int(round(heading / (math.pi / 4))) % 8
    if steps == 0:
        return img
    key = (id(img), steps)
    out = _ORB_ROT.get(key)
    if out is None:
        out = _ORB_ROT[key] = pygame.transform.rotate(img, -steps * 45)
    return out


def _glow(screen, pos, radius, colour) -> None:
    """Soft additive light."""
    radius = max(2, int(radius))
    key = (radius, tuple(c // 8 * 8 for c in colour))
    img = _GLOWS.get(key)
    if img is None:
        img = _GLOWS[key] = pygame.Surface((radius * 2, radius * 2))
        for i in range(8, 0, -1):
            pygame.draw.circle(img, tuple(c * (9 - i) // 8 for c in key[1]), (radius, radius), radius * i // 8)
    screen.blit(img, (pos[0] - radius, pos[1] - radius), special_flags=pygame.BLEND_RGB_ADD)


def _lightning(screen, a, b, colour, jitter, width) -> None:
    a, b = pygame.Vector2(a), pygame.Vector2(b)
    pts = [a.lerp(b, i / 6) + (pygame.Vector2(random.uniform(-jitter, jitter), random.uniform(-jitter, jitter))
                               if 0 < i < 6 else pygame.Vector2()) for i in range(7)]
    pygame.draw.lines(screen, colour, False, pts, width)


def _clear(gp, a, b) -> bool:
    """No wall between a and b."""
    steps = max(1, int(math.dist(a, b) / (gp.tile_size * 0.2)))
    for i in range(1, steps):
        probe = pygame.Rect(int(a[0] + (b[0] - a[0]) * i / steps) - 1,
                            int(a[1] + (b[1] - a[1]) * i / steps) - 1, 2, 2)
        if gp._projectile_colliders(probe):
            return False
    return True


def _say(gp, text: str) -> None:
    gp.villages._push_toast(text, (200, 190, 255), key="magic", category="hints")