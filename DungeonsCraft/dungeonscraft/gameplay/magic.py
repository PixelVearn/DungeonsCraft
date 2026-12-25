"""magic.py -- spell books (levels I-III): Space casts, spends melee energy, wears the book."""
from __future__ import annotations

import math
import random
from collections import Counter, namedtuple

import pygame

from dungeonscraft.entities.monster import PLAYER as PLAYER_TARGET
from dungeonscraft.netherfall.vearn import _Spells
from dungeonscraft.paths import ASSETS_DIR

# Five spell families, each with book levels I-III. Casting spends the same energy bar as
# a melee swing (player.energy, max 10). Level 1 keeps the plain id ("fire_tome"), so tomes
# in old saves still work; higher levels are "fire_tome_2" / "fire_tome_3".
Spell = namedtuple("Spell", "name level energy cooldown uses power colour ingredients kind")

# family: name, kind, colour, ingredients, energy, cooldown s, uses, power  (last four per level)
FAMILIES = {
    "fire_tome":   ("Fire Tome", "fire", (255, 120, 40), ("coal", "gold_ingot"),
                    (2.0, 2.5, 3.0), (0.8, 0.9, 1.0), (40, 60, 90), (5, 7, 8)),
    "heal_tome":   ("Healing Tome", "heal", (110, 230, 120), ("apple", "gold_ingot"),
                    (4.0, 4.5, 5.0), (3.0, 3.0, 3.0), (20, 30, 45), (4, 6, 8)),
    "frost_tome":  ("Frost Tome", "frost", (140, 210, 255), ("iron_ingot", "coal"),
                    (2.5, 3.0, 3.5), (1.8, 1.6, 1.4), (30, 45, 70), (2, 3, 4)),
    "storm_tome":  ("Storm Tome", "storm", (255, 240, 90), ("iron_ingot", "gold_ingot"),
                    (3.5, 4.0, 4.5), (1.8, 1.6, 1.4), (25, 40, 60), (7, 9, 11)),
    "shadow_tome": ("Shadow Tome", "shadow", (170, 100, 230), ("bone", "coal"),
                    (3.0, 3.5, 4.0), (1.4, 1.3, 1.2), (25, 40, 60), (6, 7, 8)),
}
NUMERALS = ("I", "II", "III")
ABILITIES = {
    "fire":   ("Fireball that explodes", "Bigger blast, burning ground", "Three fireballs at once"),
    "heal":   ("Restore health", "Holy burst pushes foes", "Wide burst + regeneration"),
    "frost":  ("3 freezing shards", "5 shards, longer freeze", "7 piercing shards"),
    "storm":  ("Homing orb, 1 chain", "Big orb, 2 chains", "4 chains + sky strikes"),
    "shadow": ("Draining bolt", "Pierces through enemies", "3 homing, piercing bolts"),
}


def tome_id(family: str, level: int) -> str:
    return family if level == 1 else f"{family}_{level}"


def family_of(tome: str) -> str:
    return tome if tome in FAMILIES else tome[:-2]


SPELLS = {}
for _family, (_name, _kind, _colour, _ing, _energy, _cool, _uses, _power) in FAMILIES.items():
    for _i in range(3):
        SPELLS[tome_id(_family, _i + 1)] = Spell(f"{_name} {NUMERALS[_i]}", _i + 1, _energy[_i], _cool[_i],
                                                 _uses[_i], _power[_i], _colour, _ing, _kind)

RANGE = 14         # tiles: fireball and storm orb reach
FROST_RANGE = 12.0 # tiles: frost shards reach

# projectile: speed (tiles/s), range (tiles)
FLIGHT = {"fire": (10.0, RANGE), "frost": (13.0, FROST_RANGE), "storm": (8.5, RANGE), "shadow": (9.0, RANGE)}
BLAST_TILES = (1.2, 1.8, 1.8)          # fireball explosion radius per level
FROST_SHARDS = (3, 5, 7)
FROST_SPREAD = tuple(math.radians(d) for d in (28, 48, 70))
FREEZE_S = (1.5, 2.5, 3.5)
CHAIN_JUMPS, CHAIN_TILES = (1, 2, 4), 3.0
NOVA = (None, (2.0, 2), (3.0, 4))      # healing burst per level: radius (tiles), damage
REGEN_S = 4.0                          # Healing III: +1 HP each second


