"""
villager_human.py
-----------------
VillagerHuman: a villager of a HUMAN village or city.  It is a Villager in every way that
matters to the game (schedule, beds, doors, bell, trading, panic, standing...) with:

* its own art: assets/npc/human_<kind>[_f]/ -- one sprite set per profession and gender instead of
  the elf's recoloured cloak (the king and queen have a single gender each);
* ELDERS: noticeably slower than everybody else -- walking AND fleeing -- and they do next to
  nothing: they doze at night, through the morning and through the midday heat, and sit on their
  doorstep in between;
* the KING and QUEEN: tough (20 HP), spend the day beside their thrones; the village manager
  charges a lot of standing for hitting them and the whole city for killing them;
* NOBLES: a little sturdier than a commoner, otherwise they promenade;
* GUARDS: fight exactly like the player -- the same reach (1.4 tiles from the body centre) and the
  same 80 degree swing arc (core/combat.PLAYER_*) -- hit for 4 and wear a full iron armour set whose
  protection applies against EVERY attacker, the player included.
"""
from __future__ import annotations

from pathlib import Path

import pygame

from dungeonscraft.core import combat
from dungeonscraft.core.image_loader import load_frames
from dungeonscraft.entities.monster import MOVE_DIRECTION_ORDER
from dungeonscraft.entities.villager import Villager

# profession -> art folder suffix  (assets/npc/human_<suffix>)
_ART = {"smith": "blacksmith", "commoner": "commoner", "farmer": "farmer", "builder": "builder",
        "alchemist": "alchemist", "prospector": "prospector", "librarian": "librarian", "guard": "guard",
        "child": "child",
        "elder": "elder", "noble": "noble", "king": "king", "queen": "queen"}
_FIXED_GENDER = {"king": False, "queen": True}      # these two have no "_f" / plain twin

_ART_CACHE: dict = {}                               # (folder, scale) -> (frames, attack, death, death_left)


def _art_folder(profession: str, female: bool) -> str:
    base = "human_" + _ART.get(profession, "commoner")
    if profession in _FIXED_GENDER:
        return base
    return base + ("_f" if female else "")


