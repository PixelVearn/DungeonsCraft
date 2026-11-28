"""
villager_elf.py
---------------
VillagerElf: an elf that LIVES in a village instead of wandering aimlessly.

It is still an `Elf` (same art, same hitbox, same sword) but its life is
scripted around a daily routine, driven by the in-game clock:

    night        asleep, standing by its bed (doors closed behind it)
    dawn         wakes, walks to its job-site block
    work         tends its workstation (this is also when it RESTOCKS trades)
    midday       gathers on the plaza around the campfire to chat
    afternoon    back to work
    dusk         heads home

Professions (farmer, smith, builder, alchemist, prospector) trade with the
player. Guards never trade: they patrol the village and attack hostile mobs.
Commoners just live there and gossip.

Behaviour on being attacked:
* traders and commoners PANIC -- they run home and hide, never fight back,
* guards turn on the player (and alert the other guards, see VillageManager).

The class holds no world knowledge of its own: everything that depends on
the game (clock, doors, reputation, where its bed is in the CURRENT viewport)
comes from the VillageManager it is bound to via bind().
"""
from __future__ import annotations

import heapq
import math
import random
import hashlib

import pygame

from dungeonscraft.gameplay import crafting, trading
from dungeonscraft.entities.melee_monster import MeleeMonster
from dungeonscraft.entities.monster import PLAYER, Monster
from dungeonscraft.entities.pathfinding import has_line_of_sight
from dungeonscraft.entities.traffic import Traffic

# ── Profession colours (palette swap of the elf's purple cloak) ─────────
# Source cloak colours in monster/elf/*.png -> role in a palette.
_ELF_CLOAK = {
    (69, 40, 60): "main", (99, 57, 92): "light", (48, 28, 36): "dark",
    (82, 54, 93): "mid", (86, 50, 80): "mid",
}
PALETTES: dict[str, dict[str, tuple[int, int, int]]] = {
    "farmer":     {"main": (150, 118, 48), "light": (196, 160, 72), "dark": (86, 64, 28),  "mid": (122, 94, 40)},
    "smith":      {"main": (84, 90, 104),  "light": (126, 134, 150), "dark": (44, 48, 58),  "mid": (104, 112, 126)},
    "builder":    {"main": (160, 92, 42),  "light": (204, 128, 64),  "dark": (90, 48, 22),  "mid": (180, 108, 52)},
    "alchemist":  {"main": (56, 88, 164),  "light": (92, 128, 208),  "dark": (30, 46, 98),  "mid": (72, 108, 186)},
    "prospector": {"main": (150, 56, 46),  "light": (198, 86, 66),   "dark": (86, 30, 26),  "mid": (174, 70, 56)},
    # Guards wear iron armour: a bright polished-steel cloak (the smith's is a darker slate).
    # NOTE: only used when GUARD_USES_ORIGINAL_SKIN (below) is False.
    "guard":      {"main": (138, 150, 170), "light": (196, 206, 222), "dark": (78, 86, 102),  "mid": (166, 178, 196)},
    "commoner":   {"main": (176, 156, 128), "light": (216, 198, 166), "dark": (108, 92, 72), "mid": (196, 176, 146)},
    # (no "child" entry on purpose: babies keep the elf's ORIGINAL sprite colours, just smaller)
}
# Guards keep the elf's ORIGINAL art (the purple cloak from monster/elf/*.png), like the
# babies do, instead of the steel-grey recolour in PALETTES["guard"]. Set this to False to
# bring the steel-grey guard look back.
GUARD_USES_ORIGINAL_SKIN = True
_FRAME_CACHE: dict[tuple[str, int], tuple[dict, dict, list]] = {}

CHILD_SCALE = 0.68          # a child is drawn this fraction of an adult's size


def _shrink(surf: pygame.Surface) -> pygame.Surface:
    w, h = surf.get_size()
    return pygame.transform.scale(surf, (max(1, int(w * CHILD_SCALE)), max(1, int(h * CHILD_SCALE))))

