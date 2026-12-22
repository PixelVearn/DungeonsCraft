"""
village_manager.py
------------------
Everything about elf villages that needs the RUNNING game (as opposed to the
seed-derived layout in village_generator.py):

* RESIDENTS    -- keeps the right VillagerElf entities alive for every village in
                  the loaded 3x3 chunk window, and remembers each villager's
                  persistent state (trade stock, XP, HP, last position, dead?)
                  in a registry that is saved with the game.
* ROUTINE      -- answers the villagers' questions: what time of day is it
                  (phase), where is my bed / workstation / plaza spot in the
                  CURRENT viewport, does my job-site block still exist?
* DOORS        -- a villager shuts the doors it opened itself, once it is through. It
                  leaves doors that were already open alone (the player's, say) unless it
                  is scared (monster close, panic, hiding, village bell). Guards keep
                  shutting any open door near them.
* REPUTATION   -- per-village opinion of the player: hurting villagers lowers it,
                  trading and defending the village raises it. It scales prices,
                  and when low enough villagers refuse you and guards attack.
* TRADING      -- executes trades against the player's inventory.
* FEEDBACK     -- hover tags, "Entering <village>" banner, toasts.

GamePanel owns one instance (`gp.villages`) and calls update(dt) every frame;
see the "VILLAGES" hooks in game_panel.py.
"""
from __future__ import annotations

import math
import zlib
import random
from dataclasses import dataclass

import pygame

from dungeonscraft.gameplay import nomads
from dungeonscraft.world.composting import COMPOSTER_SYMBOLS
from dungeonscraft.gameplay import trading
from dungeonscraft.world import doors as dr
from dungeonscraft.rendering.lighting import DayNightClock
from dungeonscraft.entities.monster import PLAYER
from dungeonscraft.gameplay.trading import TradeState
from dungeonscraft.gameplay import maps
from dungeonscraft.worldgen.village_generator import (
    WALL, BARRACKS_SIGN, house_torch_tiles, farm_tiles, legacy_farm_tiles, _NAME_A, _NAME_B)
from dungeonscraft.entities.villager import Villager
from dungeonscraft.entities.villager_elf import VillagerElf
from dungeonscraft.entities.villager_human import VillagerHuman
from dungeonscraft.worldgen.village_generator import human_name
from dungeonscraft.entities.pathfinding import astar, has_line_of_sight
from dungeonscraft.entities.traffic import Traffic

DEPTH_OVERWORLD = 0
INTERACT_TILES = 2.6          # how close the player must be to talk / trade

# Daily schedule, as fractions of the day (see lighting.DayNightClock).
PH_WAKE, PH_WORK1, PH_GATHER, PH_WORK2, PH_HOME, PH_SLEEP = 0.25, 0.30, 0.46, 0.58, 0.68, 0.77

_PLAZA_SPOTS = [(-1, -1), (1, -1), (-1, 1), (1, 1), (-2, 0), (2, 0), (0, -2), (0, 2),
                (-2, -2), (2, 2), (-2, 2), (2, -2)]

LINES = {
    "farmer": ["Fresh apples today!", "The saplings are thriving.", "Care for some mutton?",
               "Good soil makes good elves."],
    "smith": ["Need something forged?", "Iron never lies.", "Good steel, fair coin.",
              "Mind the sparks."],
    "builder": ["Planks, fences, doors!", "Measure twice, cut once.", "Building something grand?",
                "Stone or timber?"],
    "alchemist": ["Potions! Fresh potions!", "Mind the fumes.", "Feeling unwell? I have a cure.",
                  "Do not drink the green one."],
    "prospector": ["Struck iron yesterday!", "The ore is calling.", "Torches! Mind the dark down there.",
                   "Got coal? I'll pay."],
    "librarian": ["Shh... quiet, please.", "Paper and books, fresh stock!", "Write your own book at my lectern.",
                  "Every great tale starts with a blank page."],
    "guard": ["Stay out of trouble.", "All quiet.", "Welcome to {village}.", "Eyes open out there."],
    "commoner": ["Lovely weather.", "Have you met the smith?", "Strange sounds from the caves lately...",
                 "Welcome, traveler!", "{village} is a good place to live.",
                 "I'm looking for work. Know of a free workstation?",
                 "Without a workstation I have no trade...",
                 "A bell and a free bed in the barracks -- that's all a guard needs."],
    "elder": ["Hm? Oh... yes, yes...", "In my day this was all fields.", "Don't wake an old man...",
              "Zzz... what? Who goes there?", "These legs are not what they were."],
    "noble": ["Do mind the carpets.", "I trust you wiped your boots.", "Nobles take no orders from commoners.",
              "The crown has my full loyalty.", "{village} owes its splendour to us."],
    "king": ["Speak, traveller. The king is listening.", "Under my crown, {village} prospers.",
             "Cause no trouble in my city.", "My guards see everything."],
    "queen": ["Welcome to {village}, traveller.", "The king and I rule with a fair hand.",
              "Do behave. My guards are watching.", "A city is only as strong as its people."],
    "child": ["Hi!", "Wanna play?", "Are you a hero?", "I'm going to be big one day!",
              "Do you have any apples?", "Hehe!"],
}
FRIENDLY = ["A friend of {village}!", "Hero of {village}!", "Good to see you again!", "The village thanks you!"]
STRANGER = ["A new face...", "Who are you, traveler?", "Keep your blade sheathed here.",
            "We don't know you yet."]
NASTY = ["We don't serve your kind!", "Keep away from me!", "Outlaw!", "Get out of {village}!"]
# What those whose job is NOT trading say to a player the village hates (rep <= REP_REFUSE).  A guard does not
# "refuse to serve" or "keep away": it arrests.  Royals and nobles call the guards.  Anyone else uses NASTY.
HOSTILE = {
    "guard": ["Halt, outlaw!", "You're under arrest!", "Drop your weapon!", "One wrong move and you're done.",
              "Leave {village} now, outlaw!", "Your crimes are known here.", "I've got my eye on you, outlaw.",
              "You are not welcome in {village}."],
    "king": ["Guards! Seize this outlaw!", "You dare show your face in my city?", "Leave {village}, outlaw. Now.",
             "Your crimes will not go unpunished."],
    "queen": ["Guards! Remove this criminal!", "How dare you walk these streets?", "You are not welcome in {village}.",
              "The crown does not forgive crimes like yours."],
    "noble": ["Guards! A criminal in our midst!", "Begone, outlaw!", "You are not welcome in {village}.",
              "Someone fetch the guards!"],
}


def hostile_line(profession: str) -> str:
    """A line for a villager of this profession to say to a player the village hates."""
    return random.choice(HOSTILE.get(profession, NASTY))
NIGHT_GUARD = ["Quiet night.", "Something moves out there...", "Torches stay lit."]
# What a villager says when the village could still use you. One list per way of earning
# standing (see VillageManager.REP_PER) -- a source that is used up is never hinted at.
HINTS = {
    "kill": ["We could use someone to deal with these monsters.",
             "Monsters creep close to {village} after dark. Help us hold them off.",
             "Slay a monster near our homes and {village} will remember it."],
    "sleep": ["You're welcome to rest here, traveler. There are beds to spare.",
              "Spend a night in {village} and you'll be one of us.",
              "Our beds are safe. Stay the night, if you like."],
    "trade": ["Our merchants would welcome your custom.",
              "Honest business makes friends in {village}.",
              "Have you seen what our craftsmen are selling?"],
}
HINTS_REDEEM = ["Defend {village} from the monsters and we may forgive you.",
                "Time heals, traveler. Don't make it worse.",
                "Keep your blade sheathed and the monsters at bay, and we'll forget it."]
# One-line hints for the village-standing page (what would raise your standing).
PAGE_HINTS = {"kill": "Slay monsters inside the village", "sleep": "Spend a night in a bed here",
              "trade": "Trade with the merchants"}
CAMP_PAGE_HINTS = {"rescue": "Give a homeless villager a home", "trade": "Trade with your settlers"}
PAGE_HINT_REDEEM = "Defend it from monsters, or give it time"


# ── Minecraft-style villager life ────────────────────────────────────────
# workstation block symbol -> the profession it gives, and back (see nomads.JOBSITE_BY_PROFESSION)
SYMBOL_PROFESSION = {sym: prof for prof, (sym, _n) in nomads.JOBSITE_BY_PROFESSION.items()}
# A composter changes symbol as it fills (Co, Co1..Co7, see world/composting.py) but is the farmer's
# workstation at every level: without this the farmer would "lose his job" the moment it was used.
SYMBOL_PROFESSION.update({sym: "farmer" for sym in COMPOSTER_SYMBOLS})
UNEMPLOYED = "commoner"            # "no profession" -- what a Minecraft villager shows as unemployed
# Human-only fixed roles: they have no workstation, so the "lost your job -> unemployed" rule must
# never touch them (see _claim_tick). Royals / nobles / elders keep their role for life.
STATIC_ROLES = ("elder", "noble", "king", "queen")
ROYALS = ("king", "queen")
BED = "Bd"
BELL_WALL = "Bl"                   # the bell is a wall-mounted block (see village_generator.BELL)
# Food: a villager only wants a baby once it has eaten enough (Minecraft: 12 food points of
# bread / carrots / ...). Farmers grow it and share it a little; the player DROPS food near a
# villager and the closest hungry one walks over and picks it up.
FOOD_NEEDED = 6
FOOD_CAP = 12
SUS_SOUP = "suspicious_soup"       # a villager that eats this DIES (see eat_drop)
FOOD_VALUES = {"apple": 2, "raw_mutton": 1, "cooked_mutton": 3, "raw_beef": 1, "cooked_beef": 3,
               "raw_chicken": 1, "cooked_chicken": 3,   # apple x3 = willing (like 4 bread in Minecraft)
               "mushroom_soup": 4, "bread": 3,
               SUS_SOUP: 0}                                      # never feeds anybody: it kills
FARM_YIELD = 1                     # food a working farmer harvests per half-day: villagers only rarely
                                   # become willing on their own -- feeding them is the real way
FOOD_SHARE_TILES = 6.0             # a farmer shares with villagers this close (about the plaza)
FOOD_SHARE_AMOUNT = 1              # food points handed to each hungry villager per share
FOOD_SHARE_EVERY_S = 3.0

# ── Persistent per-villager state ───────────────────────────────────────

@dataclass
class VillagerRecord:
    key: str
    profession: str
    name: str
    trade: TradeState
    alive: bool = True
    hp: int = 0                                  # 0 = full health
    wpos: tuple[float, float] | None = None      # last world position, in tiles
    died_day: int = -1
    # Generations: `role` is what the HOME is for (smith's house -> "smith"); it never changes.
    # `profession` is what this elf does right now ("child" until grown up, then == role).
    role: str = ""
    stage: str = "adult"                         # "adult" | "child"
    born_day: int = -1                           # in-game day a child was born (-1 = original resident)
    # Nomads (see nomads.py): a villager who left his village for the player's base. All of
    # these are WORLD tile coordinates; None = not claimed (yet).
    nomad: bool = False
    bed_w: tuple[int, int] | None = None         # the bed he sleeps in
    bed_stand_w: tuple[int, int] | None = None   # free tile beside it
    job_w: tuple[int, int] | None = None         # his workstation block
    job_stand_w: tuple[int, int] | None = None   # where he stands to work at it
    # Minecraft-style claims: EVERY villager owns a bed and (maybe) a workstation by claiming a
    # block in the world (bed_w / job_w above), exactly like a Minecraft villager claims a point
    # of interest. `claimed` is False for a record that has not been given its starting claims yet.
    claimed: bool = False
    food: int = 0                                # food points; a villager needs FOOD_NEEDED to want a baby
    breed_after: float = 0.0                     # playtime before which they won't breed again
    # Expecting: after a date the baby is not born at once -- it arrives the next morning, after the
    # parents have slept, into the bed reserved here (so nobody else can take it meanwhile).
    expect_bed_w: tuple[int, int] | None = None
    expect_stand_w: tuple[int, int] | None = None
    conceived_day: int = -1
    race: str = "elf"                            # "elf" | "human": decides the art (old saves: elf)

    def to_dict(self) -> dict:
        return {"profession": self.profession, "name": self.name, "trade": self.trade.to_dict(),
                "alive": self.alive, "hp": self.hp,
                "wpos": list(self.wpos) if self.wpos else None, "died_day": self.died_day,
                "role": self.role, "stage": self.stage, "born_day": self.born_day,
                "nomad": self.nomad,
                "bed_w": list(self.bed_w) if self.bed_w else None,
                "bed_stand_w": list(self.bed_stand_w) if self.bed_stand_w else None,
                "job_w": list(self.job_w) if self.job_w else None,
                "job_stand_w": list(self.job_stand_w) if self.job_stand_w else None,
                "claimed": self.claimed, "food": self.food, "breed_after": self.breed_after,
                "expect_bed_w": list(self.expect_bed_w) if self.expect_bed_w else None,
                "expect_stand_w": list(self.expect_stand_w) if self.expect_stand_w else None,
                "conceived_day": self.conceived_day, "race": self.race}

    @classmethod
    def from_dict(cls, key: str, d: dict) -> "VillagerRecord":
        prof = d.get("profession", "commoner")
        if prof not in trading.PROFESSIONS:
            prof = "commoner"
        wp = d.get("wpos")
        role = d.get("role") or prof                       # old saves: the job IS the role
        if role not in trading.PROFESSIONS or role == "child":
            role = "commoner"
        stage = "child" if d.get("stage") == "child" else "adult"

        def _w(k):
            v = d.get(k)
            try:
                return (int(v[0]), int(v[1])) if v else None
            except (TypeError, ValueError, IndexError):
                return None
        return cls(key=key, profession=prof, name=d.get("name", "Elf"),
                   trade=TradeState.from_dict(d.get("trade", {}), prof),
                   alive=bool(d.get("alive", True)), hp=int(d.get("hp", 0)),
                   wpos=(float(wp[0]), float(wp[1])) if wp else None,
                   died_day=int(d.get("died_day", -1)),
                   role=role, stage=stage, born_day=int(d.get("born_day", -1)),
                   nomad=bool(d.get("nomad", False)), bed_w=_w("bed_w"), bed_stand_w=_w("bed_stand_w"),
                   job_w=_w("job_w"), job_stand_w=_w("job_stand_w"),
                   claimed=bool(d.get("claimed", False)), food=int(d.get("food", 0) or 0),
                   breed_after=float(d.get("breed_after", 0.0) or 0.0),
                   expect_bed_w=_w("expect_bed_w"), expect_stand_w=_w("expect_stand_w"),
                   conceived_day=int(d.get("conceived_day", -1)),
                   race="human" if d.get("race") == "human" else "elf")


@dataclass
class TradeResult:
    ok: bool
    message: str
    level_up: bool = False
    count: int = 0


class PlayerThreat:
    """Stand-in 'hostile mob' for a player the village hates (reputation at or below
    trading.REP_HOSTILE). Villagers sense it through the same code they use for monsters,
    so civilians run from it and the ring-the-bell logic reacts to it. It shares the real
    player's rect, so it is always where the player is."""
    is_hostile = True
    is_villager = False
    is_player_proxy = True
    dying = False

    def __init__(self, rect, speed: float):
        self.rect = rect
        self.speed = speed