class VillagerHuman(Villager):
    # ── Guards: the player's own swing, 4 damage, full armour that also works against the player ──
    ATTACK_REACH_TILES = 1.0                                   # a full tile from the body centre, no further
    ATTACK_ARC_DEGREES = combat.PLAYER_ATTACK_ARC_DEGREES      # 80 degrees
    GUARD_DAMAGE = 4
    GUARD_ARMOR_VS_PLAYER = True                               # (see Villager.take_damage)

    # ── The rest of the cast ──
    ROYAL_HP = 20
    NOBLE_HP = 8
    ELDER_SPEED = 21                   # px/s at scale 1 (an ordinary villager: Villager.SPEED = 38)
    ELDER_FLEE_SPEED_MUL = 1.15        # ...and an elder "runs" only a little faster than it walks
    ELDER_BELL_RUN_MUL = 1.1
    ELDER_NAP_PHASES = ("wake", "gather")      # lies down in the morning and at midday (plus the night)
    ROYAL_DAY_PHASES = ("wake", "work", "gather")

    vid = ""                           # read by _apply_palette while the base class is still constructing

    # (no SPRITE_NAME: the elf's monster/ sprite loader is never used, see _load_sprites)

    # ── Who am I? ───────────────────────────────────────────────────────
    @property
    def is_female(self) -> bool:
        if self.profession in _FIXED_GENDER:
            return _FIXED_GENDER[self.profession]
        return super().is_female

    @property
    def is_elder(self) -> bool:
        return self.profession == "elder"

    @property
    def FLEE_SPEED_MUL(self):          # noqa: N802 -- overrides the class constant of Villager
        return self.ELDER_FLEE_SPEED_MUL if self.profession == "elder" else Villager.FLEE_SPEED_MUL

    @property
    def BELL_RUN_SPEED_MUL(self):      # noqa: N802
        return self.ELDER_BELL_RUN_MUL if self.profession == "elder" else Villager.BELL_RUN_SPEED_MUL

    # ── Art ─────────────────────────────────────────────────────────────
    def _load_sprites(self) -> None:
        """(Re)load the frames at self.scale.  The base elf loader (palette-swapped cloak) is not
        used: every human profession / gender has its own sprite folder."""
        self._apply_palette()

    def _frames_for(self, folder: str):
        key = (folder, self.scale)
        got = _ART_CACHE.get(key)
        if got is not None:
            return got
        base = Path(self.assets_dir) / folder
        move = load_frames(base / "move", folder + "{}.png", range(1, self.MOVE_FRAME_COUNT + 1), self.scale)
        per_dir = len(move) // len(MOVE_DIRECTION_ORDER)
        frames = {d: move[i * per_dir:(i + 1) * per_dir] for i, d in enumerate(MOVE_DIRECTION_ORDER)}
        # The male noble's death/ holds TWO sets: frames 1-4 face right, 5-8 face
        # left. Its hat feather is not symmetrical, so mirroring the right set for a
        # left-facing death drew the feather on the wrong side. Every other folder
        # has the usual single (right-facing) set, mirrored for left.
        directional = folder == "human_noble"
        n = self.DEATH_FRAME_COUNT
        death = load_frames(base / "death", folder + "_death{}.png",
                            range(1, (2 if directional else 1) * n + 1), self.scale)
        death_left = death[n:] if directional else None
        if directional:
            death = death[:n]
        attack = self._attack_frames(folder, frames)
        _ART_CACHE[key] = (frames, attack, death, death_left)
        return _ART_CACHE[key]

    def _attack_frames(self, folder: str, frames: dict) -> dict:
        """Only guards have a swing animation (art in <folder>/attack); for everybody else the
        walk frames stand in: they never attack, but the base class indexes the dict."""
        if not folder.startswith("human_guard"):
            return {d: list(frames[d][:3]) for d in MOVE_DIRECTION_ORDER}
        att = Path(self.assets_dir) / folder / "attack"
        du = load_frames(att, folder + "_att_d&u{}.png", range(1, 7), self.scale)
        lr = load_frames(att, folder + "_att_l&r{}.png", range(1, 7), self.scale)
        return {"down": du[0:3], "up": du[3:6], "left": lr[0:3], "right": lr[3:6]}

    def _apply_palette(self) -> None:
        folder = _art_folder(self.profession, self.is_female)
        self.frames, self.attack_frames, self.death_frames, self.death_frames_left = self._frames_for(folder)
        self._base_size = self.frames["down"][0].get_size()
        self._pristine = (self.frames, self.attack_frames, self.death_frames)
        # Per-role stats that depend on the profession (guards are set by _guard_stats)
        if self.profession == "elder":
            self.speed = self.ELDER_SPEED * max(1, self.scale)      # slower than everybody else

    def bind(self, manager, record, spec) -> None:
        super().bind(manager, record, spec)
        hp = {"king": self.ROYAL_HP, "queen": self.ROYAL_HP, "noble": self.NOBLE_HP}.get(self.profession)
        if hp:
            self.max_hp = hp
            self.hp = max(1, min(hp, record.hp if record.hp else hp))

    def _bed_time(self) -> bool:
        """When is this villager SUPPOSED to be in bed?  _life() gets anybody out of bed the moment
        this is False, so it must agree with _civilian_logic: an elder's morning lie-in and midday
        nap count as bed time too.  (Without this the nap was undone on the very next frame -- up,
        back to bed, up again -- an endless sleep / wake flicker, and a path search each time.)"""
        if self.profession == "elder":
            return self.manager.phase() == "sleep" or self.manager.phase() in self.ELDER_NAP_PHASES
        return super()._bed_time()

    # ── What they do all day ────────────────────────────────────────────
    def _civilian_logic(self, dt, tile_w, tile_h, blocked, reach, force_sleep=False):
        mgr = self.manager
        prof = self.profession
        if mgr is not None and prof in ("elder", "king", "queen") and not force_sleep:
            phase = mgr.phase()
            calm = self._shelter_t <= 0 and self._busy_t <= 0 and self._alarm_t <= 0
            if prof == "elder":
                if phase in self.ELDER_NAP_PHASES:
                    # morning lie-in / midday nap: back to bed (the base logic walks there and sleeps)
                    return super()._civilian_logic(dt, tile_w, tile_h, blocked, reach, force_sleep=True)
                if phase == "work" and calm:
                    # awake, but doing nothing: sit out on the doorstep and potter about it
                    spot = mgr.tile_of(self, "work")
                    move, settled = self._settle_at(dt, spot, 1, tile_w, tile_h, blocked, reach)
                    self.mode = "idle" if settled else "to_work"
                    return move, 0.8
            elif phase in self.ROYAL_DAY_PHASES and calm and not mgr.is_expecting(self):
                # the king and queen hold court beside their thrones all day
                spot = mgr.tile_of(self, "work")
                move, settled = self._settle_at(dt, spot, 1, tile_w, tile_h, blocked, reach)
                self.mode = "work" if settled else "to_work"
                return move, 0.8
        return super()._civilian_logic(dt, tile_w, tile_h, blocked, reach, force_sleep)