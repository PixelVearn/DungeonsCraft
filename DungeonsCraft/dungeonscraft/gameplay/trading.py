"""
trading.py
----------
The economy of the elf villages -- pure data and rules, no pygame, no game
state, so it can be unit-tested and tuned in one place.

Modelled on Minecraft's villager trading, adapted to this game's items:

* The CURRENCY is the "coin" item (already found in chests and dropped by
  monsters). Villagers BUY your surplus resources for coins and SELL gear.
* Every villager has a profession with a trade table. Offers are gated by the
  villager's LEVEL (Novice -> Master). Trading earns the villager XP; enough XP
  levels them up and unlocks the next tier of offers.
* Each offer has a limited number of uses. Used-up offers are unavailable until
  the villager RESTOCKS at its job-site block (twice a day, during work hours).
* DEMAND: an offer that sold out before a restock gets a little more
  expensive; one nobody touched gets cheaper again.
* REPUTATION: the village's opinion of the player scales every price (a hero
  pays up to ~25% less) and, if it falls far enough, villagers refuse to trade
  at all.

None of the numbers are sacred -- tune them in PROFESSIONS / the constants.
"""
from __future__ import annotations

import zlib
from dataclasses import dataclass, field

CURRENCY = "coin"

LEVEL_NAMES = ["Novice", "Apprentice", "Journeyman", "Expert", "Master"]
# Total XP needed to REACH level 1..5 (level 1 = everyone starts there).
XP_TO_REACH = [0, 40, 110, 210, 340]
MAX_LEVEL = len(LEVEL_NAMES)
MAX_DEMAND = 6          # price pressure steps (each +12%)
DEMAND_STEP = 0.12
REP_PRICE_SWING = 0.30  # reputation +100 -> -30% prices
# ── Nomads: villagers who live at the player's base, outside every village ──
# They are not part of a market: no village demand, no competing merchants, no guards. So they
# start out a little worse (frontier prices) but are LOYAL: the more they trust you the better
# the deal gets, beating a village's best.  rep 0: buy +10% / sell -10%;  rep +100: buy -40% /
# sell +26%.  Their trust is their OWN standing (VillageManager.CAMP_ID), never that of the
# village they came from.
NOMAD_BUY_MARKUP = 1.10     # what you pay at standing 0
NOMAD_SELL_PAYOUT = 0.90    # what they pay you at standing 0
NOMAD_REP_SWING = 0.45      # reputation +100 -> -45% on the marked-up price
NOMAD_SELL_BONUS = 0.40     # reputation +100 -> +40% payout
REP_SURCHARGE = 0.50    # worst TRADABLE standing (just above the refuse line) -> +50% prices
# SELLING (offers where the villager pays you COINS): reputation changes the payout instead.
SELL_BONUS = 0.30       # reputation +100 -> +30% payout (mirrors the 30% buying discount)
SELL_PENALTY = 0.50     # worst TRADABLE standing (just above the refuse line) -> -50% payout
# Every coin amount in the trade tables below is multiplied by this. Prices used to be 1-12
# coins, so a 25% discount rounded away to nothing ("6 coins" * 0.85 = 5.1 -> 5, "1 coin" never
# changes). Bigger numbers let reputation and demand actually show up in what you pay.
# Buying AND selling are both scaled, so what an item is worth in other items is unchanged
# (a sword still costs the same number of apples); only the 1-coin monster/chest drops are
# worth relatively less. Set to 1 to restore the old economy.
COIN_SCALE = 4

# Reputation thresholds (see VillageManager for how it moves).
REP_MIN, REP_MAX = -100, 100
REP_REFUSE = -30        # at/below: villagers will not trade
REP_PENALTY_FROM = -14  # prices only get worse below this ("Stranger" pays full price)
REP_HOSTILE = -50       # at/below: the guards attack on sight


@dataclass(frozen=True)
class OfferDef:
    give: tuple[str, int]                  # what the PLAYER pays
    get: tuple[str, int]                   # what the player receives
    max_uses: int
    xp: int
    level: int
    give2: tuple[str, int] | None = None   # optional second payment


def _scaled(stack):
    if stack is not None and stack[0] == CURRENCY:
        return (stack[0], stack[1] * COIN_SCALE)
    return stack


def _o(give, get, uses, xp, level, give2=None) -> OfferDef:
    give, get, give2 = _scaled(give), _scaled(get), _scaled(give2)
    return OfferDef(give=give, get=get, max_uses=uses, xp=xp, level=level, give2=give2)


