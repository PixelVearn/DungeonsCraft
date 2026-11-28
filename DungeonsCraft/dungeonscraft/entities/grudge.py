"""
grudge.py
---------
GrudgeMixin: the player-only grudge AI that village NPCs run instead of the hostile-mob target selector.

    provoke()             turn on the player (and, with alert_allies, tell neighbours who can see us)
    _perceived_player_rect  an angry villager only acts on where it last SAW the player
    _alert_nearby_elves   the cry that makes nearby guards join in
    defend_against / _scan_for_foe / _legacy_focus_rect   fighting a hostile MOB that hit us

It used to be the body of `Elf`, a class a villager (and, through it, a human guard) inherited from.  It
is a mixin now so that a human is no longer "a kind of elf": Villager lists it BEFORE MeleeMonster in its
bases, so its overrides (is_hostile, _wants_aggro, update, take_damage ...) win and its `super()` calls
reach MeleeMonster.  It needs the Monster attributes (rect, tile_size, _rng, target ...) and is not meant
to be instantiated on its own.
"""
from __future__ import annotations

import math

import pygame

from dungeonscraft.entities.monster import PLAYER, Monster
from dungeonscraft.entities.pathfinding import has_line_of_sight


class GrudgeMixin:
    """Player-only grudge / alert / defend AI of village NPCs (written for the elf, hence "elf" in
    the comments below: read it as "villager").  Mixed in BEFORE MeleeMonster -- see Villager."""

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
        return (isinstance(m, Monster) and not isinstance(m, GrudgeMixin)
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
            if other is self or not isinstance(other, GrudgeMixin) or other.dying:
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