def ingredients(tome: str) -> dict:
    """What the Enchanting Table takes to make `tome`: a Book for level I, the
    previous level's tome (plus more materials) for levels II and III."""
    spec, family = SPELLS[tome], family_of(tome)
    need = Counter({"book": 1} if spec.level == 1 else {tome_id(family, spec.level - 1): 1})
    for item in spec.ingredients:
        need[item] += (1, 3, 5)[spec.level - 1]
    if spec.level == 3:
        need["obsidian"] += 2
    return dict(need)


class Magic:
    def __init__(self, data: dict | None = None):
        self.cooldown = 0.0
        self.bolts: list[dict] = []      # projectiles in flight
        self.effects: list[dict] = []    # explosions, lightning arcs, rings
        self.zones: list[dict] = []      # burning ground
        self.sparks: list[list] = []     # [x, y, vx, vy, life, max life, colour, size]
        self.regen = [0.0, 0.0]          # Healing III: seconds left, time to next heart point
        self.time = 0.0
        self._scope = None               # (world, depth) the projectiles belong to

    def to_save(self) -> dict:
        return {}                        # nothing to keep: energy belongs to the player

    def update(self, dt: float, gp) -> None:
        self.time += dt
        self.cooldown = max(0.0, self.cooldown - dt)
        scope = (id(gp.world), gp.current_depth)
        if scope != self._scope:                 # stairs / portal: nothing follows you
            self._scope = scope
            self.bolts.clear(); self.effects.clear(); self.sparks.clear(); self.zones.clear()
        if self.regen[0] > 0:
            self.regen[0] -= dt
            self.regen[1] -= dt
            if self.regen[1] <= 0:
                self.regen[1] += 1.0
                gp.player.hp = min(gp.player.max_hp, gp.player.hp + 1)
        for z in self.zones:
            z["left"] -= dt
            z["tick"] -= dt
            if random.random() < 0.7:
                a, r = random.uniform(0, math.tau), random.random() ** 0.5 * z["radius"]
                self._spark(z["x"] + math.cos(a) * r, z["y"] + math.sin(a) * r, (255, 120, 30),
                            gp.tile_size, 1, 0.5, 0.5)
            if z["tick"] <= 0:
                z["tick"] += 0.6
                burn = {"kind": "fire", "damage": 1, "cast": {"struck": set()}}
                for m in _creatures(gp):
                    if math.dist(m.hurt_rect.center, (z["x"], z["y"])) <= z["radius"]:
                        self._strike(gp, m, burn, None)
        self.zones = [z for z in self.zones if z["left"] > 0]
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
        for z in self.zones:
            z["x"] += dx; z["y"] += dy
        for b in self.bolts:
            b["trail"] = [(x + dx, y + dy) for x, y in b["trail"]]

    def rescale(self, ratio: float) -> None:
        for b in self.bolts:
            for k in ("x", "y", "vx", "vy", "left"):
                b[k] *= ratio
        self.effects.clear(); self.sparks.clear(); self.zones.clear()
        for b in self.bolts:
            b["trail"] = []

    def _spark(self, x, y, colour, ts, count=1, speed=1.0, life=0.35):
        for _ in range(count):
            a, v = random.uniform(0, math.tau), random.uniform(0.2, 1.0) * speed * ts
            t = random.uniform(0.5, 1.0) * life
            self.sparks.append([x, y, math.cos(a) * v, math.sin(a) * v, t, t, colour,
                                max(2, ts // 12)])

    def _effect(self, kind, pts, colour, life, radius=0.0):
        self.effects.append({"kind": kind, "pts": pts, "colour": colour,
                             "left": life, "life": life, "radius": radius})

    def _shoot(self, gp, kind, origin, angle, damage, colour, cast, level, target=None, pierce=0):
        speed, reach = FLIGHT[kind]
        ts = gp.tile_size
        self.bolts.append({"kind": kind, "x": origin[0], "y": origin[1],
                           "vx": math.cos(angle) * speed * ts, "vy": math.sin(angle) * speed * ts,
                           "left": reach * ts, "damage": damage, "colour": colour, "level": level,
                           "cast": cast, "target": target, "pierce": pierce, "trail": [], "alive": True})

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
        b["trail"] = (b["trail"] + [(b["x"], b["y"])])[-(3 + 3 * b["level"]):]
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
                    if not b["pierce"]:
                        return self._impact(gp, b, m)
                    b["pierce"] -= 1                   # pierce: hurt it and fly on
                    self._pierce_hit(gp, b, m)
        b["left"] -= dist
        if b["kind"] == "fire":
            self._spark(b["x"], b["y"], random.choice(((255, 190, 60), (255, 90, 30))), ts, 2, 1.2)
        elif random.random() < 0.6:
            self._spark(b["x"], b["y"], b["colour"], ts, 1, 0.7, 0.25)
        if b["left"] <= 0.5:
            self._impact(gp, b, None)

    def _pierce_hit(self, gp, b, m) -> None:
        ts = gp.tile_size
        self._spark(*m.hurt_rect.center, b["colour"], ts, 10, 3.0)
        if not self._strike(gp, m, b, None):
            b["cast"]["struck"].add(m)
        elif b["kind"] == "frost":
            self._freeze(m, b["level"])
        elif b["kind"] == "shadow":
            self._drain(gp, b)

    def _freeze(self, m, level) -> None:
        if not m.is_dying() and not getattr(m, "is_boss", False):
            m.magic_frozen = FREEZE_S[level - 1]

    def _drain(self, gp, b) -> None:
        cast = b["cast"]
        heal = min(2 if b["level"] == 3 else 1, 4 - cast.get("drained", 0))   # at most 4 per cast
        cast["drained"] = cast.get("drained", 0) + heal
        gp.player.hp = min(gp.player.max_hp, gp.player.hp + heal)

    def _blast(self, gp, pos, radius, b, heading, hit=None) -> None:
        for m in _creatures(gp):
            if b["kind"] == "heal" and m in gp.sheep:      # the healing burst spares animals
                continue
            if (m is hit or math.dist(m.hurt_rect.center, pos) <= radius) and _clear(gp, pos, m.hurt_rect.center):
                away = pygame.Vector2(m.rect.center) - pygame.Vector2(pos)
                self._strike(gp, m, b, away if away.length_squared() else heading)

    def _impact(self, gp, b, hit) -> None:
        b["alive"] = False
        ts, pos, level = gp.tile_size, (b["x"], b["y"]), b["level"]
        heading = pygame.Vector2(b["vx"], b["vy"])
        if b["kind"] == "fire":
            radius = BLAST_TILES[level - 1] * ts
            self._effect("blast", [pos], b["colour"], 0.35 + 0.05 * level, radius)
            self._spark(*pos, (255, 160, 50), ts, 15 * level, 4.0 + level, 0.45)
            gp.sound.play_vearn("hellfire_impact", *pos, volume=0.7)
            self._blast(gp, pos, radius, b, heading, hit)
            if level >= 2:
                self.zones.append({"x": pos[0], "y": pos[1], "radius": ts * 1.1, "left": 2.0, "tick": 0.6})
        elif b["kind"] == "frost":
            self._spark(*pos, (210, 240, 255), ts, 6 + 4 * level, 3.0)
            if level >= 2:
                self._effect("ring", [pos], b["colour"], 0.25, ts * 0.7)
            if hit is not None and self._strike(gp, hit, b, None):
                self._freeze(hit, level)
        elif b["kind"] == "shadow":
            self._spark(*pos, b["colour"], ts, 12 + 6 * level, 3.5, 0.5)
            self._effect("ring", [pos], b["colour"], 0.3, ts * (0.6 + 0.3 * level))
            if hit is not None and self._strike(gp, hit, b, heading):
                self._drain(gp, b)
        else:
            self._spark(*pos, b["colour"], ts, 12 * level, 4.0)
            self._effect("ring", [pos], b["colour"], 0.25, ts * (0.8 + 0.3 * level))
            if level == 3:                                  # lightning from the sky
                self._effect("arc", [(pos[0], pos[1] - 6 * ts), pos], b["colour"], 0.35)
                self._blast(gp, pos, 1.3 * ts, b, heading, hit)
                if hit is not None:
                    self._chain(gp, b, hit)
            elif hit is not None and self._strike(gp, hit, b, heading):
                self._chain(gp, b, hit)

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
        return True

    def _chain(self, gp, b, source) -> None:
        damage = max(1, round(b["damage"] * 0.6))
        for _ in range(CHAIN_JUMPS[b["level"] - 1]):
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

    def cast(self, gp, item: str, offhand: bool = False) -> bool:
        spec = SPELLS[item]
        level, colour, kind, power = spec.level, spec.colour, spec.kind, spec.power
        player = gp.player
        if self.cooldown > 0:
            return False
        if kind == "heal" and player.hp >= player.max_hp and level == 1:
            _say(gp, "Already at full health")
            return False
        cost = spec.energy * (player.ENERGY_SWIM_ATTACK_MULT if player.swimming else 1.0)
        if not player.can_afford_energy(cost):      # flashes the energy icons, like a swing
            return False
        ts = gp.tile_size
        me = (float(player.aim_origin[0]), float(player.aim_origin[1]))
        mx, my = gp.input_manager.mouse_pos()
        aim = (mx + int(gp.camera.offset.x), my + int(gp.camera.offset.y))
        angle = math.atan2(aim[1] - me[1], aim[0] - me[0])
        self._scope = (id(gp.world), gp.current_depth)
        shot = {"struck": set()}                           # one cast hurts each creature once
        if level > 1:                                      # rune circle under the caster
            self._effect("rune", [me], colour, 0.45, ts * (0.5 + 0.2 * level))

        if kind == "heal":
            player.hp = min(player.max_hp, player.hp + power)
            self._effect("ring", [me], colour, 0.5, ts)
            self._spark(*me, colour, ts, 14 * level, 2.0, 0.6)
            if NOVA[level - 1]:
                tiles, damage = NOVA[level - 1]
                self._effect("ring", [me], (255, 240, 170), 0.45, tiles * ts)
                self._blast(gp, me, tiles * ts, {"kind": "heal", "damage": damage, "cast": shot},
                            pygame.Vector2(1, 0))
            if level == 3:
                self.regen = [REGEN_S, 1.0]
            gp.sound.play_spell("nature")
        elif kind == "fire":
            for off in ((0.0,) if level < 3 else (-0.28, 0.0, 0.28)):
                self._shoot(gp, kind, me, angle + off, power, colour, shot, level)
            gp.sound.play_vearn("hellfire_orb_launch", *me, volume=0.7)
        elif kind == "frost":
            count, spread = FROST_SHARDS[level - 1], FROST_SPREAD[level - 1]
            for i in range(count):
                off = spread * (i / (count - 1) - 0.5)
                self._shoot(gp, kind, me, angle + off, power, colour, shot, level,
                            pierce=2 if level == 3 else 0)
            gp.sound.play_spell("frost")
        else:
            prey = [m for m in _creatures(gp) if math.dist(m.hurt_rect.center, aim) <= 3 * ts]
            target = min(prey, key=lambda m: math.dist(m.hurt_rect.center, aim), default=None)
            if kind == "storm":
                self._shoot(gp, kind, me, angle, power, colour, shot, level, target)
                gp.sound.play_spell("holy")
            else:
                for off in ((0.0,) if level < 3 else (-0.5, 0.0, 0.5)):
                    self._shoot(gp, kind, me, angle + off, power, colour, shot, level,
                                target if level == 3 else None, pierce=(0, 2, 3)[level - 1])
                gp.sound.play_spell("shadow")

        player.spend_energy(cost)
        self.cooldown = spec.cooldown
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

        for z in self.zones:                              # burning ground
            pos = (z["x"] - ox, z["y"] - oy)
            flicker = 1 + 0.08 * math.sin(self.time * 18)
            _glow(screen, pos, z["radius"] * flicker, (110, 40, 0))
            pygame.draw.circle(screen, (255, 120, 30), pos, z["radius"] * flicker, 2)

        for b in self.bolts:                              # trails grow with the book level
            pts = [(tx - ox, ty - oy) for tx, ty in b["trail"]] + [(b["x"] - ox, b["y"] - oy)]
            for i in range(1, len(pts)):                  # thin at the tail, thick at the head
                width = ts * 0.035 * (1 + b["level"]) * i / len(pts)
                pygame.draw.line(screen, b["colour"], pts[i - 1], pts[i], max(1, round(width)))

        for x, y, _vx, _vy, left, life, colour, size in self.sparks:
            d = max(1, int(size * left / life))
            screen.fill(colour, (int(x) - ox - d // 2, int(y) - oy - d // 2, d, d))

        for b in self.bolts:
            x, y = b["x"] - ox, b["y"] - oy
            d = pygame.Vector2(b["vx"], b["vy"]).normalize()
            side = pygame.Vector2(-d.y, d.x)
            here = pygame.Vector2(x, y)
            k = 0.8 + 0.25 * (b["level"] - 1)              # bigger projectile each level
            if b["level"] == 3:
                _glow(screen, here, ts * 1.1, tuple(c // 4 for c in b["colour"]))
                for i in range(3):                         # orbiting motes
                    a = self.time * 12 + i * math.tau / 3
                    pygame.draw.circle(screen, (255, 255, 255), here + pygame.Vector2(math.cos(a), math.sin(a)) * ts * 0.34, max(1, ts // 20))
            if b["kind"] == "fire":
                _glow(screen, here, ts * 0.9, (120, 50, 10))
                img = _orb_facing(art["orb"][int(self.time * 14) % len(art["orb"])],
                                  math.atan2(d.y, d.x))
                img = pygame.transform.scale_by(img, k)
                screen.blit(img, img.get_rect(center=(int(x), int(y))))
            elif b["kind"] == "frost":
                _glow(screen, here, ts * k * 0.45, (30, 70, 120))
                pts = [here + d * ts * k * 0.35, here + side * ts * k * 0.11,
                       here - d * ts * k * 0.35, here - side * ts * k * 0.11]
                pygame.draw.polygon(screen, b["colour"], pts)
                pygame.draw.line(screen, (255, 255, 255), here - d * ts * k * 0.25, pts[0], 2)
            elif b["kind"] == "shadow":
                _glow(screen, here, ts * k * 0.7, (70, 20, 110))
                pygame.draw.circle(screen, b["colour"], here, ts * k * 0.2)
                pygame.draw.circle(screen, (15, 6, 25), here, ts * k * 0.12)
            else:
                _glow(screen, here, ts * k * 0.8, (100, 90, 30))
                for _ in range(3 + 2 * b["level"]):         # crackling arms
                    a = random.uniform(0, math.tau)
                    end = here + pygame.Vector2(math.cos(a), math.sin(a)) * ts * k * 0.5
                    _lightning(screen, here, end, b["colour"], ts * 0.12, 2)
                pygame.draw.circle(screen, (255, 255, 235), here, ts * k * 0.16)

        for fx in self.effects:
            t = 1 - fx["left"] / fx["life"]                  # 0 -> 1
            pts = [pygame.Vector2(x - ox, y - oy) for x, y in fx["pts"]]
            if fx["kind"] == "arc":
                _lightning(screen, pts[0], pts[1], fx["colour"], ts * 0.3, 4)
                _lightning(screen, pts[0], pts[1], (255, 255, 255), ts * 0.2, 2)
                continue
            r = fx["radius"] * (0.3 + 0.7 * t)
            if fx["kind"] == "rune":
                r = fx["radius"]
                width = 2
                pygame.draw.circle(screen, fx["colour"], pts[0], r, width)
                pygame.draw.circle(screen, fx["colour"], pts[0], r * 0.7, 1)
                star = [pts[0] + pygame.Vector2(r, 0).rotate(t * 180 + i * 144) for i in range(5)]
                pygame.draw.lines(screen, fx["colour"], True, star, 1)
                continue
            if fx["kind"] == "blast":
                _glow(screen, pts[0], fx["radius"] * 1.3, tuple(int(c * (1 - t) * 0.7) for c in fx["colour"]))
                img = art["impact"][min(len(art["impact"]) - 1, int(t * len(art["impact"])))]
                size = int(fx["radius"] * 2)
                img = pygame.transform.scale(img, (size, size))
                screen.blit(img, img.get_rect(center=(int(pts[0].x), int(pts[0].y))))
            pygame.draw.circle(screen, fx["colour"], pts[0], r, max(1, int(5 * (1 - t))))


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