C = CURRENCY


@dataclass(frozen=True)
class Profession:
    key: str
    title: str
    jobsite: str | None          # object symbol the villager works at (None = no job block)
    badge: str | None            # item shown above the head
    offers: tuple[OfferDef, ...]


PROFESSIONS: dict[str, Profession] = {
    # Each trader has ONE job in the economy, so they are worth visiting for different things:
    #   farmer      food, plants and farm goods (buys mushrooms, apples, wool, mutton, beef, chicken, leather)
    #   smith       smelted metal in, weapons and armour out (buys INGOTS, never raw ore)
    #   alchemist   the cauldron's trade: buys flowers, glass, bones + slime balls; sells bottles, potions, campfire, cauldron
    #   builder     blocks and furniture; convenience crafts are sold CHEAP (near their material value)
    #   prospector  the miner: buys RAW ore, rock and obsidian, sells pickaxes, shovel, torches (from level 1: you
    #               need light before anything else) and rails
    #   librarian   paper and books: buys sugar cane, paper, leather and plain books, sells paper, books,
    #               bookshelves and lecterns (his own job block). Writing pages costs paper, so he is the
    #               one to visit when a book runs out of pages. He also sells MAPS: a Treasure Map (a chest
    #               buried a few chunks away) and, dearer, a Stronghold Map (a small chance it is one with
    #               a Netherfall portal).
    # Rules of thumb used for the prices: a smelted ingot is worth more than its raw ore; a tool is
    # worth a little more than its materials; a bulk offer is cheaper per item than a single one;
    # nothing is sold that has no use in the game (hoes) or that is strictly worse than another
    # offer (the old gold gear), and nothing purely cosmetic (the old lever).
    # Creature loot is priced so a KILL pays about what the old coin drop did (a bit more, since
    # undead and slimes no longer drop coins): an undead gives 1-2 bones, a slime 1-2 slime balls,
    # a cow 1-3 beef + 0-2 leather. Anything the player can make from a drop (bone meal) is only
    # SOLD, never bought, so no item can be turned into coins in a loop.
    "farmer": Profession("farmer", "Farmer", "Co", "apple", (
        _o(("apple", 6), (C, 1), 12, 2, 1),
        _o(("wool", 4), (C, 1), 12, 2, 1),
        _o(("wheat", 5), (C, 1), 12, 2, 1),
        _o((C, 1), ("cooked_mutton", 2), 10, 1, 1),
        _o(("raw_mutton", 3), (C, 1), 12, 3, 2),
        _o((C, 1), ("sapling", 4), 10, 2, 2),
        _o(("mushroom_brown", 4), (C, 1), 10, 3, 2),
        _o((C, 1), ("bread", 3), 12, 2, 2),             # his wheat, baked
        _o(("raw_beef", 4), (C, 1), 12, 3, 2),          # like the mutton (a cow gives more meat)
        _o(("leather", 3), (C, 1), 10, 3, 2),
        _o((C, 1), ("cooked_beef", 2), 10, 2, 2),
        _o(("raw_chicken", 4), (C, 1), 12, 3, 2),         # a chicken gives 1 meat (+ feathers): same price as beef
        _o((C, 1), ("cooked_chicken", 2), 10, 2, 2),
        _o((C, 1), ("bone_meal", 6), 10, 2, 2),         # a convenience: crafting it from bones is cheaper
        _o((C, 1), ("apple", 3), 12, 2, 3),
        _o((C, 2), ("composter", 1), 2, 6, 3),          # his own job block
        _o((C, 3), ("cooked_mutton", 8), 4, 8, 4),
        _o((C, 3), ("sapling", 16), 4, 10, 5),
    )),
    "smith": Profession("smith", "Smith", "An", "anvil", (
        _o(("iron_ingot", 3), (C, 4), 10, 4, 1),
        _o((C, 2), ("stone_sword", 1), 4, 3, 1),
        _o((C, 6), ("iron_boots", 1), 3, 6, 2),
        _o((C, 7), ("iron_helmet", 1), 3, 6, 2),
        _o(("gold_ingot", 3), (C, 5), 8, 5, 3),
        _o((C, 9), ("iron_leggings", 1), 2, 8, 3),
        _o((C, 5), ("iron_axe", 1), 3, 8, 3),
        _o((C, 3), ("gold_sword", 1), 3, 6, 3, give2=("gold_ingot", 1)),
        _o((C, 12), ("iron_chestplate", 1), 2, 10, 4),
        _o((C, 5), ("iron_sword", 1), 3, 8, 4),
        # Gold gear: cheaper than iron (it is weaker and wears out sooner) and paid partly in
        # gold ingots, so it is a real budget choice rather than a worse, dearer copy.
        _o((C, 3), ("gold_helmet", 1), 2, 8, 4, give2=("gold_ingot", 2)),
        _o((C, 2), ("gold_boots", 1), 2, 8, 4, give2=("gold_ingot", 1)),
        _o((C, 4), ("gold_leggings", 1), 2, 10, 5, give2=("gold_ingot", 2)),
        _o((C, 6), ("gold_chestplate", 1), 1, 12, 5, give2=("gold_ingot", 2)),
        _o((C, 7), ("anvil", 1), 2, 12, 5),             # his own job block
    )),
    "alchemist": Profession("alchemist", "Alchemist", "Ck", "potion", (
        _o(("flower_dandelion", 4), (C, 1), 12, 2, 1),   # the cauldron's ingredients
        _o((C, 2), ("empty_bottle", 3), 6, 3, 1),
        _o((C, 2), ("potion", 2), 6, 3, 1),
        _o(("bone", 5), (C, 1), 12, 3, 1),               # an undead's drop: 1-2 per kill
        _o(("slime_ball", 5), (C, 1), 12, 3, 1),         # a slime's drop: 1-2 per kill
        _o(("flower_marigold", 3), (C, 1), 10, 3, 2),
        _o(("flower_cornflower", 3), (C, 1), 10, 3, 2),
        _o((C, 3), ("campfire", 1), 4, 3, 2),
        _o((C, 2), ("potion_night", 1), 6, 3, 2),
        _o(("flower_poppy", 3), (C, 1), 10, 4, 3),
        _o(("glass", 2), (C, 1), 10, 4, 3),
        _o((C, 4), ("potion", 6), 6, 5, 3),              # bulk is cheaper per potion than x2
        _o((C, 3), ("potion_speed", 1), 4, 4, 3),
        _o((C, 3), ("potion_regen", 1), 4, 4, 3),
        _o((C, 9), ("cauldron", 1), 2, 10, 4),           # his own job block
        _o((C, 5), ("potion_strength", 1), 3, 6, 4),
        _o((C, 5), ("potion_fire", 1), 3, 6, 4),          # 3 min immune to lava: you can brew it yourself from obsidian
        _o((C, 7), ("potion", 12), 4, 10, 5),
        _o((C, 6), ("potion_invis", 1), 2, 8, 5),
    )),
    "builder": Profession("builder", "Builder", "Tc", "crafting_table", (
        _o(("wood", 8), (C, 1), 16, 2, 1),
        _o(("wood_plank", 24), (C, 1), 12, 2, 1),        # 1 wood = 4 planks: no longer worth 3x as much
        _o((C, 1), ("fence", 6), 8, 2, 1),
        _o((C, 1), ("smooth_stone_fence", 6), 8, 2, 2),   # smooth stone: one tier lighter
        _o((C, 3), ("stone_fence", 6), 8, 4, 3),          # built from stone walls: the strongest fence
        _o((C, 1), ("door", 1), 6, 2, 1),
        _o((C, 1), ("crafting_table", 1), 4, 3, 1),
        _o(("stone", 4), (C, 1), 12, 3, 2),
        _o((C, 2), ("bed", 1), 4, 4, 2),
        _o((C, 1), ("chest", 1), 6, 5, 3),
        _o((C, 1), ("wood_floor", 8), 10, 3, 3),
        _o((C, 1), ("stone_floor", 8), 10, 3, 3),
        _o((C, 2), ("furnace", 1), 4, 6, 3),
        _o((C, 1), ("sign", 3), 8, 3, 4),
        _o((C, 1), ("lectern", 1), 6, 4, 4),
        _o((C, 16), ("dungeon_door", 2), 2, 12, 5),
    )),
    "prospector": Profession("prospector", "Prospector", "Fu", "iron_pickaxe", (
        _o(("raw_iron", 1), (C, 1), 12, 3, 1),           # RAW ore + rock: the smith takes ingots
        _o(("rock", 4), (C, 1), 16, 2, 1),
        _o((C, 1), ("torch", 4), 12, 2, 1),               # torches are made from coal: the miner's item
        _o((C, 2), ("stone_pickaxe", 1), 4, 3, 1),
        _o(("coal", 3), (C, 1), 16, 2, 2),
        _o(("raw_gold", 3), (C, 4), 8, 5, 2),            # < a smelted gold ingot (6.7 each)
        _o((C, 2), ("torch", 8), 8, 2, 2),
        _o((C, 4), ("rail", 8), 8, 3, 2),
        _o((C, 6), ("iron_pickaxe", 1), 3, 7, 3),
        _o((C, 2), ("coal", 3), 12, 2, 3),
        _o((C, 3), ("iron_shovel", 1), 3, 6, 4),         # digs up floors (sand, grass...)
        _o(("obsidian", 2), (C, 3), 4, 6, 4),            # hard to make (water on lava, iron pickaxe)
        _o((C, 7), ("rail", 16), 4, 8, 5),
    )),
    "librarian": Profession("librarian", "Librarian", "Le", "book", (
        _o(("sugar_cane", 6), (C, 1), 12, 2, 1),         # the raw material of paper
        _o((C, 1), ("paper", 6), 10, 2, 1),              # pages for your books
        _o(("paper", 8), (C, 1), 12, 3, 2),              # buys back below what he sells it for: no loop
        _o(("leather", 3), (C, 1), 10, 3, 2),            # book covers
        _o((C, 2), ("book", 1), 6, 4, 2),                # 3 paper + 1 leather, bound for you
        _o((C, 1), ("lectern", 1), 4, 6, 3),             # his own job block
        _o((C, 3), ("bookshelf", 1), 4, 5, 3),
        _o(("book", 2), (C, 3), 8, 5, 3),                # 1.5 coins a book < the 2 he sells one for
        _o((C, 5), ("bookshelf", 2), 3, 8, 4),
        _o((C, 9), ("paper", 64), 4, 12, 5),             # 0.14 a sheet: cheaper in bulk, dearer than he buys
        # Explorer maps (gameplay/maps.py).  The item listed here is a TEMPLATE: when the trade goes
        # through, VillageManager.execute_trade swaps it for a unique map with a real target.
        _o((C, 7), ("treasure_map", 1), 2, 6, 3, give2=("paper", 3)),         # a chest buried under dirt: dig!
        _o((C, 18), ("stronghold_map", 1), 1, 12, 4, give2=("book", 2)),      # a stronghold (rarely one with a portal)
    )),
    # No trades: a guard keeps the peace, a commoner just lives here.
    "guard": Profession("guard", "Guard", None, "iron_sword", ()),
    "commoner": Profession("commoner", "Villager", None, None, ()),
    # Human-only roles (no trades): the royal couple, the nobles, and the elders.
    "king": Profession("king", "King", None, None, ()),
    "queen": Profession("queen", "Queen", None, None, ()),
    "noble": Profession("noble", "Noble", None, None, ()),
    "elder": Profession("elder", "Elder", None, None, ()),
    # A young elf: no job and no trades until it grows up and takes over its home's role
    # (see VillageManager._grow_up). Small sprite, plays about the plaza.
    "child": Profession("child", "Child", None, None, ()),
}