_DIAG = math.sqrt(2)
_NEIGHBOURS = ((1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
               (1, 1, _DIAG), (1, -1, _DIAG), (-1, 1, _DIAG), (-1, -1, _DIAG))


def grid_costs(starts, blocked, w, h, max_cost, gate=None, max_nodes=1500):
    """Dijkstra over 8-way tile moves (diagonal = sqrt 2, same corner rule as
    pathfinding.astar). Returns {tile: walking cost in tiles} for every tile
    reachable within `max_cost`. `gate(tile, cost)` may veto stepping onto a tile.
    Tiles that are NOT in the result are unreachable (or too far)."""
    dist = {}
    heap = []
    for st in starts:
        dist[st] = 0.0
        heap.append((0.0, st))
    heapq.heapify(heap)
    done = 0
    inf = float("inf")
    while heap and done < max_nodes:
        c, (x, y) = heapq.heappop(heap)
        if c > dist.get((x, y), inf):
            continue
        done += 1
        for dx, dy, step in _NEIGHBOURS:
            nx, ny = x + dx, y + dy
            if not (0 <= nx < w and 0 <= ny < h) or blocked(nx, ny):
                continue
            if dx and dy and blocked(x + dx, y) and blocked(x, y + dy):
                continue                       # sealed corner
            nc = c + step
            if nc > max_cost:
                continue
            if gate is not None and not gate((nx, ny), nc):
                continue
            if nc < dist.get((nx, ny), inf):
                dist[(nx, ny)] = nc
                heapq.heappush(heap, (nc, (nx, ny)))
    return dist


def _recolor(surf: pygame.Surface, mapping: dict) -> pygame.Surface:
    out = surf.copy()
    px = pygame.PixelArray(out)
    for src, dst in mapping.items():
        px.replace(src, dst)
    px.close()
    return out


# ── Elf: the villagers' base class ──────────────────────────────────────
# This used to live in elf_monster.py, back when wild elves also roamed the world as
# monsters. There are none any more; the class is only the shared base of VillagerElf
# (same art, hitbox, sword, grudge / alert / defend logic). Moved here unchanged.
# Art: monster/elf/move/elf1-12.png (down, right, up, left x 3 frames),
#      monster/elf/attack/elf_att_d&u1-6.png, elf_att_l&r1-6.png, monster/elf/death/elf_death1-4.png


class Elf(MeleeMonster):
    SPRITE_NAME = "elf"
    DIRECTIONAL_MOVE = True
    MOVE_FRAME_COUNT = 12
    DEATH_FRAME_COUNT = 4

    MAX_HP = 6
    SPEED = 52
    AGGRO_TILES = 8          # how far an ANGRY elf keeps tracking you from

    ATTACK_DAMAGE = 2
    ATTACK_FRAME_TIMES = (0.24, 0.10, 0.16)
    ATTACK_COOLDOWN = 0.70
    ATTACK_REACH_TILES = {"down": 0.50, "up": 0.84, "left": 0.51, "right": 0.51}
    ATTACK_ARC_DEGREES = 60.0

    # An elf that sees a fellow elf get hurt (within this many tiles, with a
    # clear line of sight) takes the player's side-eye personally.
    ALERT_RADIUS_TILES = 10

    # A wild elf that sees a hostile mob this close (clear line of sight) goes
    # for it instead of waiting to be bitten. Checked a few times a second.
    FOE_SIGHT_TILES = 7
    FOE_SCAN_INTERVAL = 0.4

    # Elves are what hostile mobs go after besides the player, and they run
    # their own player-only grudge AI rather than the hostile target selector.
    ATTRACTS_MONSTERS = True
    TARGETS_ELVES = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.provoked = False          # True = angry at the player
        self._alert_pending = False    # tell nearby elves on the next update()
        self._defend_target = None     # a hostile MOB that hurt us (or a neighbour) -> fight it
        self._foe_alert_pending = None # tell nearby elves about that mob on the next update()
        self._foe_scan_t = 0.0         # countdown to the next look-around for hostile mobs
        # Holds a grudge a little longer than a normal monster would.
        self.lose_aggro_after = 6.0
        self._player_mem = None        # where an angry elf last SAW the player (a pygame.Rect copy)
        self._unseen_t = 0.0           # seconds since it last had a clear line of sight to the player

    # ── Peaceful / angry ────────────────────────────────────────────────

    @property
    def is_hostile(self) -> bool:
        return self.provoked

    def _wants_aggro(self) -> bool:
        # Never notices the player on its own -- only provoke() starts a chase
        # (or a hostile mob hurting us: see defend_against()).
        return self.provoked or self._defend_target is not None

    def _on_aggro_lost(self) -> None:
        self.provoked = False
        self._player_mem = None
        self._unseen_t = 0.0
        self._clear_defend()

    PROVOKED_FORGET_S = 4.0    # an angry elf that cannot see the player gives up after this long

    def _perceived_player_rect(self, dt, player_rect, can_see: bool):
        """The player position an ANGRY elf is allowed to act on.

        The stock chase walks to the player's real position every frame, so a guard behind a
        wall (or the player's own block wall) kept homing in on someone it could not possibly
        see and stood at the nearest point outside. Now it only knows where it last SAW the player:
        it goes there, looks about, and gives up after PROVOKED_FORGET_S without a clear view.
        Seeing the player again refreshes the memory."""
        if can_see or self._player_mem is None:
            # (no memory yet = the alarm just reached us, e.g. a cry heard through a wall: that
            # first position is all it knows)
            self._player_mem = player_rect.copy()
            if can_see:
                self._unseen_t = 0.0
            return player_rect
        self._unseen_t += dt
        if self._unseen_t >= self.PROVOKED_FORGET_S:
            self._lose_aggro()
            return player_rect
        return self._player_mem

    def _hp_bar_color(self) -> tuple:
        # Gold while peaceful (same as the sheep's bar), red once angry / fighting.
        angry = self.provoked or self._defend_target is not None
        return (200, 50, 50) if angry else (200, 170, 60)

    def provoke(self, alert_allies: bool = False) -> None:
        """Turn on the player. `alert_allies` also makes nearby elves join in
        (done on the next update(), which is where the world's wall layout is
        available for the line-of-sight check)."""
        self.provoked = True
        self.is_aggroed = True
        self._lost_sight_t = 0.0
        self._wander_target = None
        if alert_allies:
            self._alert_pending = True

    def take_damage(self, amount: int, attacker=None):
        landed = super().take_damage(amount, attacker)
        if not landed:
            return landed
        if attacker is None or attacker is PLAYER:
            # Only the player (or an unknown source) angers an elf AT THE PLAYER;
            # a monster that bites it must not turn it on the player...
            self.provoke(alert_allies=True)
        elif self._is_hostile_mob(attacker):
            # ...it makes the elf fight BACK at that monster instead.
            self.defend_against(attacker, alert_allies=True)
        return landed

    # ── Defending against hostile mobs ──────────────────────────────────

    @staticmethod
    def _is_hostile_mob(m) -> bool:
        return (isinstance(m, Monster) and not isinstance(m, Elf)
                and not getattr(m, "is_villager", False) and m.is_hostile)

    def _scan_for_foe(self, dt, is_blocked_tile, other_monsters) -> None:
        """Strike first: if no foe is being fought, look for the nearest hostile
        mob in sight and go for it (its neighbours are told and join in).
        Villagers have their own flee / guard AI and never do this."""
        if self.dying or getattr(self, "is_villager", False) or self._defend_target is not None:
            return
        self._foe_scan_t -= dt
        if self._foe_scan_t > 0:
            return
        self._foe_scan_t = self.FOE_SCAN_INTERVAL * self._rng.uniform(0.8, 1.25)
        ts = self.tile_size
        reach = self.FOE_SIGHT_TILES * ts
        mx, my = self.rect.center
        my_tile = (int(mx) // ts, int(my) // ts)
        best, best_d = None, reach + 1
        for m in other_monsters:
            if m is self or m.is_dying() or not self._is_hostile_mob(m):
                continue
            d = math.hypot(m.rect.centerx - mx, m.rect.centery - my)
            if d > reach or d >= best_d:
                continue
            if has_line_of_sight(my_tile[0], my_tile[1], int(m.rect.centerx) // ts,
                                 int(m.rect.centery) // ts, is_blocked_tile):
                best, best_d = m, d
        if best is not None:
            self.defend_against(best, alert_allies=True)

    def defend_against(self, foe, alert_allies: bool = False) -> None:
        """Turn on a hostile mob that attacked us. The swing itself is resolved
        by the game panel through `self.target` (see _legacy_focus_rect)."""
        if self.dying or foe is None or foe.is_dying():
            return
        if foe is not self._defend_target:
            self._defend_target = foe
            self._path = []              # new foe -> plan a fresh route
            self._last_goal = None
        self.is_aggroed = True
        self._lost_sight_t = 0.0
        self._wander_target = None
        if alert_allies:
            self._foe_alert_pending = foe

    def _clear_defend(self) -> None:
        self._defend_target = None
        self.target = None
        self.target_kind = None

    def _legacy_focus_rect(self, player_rect):
        """Who this elf is chasing / swinging at: the mob it is defending
        against, else (if provoked) the player. `self.target` is set to the mob
        so the game panel's hit loop damages it -- and None when it is the
        player, so the normal player-hit path is used."""
        foe = self._defend_target
        if foe is not None:
            if foe.is_dying() or getattr(foe, "hp", 1) <= 0:
                self._clear_defend()
                if not self.provoked:
                    self.is_aggroed = False      # won the fight -> calm down
            else:
                mine = pygame.Vector2(self.rect.center)
                # Angry at the player AND under attack: take on whichever is closer.
                if (not self.provoked
                        or mine.distance_to(foe.rect.center) < mine.distance_to(player_rect.center)):
                    self.target = foe
                    self.target_kind = "revenge"
                    return foe.rect
        self.target = None
        self.target_kind = None
        return player_rect

    # ── Update ──────────────────────────────────────────────────────────

    def update(self, dt, player_rect, colliders_for_rect, tile_w, tile_h, is_blocked_tile,
               other_monster_rects=(), reachable_check=None, other_monsters=()):
        # Handled before anything else (even for a dying elf): an elf that was
        # just struck down is still something its neighbours saw happen.
        self._scan_for_foe(dt, is_blocked_tile, other_monsters)
        if self._alert_pending:
            self._alert_pending = False
            self._alert_nearby_elves(is_blocked_tile, other_monsters)
        if self._foe_alert_pending is not None:
            foe, self._foe_alert_pending = self._foe_alert_pending, None
            self._alert_nearby_elves(is_blocked_tile, other_monsters, foe)
        super().update(dt, player_rect, colliders_for_rect, tile_w, tile_h, is_blocked_tile,
                       other_monster_rects, reachable_check, other_monsters)

    def _alert_nearby_elves(self, is_blocked_tile, other_monsters, foe=None) -> None:
        """Tell elves that can see us about what happened: turn on the player
        (foe is None) or help us fight the hostile mob `foe`."""
        ts = self.tile_size
        radius = self.ALERT_RADIUS_TILES * ts
        my_tile = (self.rect.centerx // ts, self.rect.centery // ts)
        for other in other_monsters:
            if other is self or not isinstance(other, Elf) or other.dying:
                continue
            if foe is not None:
                # Wild elves only: villagers have their own flee / guard logic.
                if getattr(other, "is_villager", False) or other._defend_target is foe:
                    continue
            elif other.provoked:
                continue
            if math.hypot(other.rect.centerx - self.rect.centerx,
                          other.rect.centery - self.rect.centery) > radius:
                continue
            other_tile = (other.rect.centerx // ts, other.rect.centery // ts)
            if has_line_of_sight(my_tile[0], my_tile[1], other_tile[0], other_tile[1], is_blocked_tile):
                if foe is not None:
                    other.defend_against(foe)      # no further alerting
                else:
                    other.provoke()   # no further alerting: only the victim's neighbours join in


class VillagerElf(Elf):
    persistent = True          # exempt from distance/random despawn (see GamePanel)
    is_villager = True

    MAX_HP = 6
    SPEED = 38
    GUARD_HP = 10
    # A guard fights with a dagger: quick, short jabs instead of the slow haymaker
    # every other elf swings (wind-up / strike / recovery in seconds, then a brief
    # pause). Civilians never attack, so only guards ever use these.
    ATTACK_FRAME_TIMES = (0.09, 0.07, 0.09)
    ATTACK_COOLDOWN = 0.28
    ATTACK_REACH_TILES = 1.2       # tiles from the body centre, the same in every direction
    ATTACK_ARC_DEGREES = 60.0
    SHOW_TELEGRAPH = False         # the jab is too quick (0.09 s wind-up) for a wedge to be readable
    GUARD_DAMAGE = 3               # a dagger jab: one hit kills a slime (3 HP), two kill an undead (5 HP)
    # Guards wear a full iron set (15 armour points).  A monster's hit goes through the game's real
    # armour formula (crafting.apply_armor_reduction, the one the player's armour uses): an undead's
    # 3-damage hit lands for 1 instead of 2, so a guard lasts about twice as long.  It used to be a
    # flat "-1 per hit" with no armour on the sprite.  Trim the dict to give a guard less armour.
    GUARD_ARMOR_SET = {"helmet": "iron_helmet", "chestplate": "iron_chestplate",
                       "leggings": "iron_leggings", "boots": "iron_boots"}
    GUARD_ARMOR_VS_PLAYER = False  # elf guards: the armour only stops monsters (human guards: everybody)
    GUARD_KNOCKBACK_MUL = 0.35     # armour + a firm stance: a touch barely moves a guard
    GUARD_KNOCK_MAX_S = 0.04       # longest a hit can stun a guard (see apply_knockback)
    LUNGE_TILES = 0.0              # villagers and guards fight on the spot: no attack lunge
    GUARD_APPROACH_MUL = 1.25      # a guard closing in on a mob moves a little quicker than on patrol
    GUARD_TARGET_GRACE_S = 1.5     # a mob that slips out of sight for a moment (corner, door, a hop
                                   # behind a prop) is still hunted this long; without it the guard
                                   # flipped fight <-> patrol every frame the line of sight blinked
    GUARD_STICK_TILES = 1.8        # (unused now: a guard keeps its target no matter how close others are)
    GUARD_SIGHT_HYSTERESIS = 1.25  # a mob already being fought is kept until it is 25% past the sight range
    # A dagger jab nudges the mob instead of launching it. With the default shove (~0.55 tile) every hit
    # threw the target out of the dagger's ~0.4 tile reach, so the guard had to walk after it before
    # every single swing. (strength in tiles/s, duration in s -> distance = strength * duration)
    GUARD_HIT_KNOCKBACK = (2.2, 0.10)
    GUARD_SPEED = 46
    # Minecraft baby villagers do not stand about like adults: they RUN around the village in
    # short bursts, pause a moment, and make for other babies to play with them.
    CHILD_PLAY_SPEED_MUL = 1.45          # they run (adults only amble when idle: 0.55)
    CHILD_MIN_FRAME_TIME = 0.07          # fastest walk-frame change of a sprinting child (seconds)
    CHILD_PLAY_RADIUS = 9                # tiles around the plaza spot they roam
    CHILD_PLAY_PAUSE_S = (0.3, 1.6)      # rest between two runs
    CHILD_MATE_SIGHT_TILES = 16          # another baby this close is worth running to
    CHILD_MATE_CHANCE = 0.6
    _play_goal = None
    _labor_t = None             # seconds left lying in bed while giving birth (None = not in labour)
    _play_wait = 0.0
    # ── Guards are free, like Minecraft's iron golems ────────────────────
    # They used to be chained to the village: they saw 9 tiles, gave up a chase 20 tiles from
    # the plaza and only ever walked the patrol loop.  Now they watch much further, chase a
    # mob a long way out into the countryside (it is a SOFT leash: they come back by
    # themselves when the mob is dead or lost) and, while on duty, STROLL like an iron golem:
    # a few short random hops around the village, a pause at each, then back to the loop
    # (see _guard_roam).  A stroll stays near home: the road ends are ~14 tiles from the
    # plaza, and these never go much past that. (They used to be 9-30 tile treks out into
    # the wilderness, 87% of them past the village edge, which looked like guards leaving
    # for no reason.)
    GUARD_SIGHT_TILES = 14
    GUARD_LEASH_TILES = 44     # guards do not CHASE a monster further than this from the plaza...
    GUARD_DEFEND_TILES = 9     # ...but a mob that is after THIS guard and within this many tiles of it is
                               # always fought back, leash or not (see _pick_threat)
    ROAM_CHANCE_DAY = 0.45     # when a guard finishes a watch stop: chance to go on a sortie instead
    ROAM_CHANCE_NIGHT = 0.30   # (fewer at night: that is when the village most needs them)
    ROAM_MIN_TILES = 3         # a stroll's first stop is picked between these distances from the plaza
    ROAM_MAX_TILES = 12        # (the village's road ends are ~14 tiles from the plaza)
    ROAM_MAX_TILES_ALONE = 9   # the last guard of a village stays closer
    ROAM_HOME_SLACK = 2        # hard limit: no stop of a stroll is ever further than ROAM_MAX + this (= the road ends)
    ROAM_HOP_TILES = (3, 8)    # every further stop is this far from where the guard now stands
    ROAM_LEGS = (2, 4)         # how many stops one stroll visits
    ROAM_LOOK_S = (1.5, 4.0)   # pause at each stop, turning to look about
    ROAM_MAX_S = 45.0          # a stroll never lasts longer than this: then it is time to go home
    ROAM_MIN_HP_FRAC = 0.6     # a wounded guard stays home (or turns back)
    ROAM_EDGE_TILES = 9        # sortie points keep this far from the loaded map's edge
    ROAM_STUCK_S = 6.0         # a leg that is not progressing is given up after this long
    _roam_goal = None          # tile the guard is walking out to (None = not walking out)
    _roam_legs = 0
    _roam_t = 0.0              # seconds since this sortie began
    _roam_look = 0.0           # seconds left looking around at a far point
    _roam_look_turn = 0.0
    _roam_stuck = 0.0
    _roam_active = False
    # A hostile mob this close (tiles, no line of sight needed -- you can hear
    # it) keeps an elf from sleeping: civilians wake and panic, guards get up.
    # Same idea as Minecraft's "monsters nearby" rule for beds, and villagers
    # panicking within a few blocks of a zombie.
    MONSTER_ALARM_TILES = 8    # a hostile mob it can SEE this close makes it panic / wake up
    ALARM_HOLD_S = 3.0         # stays unable to sleep this long after the monster is gone
    SHELTER_HOLD_S = 25.0      # after a scare a civilian stays HOME (door shut) at least this long...
    SHELTER_HEAR_TILES = 6     # ...and keeps waiting while a hostile mob is still this close (heard, not seen)
    FLEE_SIGHT_TILES = 10      # a panicking civilian keeps track of a hostile mob this close
    FLEE_PLAN_TILES = 16       # ...and plans its escape within this many tiles of walking
    FLEE_GOAL_HOLD_S = 0.9     # re-plans the escape this often (follows the monster's moves)
    FLEE_SPEED_MUL = 1.9       # panic sprint speed multiplier (see _life)
    # A scared elf runs for cover, not for the horizon: escape spots further than the leash
    # from home are scored down (it is pulled back toward the village), and beyond the hard
    # leash they are not considered at all. Before, a chasing zombie could push it out of the
    # village a little further with every re-plan, off the loaded map.
    FLEE_LEASH_TILES = 18
    FLEE_HARD_LEASH_TILES = 34
    FLEE_LEASH_PULL = 0.7      # score lost per tile beyond FLEE_LEASH_TILES
    # Cornered (walled in with the threat, e.g. the player shut the door): there is no race to
    # win, so instead of re-picking a spot every frame (= vibrating) it keeps its distance
    # inside the room, dodges round the threat only when there is room to, and otherwise
    # cowers in the farthest corner, facing it.
    TRAPPED_ROOM_MAX_TILES = 120    # a walkable area smaller than this (within 12 tiles) counts as enclosed
    TRAPPED_KEEP_AWAY_TILES = 1.3   # never plans a step closer than this to the threat
    TRAPPED_REPLAN_NEAR_S = 0.5     # threat right on top of it: reconsiders this often (dodging)
    TRAPPED_REPLAN_FAR_S = (0.9, 1.7)   # otherwise it commits to a dash for this many seconds
    TRAPPED_NEAR_TILES = 2.5        # "right on top of it" = the threat is within this many tiles
    TRAPPED_MIN_GAIN_TILES = 0.8    # when the threat is on top of it, a new spot must be this much farther away
    TRAPPED_SCURRY_SHARE = 0.6      # it darts only to spots at least this share as far from the threat as the best one
    TRAPPED_SCURRY_MIN_HOP = 2.0    # ...and at least this many tiles from where it stands (a real run, not a shuffle)
    TRAPPED_SCREAM_S = (2.0, 3.6)   # seconds between its cries while cornered
    TRAPPED_LINES = ("Aaah! Help!", "Let me out!", "Don't hurt me!", "Guards! Guards!",
                     "Somebody help!", "Please, no!", "Stay away!")
    MAP_EDGE_MARGIN_TILES = 2  # villagers never walk into the outermost tiles of the loaded map
    leashed = False            # on the player's lead (see nomads.py / VillageManager._try_leash)
    # Village bell (see VillageManager.ring_bell): civilians that heard it hurry
    # home and stay hidden for the alarm's duration; guards sweep the village for
    # threats and watch much further than on a normal patrol.
    BELL_RUN_SPEED_MUL = 1.6
    GUARD_BELL_SIGHT_TILES = 22
    # Raising the alarm themselves (Minecraft: villagers ring the bell when a hostile
    # mob shows up). A villager that SEES a hostile mob while its village is not
    # already on alert rolls the dice every BELL_RING_ROLL_S seconds; on a hit it runs
    # to the nearest bell of its village and rings it -- so it happens "sometimes", not
    # every time, and usually one villager gets there first (the alert then stops
    # everybody else from also running over). Guards can do it too, but they prefer to
    # fight and only go when the mob is still far off.
    BELL_RING_CHANCE = 0.6           # civilian: chance per roll
    BELL_RING_CHANCE_GUARD = 0.5     # guard: chance per roll
    BELL_RING_ROLL_S = 1.5           # time between rolls while a mob is in view
    BELL_RING_REACH_TILES = 14       # civilians only go for a bell this close...
    BELL_RING_REACH_GUARD_TILES = 10 # ...guards for one this close
    BELL_RING_MIN_MOB_TILES = 3.0    # won't START while the nearest mob is closer than this (civilian)...
    BELL_RING_MIN_MOB_GUARD_TILES = 3.0   # ...(guard: a horde in view is exactly when the bell is needed)
    BELL_RING_ABORT_TILES = 2.0      # gives up (flees / fights) if a mob gets this close on the way
                                     # (not once it is standing at the bell: the swing takes a moment)
    BELL_RING_MOB_AT_BELL_TILES = 3.0     # never runs to a bell with the mob standing this near it
    BELL_RING_RUN_MUL = 1.5          # sprint speed on the way (civilian)
    BELL_RING_RUN_GUARD_MUL = 1.3
    BELL_RING_HOLD_S = 0.55          # stands facing the bell this long, then rings
    BELL_RING_TIMEOUT_S = 14.0       # gives up if it cannot get there in this time
    BELL_RING_COOLDOWN_S = 45.0      # after ringing, it does not volunteer again for this long
    BELL_RING_RETRY_S = 12.0         # after giving up / finding no usable bell
    BELL_REALARM_S = 6.0             # a village alert with less than this left may be renewed
    GUARD_UNREACHABLE_S = 10.0       # no blow landed on its target for this long AND another mob is in
                                     # sight -> the target is probably out of reach: pick another
    # Healing. Nobody mends in the middle of a fight (a hit stops all healing for
    # HEAL_CALM_S) and a guard does not heal just by standing around: a wounded
    # guard sleeps it off on its off-duty shift (SLEEP_HEAL_PER_S), is treated by the
    # alchemist (a potion, POTION_S seconds, back to full) or, when the alchemist is
    # not about, rests by the plaza campfire (FIRE_HEAL_PER_S). Civilians only get a
    # slow natural recovery while awake.
    HEAL_CALM_S = 20.0
    SLEEP_HEAL_PER_S = 0.25        # a night's sleep mends a guard completely
    FIRE_HEAL_PER_S = 0.12
    CIVILIAN_HEAL_PER_S = 0.05
    POTION_S = 3.5
    CARE_BELOW = 0.6               # a guard below this fraction of its HP goes looking for care
    REST_UNTIL = 0.85              # ...and rests by the fire until it is back above this
    # Badly wounded and no alchemist to treat it (he is asleep / busy / gone): the guard
    # hands its post to the other guard, goes to bed and sleeps it off. Back on duty once
    # it is above RELIEF_UNTIL. See _update_relief and VillageManager.guard_off_duty.
    WOUNDED_BELOW = 0.4
    RELIEF_UNTIL = 0.9
    THREAT_MEMORY_S = 3.0      # remembers where it last SAW a hostile mob (same as mobs losing sight)
    SCAN_EVERY_S = 0.15        # how often the (line-of-sight) threat scan runs
    # Same "lying in bed" look as the player: the idle sprite drawn this much lower
    # (fraction of a tile) while the villager's hitbox sits on the bed tile.
    BED_DRAW_Y_OFFSET_RATIO = 0.39      # was 0.24 for the old 0.6-tall body box; the body is now 0.30 tall,
                                        # so its centre (= bed centre) sits 0.15 tile higher on the sprite

    def __init__(self, *args, **kwargs):
        self.profession = "commoner"      # needed by _load_sprites(), which runs inside super().__init__
        super().__init__(*args, **kwargs)
        self.manager = None
        self.record = None
        self.spec = None
        self.vid = ""
        self.display_name = "Villager"
        self.guard_index = 0

        self.panic_t = 0.0
        self._alarm_t = 0.0         # >0: a hostile mob is (or just was) close -> can't sleep
        self._shelter_t = 0.0       # >0: scared recently -> stay indoors instead of going back to work
        self._flee_goal = None      # tile we are currently running to (see _panic_goal)
        self._flee_goal_t = 0.0
        self._flee_safe = None      # tiles we can reach before the mob does (A* stays inside)
        self._cornered = False      # walled in with the threat: keeps away / cowers (see _plan_flee)
        self.cowering = False       # True while cornered and standing still facing the threat
        self._trapped_hold = 0.0    # how long to commit to the spot _plan_trapped chose
        self._scream_t = 0.0        # countdown to the next cry while cornered
        self._sight_blocked = None  # the REAL is_blocked_tile: closed doors / walls stop sight
        self._mob_blocked = None    # like it, but every door counts as a wall (mobs can't open them)
        self._seen = []             # hostile mobs we can see right now (within FLEE_SIGHT_TILES)
        self._scan_t = 0.0
        self._threat_mem = None     # [tile, speed, seconds_left] of the last mob we saw
        self._last_attacker = None  # who landed the last hit (see take_damage / _on_death)
        self.sleeping = False
        self._in_bed = False        # actually lying ON the bed tile (vs. standing beside it)
        # (Beds are claims on the villager's record now -- see VillageManager._claim_bed.)
        self.hovered = False
        self.mode = "idle"
        self.at_work = False

        self._speech = ""
        self._speech_t = 0.0
        self._speech_total = 1.0
        self._greet_cd = random.uniform(2.0, 6.0)
        self._huh_cd = 0.0                          # min gap between "huh?" voice lines
        self._bob_t = random.uniform(0, 6.28)

        self._idle_goal = None
        self._settled = None        # anchor tile we have arrived at (hysteresis, see _settle_at)
        self._idle_wait = random.uniform(0.5, 2.5)
        self._patrol_i = random.randint(0, 7)
        self._patrol_seeded = False         # first patrol: start at this guard's own corner (see _guard_logic)
        self._patrol_wait = 0.0
        self._stuck_walk_t = 0.0
        self._bell_serial = 0               # last bell ring this elf reacted to
        self._ring = None                   # running to ring the bell: {"bell", "stand", "t", "hold"}
        self._ring_cd = 0.0                 # no new bell run before this reaches 0
        self._ring_roll_t = random.uniform(0.0, self.BELL_RING_ROLL_S)   # next dice roll
        self._hurt_at = -999.0              # _playtime of the last hit taken (healing waits HEAL_CALM_S)
        self._heal_acc = 0.0                # fractional HP carried between frames
        self._care = None                   # guard: None | "to_healer" | "treat" | "rest"
        self._relieved = False              # guard: wounded, handed its post over and gone to bed
        self._care_t = 0.0
        self._treat_rate = 0.0              # HP/s while a potion works
        self._busy_t = 0.0                  # alchemist: busy treating a patient for this long
        self._was_off_duty = False
        self._search_pt = None              # guard sweep target: (point index, world tile)
        self._search_t = 0.0
        self._search_look = 0.0
        self._fight_target = None           # guard: the hostile mob it is fighting (see _pick_threat)
        self._fight_seen_at = -999.0        # guard: _playtime when that mob was last in sight
        self._fight_last_tile = None        # guard: ...and the tile it was standing on
        self._target_unseen = False         # guard: target is only remembered, not in sight right now
        self._fight_since = -999.0          # guard: _playtime when it locked on to the current target
        self._fight_hit_me = False          # guard: has the current target ever hurt this guard?
        self._revenge_mob = None            # guard: another mob hurt it while its target had not -> switch
        self._last_hit_dealt_t = -999.0     # guard: _playtime of its last landed blow

    # ── Binding to the village ──────────────────────────────────────────

    def bind(self, manager, record, spec) -> None:
        self.manager = manager
        self.record = record
        self.spec = spec
        self.vid = spec.key
        self.profession = record.profession
        self.display_name = record.name
        try:
            self.guard_index = int(spec.key.split("#")[1])
        except (IndexError, ValueError):
            self.guard_index = 0
        if self.profession == "guard":
            self._guard_stats()
            self.guard_index = manager.free_guard_index(self)       # day / night shift
        self.hp = max(1, min(self.max_hp, record.hp if record.hp else self.max_hp))
        self._apply_palette()

    def _guard_stats(self) -> None:
        self.max_hp = self.GUARD_HP
        self.attack_damage = self.GUARD_DAMAGE
        self.speed = self.GUARD_SPEED * max(1, self.scale)

    def change_profession(self, profession: str) -> None:
        """This villager's job changed (took a workstation, lost it, became a guard): new
        cloak, new stats. Persistent state (record, claims) is the manager's business."""
        was_guard = self.is_guard
        self.profession = profession
        if self.record is not None:
            self.record.profession = profession
        if profession == "guard":
            self._guard_stats()
            self.hp = self.max_hp
            if self.manager is not None:
                self.guard_index = self.manager.free_guard_index(self)
        elif was_guard:                                     # (not used by the game, but safe)
            self.max_hp = self.MAX_HP
            self.hp = min(self.hp, self.max_hp)
        self._apply_palette()

    @property
    def is_guard(self) -> bool:
        return self.profession == "guard"

    @property
    def ghosting(self) -> bool:
        """True for a moment when this elf has been stuck behind another for too long and
        is allowed to walk through it (traffic.py, last resort). GamePanel's overlap
        push skips such pairs."""
        return Traffic.ghosting(self)

    @property
    def draw_dy(self) -> int:
        """How far lower than normal the sprite is drawn (lying in bed)."""
        if not self._in_bed:
            return 0
        if self.profession == "child":
            return self._child_bed_offset()[1]
        return int(self.tile_size * self.BED_DRAW_Y_OFFSET_RATIO)

    @property
    def draw_dx(self) -> int:
        """Sideways nudge while lying in bed (only a child needs one: see _child_bed_offset)."""
        if not self._in_bed or self.profession != "child":
            return 0
        return self._child_bed_offset()[0]

    def _child_bed_offset(self) -> tuple[int, int]:
        """(dx, dy) that put the VISIBLE pixels of the sleeping child exactly in the middle of
        the bed tile. The old formula only compensated for the sprite being smaller, but a
        child's frame is not symmetric inside its own box (odd width, transparent margin
        below the feet), so the baby still lay low, with its feet on the footboard."""
        img = self.frames["down"][0]
        key = (img.get_size(), self.rect.h)
        cached = getattr(self, "_bed_off_cache", None)
        if cached is not None and cached[0] == key:
            return cached[1]
        iw, ih = img.get_size()
        br = img.get_bounding_rect()
        dx = iw // 2 - br.centerx                      # opaque centre -> tile centre, sideways
        dy = int(round(ih - br.centery - self.rect.h / 2.0))   # ... and vertically
        off = (dx, dy)
        self._bed_off_cache = (key, off)
        return off

    def _enter_bed(self) -> bool:
        """Climb into the bed: hitbox onto the bed tile, idle down-facing pose.
        False (and stays standing beside it) if the bed has been destroyed."""
        mgr = self.manager
        if mgr is None or not mgr.bed_exists(self):
            return False
        ts = self.tile_size
        bx, by = mgr.tile_of(self, "bed")
        if mgr._player_in_bed_at((bx, by)):
            return False            # the player got there first: don't climb in on top of them
        self.rect.center = (bx * ts + ts // 2, by * ts + ts // 2)
        self.pos.update(self.rect.topleft)
        self._in_bed = True
        self._path = []
        self._idle_goal = None
        self.direction = "down"
        self._anim_i = 0
        return True

    def _leave_bed(self) -> None:
        """Get up onto the free tile beside the bed (never leave the hitbox
        inside the solid bed block)."""
        self._labor_t = None
        if not self._in_bed:
            return
        self._in_bed = False
        self._settled = None
        if self.manager is not None:
            ts = self.tile_size
            hx, hy = self.manager.tile_of(self, "home")
            self.rect.center = (hx * ts + ts // 2, hy * ts + ts // 2)
            self.pos.update(self.rect.topleft)

    @property
    def trades(self) -> bool:
        return bool(trading.PROFESSIONS[self.profession].offers)

    # ── Sprites: palette-swapped cloak per profession ───────────────────

    def _load_sprites(self) -> None:
        super()._load_sprites()
        # Keep the untouched (purple) frames: every palette swap must start from
        # THESE, never from frames that were already recoloured for another role.
        self._pristine = (self.frames, self.attack_frames, self.death_frames)
        self._apply_palette()

    def _apply_palette(self) -> None:
        pal = PALETTES.get(self.profession)
        if self.profession == "guard" and GUARD_USES_ORIGINAL_SKIN:
            pal = None                              # guards show the original elf art
        if not pal and self.profession != "child":
            # No palette: show the ORIGINAL art. Must be set explicitly, not just
            # skipped: the profession is assigned after construction, so the frames may
            # still be another role's recolour (e.g. the commoner's) from before.
            self.frames, self.attack_frames, self.death_frames = self._pristine
            self._base_size = self.frames["down"][0].get_size()
            return
        key = (self.profession, self.scale)
        cached = _FRAME_CACHE.get(key)
        if cached is None:
            mapping = {src: pal[role] for src, role in _ELF_CLOAK.items()} if pal else {}   # child: no swap
            src_frames, src_attack, src_death = self._pristine
            frames = {d: [_recolor(s, mapping) for s in lst] for d, lst in src_frames.items()}
            attack = {d: [_recolor(s, mapping) for s in lst] for d, lst in src_attack.items()}
            death = [_recolor(s, mapping) for s in src_death]
            if self.profession == "child":          # original colours, just smaller
                frames = {d: [_shrink(s) for s in lst] for d, lst in frames.items()}
                attack = {d: [_shrink(s) for s in lst] for d, lst in attack.items()}
                death = [_shrink(s) for s in death]
            cached = (frames, attack, death)
            _FRAME_CACHE[key] = cached
        self.frames, self.attack_frames, self.death_frames = cached
        # Sprites are positioned (and the hp bar / badges anchored) from the walk-frame size.
        self._base_size = self.frames["down"][0].get_size()

    # ── Hostility / reactions ───────────────────────────────────────────

    def _hp_bar_color(self) -> tuple:
        return (200, 50, 50) if self.provoked else (120, 200, 120)

    def provoke(self, alert_allies: bool = False) -> None:
        """Guards fight; everybody else panics (villagers never fight back)."""
        if self.manager is None or self.is_guard:
            self.sleeping = False
            self._leave_bed()
            super().provoke(alert_allies)
        else:
            self.panic(6.0)

    def panic(self, seconds: float = 6.0) -> None:
        self.panic_t = max(self.panic_t, seconds)
        self.sleeping = False
        self._leave_bed()
        self._idle_goal = None
        self._settled = None
        self._path = []
        self.say(random.choice(("Aaah! Help!", "Guards!", "Don't hurt me!", "Run!")), 2.5)

    def take_damage(self, amount: int, attacker=None):
        # Deliberately skips Elf.take_damage: that auto-provokes and alerts, which
        # for a village is the manager's business (reputation, guards, witnesses).
        # `attacker` is PLAYER / None (the player, as far as the village knows) or
        # a hostile mob -- a monster biting a villager is NOT the player's fault.
        by_player = attacker is None or attacker is PLAYER
        if self._in_bed and not self.dying and self.manager is not None:
            # Tucked up in bed: nothing can hit a sleeper. Break the bed first -- then the
            # villager tumbles out (see VillageManager._claim_tick) and can be hit.
            self.manager.bed_shield_hint(self, by_player)
            return False
        self._last_attacker = attacker      # set first: _on_death (below) reads it
        if self.is_guard and (not by_player or self.GUARD_ARMOR_VS_PLAYER):
            amount = crafting.apply_armor_reduction(amount, self.GUARD_ARMOR_SET)   # iron armour
        swing = (self.attacking, self._attack_t, self._attack_hit_done, self._attack_cd_t)
        landed = MeleeMonster.take_damage(self, amount, attacker)
        if landed and self.is_guard and attacker is not PLAYER and attacker is not None:
            # Minecraft's HurtByTarget: remember who hurt us. The mob we are fighting hurting us
            # changes nothing; ANOTHER mob hurting us while ours has not is worth turning on.
            if attacker is self._fight_target:
                self._fight_hit_me = True
            elif self._fight_target is None or not self._fight_hit_me:
                self._revenge_mob = attacker
        if landed and self.is_guard and swing[0]:
            # A guard does not drop its dagger because something hit it: no hit knocks the swing
            # out (that used to cancel the strike before it landed, again and again, until the
            # guard was dead without ever hitting).  This now includes the PLAYER's hits: a sword
            # swings every 0.25 s but a hit also reset the guard's attack cooldown to >= 0.35 s,
            # so a player who kept hitting a guard stun-locked it -- it stood there taking hits
            # and never swung back.
            self.attacking, self._attack_t, self._attack_hit_done, self._attack_cd_t = swing
            self._hurt_start_ms = None       # still swinging: no flinch (and none popping up after it)
        if landed:
            if self.manager is not None:
                self._hurt_at = self.manager.gp._playtime
            self._care = None                # a fight cancels any treatment / rest
            self.sleeping = False
            self._leave_bed()
            if self.manager is not None:
                self.manager.on_villager_hurt(self, amount, by_player)
            elif by_player:
                self.provoke(alert_allies=True)
            else:
                self.panic(6.0)
        return landed

    def _hit_stun_s(self) -> float:
        # A guard never loses its attack to a hit ("paralysis" would let a player stun-lock it,
        # the same bug the swing restore in take_damage guards against). Civilians do.
        return 0.0 if self.is_guard else self.HIT_STUN_S

    def apply_knockback(self, direction, strength: float = 4.5, time: float = 0.12):
        if self.is_guard:
            strength *= self.GUARD_KNOCKBACK_MUL     # shoved a little, never sent flying mid-fight
            # ...and never frozen for long.  A hit used to stun a guard for the full 0.12 s while the
            # player's sword lands every 0.25 s: the guard was shoved back ~5 px per hit, had barely
            # 0.13 s to walk ~4 px forward again, so it stood in front of the player taking hits
            # and never got close enough to swing.  A short stagger keeps it in the fight.
            time = min(time, self.GUARD_KNOCK_MAX_S)
        super().apply_knockback(direction, strength, time)

    def die_of_poison(self) -> None:
        """Ate a suspicious soup: dies on the spot. No hit, no knockback, no panic from being
        struck, and the village does NOT blame the player (no reputation loss, no alarm --
        see VillageManager.on_villager_killed). Only hitting a villager yourself does."""
        if self.dying:
            return
        self._poisoned = True
        self._last_attacker = PLAYER
        self.hp = 0
        self.killed_by = PLAYER
        self.dying = True
        self._dying_t = 0.0
        self._hit_t = 0.0
        self._hp_bar_t = 0.0
        self._on_death()

    def _on_death(self) -> None:
        self._leave_bed()
        super()._on_death()
        if self.manager is not None:
            killer = self._last_attacker
            self.manager.on_villager_killed(self, by_player=(killer is None or killer is PLAYER))

    _real_player_rect = None

    def _start_attack(self, angle: float) -> None:
        """An angry guard chases the player's REMEMBERED position when it has lost sight of them,
        and used to swing there too -- hitting air while the player was already far away. Only
        start a swing at the player when they are really within (a little more than) reach."""
        real = self._real_player_rect
        if (self.provoked and self._defend_target is None and real is not None
                and not self.dying):
            d = pygame.Vector2(real.center).distance_to(self.rect.center)
            if d > self.attack_radius(angle, 0.0) + 0.35 * self.tile_size:
                return
        super()._start_attack(angle)

    def consume_melee_hit(self, player_rect: pygame.Rect) -> bool:
        # GamePanel feeds every monster the PLAYER's rect. A guard that is busy
        # fighting a monster must not clip the player standing in the arc.
        if not self.provoked:
            return False
        return super().consume_melee_hit(player_rect)

    # ── Speech ──────────────────────────────────────────────────────────

    def say(self, text: str, seconds: float = 3.0) -> None:
        self._speech = text
        self._speech_t = seconds
        self._speech_total = max(0.01, seconds)
        # The villager's voice ("huh?") plays only here, i.e. only when they speak.
        if text and self.manager is not None:
            self.manager.villager_voice(self, 0.6)

    @property
    def is_female(self) -> bool:
        """Stable per villager (same one every run / after a save): picks which
        voice set they use. The elf sprite is the same for everyone, so this is
        derived from their key rather than stored anywhere."""
        return bool(hashlib.md5(self.vid.encode("utf-8")).digest()[0] & 1)

    def _tick_speech(self, dt: float) -> None:
        if self._speech_t > 0:
            self._speech_t = max(0.0, self._speech_t - dt)
        if self._greet_cd > 0:
            self._greet_cd = max(0.0, self._greet_cd - dt)
        if self._huh_cd > 0:
            self._huh_cd = max(0.0, self._huh_cd - dt)

    # ── Update ──────────────────────────────────────────────────────────

    def update(self, dt, player_rect, colliders_for_rect, tile_w, tile_h, is_blocked_tile,
               other_monster_rects=(), reachable_check=None, other_monsters=()):
        mgr = self.manager
        if mgr is None:      # not bound to a village: just an ordinary elf
            return super().update(dt, player_rect, colliders_for_rect, tile_w, tile_h, is_blocked_tile,
                                  other_monster_rects, reachable_check, other_monsters)
        blocked = mgr.door_blocked(is_blocked_tile)
        # Walking treats a closed door as open (villagers open it). SEEING does not:
        # closed doors and walls block sight exactly as they do for the monsters.
        self._sight_blocked = is_blocked_tile
        self._mob_blocked = mgr.door_sealed(is_blocked_tile)
        # The world's connected-component shortcut (same_component) treats every
        # CLOSED door as a wall, so it would call a bedroom "unreachable" from the
        # street. Villagers open doors themselves, so they skip that check.
        reachable_check = None
        self._tick_speech(dt)
        self._bob_t += dt
        self._real_player_rect = player_rect          # where the player REALLY is (see _start_attack)
        if self.provoked and not self.dying:
            player_rect = self._perceived_player_rect(dt, player_rect,
                                                      mgr.can_see_rect(self, player_rect))
        if self.dying or self._knock_t > 0 or self.provoked:
            # Fighting guards, knockback and the death animation: stock elf code.
            self._leave_bed()
            if self.provoked:
                self.sleeping = False
            return super().update(dt, player_rect, colliders_for_rect, tile_w, tile_h, blocked,
                                  other_monster_rects, reachable_check, other_monsters)
        self._life(dt, player_rect, colliders_for_rect, tile_w, tile_h, blocked,
                   other_monster_rects, reachable_check, other_monsters)

    # -- helpers ---------------------------------------------------------

    def _tile(self) -> tuple[int, int]:
        return (int(self.rect.centerx) // self.tile_size, int(self.rect.centery) // self.tile_size)

    SHARED_GOAL_NEAR_TILES = 1.7     # close enough to the goal to share it with somebody already there
    SHARED_GOAL_HOLDER_TILES = 0.6   # ...that somebody counts as "on" the goal this near its centre
    SHARED_GOAL_CROWD_TILES = 1.3    # ...and I stop this far from them (no pushing into their body)

    def _goal_taken_by_settled(self, gx, gy, to_len) -> bool:
        """Is somebody already standing still ON the goal tile (a guard watching a waypoint,
        say) while I am close? Two elves can't both stand on the same spot, and "arrived"
        means within half a tile of the exact centre -- which the newcomer can never reach.
        It used to keep shoving at the one on the spot while keep-right, yielding and the
        separation push all fought over the same pixels: a vibrating pair. So being close
        and next to them is good enough; the newcomer just stands beside them."""
        ts = self.tile_size
        if to_len > self.SHARED_GOAL_NEAR_TILES * ts:
            return False
        gc = pygame.Vector2((gx + 0.5) * ts, (gy + 0.5) * ts)
        me = pygame.Vector2(self.rect.center)
        for o in self.manager._live_villagers():
            if o is self or o.dying or o.sleeping or o._in_bed:
                continue
            oc = pygame.Vector2(o.rect.center)
            if oc.distance_to(gc) > self.SHARED_GOAL_HOLDER_TILES * ts:
                continue
            if Traffic.state(o).moving_t < 0.3 or o.mode == "watch":       # not walking: it holds the spot
                if oc.distance_to(me) <= self.SHARED_GOAL_CROWD_TILES * ts:
                    return True
        return False

    def _walk_toward(self, dt, goal, tile_w, tile_h, blocked, reach, share_goal=False):
        """(move vector, arrived) -- A* to `goal` (a tile), arrived within half a tile.
        With `share_goal`, also arrived when somebody else already stands on the goal and I
        am right beside them (see _goal_taken_by_settled)."""
        ts = self.tile_size
        gx = max(0, min(tile_w - 1, int(goal[0])))
        gy = max(0, min(tile_h - 1, int(goal[1])))
        to = pygame.Vector2((gx + 0.5) * ts, (gy + 0.5) * ts) - pygame.Vector2(self.rect.center)
        if to.length() <= 0.5 * ts or (share_goal and self._goal_taken_by_settled(gx, gy, to.length())):
            self._path = []
            return pygame.Vector2(0, 0), True
        move = self._follow_path_to(dt, (gx, gy), tile_w, tile_h, blocked, reach)
        if move.length_squared() == 0 and to.length() <= 1.6 * ts:
            move = to.normalize()            # last bit of the approach
        return move, False

    def _idle_wander(self, dt, anchor, radius, tile_w, tile_h, blocked, reach):
        """Potter about within `radius` tiles of `anchor`; returns a slow move vector."""
        if self._idle_goal is None:
            self._idle_wait -= dt
            if self._idle_wait <= 0:
                ax, ay = anchor
                cands = []
                for dy in range(-radius, radius + 1):
                    for dx in range(-radius, radius + 1):
                        nx, ny = ax + dx, ay + dy
                        if 0 <= nx < tile_w and 0 <= ny < tile_h and not blocked(nx, ny) and not self._wet(nx, ny):
                            cands.append((nx, ny))
                if cands:
                    self._idle_goal = random.choice(cands)
                self._idle_wait = random.uniform(2.0, 5.5)
            return pygame.Vector2(0, 0)
        move, arrived = self._walk_toward(dt, self._idle_goal, tile_w, tile_h, blocked, reach)
        if arrived:
            self._idle_goal = None
            return pygame.Vector2(0, 0)
        self._stuck_walk_t += dt
        if self._stuck_walk_t > 6.0:        # could not get there: pick another spot
            self._stuck_walk_t = 0.0
            self._idle_goal = None
        return move * 0.55

    def _child_play(self, dt, anchor, tile_w, tile_h, blocked, reach):
        """A baby's idle time (Minecraft 'play' activity): pick a spot -- usually next to another
        baby, otherwise anywhere round the plaza -- RUN there, stop for a moment, repeat.
        Returns (move, speed_mul) and sets self.mode ('stroll' on the move, 'gather' resting)."""
        zero = pygame.Vector2(0, 0)
        if self._play_goal is None:
            self._play_wait -= dt
            if self._play_wait > 0:
                self.mode = "gather"
                return zero, 1.0
            self._play_goal = self._pick_play_spot(anchor, tile_w, tile_h, blocked)
            self._stuck_walk_t = 0.0
            if self._play_goal is None:
                self._play_wait = 1.0
                self.mode = "gather"
                return zero, 1.0
        move, arrived = self._walk_toward(dt, self._play_goal, tile_w, tile_h, blocked, reach)
        if arrived:
            self._play_goal = None
            self._play_wait = random.uniform(*self.CHILD_PLAY_PAUSE_S)
            self.mode = "gather"
            return zero, 1.0
        self._stuck_walk_t += dt
        if self._stuck_walk_t > 5.0:                 # cannot get there: choose another spot
            self._play_goal = None
            self._play_wait = 0.2
        self.mode = "stroll"
        return move, self.CHILD_PLAY_SPEED_MUL

    def _pick_play_spot(self, anchor, tile_w, tile_h, blocked):
        ts = self.tile_size
        here = self._tile()
        mates = [o for o in self.manager._live_villagers()
                 if o is not self and o.profession == "child" and not o.dying
                 and pygame.Vector2(o.rect.center).distance_to(self.rect.center)
                 <= self.CHILD_MATE_SIGHT_TILES * ts]
        if mates and random.random() < self.CHILD_MATE_CHANCE:
            mx, my = random.choice(mates)._tile()
            near = [(mx + dx, my + dy) for dy in range(-2, 3) for dx in range(-2, 3)
                    if (dx or dy) and 0 <= mx + dx < tile_w and 0 <= my + dy < tile_h
                    and not blocked(mx + dx, my + dy)]
            near = [t for t in near if t != here]
            if near:
                return random.choice(near)
        ax, ay = anchor
        R = self.CHILD_PLAY_RADIUS
        cands = [(ax + dx, ay + dy) for dy in range(-R, R + 1) for dx in range(-R, R + 1)
                 if 0 <= ax + dx < tile_w and 0 <= ay + dy < tile_h
                 and not blocked(ax + dx, ay + dy) and not self._wet(ax + dx, ay + dy)
                 and abs(ax + dx - here[0]) + abs(ay + dy - here[1]) >= 3]
        return random.choice(cands) if cands else None

    def _settle_at(self, dt, anchor, radius, tile_w, tile_h, blocked, reach):
        """Walk to `anchor`; once there, potter about within `radius` tiles of it.
        Returns (move, settled).

        The hysteresis matters: "arrived" means within HALF a tile of the anchor,
        but pottering takes us further than that. Without remembering that we
        already arrived, the villager would be dragged back to the exact anchor
        the very next frame, then wander off again, and so on -- a twitchy limit
        cycle that looks like being stuck. So once settled we only walk back if
        something moves us well outside the potter radius."""
        ts = self.tile_size
        centre = pygame.Vector2((anchor[0] + 0.5) * ts, (anchor[1] + 0.5) * ts)
        dist = (centre - pygame.Vector2(self.rect.center)).length()
        if self._settled != anchor:
            move, arrived = self._walk_toward(dt, anchor, tile_w, tile_h, blocked, reach)
            if arrived:
                self._settled = anchor
                self._idle_goal = None
            return move, False
        if dist > (radius + 1.6) * ts:           # shoved/dragged far away: go back
            self._settled = None
            move, _ = self._walk_toward(dt, anchor, tile_w, tile_h, blocked, reach)
            return move, False
        if radius <= 0:                           # stand on the spot (e.g. asleep by the bed)
            move, _ = self._walk_toward(dt, anchor, tile_w, tile_h, blocked, reach)
            return move, True
        return self._idle_wander(dt, anchor, radius, tile_w, tile_h, blocked, reach), True

    # -- the daily routine ----------------------------------------------

    def _life(self, dt, player_rect, colliders, tile_w, tile_h, blocked, other_rects, reach, others):
        if self._hit_t > 0:
            self._hit_t = max(0.0, self._hit_t - dt)
        if self._hp_bar_t > 0:
            self._hp_bar_t = max(0.0, self._hp_bar_t - dt)
        if self._attack_cd_t > 0:
            self._attack_cd_t = max(0.0, self._attack_cd_t - dt)
        if self.attacking:
            self._attack_t += dt
            if self._attack_t >= sum(self.ATTACK_FRAME_TIMES):
                self._finish_attack()
        if self.panic_t > 0:
            self.panic_t = max(0.0, self.panic_t - dt)

        mgr = self.manager
        # Crowd etiquette (traffic.py): `base_blocked` is the plain door-opening test, used
        # to recognise doorways; `blocked` may, for a moment after being stuck behind
        # someone, count the elves next to us as walls so A* routes AROUND them.
        base_blocked = blocked
        blocked = mgr.traffic.wrap_blocked(self, blocked)

        # The village bell rang and this elf heard it (see VillageManager.bell_alarm_for).
        bell = mgr.bell_alarm_for(self)
        if bell is not None:
            if bell["serial"] != self._bell_serial:
                self._bell_serial = bell["serial"]
                self._hear_bell()
            if not self.is_guard:
                # Hide at home for as long as the alarm lasts (the shelter logic below
                # keeps waiting while a hostile mob is still close), and no sleeping.
                self._shelter_t = max(self._shelter_t, bell["until"] - mgr.gp._playtime)
                self._alarm_t = max(self._alarm_t, 1.5)

        # A hostile mob close by: no sleeping. Civilians wake and panic (and
        # keep panicking while it stays near); guards just get out of bed and
        # deal with it through _guard_logic.
        # A player the village hates counts as a hostile mob to everybody here: civilians run
        # from them and the ring-the-bell logic reacts, exactly as with a monster. (Guards
        # still go for them through provoke(); here they merely SEE them, e.g. to raise the alarm.)
        threat_others = others
        if mgr.player_hostile(self):
            threat_others = others + [mgr.player_threat()]
        self._scan_threats(dt, threat_others, tile_w, tile_h)
        if self._hostile_nearby(others):
            self._alarm_t = self.ALARM_HOLD_S
            if not self.is_guard:
                if self.panic_t <= 0:
                    self.panic(4.0)
                else:
                    self.panic_t = max(self.panic_t, 4.0)
        elif self._alarm_t > 0:
            self._alarm_t = max(0.0, self._alarm_t - dt)

        # Once scared, a civilian stays hidden indoors for a while. Before, the moment
        # the panic timer ran out in daytime the routine sent it straight back out of the
        # door to work / the plaza -- into the monster it had just run away from.
        if not self.is_guard:
            if self.panic_t > 0:
                self._shelter_t = self.SHELTER_HOLD_S
            elif self._shelter_t > 0:
                if self._hostile_lurking(threat_others):
                    self._shelter_t = max(self._shelter_t, 5.0)    # still out there: keep waiting
                else:
                    self._shelter_t = max(0.0, self._shelter_t - dt)

        self._heal_tick(dt)
        if self._in_bed and (self.panic_t > 0 or self._alarm_t > 0 or self.leashed
                             or (not self._bed_time() and self._labor_t is None)
                             or not mgr.bed_exists(self)):
            self._leave_bed()            # morning / alarm (or the bed is gone): get up
        move = pygame.Vector2(0, 0)
        speed_mul = 1.0
        was_sleeping = self.sleeping
        self.sleeping = False
        self.at_work = False

        ring = self._bell_ring_step(dt, tile_w, tile_h, base_blocked, blocked, reach)
        # The player has the trade window open with ME: stand still and face them (Minecraft's
        # villager does). The world keeps running while the window is open, so without this he
        # carried on with his routine and walked away mid-trade.
        being_traded = mgr.is_trading_with_player(self)
        if being_traded:
            move = pygame.Vector2(0, 0)
        elif self.leashed:
            move, speed_mul = self._leash_step(dt, player_rect, tile_w, tile_h, blocked, reach)
        elif ring is not None:
            move, speed_mul = ring
        elif self.panic_t > 0:
            self.mode = "panic"
            goal = self._panic_goal(dt, threat_others, tile_w, tile_h, blocked)
            nav = blocked
            if self._flee_safe:
                # Only run through tiles we reach before the mob: never past it.
                safe = self._flee_safe
                safe.add(self._tile())
                nav = lambda x, y, _b=blocked, _s=safe: _b(x, y) or (x, y) not in _s
            move, arrived = self._walk_toward(dt, goal, tile_w, tile_h, nav, reach)
            speed_mul = self.FLEE_SPEED_MUL
            if self._cornered:
                self._scream_t -= dt
                if self._scream_t <= 0:
                    self._scream_t = random.uniform(*self.TRAPPED_SCREAM_S)
                    self.say(random.choice(self.TRAPPED_LINES), 2.2)
            if self._cornered and move.length_squared() == 0:
                # Nowhere better to run: stand still and keep an eye on the threat (no twitching).
                info = self._threat_info()
                if info:
                    ts = self.tile_size
                    to_t = pygame.Vector2((info[0][0][0] + 0.5) * ts - self.rect.centerx,
                                          (info[0][0][1] + 0.5) * ts - self.rect.centery)
                    if to_t.length_squared() > 0:
                        self._face_movement(to_t)
        elif self.is_guard:
            move, speed_mul = self._guard_logic(dt, player_rect, tile_w, tile_h, blocked, reach, others)
        else:
            move, speed_mul = self._civilian_logic(dt, tile_w, tile_h, blocked, reach)
            if bell is not None and self.mode == "to_bed":
                speed_mul = max(speed_mul, self.BELL_RUN_SPEED_MUL)    # hurry home

        # Crowd etiquette: keep right, one direction through a door at a time, step aside
        # for whoever outranks us, route around, and as a last resort walk through.
        if not (self.sleeping or self._in_bed or self.attacking or being_traded):
            sx, sy = mgr.traffic.steer(self, (move.x, move.y), dt, others, base_blocked,
                                       mgr.is_door_tile, tile_w, tile_h, mgr.gp._playtime)
            move = pygame.Vector2(sx, sy)

        # Greet / face a nearby player while standing around.
        if not self.sleeping and self.panic_t <= 0:
            mgr.maybe_greet(self, player_rect)
            if move.length_squared() == 0 and not self.attacking and self.mode != "fight":
                # (not while fighting: _guard_logic has just turned the guard to face its enemy,
                # and turning to look at the player here made it flicker between the two)
                to_p = pygame.Vector2(player_rect.center) - pygame.Vector2(self.rect.center)
                if (being_traded or (to_p.length() < 3.0 * self.tile_size
                                     and mgr.can_see_rect(self, player_rect))) and to_p.length_squared() > 0:
                    self._face_movement(to_p)
        if self.sleeping:
            self.direction = "down"
            if not was_sleeping:
                self._path = []

        if self.attacking or self.sleeping:
            move = pygame.Vector2(0, 0)
        elif self._in_bed:
            move = pygame.Vector2(0, 0)
        elif being_traded:               # not even a neighbour brushing past moves him
            move = pygame.Vector2(0, 0)
        elif move.length_squared() > 0 or self.panic_t <= 0:
            px, py = mgr.traffic.separation(self, (move.x, move.y), others, self.tile_size)
            push = pygame.Vector2(px, py)
            if push.length_squared() > 0.01:
                move = move + push * 0.7
                if move.length() > 1.0:
                    move.scale_to_length(1.0)

        if not self._in_bed:
            move = self.steer_clear(move, colliders)     # no grinding on wall corners

        moving = move.length_squared() > 0
        if moving:
            self._idle_t = 0.0
            self._face_movement(move)
        else:
            self._idle_t += dt
        if self.profession == "child":
            # A child is drawn smaller (CHILD_SCALE) but covers the same ground per second -- and a
            # lot more while it runs about (speed_mul) -- so with the adults' fixed 0.2 s per walk
            # frame it took a few tiny steps for a long distance. Step in proportion to the ground
            # covered relative to its size, i.e. the same stride-per-body-size an adult has, so the
            # legs keep up (never faster than CHILD_MIN_FRAME_TIME so a sprint stays readable).
            self.anim_frame_time = max(self.CHILD_MIN_FRAME_TIME,
                                       self.ANIM_FRAME_TIME * CHILD_SCALE / max(0.5, speed_mul))
        self._advance_walk_anim(dt, moving)
        if not self._in_bed:             # lying on the (solid) bed tile: nothing to collide-resolve
            self.stay_dry = self.panic_t <= 0 and self.mode != "fight"     # only a scared / fighting villager wades
            self.move_and_collide(move * self.speed * speed_mul * dt, colliders)
            self._keep_inside_map(tile_w, tile_h)

    def _leash_step(self, dt, player_rect, tile_w, tile_h, blocked, reach):
        """On the player's lead: stand by them when close, hurry after them when they get
        ahead, and let the lead snap if they get too far away."""
        from dungeonscraft.gameplay import nomads
        ts = self.tile_size
        self.mode = "leash"
        d = (pygame.Vector2(player_rect.center) - pygame.Vector2(self.rect.center)).length() / ts
        if d > nomads.LEASH_BREAK_TILES:
            self.manager.break_leash(self)
            return pygame.Vector2(0, 0), 1.0
        if d <= nomads.LEASH_SLACK_TILES:
            self._path = []
            return pygame.Vector2(0, 0), 1.0
        goal = (player_rect.centerx // ts, player_rect.centery // ts)
        move, _arrived = self._walk_toward(dt, goal, tile_w, tile_h, blocked, reach)
        return move, (nomads.LEASH_RUN_MUL if d > nomads.LEASH_RUN_TILES else 1.0)

    def _draw_leash(self, screen: pygame.Surface, camera_offset: pygame.Vector2) -> None:
        """A rope from the player to the villager he is leading."""
        gp = self.manager.gp
        a = pygame.Vector2(gp.player.rect.center) - camera_offset
        b = pygame.Vector2(self.rect.centerx, self.rect.centery - self.tile_size * 0.1) - camera_offset
        w = 2                                    # a thin rope: 2 px core, 3 px dark edge
        pygame.draw.line(screen, (58, 36, 20), a, b, w + 1)
        pygame.draw.line(screen, (176, 128, 76), a, b, w)

    def _keep_inside_map(self, tile_w: int, tile_h: int) -> None:
        """Last-resort physical guard: never let the hitbox leave the loaded map.

        It is NOT how villagers stay in the world any more. VillageManager.freeze_outside()
        unloads a villager (exact position saved) as soon as its centre gets within
        UNLOAD_MARGIN_TILES (3) of the map edge, i.e. before this clamp (2 tiles) can ever
        move it. This clamp used to be what "adjusted" villagers after a chunk shift, dragging
        them to the map edge and corrupting their saved position."""
        ts = self.tile_size
        m = self.MAP_EDGE_MARGIN_TILES * ts
        x = max(m, min(tile_w * ts - m - self.rect.w, self.pos.x))
        y = max(m, min(tile_h * ts - m - self.rect.h, self.pos.y))
        if x != self.pos.x or y != self.pos.y:
            self.pos.x, self.pos.y = x, y
            self.rect.x, self.rect.y = int(x), int(y)

    # ── Shifts & healing ────────────────────────────────────────────────

    def _bed_time(self) -> bool:
        """Is it this elf's time to be in bed? Civilians: the night. Guards: their
        off-duty shift (see VillageManager.guard_off_duty)."""
        if self.is_guard:
            return self.manager.guard_off_duty(self)
        return self.manager.phase() == "sleep"

    def _heal_rate(self) -> float:
        """HP per second this elf is recovering right now (0 = not at all)."""
        if self._care == "treat":
            return self._treat_rate                 # the alchemist's potion
        now = self.manager.gp._playtime
        if (now - self._hurt_at < self.HEAL_CALM_S or self.panic_t > 0 or self.provoked
                or self.attacking or getattr(self, "mode", "") in ("fight", "search", "panic")):
            return 0.0                              # no healing in (or right after) a fight
        if self._in_bed:
            return self.SLEEP_HEAL_PER_S
        if (self._care == "rest" and getattr(self, "mode", "") == "rest"
                and self.manager.plaza_fire_exists(self)):
            return self.FIRE_HEAL_PER_S
        return 0.0 if self.is_guard else self.CIVILIAN_HEAL_PER_S

    def _heal_tick(self, dt: float) -> None:
        if self.hp >= self.max_hp or self.dying:
            self._heal_acc = 0.0
            return
        self._heal_acc += self._heal_rate() * dt
        whole = int(self._heal_acc)
        if whole:
            self._heal_acc -= whole
            self.hp = min(self.max_hp, self.hp + whole)

    def _update_relief(self) -> None:
        """A badly wounded guard with no alchemist at hand is relieved: it goes to bed to
        sleep it off and the other guard takes over its post (even if that one was off
        duty, asleep). Ends when it has mended, or if its bed is gone."""
        mgr = self.manager
        frac = self.hp / max(1, self.max_hp)
        if self._relieved:
            if not mgr._partner_guards(self):
                # Our partner died while we were in bed: nobody is left to hold the post.
                self._relieved = False
                self.say(random.choice(("Someone has to keep watch.", "I can't rest now. Back to my post.")), 2.5)
            elif frac >= self.RELIEF_UNTIL or not mgr.bed_exists(self):
                self._relieved = False
            return
        now = mgr.gp._playtime
        # With the plaza campfire gone there is no fire to rest by either, so a guard
        # goes to bed already at the milder CARE_BELOW level.
        limit = self.WOUNDED_BELOW if mgr.plaza_fire_exists(self) else self.CARE_BELOW
        if (frac < limit and now - self._hurt_at >= 5.0
                and self._care not in ("to_healer", "treat")
                and mgr.find_healer(self) is None
                and mgr.bed_exists(self) and mgr.can_relieve(self)):
            self._relieved = True
            self._care = None
            self.say(random.choice(("I need to lie down. Cover for me.", "Too hurt to stand watch...")), 2.5)

    def _guard_care(self, dt, tile_w, tile_h, blocked, reach):
        """A wounded guard on duty looks after itself: the alchemist's potion by day
        when he is about, otherwise a rest by the plaza campfire. Returns
        (move, speed_mul) while busy with that, or None when it is not needed."""
        mgr = self.manager
        ts = self.tile_size
        now = mgr.gp._playtime
        frac = self.hp / max(1, self.max_hp)
        if self._care is None:
            if frac > self.CARE_BELOW or now - self._hurt_at < 5.0:   # catch your breath first
                return None
            if mgr.find_healer(self) is not None:
                self._care = "to_healer"
                self.say(random.choice(("That needs a potion.", "Better see the alchemist.")), 2.5)
            elif mgr.plaza_fire_exists(self):
                self._care = "rest"
                self.say(random.choice(("I need to rest a bit.", "Time to sit by the fire.")), 2.5)
            else:
                return None          # no alchemist, no campfire: nothing to heal with here
            self._care_t = 0.0
        self._care_t += dt

        if self._care in ("to_healer", "treat"):
            healer = mgr.find_healer(self) if self._care == "to_healer" else self._healer_ref
            if healer is None or healer.dying or self._care_t > 45.0:
                self._care = "rest"; self._care_t = 0.0
                return pygame.Vector2(0, 0), 1.0
            gap = pygame.Vector2(healer.rect.center) - pygame.Vector2(self.rect.center)
            if self._care == "to_healer":
                # "Arrived" = close AND nothing in between: a wall or a CLOSED door does not
                # count (before, a guard standing outside the alchemist's house was "treated"
                # through the wall, or froze there if its goal tile was unusable).
                my_t, ht = self._tile(), (healer.rect.centerx // ts, healer.rect.centery // ts)
                sb = self._sight_blocked
                clear = sb is None or has_line_of_sight(my_t[0], my_t[1], ht[0], ht[1], sb)
                if gap.length() > 1.7 * ts or not clear:
                    self.mode = "to_healer"
                    goal = self._care_goal(healer, tile_w, tile_h, blocked)
                    return self._follow_path_to(dt, goal, tile_w, tile_h, blocked, reach), 1.0
                # arrived: the alchemist stops what he is doing and treats the guard
                self._care, self._care_t, self._healer_ref = "treat", 0.0, healer
                self._treat_rate = max(0.0, (self.max_hp - self.hp)) / self.POTION_S
                healer._busy_t = self.POTION_S + 0.3
                healer._face_movement(-gap) if gap.length_squared() else None
                self._face_movement(gap) if gap.length_squared() else None
                healer.say(random.choice(("Hold still... drink this.", "This will sting a little.")), 2.5)
            self.mode = "treat"
            healer._busy_t = max(healer._busy_t, 0.3)
            if self._care_t >= self.POTION_S:
                self.hp = self.max_hp
                self._care, self._treat_rate, self._healer_ref = None, 0.0, None
                healer._busy_t = 0.0
                self.say("Good as new. Thanks!", 2.5)
                healer.say("Mind yourself out there.", 2.5)
            return pygame.Vector2(0, 0), 1.0

        # rest by the campfire on the plaza
        if not mgr.plaza_fire_exists(self):
            self._care = None            # the fire was put out / broken: nothing to rest by
            return None
        if frac >= self.REST_UNTIL or self._care_t > 90.0:
            self._care = None
            self.say("Back on my feet.", 2.0)
            return None
        spot = mgr.tile_of(self, "plaza")
        move, settled = self._settle_at(dt, spot, 1, tile_w, tile_h, blocked, reach)
        self.mode = "rest" if settled else "to_fire"
        return move, 0.8

    _healer_ref = None

    def _care_goal(self, healer, tile_w, tile_h, blocked):
        """Where to walk to reach the healer: his own tile when it can be a path goal,
        otherwise the nearest free tile beside him. (A* returns NO path at all when the
        goal tile counts as blocked -- e.g. the alchemist's tile is one of the 'elves
        beside me are walls' tiles of the crowd logic, or he stands on his workstation
        edge -- and the guard then stood still outside the house, never opening the door.)"""
        ts = self.tile_size
        ht = (healer.rect.centerx // ts, healer.rect.centery // ts)
        if not blocked(*ht):
            return ht
        me = self._tile()
        best, best_d = ht, None
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                n = (ht[0] + dx, ht[1] + dy)
                if n == ht or not (0 <= n[0] < tile_w and 0 <= n[1] < tile_h) or blocked(*n):
                    continue
                d = (n[0] - me[0]) ** 2 + (n[1] - me[1]) ** 2
                if best_d is None or d < best_d:
                    best, best_d = n, d
        return best

    def _hear_bell(self) -> None:
        """First reaction to a bell ring: wake up, drop whatever we were doing."""
        self._ring = None                 # somebody else got there first
        self.sleeping = False
        self._leave_bed()
        self._idle_goal = None
        self._settled = None
        self._path = []
        self._search_pt = None
        if self.is_guard:
            self.say(random.choice(("To the bell!", "On guard!", "Defend the village!")), 2.5)
        else:
            self.say(random.choice(("The bell! Take cover!", "To the houses!", "Hide!", "Danger!")), 2.5)

    def _mob_tiles(self) -> list:
        """Tiles of the hostile mobs we can see (or just saw)."""
        return [t for t, _ in self._threat_info()]

    def _bell_ring_step(self, dt, tile_w, tile_h, base_blocked, blocked, reach):
        """Decide whether to run to the village bell and ring it, and do it.

        Returns (move, speed_mul) while on the way to / standing at the bell (this
        takes priority over panicking, patrolling and the daily routine), or None
        when there is nothing to do and the normal behaviour should carry on."""
        mgr = self.manager
        if self._ring_cd > 0:
            self._ring_cd = max(0.0, self._ring_cd - dt)
        if self._ring_roll_t > 0:
            self._ring_roll_t = max(0.0, self._ring_roll_t - dt)
        st = self._ring
        guard = self.is_guard
        mx, my = self._tile()

        if st is None:
            # --- should we start? (cheap checks first) ---------------------
            if (self._ring_cd > 0 or self._ring_roll_t > 0 or not self._seen
                    or self.sleeping or self._in_bed or self.attacking or self._busy_t > 0):
                return None
            self._ring_roll_t = self.BELL_RING_ROLL_S
            if mgr.village_alarm_left(self) > self.BELL_REALARM_S:
                return None                                   # already on alert: nothing to announce
            chance = self.BELL_RING_CHANCE_GUARD if guard else self.BELL_RING_CHANCE
            if random.random() >= chance:
                return None                                   # not this time
            mobs = self._mob_tiles()
            if not mobs:
                return None
            near = min(math.hypot(t[0] - mx, t[1] - my) for t in mobs)
            if near < (self.BELL_RING_MIN_MOB_GUARD_TILES if guard else self.BELL_RING_MIN_MOB_TILES):
                return None                                   # too close: flee / fight instead
            found = mgr.bell_for_villager(
                self, base_blocked,
                self.BELL_RING_REACH_GUARD_TILES if guard else self.BELL_RING_REACH_TILES)
            if found is None:
                self._ring_roll_t = self.BELL_RING_RETRY_S    # no bell in reach: don't keep looking
                return None
            bell_t, stand = found
            if min(math.hypot(t[0] - stand[0], t[1] - stand[1]) for t in mobs) < self.BELL_RING_MOB_AT_BELL_TILES:
                return None                                   # the mob is at the bell: not running into it
            if not mgr._walkable_to(self, stand, base_blocked):
                self._ring_roll_t = self.BELL_RING_RETRY_S
                return None
            self._ring = st = {"bell": bell_t, "stand": stand, "t": 0.0, "hold": 0.0}
            self._path = []
            self._idle_goal = None
            self._settled = None
            self._search_pt = None
            self.say("Raise the alarm!" if guard else random.choice(
                ("Monster! The bell!", "I'll ring the bell!", "Alarm! Alarm!")), 2.5)

        # --- on the way / at the bell ---------------------------------------
        st["t"] += dt
        w = mgr.gp.world
        mobs = self._mob_tiles()
        close = (bool(mobs) and st["hold"] <= 0
                 and min(math.hypot(t[0] - mx, t[1] - my) for t in mobs) < self.BELL_RING_ABORT_TILES)
        alerted = mgr.village_alarm_left(self) > self.BELL_REALARM_S
        if (w.wall_torches.get(st["bell"]) != "Bl" or st["t"] > self.BELL_RING_TIMEOUT_S
                or close or alerted or self.sleeping):
            self._ring = None                                 # too dangerous / done by someone else / unreachable
            self._ring_cd = self.BELL_RING_RETRY_S
            return None

        move, arrived = self._walk_toward(dt, st["stand"], tile_w, tile_h, blocked, reach)
        if not arrived:
            self.mode = "to_bell"
            return move, (self.BELL_RING_RUN_GUARD_MUL if guard else self.BELL_RING_RUN_MUL)

        # Beside the bell: turn to face it, a short beat, then ring.
        bx, by = st["bell"]
        dx, dy = bx - mx, by - my
        if abs(dx) >= abs(dy):
            self.direction = "right" if dx > 0 else "left"
        else:
            self.direction = "down" if dy > 0 else "up"
        self.mode = "ring"
        st["hold"] += dt
        if st["hold"] >= self.BELL_RING_HOLD_S:
            # Did we run here because of the player (a hated one counts as a threat), or a mob?
            about_player = any(getattr(m, "is_player_proxy", False) for m in self._seen)
            rang = mgr.villager_rings_bell(self, st["bell"], about_player)
            self._bell_serial = mgr._bell_serial              # we rang it: skip the "heard it" reaction
            self._ring = None
            self._ring_cd = self.BELL_RING_COOLDOWN_S if rang else self.BELL_RING_RETRY_S
            if rang:
                if about_player:
                    lines = (("Intruder! To arms!", "Seize the outlaw!") if guard else
                             ("Outlaw! Guards!", "Stay away from us!", "He's attacking us!"))
                else:
                    lines = (("To arms!",) if guard else
                             ("Danger! Take cover!", "Monsters! Hide!", "Everyone inside!"))
                self.say(random.choice(lines), 2.5)
        return pygame.Vector2(0, 0), 1.0

    def _guard_search(self, bell, dt, tile_w, tile_h, blocked, reach):
        """Guards on bell alert don't just stand at the bell: they SWEEP the village.
        Each claims the nearest unsearched point of the alarm's search grid (so
        guards fan out instead of all checking the same spot), walks there, looks
        around, ticks it off and claims the next; when every point is done the
        sweep starts over. A hostile seen on the way is handled by _guard_logic
        first, and one that slips out of sight is hunted down at its last
        known position."""
        mgr = self.manager
        gp = mgr.gp
        now = gp._playtime
        mem = self._threat_mem
        if mem is not None:                                   # chase what we just lost sight of
            move, arrived = self._walk_toward(dt, mem[0], tile_w, tile_h, blocked, reach)
            if arrived:
                self._threat_mem = None
            else:
                self.mode = "search"
                return move, 1.3
        if self._search_pt is None:
            pt = self._claim_search_point(bell, now, tile_w, tile_h, blocked)
            if pt is None:                                    # everything checked: sweep again
                bell["searched"].clear()
                bell["claimed"].clear()
                pt = self._claim_search_point(bell, now, tile_w, tile_h, blocked)
            if pt is None:                                    # nowhere reachable at all
                self.mode = "watch"
                return pygame.Vector2(0, 0), 1.0
            self._search_pt, self._search_t = pt, 0.0
        i, w_tile = self._search_pt
        goal = gp._world_to_local(*w_tile)
        self._search_t += dt
        move, arrived = self._walk_toward(dt, goal, tile_w, tile_h, blocked, reach)
        if arrived:
            self.mode = "search"
            self._search_look = getattr(self, "_search_look", 0.0) + dt
            if self._search_look >= 1.2:                      # looked around: next point
                self._search_look = 0.0
                bell["searched"].add(i)
                self._search_pt = None
                if random.random() < 0.25:
                    self.say(random.choice(("Clear!", "Nothing here.", "Keep looking!")), 2.0)
            return pygame.Vector2(0, 0), 1.0
        if self._search_t > 14.0:                             # can't get there: skip it
            bell["searched"].add(i)
            self._search_pt = None
        self.mode = "search"
        return move, 1.3

    def _claim_search_point(self, bell, now, tile_w, tile_h, blocked):
        """Nearest search point nobody else is on (or whose claimant gave up), moved
        to a free tile if it lands on a wall. Returns (index, world tile) or None."""
        gp = self.manager.gp
        mx, my = gp._local_to_world(*self._tile())
        best = None
        for i, (wx, wy) in enumerate(bell["points"]):
            if i in bell["searched"]:
                continue
            owner = bell["claimed"].get(i)
            if owner is not None and owner[0] != self.vid and now - owner[1] < 10.0:
                continue
            lx, ly = gp._world_to_local(wx, wy)
            spot = None
            for r in range(0, 4):                             # nearest free tile within 3
                for dy in range(-r, r + 1):
                    for dx in range(-r, r + 1):
                        nx, ny = lx + dx, ly + dy
                        if max(abs(dx), abs(dy)) == r and 0 <= nx < tile_w and 0 <= ny < tile_h \
                                and not blocked(nx, ny):
                            spot = (nx, ny)
                            break
                    if spot:
                        break
                if spot:
                    break
            if spot is None:
                bell["searched"].add(i)
                continue
            d = math.hypot(wx - mx, wy - my)
            if best is None or d < best[0]:
                best = (d, i, gp._local_to_world(*spot))
        if best is None:
            return None
        bell["claimed"][best[1]] = (self.vid, now)
        return best[1], best[2]

    def _vid_rand(self) -> float:
        """A stable 0..1 number for this villager (same every run, unlike hash())."""
        import zlib
        return (zlib.crc32(self.vid.encode()) % 1000) / 1000.0

    def _bedtime_reached(self, mgr) -> bool:
        """Each villager heads home at its own time in the evening, not all at once."""
        from dungeonscraft.gameplay.village_manager import PH_HOME, PH_SLEEP
        f = mgr.frac()
        return f >= PH_HOME + (PH_SLEEP - PH_HOME) * (0.25 + 0.7 * self._vid_rand())

    def _night_owl_spot_is_home(self) -> bool:
        return self._vid_rand() < 0.5

    def _on_break(self, mgr) -> bool:
        """Short strolls during the working day: ~10 s out of every 40 s, staggered per villager."""
        t = float(mgr.gp._playtime) + self._vid_rand() * 40.0
        return (t % 40.0) < 10.0

    def _civilian_logic(self, dt, tile_w, tile_h, blocked, reach, force_sleep=False):
        mgr = self.manager
        phase = mgr.phase()
        home = mgr.tile_of(self, "home")

        # Busy treating a wounded guard (see _guard_care): stand still and tend them.
        if self._busy_t > 0:
            self._busy_t -= dt
            self.mode = "treat"
            return pygame.Vector2(0, 0), 1.0

        # Scared recently (see _life): wait it out at home instead of walking back out.
        if self._shelter_t > 0 and phase not in ("sleep", "home"):
            move, settled = self._settle_at(dt, home, 1, tile_w, tile_h, blocked, reach)
            self.mode = "hide" if settled else "to_bed"
            return move, 1.0

        # Expecting a baby: go to your OWN bed, lie down for a little while ("sleeping" with the z's),
        # and give birth there -- the baby then appears in the bed reserved for it and the parent gets
        # up again (see VillageManager.is_expecting / give_birth). Not at night: then it simply
        # sleeps as usual and the baby comes in the morning.
        if mgr.is_expecting(self) and not force_sleep and phase != "sleep":
            if self._in_bed and self._labor_t is not None:
                self._labor_t -= dt
                self.sleeping = True
                self.mode = "sleep"
                if self._labor_t <= 0:
                    mgr.give_birth(self)
                    if mgr.is_expecting(self):          # no free bed for the baby yet: keep lying, retry
                        self._labor_t = 2.0
                    else:
                        self.sleeping = False
                        self._leave_bed()
                return pygame.Vector2(0, 0), 1.0
            if not self._in_bed:
                move, settled = self._settle_at(dt, home, 0, tile_w, tile_h, blocked, reach)
                self.mode = "to_bed"
                if settled:
                    if mgr.bed_exists(self):
                        if self._enter_bed():
                            self.sleeping = True
                            self.mode = "sleep"
                            self._labor_t = mgr.LABOR_BED_S
                    else:
                        mgr.give_birth(self)            # no bed of its own: it happens where it stands
                return move, 1.0

        # Minecraft-style errands of an UNEMPLOYED villager: it walks to the free workstation it
        # picked and takes up that profession on arrival ("job"), or to its barracks bed, where the
        # manager swears it in as a guard ("post"). Jobs wait for daytime; posts do not.
        if self.profession == "commoner" and not self._in_bed and not force_sleep:
            err = mgr.errand(self)
            if err is not None and (err[1] == "post" or phase != "sleep"):
                tile, kind = err
                move, settled = self._settle_at(dt, tile, 0 if kind == "job" else 1,
                                                tile_w, tile_h, blocked, reach)
                self.mode = "to_work"
                if settled and kind == "job":
                    mgr.take_job(self)
                return move, 1.0

        # Food lying on the ground (dropped by the player): the closest hungry villager picks it up.
        food = mgr.food_goal(self) if (phase != "sleep" and not force_sleep and not self._in_bed) else None
        if food is not None:
            move, settled = self._settle_at(dt, food, 0, tile_w, tile_h, blocked, reach)
            self.mode = "to_food"
            mgr.eat_drop(self)
            return move, 1.0

        # A pair that wants a baby walks over to each other first (see VillageManager._breeding).
        meet = mgr.meeting_spot(self) if (phase != "sleep" and not force_sleep and not self._in_bed) else None
        if meet is not None:
            move, settled = self._settle_at(dt, meet, 1, tile_w, tile_h, blocked, reach)
            self.mode = "meet"
            return move, 1.0

        if phase in ("sleep", "home") or force_sleep:
            # With a hostile mob close (see MONSTER_ALARM_TILES) it is too
            # tense to lie down: wait up at home instead of going to bed.
            can_sleep = (phase == "sleep" or force_sleep) and self._alarm_t <= 0
            # Own bed destroyed? Look for a free one in the village (Minecraft style);
            # if there is none the elf simply stays up at home instead of "sleeping"
            # on the floor next to where the bed used to be.
            if can_sleep and not self._in_bed and not mgr.resolve_bed(self, blocked):
                can_sleep = False
            if can_sleep and self._in_bed:
                self.sleeping = True                  # tucked in until morning
                self.mode = "sleep"
                return pygame.Vector2(0, 0), 1.0
            if phase == "home" and not force_sleep and not self._in_bed and not self._bedtime_reached(mgr):
                # Evening free time (Minecraft: villagers wander about before bed instead of all
                # shutting themselves indoors at once): stroll round the plaza or near the house
                # until this villager's own bedtime.
                if self._night_owl_spot_is_home():
                    anchor, rad = home, 5
                else:
                    anchor, rad = mgr.tile_of(self, "plaza"), 6
                if self.profession == "child":           # babies play instead of ambling
                    move, mul = self._child_play(dt, anchor, tile_w, tile_h, blocked, reach)
                    return move, mul
                move, settled = self._settle_at(dt, anchor, rad, tile_w, tile_h, blocked, reach)
                self.mode = "stroll" if settled else "to_plaza"
                return move, 1.0
            move, settled = self._settle_at(dt, home, 0 if can_sleep else 1,
                                            tile_w, tile_h, blocked, reach)
            if not settled:
                self.mode = "to_bed"
            elif can_sleep:
                self.sleeping = True
                self.mode = "sleep"
                if not self._enter_bed():   # lie down (refused if the bed is gone / the player is in it)
                    self.sleeping = False   # stay up; resolve_bed finds another bed next frame
                    self.mode = "home"
            else:
                self.mode = "home"
            return move, 1.0

        work = mgr.tile_of(self, "work") if (self.trades and mgr.has_job(self)) else None
        if phase in ("work", "wake") and work is not None:
            # Not glued to the workstation: every so often a villager takes a short stroll
            # round the village and comes back (still counts as at work while close by).
            rad = 6 if self._on_break(mgr) else 1
            move, settled = self._settle_at(dt, work, rad, tile_w, tile_h, blocked, reach)
            wc = pygame.Vector2((work[0] + 0.5) * self.tile_size, (work[1] + 0.5) * self.tile_size)
            near = pygame.Vector2(self.rect.center).distance_to(wc) <= 3 * self.tile_size
            self.mode = "work" if (settled and near) else ("stroll" if settled else "to_work")
            self.at_work = settled and near
            return move, 1.0

        # Midday gathering, or no job to go to: hang about the plaza (loosely).
        spot = mgr.tile_of(self, "plaza")
        if self.profession == "child":                   # babies run about and play
            return self._child_play(dt, spot, tile_w, tile_h, blocked, reach)
        move, settled = self._settle_at(dt, spot, 4, tile_w, tile_h, blocked, reach)
        self.mode = "gather" if settled else "to_plaza"
        return move, 1.0

    # -- guards ----------------------------------------------------------

    def _guard_logic(self, dt, player_rect, tile_w, tile_h, blocked, reach, others):
        mgr = self.manager
        ts = self.tile_size

        # Resolve a swing that is in progress against any hostile monster in the arc.
        if self.attacking and not self._attack_hit_done:
            for m in others:
                if not self._is_threat(m):
                    continue
                if MeleeMonster.consume_melee_hit(self, m.rect):
                    if m.take_damage(self.attack_damage, attacker=self):
                        self._last_hit_dealt_t = mgr.gp._playtime
                        snd = getattr(getattr(mgr, "gp", None), "sound", None)
                        if snd is not None:
                            snd.play_at("hit", m.rect.centerx, m.rect.centery)   # guard lands a blow
                    push = pygame.Vector2(m.rect.center) - pygame.Vector2(self.rect.center)
                    if push.length_squared() > 0:
                        m.apply_knockback(push, *self.GUARD_HIT_KNOCKBACK)
                    break

        target = self._pick_threat(others, blocked, tile_w, tile_h)
        if target is not None:
            self.mode = "fight"
            self._care = None
            return self._guard_fight_step(target, dt, tile_w, tile_h, blocked, reach, others)
        self._slot_angle = None         # fight over: the next one picks its spot afresh

        # The village bell rang: every guard (even a sleeping one) goes hunting --
        # threats in sight were already handled first, above.
        bell = mgr.bell_alarm_for(self)
        if bell is not None:
            return self._guard_search(bell, dt, tile_w, tile_h, blocked, reach)
        self._search_pt = None

        # Shifts: the guard that is off duty goes home to bed (and mends while it
        # sleeps); the one on duty keeps watch. See VillageManager.guard_off_duty.
        self._update_relief()
        off = mgr.guard_off_duty(self)
        if off:
            self._care = None
            self._end_roam()                # shift over: a sortie is called off
            self._was_off_duty = True
            return self._civilian_logic(dt, tile_w, tile_h, blocked, reach, force_sleep=True)
        if self._was_off_duty:
            self._was_off_duty = False
            self.say(random.choice(("Back on watch.", "My shift. All quiet?", "Morning... I mean, evening.")), 2.5)

        # Hurt? Go and get patched up (alchemist, or the fire).
        care = self._guard_care(dt, tile_w, tile_h, blocked, reach)
        if care is not None:
            self._end_roam()                # wounded: go and get patched up instead
            return care

        # Patrol: walk to a waypoint, stand watch a moment, move on.
        pts = mgr.patrol_tiles(self)
        if not pts:
            return self._civilian_logic(dt, tile_w, tile_h, blocked, reach)
        if self._roam_active:                       # out on a sortie: carry on with it
            roam = self._guard_roam(dt, tile_w, tile_h, blocked, reach)
            if roam is not None:
                return roam
        if not self._patrol_seeded:
            # The two guards of a village start on OPPOSITE corners of the loop (and both
            # walk it the same way round), so they never begin face to face.
            self._patrol_seeded = True
            self._patrol_i = (self.guard_index % 2) * (len(pts) // 2)
        self._patrol_i %= len(pts)
        move, arrived = self._walk_toward(dt, pts[self._patrol_i], tile_w, tile_h, blocked, reach,
                                          share_goal=True)
        if arrived:
            self.mode = "watch"
            self._patrol_wait -= dt
            if self._patrol_wait <= 0:
                self._patrol_wait = random.uniform(3.0, 7.0)
                if self._start_roam(tile_w, tile_h, blocked):
                    return pygame.Vector2(0, 0), 1.0
                self._patrol_i = self._next_patrol_index(pts)
            return pygame.Vector2(0, 0), 1.0
        self.mode = "patrol"
        return move, 0.9

    # -- sorties: guards are not chained to the patrol loop -----------------

    def _roam_allowed(self) -> bool:
        """May this guard leave its loop right now?  Healthy, and the village keeps a guard
        at home: no sortie while the other guard is out (the last guard never goes far)."""
        if self.hp < self.max_hp * self.ROAM_MIN_HP_FRAC:
            return False
        for g in self.manager._partner_guards(self):
            if g._roam_active:
                return False
        return True

    def _pick_roam_point(self, origin, tile_w, tile_h, blocked, min_d, max_d):
        """A reachable far point `min_d`..`max_d` tiles from `origin`, well inside the
        loaded map (so the guard is not frozen at the rim), or None."""
        mgr = self.manager
        m = self.ROAM_EDGE_TILES
        plaza = mgr.tile_of_plaza(self)
        far_cap = ((self.ROAM_MAX_TILES if mgr._partner_guards(self) else self.ROAM_MAX_TILES_ALONE)
                   + self.ROAM_HOME_SLACK)
        for _ in range(8):
            ang = random.uniform(0.0, math.tau)
            d = random.uniform(min_d, max_d)
            t = (int(origin[0] + math.cos(ang) * d), int(origin[1] + math.sin(ang) * d))
            if not (m <= t[0] < tile_w - m and m <= t[1] < tile_h - m):
                continue
            if math.hypot(t[0] - plaza[0], t[1] - plaza[1]) > far_cap:
                continue                              # never wander off beyond the sortie range
            if blocked(*t) or self._wet(*t) or not mgr._walkable_to(self, t, blocked):
                continue
            return t
        return None

    def _start_roam(self, tile_w, tile_h, blocked) -> bool:
        """Called when a guard has finished a watch stop on its loop.  Maybe go on a sortie."""
        night = self.manager.phase() == "sleep"
        if random.random() >= (self.ROAM_CHANCE_NIGHT if night else self.ROAM_CHANCE_DAY):
            return False
        if not self._roam_allowed():
            return False
        far = self.ROAM_MAX_TILES if self.manager._partner_guards(self) else self.ROAM_MAX_TILES_ALONE
        goal = self._pick_roam_point(self.manager.tile_of_plaza(self), tile_w, tile_h, blocked,
                                     self.ROAM_MIN_TILES, far)
        if goal is None:
            return False
        self._roam_active = True
        self._roam_goal = goal
        self._roam_legs = random.randint(*self.ROAM_LEGS)
        self._roam_t = 0.0
        self._roam_look = 0.0
        self._roam_stuck = 0.0
        self.say(random.choice(("I'll take a look around.", "Checking the road.",
                                "Something's out there...", "Going for a walk.")), 2.5)
        return True

    def _end_roam(self) -> None:
        """Sortie over: the guard simply resumes its loop (which walks it back home)."""
        self._roam_active = False
        self._roam_goal = None
        self._roam_look = 0.0
        self._path = []

    def _guard_roam(self, dt, tile_w, tile_h, blocked, reach):
        """One frame of a sortie -> (move, speed_mul), or None when it is over.
        walk out -> stand and look around (turning head) -> next far point or home."""
        zero = pygame.Vector2(0, 0)
        self._roam_t += dt
        if (self._roam_t > self.ROAM_MAX_S or not self._roam_allowed_to_continue()):
            self._end_roam()
            return None

        if self._roam_look > 0.0:                    # at a far point: stand watch, turn about
            self._roam_look -= dt
            self._roam_look_turn -= dt
            if self._roam_look_turn <= 0.0:
                self._roam_look_turn = random.uniform(0.7, 1.4)
                self.direction = random.choice(
                    [d for d in ("left", "right", "up", "down") if d != self.direction])
            self.mode = "scout"
            if self._roam_look <= 0.0:
                self._roam_legs -= 1
                if self._roam_legs <= 0:
                    self._end_roam()
                    return None
                nxt = self._pick_roam_point(self._tile(), tile_w, tile_h, blocked, *self.ROAM_HOP_TILES)
                if nxt is None:
                    self._end_roam()
                    return None
                self._roam_goal = nxt
                self._roam_stuck = 0.0
            return zero, 1.0

        goal = self._roam_goal
        if goal is None:
            self._end_roam()
            return None
        move, arrived = self._walk_toward(dt, goal, tile_w, tile_h, blocked, reach)
        self.mode = "roam"
        if arrived:
            self._roam_goal = None
            self._roam_look = random.uniform(*self.ROAM_LOOK_S)
            self._roam_look_turn = 0.0
            return zero, 1.0
        if move.length_squared() == 0:
            self._roam_stuck += dt
        else:
            self._roam_stuck = max(0.0, self._roam_stuck - dt * 0.5)
        if self._roam_stuck > self.ROAM_STUCK_S:     # cannot get there: give this leg up
            self._end_roam()
            return None
        return move, 1.0

    def _roam_allowed_to_continue(self) -> bool:
        """A sortie is cut short when the guard gets hurt badly (it limps home to be patched
        up -- see _guard_care) or its shift ends and it must go to bed."""
        if self.hp < self.max_hp * 0.4:
            return False
        if self.manager.guard_off_duty(self):
            return False
        return True

    def _next_patrol_index(self, pts) -> int:
        """Next waypoint of the patrol loop: always forwards (never back towards the other
        guard), and never one the other guard is standing near or is already heading for."""
        n = len(pts)
        mates = self.manager._partner_guards(self)

        def taken(i: int) -> bool:
            wp = pts[i]
            for g in mates:
                gx, gy = g._tile()
                if max(abs(gx - wp[0]), abs(gy - wp[1])) <= 2:
                    return True
                if g.mode in ("patrol", "watch") and pts[g._patrol_i % n] == wp:
                    return True
            return False

        i = (self._patrol_i + random.choice((1, 1, 1, 2))) % n
        for _ in range(n):
            if not taken(i):
                return i
            i = (i + 1) % n
        return (self._patrol_i + 1) % n

    # -- sensing: what can this elf actually SEE? -----------------------

    def _scan_threats(self, dt, others, tile_w, tile_h) -> None:
        """Refresh `_seen` (hostile mobs in clear line of sight) and the short
        memory of where one was last seen.

        Monsters only notice you with an unobstructed view (pathfinding.
        has_line_of_sight), so elves get the very same rule: walls and CLOSED
        doors block sight. An elf indoors with the door shut does not know
        about the zombie outside, so it stays put instead of opening the door
        and running out into it."""
        if self._threat_mem is not None:
            self._threat_mem[2] -= dt
            if self._threat_mem[2] <= 0:
                self._threat_mem = None
        self._scan_t -= dt
        if self._scan_t > 0:
            self._seen = [m for m in self._seen if not m.dying]
            return
        self._scan_t = self.SCAN_EVERY_S * random.uniform(0.8, 1.2)

        sb = self._sight_blocked
        ts = self.tile_size
        reach = self.FLEE_SIGHT_TILES * ts
        cx, cy = self.rect.center
        mx, my = self._tile()
        seen = []
        for m in others:
            if not self._is_threat(m):
                continue
            d = math.hypot(m.rect.centerx - cx, m.rect.centery - cy)
            if d > reach:
                continue
            mt = (int(m.rect.centerx) // ts, int(m.rect.centery) // ts)
            if sb is None or has_line_of_sight(mx, my, mt[0], mt[1], sb):
                seen.append((d, m))
        seen.sort(key=lambda p: p[0])
        self._seen = [m for _, m in seen]
        if self._seen:
            m = self._seen[0]
            self._threat_mem = [(int(m.rect.centerx) // ts, int(m.rect.centery) // ts),
                                float(getattr(m, "speed", 50.0)), self.THREAT_MEMORY_S]

    def _hostile_nearby(self, others) -> bool:
        """True while a hostile mob we can SEE is within MONSTER_ALARM_TILES."""
        r = self.MONSTER_ALARM_TILES * self.tile_size
        cx, cy = self.rect.center
        for m in self._seen:
            if not m.dying and math.hypot(m.rect.centerx - cx, m.rect.centery - cy) <= r:
                return True
        return False

    def _hostile_lurking(self, others) -> bool:
        """True while ANY hostile mob is within SHELTER_HEAR_TILES -- no line of sight
        needed (you can hear a zombie groaning outside the wall). Only used to decide
        when it is safe to come back out; seeing is still what triggers panic."""
        r = self.SHELTER_HEAR_TILES * self.tile_size
        cx, cy = self.rect.center
        for m in others:
            if self._is_threat(m) and math.hypot(m.rect.centerx - cx, m.rect.centery - cy) <= r:
                return True
        return False

    def _threat_info(self) -> list:
        """[(tile, speed_px_s)] of the mobs to run from: everything in sight,
        or -- for a few seconds after losing sight -- where the last one was."""
        ts = self.tile_size
        if self._seen:
            return [((int(m.rect.centerx) // ts, int(m.rect.centery) // ts),
                     float(getattr(m, "speed", 50.0))) for m in self._seen]
        if self._threat_mem is not None:
            return [(self._threat_mem[0], self._threat_mem[1])]
        return []

    # -- fleeing: where to run, and how --------------------------------

    def _panic_goal(self, dt, others, tile_w, tile_h, blocked):
        """Where a panicking civilian runs.

        Nothing in sight (or remembered) -> home, to hide. Otherwise it plans an
        escape (see _plan_flee) and re-plans every FLEE_GOAL_HOLD_S as the mob
        moves, or as soon as it gets there."""
        mgr = self.manager
        home = mgr.tile_of(self, "home")
        threats = self._threat_info()
        if not threats:
            self._flee_goal = None
            self._flee_safe = None
            self._cornered = False
            self.cowering = False
            return home
        me = self._tile()
        self._flee_goal_t -= dt
        arrived = (self._flee_goal is not None
                   and math.hypot(self._flee_goal[0] - me[0], self._flee_goal[1] - me[1]) < 1.5)
        # Running free: pick a fresh spot as soon as we get there. Cornered, "arriving" is the
        # whole point (every spot is within 1.5 tiles in a small room), so re-planning on it
        # made the villager flip between spots every frame; there it only re-plans on the timer.
        if (self._flee_goal is None or self._flee_goal_t <= 0
                or (arrived and not self._cornered)):
            goal, safe = self._plan_flee(me, threats, home, others, tile_w, tile_h, blocked)
            self._flee_goal, self._flee_safe = goal, safe
            hold = self._trapped_hold if self._cornered else self.FLEE_GOAL_HOLD_S
            self._flee_goal_t = hold * random.uniform(0.85, 1.2)
        return self._flee_goal or home

    def _plan_flee(self, me, threats, home, others, tile_w, tile_h, blocked):
        """Pick the best tile to run to. Returns (goal_tile, safe_tiles).

        How it thinks, instead of "the point on a circle furthest from the mob":

        1. REAL walking distances. Both the elf and each mob get a Dijkstra map,
           so a spot across a wall is "far" for the mob as well as for us. The
           mob's map treats closed doors as walls (monsters can't open them), so a
           house whose door we shut behind us is a perfect hiding place.
        2. A RACE. A tile is only a candidate if we get there before the mob does
           (using the mob's real speed vs our sprint), so the escape route never
           runs past or towards it. `safe_tiles` is that set; the path stays inside.
        3. SCORING of the candidates: how much earlier we arrive than the mob,
           how far the mob has to walk, a big bonus for tiles it cannot reach at
           all (sealed house), a bonus for being out of its line of sight, being
           near a guard or home, and a penalty for dead ends.
        """
        ts = self.tile_size
        sb = self._sight_blocked or blocked       # for line of sight
        mb = self._mob_blocked or sb             # for where a mob can walk (doors are walls)
        inf = float("inf")
        my_speed = max(1.0, self.speed * self.FLEE_SPEED_MUL)
        ratio = max(s for _, s in threats) / my_speed          # mob speed relative to ours
        mob_tiles = [(max(0, min(tile_w - 1, t[0])), max(0, min(tile_h - 1, t[1]))) for t, _ in threats]
        cap = self.FLEE_SIGHT_TILES + self.FLEE_PLAN_TILES + 4

        # (0) Walled in with the threat? (the player blocked the door of the house we are in).
        # An enclosed walkable area that the threat stands inside leaves no escape to race for.
        room = grid_costs([me], blocked, tile_w, tile_h, 12, max_nodes=400)
        if len(room) < self.TRAPPED_ROOM_MAX_TILES and any(t in room for t in mob_tiles):
            return self._plan_trapped(me, mob_tiles, room, blocked, tile_w, tile_h)
        self._cornered = False
        self.cowering = False

        # (1) how long the mob(s) need to reach every tile (doors are walls for them)
        mob_cost = grid_costs(mob_tiles, mb, tile_w, tile_h, cap, max_nodes=2200)

        # (2) tiles we reach first. MARGIN keeps us a step clear of its reach.
        margin = 1.2

        def gate(tile, cost):
            return cost * ratio + margin < mob_cost.get(tile, inf)

        mine = grid_costs([me], blocked, tile_w, tile_h, self.FLEE_PLAN_TILES, gate=gate)
        cornered = len(mine) < 6
        if cornered:        # the mob is on top of us: no clear race, just get away from it
            mine = grid_costs([me], blocked, tile_w, tile_h, 8)

        guards = [(g.rect.centerx // ts, g.rect.centery // ts) for g in others
                  if getattr(g, "is_guard", False) and not g.dying and g is not self]
        prev = self._flee_goal

        def cheap(tile, c):
            mc = mob_cost.get(tile)
            sealed = mc is None
            mc = cap if sealed else mc
            lead = min(mc - c * ratio, 14.0)
            sc = lead + 0.35 * min(mc, 30.0) - 0.12 * c
            if sealed:
                sc += 10.0
            dh = math.hypot(tile[0] - home[0], tile[1] - home[1])
            if dh < 2.5:
                sc += 2.0
            sc -= self.FLEE_LEASH_PULL * max(0.0, dh - self.FLEE_LEASH_TILES)   # stay near the village
            if prev is not None and math.hypot(tile[0] - prev[0], tile[1] - prev[1]) < 2.0:
                sc += 1.5                  # a little loyalty: do not flip-flop between spots
            return sc, sealed

        scored = []
        for tile, c in mine.items():
            if tile == me or (c < 3.0 and not cornered):
                continue
            if mb(tile[0], tile[1]):
                continue                   # a door tile: we want to be INSIDE, door shut behind us
            m_ = self.MAP_EDGE_MARGIN_TILES
            if not (m_ <= tile[0] < tile_w - m_ and m_ <= tile[1] < tile_h - m_):
                continue                   # never flee to the edge of the loaded map
            if math.hypot(tile[0] - home[0], tile[1] - home[1]) > self.FLEE_HARD_LEASH_TILES:
                continue                   # ...nor out of the village's surroundings
            sc, sealed = cheap(tile, c)
            scored.append((sc, tile, sealed))
        if not scored:
            return None, None
        scored.sort(key=lambda p: -p[0])

        # (3) the finer (costlier) checks only for the best few
        best, best_sc = None, -1e9
        for sc, tile, sealed in scored[:24]:
            if not sealed:
                if not any(has_line_of_sight(mt[0], mt[1], tile[0], tile[1], sb) for mt in mob_tiles):
                    sc += 3.0              # out of its sight: it has to lose us
                free = sum(1 for dx, dy, _ in _NEIGHBOURS
                           if 0 <= tile[0] + dx < tile_w and 0 <= tile[1] + dy < tile_h
                           and not blocked(tile[0] + dx, tile[1] + dy))
                if free <= 3:
                    sc -= 3.0              # dead end: do not get trapped in it
            if any(math.hypot(tile[0] - gx, tile[1] - gy) <= 7 for gx, gy in guards):
                sc += 2.5                  # guards deal with the monster
            if sc > best_sc:
                best, best_sc = tile, sc
        return best, set(mine)

    def _plan_trapped(self, me, mob_tiles, room, blocked, tile_w, tile_h):
        """Walled in with the threat: pick the spot of the room that keeps us farthest from it.

        * Steps closer than TRAPPED_KEEP_AWAY_TILES to the threat are vetoed, so the route to
          the spot goes AROUND it when the room is wide enough, never through it.
        * Hysteresis: we stay put unless the new spot is TRAPPED_MIN_GAIN_TILES farther from
          the threat than where we stand. No gain -> goal = our own tile -> the villager stands
          still and cowers (see _life) instead of twitching between equal corners.
        Returns (goal_tile, safe_tiles) like _plan_flee."""
        self._cornered = True
        keep = self.TRAPPED_KEEP_AWAY_TILES

        def away(tile):
            return min(math.hypot(tile[0] - t[0], tile[1] - t[1]) for t in mob_tiles)

        reach = grid_costs([me], blocked, tile_w, tile_h, 12, max_nodes=400,
                           gate=lambda tile, c: away(tile) >= keep)
        reach[me] = 0.0
        here = away(me)
        best_away = max(away(t) for t in reach)

        def flee_to_farthest():
            best, best_sc = me, here
            for tile, c in reach.items():
                sc = away(tile) - 0.05 * c
                if tile == self._flee_goal:
                    sc += 0.5                      # a little loyalty to the current spot
                if sc > best_sc + (self.TRAPPED_MIN_GAIN_TILES if best == me else 0.0):
                    best, best_sc = tile, sc
            return best

        if here <= self.TRAPPED_NEAR_TILES:
            # The threat is right on top of it: dodge to the spot of the room farthest from it,
            # and look again soon, so it keeps slipping away as you close in.
            self._trapped_hold = self.TRAPPED_REPLAN_NEAR_S * random.uniform(0.85, 1.2)
            best = flee_to_farthest()
        else:
            # Panic, not paralysis: dart between the spots of the room that keep a good distance
            # from the threat -- a real run each time, a new spot every second or two.
            self._trapped_hold = random.uniform(*self.TRAPPED_REPLAN_FAR_S)
            floor = max(keep + 0.5, self.TRAPPED_SCURRY_SHARE * best_away)
            spots = [t for t in reach
                     if away(t) >= floor
                     and math.hypot(t[0] - me[0], t[1] - me[1]) >= self.TRAPPED_SCURRY_MIN_HOP]
            best = random.choice(spots) if spots else flee_to_farthest()
        self.cowering = best == me
        return best, set(reach)

    def _is_threat(self, m) -> bool:
        return (m is not self and not getattr(m, "is_villager", False) and not isinstance(m, Elf)
                and not m.dying and getattr(m, "is_hostile", False))

    def _pick_threat(self, others, blocked, tile_w, tile_h):
        """The hostile mob this guard should be fighting right now (or None).

        Minecraft logic: a guard picks the nearest mob it sees as its FIRST target and then keeps
        it. In a horde the "nearest" one changes every frame, and swapping to it each time is what
        made guards turn on the spot between three mobs until they died without landing a hit.
        The target is only given up when
        * it is lost: dead, gone, beyond sight / leash (with a little hysteresis so one sitting on
          the edge does not flip in and out) or out of line of sight for GUARD_TARGET_GRACE_S
          (until then self._target_unseen is True and the guard walks to where it was last seen);
        * ANOTHER mob hurts the guard while the current target has not (_revenge_mob);
        * (safety valve) no blow has landed on it for GUARD_UNREACHABLE_S and some other mob is in
          sight -- a mob across water / a wall that the guard can never reach.
        """
        ts = self.tile_size
        mgr = self.manager
        now = mgr.gp._playtime
        on_alert = mgr.bell_alarm_for(self) is not None
        sight = (self.GUARD_BELL_SIGHT_TILES if on_alert else self.GUARD_SIGHT_TILES) * ts
        mine = pygame.Vector2(self.rect.center)
        my_tile = self._tile()
        sight_test = self._sight_blocked or blocked
        held = self._fight_target
        if held is not None and not self._is_threat(held):
            held = None                                  # dead / gone / no longer hostile

        visible = []                                     # (distance, mob) of every threat in view
        held_visible, held_in_range = False, False
        for m in others:
            if not self._is_threat(m):
                continue
            is_held = m is held
            d = (pygame.Vector2(m.rect.center) - mine).length()
            lim = sight * (self.GUARD_SIGHT_HYSTERESIS if is_held else 1.0)
            if d > lim:
                continue
            # The leash only stops a guard CHASING mobs out into the wilderness. A mob that is
            # attacking this very guard is a different matter: at the village's edge it used to sit
            # just outside the 20-tile circle, so the guard simply did not see it as a threat, kept
            # walking its patrol / back to its post while being hit from behind (knocked about =
            # "vibrating") and was killed without ever swinging back.
            engaged = (getattr(m, "target", None) is self
                       and d <= self.GUARD_DEFEND_TILES * ts)
            leash = self.GUARD_LEASH_TILES + (2 if is_held else 0)
            if not engaged and mgr.tiles_from_plaza(self, m.rect.center) > leash:
                continue
            if is_held:
                held_in_range = True
            mt = (m.rect.centerx // ts, m.rect.centery // ts)
            if not has_line_of_sight(my_tile[0], my_tile[1], mt[0], mt[1], sight_test):
                continue
            visible.append((d, m))
            if is_held:
                held_visible = True
        nearest = min(visible, key=lambda t: t[0])[1] if visible else None

        # Someone else hurt us while our target had not: turn on them (if we can see them).
        revenge = self._revenge_mob
        self._revenge_mob = None
        pick = None
        if revenge is not None and self._is_threat(revenge) and any(m is revenge for _d, m in visible):
            pick = revenge
        elif held is not None and held_visible:
            pick = held                                  # stay on the first target
            if now - max(self._fight_since, self._last_hit_dealt_t) > self.GUARD_UNREACHABLE_S:
                others_in_view = [(d, m) for d, m in visible if m is not held]
                if others_in_view:                       # safety valve: it cannot be reached
                    pick = min(others_in_view, key=lambda t: t[0])[1]

        if pick is None and held is None and nearest is not None:
            pick = nearest                               # nothing yet: the nearest is the first target

        if pick is not None:
            if pick is not self._fight_target:           # a fresh target: forget the old one's history
                self._fight_since = now
                self._fight_hit_me = pick is revenge
            self._fight_target = pick
            self._fight_seen_at = now
            self._fight_last_tile = (pick.rect.centerx // ts, pick.rect.centery // ts)
            self._target_unseen = False
            return pick

        # Nothing in sight. Keep hunting the one we had for a moment longer.
        if (held is not None and held_in_range and self._fight_last_tile is not None
                and now - self._fight_seen_at < self.GUARD_TARGET_GRACE_S):
            self._fight_target = held
            self._target_unseen = True
            return held

        # The old target is lost (or there never was one). Take the nearest visible mob as the
        # new FIRST target right away, so the guard does not drop out of the fight for a frame.
        self._fight_hit_me = False
        self._target_unseen = False
        if nearest is not None:
            self._fight_target = nearest
            self._fight_since = now
            self._fight_seen_at = now
            self._fight_last_tile = (nearest.rect.centerx // ts, nearest.rect.centery // ts)
            return nearest
        self._fight_target = None
        return None

    # ── Guard combat: positioning ────────────────────────────────────────

    def _guard_fight_step(self, target, dt, tile_w, tile_h, blocked, reach, others):
        """One frame of fighting `target`. Returns (move, speed_mul).

        This used to be hand-rolled: A* to the mob's OWN tile (a moving goal, ending inside its
        body), a cardinal 'step in' rule inside 1.8 tiles, and a stand-still rule once a swing
        was possible. Those three controllers handed over to each other at hard boundaries and
        the mob never stood still, so the guard dithered at every boundary and walked into
        the mob instead of beside it.

        Now it uses the same positioning code the monsters use (MeleeMonster._chase): claim ONE
        spot on the ring round the mob (kept until it is taken), walk to it, stop and face the
        mob, swing when ready -- the jab is aimed at the exact angle to the mob, so it lands from
        any side, diagonals included; if the other guard already holds that spot, take a free one
        further round; never cut through the mob to reach its far side. A shove or a hop just
        changes the spot slightly and the guard glides to the new one.
        """
        ts = self.tile_size
        if self.attacking:                      # mid-swing: facing and feet are locked
            return pygame.Vector2(0, 0), 1.0

        if self._target_unseen:                 # out of sight for a moment: go to where it was
            gx, gy = self._fight_last_tile
            goal = (max(0, min(tile_w - 1, gx)), max(0, min(tile_h - 1, gy)))
            if self._tile() == goal:
                self._path = []
                return pygame.Vector2(0, 0), 1.0
            move = self._follow_path_to(dt, goal, tile_w, tile_h, blocked, None)
            return move, self.GUARD_APPROACH_MUL

        to_t = pygame.Vector2(target.rect.center) - pygame.Vector2(self.rect.center)
        if to_t.length_squared() == 0:          # exactly on top of each other: split by id
            to_t = pygame.Vector2(1 if id(self) > id(target) else -1, 0)
        move = self._chase(dt, target.rect, to_t, to_t.length(), tile_w, tile_h, blocked, None, others)
        return move, (self.GUARD_APPROACH_MUL if move.length_squared() > 0 else 1.0)

    def _ally_holds_slot(self, o) -> bool:
        """Slot-claim rule for GUARDS: the other guard (fighting the same mob) holds the part of the
        ring round that mob it is standing on, so the two take different sides. (The monsters' version
        only looks at monsters chasing the same target as this one, which never matches a guard.)

        (The old `_strike_direction` override is gone: a guard now aims its jab at the exact angle to
        the mob, and the 4-way facing it is drawn with already has hysteresis, so a hopping slime on a
        45 degree line no longer makes it flicker between two poses.)"""
        if not self.is_guard:
            return super()._ally_holds_slot(o)
        return (o is not self and getattr(o, "is_guard", False) and not o.dying
                and o.mode == "fight" and o._fight_target is self._fight_target
                and o._slot_angle is not None)

    # ── Drawing: badge, speech bubble, name tag, Zzz ────────────────────

    def draw(self, screen: pygame.Surface, camera_offset: pygame.Vector2):
        dy = self.draw_dy
        if dy or self.draw_dx:   # lying in bed: drawn lower, exactly like the sleeping player
            camera_offset = pygame.Vector2(camera_offset.x - self.draw_dx, camera_offset.y - dy)
        super().draw(screen, camera_offset)
        if self.dying or self.manager is None:
            return
        if self.leashed:
            self._draw_leash(screen, camera_offset)
        self._draw_overlay(screen, camera_offset)

    def _head_anchor(self, camera_offset):
        nw, nh = self._base_size
        return (self.rect.centerx - int(camera_offset.x),
                self.rect.bottom - nh - int(camera_offset.y))

    def _draw_overlay(self, screen, camera_offset) -> None:
        mgr = self.manager
        sx, sy = self._head_anchor(camera_offset)
        ts = self.tile_size
        y = sy - 2

        # Profession badge (hidden while asleep / talking -- the bubble replaces it)
        prof = trading.PROFESSIONS.get(self.profession)
        # Settings > Villager Icons can switch the badge off (speech bubbles and name tags stay).
        icons_on = getattr(getattr(mgr.gp, "settings", None), "show_villager_icons", True)
        if (icons_on and prof and prof.badge and not self.sleeping and self._speech_t <= 0
                and not self.hovered):
            icon_px = max(10, int(ts * 0.5))
            icon = mgr.icon(prof.badge, icon_px)
            if icon is not None:
                bob = int(math.sin(self._bob_t * 2.2) * 1.5)
                bg = pygame.Surface((icon_px + 4, icon_px + 4), pygame.SRCALPHA)
                pygame.draw.circle(bg, (20, 16, 28, 150), (bg.get_width() // 2, bg.get_height() // 2),
                                   bg.get_width() // 2)
                screen.blit(bg, (sx - bg.get_width() // 2, y - bg.get_height() + bob))
                screen.blit(icon, (sx - icon_px // 2, y - icon_px - 2 + bob))
                y -= icon_px + 6

        if self._care == "treat":                       # drinking the alchemist's potion
            icon_px = max(10, int(ts * 0.55))
            icon = mgr.icon("potion", icon_px) or mgr.icon("red_potion", icon_px)
            if icon is not None:
                bob = int(math.sin(self._bob_t * 5.0) * 2)
                screen.blit(icon, (sx - icon_px // 2, y - icon_px - 2 + bob))
                y -= icon_px + 6

        if self.sleeping:
            font = mgr.font
            phase = (self._bob_t * 0.9) % 3.0
            for i in range(3):
                t = (phase - i) % 3.0
                if t < 2.0:
                    a = int(255 * (1 - t / 2.0))
                    z = font.render("z" if i % 2 else "Z", True, (200, 220, 255))
                    z.set_alpha(a)
                    screen.blit(z, (sx + 4 + i * 5, y - 6 - int(t * 7)))
            y -= 18

        if self._speech_t > 0:
            y = self._draw_bubble(screen, sx, y, self._speech, 255 if self._speech_t > 0.4
                                  else int(255 * self._speech_t / 0.4))

        if self.hovered:
            self._draw_nametag(screen, sx, y, camera_offset)

    def _draw_bubble(self, screen, sx, y, text, alpha) -> int:
        font = self.manager.font
        txt = font.render(text, True, (36, 28, 44))
        pad = 4
        w, h = txt.get_width() + pad * 2, txt.get_height() + pad * 2
        bubble = pygame.Surface((w, h + 5), pygame.SRCALPHA)
        pygame.draw.rect(bubble, (250, 246, 236, 235), (0, 0, w, h), border_radius=5)
        pygame.draw.rect(bubble, (60, 48, 72, 255), (0, 0, w, h), width=1, border_radius=5)
        pygame.draw.polygon(bubble, (250, 246, 236, 235), [(w // 2 - 3, h - 1), (w // 2 + 3, h - 1), (w // 2, h + 4)])
        bubble.blit(txt, (pad, pad))
        bubble.set_alpha(alpha)
        screen.blit(bubble, (sx - w // 2, y - h - 5))
        return y - h - 8

    def _draw_nametag(self, screen, sx, y, camera_offset) -> None:
        mgr = self.manager
        lvl = ""
        if self.trades and self.record is not None:
            lvl = f" ({self.record.trade.level_name})"
        title = trading.PROFESSIONS[self.profession].title
        line1 = mgr.font.render(self.display_name, True, (255, 244, 214))
        line2 = mgr.font_tiny.render(title + lvl, True, (190, 210, 230))
        hint = mgr.hover_hint(self)
        w = max(line1.get_width(), line2.get_width()) + 10
        h = line1.get_height() + line2.get_height() + 6
        tag = pygame.Surface((w, h), pygame.SRCALPHA)
        pygame.draw.rect(tag, (22, 18, 30, 215), (0, 0, w, h), border_radius=5)
        pygame.draw.rect(tag, (120, 100, 150, 255), (0, 0, w, h), width=1, border_radius=5)
        tag.blit(line1, ((w - line1.get_width()) // 2, 3))
        tag.blit(line2, ((w - line2.get_width()) // 2, 3 + line1.get_height()))
        screen.blit(tag, (sx - w // 2, y - h))
        if hint:
            col = (150, 235, 150) if mgr.hint_ok(self) else (235, 170, 150)
            ht = mgr.font_tiny.render(hint, True, col)
            hb = pygame.Surface((ht.get_width() + 8, ht.get_height() + 4), pygame.SRCALPHA)
            pygame.draw.rect(hb, (22, 18, 30, 205), hb.get_rect(), border_radius=4)
            hb.blit(ht, (4, 2))
            feet_y = self.rect.bottom - int(camera_offset.y)
            screen.blit(hb, (sx - hb.get_width() // 2, feet_y + 2))