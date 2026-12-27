"""magic.py -- spell books (levels I-III): Space casts, spends melee energy, wears the book.
The sprites live in assets/spells/<family>/."""
from __future__ import annotations

import math
import random
from collections import Counter, namedtuple

import pygame

from dungeonscraft.entities.monster import PLAYER as PLAYER_TARGET
from dungeonscraft.core import combat
from dungeonscraft.paths import ASSETS_DIR

# Seven spell families, each with book levels I-III. Casting spends the same energy bar as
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
                    (3.0, 3.5, 4.0), (6.0, 4.0, 9.0), (25, 40, 60), (0, 0, 0)),
    "light_tome":  ("Light Tome", "light", (255, 228, 150), ("gold_ingot", "bone"),
                    (3.0, 3.5, 4.0), (1.4, 1.3, 1.2), (25, 40, 60), (5, 7, 9)),
    "arcane_tome": ("Arcane Tome", "arcane", (176, 138, 208), ("iron_ingot", "bone"),
                    (3.0, 3.5, 4.0), (3.0, 3.0, 3.0), (20, 30, 45), (3, 4, 5)),
}
NUMERALS = ("I", "II", "III")
ABILITIES = {
    "fire":   ("Fireball that explodes", "Bigger fireball and blast", "Three hellfire orbs at once"),
    "heal":   ("Restore health", "Healing burst pushes foes", "Wide burst + regeneration"),
    "frost":  ("Ice spikes freeze a spot", "Crystal cluster, longer freeze", "Wide glacier crown"),
    "storm":  ("Lightning strike, 1 chain", "Twin strike, 2 chains", "Tempest cloud, 4 chains"),
    "shadow": ("Veil: turn unseen", "Step through the shadows", "Decoy that draws foes"),
    "light":  ("Crescent flash", "Piercing crescent blade", "Moonrise: wide burst"),
    "arcane": ("2 guarding crystals", "4 guarding crystals", "6 guarding crystals"),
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

RANGE = 14         # tiles: fireball reach
CAST_TILES = 8.0   # tiles: how far frost / storm / light can be placed
# projectile: speed (tiles/s), range (tiles)
FLIGHT = {"fire": (10.0, RANGE), "light": (11.0, 12)}
BLAST_TILES = (1.2, 1.8, 1.8)          # fireball explosion radius per level
FROST_RADIUS = (0.7, 1.0, 1.5)
FREEZE_S = (1.5, 2.5, 3.5)
STORM_RADIUS = (0.8, 0.9, 1.4)
CHAIN_JUMPS, CHAIN_TILES = (1, 2, 4), 3.0
NOVA = (None, (2.0, 2), (3.0, 4))      # healing burst per level: radius (tiles), damage
REGEN_S = 4.0                          # Healing III: +1 HP each second
VEIL_S = 4.0                           # Shadow I: seconds unseen
STEP_TILES = 4.0                       # Shadow II: dash length
DECOY_S, DECOY_TILES = 5.0, 10.0       # Shadow III: lifetime, how far foes notice it
ORBIT_S = 8.0                          # Arcane: seconds the crystals last
ORBIT_PX = (12, 17, 24)                # crystal orbit radius in art pixels, per level
ORBIT_REHIT_S = 0.8

# name -> (folder, frames, ground row in the art; None = centred on the position)
ART = {
    "fire1_fly": ("fire", 4, None), "fire1_impact": ("fire", 4, None),
    "fire2_fly": ("fire", 4, None), "fire2_impact": ("fire", 4, None),
    "fire3_fly": ("fire", 4, None), "fire3_impact": ("fire", 4, None),
    "frost1_spikes": ("frost", 9, 20), "frost2_cluster": ("frost", 11, 26), "frost3_crown": ("frost", 14, 34),
    "storm1_strike": ("storm", 8, 34), "storm2_fork": ("storm", 10, 41), "storm3_tempest": ("storm", 16, 48),
    "heal1_back": ("heal", 12, 30), "heal1_front": ("heal", 12, 30),
    "heal2_back": ("heal", 14, 38), "heal2_front": ("heal", 14, 38),
    "heal3_back": ("heal", 16, 54), "heal3_front": ("heal", 16, 54),
    "shadow1_veil": ("shadow", 12, 27), "shadow2_step": ("shadow", 12, 27), "shadow3_decoy": ("shadow", 16, 27),
    "light1_flash": ("light", 10, None), "light2_crescent": ("light", 8, None),
    "light3_moonrise": ("light", 16, 54),
    **{f"arcane{n}_{side}": ("arcane", 8, None) for n in (1, 2, 3) for side in ("back", "front")},
}
# Veil and decoy show the player's shape, so they have a set per facing ("down" has no suffix).
FACING_ART = ("shadow1_veil", "shadow3_decoy")
ART.update({f"{n}_{d}": ART[n] for n in FACING_ART for d in ("up", "left", "right")})
_FRAMES: dict = {}


def facing_art(name: str, direction: str) -> str:
    return name if direction == "down" else f"{name}_{direction}"


def frames(name: str, tile_size: int) -> list:
    """The animation's frames, scaled so one art pixel matches the world's (16 art px = a tile)."""
    key = (name, tile_size)
    if key not in _FRAMES:
        folder, count, _ = ART[name]
        out = []
        for i in range(1, count + 1):
            img = pygame.image.load(str(ASSETS_DIR / "spells" / folder / f"{name}_{i}.png"))
            if pygame.display.get_surface() is not None:
                img = img.convert_alpha()
            out.append(pygame.transform.scale(
                img, (img.get_width() * tile_size // 16, img.get_height() * tile_size // 16)))
        _FRAMES[key] = out
    return _FRAMES[key]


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
        self.anims: list[dict] = []      # one-shot sprite animations
        self.events: list[list] = []     # [seconds left, callback(gp)] : delayed hits
        self.arcs: list[dict] = []       # chain lightning
        self.orbit: dict | None = None   # Arcane crystals around the player
        self.decoy: dict | None = None   # Shadow III
        self.regen = [0.0, 0.0]          # Healing III: seconds left, time to next heart point
        self.time = 0.0
        self._scope = None               # (world, depth) the effects belong to

    def to_save(self) -> dict:
        return {}                        # nothing to keep: energy belongs to the player

    def _clear_world(self) -> None:
        self.bolts.clear(); self.anims.clear(); self.events.clear(); self.arcs.clear()
        self.orbit = self.decoy = None

    def update(self, dt: float, gp) -> None:
        self.time += dt
        self.cooldown = max(0.0, self.cooldown - dt)
        scope = (id(gp.world), gp.current_depth)
        if scope != self._scope:                 # stairs / portal: nothing follows you
            self._scope = scope
            self._clear_world()
        if gp.player.dying:
            self.orbit = self.decoy = None
            self.regen = [0.0, 0.0]
        if self.regen[0] > 0:
            self.regen[0] -= dt
            self.regen[1] -= dt
            if self.regen[1] <= 0:
                self.regen[1] += 1.0
                gp.player.hp = min(gp.player.max_hp, gp.player.hp + 1)
        for b in self.bolts:
            self._fly(gp, b, dt)
        self.bolts = [b for b in self.bolts if b["alive"]]
        for e in self.events:
            e[0] -= dt
        due = [e for e in self.events if e[0] <= 0]
        self.events = [e for e in self.events if e[0] > 0]
        for _left, hit in due:
            hit(gp)
        for a in self.anims:
            a["t"] += dt
        self.anims = [a for a in self.anims if a["t"] * a["fps"] < ART[a["name"]][1]]
        for arc in self.arcs:
            arc["left"] -= dt
        self.arcs = [arc for arc in self.arcs if arc["left"] > 0]
        if self.decoy is not None:
            self.decoy["t"] += dt
            if self.decoy["t"] >= DECOY_S:
                self.decoy = None
        if self.orbit is not None:
            self._tick_orbit(gp, dt)

    def shift(self, dx: float, dy: float) -> None:
        """The loaded map window slid: move everything with it."""
        for thing in (*self.bolts, *self.anims):
            thing["x"] += dx; thing["y"] += dy
        if self.decoy is not None:
            self.decoy["x"] += dx; self.decoy["y"] += dy
        for arc in self.arcs:
            arc["pts"] = [(x + dx, y + dy) for x, y in arc["pts"]]
        for _left, hit in self.events:
            spot = getattr(hit, "spot", None)
            if spot is not None:
                spot[0] += dx; spot[1] += dy

    def rescale(self, ratio: float) -> None:
        for b in self.bolts:
            for k in ("x", "y", "vx", "vy", "left"):
                b[k] *= ratio
        self.anims.clear(); self.events.clear(); self.arcs.clear()
        self.decoy = None

    # ── helpers ──────────────────────────────────────────────────────────────
    def _play(self, name, x, y, fps, follow=False) -> None:
        self.anims.append({"name": name, "x": x, "y": y, "t": 0.0, "fps": fps, "follow": follow})

    def _later(self, seconds, spot, fn) -> None:
        def hit(gp):
            fn(gp, (spot[0], spot[1]))
        hit.spot = spot                  # shift() moves it with the map
        self.events.append([seconds, hit])

    def _shoot(self, gp, kind, origin, angle, damage, cast, level, pierce=0):
        speed, reach = FLIGHT[kind]
        ts = gp.tile_size
        self.bolts.append({"kind": kind, "x": origin[0], "y": origin[1],
                           "vx": math.cos(angle) * speed * ts, "vy": math.sin(angle) * speed * ts,
                           "left": reach * ts, "damage": damage, "level": level,
                           "cast": cast, "pierce": pierce, "alive": True})

    def _fly(self, gp, b, dt) -> None:
        ts = gp.tile_size
        speed = math.hypot(b["vx"], b["vy"])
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
                    self._strike(gp, m, b, None)
                    b["cast"]["struck"].add(m)
        b["left"] -= dist
        if b["left"] <= 0.5:
            self._impact(gp, b, None)

    def _impact(self, gp, b, hit) -> None:
        b["alive"] = False
        ts, pos = gp.tile_size, (b["x"], b["y"])
        heading = pygame.Vector2(b["vx"], b["vy"])
        if b["kind"] == "fire":
            self._play(f"fire{b['level']}_impact", *pos, 12)
            gp.sound.play_vearn("hellfire_impact", *pos, volume=0.7)
            self._blast(gp, pos, BLAST_TILES[b["level"] - 1] * ts, b, heading, hit)
        else:
            self._play("light1_flash", *pos, 18)
            if hit is not None:
                self._strike(gp, hit, b, heading)

    def _blast(self, gp, pos, radius, b, heading, hit=None) -> list:
        """Hurt everything within `radius` that no wall shields. Returns who was hurt."""
        hurt = []
        for m in _creatures(gp):
            if b["kind"] == "heal" and m in gp.sheep:      # the healing burst spares animals
                continue
            if (m is hit or math.dist(m.hurt_rect.center, pos) <= radius) and _clear(gp, pos, m.hurt_rect.center):
                away = pygame.Vector2(m.rect.center) - pygame.Vector2(pos)
                if self._strike(gp, m, b, away if away.length_squared() else heading):
                    hurt.append(m)
        return hurt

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
            self.arcs.append({"pts": [here, source.hurt_rect.center], "left": 0.25})
            self._strike(gp, source, b, None, damage)

    # ── spells placed on the ground ──────────────────────────────────────────
    def _target_point(self, gp, me, aim):
        """The mouse point, pulled back to the casting range and to the near side of a wall."""
        ts = gp.tile_size
        step = pygame.Vector2(aim) - pygame.Vector2(me)
        if step.length() > CAST_TILES * ts:
            step.scale_to_length(CAST_TILES * ts)
        spot = pygame.Vector2(me)
        n = max(1, int(step.length() / (ts * 0.2)))
        for i in range(1, n + 1):
            probe = pygame.Vector2(me) + step * (i / n)
            if gp._projectile_colliders(pygame.Rect(int(probe.x) - 1, int(probe.y) - 1, 2, 2)):
                break
            spot = probe
        return [spot.x, spot.y]

    def _frost(self, gp, spot, b) -> None:
        level = b["level"]
        self._play(("frost1_spikes", "frost2_cluster", "frost3_crown")[level - 1], *spot, 14)

        def erupt(gp, pos):
            for m in self._blast(gp, pos, FROST_RADIUS[level - 1] * gp.tile_size, b, pygame.Vector2(0, -1)):
                if not m.is_dying() and not getattr(m, "is_boss", False):
                    m.magic_frozen = FREEZE_S[level - 1]
        self._later(0.14, list(spot), erupt)

    def _storm(self, gp, spot, b) -> None:
        level, ts = b["level"], gp.tile_size
        name, fps, when = (("storm1_strike", 14, (0.14,)), ("storm2_fork", 14, (0.14, 0.21)),
                           ("storm3_tempest", 12, (0.25, 0.5, 0.75, 0.92)))[level - 1]
        self._play(name, *spot, fps)
        chained = []                                   # one chain per cast
        for i, delay in enumerate(when):
            side = (-0.5, 0.5)[i] * ts if level == 2 else 0.0

            def strike(gp, pos):
                hurt = self._blast(gp, pos, STORM_RADIUS[level - 1] * gp.tile_size, b, pygame.Vector2(0, 1))
                if hurt and not chained:
                    chained.append(True)
                    self._chain(gp, b, hurt[0])
            self._later(delay, [spot[0] + side, spot[1]], strike)

    def _light(self, gp, spot, b) -> None:
        if b["level"] == 1:
            name, fps, delay, radius = "light1_flash", 14, 0.14, 1.0
        else:
            name, fps, delay, radius = "light3_moonrise", 13, 0.46, 2.0
        self._play(name, *spot, fps)
        self._later(delay, list(spot),
                    lambda gp, pos: self._blast(gp, pos, radius * gp.tile_size, b, pygame.Vector2(0, -1)))

    # ── shadow: no damage ────────────────────────────────────────────────────
    def _shadow(self, gp, level, angle, aim) -> bool:
        player, ts = gp.player, gp.tile_size
        feet = _feet(gp)
        facing = combat.facing_from_angle(angle)     # the way this cast turns the player
        if level == 1:
            gp._effects["invis"] = max(VEIL_S, gp._effects.get("invis", 0.0))
            self._play("shadow1_veil", *feet, 12, follow=True)
        elif level == 2:
            if player.riding:
                return False
            reach = min(STEP_TILES * ts, math.dist(player.aim_origin, aim))
            before = pygame.Vector2(player.rect.center)
            player.sweep_move(pygame.Vector2(math.cos(angle), math.sin(angle)) * reach,
                              gp.world.colliders_for_rect)
            if before.distance_to(player.rect.center) < ts * 0.5:
                return False
            after = _feet(gp)
            self._play(facing_art("shadow1_veil", facing), *feet, 20)
            self._play(facing_art("shadow1_veil", facing), *after, 20)
        else:
            self.decoy = {"x": feet[0], "y": feet[1], "t": 0.0, "facing": facing, "w": player.rect.w, "h": player.rect.h}
        return True

    def lure(self, gp, m, player_rect):
        """Where monster `m` believes the player is: the decoy, if one is near it."""
        d = self.decoy
        if (d is None or getattr(m, "is_boss", False) or getattr(m, "is_villager", False)
                or math.dist(m.rect.center, (d["x"], d["y"])) > DECOY_TILES * gp.tile_size):
            return player_rect
        rect = pygame.Rect(0, 0, d["w"], d["h"])
        rect.midbottom = (int(d["x"]), int(d["y"] + 2 * gp.tile_size / 16))
        return rect

    # ── arcane crystals ──────────────────────────────────────────────────────
    def _tick_orbit(self, gp, dt) -> None:
        o = self.orbit
        o["left"] -= dt
        if o["left"] <= 0:
            self.orbit = None
            return
        ts = gp.tile_size
        here = pygame.Vector2(gp.player.rect.center)
        reach = (ORBIT_PX[o["level"] - 1] / 16 + 0.3) * ts
        o["wait"] = {m: t - dt for m, t in o["wait"].items() if t > dt}
        for m in _creatures(gp):
            if m in o["wait"] or m in gp.sheep or getattr(m, "is_villager", False):
                continue                       # guards against foes only, never bystanders
            if here.distance_to(m.hurt_rect.center) <= reach and _clear(gp, here, m.hurt_rect.center):
                o["wait"][m] = ORBIT_REHIT_S
                b = {"kind": "arcane", "damage": o["damage"], "cast": {"struck": set()}}
                self._strike(gp, m, b, pygame.Vector2(m.rect.center) - here)

    def cast(self, gp, item: str, offhand: bool = False) -> bool:
        spec = SPELLS[item]
        level, kind, power = spec.level, spec.kind, spec.power
        player = gp.player
        if self.cooldown > 0 or not player.can_cast():     # never on top of a swing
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
        b = {"kind": kind, "damage": power, "cast": shot, "level": level}

        if kind == "shadow":
            if not self._shadow(gp, level, angle, aim):
                _say(gp, "No room to step")
                return False
            gp.sound.play_spell("shadow")
        elif kind == "heal":
            player.hp = min(player.max_hp, player.hp + power)
            for side in ("back", "front"):
                self._play(f"heal{level}_{side}", *_feet(gp), 14, follow=True)
            if NOVA[level - 1]:
                tiles, damage = NOVA[level - 1]
                self._blast(gp, me, tiles * ts, {"kind": "heal", "damage": damage, "cast": shot},
                            pygame.Vector2(1, 0))
            if level == 3:
                self.regen = [REGEN_S, 1.0]
            gp.sound.play_spell("nature")
        elif kind == "fire":
            for off in ((0.0,) if level < 3 else (-0.28, 0.0, 0.28)):
                self._shoot(gp, kind, me, angle + off, power, shot, level)
            gp.sound.play_vearn("hellfire_orb_launch", *me, volume=0.7)
        elif kind == "frost":
            self._frost(gp, self._target_point(gp, me, aim), b)
            gp.sound.play_spell("frost")
        elif kind == "storm":
            self._storm(gp, self._target_point(gp, me, aim), b)
            gp.sound.play_spell("holy")
        elif kind == "light":
            if level == 2:
                self._shoot(gp, kind, me, angle, power, shot, level, pierce=3)
            else:
                self._light(gp, self._target_point(gp, me, aim), b)
            gp.sound.play_spell("holy")
        else:
            self.orbit = {"level": level, "damage": power, "left": ORBIT_S, "wait": {}}
            gp.sound.play_spell("enchant")

        player.start_cast(angle)
        player.spend_energy(cost)
        self.cooldown = spec.cooldown
        if offhand:
            gp._consume_offhand_tome_durability(item)
        else:
            gp._consume_tool_durability(gp._selected_slot)
        return True

    # ── drawing ──────────────────────────────────────────────────────────────
    def _blit(self, gp, screen, name, index, x, y) -> None:
        ts = gp.tile_size
        img = frames(name, ts)[index]
        ground = ART[name][2]
        top = y - (img.get_height() // 2 if ground is None else ground * ts // 16)
        screen.blit(img, (int(x - img.get_width() // 2 - int(gp.camera.offset.x)),
                          int(top - int(gp.camera.offset.y))))

    def _draw_anims(self, gp, screen, back: bool) -> None:
        for a in self.anims:
            if a["name"].endswith("_back") != back:
                continue
            x, y = _feet(gp) if a["follow"] else (a["x"], a["y"])
            name = a["name"]
            if a["follow"] and name in FACING_ART:     # the veil turns as you walk
                name = facing_art(name, gp.player.direction)
            self._blit(gp, screen, name, min(ART[a["name"]][1] - 1, int(a["t"] * a["fps"])), x, y)

    def _draw_orbit(self, gp, screen, side: str) -> None:
        if self.orbit is not None:
            x, y = gp.player.rect.centerx, gp.player.rect.bottom - gp.tile_size // 2
            self._blit(gp, screen, f"arcane{self.orbit['level']}_{side}", int(self.time * 12) % 8, x, y)

    def draw_under(self, gp, screen) -> None:
        """Whatever passes BEHIND the player. Drawn before his sprite."""
        self._draw_anims(gp, screen, back=True)
        self._draw_orbit(gp, screen, "back")
        d = self.decoy
        if d is not None:                      # rise (0-4), idle (5-12), melt away (13-15)
            f = d["t"] * 12
            end = (DECOY_S - d["t"]) * 12
            index = int(f) if f < 5 else 15 - min(2, int(end)) if end < 3 else 5 + int(f - 5) % 8
            self._blit(gp, screen, facing_art("shadow3_decoy", d["facing"]), index, d["x"], d["y"])

    def draw_world(self, gp, screen) -> None:
        """Everything in front of the player (under the HUD)."""
        ox, oy = int(gp.camera.offset.x), int(gp.camera.offset.y)
        ts = gp.tile_size

        for m in _creatures(gp):
            if getattr(m, "magic_frozen", 0) > 0:          # encased in ice
                r = m.hurt_rect.move(-ox, -oy)
                ice = pygame.Surface(r.size, pygame.SRCALPHA)
                ice.fill((150, 215, 255, 90))
                pygame.draw.rect(ice, (230, 250, 255, 210), ice.get_rect(), max(1, ts // 16))
                screen.blit(ice, r)

        self._draw_anims(gp, screen, back=False)
        self._draw_orbit(gp, screen, "front")

        for b in self.bolts:
            name = "light2_crescent" if b["kind"] == "light" else f"fire{b['level']}_fly"
            index = int(self.time * 14) % ART[name][1]
            img = frames(name, ts)[index]
            if b["kind"] == "fire":            # fire art points right: turn it along the flight
                img = _orb_facing(img, math.atan2(b["vy"], b["vx"]))
            screen.blit(img, img.get_rect(center=(int(b["x"]) - ox, int(b["y"]) - oy)))

        for arc in self.arcs:
            p, q = (pygame.Vector2(x - ox, y - oy) for x, y in arc["pts"])
            _lightning(screen, p, q, (255, 216, 90), ts * 0.25, max(2, ts // 8))
            _lightning(screen, p, q, (255, 255, 235), ts * 0.15, max(1, ts // 16))


def _feet(gp) -> tuple:
    """Where the ground art is anchored under the player."""
    return (gp.player.rect.centerx, gp.player.rect.bottom - 2 * gp.tile_size // 16)


def _creatures(gp) -> list:
    """Everything alive that magic can hit (villagers and bosses live in monsters)."""
    return [m for m in (*gp.monsters, *gp.sheep) if not m.is_dying() and not m.is_dead()]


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