TRADER_PROFESSIONS = tuple(k for k, p in PROFESSIONS.items() if p.offers)


# ── Per-villager mutable state ──────────────────────────────────────────

def offers_signature(profession: str) -> int:
    """Fingerprint of a profession's offer table (changes whenever the table is edited)."""
    return zlib.crc32(repr(PROFESSIONS[profession].offers).encode())


@dataclass
class TradeState:
    profession: str
    xp: int = 0
    uses: list[int] = field(default_factory=list)
    demand: list[int] = field(default_factory=list)
    restock_slot: int = -1

    def __post_init__(self):
        n = len(PROFESSIONS[self.profession].offers)
        if len(self.uses) != n:
            self.uses = [0] * n
        if len(self.demand) != n:
            self.demand = [0] * n

    @property
    def level(self) -> int:
        lvl = 1
        for i, need in enumerate(XP_TO_REACH, start=1):
            if self.xp >= need:
                lvl = i
        return lvl

    @property
    def level_name(self) -> str:
        return LEVEL_NAMES[self.level - 1]

    def xp_progress(self) -> tuple[int, int, float]:
        """(xp into this level, xp the level needs, 0..1 fraction)."""
        lvl = self.level
        if lvl >= MAX_LEVEL:
            return (0, 0, 1.0)
        lo, hi = XP_TO_REACH[lvl - 1], XP_TO_REACH[lvl]
        return (self.xp - lo, hi - lo, (self.xp - lo) / max(1, hi - lo))

    def to_dict(self) -> dict:
        return {"profession": self.profession, "xp": self.xp, "uses": list(self.uses),
                "demand": list(self.demand), "restock_slot": self.restock_slot,
                "sig": offers_signature(self.profession)}

    @classmethod
    def from_dict(cls, d: dict, profession: str) -> "TradeState":
        # `uses` / `demand` are stored PER OFFER INDEX. If the trade table was edited since the
        # save (offers added, removed or reordered) those lists would line up with the wrong
        # offers, so they are dropped (stock simply starts full) -- XP is kept.
        same = d.get("sig") == offers_signature(profession)
        return cls(profession=profession, xp=int(d.get("xp", 0)),
                   uses=list(d.get("uses", [])) if same else [],
                   demand=list(d.get("demand", [])) if same else [],
                   restock_slot=int(d.get("restock_slot", -1)))