class VillageManager:
    # Reputation lost per hit on a villager. "Hostile" is trading.REP_HOSTILE (-50), so a
    # civilian turns the village against you in 5 hits and a guard in 4 (it used to be a flat -4,
    # i.e. 13 hits, which felt like forever).
    # Who finds out when somebody is attacked (see _raise_alarm). News does NOT travel instantly
    # to the whole village: a witness has to be near enough AND either see it happen or hear it
    # through the walls. A villager killed behind a sealed door alarms nobody who is outside.
    ALARM_HEAR_TILES = 4.0              # a cry carries through walls this far
    ALARM_SIGHT_GUARD_TILES = 16.0      # a guard must be within this (and see it) to react
    ALARM_SIGHT_CIVILIAN_TILES = 9.0    # same for a civilian
    HIT_REP_PENALTY = 10
    # The king and queen are not ordinary villagers: a blow costs a LOT of standing with the whole
    # city and killing either one is a crime against all of it (standing -100 = Enemy of the City).
    ROYAL_HIT_REP_PENALTY = 30
    ROYAL_KILL_REP_PENALTY = 100
    GUARD_HIT_REP_PENALTY = 15
    # ── Generations: Minecraft-style breeding ─────────────────────────────────────────────
    # Nobody is "born into" a dead villager's bed any more. Like Minecraft:
    #   * a villager is WILLING once it has eaten (FOOD_NEEDED points; farmers harvest and share
    #     food at the plaza, the player can feed anyone by right-clicking with food),
    #   * two willing adults walk up to each other ("a date") -- but only if the village still has a
    #     FREE BED to put the baby in (a bed no living villager owns; see free_beds),
    #   * the baby claims that bed, grows up for CHILD_DAYS and then is an UNEMPLOYED adult who
    #     hunts for a workstation (or a guard post) like every other villager.
    # Guards are sworn to the watch and do not breed.
    CHILD_DAYS = 3                # days from birth until the child is grown up (a day = 12 min)
    BREED_COOLDOWN_S = 300.0      # after a baby, the parents are not willing again for this long
    BREED_TICK_S = 2.0            # how often a village looks for a willing pair
    DATE_TIMEOUT_S = 25.0         # a pair that cannot reach each other in this time gives up
    DATE_CLOSE_TILES = 2.4        # ...and the baby arrives when they are this close
    DATE_RETRY_S = 45.0           # a failed date waits this long before the next try
    # ── Chunk residency (Minecraft rules) ────────────────────────────────
    # A villager exists only while the chunk it is STANDING in is loaded. When that chunk
    # unloads it is frozen in its record at its exact position; when the chunk loads again it
    # is put back at exactly that position and carries on from there (it walks to wherever the
    # schedule wants it). Nothing ever teleports a villager "home", and nothing clamps it to the
    # edge of the map. Loading needs a bigger margin than unloading, so a villager that walks to
    # the rim is frozen there and is not re-created and re-frozen every half second.
    UNLOAD_MARGIN_TILES = 3       # centre closer than this to the loaded map's edge -> frozen
    LOAD_MARGIN_TILES = 5         # centre at least this far inside the map -> may be loaded
    NUDGE_RADIUS_TILES = 6        # loaded inside a block (built over meanwhile): pushed out this far
    # ── Reputation is EARNED, per player, per village ────────────────────
    # Everyone starts as a "Stranger" (0) in every village. Standing comes from three
    # sources, each with its own lifetime cap so no single grind can make you a Hero:
    #   kill  -- slaying a hostile monster INSIDE the village (your own killing blow only).
    #            Monsters can't spawn in a village, so these are rare events -> big reward.
    #   sleep -- spending a night in the village (once per in-game night per village)
    #   trade -- honest business with its merchants (the everyday, slow source)
    # Caps add up to EXACTLY 100 = REP_MAX, so the top is reachable but needs all three.
    # No single source reaches Hero (60); the quickest Hero is 10 kills + 2 nights (~12 deeds).
    #   Welcome (5)  : 1 kill, or 1 night
    #   Friend  (25) : 5 kills, or 25 trades, or a mix (nights alone cap at 20)
    #   Hero    (60) : e.g. 10 kills + 2 nights, or 6 kills + 4 nights + 10 trades
    #   Max    (100) : 10 kills + 4 nights + 30 trades
    # Bad deeds cost more than good ones earn (hit -10, kill a villager -25), and a bad name
    # heals +5 per day, so a mistake is forgivable but never free.
    LOCAL_PID = "local"           # single-player id; multiplayer: set gp.player_id per client
    REP_PER = {"kill": 5, "sleep": 5, "trade": 1}      # points per kill / night / trade
    REP_CAPS = {"kill": 50, "sleep": 20, "trade": 30}  # most each source can ever give (sum = 100)
    # Nomads (villagers living at the player's base) are in no village, so they get a standing of
    # their OWN: the trust of the player's settlers, shared between them like Minecraft gossip.
    # Rescuing a homeless villager and fair trading build it; hitting or killing one hurts it
    # (and only it: the village he came from never hears about it). There are no guards at a
    # camp: a settler who has lost all trust simply refuses to deal with you and runs away.
    CAMP_ID = "camp"
    CAMP_REP_PER = {"rescue": 5, "trade": 1}
    CAMP_REP_CAPS = {"rescue": 30, "trade": 70}      # sum = 100 = REP_MAX
    VILLAGE_MARGIN = 2            # tiles around the village rect that still count as "inside"
    # ── Village bell (Minecraft-style) ───────────────────────────────────
    BELL_ALARM_S = 30.0           # how long the village stays on alert after a ring (a re-ring restarts it)
    BELL_SEARCH_SPACING = 6       # guards sweep the village on a grid of search points this many tiles apart
    BELL_FREE_RADIUS = 16.0       # a bell that is NOT in a village is just a noise-maker: heard this far
    REP_RECOVERY_PER_DAY = 5      # negative standing heals by this much each in-game day (sleeping counts)

    def __init__(self, gp):
        self.gp = gp
        # persistent
        self.records: dict[str, VillagerRecord] = {}
        # rep[player_id][village_id] -> standing. (Per PLAYER so a future multiplayer
        # server keeps one opinion of each player; prices below read the buyer's own.)
        self.rep: dict[str, dict[str, int]] = {}
        # earned[player_id][village_id][source] -> points already granted by that source
        self.earned: dict[str, dict[str, dict[str, int]]] = {}
        # slept_day[player_id][village_id] -> last in-game day a night there was counted
        self.slept_day: dict[str, dict[str, int]] = {}
        self.sign_done: set[str] = set()
        # Village ids ("cx,cy") that have lost EVERY resident. Such a village is no longer a
        # village: it is just another chunk with some empty houses (no protection from monster
        # spawns, no banner, no standing, no upkeep of signs / torches / bell). Saved.
        self.dissolved: set[str] = set()
        # Every name a village's NEW-born elves have been given (village id -> names), so a
        # name is never handed out twice. Saved. (The generated residents' own names are
        # already known to the generator and are avoided separately.)
        self.name_history: dict[str, set[str]] = {}
        self.nomad_seq = 0                # numbers nomad record keys (see nomads.NOMAD_KEY_BASE)
        # World keys (_wkey) of the house signs the VILLAGE owns and keeps up to date. A sign the
        # player breaks (release_sign) and replaces with their own is no longer in here.
        self.managed_signs: set[tuple] = set()
        # visited[player_id][village_id] -> {"name": str, "last": playtime}. Feeds the village-standing page.
        self.visited: dict[str, dict[str, dict]] = {}
        self._rep_day = -1                        # last in-game day reputation was healed on
        # runtime
        self._villages: dict[tuple[int, int], object] = {}
        self._door_open: dict[tuple[int, int], float] = {}
        # {world tile: [villager, seconds left]} -- the villager who last went through that open door.
        # If they lie down to sleep right after, THEY still shut it (see _update_doors).
        self._door_user: dict[tuple[int, int], list] = {}
        self._adopt_t = 0.0        # countdown to the next "any open door that nobody will shut?" sweep
        # Crowd etiquette (who gives way at a door / in a narrow street): see traffic.py
        self.traffic = Traffic()
        self._door_fn = None
        self._door_fn_world = None
        self._base_blocked = None
        self._sync_t = 0.0
        self._door_t = 0.0
        self._slow_t = 0.0
        self._phase_cache = ("", -1.0)
        self.toasts: list[list] = []              # [text, remaining, color]
        self.banner: list | None = None           # [text, subtitle, remaining, subtitle colour]
        self._inside_vid: str | None = None
        self._told_used: set = set()              # (pid, vid, source): "nothing more to thank you for" already said
        self._icon_cache: dict = {}
        self.hovered: Villager | None = None
        self._upset_cd = 0.0
        # vid -> {"until", "bell_w", "heard", "serial"}: villages currently
        # on bell alert (runtime only; see ring_bell / bell_alarm_for).
        self._bell_alarms: dict[str, dict] = {}
        self._bell_serial = 0
        self._ringer = None                   # (villager, rang_because_of_the_player) while one rings the bell
        # vid -> {"a", "b", "spot_w", "until"}: a pair of willing villagers walking up to each
        # other to have a baby (runtime only; see _breeding).
        self._dates: dict[str, dict] = {}
        self._breed_t: dict[str, float] = {}

    # ── fonts / icons (shared with the villager overlay) ────────────────

    @property
    def font(self):
        return self.gp.ui.font_small

    @property
    def font_tiny(self):
        return self.gp.ui.font_tiny

    def icon(self, name: str, px: int):
        return self.gp.ui.get_world_item_icon(name, px)

    # ── lifecycle ───────────────────────────────────────────────────────

    def reset_world(self) -> None:
        """A brand-new world: forget every villager, reputation and sign."""
        self.records.clear()
        self.rep.clear()
        self.earned.clear()
        self.slept_day.clear()
        self.sign_done.clear()
        self.dissolved.clear()
        self.name_history.clear()
        self.nomad_seq = 0
        self.managed_signs.clear()
        self.visited.clear()
        self._rep_day = -1
        self._city_rep_merged = False
        self.reset_runtime()

    def reset_runtime(self) -> None:
        self._villages.clear()
        self._door_open.clear()
        self._door_user.clear()
        self._door_fn = None
        self._door_fn_world = None
        self.hovered = None
        self.toasts.clear()
        self.banner = None
        self._inside_vid = None
        self._told_used.clear()
        self._sync_t = 0.0
        self._bell_alarms.clear()
        self._dates.clear()
        self._breed_t.clear()

    # ── time ────────────────────────────────────────────────────────────

    def frac(self) -> float:
        return DayNightClock.day_fraction(self.gp._playtime)

    def day(self) -> int:
        return DayNightClock.day_number(self.gp._playtime)

    def guard_off_duty(self, v) -> bool:
        """Guard SHIFTS. Villages keep two guards and they take turns, like real
        watchmen: the day guard (even index) sleeps through the night, the night
        guard (odd index) sleeps through the day. The two hours around dawn and
        dusk overlap, so the village is never left unwatched at a hand-over.

        A guard with NO living partner has no shift at all: there is nobody to hand the
        watch to, so it takes both shifts (and a hurt one gets out of bed) instead of
        sleeping through its half of the day while the village is unguarded."""
        if not self._partner_guards(v):
            return False                 # last guard standing: always on duty
        if getattr(v, "_relieved", False):
            return True                  # wounded: in bed mending, the other guard has the watch
        if self.partner_relieved(v):
            return False                 # the other guard is hurt: take over, whatever the shift
        if v.guard_index % 2 == 1:
            return PH_WORK1 <= self.frac() < PH_HOME
        return self.phase() == "sleep"

    def _partner_guards(self, v):
        vid = v.vid.split("#")[0]
        return [m for m in self._live_villagers()
                if m is not v and m.is_guard and not m.dying and m.vid.split("#")[0] == vid]

    def partner_relieved(self, v) -> bool:
        """Is another guard of this village currently relieved (wounded, in bed)?"""
        return any(getattr(g, "_relieved", False) for g in self._partner_guards(v))

    def can_relieve(self, v) -> bool:
        """A wounded guard may only hand over its post if a healthy partner can take it."""
        return any(not getattr(g, "_relieved", False)
                   and g.hp / max(1, g.max_hp) >= 0.5 for g in self._partner_guards(v))

    def find_healer(self, v):
        """The village alchemist, if he is around and in a state to treat someone
        (awake, not hiding from a scare, not already busy with a patient)."""
        vid = v.vid.split("#")[0]
        for m in self._live_villagers():
            if (m is not v and m.profession == "alchemist" and not m.dying
                    and m.vid.split("#")[0] == vid and not m._in_bed and not m.sleeping
                    and m.panic_t <= 0 and m._shelter_t <= 0 and m._busy_t <= 0):
                return m
        return None

    def phase(self) -> str:
        f = self.frac()
        if f < PH_WAKE or f >= PH_SLEEP:
            return "sleep"
        if f < PH_WORK1:
            return "wake"
        if f < PH_GATHER:
            return "work"
        if f < PH_WORK2:
            return "gather"
        if f < PH_HOME:
            return "work"
        return "home"

    # ── coordinates ─────────────────────────────────────────────────────

    def _iw_ih(self):
        return self.gp._viewport_iw, self.gp._viewport_ih

    def local_tile(self, cx: int, cy: int, lx: float, ly: float) -> tuple[int, int]:
        """Chunk-local interior tile (1..38, 1..28) of chunk (cx, cy) -> composite
        tile of the CURRENTLY loaded viewport (may be off-grid if far away)."""
        iw, ih = self._iw_ih()
        wx = cx * iw + (int(lx) - 1)
        wy = cy * ih + (int(ly) - 1)
        return self.gp._world_to_local(wx, wy)

    @staticmethod
    def _key_chunk(key: str) -> tuple[int, int]:
        head = key.split("#")[0]
        a, b = head.split(",")
        return int(a), int(b)

    def village_of(self, v) -> object | None:
        cx, cy = self._key_chunk(v.vid)
        return self._village(cx, cy)

    def _village(self, cx: int, cy: int):
        k = (cx, cy)
        if f"{cx},{cy}" in self.dissolved:
            return None                 # abandoned: an ordinary chunk again
        if k not in self._villages:
            self._villages[k] = self.gp.world_state.get_village(cx, cy)
        return self._villages[k]

    def tile_of(self, v, what: str) -> tuple[int, int]:
        """Composite tile for 'home' / 'bed' / 'work' / 'plaza' for this villager.

        Everything comes from the villager's CLAIMS (record.bed_w / job_w, world coordinates),
        like a Minecraft villager's home and job-site points of interest: a villager without a
        bed has no 'home' (it hangs about the plaza), one without a workstation has no 'work'."""
        rec = v.record
        here = v._tile()
        gp = self.gp

        def loc(w):
            return gp._world_to_local(*w) if w else None
        if what == "bed":
            return loc(rec.bed_w) or here
        if what == "home":
            return loc(rec.bed_stand_w) or loc(rec.bed_w) or self._idle_tile(v, here)
        if what == "work":
            return loc(rec.job_stand_w) or loc(rec.bed_stand_w) or self._idle_tile(v, here)
        return self._idle_tile(v, here)                # "plaza" / gather / idle

    def _idle_tile(self, v, here) -> tuple[int, int]:
        """Where a villager without a bed (or on the plaza at midday) hangs about."""
        rec = v.record
        if rec.nomad:
            return self._loc(rec.bed_stand_w) or here
        cx, cy = self._key_chunk(v.vid)
        village = self._village(cx, cy)
        if village is None:
            return here
        px, py = village.plaza
        off = _PLAZA_SPOTS[v.guard_index % len(_PLAZA_SPOTS)]
        return self.local_tile(cx, cy, px + off[0], py + off[1])

    def _loc(self, w):
        return self.gp._world_to_local(*w) if w else None

    def patrol_tiles(self, v) -> list[tuple[int, int]]:
        cx, cy = self._key_chunk(v.vid)
        village = self._village(cx, cy)
        return [self.local_tile(cx, cy, x, y) for (x, y) in village.patrol] if village else []

    def bed_exists(self, v) -> bool:
        """Is this villager's claimed bed block still there? (The player can break it.)"""
        bw = v.record.bed_w
        return bool(bw) and self.gp.world.objects.get(self.gp._world_to_local(*bw)) == BED

    SPARE_BED_SCAN_PAD = 4        # tiles around the village rect searched for beds / workstations
    CLAIM_RETRY_S = 2.0           # a bedless / jobless villager re-checks for a free block this often
    # Minecraft: a villager that ends up much too far from its workstation / bed forgets that
    # point of interest (SetWalkTargetFromBlockMemory's "too far" distance) and looks for a new
    # one where it is now. Distances are Manhattan tiles, measured in world coordinates, so
    # they work even when the claimed block is outside the loaded map.
    JOB_FORGET_TILES = 48
    HOME_FORGET_TILES = 100
    PENDING_JOB_TIMEOUT_S = 45.0  # a villager that cannot reach the workstation it picked gives up
    POST_NEAR_TILES = 4.0         # a would-be guard this close to its barracks bed takes the post
    BELL_NEAR_TILES = 24.0        # a guard post only fills while a village bell hangs this close to it

    def _walkable_to(self, v, goal, blocked) -> bool:
        """Can `v` actually walk to tile `goal` (doors count as open for villagers)?"""
        if blocked is None:
            return True
        w = self.gp.world
        start = (int(v.rect.centerx) // self.gp.tile_size, int(v.rect.centery) // self.gp.tile_size)
        if start == goal:
            return True
        return bool(astar(start, goal, blocked, w.w, w.h))

    def _bed_stand_for(self, bt, blocked):
        """Free floor tile next to a block (bed / workstation), or None."""
        objs = self.gp.world.objects
        w = self.gp.world
        for dx, dy in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            t = (bt[0] + dx, bt[1] + dy)
            if not (0 <= t[0] < w.w and 0 <= t[1] < w.h) or objs.get(t) == BED:
                continue
            if blocked is not None and blocked(*t):
                continue
            return t
        return None

    def _player_in_bed_at(self, bt) -> bool:
        p = getattr(self.gp, "player", None)
        if p is None or not getattr(p, "sleeping", False):
            return False
        ts = self.gp.tile_size
        return (int(p.rect.centerx) // ts, int(p.rect.centery) // ts) == tuple(bt)

    def bed_occupied(self, tile) -> bool:
        """Is a villager lying in the bed at this composite tile?"""
        for m in self._live_villagers():
            if m._in_bed and not m.dying and self.tile_of(m, "bed") == tuple(tile):
                return True
        return False

    # ── claims: who owns which bed / workstation ────────────────────────

    def _claimed(self, field: str, exclude=None) -> set:
        """World tiles already claimed (field 'bed_w' / 'job_w') by a LIVING villager."""
        out = {getattr(r, field) for r in self.records.values()
               if r is not exclude and r.alive and getattr(r, field)}
        if field == "bed_w":                       # a bed reserved for an unborn baby is taken too
            out |= {r.expect_bed_w for r in self.records.values() if r.alive and r.expect_bed_w}
        return out

    def _area_bounds(self, v):
        """Local-tile bounds (x0, y0, x1, y1) a villager looks for beds / workstations in:
        its village's grounds plus a few tiles, or -- for a nomad at the player's base --
        a square round his bed."""
        gp = self.gp
        w = gp.world
        rec = v.record
        if rec.nomad:
            c = self._loc(rec.bed_w) or v._tile()
            r = nomads.NOMAD_CLAIM_RADIUS
            return (max(0, c[0] - r), max(0, c[1] - r), min(w.w - 1, c[0] + r), min(w.h - 1, c[1] + r))
        cx, cy = self._key_chunk(v.vid)
        village = self._village(cx, cy)
        if village is None:
            return None
        x0, y0, x1, y1 = village.rect
        ax, ay = self.local_tile(cx, cy, x0, y0)
        bx, by = self.local_tile(cx, cy, x1, y1)
        pad = self.SPARE_BED_SCAN_PAD
        return (max(0, min(ax, bx) - pad), max(0, min(ay, by) - pad),
                min(w.w - 1, max(ax, bx) + pad), min(w.h - 1, max(ay, by) + pad))

    def _belongs_to_area(self, v, tx: int, ty: int) -> bool:
        """May `v` claim the block at local tile (tx, ty)? A village villager only claims blocks
        in its own village's grounds; a nomad only blocks that are NOT inside any village."""
        if v.record.nomad:
            return self.village_at_tile(tx, ty) is None
        village = self.village_at_tile(tx, ty, margin=self.SPARE_BED_SCAN_PAD)
        return village is not None and village.vid == v.vid.split("#")[0]

    def _scan_blocks(self, v, symbols) -> list:
        """[(distance, local tile)] of every block of `symbols` in the villager's area."""
        b = self._area_bounds(v)
        if b is None:
            return []
        objs = self.gp.world.objects
        me = v._tile()
        out = []
        for ty in range(b[1], b[3] + 1):
            for tx in range(b[0], b[2] + 1):
                if objs.get((tx, ty)) in symbols and self._belongs_to_area(v, tx, ty):
                    out.append((math.hypot(tx - me[0], ty - me[1]), (tx, ty)))
        out.sort(key=lambda c: c[0])
        return out

    # -- the barracks: guard posts ----------------------------------------

    def is_guard_post(self, bed_local) -> bool:
        """Is the bed at this local tile inside a BARRACKS? Those beds are reserved for guards."""
        gp = self.gp
        try:
            ccx, ccy, lx, ly = gp._composite_to_chunk_local(*bed_local)
        except Exception:
            return False
        village = self._village(ccx, ccy)
        if village is None:
            return False
        for b in village.buildings:
            if (b["kind"] == "barracks" and b["x"] <= lx < b["x"] + b["w"]
                    and b["y"] <= ly < b["y"] + b["h"]):
                return True
        return False

    def free_beds(self, v, *, guard_posts: bool | None = None, include=None) -> list:
        """Local tiles of every bed `v` could still claim: a real bed block in its area that no
        living villager owns and nobody is lying in. This is the number a Minecraft villager
        'sees' before it is willing to have a baby. In Minecraft a bed is a bed, so by default
        (`guard_posts=None`) EVERY free bed counts, barracks ones too -- ordinary beds are listed
        first and barracks beds last, so a barracks bed is only used when nothing else is free.
        `guard_posts=True` returns only barracks beds (what a would-be guard looks for),
        `guard_posts=False` only the ordinary ones; `include` is a bed the caller already owns
        (it counts as free)."""
        owned = self._claimed("bed_w")
        out = []
        for _d, t in self._scan_blocks(v, (BED,)):
            wt = self.gp._local_to_world(*t)
            if wt in owned and wt != include:
                continue
            if self._player_in_bed_at(t):
                continue
            if guard_posts is not None and self.is_guard_post(t) != guard_posts:
                continue
            out.append(t)
        if guard_posts is None:                    # stable: ordinary beds first, barracks last
            out.sort(key=lambda t: self.is_guard_post(t))
        return out

    def free_bed_count(self, v) -> int:
        return len(self.free_beds(v))

    def _claim_bed(self, v, blocked) -> bool:
        """Claim the nearest FREE bed this villager can walk to (never one a villager owns or is
        lying in). Guards look at the barracks first; everybody else never takes a guard post."""
        rec = v.record
        now = float(getattr(self.gp, "_playtime", 0.0))
        if now < getattr(v, "_bed_retry_at", 0.0):
            return False
        if v.is_guard:
            cands = self.free_beds(v, guard_posts=True) + self.free_beds(v, guard_posts=False)
        else:
            # Minecraft: any free bed will do. Ordinary beds first; a barracks bed only when no
            # ordinary one is left. A villager who lives in a barracks bed keeps it (its own
            # home); see _claim_tick
            cands = self.free_beds(v)
        me = v._tile()
        if v.is_guard:
            keyed = cands
        else:
            # Prefer the bed nearest the villager's WORKSTATION (a soft preference, like Minecraft's
            # point-of-interest picking): distance to work dominates, distance from where it stands
            # now counts a little, and a small stable per-villager jitter means it is not always the
            # strictly nearest one (so neighbours with the same job site do not all queue for one bed).
            work = None
            if rec.job_w:
                try:
                    work = self.gp._world_to_local(*rec.job_w)
                except Exception:
                    work = None
            if work is None:
                work = me
            seed = zlib.crc32(str(getattr(v, "vid", "")).encode())

            def _bed_score(t):
                jitter = (zlib.crc32(f"{seed}:{t[0]}:{t[1]}".encode()) % 1000) / 1000.0 * 4.0   # 0..4 tiles
                return (math.hypot(t[0] - work[0], t[1] - work[1])
                        + 0.35 * math.hypot(t[0] - me[0], t[1] - me[1]) + jitter)
            # sorted() is stable on the key tuple: ordinary beds (False) stay ahead of barracks (True)
            keyed = sorted(cands, key=lambda t: (self.is_guard_post(t), _bed_score(t)))
        tries = 0
        for t in keyed:
            stand = self._bed_stand_for(t, blocked)
            if stand is None:
                continue
            tries += 1
            if tries > 4:
                break
            if not self._walkable_to(v, stand, blocked):
                continue
            rec.bed_w, rec.bed_stand_w = self.gp._local_to_world(*t), self.gp._local_to_world(*stand)
            v._settled = None
            if rec.nomad and self.noticed(v):
                self._push_toast(f"{rec.name} claimed a bed at your base.", (150, 235, 160))
            return True
        v._bed_retry_at = now + self.CLAIM_RETRY_S
        return False

    def resolve_bed(self, v, blocked=None) -> bool:
        """Does `v` have a bed to sleep in tonight? Its own claimed bed if it still stands and
        nobody else is in it, otherwise it claims another free one (see _claim_bed).
        Returns False when there is no bed at all -> the villager stays up."""
        rec = v.record
        objs = self.gp.world.objects
        if rec.bed_w:
            bt = self.gp._world_to_local(*rec.bed_w)
            if objs.get(bt) == BED:
                return not self._player_in_bed_at(bt)       # the player got there first: stay up
            rec.bed_w = rec.bed_stand_w = None              # it was destroyed
        return self._claim_bed(v, blocked)

    # -- workstations: jobs -----------------------------------------------

    def has_job(self, v) -> bool:
        """Does `v` have a workstation block that still exists? A villager without one cannot
        trade (the player broke it, or it never found one)."""
        rec = v.record
        if not rec.job_w:
            return False
        sym = nomads.jobsite_symbol(rec.profession)
        if not sym:
            return False
        t = self.gp._world_to_local(*rec.job_w)
        w = self.gp.world
        if not (0 <= t[0] < w.w and 0 <= t[1] < w.h):
            return True              # outside the loaded grid: can't judge, don't punish
        return nomads.is_jobsite(rec.profession, w.objects.get(t))

    def job_pending(self, v) -> bool:
        """An unemployed villager that has PICKED a free workstation and is on its way to it."""
        rec = v.record
        if rec.profession != UNEMPLOYED or not rec.job_w:
            return False
        t = self.gp._world_to_local(*rec.job_w)
        return self.gp.world.objects.get(t) in SYMBOL_PROFESSION

    def errand(self, v):
        """(tile, kind) the unemployed villager `v` is walking to right now -- its chosen
        workstation ('job'), or the barracks bed of a guard post it is about to fill ('post')."""
        rec = v.record
        if self.job_pending(v):
            return self.tile_of(v, "work"), "job"
        if (rec.profession == UNEMPLOYED and rec.stage == "adult" and rec.bed_w
                and self._post_open_for(v)):
            return self.tile_of(v, "home"), "post"
        return None

    def take_job(self, v) -> None:
        """The unemployed villager reached its workstation: it takes up that profession."""
        rec = v.record
        t = self.gp._world_to_local(*rec.job_w)
        prof = SYMBOL_PROFESSION.get(self.gp.world.objects.get(t))
        if prof is None:
            rec.job_w = rec.job_stand_w = None
            return
        rec.profession = prof
        rec.role = prof
        rec.trade = TradeState(prof)
        v.change_profession(prof)
        v.say(f"I'm a {trading.PROFESSIONS[prof].title} now!", 2.6)
        if self.noticed(v):
            self._push_toast(f"{rec.name} became a {trading.PROFESSIONS[prof].title}.", (150, 235, 160))

    def lose_job(self, v, why: str = "workstation") -> None:
        """The workstation is gone: the villager is unemployed again and its trades are wiped,
        so it cannot trade until it finds (or the player builds) another workstation."""
        rec = v.record
        was = rec.profession
        rec.job_w = rec.job_stand_w = None
        if was == UNEMPLOYED:
            return
        rec.profession = UNEMPLOYED
        rec.role = UNEMPLOYED
        rec.trade = TradeState(UNEMPLOYED)
        v.at_work = False
        v.change_profession(UNEMPLOYED)
        v._job_retry_at = float(getattr(self.gp, "_playtime", 0.0)) + self.CLAIM_RETRY_S
        if getattr(self.gp, "_trade_villager", None) is v and getattr(self.gp, "trade_open", False):
            self.gp._close_trade()
        if self.noticed(v):
            v.say("I'm too far from my workstation..." if why == "far" else "My workstation is gone...", 2.8)
            self._push_toast(f"{rec.name} lost their job as a {trading.PROFESSIONS[was].title}.",
                             (240, 190, 130))

    def _claim_job(self, v, blocked) -> bool:
        """Pick the nearest FREE workstation. An unemployed villager takes any kind (and the
        matching profession once it gets there); one who already has a profession but no block
        (a nomad) only looks for its own kind."""
        rec = v.record
        now = float(getattr(self.gp, "_playtime", 0.0))
        if now < getattr(v, "_job_retry_at", 0.0):
            return False
        if rec.profession == UNEMPLOYED:
            symbols = set(SYMBOL_PROFESSION)
        else:
            sym = nomads.jobsite_symbol(rec.profession)
            if not sym:
                return False
            symbols = nomads.jobsite_symbols(rec.profession)
        owned = self._claimed("job_w", exclude=rec)
        tries = 0
        for _d, t in self._scan_blocks(v, symbols):
            wt = self.gp._local_to_world(*t)
            if wt in owned:
                continue
            stand = self._bed_stand_for(t, blocked)
            if stand is None:
                continue
            tries += 1
            if tries > 4:
                break
            if not self._walkable_to(v, stand, blocked):
                continue
            rec.job_w, rec.job_stand_w = wt, self.gp._local_to_world(*stand)
            v._settled = None
            v._job_claimed_at = now
            if rec.profession != UNEMPLOYED:                   # a nomad: his profession is fixed
                if self.noticed(v):
                    self._push_toast(f"{rec.name} took up work at the "
                                     f"{nomads.jobsite_name(rec.profession)}.", (150, 235, 160))
            return True
        v._job_retry_at = now + self.CLAIM_RETRY_S
        return False

    # -- guards: an unemployed villager takes a guard post (needs a bell) --

    def _bell_near(self, v, bed_local) -> bool:
        """Is there a bell of v's own village within BELL_NEAR_TILES of this barracks bed?"""
        w = self.gp.world
        vid = v.vid.split("#")[0]
        for t, kind in list(w.wall_torches.items()):
            if kind != BELL_WALL:
                continue
            if math.hypot(t[0] - bed_local[0], t[1] - bed_local[1]) > self.BELL_NEAR_TILES:
                continue
            area = self.bell_area(t)
            if area["village"] is not None and area["village"].vid == vid:
                return True
        return False

    VILLAGERS_PER_GUARD = 3       # one guard for every 3 villagers (guards and children count)

    def guard_quota_open(self, vid: str) -> bool:
        """Does the village have fewer guards than its population earns? Like Minecraft's golems
        the watch grows with the village: 3 villagers -> 1 guard, 6 -> 2, 9 -> 3 ..."""
        total = guards = 0
        for k, r in self.records.items():
            if r.alive and not r.nomad and k.startswith(vid + "#"):
                total += 1
                guards += r.profession == "guard"
        return guards < total // self.VILLAGERS_PER_GUARD

    def _post_open_for(self, v) -> bool:
        """Would `v` (unemployed, living in a barracks bed) become a guard right now?"""
        rec = v.record
        if rec.profession != UNEMPLOYED or rec.stage != "adult" or not rec.bed_w or rec.nomad:
            return False
        if not self.guard_quota_open(v.vid.split("#")[0]):
            return False                                    # the village has all the guards it earns
        bt = self._loc(rec.bed_w)
        return self.is_guard_post(bt) and self._bell_near(v, bt)

    def _guard_conversion(self, v, blocked) -> bool:
        """Minecraft-style: nobody is spawned as a guard. An UNEMPLOYED adult of the village is
        sworn in when (a) the village has a bell near the barracks and (b) a barracks bed is
        free. It takes that bed as its post and walks there; the moment it is there it IS a
        guard (see _claim_tick). Returns True if `v` is now on its way to / holding a post."""
        rec = v.record
        if rec.nomad or rec.stage != "adult" or rec.profession != UNEMPLOYED or v.leashed:
            return False
        if not self.guard_quota_open(v.vid.split("#")[0]):
            return False
        if rec.bed_w and self.is_guard_post(self._loc(rec.bed_w)):
            return self._post_open_for(v)                   # already living in the barracks
        posts = self.free_beds(v, guard_posts=True)
        if not posts:
            return False
        me = v._tile()
        posts.sort(key=lambda t: math.hypot(t[0] - me[0], t[1] - me[1]))
        if not self._bell_near(v, posts[0]):
            return False
        for t in posts[:3]:
            stand = self._bed_stand_for(t, blocked)
            if stand is None or not self._walkable_to(v, stand, blocked):
                continue
            rec.bed_w, rec.bed_stand_w = self.gp._local_to_world(*t), self.gp._local_to_world(*stand)
            v._settled = None
            return True
        return False

    def bed_shield_hint(self, v, by_player: bool) -> None:
        """A sleeper in a bed cannot be hit. Tell the player how to get at it (rarely)."""
        now = float(self.gp._playtime)
        if by_player and now >= getattr(self, "_shield_hint_t", 0.0):
            self._shield_hint_t = now + 4.0
            self._push_toast("They are tucked in bed - break the bed first.", (240, 210, 140))

    def _make_guard(self, v) -> None:
        rec = v.record
        rec.profession = "guard"
        rec.role = "guard"
        rec.job_w = rec.job_stand_w = None
        rec.trade = TradeState("guard")
        v._leave_bed()
        v.sleeping = False
        v.change_profession("guard")
        v.say("I'll guard this village!", 2.8)
        if self.noticed(v):
            self._push_toast(f"{rec.name} is now a village guard.", (150, 235, 160))

    def free_guard_index(self, v) -> int:
        """Guards take turns (day / night shift): the lowest shift number nobody else holds."""
        vid = v.vid.split("#")[0]
        used = {m.guard_index for m in self._live_villagers()
                if m is not v and m.is_guard and not m.dying and m.vid.split("#")[0] == vid}
        i = 0
        while i in used:
            i += 1
        return i

    # -- once a second, for every live villager ----------------------------

    @staticmethod
    def has_traded(rec) -> bool:
        """Minecraft: a villager that has traded (xp > 0) is locked into its profession."""
        return rec.trade is not None and rec.trade.xp > 0

    def _forget_far_claims(self, v) -> None:
        """Too far from its workstation / bed (carried off on a lead...): the villager forgets
        them. A villager that never traded then loses its profession and becomes unemployed (it
        picks a workstation where it is now); one that has traded keeps its profession and
        looks for a block of its own kind nearby. Guards keep their barracks post."""
        rec = v.record
        if rec is None or v.is_guard:
            return
        mx, my = self.gp._local_to_world(*v._tile())
        if rec.job_w and abs(mx - rec.job_w[0]) + abs(my - rec.job_w[1]) > self.JOB_FORGET_TILES:
            rec.job_w = rec.job_stand_w = None
            v._settled = None
            v._job_retry_at = 0.0
            if rec.profession != UNEMPLOYED and not self.has_traded(rec):
                self.lose_job(v, "far")
        if rec.bed_w and abs(mx - rec.bed_w[0]) + abs(my - rec.bed_w[1]) > self.HOME_FORGET_TILES:
            if v._in_bed:
                v._leave_bed()
                v.sleeping = False
            rec.bed_w = rec.bed_stand_w = None
            v._settled = None
            v._bed_retry_at = 0.0

    def _claim_tick(self, v, blocked) -> None:
        """Drop claims whose block is gone, then look for what is missing: a bed, a
        workstation (unemployed villagers), a guard post -- like a Minecraft villager
        re-checking its points of interest."""
        rec, gp = v.record, self.gp
        objs, w = gp.world.objects, gp.world
        now = float(getattr(gp, "_playtime", 0.0))

        def inside(t):
            return 0 <= t[0] < w.w and 0 <= t[1] < w.h
        self._forget_far_claims(v)
        if rec.bed_w:
            bt = gp._world_to_local(*rec.bed_w)
            if inside(bt) and objs.get(bt) != BED:
                if v._in_bed:                               # the bed is gone: out they tumble, awake
                    v._leave_bed()
                    v.sleeping = False
                    v.panic(3.0)
                rec.bed_w = rec.bed_stand_w = None          # the bed was destroyed
                if self.player_dist_tiles(v) < 20:
                    v.say("My bed is gone...", 2.4)
        if rec.job_w:
            jt = gp._world_to_local(*rec.job_w)
            if inside(jt):
                here = objs.get(jt)
                if rec.profession == UNEMPLOYED:            # picked a workstation, not there yet
                    if here not in SYMBOL_PROFESSION or now - getattr(v, "_job_claimed_at", now) > self.PENDING_JOB_TIMEOUT_S:
                        rec.job_w = rec.job_stand_w = None
                        v._job_retry_at = now + self.CLAIM_RETRY_S
                elif not nomads.is_jobsite(rec.profession, here):
                    if rec.nomad:
                        rec.job_w = rec.job_stand_w = None  # a nomad keeps his profession and hunts for a new block
                    else:
                        self.lose_job(v)                    # village villagers become unemployed again
        # beds: everybody (children too) wants one
        if not rec.bed_w and not v._in_bed:
            self._claim_bed(v, blocked)
        if rec.stage != "adult" or v.leashed:
            return
        if rec.profession == UNEMPLOYED:
            if rec.bed_w and self._post_open_for(v):
                st = self._loc(rec.bed_stand_w) or self._loc(rec.bed_w)
                me = v._tile()
                if v._in_bed or math.hypot(me[0] - st[0], me[1] - st[1]) <= self.POST_NEAR_TILES:
                    self._make_guard(v)
                return
            if rec.job_w:
                return                                      # on its way to a workstation
            living_in_barracks = bool(rec.bed_w) and self.is_guard_post(self._loc(rec.bed_w))
            if living_in_barracks or not self._claim_job(v, blocked):
                self._guard_conversion(v, blocked)
        elif rec.profession != "guard" and rec.profession not in STATIC_ROLES and not rec.job_w:
            if rec.nomad or self.has_traded(rec):
                self._claim_job(v, blocked)                 # keeps his profession, hunts for his own kind of block
            else:
                self.lose_job(v)                            # a profession with no workstation at all

    def meeting_spot(self, v):
        """Local tile `v` should walk to for a date (see _breeding), or None."""
        d = self._dates.get(v.vid.split("#")[0])
        if d is None or v.vid not in (d["a"], d["b"]):
            return None
        return self._loc(d["spot_w"])

    def tiles_from_plaza(self, v, px_pos) -> float:
        ts = self.gp.tile_size
        pl = self.tile_of_plaza(v)
        return math.hypot(px_pos[0] / ts - (pl[0] + 0.5), px_pos[1] / ts - (pl[1] + 0.5))

    def plaza_fire_exists(self, v) -> bool:
        """Is the plaza campfire still there? (The player can break it.)"""
        try:
            village = self.village_of(v)
            if village is not None and village.kind == "city":
                return True      # a city plaza has no campfire: people simply meet there
            return self.gp.world.objects.get(self.tile_of_plaza(v)) == "K"
        except Exception:
            return True          # can't tell: keep the old behaviour

    def tile_of_plaza(self, v) -> tuple[int, int]:
        cx, cy = self._key_chunk(v.vid)
        village = self._village(cx, cy)
        if village is None:                  # e.g. a nomad whose old village was abandoned
            return v._tile()
        return self.local_tile(cx, cy, *village.plaza)

    # ── doors ───────────────────────────────────────────────────────────

    def door_blocked(self, base):
        """Wrap the world's is_blocked_tile so CLOSED WOODEN DOORS count as open
        floor for villagers (they open them as they arrive)."""
        w = self.gp.world
        if self._door_fn is None or self._door_fn_world is not w or self._base_blocked != base:
            # NOTE: look at `w.objects` at CALL time. GamePanel._shift_viewport() swaps in a
            # brand-new objects dict every time the player crosses a chunk border; holding on
            # to the old dict made villagers see every real door as a wall (and doors in the
            # wrong places as floor) after the first border crossing, so they stayed stuck
            # behind closed doors until the player opened them.
            def blocked(tx, ty, _w=w, _b=base):
                if _w.objects.get((tx, ty)) in dr.CLOSED_DOORS:
                    return False
                return _b(tx, ty)
            self._door_fn, self._door_fn_world, self._base_blocked = blocked, w, base
        return self._door_fn

    def is_door_tile(self, tx, ty) -> bool:
        """Is there a door (closed or open) on this tile? Doors are the village's bottlenecks:
        see traffic.Traffic, which lets only one DIRECTION of elves through at a time."""
        return self.gp.world.objects.get((tx, ty)) in dr.ALL_DOORS

    def door_sealed(self, base):
        """is_blocked_tile variant for "can a MONSTER get through here?": every door,
        open or shut, counts as a wall. Monsters never open doors, and a villager's
        door swings shut a moment after it has gone through -- so a house is a
        refuge even while its owner is still standing in the doorway."""
        w = self.gp.world

        def sealed(tx, ty, _w=w, _b=base):
            if _w.objects.get((tx, ty)) in dr.ALL_DOORS:      # looked up at call time (see door_blocked)
                return True
            return _b(tx, ty)
        return sealed

    DOOR_CLOSE_REACH_TILES = 3.0   # an open door is only shut by an AWAKE villager at most this close
    DOOR_CLOSE_DELAY_S = 0.7       # ...a moment after they have gone through it
    DOOR_USER_MEMORY_S = 8.0       # a villager who just came through still counts as "the one who shuts it"
    DOOR_USER_BED_REACH_TILES = 10.0   # ...even once they are in bed this far (inside their house) from it
    DOOR_OWNER_REACH_TILES = 5.0   # the villager who opened a door pulls it shut from this far (it is walking away)

    @staticmethod
    def _is_awake(v) -> bool:
        """Up and about: not asleep and not lying in a bed."""
        return not (getattr(v, "sleeping", False) or getattr(v, "_in_bed", False))

    @staticmethod
    def _is_scared(v) -> bool:
        """A civilian that is frightened right now: a hostile mob is close (or just was),
        it is panicking, hiding indoors after a scare, or the village bell is ringing.
        Scared villagers shut ANY open door near them; calm ones only shut their own.
        Guards are never "scared" -- they have their own door habit (see _update_doors)."""
        if getattr(v, "is_guard", False):
            return False
        return (getattr(v, "panic_t", 0.0) > 0 or getattr(v, "_shelter_t", 0.0) > 0
                or getattr(v, "_alarm_t", 0.0) > 0)

    @staticmethod
    def _villagers_using(t, c, villagers, ts) -> list:
        """Villagers really using this door right now: standing IN the doorway, or about
        to walk through it (the door is in their next few path tiles)."""
        users = []
        for v in villagers:
            d = c.distance_to(v.rect.center)
            if d <= 0.7 * ts:
                users.append(v)
            elif d <= 2.2 * ts and t in list(getattr(v, "_path", None) or [])[:3]:
                users.append(v)
        return users

    @classmethod
    def _door_in_use(cls, t, c, pc, villagers, ts) -> bool:
        """Should this open door stay open? Only while somebody is really using it.

        It used to stay open while ANY villager was within 1.7 tiles -- including one
        standing safely inside a small house next to its own door -- so a hiding villager
        kept the door wide open for the monster. Now: the player nearby, a villager
        standing IN the doorway, or one about to walk through it (door is in its next
        few path tiles)."""
        if c.distance_to(pc) <= 1.7 * ts:
            return True
        return bool(cls._villagers_using(t, c, villagers, ts))

    def _update_doors(self, dt: float) -> None:
        gp = self.gp
        ts = gp.tile_size
        objs = gp.world.objects
        villagers = [m for m in gp.monsters if getattr(m, "is_villager", False) and not m.is_dying()]
        changed = False
        for v in villagers:
            # A villager only opens a door it is actually GOING THROUGH: one of the next
            # couple of tiles on its route, and close enough to reach it. (It used to open
            # every closed door within ~1.5 tiles, so elves just walking past a house swung
            # its door open for no reason.)
            vc = pygame.Vector2(v.rect.center)
            wants = []
            for t in list(getattr(v, "_path", None) or [])[:2]:
                if objs.get(t) in dr.CLOSED_DOORS:
                    wants.append((t, 1.7))
            # Failsafe: walking into a closed door and not getting anywhere -> open it.
            # (_stuck_t is reset at stuck_threshold = 0.3 s, so the old "> 0.4" test could
            # never be true; Monster._follow_path_to now raises a one-shot _stuck_fired.)
            if getattr(v, "_stuck_fired", False) or getattr(v, "_stuck_t", 0.0) > 0.4:
                v._stuck_fired = False
                tx, ty = int(v.rect.centerx) // ts, int(v.rect.centery) // ts
                for t in ((tx + 1, ty), (tx - 1, ty), (tx, ty + 1), (tx, ty - 1)):
                    if objs.get(t) in dr.CLOSED_DOORS:
                        wants.append((t, 1.15))
            for t, reach in wants:
                if objs.get(t) not in dr.CLOSED_DOORS:
                    continue
                c = pygame.Vector2((t[0] + 0.5) * ts, (t[1] + 0.5) * ts)
                if c.distance_to(vc) <= reach * ts:
                    for pt in dr.pair_tiles(objs, t):        # a double door swings open as one
                        objs[pt] = dr.OPEN_OF[objs[pt]]
                        wt = gp._local_to_world(*pt)
                        self._door_open[wt] = 0.0
                        # The villager who opens a door is the one who shuts it again.
                        self._door_user[wt] = [v, self.DOOR_USER_MEMORY_S]
                    changed = True
                    self._door_sound(t)
        # Who may shut a door that somebody else opened (the player, or an old save)?
        # Only guards and SCARED civilians. A calm villager shuts just the doors it
        # opened itself, and leaves already-open ones as they are. An AWAKE villager is
        # needed either way: one that is asleep, or too far away to reach it, never does.
        # (Before, a door would swing shut with the only villager nearby lying asleep in
        # bed several tiles from it.)
        awake = [v for v in villagers if self._is_awake(v)]
        closers = [v for v in awake if getattr(v, "is_guard", False) or self._is_scared(v)]
        reach_px = self.DOOR_CLOSE_REACH_TILES * ts
        owner_reach_px = self.DOOR_OWNER_REACH_TILES * ts
        # Adopt an already-open door (one the player left open, or whose close-timer was
        # lost on a reload) once a guard / scared villager is right beside it: a door only
        # closes if it has a timer, so without this nobody would ever shut it.
        self._adopt_t -= dt
        if self._adopt_t <= 0:
            self._adopt_t = 0.5
            r = int(self.DOOR_CLOSE_REACH_TILES)
            for v in closers:
                vtx, vty = int(v.rect.centerx) // ts, int(v.rect.centery) // ts
                for ddy in range(-r, r + 1):
                    for ddx in range(-r, r + 1):
                        t = (vtx + ddx, vty + ddy)
                        if objs.get(t) in dr.OPEN_DOORS:
                            self._door_open.setdefault(gp._local_to_world(*t), 0.0)
        pc = pygame.Vector2(gp.player.rect.center)
        # Timers are keyed by WORLD tile (not the loaded-grid tile) so they stay valid
        # when the viewport slides to the next chunk.
        for wt in list(self._door_open):
            t = gp._world_to_local(*wt)
            if objs.get(t) not in dr.OPEN_DOORS:
                self._door_open.pop(wt, None)
                self._door_user.pop(wt, None)
                continue
            c = pygame.Vector2((t[0] + 0.5) * ts, (t[1] + 0.5) * ts)
            if self._door_in_use(t, c, pc, villagers, ts):
                self._door_open[wt] = 0.0
                # A door a villager opened stays that group's job: whoever is passing through
                # it now takes over shutting it (the opener may already be far down the street).
                # A door nobody opened (the player's) never gets an owner this way.
                if wt in self._door_user:
                    using = self._villagers_using(t, c, villagers, ts)
                    if using:
                        nearest = min(using, key=lambda v: c.distance_to(v.rect.center))
                        self._door_user[wt] = [nearest, self.DOOR_USER_MEMORY_S]
                    else:
                        self._door_user[wt][1] = self.DOOR_USER_MEMORY_S
                continue
            can_shut = any(c.distance_to(v.rect.center) <= reach_px for v in closers)
            if not can_shut:
                # The villager who opened it shuts it behind them -- even from a few tiles
                # away -- or, if they went straight to bed (a guard going to sleep), from
                # their bed: they are no longer "awake", so before this nobody was allowed
                # to shut the door and it stayed wide open all night.
                user = self._door_user.get(wt)
                if user is not None:
                    u = user[0]
                    if u not in villagers:
                        del self._door_user[wt]
                    elif self._is_awake(u):
                        if c.distance_to(u.rect.center) <= owner_reach_px:
                            can_shut = True
                        else:
                            user[1] -= dt
                            if user[1] <= 0:
                                del self._door_user[wt]
                    else:
                        user[1] -= dt
                        if (user[1] > 0
                                and c.distance_to(u.rect.center) <= self.DOOR_USER_BED_REACH_TILES * ts):
                            can_shut = True
                        elif user[1] <= 0:
                            del self._door_user[wt]
            if not can_shut:
                self._door_open[wt] = 0.0     # nobody awake close enough to shut it: it stays as it is
                continue
            self._door_open[wt] += dt
            pair = dr.pair_tiles(objs, t)
            if (self._door_open[wt] >= self.DOOR_CLOSE_DELAY_S
                    and not any(gp._tile_is_occupied(pt) for pt in pair)):
                for pt in pair:                              # both leaves shut together
                    objs[pt] = dr.CLOSED_OF[objs[pt]]
                    pwt = gp._local_to_world(*pt)
                    self._door_open.pop(pwt, None)
                    self._door_user.pop(pwt, None)
                changed = True
                self._door_sound(t)
        if changed:
            gp.world.rebuild_blocked()

    def _door_sound(self, tile) -> None:
        gp = self.gp
        ts = gp.tile_size
        # Distance falloff + panning are handled by the sound system.
        gp.sound.play_at("door", (tile[0] + 0.5) * ts, (tile[1] + 0.5) * ts)

    # ── residents: spawn / retire / persist ─────────────────────────────

    def _window_chunks(self):
        gp = self.gp
        r = gp._viewport_r
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                yield gp._cx + dx, gp._cy + dy

    def _make_record(self, spec, cx: int, cy: int, race: str = "elf") -> VillagerRecord:
        rec = VillagerRecord(key=spec.key, profession=spec.profession, name=spec.name,
                             trade=TradeState(spec.profession), role=spec.profession, race=race)
        self._starting_claims(spec, rec, cx, cy)
        return rec

    def _starting_claims(self, spec, rec: VillagerRecord, cx: int, cy: int) -> None:
        """A generated resident starts out living in the house it was generated in and (if it
        has a profession) owning the workstation that goes with it -- as if it had already
        claimed them. From here on they are ordinary claims: break the bed or the workstation
        and the villager has to find another (see _claim_tick). Also brings records from older
        saves (which had no claims) up to date."""
        gp = self.gp

        def world(p):
            lt = self.local_tile(cx, cy, p[0], p[1])
            return gp._local_to_world(*lt)
        if rec.bed_w is None:
            rec.bed_w, rec.bed_stand_w = world(spec.bed), world(spec.home_stand)
        if (rec.job_w is None and spec.jobsite is not None and rec.profession == spec.profession
                and rec.profession in nomads.JOBSITE_BY_PROFESSION):
            rec.job_w, rec.job_stand_w = world(spec.jobsite), world(spec.work_stand)
        elif spec.work_stand is not None and rec.profession in STATIC_ROLES and rec.job_stand_w is None:
            # no workstation block, but a place to be by day: the king and queen beside their
            # thrones, an elder on the doorstep (tile_of "work" reads job_stand_w)
            rec.job_stand_w = world(spec.work_stand)
        rec.claimed = True

    def sync(self) -> None:
        """Make the live entities match the registry for the loaded window."""
        gp = self.gp
        if gp.world is None or gp.current_depth != DEPTH_OVERWORLD:
            return
        ws = gp.world_state
        present: dict[str, Villager] = {}
        for m in gp.monsters:
            if getattr(m, "is_villager", False) and not m.is_dead():
                present[m.vid] = m
        window = set(self._window_chunks())
        for (ccx, ccy) in window:
            if f"{ccx},{ccy}" in self.dissolved:
                continue                # abandoned village: nothing to keep alive or tidy
            village = ws.get_village(ccx, ccy)
            if village is None:
                continue
            self._village_cache_put(ccx, ccy, village)
            if village.race != "elf" or village.kind == "city":
                # Human villages / cities are generated complete (torches, farm); the legacy
                # "upgrade an old elf village" passes below must not rewrite them.
                self.sign_done.update({village.vid + ":torches4", village.vid + ":wheatfarm"})
            self._ensure_sign(village, ccx, ccy)
            self._tidy_signs(village, ccx, ccy)
            self._ensure_house_torches(village, ccx, ccy)
            self._ensure_village_bell(village, ccx, ccy)
            self._ensure_wheat_farm(village, ccx, ccy)
            for spec in village.residents:
                rec = self.records.get(spec.key)
                if rec is None:
                    rec = self.records[spec.key] = self._make_record(spec, ccx, ccy, village.race)
                elif not rec.claimed:
                    self._starting_claims(spec, rec, ccx, ccy)      # an older save
                if rec.alive and spec.key not in present:
                    self._spawn(spec, rec, ccx, ccy)
            self._life_cycle(village, ccx, ccy)
        # Nomads (settled at the player's base) and village-born babies live wherever their
        # record says, not in a village's resident list.
        for key, rec in list(self.records.items()):
            if self._is_extra(rec) and rec.alive and key not in present:
                self._spawn_extra(rec)
        # NOTE: there is deliberately no "retire the villagers whose VILLAGE left the window"
        # step any more. A villager belongs to the chunk it stands in, not to its village:
        # freeze_outside() unloads exactly the ones whose own chunk is gone, and an elf that
        # strolled into a neighbouring loaded chunk keeps living there (as in Minecraft).

    def _in_area(self, gx: int, gy: int, margin: int) -> bool:
        w = self.gp.world
        return margin <= gx < w.w - margin and margin <= gy < w.h - margin

    def freeze_outside(self) -> None:
        """Unload (freeze in its record, at its exact position) every villager whose own chunk
        is no longer loaded. Runs every frame and straight after a viewport shift, BEFORE
        anything else gets a chance to touch a villager that now sits outside the grid: the
        old clamp (VillagerElf._keep_inside_map) used to drag such elves to the map edge and
        the next sync then saved that wrong spot as their position."""
        gp = self.gp
        if gp.world is None or gp.current_depth != DEPTH_OVERWORLD:
            return
        ts = gp.tile_size
        for m in self._live_villagers():
            if m.dying or getattr(m, "leashed", False):
                continue                     # a lead keeps him with the player, who is never at the rim
            tx, ty = int(m.rect.centerx) // ts, int(m.rect.centery) // ts
            if not self._in_area(tx, ty, self.UNLOAD_MARGIN_TILES):
                self._save_entity(m)
                gp.monsters.remove(m)

    def _settle_free(self, m) -> bool:
        """A villager that is loaded back in must not be inside a block (the player may have
        built over the spot while the chunk was unloaded). Like Minecraft pushing an entity out
        of a suffocating block: move it to the NEAREST free spot. False = nowhere free close
        by, so it simply stays frozen for now (never teleported across the village)."""
        gp = self.gp
        world, ts = gp.world, gp.tile_size

        def clear(r: pygame.Rect) -> bool:
            return not any(r.colliderect(c) for c in world.colliders_for_rect(r))
        if clear(m.rect):
            return True
        tx, ty = m.rect.centerx // ts, m.rect.centery // ts
        if self.is_door_tile(tx, ty):
            return True                      # standing in a doorway: the door opens for its occupant
        # Frozen right beside a door that has closed since: the only thing touching him is a
        # door, and doors open for villagers -- leave him exactly where he was.
        hits = [c for c in world.colliders_for_rect(m.rect) if m.rect.colliderect(c)]
        if hits and all(self.is_door_tile(c.centerx // ts, c.centery // ts) for c in hits):
            return True
        # First the smallest push: a villager frozen while pressed against a wall, fence or sign
        # comes back a pixel inside it after the position is rounded to whole pixels -- move him
        # that pixel or two, not a whole tile.
        for r in (1, 2, 3):
            for dx, dy in ((r, 0), (-r, 0), (0, r), (0, -r), (r, r), (r, -r), (-r, r), (-r, -r)):
                cand = m.rect.move(dx, dy)
                if clear(cand):
                    m.pos.update(m.pos.x + dx, m.pos.y + dy)
                    m.rect.topleft = (int(m.pos.x), int(m.pos.y))
                    if not clear(m.rect):
                        m.rect = cand
                    m._world_px, m._world_py = float(m.pos.x), float(m.pos.y)
                    return True
        R = self.NUDGE_RADIUS_TILES
        spots = sorted(((dx, dy) for dx in range(-R, R + 1) for dy in range(-R, R + 1)),
                       key=lambda d: (d[0] * d[0] + d[1] * d[1]))
        for dx, dy in spots[1:]:
            nx, ny = tx + dx, ty + dy
            if not self._in_area(nx, ny, self.LOAD_MARGIN_TILES):
                continue
            cand = m.rect.copy()
            cand.center = (int((nx + 0.5) * ts), int((ny + 0.5) * ts))
            if clear(cand):
                m.rect.center = cand.center
                m.pos.update(m.rect.topleft)
                m._world_px, m._world_py = float(m.pos.x), float(m.pos.y)
                return True
        return False

    def _village_cache_put(self, cx, cy, village):
        self._villages[(cx, cy)] = village

    def _ensure_sign(self, village, cx, cy) -> None:
        if village.vid in self.sign_done:
            return
        gp = self.gp
        t = self.local_tile(cx, cy, *village.sign_tile)
        if gp.world.objects.get(t) != "Sg":
            return
        wkey = gp._wkey(t)
        if wkey not in gp._sign_text:
            gp._sign_text[wkey] = ["Welcome to", village.name, village.kind_label]
        self.sign_done.add(village.vid)

    def _ensure_house_torches(self, village, cx, cy) -> None:
        """Bring a village generated BEFORE the 4-torch layout up to date: add any
        missing torch on each house's wall. Once per village (tracked in
        sign_done, which is saved), so a torch the player later breaks is never
        put back. Never replaces a sign or an existing torch, and only mounts on
        a real wall tile."""
        key = village.vid + ":torches4"
        if key in self.sign_done:
            return
        gp = self.gp
        wt = gp.world.wall_torches
        for b in village.buildings:
            door = next((d for d in village.doors
                         if b["x"] <= d[0] < b["x"] + b["w"] and b["y"] <= d[1] < b["y"] + b["h"]), None)
            for tile in house_torch_tiles(b, door):
                t = self.local_tile(cx, cy, *tile)
                if not (0 <= t[0] < gp.world.w and 0 <= t[1] < gp.world.h):
                    return                  # chunk not fully loaded yet: try again next sync
                if gp.world.objects.get(t) == WALL and t not in wt:
                    wt[t] = "L"
        self.sign_done.add(key)

    def _ensure_wheat_farm(self, village, cx, cy) -> None:
        """Villages generated BEFORE the wheat farm still have the old garden of tree saplings.
        Turn it into the new field (a water channel with wheat on watered farmland). Once per
        village (tracked in sign_done, which is saved), so a crop the player later harvests is
        never put back. Only tiles that are STILL exactly as the old garden left them are
        changed (bare dirt, a village sapling, or the tree it grew into); anything the player
        built, tilled or planted there is left alone. New villages already have the field from
        generation, so for them this only records that fact."""
        key = village.vid + ":wheatfarm"
        if key in self.sign_done:
            return
        farm = next((b for b in village.buildings if b["kind"] == "farm"), None)
        if farm is None:
            self.sign_done.add(key)
            return
        gp = self.gp
        w = gp.world
        new, old = farm_tiles(farm), legacy_farm_tiles(farm)
        changes = []
        for pos, (g_new, o_new) in new.items():
            t = self.local_tile(cx, cy, *pos)
            if not (0 <= t[0] < w.w and 0 <= t[1] < w.h):
                return                      # chunk not fully loaded yet: try again next sync
            g_old, o_old = old[pos]
            if (g_new, o_new) == (g_old, o_old):
                continue                    # fence, gate, composter: same in both layouts
            ok_objects = (o_old, "T") if o_old == "Y" else (o_old,)     # "T": the sapling grew up
            if w.rows[t[1]][t[0]] != g_old or w.objects.get(t) not in ok_objects + (None,):
                continue                    # not the old garden any more (new village / player edit)
            changes.append((t, g_new, o_new))
        for t, g_new, o_new in changes:
            w.set_tile(t[0], t[1], g_new)
            gp._record_tile_edit(t[0], t[1], g_new)
            if o_new is None:
                w.objects.pop(t, None)
            else:
                w.objects[t] = o_new
            gp._sapling_growth.pop(t, None)                 # the old sapling's growth timer
            gp._object_hp.pop(gp._wkey(t), None)
        if changes:
            w.rebuild_blocked()             # a tree is gone, and water has come in
            w.mark_water_dirty([t for t, g, o in changes if g == "~"])
            gp.water.poke()
        self.sign_done.add(key)

    def _ensure_village_bell(self, village, cx, cy) -> None:
        """Villages generated BEFORE the bell existed have their plaza cached
        without one: mount a bell on a new wood pillar on the plaza's north
        edge. Once per village (tracked in sign_done, which is saved), so a bell
        the player later breaks is never put back. New villages already carry
        their bell from generation, so for them this only records that fact."""
        bt = getattr(village, "bell_tile", None)
        key = village.vid + ":bell"
        if bt is None or key in self.sign_done:
            return
        gp = self.gp
        w = gp.world
        px, py = village.plaza
        for cand in (bt, (px - 1, py - 2)):
            t = self.local_tile(cx, cy, *cand)
            if not (0 <= t[0] < w.w and 0 <= t[1] < w.h):
                return                      # chunk not fully loaded yet: try again next sync
            if w.wall_torches.get(t) == "Bl":
                self.sign_done.add(key)     # already there (fresh village)
                return
        for cand in (bt, (px - 1, py - 2)):
            t = self.local_tile(cx, cy, *cand)
            if t in w.objects or t in w.wall_torches or w.rows[t[1]][t[0]] not in gp._sandbox_placeable_floor:
                continue
            ts = gp.tile_size
            tile_rect = pygame.Rect(t[0] * ts, t[1] * ts, ts, ts)
            if tile_rect.colliderect(gp.player.rect) or any(tile_rect.colliderect(m.rect) for m in gp.monsters):
                return                      # someone is standing there: try again next sync
            w.objects[t] = WALL
            w.wall_torches[t] = "Bl"
            w.rebuild_blocked()
            break
        self.sign_done.add(key)

    # ── village bell ────────────────────────────────────────────────────

    def bell_area(self, bell_tile: tuple[int, int]) -> dict:
        """Where a bell at local `bell_tile` is heard / felt.

        A bell standing inside a village covers EXACTLY that village: the area
        is the village's footprint (the same rect the generator rewrote) and
        the sound radius is the smallest circle round the bell that reaches its
        farthest corner -- so every villager and house is covered and nothing
        beyond it is. A bell outside any village (or underground) is only a
        noise-maker with a fixed radius and no alarm.

        Returns {"village", "rect_w" (world-tile x0,y0,x1,y1) | None,
        "radius" (tiles), "bell_w"}."""
        gp = self.gp
        wx, wy = gp._local_to_world(*bell_tile)
        out = {"village": None, "rect_w": None, "radius": self.BELL_FREE_RADIUS, "bell_w": (wx, wy)}
        if gp.current_depth != DEPTH_OVERWORLD:
            return out
        iw, ih = self._iw_ih()
        ccx, ccy = wx // iw, wy // ih
        village = self._village(ccx, ccy)
        if village is None:
            return out
        vx0, vy0, vx1, vy1 = village.rect
        x0, x1 = ccx * iw + (vx0 - 1), ccx * iw + (vx1 - 1)
        y0, y1 = ccy * ih + (vy0 - 1), ccy * ih + (vy1 - 1)
        if not (x0 <= wx <= x1 and y0 <= wy <= y1):
            return out
        far = max(math.hypot(cx - wx, cy - wy) for cx in (x0, x1) for cy in (y0, y1))
        out.update(village=village, rect_w=(x0, y0, x1, y1), radius=far + 1.0)
        return out

    @staticmethod
    def _in_rect(rect_w, wx: int, wy: int) -> bool:
        return rect_w[0] <= wx <= rect_w[2] and rect_w[1] <= wy <= rect_w[3]

    def _world_tile_of_rect(self, rect: pygame.Rect) -> tuple[int, int]:
        ts = self.gp.tile_size
        return self.gp._local_to_world(rect.centerx // ts, rect.centery // ts)

    def ring_bell(self, bell_tile: tuple[int, int]) -> None:
        """A bell was rung (the swing animation is GamePanel's job).

        * Sound: heard at full volume next to the bell, quieter further off but
          never silent anywhere in the village; silent outside it (bell_area).
        * Village bell: the village goes on alert for BELL_ALARM_S -- civilians
          who heard it run home and stay hidden (like Minecraft villagers
          hiding from a raid); guards split up and SWEEP the village for
          threats (see VillagerElf._guard_search)."""
        gp = self.gp
        area = self.bell_area(bell_tile)
        bx, by = area["bell_w"]
        ppx, ppy = self._world_tile_of_rect(gp.player.rect)
        dist = math.hypot(ppx - bx, ppy - by)
        village, rect_w = area["village"], area["rect_w"]
        if village is not None:
            in_area = self._in_rect(rect_w, ppx, ppy)
        else:
            in_area = dist < area["radius"]
        gp.sound.play_bell(dist, area["radius"], in_area, dx_tiles=bx - ppx)
        if village is None:
            return

        # --- everyone inside the village footprint hears it ---------------
        heard = set()
        for m in self._live_villagers():
            if m.dying or not self._in_rect(rect_w, *self._world_tile_of_rect(m.rect)):
                continue
            if m.vid.split("#")[0] == village.vid:
                heard.add(m.vid)
        first = village.vid not in self._bell_alarms or gp._playtime >= self._bell_alarms[village.vid]["until"]
        self._bell_serial += 1
        self._bell_alarms[village.vid] = {
            "until": gp._playtime + self.BELL_ALARM_S, "bell_w": (bx, by),
            "heard": heard, "serial": self._bell_serial,
            # Guard sweep: search points (world tiles) on a grid over the village
            # footprint, which guards claim one by one and tick off as searched.
            "points": self._search_points(rect_w), "claimed": {}, "searched": set(),
        }
        # The alert above applies to the whole village no matter where the player is, but the
        # on-screen message only appears if the player could actually HEAR the bell -- the same
        # rule as the sound (inside the village, or right next to the bell). A villager ringing
        # at the far end of the loaded area must not pop a notification up.
        heard_by_player = in_area or dist <= getattr(gp.sound, "BELL_FULL_VOLUME_TILES", 0.0)
        if first and heard_by_player:
            ringer = getattr(self, "_ringer", None)
            if ringer is None:                     # the player rang it
                self._push_toast("The village bell tolls!  Villagers take cover.", (255, 225, 140))
            else:
                who, about_player = ringer
                name = getattr(who, "display_name", None) or "A villager"
                if about_player:                   # they rang it because of YOU
                    self._push_toast(f"{name} rang the bell!  The village is hunting you!", (235, 90, 80))
                else:
                    self._push_toast(f"{name} rang the bell!  Villagers take cover.", (255, 225, 140))

    def _search_points(self, rect_w) -> list[tuple[int, int]]:
        x0, y0, x1, y1 = rect_w
        sp = self.BELL_SEARCH_SPACING
        return [(x, y) for y in range(y0 + 2, y1, sp) for x in range(x0 + 2, x1, sp)]

    def bell_alarm_for(self, v):
        """The active bell alarm villager `v` heard (see ring_bell), or None."""
        al = self._bell_alarms.get(v.vid.split("#")[0])
        if al is None or self.gp._playtime >= al["until"] or v.vid not in al["heard"]:
            return None
        return al

    def bell_tile_local(self, alarm) -> tuple[int, int]:
        return self.gp._world_to_local(*alarm["bell_w"])

    # ── villagers ringing the bell themselves (Minecraft-style) ─────────

    def village_alarm_left(self, v) -> float:
        """Seconds the bell alert of v's village still has to run (0 = not on alert)."""
        al = self._bell_alarms.get(v.vid.split("#")[0])
        if al is None:
            return 0.0
        return max(0.0, al["until"] - self.gp._playtime)

    def bell_for_villager(self, v, blocked, max_tiles: float):
        """(bell_tile, stand_tile) of the nearest bell INSIDE v's own village that it
        could walk up to within `max_tiles` (straight-line), or None.

        A bell is a wall-mounted block, so the villager rings it from a free tile
        right beside it (`stand_tile`). Any bell counts, including ones the player
        mounted -- but only bells of v's own village (bell_area decides that)."""
        gp = self.gp
        w = gp.world
        ts = gp.tile_size
        me = (v.rect.centerx // ts, v.rect.centery // ts)
        vid = v.vid.split("#")[0]
        best = None
        for t, kind in list(w.wall_torches.items()):
            if kind != "Bl":
                continue
            d = math.hypot(t[0] - me[0], t[1] - me[1])
            if d > max_tiles + 1 or (best is not None and d >= best[0]):
                continue
            area = self.bell_area(t)
            if area["village"] is None or area["village"].vid != vid:
                continue
            stand, sd = None, 1e9
            for dx, dy in ((0, 1), (0, -1), (1, 0), (-1, 0)):
                s = (t[0] + dx, t[1] + dy)
                if not (0 <= s[0] < w.w and 0 <= s[1] < w.h) or blocked(*s):
                    continue
                dd = math.hypot(s[0] - me[0], s[1] - me[1])
                if dd < sd:
                    stand, sd = s, dd
            if stand is not None:
                best = (d, t, stand)
        return None if best is None else (best[1], best[2])

    def villager_rings_bell(self, v, bell_tile, about_player: bool = False) -> bool:
        """`v` rings the bell at `bell_tile`: the very same ring the player does (swing
        animation, sound, village alert), so everything that reacts to the player's
        ring reacts to this one too. False if the bell is gone."""
        if self.gp.world.wall_torches.get(bell_tile) != "Bl":
            return False
        # ring_bell() words its toast after WHO rang and WHY (see there).
        self._ringer = (v, bool(about_player))
        try:
            self.gp._ring_bell(bell_tile)
        finally:
            self._ringer = None
        return True

    def release_sign(self, wkey) -> None:
        """The player broke this sign: it is theirs from now on (called by GamePanel)."""
        self.managed_signs.discard(wkey)

    def _tidy_signs(self, village, cx, cy) -> None:
        """Houses carry no name signs (a Minecraft village has none): the only building sign is the
        one on the BARRACKS saying it is for guards. Once per village this

          * takes down the old per-house name signs that villages generated by an earlier version
            still have (only signs the village itself wrote -- never one with the player's words), and
          * writes the barracks sign.

        Whatever the player does with those signs afterwards is theirs (release_sign)."""
        done_key = village.vid + ":signs4"
        if done_key in self.sign_done:
            return
        gp = self.gp
        w = gp.world
        wt = w.wall_torches
        for tile, lines in village.legacy_signs.items():
            for dx in (0, -2, 2):
                t = self.local_tile(cx, cy, tile[0] + dx, tile[1])
                if not (0 <= t[0] < w.w and 0 <= t[1] < w.h):
                    return                              # chunk not fully loaded yet: try again next sync
                if wt.get(t) != "Sw":
                    continue
                wkey = gp._wkey(t)
                shown = [l for l in (gp._sign_text.get(wkey) or []) if l]
                if wkey in self.managed_signs or not shown or shown == [l for l in lines if l]:
                    del wt[t]                           # the village's own old name sign: take it down
                    gp._sign_text.pop(wkey, None)
                    gp._object_hp.pop(wkey, None)
                    self.managed_signs.discard(wkey)
        bs = getattr(village, "barracks_sign", None)
        if bs is not None:
            t = self.local_tile(cx, cy, *bs)
            if not (0 <= t[0] < w.w and 0 <= t[1] < w.h):
                return
            if wt.get(t) == "Sw":
                wkey = gp._wkey(t)
                shown = [l for l in (gp._sign_text.get(wkey) or []) if l]
                if not shown or wkey in self.managed_signs or shown[0] == "Barracks":
                    gp._sign_text[wkey] = list(BARRACKS_SIGN)
                    self.managed_signs.add(wkey)
        self.sign_done.add(done_key)

    def _new_villager(self, rec: VillagerRecord, pos):
        """A fresh entity of the right race. Both races live in assets/npc (elves in npc/elf/)."""
        gp = self.gp
        cls = VillagerHuman if rec.race == "human" else VillagerElf
        return cls(pos, gp.tile_size, gp.project_dir / "assets" / "npc", scale=gp.display_scale)

    def _spawn(self, spec, rec: VillagerRecord, cx: int, cy: int) -> None:
        """Load a resident into the world. A villager that has lived before comes back at
        EXACTLY the position it was frozen at (rec.wpos); only one that never existed yet is
        generated at its home / workstation spot for the current time of day."""
        gp = self.gp
        ts = gp.tile_size
        if rec.wpos is not None:
            gx, gy = gp._world_to_local(int(math.floor(rec.wpos[0])), int(math.floor(rec.wpos[1])))
            fx, fy = rec.wpos[0] - math.floor(rec.wpos[0]), rec.wpos[1] - math.floor(rec.wpos[1])
        else:
            ph = self.phase()
            p = spec.home_stand if (ph in ("sleep", "home") or spec.work_stand is None) else spec.work_stand
            gx, gy = self.local_tile(cx, cy, *p)
            fx = fy = 0.5
        if not self._in_area(gx, gy, self.LOAD_MARGIN_TILES):
            return                           # its chunk is not loaded: it stays frozen where it is
        cxp, cyp = (gx + fx) * ts, (gy + fy) * ts
        m = self._new_villager(rec, (cxp - ts // 2, cyp - ts // 2))
        m._world_px = float(cxp - ts // 2)
        m._world_py = float(cyp - ts // 2)
        if not self._settle_free(m):
            return
        m.bind(self, rec, spec)
        gp.monsters.append(m)

    def _save_entity(self, m: Villager) -> None:
        """Copy the live entity's volatile state back into its record."""
        rec = m.record
        if rec is None or m.dying:
            return
        gp = self.gp
        ts = gp.tile_size
        gxf, gyf = m.rect.centerx / ts, m.rect.centery / ts
        if m._in_bed:        # never save a position INSIDE the solid bed: save the spot beside it
            hx, hy = self.tile_of(m, "home")
            gxf, gyf = hx + 0.5, hy + 0.5
        wx, wy = gp._local_to_world(int(math.floor(gxf)), int(math.floor(gyf)))
        rec.wpos = (wx + (gxf - math.floor(gxf)), wy + (gyf - math.floor(gyf)))
        rec.hp = int(m.hp) if m.hp < m.max_hp else 0

    def retire_all(self) -> None:
        """Take every live villager out of the world (saving its record). Used
        before a full viewport rebuild: sync() then re-spawns them at their last
        known world position in the new viewport."""
        gp = self.gp
        for m in [m for m in gp.monsters if getattr(m, "is_villager", False)]:
            self._save_entity(m)
            gp.monsters.remove(m)

    def snapshot_live(self) -> None:
        """Called before saving: refresh every live villager's record."""
        for m in self.gp.monsters:
            if getattr(m, "is_villager", False):
                self._save_entity(m)

    # ── per-frame update ────────────────────────────────────────────────

    def update(self, dt: float) -> None:
        gp = self.gp
        if gp.world is None:
            return
        if gp.current_depth != DEPTH_OVERWORLD:
            self.hovered = None
            self._tick_feedback(dt)
            return
        if not self._city_rep_merged:
            self._merge_city_standings()
        self.freeze_outside()            # chunk residency: unload before anything else can touch them
        self._sync_t -= dt
        if self._sync_t <= 0:
            self._sync_t = 0.5
            self.sync()
        self._door_t -= dt
        if self._door_t <= 0:
            self._update_doors(0.1)
            self._door_t = 0.1
        self._slow_t -= dt
        if self._slow_t <= 0:
            self._slow_t = 1.0
            self._slow_tick()
        self._update_hover()
        self._tick_feedback(dt)

    def _live_villagers(self):
        return [m for m in self.gp.monsters if getattr(m, "is_villager", False)]

    def _slow_tick(self) -> None:
        """Once a second: restocks, healing, replacements, guard hostility, banner."""
        gp = self.gp
        phase = self.phase()
        day = self.day()
        slot = day * 2 + (0 if self.frac() < 0.5 else 1)
        player_c = pygame.Vector2(gp.player.rect.center)
        ts = gp.tile_size
        self._assign_food_drops()
        for m in self._live_villagers():
            if m.dying:
                continue
            rec = m.record
            # Restock twice a day, while at the job-site block.
            if m.trades and phase == "work" and m.at_work and rec.trade.restock_slot != slot:
                trading.restock(rec.trade)
                rec.trade.restock_slot = slot
                if m.profession == "farmer":                 # the harvest feeds the village
                    rec.food = min(FOOD_CAP, rec.food + FARM_YIELD)
            # (No blanket healing here any more: every elf mends itself in
            # VillagerElf._heal_tick -- asleep, from the alchemist, by the fire.)
            self._claim_tick(m, self.door_blocked(gp.world.is_wall_tile))
            self._farm_tick(m, slot, phase)
            self._nomad_wanders_in(m, 1.0)       # (called once a second)
            # (No "lost villager" teleport any more: an elf that wandered or fled far away just
            # keeps living there while its chunk is loaded, is frozen in place when it is not,
            # and walks back by itself when the schedule says so -- like Minecraft.)
            # Hostile village: guards attack on sight.
            # player_hostile() looks the standing up under rep_id(): a CITY keeps ONE standing for
            # all nine districts, so reading it under this chunk's own id (the old code) gave 0 in
            # every district but the centre one -- civilians already fled the player and rang the
            # bell (they use player_hostile) while the guards walked up to them and never swung.
            if m.is_guard and not m.provoked and self.player_hostile(m):
                # "On sight" means SIGHT: a guard on the other side of a wall (or a house the
                # player has walled up) has no idea the player is there.
                if (pygame.Vector2(m.rect.center).distance_to(player_c) <= 9 * ts
                        and self.can_see_rect(m, gp.player.rect)):
                    m.provoke(alert_allies=True)
        self._heal_reputation(day)
        self._dissolve_empty_villages()
        self._update_banner()

    # ── A village with nobody left is not a village ──────────────────────

    def is_dissolved(self, vid: str) -> bool:
        return vid in self.dissolved

    def _dissolve_empty_villages(self) -> None:
        """A village is its PEOPLE. When the last resident is gone -- killed, moved into another
        village, or left to become a nomad at the player's base -- it stops being a village.

        Decided from the saved records alone (so it also catches a village that emptied while
        it was unloaded, and it never generates a chunk):
          * a village counts as populated once one of its generated residents has a record
            (sync registers all of them in the same pass, so one record means all of them);
          * a resident is a record of that village that is alive and NOT a nomad. Children and
            babies count; a villager on a lead still counts until he is let go somewhere
            (_maybe_settle then gives him a new record, which is what empties his old village).
        """
        populated: set[str] = set()
        living: set[str] = set()
        for key, rec in self.records.items():
            if "#" not in key:
                continue
            vid = key.split("#")[0]
            if self._is_spec_key(key):
                populated.add(vid)
            if rec.alive and not rec.nomad:
                living.add(vid)
        for vid in sorted(populated - living - self.dissolved):
            self._dissolve(vid)

    def _dissolve(self, vid: str) -> None:
        try:
            cx, cy = (int(n) for n in vid.split(","))
        except ValueError:
            return
        # Name for the message, taken from what is already known (never generates a chunk).
        cached = self._villages.get((cx, cy))
        name = (self.visited.get(self._pid(), {}).get(vid, {}).get("name")
                or (cached.name if cached is not None else ""))
        self.dissolved.add(vid)
        self._villages.pop((cx, cy), None)
        # Runtime state that only made sense inside a living village.
        self._bell_alarms.pop(vid, None)
        self._dates.pop(vid, None)
        self._breed_t.pop(vid, None)
        if (cx, cy) in set(self._window_chunks()):
            self._push_toast(f"{name or 'The village'} has been abandoned.", (200, 190, 170))

    def _heal_reputation(self, day: int) -> None:
        """Time heals: a bad name recovers a little every in-game day. Without this
        a player who got to outlaw status could never trade (or enter) again."""
        if self._rep_day < 0:
            self._rep_day = day
            return
        if day <= self._rep_day:
            return
        days = day - self._rep_day
        self._rep_day = day
        for book in self.rep.values():
            for vid, r in list(book.items()):
                if r < 0:
                    book[vid] = min(0, r + self.REP_RECOVERY_PER_DAY * days)

    # ── Nomads: villagers who live at the player's base ─────────────────
    # (what they are: see nomads.py)

    def _home_wpos(self, rec, m=None):
        """World position (tiles) a villager is put back at when it got lost: beside its claimed
        bed, else on its village's plaza (None = let the spawn code pick the generated home)."""
        w = rec.bed_stand_w or rec.bed_w
        if w:
            return (w[0] + 0.5, w[1] + 0.5)
        if rec.nomad or self._is_spec_key(rec.key):
            return None
        try:
            cx, cy = self._key_chunk(rec.key)
            village = self._village(cx, cy)
            iw, ih = self._iw_ih()
            return (cx * iw + village.plaza[0] - 1 + 0.5, cy * ih + village.plaza[1] - 1 + 0.5)
        except Exception:
            return None

    @staticmethod
    def _key_num(key: str) -> int:
        try:
            return int(key.split("#")[1])
        except (IndexError, ValueError):
            return -1

    def _is_spec_key(self, key: str) -> bool:
        """Generated residents are numbered 0..N; nomads and village-born babies 1000 and up."""
        return self._key_num(key) < nomads.NOMAD_KEY_BASE

    def _is_extra(self, rec) -> bool:
        """A villager that is not one of the generator's residents (a baby born in the village,
        or a nomad): it lives wherever its record says, not in `village.residents`."""
        return rec.nomad or not self._is_spec_key(rec.key)

    def _spawn_extra(self, rec: VillagerRecord) -> None:
        gp = self.gp
        ts = gp.tile_size
        if rec.wpos is None:
            rec.wpos = self._home_wpos(rec)
            if rec.wpos is None:
                return
        gx, gy = gp._world_to_local(int(math.floor(rec.wpos[0])), int(math.floor(rec.wpos[1])))
        if not self._in_area(gx, gy, self.LOAD_MARGIN_TILES):
            return                                   # its chunk is not loaded: he stays frozen
        fx, fy = rec.wpos[0] - math.floor(rec.wpos[0]), rec.wpos[1] - math.floor(rec.wpos[1])
        cxp, cyp = (gx + fx) * ts, (gy + fy) * ts
        m = self._new_villager(rec, (cxp - ts // 2, cyp - ts // 2))
        m._world_px = float(cxp - ts // 2)
        m._world_py = float(cyp - ts // 2)
        if not self._settle_free(m):
            return
        m.bind(self, rec, nomads.NomadSpec(rec))
        gp.monsters.append(m)

    # ── leads ───────────────────────────────────────────────────────────

    def _leash_refusal(self, v) -> str | None:
        if v.is_guard:
            return "Sworn to guard the village"
        if v.record is not None and v.record.stage == "child":
            return "Too young to travel"
        return None

    def _try_leash(self, v) -> str:
        why = self._leash_refusal(v)
        if why:
            v.say(why + "!", 2.2)
            return "refuse"
        gp = self.gp
        gp._remove_item_from_slot(gp._selected_slot, 1)       # the lead is on him now
        v.leashed = True
        v.panic_t = 0.0
        v._leave_bed()
        v.say("Hey! Where are we going?", 2.2)
        self._push_toast(f"{v.record.name} is on a lead. Right-click to let go.", (235, 220, 160),
                         category="hints")
        return "leash"

    def break_leash(self, v) -> None:
        """He got further away than the lead allows."""
        if getattr(v, "leashed", False):
            self._push_toast("The lead snapped!", (240, 150, 130), category="hints")
            self.release_leash(v)

    def release_leash(self, v) -> None:
        """Let go (or it snapped): the lead goes back to the player, and a villager let go far
        from his own village settles right there (see _maybe_settle)."""
        if not getattr(v, "leashed", False):
            return
        v.leashed = False
        gp = self.gp
        try:
            left = gp._add_item(nomads.LEAD, 1)
        except Exception:
            left = 1
        if left:                                             # inventory full: it falls at his feet
            try:
                gp.item_drops.spawn(nomads.LEAD, 1, v.rect.centerx, v.rect.centery,
                                    depth=gp.current_depth, tile_size=gp.tile_size, scale=gp.display_scale)
            except Exception:
                pass
        self._maybe_settle(v)

    def _maybe_settle(self, v) -> None:
        """A villager let go (or whose lead snapped) makes his home where he is now, like a
        Minecraft villager that claims whatever beds and workstations are around it:
          * in/near HIS OWN village (and not a nomad): home sweet home, nothing changes;
          * in/near ANY OTHER village (or a nomad back in one): he moves in -- he becomes one
            of its villagers, sleeps in its beds, works at its workstations (see _adopt);
          * out in the wild: he becomes a nomad of the player's base (see _become_nomad)."""
        if v.record is None or v.is_guard or v.record.stage == "child":
            return
        rec = v.record
        me = v._tile()
        village = self.village_at_tile(me[0], me[1], margin=nomads.NOMAD_FAR_TILES)
        if village is not None:
            if not rec.nomad and (village.cx, village.cy) == self._key_chunk(v.vid):
                v.say("Home sweet home!", 2.0)               # let go near his own village
                return
            self._adopt(v, village)
            return
        if rec.nomad:
            # Carried to another spot in the wild: claims left behind are too far to use.
            mx, my = self.gp._local_to_world(*me)
            r = nomads.NOMAD_CLAIM_RADIUS
            if rec.bed_w and max(abs(mx - rec.bed_w[0]), abs(my - rec.bed_w[1])) > r:
                rec.bed_w = rec.bed_stand_w = None
            if rec.job_w and max(abs(mx - rec.job_w[0]), abs(my - rec.job_w[1])) > r:
                rec.job_w = rec.job_stand_w = None
            v._settled = None
            v._bed_retry_at = v._job_retry_at = 0.0
            return
        self._become_nomad(v)

    NOMAD_MOVE_IN_S = 5.0     # a homeless nomad that stays this long inside a village's grounds moves in

    def _nomad_wanders_in(self, v, dt: float) -> None:
        """A nomad with no bed of his own who walks into a village by himself and stays there
        moves in, like a homeless Minecraft villager claiming a free bed in the first village
        he reaches. (Before, settling only ever happened at the moment he was let go, so one
        that wandered in later just hung about the village forever.) A nomad who HAS a bed at the
        player's base is not stolen away: he has a home and goes back to it."""
        rec = v.record
        if (rec is None or not rec.nomad or v.dying or v.is_guard or getattr(v, "leashed", False)
                or v.panic_t > 0 or rec.bed_w):
            v._nomad_dwell = 0.0
            return
        me = v._tile()
        village = self.village_at_tile(me[0], me[1])
        if village is None or self.is_dissolved(village.vid):
            v._nomad_dwell = 0.0
            return
        v._nomad_dwell = getattr(v, "_nomad_dwell", 0.0) + dt
        if v._nomad_dwell >= self.NOMAD_MOVE_IN_S:
            v._nomad_dwell = 0.0
            self._adopt(v, village)

    def _adopt(self, v, village) -> None:
        """The villager moves into `village`: his record gets a key of THAT village (so every
        village rule -- area, plaza, guard quota, bell, reputation, breeding -- now applies to
        him), his old bed and workstation are released, and he claims new ones here. Minecraft
        keeps a profession only for a villager that has traded; one that never did becomes
        unemployed and takes whatever workstation is free."""
        old = v.record
        day = self.day()
        self.nomad_seq += 1
        key = f"{village.cx},{village.cy}#{nomads.NOMAD_KEY_BASE + self.nomad_seq}"
        self._save_entity(v)                                 # position / hp onto the old record
        prof, trade = old.profession, old.trade
        if prof != UNEMPLOYED and not self.has_traded(old):
            prof, trade = UNEMPLOYED, TradeState(UNEMPLOYED)
        nrec = VillagerRecord(key=key, profession=prof, name=old.name, trade=trade,
                              alive=True, hp=old.hp, wpos=old.wpos, role=prof,
                              stage="adult", born_day=-1, nomad=False, claimed=True, food=old.food)
        self.records[key] = nrec
        old.alive, old.died_day, old.wpos = False, day, None
        old.bed_w = old.bed_stand_w = old.job_w = old.job_stand_w = None
        was_nomad = old.nomad
        v.record, v.vid, v.spec = nrec, key, nomads.NomadSpec(nrec)
        v.guard_index = 0
        v._settled = None
        v._bed_retry_at = v._job_retry_at = 0.0
        if prof != old.profession:
            v.change_profession(prof)
        self._push_toast(f"{nrec.name} moved into {village.name}.", (150, 235, 160))
        v.say("This looks like a nice place to live!" if not was_nomad else "Home at last!", 2.6)

    def _become_nomad(self, v) -> None:
        old = v.record
        day = self.day()
        cx, cy = self._key_chunk(v.vid)
        self.nomad_seq += 1
        key = f"{cx},{cy}#{nomads.NOMAD_KEY_BASE + self.nomad_seq}"
        self._save_entity(v)                                 # position / hp onto the old record
        nrec = VillagerRecord(key=key, profession=old.profession, name=old.name, trade=old.trade,
                              alive=True, hp=old.hp, wpos=old.wpos, role=old.profession,
                              stage="adult", born_day=-1, nomad=True, claimed=True, food=old.food)
        self.records[key] = nrec
        # The bed (and workstation) he leaves are free again: other villagers may claim them,
        # and the village has a free bed for a baby.
        old.alive, old.died_day, old.wpos = False, day, None
        old.bed_w = old.bed_stand_w = old.job_w = old.job_stand_w = None
        v.record, v.vid, v.spec = nrec, key, nomads.NomadSpec(nrec)
        v.guard_index = 0
        v._settled = None
        site = nomads.jobsite_name(nrec.profession)
        need = "a bed" + (f" and {nomads.with_article(site)}" if site else "")
        self._push_toast(f"{nrec.name} will live here. He needs {need} nearby.", (150, 235, 160))
        v.say("I could live here...", 2.5)
        # Taking in a homeless villager earns the settlers' trust (a few times over).
        before = self.get_rep(self.CAMP_ID)
        gain = self.earn_rep(self.CAMP_ID, "rescue", toast=False)
        self._report_deed(self.CAMP_ID, "rescue", gain, before,
                          {"gain": "you gave a villager a home",
                           "used": "your settlers have nothing more to thank you for giving homes"}, once=True)

    # ── Generations: births, growing up, house signs ────────────────────

    def _life_cycle(self, village, cx: int, cy: int) -> None:
        """Called for every loaded village: children grow up (decided from the saved records, so
        it also catches up after the player has been away) and willing pairs look for a baby."""
        day = self.day()
        for k, rec in list(self.records.items()):
            if (k.startswith(village.vid + "#") and not rec.nomad and rec.alive
                    and rec.stage == "child" and rec.born_day >= 0
                    and day - rec.born_day >= self.CHILD_DAYS):
                self._grow_up(village, rec)
        self._breeding(village, cx, cy)

    # -- breeding ---------------------------------------------------------

    def _willing(self, m, now: float) -> bool:
        """Is this villager in the mood for a baby right now? Adult, not a guard, fed, rested
        from its last baby, awake, calm and not on a lead."""
        rec = m.record
        return (rec is not None and rec.stage == "adult" and rec.alive and not m.dying
                and not m.is_guard and not rec.nomad and not m.leashed
                and rec.food >= FOOD_NEEDED and now >= rec.breed_after
                and not (m.sleeping or m._in_bed) and m.panic_t <= 0 and not m.provoked
                and m._shelter_t <= 0 and m._alarm_t <= 0)

    def _breeding(self, village, cx: int, cy: int) -> None:
        gp = self.gp
        now = float(gp._playtime)
        if now < self._breed_t.get(village.vid, 0.0):
            return
        self._breed_t[village.vid] = now + self.BREED_TICK_S
        live = [m for m in self._live_villagers()
                if not m.dying and m.vid.split("#")[0] == village.vid and not m.record.nomad]
        for m in live:
            # The parent goes to its own bed, lies down a little and then gives birth (see
            # is_expecting / give_birth, driven from VillagerElf._civilian_logic). This is only the
            # safety net: if that still has not happened after LABOR_TIMEOUT_S of waking time (path
            # blocked, bed boxed in ...) the baby is born where the parent stands rather than never.
            if m.record.expect_bed_w:
                if self.phase() != "sleep":
                    m._labor_wait = getattr(m, "_labor_wait", 0.0) + self.BREED_TICK_S
                if getattr(m, "_labor_wait", 0.0) >= self.LABOR_TIMEOUT_S:
                    self._deliver(village, cx, cy, m)
                    if not m.record.expect_bed_w and m._in_bed and not (self.phase() == "sleep"):
                        m.sleeping = False
                        m._leave_bed()
            else:
                m._labor_wait = 0.0
        date = self._dates.get(village.vid)
        if date is not None:
            self._continue_date(village, cx, cy, date, live, now)
            return
        if self.phase() == "sleep":
            return                                   # nobody makes a baby at night
        willing = [m for m in live if self._willing(m, now)]
        if len(willing) < 2:
            return
        if not self.free_beds(willing[0]):
            return                                   # no free bed: a Minecraft villager won't
        ts = gp.tile_size
        best = None
        for i, a in enumerate(willing):
            for b in willing[i + 1:]:
                d = pygame.Vector2(a.rect.center).distance_to(b.rect.center) / ts
                if best is None or d < best[0]:
                    best = (d, a, b)
        if best is None or best[0] > 18:
            return
        _d, a, b = best
        self._dates[village.vid] = {"a": a.vid, "b": b.vid, "spot_w": gp._local_to_world(*a._tile()),
                                    "until": now + self.DATE_TIMEOUT_S}

    def _continue_date(self, village, cx, cy, date, live, now: float) -> None:
        by = {m.vid: m for m in live}
        a, b = by.get(date["a"]), by.get(date["b"])
        if a is None or b is None or not (self._willing(a, now) and self._willing(b, now)):
            self._dates.pop(village.vid, None)       # one of them was scared off / went to bed / left
            return
        if now > date["until"]:
            for m in (a, b):
                m.record.breed_after = now + self.DATE_RETRY_S
            self._dates.pop(village.vid, None)
            return
        close = self.DATE_CLOSE_TILES * self.gp.tile_size
        if pygame.Vector2(a.rect.center).distance_to(b.rect.center) < close * 3:
            self._love(a, 2)                          # sweet-talking on the way
            self._love(b, 2)
        if pygame.Vector2(a.rect.center).distance_to(b.rect.center) <= close:
            self._dates.pop(village.vid, None)
            self._give_birth(village, cx, cy, a, b, now)

    def _give_birth(self, village, cx, cy, a, b, now: float) -> None:
        """The date worked out. The baby is not born yet: a free bed is RESERVED for it and it
        arrives in the morning, after the parents have slept (see _deliver)."""
        gp = self.gp
        free = self.free_beds(a)
        blocked = self.door_blocked(gp.world.is_wall_tile)
        me = a._tile()
        free.sort(key=lambda t: (self.is_guard_post(t), math.hypot(t[0] - me[0], t[1] - me[1])))   # barracks beds last
        bed = stand = None
        for t in free[:4]:
            stand = self._bed_stand_for(t, blocked)
            if stand is not None:
                bed = t
                break
        if bed is None:                              # the last free bed was taken meanwhile
            for m in (a, b):
                m.record.breed_after = now + self.DATE_RETRY_S
            return
        a.record.expect_bed_w, a.record.expect_stand_w = gp._local_to_world(*bed), gp._local_to_world(*stand)
        a.record.conceived_day = self.day()
        for m in (a, b):
            m.record.food = max(0, m.record.food - FOOD_NEEDED)
            m.record.breed_after = now + self.BREED_COOLDOWN_S
            self._love(m, 7)

    LABOR_TIMEOUT_S = 45.0        # awake seconds before a parent that cannot reach its bed gives birth anyway

    LABOR_BED_S = 6.0             # seconds the parent lies in bed before the baby arrives

    def is_expecting(self, v) -> bool:
        """Is `v` an adult with a baby on the way (a bed is reserved for it)?"""
        rec = v.record
        return rec is not None and bool(rec.expect_bed_w) and rec.stage == "adult"

    def give_birth(self, v) -> None:
        """The expecting parent has lain in bed long enough: the baby is born into its reserved bed."""
        now = float(getattr(self.gp, "_playtime", 0.0))
        if now < getattr(v, "_labor_retry_at", 0.0):         # no free bed yet: do not rescan every frame
            return
        v._labor_retry_at = now + 2.0
        cx, cy = self._key_chunk(v.vid)
        village = self._village(cx, cy)
        if village is None or not v.record.expect_bed_w:
            return
        self._deliver(village, cx, cy, v)
        if not v.record.expect_bed_w:                # it worked (no free bed left = still waiting)
            v.say("Our little one is here!", 2.6)

    def _deliver(self, village, cx, cy, a) -> None:
        """The baby is born into the bed reserved for it (any free bed, barracks
        ones last, if that one was broken meanwhile). If no bed is free at all the baby simply waits
        -- the reservation is kept, so it is born the moment a bed exists, never silently lost."""
        gp = self.gp
        rec_a = a.record
        bed_l = gp._world_to_local(*rec_a.expect_bed_w)
        stand_w = rec_a.expect_stand_w
        if gp.world.objects.get(bed_l) != BED:       # the bed was broken meanwhile: any other free one
            free = self.free_beds(a, include=rec_a.expect_bed_w)
            blocked = self.door_blocked(gp.world.is_wall_tile)
            for t in free[:4]:
                st = self._bed_stand_for(t, blocked)
                if st is not None:
                    bed_l, stand_w = t, gp._local_to_world(*st)
                    break
            else:
                return                               # no free bed yet: stay pregnant, retry next tick
        rec_a.expect_bed_w = rec_a.expect_stand_w = None
        self._save_entity(a)
        self.nomad_seq += 1                          # baby keys: "<cx>,<cy>#<1000+n>"
        key = f"{cx},{cy}#{nomads.NOMAD_KEY_BASE + self.nomad_seq}"
        rec = VillagerRecord(key=key, profession="child", name=self._new_elf_name(village),
                             trade=TradeState("child"), alive=True, hp=0, wpos=rec_a.wpos,
                             role=UNEMPLOYED, stage="child", born_day=self.day(),
                             bed_w=gp._local_to_world(*bed_l), bed_stand_w=stand_w, claimed=True,
                             race=village.race)
        self.records[key] = rec
        self._love(a, 4)
        if self.noticed(a):
            self._push_toast(f"A baby {'human' if village.race == 'human' else 'elf'}, {rec.name}, "
                             f"was born in {village.name}!", (150, 235, 160))

    def _love(self, m, count: int = 5) -> None:
        """Minecraft 'love' particles: little heart-shaped particles floating up from a villager."""
        self.gp.particles.spawn_hearts(m.rect.centerx, m.rect.top, count)

    # -- food ---------------------------------------------------------------

    def _farm_tick(self, m, slot: int, phase: str) -> None:
        """A farmer shares what it harvested with the hungry villagers around the village by day."""
        rec = m.record
        if m.profession != "farmer" or rec.food <= 0 or phase in ("sleep", "home") or m.dying:
            return
        m._share_t = getattr(m, "_share_t", 0.0) - 1.0
        if m._share_t > 0:
            return
        m._share_t = FOOD_SHARE_EVERY_S
        ts = self.gp.tile_size
        vid = m.vid.split("#")[0]
        for o in self._live_villagers():
            if o is m or o.dying or o.is_guard or o.record.stage != "adult" or o.vid.split("#")[0] != vid:
                continue
            if o.record.food >= FOOD_NEEDED or rec.food <= 0:
                continue
            if pygame.Vector2(o.rect.center).distance_to(m.rect.center) <= FOOD_SHARE_TILES * ts:
                give = min(FOOD_SHARE_AMOUNT, rec.food)
                rec.food -= give
                o.record.food = min(FOOD_CAP, o.record.food + give)
                if o.record.food == FOOD_NEEDED:
                    o.say("Thanks, I'm full!", 2.2)

    # -- dropped food (Minecraft: toss food near a villager and the closest one picks it up) --

    FOOD_SEEK_TILES = 12.0        # a hungry villager notices food on the ground this far away
    FOOD_EAT_PX = 20.0            # ...and picks it up when it is this close

    def _hungry(self, m, any_food: bool = False) -> bool:
        """`any_food`: ignore how full it is (the suspicious soup tempts even a well-fed villager)."""
        rec = m.record
        return (rec is not None and rec.stage == "adult" and rec.alive and not m.dying
                and not m.is_guard and not m.leashed and (any_food or rec.food < FOOD_NEEDED)
                and not (m.sleeping or m._in_bed) and m.panic_t <= 0 and not m.provoked)

    def _assign_food_drops(self) -> None:
        """Each piece of food lying on the ground is claimed by the CLOSEST hungry villager that
        can see it; that villager walks over (see VillagerElf) and eats it (eat_drop)."""
        gp = self.gp
        ts = gp.tile_size
        for m in self._live_villagers():
            m._food_drop = None
        drops = [d for d in gp.item_drops.drops
                 if d.item_name in FOOD_VALUES and d.depth == gp.current_depth and d.count > 0]
        if not drops:
            return
        live = self._live_villagers()
        for d in drops:
            sus = d.item_name == SUS_SOUP
            best = None
            for m in live:
                if m._food_drop is not None or not self._hungry(m, any_food=sus):
                    continue                                  # already on its way to other food
                dist = math.hypot(m.rect.centerx - d.x, m.rect.centery - d.y) / ts
                if dist <= self.FOOD_SEEK_TILES and (best is None or dist < best[0]):
                    best = (dist, m)
            if best is not None:
                best[1]._food_drop = d

    def food_goal(self, v):
        """Local tile of the dropped food `v` is going for, or None."""
        d = getattr(v, "_food_drop", None)
        if (d is None or d not in self.gp.item_drops.drops
                or not self._hungry(v, any_food=(d.item_name == SUS_SOUP))):
            return None
        ts = self.gp.tile_size
        return (int(d.x // ts), int(d.y // ts))

    def eat_drop(self, v) -> None:
        """The villager reached the food: it eats as much as it needs (the rest stays on the ground)."""
        d = getattr(v, "_food_drop", None)
        if d is None or d not in self.gp.item_drops.drops:
            return
        if math.hypot(v.rect.centerx - d.x, v.rect.centery - d.y) > self.FOOD_EAT_PX + self.gp.tile_size * 0.6:
            return
        rec = v.record
        if d.item_name == SUS_SOUP:
            # It eats the suspicious soup... and dies. One soup per villager.
            d.count -= 1
            if d.count <= 0:
                self.gp.item_drops.drops.remove(d)
            v._food_drop = None
            v.say("Mmm... huh? What's in this stew?!", 1.5)
            v.die_of_poison()
            return
        value = FOOD_VALUES[d.item_name]
        while d.count > 0 and rec.food < FOOD_NEEDED:
            d.count -= 1
            rec.food = min(FOOD_CAP, rec.food + value)
        if d.count <= 0:
            self.gp.item_drops.drops.remove(d)
        v._food_drop = None
        if rec.food >= FOOD_NEEDED:
            self._love(v, 3)                          # fed enough: willing (hearts, like Minecraft)
        else:
            v.say("Yum, thanks!", 2.2)

    def _new_elf_name(self, village) -> str:
        """A name nobody in this village has (or had): new elves never reuse an old one."""
        used = self.name_history.setdefault(village.vid, set())
        taken = used | {r.name for k, r in self.records.items() if k.startswith(village.vid + "#")}
        taken |= {s.name for s in village.residents}
        if village.race == "human":
            for _ in range(200):
                n = human_name(random, set())
                if n not in taken:
                    used.add(n)
                    return n
        for _ in range(200):
            n = random.choice(_NAME_A) + random.choice(_NAME_B)
            if n not in taken:
                used.add(n)
                return n
        n = random.choice(_NAME_A) + random.choice(_NAME_B)       # every name used: start repeating
        used.add(n)
        return n

    def _grow_up(self, village, rec) -> None:
        """A child becomes an UNEMPLOYED adult: it has to find a workstation (or a guard post)."""
        seen = False
        for m in self._live_villagers():
            if m.vid == rec.key:                # retire the little one; sync() brings the grown-up
                seen = self.noticed(m)
                self._save_entity(m)            # back (new size, new cloak) at the same spot
                self.gp.monsters.remove(m)
        rec.stage, rec.profession, rec.role, rec.hp = "adult", UNEMPLOYED, UNEMPLOYED, 0
        rec.trade = TradeState(UNEMPLOYED)
        if seen:
            self._push_toast(f"{rec.name} grew up and is looking for work.", (150, 235, 160))

    def _update_banner(self) -> None:
        gp = self.gp
        ts = gp.tile_size
        gxf, gyf = gp.player.rect.centerx / ts, gp.player.rect.centery / ts
        inside = self.village_at_tile(int(gxf), int(gyf))
        vid = inside.rep_vid if inside else None
        if vid != self._inside_vid:
            self._inside_vid = vid
            if inside is not None:
                if inside.kind == "city":          # all nine districts of the city
                    ccx, ccy = (int(n) for n in inside.city_id.split(","))
                    prefixes = tuple(f"{ccx + dx},{ccy + dy}#" for dx in (-1, 0, 1) for dy in (-1, 0, 1))
                else:
                    prefixes = (vid + "#",)
                n = sum(1 for r in self.records.values()
                        if r.key.startswith(prefixes) and r.alive)
                self._record_visit(inside)
                rep = self.get_rep(vid)
                col = ((150, 235, 160) if rep >= 5 else (240, 150, 130) if rep <= -15 else (200, 220, 235))
                beds = ""
                nearby = next((m for m in self._live_villagers()
                               if m.vid.split("#")[0] == vid and not m.dying and not m.record.nomad), None)
                if nearby is not None:
                    fb = self.free_bed_count(nearby)
                    beds = f"  -  {fb} free bed{'s' if fb != 1 else ''}"
                if self._notify_ok("village"):
                    self.banner = [inside.name,
                                   f"{trading.reputation_label(rep)}  -  {inside.kind_label}  -  {n} residents{beds}",
                                   4.0, col]

    def village_at_tile(self, gx: int, gy: int, margin: int | None = None):
        """The village whose grounds contain composite tile (gx, gy), else None."""
        gp = self.gp
        if gp.current_depth != DEPTH_OVERWORLD:
            return None
        margin = self.VILLAGE_MARGIN if margin is None else margin
        iw, ih = self._iw_ih()
        wx, wy = gp._local_to_world(int(gx), int(gy))
        village = self._village(wx // iw, wy // ih)
        if village is None:
            return None
        lx, ly = wx % iw + 1, wy % ih + 1
        x0, y0, x1, y1 = village.rect
        if x0 - margin <= lx <= x1 + margin and y0 - margin <= ly <= y1 + margin:
            return village
        return None

    def protected_tile(self, gx: int, gy: int) -> bool:
        """True inside (or just around) a village: no ambient monster spawns."""
        gp = self.gp
        if gp.current_depth != DEPTH_OVERWORLD:
            return False
        ccx, ccy, lx, ly = gp._composite_to_chunk_local(gx, gy)
        village = self._village(ccx, ccy)
        if village is None:
            return False
        x0, y0, x1, y1 = village.rect
        return x0 - 3 <= lx <= x1 + 3 and y0 - 3 <= ly <= y1 + 3

    # ── hover / hints ───────────────────────────────────────────────────

    def _update_hover(self) -> None:
        gp = self.gp
        for m in self._live_villagers():
            m.hovered = False
        self.hovered = None
        if not gp.camera:
            return
        mx, my = gp.input_manager.mouse_pos()
        wx = mx + int(gp.camera.offset.x)
        wy = my + int(gp.camera.offset.y)
        ts = gp.tile_size
        best, best_d = None, 1e9
        for m in self._live_villagers():
            if m.dying:
                continue
            hit = m.hurt_rect.inflate(int(ts * 0.5), int(ts * 0.9)).move(0, -int(ts * 0.25) + m.draw_dy)
            if hit.collidepoint(wx, wy):
                d = pygame.Vector2(m.rect.center).distance_to((wx, wy))
                if d < best_d:
                    best, best_d = m, d
        if best is not None and not self.panel_open():
            best.hovered = True
            self.hovered = best

    def panel_open(self) -> bool:
        return bool(getattr(self.gp, "trade_open", False))

    def is_trading_with_player(self, v) -> bool:
        """Is the trade window open with THIS villager? He then stands still and faces the player
        instead of carrying on with his routine, like a Minecraft villager you are trading with."""
        gp = self.gp
        return bool(getattr(gp, "trade_open", False)) and getattr(gp, "_trade_villager", None) is v

    def player_dist_tiles(self, v) -> float:
        gp = self.gp
        return pygame.Vector2(v.rect.center).distance_to(gp.player.rect.center) / gp.tile_size

    NOTICE_TILES = 32            # how far the player sees/hears a villager's news

    def noticed(self, v) -> bool:
        """THE rule for every notification about something that happens to a villager on its own
        (a birth, a death, a new job, a bell...): the player only hears about it if they were
        there -- within NOTICE_TILES of the villager, or inside that villager's own village.
        Things the player does themselves (trading, hitting, a lead) always give feedback."""
        if v is None:
            return False
        if self.player_dist_tiles(v) <= self.NOTICE_TILES:
            return True
        rid = self.rep_id(v)
        return rid != self.CAMP_ID and self._inside_vid is not None and self._inside_vid == rid

    def villager_voice(self, v, cooldown: float = 1.0) -> None:
        """Make villager `v` say "huh?" (voice picked by its gender, volume by distance)."""
        if v is None or v.dying or v._huh_cd > 0:
            return
        snd = getattr(self.gp, "sound", None)
        if snd is None or not hasattr(snd, "play_villager_huh"):
            return
        v._huh_cd = cooldown
        snd.play_villager_huh(v.is_female, self.player_dist_tiles(v),
                              (v.rect.centerx - self.gp.player.rect.centerx) / self.gp.tile_size)

    def _pid(self) -> str:
        return getattr(self.gp, "player_id", self.LOCAL_PID)

    def get_rep(self, vid: str, pid: str | None = None) -> int:
        return self.rep.get(pid or self._pid(), {}).get(vid, 0)

    def rep_id(self, v) -> str:
        """Whose opinion of the player counts for this villager: his village's, or -- for a
        nomad living at the player's base -- the settlers' own (never the village he left)."""
        if v.record is not None and v.record.nomad:
            return self.CAMP_ID
        chunk_vid = v.vid.split("#")[0]
        try:                                   # a city district answers for its whole city
            village = self.village_of(v)
        except Exception:
            village = None
        return village.rep_vid if village is not None else chunk_vid

    _city_rep_merged = False

    def _merge_city_standings(self) -> None:
        """A city has ONE standing (Village.rep_vid = the centre chunk's id), but saves made while
        every district kept its own score still hold one entry per district chunk.  Fold those
        into the city's entry once: the WORST score wins when any is negative (a crime is never
        forgiven by walking to another district), otherwise the best; the earned-caps and the
        'slept' day take the max; the visit rows collapse into the city's row."""
        ws = getattr(self.gp, "world_state", None)
        if ws is None:
            return
        self._city_rep_merged = True
        cp = ws.city_planner

        def city_of(vid):
            try:
                cx, cy = self._key_chunk(vid)
            except Exception:
                return None                      # the settlers' camp id etc.
            c = cp.center_of(cx, cy)
            return None if c is None else f"{c[0]},{c[1]}"

        for pid, book in self.rep.items():
            for vid in [k for k in book if city_of(k) not in (None, k)]:
                cid = city_of(vid)
                vals = [book.pop(vid)] + ([book[cid]] if cid in book else [])
                book[cid] = min(vals) if min(vals) < 0 else max(vals)
        for pid, book in self.earned.items():
            for vid in [k for k in book if city_of(k) not in (None, k)]:
                cid, src = city_of(vid), book.pop(vid)
                tgt = book.setdefault(cid, {})
                for k, n in src.items():
                    tgt[k] = max(tgt.get(k, 0), n)
        for pid, book in self.slept_day.items():
            for vid in [k for k in book if city_of(k) not in (None, k)]:
                cid, day = city_of(vid), book.pop(vid)
                book[cid] = max(day, book.get(cid, -1))
        for pid, book in self.visited.items():
            for vid in [k for k in book if city_of(k) not in (None, k)]:
                cid, row = city_of(vid), book.pop(vid)
                cur = book.get(cid)
                if cur is None:
                    book[cid] = {"name": "", "last": row.get("last", -1.0)}   # name is re-read from the city
                else:
                    cur["last"] = max(cur.get("last", -1.0), row.get("last", -1.0))
        for pid in list(self.earned):
            for vid in list(self.earned[pid]):
                self._sync_earned(vid, pid)

    def vid_rep(self, v) -> int:
        """The CURRENT player's standing with v's village / settlers (also drives their prices)."""
        return self.get_rep(self.rep_id(v))

    def _vname(self, v) -> str:
        if v.record is not None and v.record.nomad:
            return "our camp"
        village = self.village_of(v)
        return village.name if village else "the village"

    def _caps(self, vid: str) -> dict:
        return self.CAMP_REP_CAPS if vid == self.CAMP_ID else self.REP_CAPS

    def _standing_word(self, vid: str) -> str:
        return "Settlers' trust" if vid == self.CAMP_ID else "Village standing"

    def hover_hint(self, v) -> str | None:
        if self.player_dist_tiles(v) > INTERACT_TILES:
            return "Come closer"
        return self._interaction_status(v)[1]

    def hint_ok(self, v) -> bool:
        return self.player_dist_tiles(v) <= INTERACT_TILES and self._interaction_status(v)[0]

    def _interaction_status(self, v) -> tuple[bool, str]:
        if getattr(v, "leashed", False):
            return True, "Right-click to let go"
        if self.gp._held_item_name() == nomads.LEAD:
            why = self._leash_refusal(v)
            return (False, why) if why else (True, "Right-click to leash")
        if v.panic_t > 0:
            return False, "Terrified!"
        if v.sleeping:
            return False, "Zzz... (asleep)"
        if self.vid_rep(v) <= trading.REP_REFUSE:
            return False, "Won't deal with you"
        rec = v.record
        if not v.trades:
            if v.profession == UNEMPLOYED and rec is not None and rec.stage == "adult":
                return True, "Unemployed - right-click to talk"
            return True, "Right-click to talk"
        if not self.has_job(v):
            if v.record.nomad:
                return False, f"Needs {nomads.with_article(nomads.jobsite_name(v.record.profession) or 'workplace')} nearby"
            return False, "Workplace destroyed"
        return True, "Right-click to trade"

    # ── interaction (right click) ───────────────────────────────────────

    def _sleep_line(self, v) -> str:
        """What a sleeper mumbles. Not always 'come back in the morning': the night-watch
        guard sleeps through the DAY, and a wounded guard is in bed mending at any hour."""
        if v.is_guard and getattr(v, "_relieved", False):
            return "Zzz... mending... come back later..."
        if self.phase() == "sleep":
            return "Zzz... come back in the morning..."
        if v.is_guard:
            return "Zzz... night watch... come back this evening..."
        return "Zzz... come back later..."

    def villager_at_cursor(self):
        return self.hovered

    def interact(self, v) -> str:
        """Right-click on a villager. Returns what happened."""
        if v is None or v.dying:
            return "none"
        if self.player_dist_tiles(v) > INTERACT_TILES:
            v.say("Come a bit closer!", 1.8)
            return "far"
        if getattr(v, "leashed", False):                 # on a lead: right-click lets go
            self.release_leash(v)
            return "unleash"
        if self.gp._held_item_name() == nomads.LEAD:     # holding a lead: take him with you
            return self._try_leash(v)
        vname = self._vname(v)
        if v.panic_t > 0:
            return "panic"
        if v.sleeping:
            v.say(self._sleep_line(v), 2.5)
            return "sleeping"
        if self.vid_rep(v) <= trading.REP_REFUSE:
            v.say(hostile_line(v.profession).format(village=vname), 2.8)
            return "refuse"
        if not v.trades:
            v.say(self._gossip(v, vname), 3.2)
            return "talk"
        if not self.has_job(v):
            v.say("My workstation is gone... I can't trade!", 3.0)
            return "nojob"
        self.gp._open_trade(v)
        v.say("Welcome! Take a look.", 2.0)
        return "trade"

    def source_open(self, vid: str, source: str, pid: str | None = None) -> bool:
        """Can this deed still raise the player's standing in the village (cap not yet used up)?"""
        pid = pid or self._pid()
        caps = self._caps(vid)
        return source in caps and self.earned.get(pid, {}).get(vid, {}).get(source, 0) < caps[source]

    def hint_line(self, v, vname: str) -> str | None:
        """A villager's hint about what the village needs, based on how it sees the player.
        None when there is nothing to hint at (you are on its good side AND every source is used up)."""
        if v.record is not None and v.record.nomad:
            return None                                  # a settler has no village to worry about
        vid = self.rep_id(v)                             # a city district answers for its whole city
        rep = self.get_rep(vid)
        if rep <= trading.REP_REFUSE:
            return None                                  # they won't speak to you at all
        if rep < 0:
            return random.choice(HINTS_REDEEM).format(village=vname)
        open_src = [k for k in HINTS if self.source_open(vid, k)]
        if v.is_guard and "kill" in open_src and random.random() < 0.5:
            open_src = ["kill"]                          # guards are the ones who worry about monsters
        elif v.trades and "trade" in open_src and random.random() < 0.5:
            open_src = ["trade"]                         # a merchant talks about business
        if not open_src:
            return None
        return random.choice(HINTS[random.choice(open_src)]).format(village=vname)

    def _gossip(self, v, vname) -> str:
        rep = self.vid_rep(v)
        night = self.phase() in ("sleep",)
        if rep < 25 or random.random() < 0.5:
            hint = self.hint_line(v, vname) if random.random() < 0.6 else None
            if hint:
                return hint
        if rep >= 25 and random.random() < 0.6:
            return random.choice(FRIENDLY).format(village=vname)
        if rep < 5 and random.random() < 0.5:
            return random.choice(STRANGER).format(village=vname)
        if v.is_guard and night:
            return random.choice(NIGHT_GUARD)
        return random.choice(LINES.get(v.profession, LINES["commoner"])).format(village=vname)

    def can_see_rect(self, v, rect) -> bool:
        """Does villager `v` have a clear line of sight to `rect` (the player, say)? Walls and
        closed doors block it. Every 'does he notice me?' check should go through this (or the
        villager's own _scan_threats) rather than a plain distance test, so nobody reacts to
        someone behind a wall."""
        sb = getattr(v, "_sight_blocked", None)
        if sb is None:
            return True
        ts = self.gp.tile_size
        return has_line_of_sight(int(v.rect.centerx) // ts, int(v.rect.centery) // ts,
                                 int(rect.centerx) // ts, int(rect.centery) // ts, sb)

    def maybe_greet(self, v, player_rect) -> None:
        """Called each frame by a villager that is up and about."""
        if v._greet_cd > 0 or v._speech_t > 0:
            return
        gp = self.gp
        d = pygame.Vector2(v.rect.center).distance_to(player_rect.center) / gp.tile_size
        if d > 3.4:
            return
        if not self.can_see_rect(v, player_rect):
            return                      # a wall in between: he has not noticed you
        v._greet_cd = random.uniform(14.0, 28.0)
        vname = self._vname(v)
        rep = self.vid_rep(v)
        hint = self.hint_line(v, vname) if random.random() < 0.3 else None
        if rep <= trading.REP_REFUSE:
            line = hostile_line(v.profession)
        elif hint:
            v.say(hint, 3.4)
            return
        elif rep >= 25 and random.random() < 0.35:
            line = random.choice(FRIENDLY)
        elif rep < 5 and random.random() < 0.4:
            line = random.choice(STRANGER)
        else:
            line = random.choice(LINES.get(v.profession, LINES["commoner"]))
        v.say(line.format(village=vname), 3.0)

    # ── reputation & crime ──────────────────────────────────────────────

    def add_rep(self, vid: str, delta: int, pid: str | None = None) -> int:
        pid = pid or self._pid()
        new = max(trading.REP_MIN, min(trading.REP_MAX, self.get_rep(vid, pid) + delta))
        self.rep.setdefault(pid, {})[vid] = new
        if delta < 0:
            self._sync_earned(vid, pid)
        return new

    def _sync_earned(self, vid: str, pid: str | None = None) -> None:
        """Keep the 'points earned' counters honest after standing is LOST.

        The caps limit how much standing each source can give you, so they must count what
        you still HOLD, not what you ever got. Otherwise a penalty would leave you with caps
        that are already used up, and the top could never be reached again. When standing
        drops, take the loss back out of the counters (in proportion to each source) so those
        deeds can be done again to rebuild it."""
        pid = pid or self._pid()
        book = self.earned.get(pid, {}).get(vid)
        if not book:
            return
        allowed = max(0, self.get_rep(vid, pid))
        total = sum(book.values())
        if total <= allowed:
            return
        excess = total - allowed
        cut = {k: excess * v // total for k, v in book.items()}
        left = excess - sum(cut.values())
        # hand the rounding leftovers to the sources with the biggest fractional share
        order = sorted(book, key=lambda k: -((excess * book[k]) % total))
        for k in order:
            if left <= 0:
                break
            if cut[k] < book[k]:
                cut[k] += 1
                left -= 1
        for k in book:
            book[k] = max(0, book[k] - cut[k])

    def earn_rep(self, vid: str, source: str, pid: str | None = None, toast: bool = True) -> int:
        """Grant the standing a good deed is worth, up to that source's lifetime cap.
        Returns the points actually granted (0 once the cap is reached)."""
        pid = pid or self._pid()
        book = self.earned.setdefault(pid, {}).setdefault(vid, {})
        # The caps limit the standing you can HOLD above 0, so they must only count points
        # that still back a positive standing. Deeds done while the village still hates you
        # (standing < 0) pull you out of the hole but must not use up a cap -- and a save made
        # before this rule can carry a "used up" counter that no longer backs anything.
        self._sync_earned(vid, pid)
        caps = self._caps(vid)
        per = self.CAMP_REP_PER if vid == self.CAMP_ID else self.REP_PER
        if source not in caps:
            return 0
        room = caps[source] - book.get(source, 0)
        gain = min(per[source], room)
        if gain <= 0:
            return 0
        before = self.get_rep(vid, pid)
        after = self.add_rep(vid, gain, pid)
        book[source] = book.get(source, 0) + gain
        self._sync_earned(vid, pid)          # only the part above 0 stays counted
        if toast and trading.reputation_label(after) != trading.reputation_label(before):
            self._push_toast(f"{self._standing_word(vid)}: {trading.reputation_label(after)}", (150, 235, 170))
        return gain

    def village_name(self, vid: str) -> str:
        """Display name of a village by id (remembered names first, then the seed-derived layout)."""
        if vid == self.CAMP_ID:
            return "Your settlers"
        rec = self.visited.get(self._pid(), {}).get(vid)
        if rec and rec.get("name"):
            return rec["name"]
        try:
            cx, cy = (int(n) for n in vid.split(","))
            village = self.gp.world_state.get_village(cx, cy)
            if village is not None:
                return village.name
        except Exception:
            pass
        return "a village"

    def _record_visit(self, village) -> None:
        book = self.visited.setdefault(self._pid(), {})
        book[village.rep_vid] = {"name": village.name, "last": float(self.gp._playtime)}

    def _report_deed(self, vid: str, source: str, gain: int, before: int, why: dict, *, once: bool = False) -> None:
        """Tell the player what a deed was worth: '+5, you helped defend the village', or that the
        village has nothing more to thank them for (so they can tell when a source is used up)."""
        pid = self._pid()
        name = self.village_name(vid)
        if gain > 0:
            self._told_used.discard((pid, vid, source))      # open again: the next "used up" is news
            self._push_toast(f"{name}: +{gain}  {why['gain']}", (150, 235, 170), key=f"deed:{vid}:{source}")
            after = self.get_rep(vid, pid)
            if trading.reputation_label(after) != trading.reputation_label(before):
                self._push_toast(f"{self._standing_word(vid)}: {trading.reputation_label(after)}", (150, 235, 170))
            return
        if once:
            if (pid, vid, source) in self._told_used:
                return
            self._told_used.add((pid, vid, source))
        self._push_toast(f"{name}: {why['used']}", (200, 200, 215), key=f"deed:{vid}:{source}")

    def player_hostile(self, v) -> bool:
        """Does v's village hate the player enough to treat them as an enemy?"""
        return self.vid_rep(v) <= trading.REP_HOSTILE

    def player_threat(self) -> PlayerThreat:
        p = self.gp.player
        return PlayerThreat(p.rect, float(getattr(p, "speed", 110.0)))

    def _turned_hostile_toast(self, vid: str, before: int, after: int) -> None:
        """Tell the player the moment the village turns against them."""
        if before > trading.REP_HOSTILE >= after:
            if vid == self.CAMP_ID:
                self._push_toast("Your settlers have turned against you!  They will run from you "
                                 "and refuse to deal with you.", (235, 90, 80))
                return
            self._push_toast("The village has turned against you!  Guards attack on sight and "
                             "villagers will run from you.", (235, 90, 80))

    def _witnesses(self, v):
        ts = self.gp.tile_size
        vid = self.rep_id(v)
        for m in self._live_villagers():
            if m is v or m.dying or self.rep_id(m) != vid:
                continue
            yield m, pygame.Vector2(m.rect.center).distance_to(v.rect.center) / ts

    def _can_witness(self, m, spot, max_tiles: float) -> bool:
        """Could villager `m` have noticed something happening at pixel position `spot`?
        Within `max_tiles`, and either close enough to hear it through the walls or with a
        clear line of sight (walls / closed doors block it, exactly as for every other look)."""
        ts = self.gp.tile_size
        d = pygame.Vector2(m.rect.center).distance_to(spot) / ts
        if d > max_tiles:
            return False
        if d <= self.ALARM_HEAR_TILES:
            return True
        sb = getattr(m, "_sight_blocked", None)
        if sb is None:                       # has not updated yet: no wall data, give it the benefit
            return True
        return has_line_of_sight(int(m.rect.centerx) // ts, int(m.rect.centery) // ts,
                                 int(spot[0]) // ts, int(spot[1]) // ts, sb)

    def _raise_alarm(self, v, severity: int) -> None:
        """A villager was attacked: the guards who SAW or HEARD it turn on the player, the
        civilians who did panic. Everybody else carries on until they notice something themselves
        (they will still treat the player as an enemy on sight if the village's opinion of them
        has dropped far enough -- see player_hostile)."""
        spot = pygame.Vector2(v.rect.center)
        for m, dist in self._witnesses(v):
            if m.is_guard:
                if self._can_witness(m, spot, self.ALARM_SIGHT_GUARD_TILES):
                    m.provoke(alert_allies=False)
            elif dist <= self.ALARM_SIGHT_CIVILIAN_TILES and self._can_witness(
                    m, spot, self.ALARM_SIGHT_CIVILIAN_TILES):
                m.panic(4.0 + severity)

    def on_villager_hurt(self, v, amount: int, by_player: bool = True) -> None:
        if not by_player:
            # Hurt by a hostile mob, not the player: no reputation loss, no
            # alarm against the player. Civilians run for it; guards need no
            # nudge (they pick the monster out as a threat on their own).
            if not v.is_guard:
                v.panic(7.0)
            return
        vid = self.rep_id(v)
        before = self.get_rep(vid)
        if v.profession in ROYALS:
            penalty = self.ROYAL_HIT_REP_PENALTY        # striking the king / queen costs a lot
        else:
            penalty = self.GUARD_HIT_REP_PENALTY if v.is_guard else self.HIT_REP_PENALTY
        after = self.add_rep(vid, -penalty)
        if v.is_guard:
            v.provoke(alert_allies=False)      # a guard fights back; the others (below) panic
        else:
            v.panic(7.0)
        self._raise_alarm(v, 0)
        self._upset_toast(vid)
        self._turned_hostile_toast(vid, before, after)

    def on_villager_killed(self, v, by_player: bool = True) -> None:
        vid = self.rep_id(v)
        rec = v.record
        if rec is not None:
            rec.alive = False
            rec.died_day = self.day()
            rec.wpos = None
            rec.hp = 0
            rec.bed_w = rec.bed_stand_w = rec.job_w = rec.job_stand_w = None   # bed + workstation are free again
            rec.expect_bed_w = rec.expect_stand_w = None
        if getattr(v, "_poisoned", False):
            # Died of a suspicious stew: nobody hit anybody, so the player is NOT blamed --
            # no reputation loss, no alarm. Only hitting a villager yourself costs reputation.
            self._push_toast(f"{v.display_name} died after eating a suspicious stew!",
                             (200, 200, 215))
            return
        if not by_player:
            # Killed by a monster: the village mourns, but the player isn't blamed -- and only
            # hears about it if they were close enough to see it happen.
            if self.noticed(v):
                self._push_toast(f"{v.display_name} was killed by a monster!", (235, 120, 110))
            return
        before = self.get_rep(vid)
        if rec is not None and rec.profession in ROYALS:
            # Regicide: -100 straight away (and never better than "hostile", whatever the standing
            # was): the whole city -- guards first -- turns on the player.
            newrep = self.add_rep(vid, -self.ROYAL_KILL_REP_PENALTY)
            if newrep > trading.REP_HOSTILE:
                newrep = self.add_rep(vid, trading.REP_HOSTILE - newrep)
            self._raise_alarm(v, 6)
            self._push_toast(f"{v.display_name} has been murdered!  {self._standing_word(vid)}: "
                             f"{trading.reputation_label(newrep)}", (235, 90, 80))
            self._turned_hostile_toast(vid, before, newrep)
            return
        newrep = self.add_rep(vid, -30 if v.is_guard else -25)
        self._raise_alarm(v, 3)
        verb = "has been killed!"
        self._push_toast(f"{v.display_name} {verb}  {self._standing_word(vid)}: "
                         f"{trading.reputation_label(newrep)}", (235, 120, 110))
        self._turned_hostile_toast(vid, before, newrep)

    def _upset_toast(self, vid: str) -> None:
        if self._upset_cd > 0:
            return
        self._upset_cd = 6.0
        who = "Your settlers are upset!" if vid == self.CAMP_ID else "The villagers are upset!"
        self._push_toast(f"{who}  {self._standing_word(vid)}: "
                         + trading.reputation_label(self.get_rep(vid)), (235, 170, 110))

    def on_monster_killed(self, m) -> None:
        """A hostile monster died. Only kills INSIDE a village's grounds earn its thanks --
        slaying things on the road to it, or out in the wilds, does not make you a hero."""
        if getattr(m, "is_villager", False) or self.gp.current_depth != DEPTH_OVERWORLD:
            return
        # Only the PLAYER's own killing blow counts -- a guard (or anything else) that
        # finishes the monster off earns the player nothing.
        if getattr(m, "killed_by", None) is not PLAYER:
            return
        ts = self.gp.tile_size
        village = self.village_at_tile(int(m.rect.centerx // ts), int(m.rect.centery // ts))
        if village is None:
            return
        vid = village.rep_vid            # a city's nine districts share ONE standing
        self._record_visit(village)
        before = self.get_rep(vid)
        if before < 0:
            self.add_rep(vid, 1)           # defending the village always redeems you
            self._report_deed(vid, "kill", 1, before, {"gain": "defending the village earns back some trust",
                                                       "used": ""})
        else:
            gain = self.earn_rep(vid, "kill", toast=False)
            self._report_deed(vid, "kill", gain, before,
                              {"gain": "you helped defend the village",
                               "used": "the villagers have nothing more to thank you for defending"},
                              once=True)

    def on_player_slept(self, bed_tile) -> None:
        """The player slept through a night. A night spent in a village counts once per
        in-game day: the villagers get used to having you around."""
        village = self.village_at_tile(int(bed_tile[0]), int(bed_tile[1]))
        if village is None:
            return
        vid, pid, day = village.rep_vid, self._pid(), self.day()
        days = self.slept_day.setdefault(pid, {})
        self._record_visit(village)
        why = {"gain": "the villagers are glad you stayed the night",
               "used": "the villagers have nothing more to thank you for staying"}
        before = self.get_rep(vid, pid)
        if days.get(vid, -1) == day:
            if self.source_open(vid, "sleep", pid):
                self._push_toast(f"{village.name}: you've already earned their thanks for tonight",
                                 (200, 200, 215), key=f"deed:{vid}:sleep")
            else:
                self._report_deed(vid, "sleep", 0, before, why, once=True)
            return
        days[vid] = day
        gain = self.earn_rep(vid, "sleep", pid, toast=False)
        self._report_deed(vid, "sleep", gain, before, why, once=True)

    # ── trading ─────────────────────────────────────────────────────────

    def offers_for(self, v) -> list[tuple[int, trading.OfferDef]]:
        prof = trading.PROFESSIONS[v.profession]
        return [(i, prof.offers[i]) for i in trading.visible_offers(v.record.trade)]

    def current_get(self, v, idx: int):
        """What the player receives for offer `idx` right now (coins vary when selling)."""
        prof = trading.PROFESSIONS[v.profession]
        st = v.record.trade
        return trading.quote(prof.offers[idx], st.demand[idx], self.vid_rep(v), v.record.nomad)[2]

    def current_price(self, v, idx: int):
        prof = trading.PROFESSIONS[v.profession]
        st = v.record.trade
        return trading.price_for(prof.offers[idx], st.demand[idx], self.vid_rep(v), v.record.nomad)

    def _count(self, name: str) -> int:
        return self.gp.inv_system.count_item(name)

    def can_afford(self, v, idx: int) -> bool:
        give, give2 = self.current_price(v, idx)
        if self._count(give[0]) < give[1]:
            return False
        if give2 is not None and self._count(give2[0]) < give2[1]:
            return False
        return True

    def _fits(self, payments, get) -> bool:
        """Would `get` fit in the inventory once `payments` have been removed?"""
        inv = self.gp.inv_system
        slots = [None if s is None else [s[0], s[1]] for s in inv.slots]
        for name, count in payments:
            left = count
            for s in slots:
                if left <= 0:
                    break
                if s is not None and s[0] == name:
                    take = min(s[1], left)
                    s[1] -= take
                    left -= take
            slots = [None if (s is not None and s[1] <= 0) else s for s in slots]
        cap = inv.stack_cap(get[0])
        space = sum(cap - s[1] for s in slots if s is not None and s[0] == get[0] and s[1] < cap)
        space += cap * sum(1 for s in slots if s is None)
        return space >= get[1]

    def execute_trade(self, v, idx: int, times: int = 1) -> TradeResult:
        """Do up to `times` trades of offer `idx`. Atomic per trade."""
        gp = self.gp
        if v is None or v.dying or not v.trades:
            return TradeResult(False, "They can't trade right now.")
        if not self.has_job(v):
            return TradeResult(False, "Their workstation is gone - they can't trade.")
        if self.vid_rep(v) <= trading.REP_REFUSE:
            return TradeResult(False, "They refuse to trade with you.")
        prof = trading.PROFESSIONS[v.profession]
        st = v.record.trade
        if idx not in trading.visible_offers(st):
            return TradeResult(False, "That trade isn't available yet.")
        offer = prof.offers[idx]
        done = 0
        level_up = False
        trade_gain = 0
        trade_before = self.get_rep(self.rep_id(v))
        last_fail = ""
        for _ in range(max(1, times)):
            if st.uses[idx] >= offer.max_uses:
                last_fail = "Out of stock - they'll restock at their workstation."
                break
            give, give2, get = trading.quote(offer, st.demand[idx], self.vid_rep(v), v.record.nomad)
            pay = [give] + ([give2] if give2 else [])
            short = next(((n, c) for n, c in pay if self._count(n) < c), None)
            if short is not None:
                n, c = short
                last_fail = (f"Not enough {n.replace('_', ' ')}: need {c}, you have {self._count(n)}.")
                break
            if not self._fits(pay, get):
                last_fail = "Your inventory is full."
                break
            prize = get[0]
            if maps.is_template(prize):
                # An explorer map is made on the spot, with a real target; if there is nothing
                # worth mapping nearby the trade is refused BEFORE the player pays.
                prize = gp.issue_explorer_map(prize)
                if prize is None:
                    last_fail = "Hmm... I can't find anything worth mapping around here."
                    break
            for n, c in pay:
                gp.inv_system.remove_items_by_name(n, c)
            gp._add_item(prize, get[1])
            st.uses[idx] += 1
            done += 1
            old, new = trading.add_xp(st, offer.xp)
            if new > old:
                level_up = True
            trade_gain += self.earn_rep(self.rep_id(v), "trade", toast=False)
        if done > 0:
            self._report_deed(self.rep_id(v), "trade", trade_gain, trade_before,
                              {"gain": "honest trade", "used": "the villagers have nothing more to thank you "
                                                               "for trading"}, once=True)
        if done == 0:
            return TradeResult(False, last_fail or "Nothing happened.")
        gp.sound.play_pickup()
        if level_up:
            v.say(f"I've been promoted to {st.level_name}!", 3.2)
            self._push_toast(f"{v.display_name} is now a {st.level_name} {trading.PROFESSIONS[v.profession].title}!",
                             (150, 235, 170))
            gp.sound.play_fanfare()
        else:
            v.say(random.choice(("Pleasure doing business!", "Fair trade!", "Thank you!",
                                 "Come again!")), 1.8)
        return TradeResult(True, "Traded!" if done == 1 else f"Traded x{done}!", level_up, done)

    # ── feedback: toasts + banner ───────────────────────────────────────

    def _notify_ok(self, category: str) -> bool:
        """Settings > Notifications: may toasts of this category be shown?"""
        st = getattr(getattr(self, "gp", None), "settings", None)
        return True if st is None else st.notify_enabled(category)

    def _push_toast(self, text: str, color=(255, 240, 200), key: str | None = None,
                    category: str = "village") -> None:
        """Show a toast (unless the player switched that category off in Settings). A toast with a `key` replaces any earlier one with the same key, so a run of
        similar events (ten trades in a row) shows ONE refreshed toast instead of filling the screen."""
        if not self._notify_ok(category):
            return
        if key is not None:
            self.toasts = [t for t in self.toasts if len(t) < 4 or t[3] != key]
        self.toasts.append([text, 4.5, color, key])
        del self.toasts[:-3]

    def _tick_feedback(self, dt: float) -> None:
        self._upset_cd = max(0.0, self._upset_cd - dt)
        for t in self.toasts:
            t[1] -= dt
        self.toasts = [t for t in self.toasts if t[1] > 0]
        if self.banner is not None:
            self.banner[2] -= dt
            if self.banner[2] <= 0:
                self.banner = None

    def draw_feedback(self, screen: pygame.Surface) -> None:
        sw, sh = screen.get_size()
        ui = self.gp.ui
        if self.banner is not None:
            name, sub, t, sub_col = self.banner
            a = 1.0 if t > 1.0 else max(0.0, t)
            if t > 3.4:
                a = (4.0 - t) / 0.6
            big = ui.font_big.render(name, True, (255, 240, 196))
            small = self.font.render(sub, True, sub_col)
            w = max(big.get_width(), small.get_width()) + 48
            h = big.get_height() + small.get_height() + 22
            surf = pygame.Surface((w, h), pygame.SRCALPHA)
            pygame.draw.rect(surf, (18, 14, 26, 190), (0, 0, w, h), border_radius=10)
            pygame.draw.rect(surf, (150, 120, 190, 255), (0, 0, w, h), width=2, border_radius=10)
            surf.blit(big, ((w - big.get_width()) // 2, 8))
            surf.blit(small, ((w - small.get_width()) // 2, 12 + big.get_height()))
            surf.set_alpha(int(255 * a))
            screen.blit(surf, ((sw - w) // 2, int(sh * 0.12)))
        y = int(sh * 0.30)
        for text, t, color, *_ in self.toasts:
            img = self.font.render(text, True, color)
            a = min(1.0, t / 0.6)
            box = pygame.Surface((img.get_width() + 18, img.get_height() + 10), pygame.SRCALPHA)
            pygame.draw.rect(box, (18, 14, 26, 200), box.get_rect(), border_radius=6)
            box.blit(img, (9, 5))
            box.set_alpha(int(255 * a))
            screen.blit(box, ((sw - box.get_width()) // 2, y))
            y += box.get_height() + 4

    # ── the village-standing page ───────────────────────────────────────

    def standing_rows(self) -> list[dict]:
        """One row per village the player has been to (or has a standing with), for the
        village-standing page: current village first, then the most recently visited.
        Deliberately NO numbers and NO caps -- a label, a bar toward the next tier, and what
        could still raise it. What is used up is something the player finds out by playing."""
        pid = self._pid()
        book = self.visited.setdefault(pid, {})
        for vid in set(self.rep.get(pid, {})) | set(self.earned.get(pid, {})):
            book.setdefault(vid, {"name": "", "last": -1.0})      # old save: standing but no visit record
        here = self._inside_vid
        rows = []
        for vid, rec in book.items():
            if vid in self.dissolved:
                continue                 # an abandoned village has no standing to show
            if not rec.get("name"):
                rec["name"] = self.village_name(vid)
            rep = self.get_rep(vid, pid)
            label, nxt, frac = trading.tier_progress(rep)
            # A bad name (Distrusted or worse) is shown as a ROAD BACK, not as a bar filling
            # toward "next: Outlaw" (which reads like it is getting worse).
            recovering = rep <= trading.REP_FORGIVEN - 1
            mode = "back" if recovering else "up"
            if recovering:
                frac, nxt = trading.recovery_progress(rep), "Stranger"
                hints = []
            else:
                ph = CAMP_PAGE_HINTS if vid == self.CAMP_ID else PAGE_HINTS
                hints = [ph[k] for k in ph if self.source_open(vid, k, pid)]
            rows.append({"vid": vid, "name": rec["name"], "label": label, "next": nxt, "frac": frac,
                         "mode": mode, "notes": self._standing_notes(rep, recovering, hints, vid == self.CAMP_ID),
                         "hints": hints, "here": vid == here, "rep_sign": (rep > 0) - (rep < 0),
                         "refuses": rep <= trading.REP_REFUSE, "hostile": rep <= trading.REP_HOSTILE,
                         "last": rec.get("last", -1.0)})
        rows.sort(key=lambda r: (not r["here"], -r["last"], r["name"]))
        return rows

    @staticmethod
    def _days_text(n: int) -> str:
        return "less than a day" if n <= 1 else f"about {n} days"

    def _standing_notes(self, rep: int, recovering: bool, hints: list[str],
                        camp: bool = False) -> list[tuple[str, str]]:
        """The lines under a village's bar on the standing page: (text, tone) with tone one of
        good / bad / tip / note. A bad name says what it costs you AND how long until it mends
        (time heals REP_RECOVERY_PER_DAY a day); a good name says what it earns you."""
        notes: list[tuple[str, str]] = []
        step = max(1, self.REP_RECOVERY_PER_DAY)

        def days(target: int) -> str:
            return self._days_text(-(-(target - rep) // step))         # ceil division

        buy, sell = trading.price_effects(rep, camp)
        if recovering:
            if rep <= trading.REP_HOSTILE and not camp:
                notes.append((f"Guards attack on sight - they stand down in {days(trading.REP_HOSTILE + 1)}.", "bad"))
            if rep <= trading.REP_REFUSE:
                notes.append((f"No trading - they deal with you again in {days(trading.REP_REFUSE + 1)}.", "bad"))
            notes.append((f"Fully forgiven in {days(trading.REP_FORGIVEN)}.", "tip"))
            notes.append(("Time and fair trading earn back their trust." if camp else
                          "Sleeping passes time; defending the village earns back trust.", "tip"))
            # Prices only matter while they will still trade with you: once they refuse
            # (REP_REFUSE and below) a price line would be meaningless, so it is left out.
            if (buy or sell) and rep > trading.REP_REFUSE:
                notes.append((f"Buying costs {abs(buy)}% more, selling pays {abs(sell)}% less.", "bad"))
            return notes
        if hints:
            notes.append(("Could still help:  " + "  .  ".join(hints), "good"))
        else:
            notes.append(("Your settlers have nothing more to give" if camp else
                          "The villagers have nothing more to give", "note"))
        if buy < 0 or sell > 0:
            notes.append((f"Buying costs {abs(buy)}% less, selling pays {sell}% more.", "good"))
        elif buy > 0 or sell < 0:
            notes.append((f"Buying costs {buy}% more, selling pays {abs(sell)}% less.", "bad"))
        else:
            notes.append(("Prices are normal here." if not camp else "Prices are at the base rate.", "note"))
        return notes

    # ── persistence ─────────────────────────────────────────────────────

    def serialize(self) -> dict:
        self.snapshot_live()
        return {
            "records": {k: r.to_dict() for k, r in self.records.items()},
            "rep": {p: dict(b) for p, b in self.rep.items()},
            "earned": {p: {v: dict(src) for v, src in b.items()} for p, b in self.earned.items()},
            "slept_day": {p: dict(b) for p, b in self.slept_day.items()},
            "visited": {p: {v: dict(r) for v, r in b.items()} for p, b in self.visited.items()},
            "sign_done": sorted(self.sign_done),
            "dissolved": sorted(self.dissolved),
            "name_history": {v: sorted(n) for v, n in self.name_history.items()},
            "nomad_seq": self.nomad_seq,
            "managed_signs": [list(k) for k in sorted(self.managed_signs)],
            "rep_day": self._rep_day,
        }

    def deserialize(self, data: dict | None) -> None:
        self.reset_world()
        if not data:
            return
        for k, d in data.get("records", {}).items():
            try:
                self.records[k] = VillagerRecord.from_dict(k, d)
            except Exception:
                continue
        raw = data.get("rep", {})
        if raw and not isinstance(next(iter(raw.values())), dict):
            # Old save: one flat {village: standing} book. Keep it for the local player, but
            # clamp to what could have been earned fairly so nobody keeps a free "Hero".
            raw = {self.LOCAL_PID: {k: min(int(v), 24) for k, v in raw.items()}}
        self.rep = {p: {k: int(v) for k, v in b.items()} for p, b in raw.items()}
        self.earned = {p: {v: {k: int(n) for k, n in src.items()} for v, src in b.items()}
                       for p, b in data.get("earned", {}).items()}
        self.slept_day = {p: {k: int(v) for k, v in b.items()}
                          for p, b in data.get("slept_day", {}).items()}
        try:
            self.visited = {p: {v: {"name": str(r.get("name", "")), "last": float(r.get("last", -1.0))}
                                for v, r in b.items()} for p, b in data.get("visited", {}).items()}
        except Exception:
            self.visited = {}          # a malformed block never blocks loading; rows rebuild from standing
        # Saves made before the counters tracked LOSSES can hold more "earned" than standing.
        for pid, book in self.earned.items():
            for vid in list(book):
                self._sync_earned(vid, pid)
        self.sign_done = set(data.get("sign_done", []))
        self.dissolved = {str(v) for v in data.get("dissolved", [])}
        self.nomad_seq = int(data.get("nomad_seq", 0) or 0)
        try:
            self.name_history = {v: set(map(str, n)) for v, n in data.get("name_history", {}).items()}
        except Exception:
            self.name_history = {}
        try:
            self.managed_signs = {tuple(int(x) for x in k) for k in data.get("managed_signs", [])}
        except Exception:
            self.managed_signs = set()
        self._rep_day = int(data.get("rep_day", -1))