def visible_offers(state: TradeState) -> list[int]:
    """Indices (into the profession's offer table) the villager currently offers."""
    prof = PROFESSIONS[state.profession]
    return [i for i, o in enumerate(prof.offers) if o.level <= state.level]


def _bad_name_fraction(rep: int) -> float:
    """0..1 how far a bad name has pushed prices: 0 at REP_PENALTY_FROM (a plain Stranger),
    1.0 at the last standing they will still trade at (REP_REFUSE + 1). Below that nobody
    trades with you at all, so the penalty never needs to go further."""
    last_tradable = REP_REFUSE + 1
    return max(0.0, min(1.0, (REP_PENALTY_FROM - rep) / float(REP_PENALTY_FROM - last_tradable)))


def reputation_multiplier(rep: int, nomad: bool = False) -> float:
    rep = max(REP_MIN, min(REP_MAX, rep))
    if nomad:
        if rep >= 0:
            return NOMAD_BUY_MARKUP * (1.0 - NOMAD_REP_SWING * (rep / 100.0))
        return NOMAD_BUY_MARKUP * (1.0 + REP_SURCHARGE * _bad_name_fraction(rep))
    if rep >= 0:
        return 1.0 - REP_PRICE_SWING * (rep / 100.0)
    return 1.0 + REP_SURCHARGE * _bad_name_fraction(rep)      # Minecraft-style: really hurts


def reward_multiplier(rep: int, nomad: bool = False) -> float:
    """How much more (or less) a villager pays you when you SELL, from reputation alone."""
    rep = max(REP_MIN, min(REP_MAX, rep))
    if nomad:
        if rep >= 0:
            return NOMAD_SELL_PAYOUT * (1.0 + NOMAD_SELL_BONUS * (rep / 100.0))
        return NOMAD_SELL_PAYOUT * (1.0 - SELL_PENALTY * _bad_name_fraction(rep))
    if rep >= 0:
        return 1.0 + SELL_BONUS * (rep / 100.0)
    return 1.0 - SELL_PENALTY * _bad_name_fraction(rep)


def is_sell_offer(offer: OfferDef) -> bool:
    """True when the player hands over goods and the villager pays COINS."""
    return offer.get[0] == CURRENCY


def quote(offer: OfferDef, demand: int, rep: int, nomad: bool = False):
    """The deal on the table right now: (give, give2|None, get).

    BUYING (villager gives goods): the coin price scales with demand and reputation
    (higher standing = cheaper, like Minecraft). Only the FIRST payment scales.
    SELLING (villager gives coins): the coin payout scales instead -- reputation raises it,
    demand (a glutted market) lowers it. The payout is changed first; when the numbers are so
    small that it would round away to nothing, the number of items asked changes instead, so
    a better (or worse) standing always shows up SOMEWHERE in the trade."""
    d = max(0, min(MAX_DEMAND, demand))
    demand_mult = 1.0 + DEMAND_STEP * d
    if not is_sell_offer(offer):
        name, base = offer.give
        count = max(1, int(round(base * demand_mult * reputation_multiplier(rep, nomad))))
        return (name, count), offer.give2, offer.get
    item, n = offer.give
    coin, c = offer.get
    f = reward_multiplier(rep, nomad) / demand_mult          # coins per item vs. the base rate
    coins = int(round(c * f))
    if coins != c and coins >= 1:
        return (item, n), offer.give2, (coin, coins)       # the payout itself changes
    # Too few coins for the change to show: change how many items they ask for instead.
    return (item, max(1, int(round(n / f)))), offer.give2, (coin, c)


def price_for(offer: OfferDef, demand: int, rep: int, nomad: bool = False):
    """(give, give2|None) -- kept for callers that only need what the player pays."""
    give, give2, _ = quote(offer, demand, rep, nomad)
    return give, give2


def trend(offer: OfferDef, give, get) -> int:
    """+1 if this deal is better for the player than the base deal, -1 if worse, else 0."""
    if is_sell_offer(offer):
        now, was = get[1] / give[1], offer.get[1] / offer.give[1]
    else:
        now, was = -give[1], -offer.give[1]
    return (now > was) - (now < was)


def stock_left(offer: OfferDef, uses: int) -> int:
    return max(0, offer.max_uses - uses)


def restock(state: TradeState) -> None:
    """Refill every offer. Sold-out offers get pricier, untouched ones cheaper."""
    for i in range(len(state.uses)):
        offer = PROFESSIONS[state.profession].offers[i]
        if state.uses[i] >= offer.max_uses:
            state.demand[i] = min(MAX_DEMAND, state.demand[i] + 2)
        elif state.uses[i] == 0:
            state.demand[i] = max(0, state.demand[i] - 1)
        state.uses[i] = 0


def add_xp(state: TradeState, amount: int) -> tuple[int, int]:
    """Grant XP; returns (old_level, new_level)."""
    old = state.level
    state.xp += max(0, amount)
    return old, state.level


# Lower bound of each standing tier, lowest first. MUST stay in step with reputation_label()
# below (the tier a number falls in is whatever label it returns); tier_progress() relies on it.
REP_TIERS = [(-100, "Enemy of the Village"), (REP_HOSTILE + 1, "Outlaw"), (REP_REFUSE + 1, "Distrusted"),
             (-14, "Stranger"), (5, "Welcome"), (25, "Friend"), (60, "Hero of the Village")]


def tier_progress(rep: int) -> tuple[str, str | None, float]:
    """(current label, next tier's label or None at the top, 0..1 progress through the current tier).
    Used by the village-standing page: the bar fills toward the NEXT tier, not toward the cap."""
    rep = max(REP_MIN, min(REP_MAX, rep))
    i = 0
    for k, (lo, _name) in enumerate(REP_TIERS):
        if rep >= lo:
            i = k
    lo, name = REP_TIERS[i]
    if i + 1 >= len(REP_TIERS):
        # The top tier STARTS at 60 but the standing goes on to REP_MAX: keep filling toward
        # "Maximum standing" so +60 does not look like the end of the road.
        if rep >= REP_MAX:
            return name, None, 1.0
        return name, "Maximum standing", max(0.0, min(1.0, (rep - lo) / float(REP_MAX - lo)))
    nxt_lo, nxt_name = REP_TIERS[i + 1]
    return name, nxt_name, max(0.0, min(1.0, (rep - lo) / float(nxt_lo - lo)))


# Standing at which a bad name is "forgiven": the lowest value that reads as plain "Stranger".
REP_FORGIVEN = -14


def recovery_progress(rep: int) -> float:
    """0..1 on the road from the worst standing back to being forgiven (REP_FORGIVEN)."""
    rep = max(REP_MIN, min(REP_MAX, rep))
    return max(0.0, min(1.0, (rep - REP_MIN) / float(REP_FORGIVEN - REP_MIN)))


def price_effects(rep: int, nomad: bool = False) -> tuple[int, int]:
    """(buy_pct, sell_pct): how much reputation moves what you PAY and what you are PAID, in
    whole percent. Positive buy_pct = dearer; positive sell_pct = you earn more."""
    return (round((reputation_multiplier(rep, nomad) - 1.0) * 100),
            round((reward_multiplier(rep, nomad) - 1.0) * 100))


def reputation_label(rep: int) -> str:
    if rep >= 60:
        return "Hero of the Village"
    if rep >= 25:
        return "Friend"
    if rep >= 5:
        return "Welcome"
    if rep > -15:
        return "Stranger"
    if rep > REP_REFUSE:
        return "Distrusted"
    if rep > REP_HOSTILE:
        return "Outlaw"
    return "Enemy of the Village"