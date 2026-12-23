"""
village_generator.py
--------------------
Elf villages: WHERE they are, WHAT they look like, and WHO lives in them.

Everything here is a pure function of the world seed (SeededRNG branches), so
a village is rebuilt identically every time its chunk is generated -- exactly
like trees, lakes and dungeon stairs. Player edits to the village (broken
walls, opened doors, ...) persist the same way every other edit does: through
the chunk object/tile caches. Nothing in this file touches pygame or the
running game.

Layout (chunk-local coordinates, interior tiles 1..38 x 1..28)
--------------------------------------------------------------
                    x=19 (north-south road)
      NW1 | NW2   |  |   | NE1 | NE2        rows  3..10  houses (door faces S)
   -------------- yard (rows 11..13) --------------
   ==========[  plaza 5x5, campfire  ]==========   row 14  main road (E-W)
   -------------- yard (rows 15..17) --------------
      SW1 | SW2   |  |   | SE1 | SE2        rows 18..26  houses (door faces N)

Eight building slots surround a central plaza (campfire + four torches) and a
village sign. A village always has a forge (smith), a wheat farm (farmer), a
barracks (guard posts) and at least one home; the remaining slots are drawn from
workshop / alchemist hut / mine house / more homes, and most villages turn one spare home into a
LIBRARY (the librarian's house: bookshelves and the lectern he works at). Every resident owns a bed
and (specialists) a job-site block, which the game uses for their daily
schedule and for restocking their trades.

Villages only ever generate in plain grass chunks, never in chunk (0, 0) (the
spawn chunk), are at least VILLAGE_SPACING chunks apart, and one is
GUARANTEED within a few chunks of spawn so a new player can find trading early.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from dungeonscraft.worldgen.seed_generator import SeededRNG
from dungeonscraft.world import furniture as fu

# ── Geometry ────────────────────────────────────────────────────────────
IX0, IX1 = 1, 38           # walkable interior of a 40x30 chunk
IY0, IY1 = 1, 28
VX0, VX1 = 3, 36           # the part of the chunk a village may rewrite
VY0, VY1 = 3, 26
PLAZA = (19, 14)           # plaza centre (campfire)
ROAD_Y = 14                # main east-west road row
ROAD_X = 19                # main north-south road column

# Measured over 6 seeds: the old 0.20 / 2 gave one village per ~15 grass chunks (they felt like
# one every 4-5 chunks); 0.06 / 4 gives one per ~40 (about 2.7x fewer, never closer than 5 chunks).
VILLAGE_CHANCE = 0.06      # chance a grass chunk is a village candidate (was 0.20)
VILLAGE_SPACING = 4        # no two villages within this many chunks (Chebyshev) (was 2)

# slot name -> (x0, y0, x1, y1) inclusive region, and which road it faces
_SLOTS = {
    "NW1": (3, 3, 10, 10, "N"),
    "NW2": (11, 4, 17, 10, "N"),
    "NE1": (22, 4, 28, 10, "N"),
    "NE2": (29, 3, 36, 10, "N"),
    "SW1": (3, 18, 10, 26, "S"),
    "SW2": (11, 18, 17, 25, "S"),
    "SE1": (22, 18, 28, 25, "S"),
    "SE2": (29, 18, 36, 26, "S"),
}

# building kind -> (width, height)
# Rooms were 4x3 inside (6x5 outside): so cramped that a table and a chair walled off half of
# them.  7 tall is the most a slot allows (NW2 / NE1 are exactly 7 rows), 7 wide the most the
# narrow slots allow, so every house is now at least 5x5 inside.
_SIZES = {
    "home": (7, 7), "home_l": (8, 7), "forge": (7, 7), "workshop": (7, 7),
    "alchemist": (7, 7), "minehouse": (7, 7), "barracks": (8, 7), "farm": (7, 6),
    "library": (7, 7),
}

# job-site block each profession works at, and where the farmer/others stand
_KIND_PROFESSION = {
    "forge": "smith", "workshop": "builder", "alchemist": "alchemist",
    "minehouse": "prospector", "farm": "farmer", "library": "librarian",
}

# Chance that a village (or elf village) turns one of its SPARE homes into a library.  The lectern is
# the librarian's job block and is furnished ONLY there now (plus, rarely, in a noble's mansion): it
# used to stand in every house, which would have made every unemployed villager a librarian.
LIBRARY_CHANCE = 0.75

# Wood-wall object / door / bed / etc. -- see object_registry.py
WALL, DOOR, BED, CHEST, LECTERN, TORCH = "Ww", "|", "Bd", "c", "Le", "L"
BELL = "Bl"       # wall-mounted bell (see object_registry.py)
BARRACKS_SIGN = ["Barracks"]     # the only building sign a village has
# (doors are deliberately NOT here: villagers open them, so for reachability they are floor)
SOLID_OBJECTS = {"Ww", "Bd", "c", "Le", "T", "F", "Sf", "Smf", "Nf", "Ff", "Qf", "K", "An", "En", "Fu", "Tc", "Sg", "h", "C", "cm", "cs", "Ck", "Co",
                 "Ws", "Wm", "Wq", "Bk"} | set(fu.BLOCKING_FURNITURE)

# Human villages share of all villages (the rest are elf villages). See VillagePlanner.race_of.
HUMAN_VILLAGE_SHARE = 0.5

_HUMAN_VILLAGE_PRE = ["Oak", "Mill", "Brook", "Green", "Hay", "Wheat", "Fair", "Elm", "Ash", "Cold", "Red",
                      "Long", "Stone", "Bright", "Wood", "Clover", "Hazel", "Marsh", "Rose", "Thatch"]
_HUMAN_VILLAGE_SUF = ["ton", "ham", "wick", "field", "bury", "dale", "stead", "by", "worth", "ley", "combe",
                      "ridge", "mouth", "hurst"]
_HUMAN_FIRST = ["Aldric", "Bram", "Cedric", "Dorian", "Edmund", "Fenn", "Gareth", "Hale", "Ivor", "Jory",
                "Kenric", "Lothar", "Merrick", "Osric", "Percy", "Roland", "Stefan", "Tobias", "Ulric",
                "Walter", "Adela", "Brienne", "Clara", "Edith", "Elara", "Freya", "Gwen", "Hilda", "Isolde",
                "Joan", "Kate", "Lyra", "Maud", "Nora", "Orla", "Petra", "Rosalind", "Sybil", "Tilda", "Wynne"]
_HUMAN_LAST = ["Smith", "Baker", "Fisher", "Fletcher", "Cooper", "Mason", "Thatcher", "Weaver", "Tanner", "Archer",
               "Miller", "Carter", "Wright", "Hunter", "Shepherd", "Brewer", "Turner", "Glover"]

_VILLAGE_PRE = ["Silver", "Moon", "Star", "Oak", "Willow", "Dawn", "Amber", "Frost", "Ember",
                "Sun", "Mist", "Thorn", "Ever", "Glimmer", "Bright", "Fern", "Dusk", "Wren"]
_VILLAGE_SUF = ["leaf", "glade", "brook", "haven", "wood", "vale", "hollow", "reach", "mere",
                "dell", "fall", "ford", "holm", "rest"]
_NAME_A = ["Ael", "Ari", "Cael", "Eli", "Fae", "Gil", "Ily", "Lor", "Mir", "Nim", "Rhi", "Sil",
           "Thal", "Vael", "Yl", "Ela", "Fen", "Isil", "Kael", "Ner"]
_NAME_B = ["andra", "wen", "thil", "orn", "iel", "dor", "ara", "indel", "ion", "eth", "wyn", "las",
           "ia", "orin", "ael"]


# ── Data ────────────────────────────────────────────────────────────────

@dataclass
class VillagerSpec:
    """One resident, as the generator defines them. Immutable world data --
    mutable per-villager state (trade stock, xp, ...) lives in the game's
    VillageManager keyed by `key`."""
    key: str
    profession: str                      # farmer smith builder alchemist prospector guard commoner
    name: str
    bed: tuple[int, int]                 # chunk-local tile of their bed
    home_stand: tuple[int, int]          # free tile beside the bed
    work_stand: tuple[int, int] | None   # where they stand to work
    jobsite: tuple[int, int] | None      # the job-site block tile
    jobsite_symbol: str | None


@dataclass
class VillageData:
    cx: int
    cy: int
    name: str
    plaza: tuple[int, int]
    sign_tile: tuple[int, int]
    rect: tuple[int, int, int, int]      # (x0, y0, x1, y1) inclusive, chunk-local
    residents: list[VillagerSpec] = field(default_factory=list)
    patrol: list[tuple[int, int]] = field(default_factory=list)
    doors: list[tuple[int, int]] = field(default_factory=list)
    buildings: list[dict] = field(default_factory=list)
    # Torches MOUNTED ON WOOD WALLS (house walls, plaza pillars, street-lamp posts) and the village bell:
    # chunk-local tile -> symbol. Goes into ChunkData.wall_torches, not `objects`.
    wall_torches: dict[tuple[int, int], str] = field(default_factory=dict)
    # Owner signs beside each house door: chunk-local wall tile -> sign lines.
    # The tile itself is also in wall_torches as "Sw" (a wall-mounted sign);
    # VillageManager writes these lines into the game's sign text.
    house_signs: dict[tuple[int, int], list[str]] = field(default_factory=dict)
    # Where the OLD per-house name signs used to hang (wall tile -> the lines the old generator
    # wrote). Nothing is stamped there any more; only used to remove them from older worlds.
    legacy_signs: dict[tuple[int, int], list[str]] = field(default_factory=dict)
    # The barracks sign tile (chunk-local) if the barracks has one.
    barracks_sign: tuple[int, int] | None = None
    # The village bell: chunk-local tile of the wood pillar on the plaza that
    # carries it (the bell itself is a wall-mounted "Bl" in wall_torches, the
    # same slot a pillar torch uses). Ringing it alarms the whole village.
    bell_tile: tuple[int, int] | None = None
    # ── Humans ──
    # "elf" | "human": who lives here (decides the villagers' art, names and the banner).
    race: str = "elf"
    # "village" | "city".  A city is a 3 x 3 block of chunks; EACH chunk of it is one VillageData (a
    # "district") so every per-chunk village mechanism (beds, bell, doors, guards...) works unchanged.
    kind: str = "village"
    # Cities only: id ("cx,cy") of the city's CENTRE chunk, shared by all 9 districts.  The player's
    # standing is kept per city (rep_vid), not per district.
    city_id: str | None = None
    district: str = ""                   # cities only: castle / noble / craft / market / farm / military / residential

    @property
    def vid(self) -> str:
        return f"{self.cx},{self.cy}"

    @property
    def rep_vid(self) -> str:
        """The id the player's standing is filed under: the city's, or this village's own."""
        return self.city_id or self.vid

    @property
    def kind_label(self) -> str:
        if self.kind == "city":
            return "Human City"
        return "Human Village" if self.race == "human" else "Elf Village"


# ── Where do villages go? ───────────────────────────────────────────────

class VillagePlanner:
    """Decides, deterministically, which chunks hold a village."""

    def __init__(self, root_rng: SeededRNG, biome_fn, exclude_fn=None):
        self.root_rng = root_rng
        self._biome_fn = biome_fn
        # exclude_fn(cx, cy) -> True for chunks that must stay village-free (in / next to a city)
        self._exclude_fn = exclude_fn
        self._starter = "unset"
        self._cache: dict[tuple[int, int], bool] = {}

    def _excluded(self, cx: int, cy: int) -> bool:
        return bool(self._exclude_fn and self._exclude_fn(cx, cy))

    def race_of(self, cx: int, cy: int) -> str:
        """Who lives in the village of chunk (cx, cy): "human" or "elf" (own RNG branch, so it
        never shifts anything else)."""
        roll = self.root_rng.branch(f"village_race_{cx}_{cy}").random()
        return "human" if roll < HUMAN_VILLAGE_SHARE else "elf"

    def _is_grass(self, cx: int, cy: int) -> bool:
        return self._biome_fn(cx, cy) == "grass"

    def _score(self, cx: int, cy: int) -> float:
        return self.root_rng.branch(f"village_roll_{cx}_{cy}").random()

    def _raw_candidate(self, cx: int, cy: int) -> bool:
        return ((cx, cy) != (0, 0) and self._is_grass(cx, cy) and self._score(cx, cy) < VILLAGE_CHANCE
                and not self._excluded(cx, cy))

    def starter_chunk(self):
        """A village is guaranteed close to the spawn chunk."""
        if self._starter != "unset":
            return self._starter
        self._starter = None
        for r in (1, 2, 3):
            ring = [(dx, dy) for dx in range(-r, r + 1) for dy in range(-r, r + 1)
                    if max(abs(dx), abs(dy)) == r]
            self.root_rng.branch(f"village_starter_{r}").shuffle(ring)
            for c in ring:
                if self._is_grass(*c) and not self._excluded(*c):
                    self._starter = c
                    return c
        return None

    def is_village_chunk(self, cx: int, cy: int) -> bool:
        key = (cx, cy)
        if key in self._cache:
            return self._cache[key]
        result = self._compute(cx, cy)
        self._cache[key] = result
        return result

    def _compute(self, cx: int, cy: int) -> bool:
        if (cx, cy) == (0, 0):
            return False
        st = self.starter_chunk()
        if st is not None:
            if (cx, cy) == st:
                return True
            if max(abs(cx - st[0]), abs(cy - st[1])) <= VILLAGE_SPACING:
                return False
        if not self._raw_candidate(cx, cy):
            return False
        mine = (self._score(cx, cy), cx, cy)
        for dy in range(-VILLAGE_SPACING, VILLAGE_SPACING + 1):
            for dx in range(-VILLAGE_SPACING, VILLAGE_SPACING + 1):
                if dx == 0 and dy == 0:
                    continue
                nx, ny = cx + dx, cy + dy
                if self._raw_candidate(nx, ny) and (self._score(nx, ny), nx, ny) < mine:
                    return False
        return True


# ── Building templates ──────────────────────────────────────────────────

def house_torch_spots(w: int, h: int) -> list[tuple[int, int]]:
    """The 4 wall tiles that carry a torch on a w x h house, for the template
    orientation (door on the BOTTOM wall; the caller mirrors it for houses whose
    door faces down the other way). Spread round the house so every corner of the
    inside is lit: two on the far wall (about a quarter and three quarters across,
    never on a corner) and one on each side wall by the entrance end. Row h-2 is
    clear of the fence-panel \"windows\" (row 2), and nothing here touches the door
    wall, where the owner sign goes."""
    left = round((w - 1) * 0.28)
    right = round((w - 1) * 0.72)
    return [(left, 0), (right, 0), (0, h - 2), (w - 1, h - 2)]


def house_torch_tiles(b: dict, door) -> list[tuple[int, int]]:
    """Chunk-local torch tiles for an ALREADY PLACED building dict
    {kind, x, y, w, h} whose door is at chunk-local `door` -- lets villages that
    were generated before the 4-torch layout be brought up to date."""
    if b["kind"] == "farm" or door is None:
        return []
    w, h = b["w"], b["h"]
    flipped = door[1] == b["y"] and door[1] != b["y"] + h - 1
    out = []
    for (dx, dy) in house_torch_spots(w, h):
        out.append((b["x"] + dx, b["y"] + (h - 1 - dy if flipped else dy)))
    return out


# ── The village farm ─────────────────────────────────────────────────────
# A Minecraft-style wheat field, 7x6, gate in the bottom fence (door side):
#
#       x0 x1 x2 x3 x4 x5 x6
#   y0   F  F  F  F  F  F  F       F   fence            ~   water (3-tile channel)
#   y1   F  w  w  ~  w  w  F       w   farmland (watered) with wheat on it
#   y2   F  w  w  ~  w  w  F       M   dirt path
#   y3   F  w  w  ~  w  w  F       Co  composter = the farmer's job block (on dirt: a solid
#   y4   F  w  w  M  M  Co F           block on farmland would squash it back to dirt)
#   y5   F  F  F  M  F  F  F       gate at (3, 5)
#
# Water hydrates every farmland tile within 4 tiles (game_panel._tick_farmland), so the whole
# field is "w" and its crops grow at full speed, like a real Minecraft farm. Wheat is planted
# at mixed growth stages (Wh1 just planted ... Wh4 ripe): mostly ripe, a few still growing, so
# the field looks lived-in and the player can harvest it (wheat + seeds) straight away.
# Fixed pattern, no random numbers: the rest of the village must not change.
_FARM_WATER = ((3, 1), (3, 2), (3, 3))
_FARM_CROPS = {
    (1, 1): "Wh4", (2, 1): "Wh3", (4, 1): "Wh4", (5, 1): "Wh4",
    (1, 2): "Wh4", (2, 2): "Wh4", (4, 2): "Wh3", (5, 2): "Wh4",
    (1, 3): "Wh3", (2, 3): "Wh4", (4, 3): "Wh4", (5, 3): "Wh2",
    (1, 4): "Wh4", (2, 4): "Wh1",
}


def _legacy_farm_template():
    """The OLD farm: a fenced garden of tree saplings. Only kept so already-generated villages
    can be recognised and upgraded (see farm_tiles / VillageManager._ensure_wheat_farm)."""
    w, h = _SIZES["farm"]
    t = {}
    for dx in range(w):
        for dy in range(h):
            edge = dx in (0, w - 1) or dy in (0, h - 1)
            t[(dx, dy)] = (".", "F") if edge else ("M", None)
    t[(3, h - 1)] = ("M", None)
    for dy in (1, 3):
        for dx in (1, 2, 4, 5):
            t[(dx, dy)] = ("M", "Y")
    t[(5, 4)] = ("M", "Co")
    return t


def _placed_farm_tiles(template: dict, b: dict) -> dict:
    """Chunk-local {(x, y): (ground, object)} of a farm template placed as building dict `b`.
    Buildings on the south side are mirrored so their gate faces the main road."""
    h = b["h"]
    if b["y"] > ROAD_Y:
        template = {(dx, h - 1 - dy): v for (dx, dy), v in template.items()}
    return {(b["x"] + dx, b["y"] + dy): v for (dx, dy), v in template.items()}


def farm_tiles(b: dict) -> dict:
    """Where every tile of the CURRENT farm layout goes, for a placed building dict
    {kind, x, y, w, h} (chunk-local coordinates)."""
    return _placed_farm_tiles(_make_building("farm", 3)[0], b)


def legacy_farm_tiles(b: dict) -> dict:
    """Same for the OLD sapling-garden layout (used to upgrade villages generated before)."""
    return _placed_farm_tiles(_legacy_farm_template(), b)


def _make_building(kind: str, door_dx: int):
    """Template for one building with its door on the BOTTOM wall.

    Returns (tiles, meta) where tiles maps (dx, dy) -> (ground_char, object|None)
    and meta carries door / beds / bed stands / jobsite / job stand. South-side
    buildings are mirrored vertically by the caller so the door faces the road."""
    w, h = _SIZES[kind]
    t: dict[tuple[int, int], tuple[str, str | None]] = {}
    beds: list[tuple[int, int]] = []
    meta = {"kind": kind, "w": w, "h": h, "beds": beds, "jobsite": None, "job_stand": None,
            "wall_torches": []}

    if kind == "farm":
        # Minecraft-style wheat farm (see the picture above _FARM_CROPS). Interior x1..5, y1..4;
        # gate in the bottom fence; the composter stays where it always was.
        for dx in range(w):
            for dy in range(h):
                edge = dx in (0, w - 1) or dy in (0, h - 1)
                t[(dx, dy)] = (".", "F") if edge else ("M", None)
        gate = (3, h - 1)
        t[gate] = ("M", None)
        for pos in _FARM_WATER:
            t[pos] = ("~", None)
        for pos, crop in _FARM_CROPS.items():
            t[pos] = ("w", crop)
        t[(5, 4)] = ("M", "Co")       # composter = the farmer's job block (on dirt: farmland would be squashed)
        meta.update(door=gate, jobsite=(5, 4), job_stand=(4, 4), jobsite_symbol="Co")
        return t, meta

    for dx in range(w):
        for dy in range(h):
            edge = dx in (0, w - 1) or dy in (0, h - 1)
            t[(dx, dy)] = (".", WALL) if edge else ("N", None)
    door = (door_dx, h - 1)
    t[door] = ("N", DOOR)
    meta["door"] = door

    def put(dx, dy, obj):
        t[(dx, dy)] = ("N", obj)

    # A couple of fence-panel "windows" in the side walls (solid, see-through look).
    if w >= 7:
        t[(0, 2)] = (".", "F")
        t[(w - 1, 2)] = (".", "F")

    last = w - 2
    if kind in ("home", "alchemist", "minehouse", "forge", "workshop"):
        put(1, 1, BED); beds.append((1, 1))
        if kind == "home":
            put(last, 1, CHEST)
        elif kind == "forge":
            put(last, 1, "An")
            meta.update(jobsite=(last, 1), job_stand=(last, 2), jobsite_symbol="An")
            put(3, 1, CHEST)
        elif kind == "workshop":
            put(last, 1, "Tc")
            meta.update(jobsite=(last, 1), job_stand=(last, 2), jobsite_symbol="Tc")
            put(3, 1, CHEST)
        elif kind == "alchemist":
            put(last, 1, "Ck")            # cauldron over a campfire = alchemist job block
            meta.update(jobsite=(last, 1), job_stand=(last, 2), jobsite_symbol="Ck")
            put(2, 1, CHEST)
        elif kind == "minehouse":
            put(last, 1, "Fu")
            meta.update(jobsite=(last, 1), job_stand=(last, 2), jobsite_symbol="Fu")
            put(2, 1, CHEST)
    elif kind == "library":
        # The librarian's house: his bed, a wall of bookshelves along the far wall, a few more
        # shelves, a chest, and the LECTERN he works at (his job block) in the far corner.
        # Rows: 1 far wall, 5 entry row (the door's tile stays free: the door is at x 2..4).
        put(1, 1, BED); beds.append((1, 1))
        for x in (2, 3, 4):
            put(x, 1, "Bk")
        put(last, 1, LECTERN)
        meta.update(jobsite=(last, 1), job_stand=(last, 2), jobsite_symbol="Le")
        put(1, 3, "Bk")
        put(last, 3, "Bk")
        put(last, 5, "Bk")
        put(1, 5, CHEST)
    elif kind == "home_l":
        put(1, 1, BED); beds.append((1, 1))
        put(last, 1, BED); beds.append((last, 1))
        put(3, 1, CHEST)
    elif kind == "barracks":
        put(1, 1, BED); beds.append((1, 1))
        put(2, 1, BED); beds.append((2, 1))
        put(last, 1, CHEST)
    meta["wall_torches"] = house_torch_spots(w, h)       # 4 torches, spread round the walls
    return t, meta


_FLIP_FACING = {"up": "down", "down": "up", "left": "left", "right": "right"}


def _flip_object(obj):
    """A chair keeps looking at the same piece of furniture when its room is mirrored."""
    if obj in fu.CHAIR_SYMBOLS:
        return fu.CHAIR_BY_FACING[_FLIP_FACING[fu.FACING_BY_CHAIR[obj]]]
    return obj


def _flip(tiles, meta, h):
    """Mirror a template vertically (door ends up on the TOP wall)."""
    ft = {(dx, h - 1 - dy): (v[0], _flip_object(v[1])) for (dx, dy), v in tiles.items()}

    def fp(p):
        return None if p is None else (p[0], h - 1 - p[1])
    fm = dict(meta)
    fm["door"] = fp(meta["door"])
    fm["beds"] = [fp(b) for b in meta["beds"]]
    fm["jobsite"] = fp(meta["jobsite"])
    fm["job_stand"] = fp(meta["job_stand"])
    fm["wall_torches"] = [fp(p) for p in meta.get("wall_torches", [])]
    return ft, fm


# ── Stamping ────────────────────────────────────────────────────────────

def _passable(grid, objs, x, y) -> bool:
    if not (IX0 <= x <= IX1 and IY0 <= y <= IY1):
        return False
    if grid[y][x] in ("~", "#"):
        return False
    o = objs.get((x, y))
    return o is None or o not in SOLID_OBJECTS


def _reachable(grid, objs, start, targets) -> set:
    seen = {start}
    dq = deque([start])
    while dq:
        x, y = dq.popleft()
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if (nx, ny) not in seen and _passable(grid, objs, nx, ny):
                seen.add((nx, ny))
                dq.append((nx, ny))
    return {t for t in targets if t in seen}


def _village_name(rng: SeededRNG, race: str = "elf") -> str:
    if race == "human":
        return rng.choice(_HUMAN_VILLAGE_PRE) + rng.choice(_HUMAN_VILLAGE_SUF)
    return rng.choice(_VILLAGE_PRE) + rng.choice(_VILLAGE_SUF)


def human_name(rng: SeededRNG, used: set) -> str:
    """A first name (+ a trade surname if the first name is taken)."""
    for _ in range(30):
        n = rng.choice(_HUMAN_FIRST)
        if n not in used:
            used.add(n)
            return n
    n = rng.choice(_HUMAN_FIRST) + " " + rng.choice(_HUMAN_LAST)
    used.add(n)
    return n


def person_name(race: str, rng: SeededRNG, used: set) -> str:
    return human_name(rng, used) if race == "human" else _elf_name(rng, used)


# ── Human homes: a table, chairs and a rug (template space: door on the bottom wall) ─────────

_RUG_COLORS = ("red", "blue", "green", "brown", "purple")
_ELF_RUG_COLORS = ("green", "brown")          # elves furnish their houses too, in forest colours


def _interior_pockets(tiles: dict) -> int:
    """How many walkable interior floor tiles of a (door-on-the-bottom) building template can NOT
    be reached from the tile just inside its door.  0 = the whole room can be walked."""
    w = max(x for x, _ in tiles) + 1
    h = max(y for _, y in tiles) + 1

    def free(p):
        x, y = p
        if not (0 < x < w - 1 and 0 < y < h - 1):
            return False
        g, o = tiles.get(p, (None, None))
        return g is not None and g not in (".", "~") and (o is None or o not in SOLID_OBJECTS)

    door = next((p for p, (_, o) in tiles.items() if o == DOOR and p[1] == h - 1), None)
    if door is None or not free((door[0], door[1] - 1)):
        return 0                                         # nothing sensible to measure
    start = (door[0], door[1] - 1)
    seen, todo = {start}, [start]
    while todo:
        x, y = todo.pop()
        for n in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if n not in seen and free(n):
                seen.add(n)
                todo.append(n)
    return sum(1 for x in range(1, w - 1) for y in range(1, h - 1) if free((x, y))) - len(seen)


def decorate_template(kind: str, w: int, tiles: dict, rug_color: str) -> None:
    """Furnish a building template in place: a 3x3 rug in the middle of the room with the table
    in its centre and a chair on each side of it.  Only fills free floor tiles and never touches a bed, chest, job block or the
    entry row.  Every piece is placed only if the whole room stays walkable from the door (the
    old 4x3 rooms were sealed off by exactly this); a piece that would cut the room is dropped."""
    if kind == "farm":
        return
    h = max(y for _, y in tiles) + 1
    mid = h // 2                                         # table row: 2 in a 5-tall house, 3 in a 7-tall one
    # the rug is 3x3 and centred on the table: rows mid-1 .. mid+1, columns table_x-1 .. table_x+1
    table_x = w // 2
    chairs = ((table_x - 1, "right"), (table_x + 1, "left"))
    rug_x = (table_x - 1, table_x, table_x + 1)
    if any(tiles.get((x, mid)) != ("N", None) for x in {table_x, *[c for c, _ in chairs]}):
        return
    for x in rug_x:
        for y in (mid - 1, mid, mid + 1):
            g, o = tiles.get((x, y), (None, None))
            if g == "N" and o is None:
                tiles[(x, y)] = (fu.carpet_char(rug_color, "N"), None)
    base = _interior_pockets(tiles)

    def put(pos, obj) -> bool:
        ground = tiles[pos][0]
        tiles[pos] = (ground, obj)
        if _interior_pockets(tiles) > base:              # that piece cuts part of the room off
            tiles[pos] = (ground, None)
            return False
        return True

    if put((table_x, mid), fu.TABLE):                    # chairs only make sense at a table
        for x, facing in chairs:
            put((x, mid), fu.CHAIR_BY_FACING[facing])


def _elf_name(rng: SeededRNG, used: set) -> str:
    for _ in range(30):
        n = rng.choice(_NAME_A) + rng.choice(_NAME_B)
        if n not in used:
            used.add(n)
            return n
    return rng.choice(_NAME_A) + rng.choice(_NAME_B)


def stamp_village(rng: SeededRNG, rows: list[str], objects: dict, cx: int, cy: int, race: str = "elf"):
    """Rewrite part of an overworld chunk into an elf (or, race="human", a human) village.
    The layout is the same for both; humans add furniture and use human names.

    `rows` / `objects` are the freshly generated chunk (rows are strings, objects
    maps (lx, ly) -> symbol). Returns (new_rows, new_objects, VillageData)."""
    grid = [list(r) for r in rows]
    objs = dict(objects)

    # 1) Clear the village area completely (trees, lakes, stray roads, ...).
    for y in range(VY0, VY1 + 1):
        for x in range(VX0, VX1 + 1):
            grid[y][x] = "."
            objs.pop((x, y), None)

    # 2) Roads: main E-W road and N-S road run right to the chunk's edge.
    for x in range(IX0, IX1 + 1):
        grid[ROAD_Y][x] = "9"
        objs.pop((x, ROAD_Y), None)
    for y in range(IY0, IY1 + 1):
        grid[y][ROAD_X] = "9"
        objs.pop((ROAD_X, y), None)

    # 3) Plaza 5x5 with a campfire in the middle and a wood-wall pillar (with a torch
    #    mounted on it) at each corner.
    px, py = PLAZA
    for y in range(py - 2, py + 3):
        for x in range(px - 2, px + 3):
            grid[y][x] = "9"
            objs.pop((x, y), None)
    objs[(px, py)] = "K"

    village = VillageData(
        cx=cx, cy=cy, name=_village_name(rng.branch("name"), race),
        plaza=PLAZA, sign_tile=(px - 3, ROAD_Y - 1),
        rect=(VX0, VY0, VX1, VY1), race=race,
    )
    drng = rng.branch("decor")           # human furniture only: its own branch, shifts nothing
    for tx, ty in ((px - 2, py - 2), (px + 2, py - 2), (px - 2, py + 2), (px + 2, py + 2)):
        objs[(tx, ty)] = WALL
        village.wall_torches[(tx, ty)] = TORCH
    objs[village.sign_tile] = "Sg"
    # The village bell hangs on its own pillar on the plaza's north edge, just
    # off the N-S road (x=19) and clear of every door path and plaza spot.
    village.bell_tile = (px + 1, py - 2)
    objs[village.bell_tile] = WALL
    village.wall_torches[village.bell_tile] = BELL

    # 4) Choose which slot gets which building.
    brng = rng.branch("buildings")
    slot_names = list(_SLOTS)
    brng.shuffle(slot_names)
    n_buildings = brng.randint(6, 8)
    used_slots = slot_names[:n_buildings]

    # mandatory kinds first, then random fillers
    mandatory = ["forge", "farm", "barracks", "home"]
    fillers = ["workshop", "alchemist", "minehouse", "home", "home_l", "home"]
    brng.shuffle(fillers)
    kinds = (mandatory + fillers)[:n_buildings]
    # A library: one SPARE home (never the mandatory one: the farmer needs its bed) becomes the
    # librarian's house.  Its own RNG branch, so the village's other dice are untouched.
    if rng.branch("library").random() < LIBRARY_CHANCE:
        spare = [i for i in range(len(mandatory), len(kinds)) if kinds[i] in ("home", "home_l")]
        if spare:
            kinds[spare[0]] = "library"

    # Wide kinds need a wide slot: assign them first.
    def slot_w(name):
        x0, _, x1, _, _ = _SLOTS[name]
        return x1 - x0 + 1

    placed: list[dict] = []
    free_slots = list(used_slots)
    order = sorted(kinds, key=lambda k: -_SIZES[k][0])
    for kind in order:
        w, h = _SIZES[kind]
        fitting = [s for s in free_slots if slot_w(s) >= w and (_SLOTS[s][3] - _SLOTS[s][1] + 1) >= h]
        if not fitting:
            # fall back to any unused slot of the whole set that fits
            fitting = [s for s in slot_names if s not in [p["slot"] for p in placed]
                       and slot_w(s) >= w and (_SLOTS[s][3] - _SLOTS[s][1] + 1) >= h]
            if not fitting:
                continue
        slot = brng.choice(fitting)
        if slot in free_slots:
            free_slots.remove(slot)
        x0s, y0s, x1s, y1s, side = _SLOTS[slot]
        bx = x0s + brng.randint(0, slot_w(slot) - w)
        if side == "N":
            by = y1s - h + 1 - brng.randint(0, 1)
            by = max(by, y0s)
        else:
            by = y0s + brng.randint(0, 1)
            by = min(by, y1s - h + 1)
        door_dx = brng.choice([w // 2 - 1, w // 2]) if kind != "farm" else 3
        door_dx = max(2, min(w - 3, door_dx)) if kind != "farm" else 3
        tiles, meta = _make_building(kind, door_dx)
        # Both races furnish their houses (rug, table, chairs): elves keep to forest colours.
        decorate_template(kind, w, tiles, drng.choice(_RUG_COLORS if race == "human" else _ELF_RUG_COLORS))
        if side == "S":
            tiles, meta = _flip(tiles, meta, h)
        placed.append({"kind": kind, "slot": slot, "side": side, "x": bx, "y": by,
                       "w": w, "h": h, "tiles": tiles, "meta": meta})

    # 5) Stamp buildings + connect each entrance to the main road.
    for b in placed:
        bx, by = b["x"], b["y"]
        for (dx, dy), (ground, obj) in b["tiles"].items():
            x, y = bx + dx, by + dy
            grid[y][x] = ground
            if obj is None:
                objs.pop((x, y), None)
            else:
                objs[(x, y)] = obj
        for (tdx, tdy) in b["meta"].get("wall_torches", []):
            village.wall_torches[(bx + tdx, by + tdy)] = TORCH
        door = b["meta"]["door"]
        dxw, dyw = bx + door[0], by + door[1]
        if b["kind"] != "farm":
            village.doors.append((dxw, dyw))
        # carve a path from just outside the entrance to the E-W road
        if b["side"] == "N":
            ys = range(dyw + 1, ROAD_Y)
        else:
            ys = range(dyw - 1, ROAD_Y, -1)
        for y in ys:
            if grid[y][dxw] != "N":
                grid[y][dxw] = "9"
            if objs.get((dxw, y)) in ("T",):
                objs.pop((dxw, y), None)

    # 6) Street lamps along the main road (a wood-wall post with a torch on it), then a
    #    few trees in empty ground.
    for x in (6, 12, 26, 32):
        if grid[ROAD_Y - 1][x] == "." and (x, ROAD_Y - 1) not in objs:
            objs[(x, ROAD_Y - 1)] = WALL
            village.wall_torches[(x, ROAD_Y - 1)] = TORCH
    for x in (9, 15, 29, 35):
        if grid[ROAD_Y + 1][x] == "." and (x, ROAD_Y + 1) not in objs:
            objs[(x, ROAD_Y + 1)] = WALL
            village.wall_torches[(x, ROAD_Y + 1)] = TORCH

    keep_clear = set()
    for b in placed:
        for dx in range(-1, b["w"] + 1):
            for dy in range(-1, b["h"] + 1):
                keep_clear.add((b["x"] + dx, b["y"] + dy))
    trng = rng.branch("trees")
    for y in range(VY0, VY1 + 1):
        for x in range(VX0, VX1 + 1):
            if (x, y) in keep_clear or (x, y) in objs or grid[y][x] != ".":
                continue
            if ROAD_Y - 3 <= y <= ROAD_Y + 3:       # keep the yards open
                continue
            if abs(x - ROAD_X) <= 1:
                continue
            if trng.random() < 0.07:
                objs[(x, y)] = "T"

    # 7) Residents.
    nrng = rng.branch("names")
    used_names: set[str] = set()
    residents: list[VillagerSpec] = []
    home_beds: list[tuple[tuple[int, int], tuple[int, int]]] = []   # (bed, stand) pool for the farmer & commoners

    def world(b, p):
        return (b["x"] + p[0], b["y"] + p[1])

    def bed_stand(b, bed):
        """The tile directly beside the bed that is free floor."""
        bx_, by_ = bed
        step = 1 if b["side"] == "N" else -1
        return (bx_, by_ + step)

    owners: dict[int, list[VillagerSpec]] = {}     # building index -> who lives there
    for bi, b in enumerate(placed):
        m = b["meta"]
        kind = b["kind"]
        if kind == "farm":
            continue
        for bed in m["beds"]:
            wb = world(b, bed)
            ws = world(b, bed_stand(b, bed))
            prof = _KIND_PROFESSION.get(kind)
            if prof and bed == m["beds"][0]:
                site = world(b, m["jobsite"])
                stand = world(b, m["job_stand"])
                spec = VillagerSpec(
                    key="", profession=prof, name=person_name(race, nrng, used_names),
                    bed=wb, home_stand=ws, work_stand=stand,
                    jobsite=site, jobsite_symbol=m["jobsite_symbol"])
                residents.append(spec)
                owners.setdefault(bi, []).append(spec)
            elif kind == "barracks":
                # Nobody is born a guard (Minecraft-style): the barracks beds are guard POSTS
                # and start out lived in by ordinary unemployed villagers, who take up the
                # post once the village has a bell (see VillageManager._guard_conversion).
                spec = VillagerSpec(
                    key="", profession="commoner", name=person_name(race, nrng, used_names),
                    bed=wb, home_stand=ws, work_stand=None, jobsite=None, jobsite_symbol=None)
                residents.append(spec)
                owners.setdefault(bi, []).append(spec)
            else:
                home_beds.append((wb, ws, bi))

    farm = next((b for b in placed if b["kind"] == "farm"), None)
    if farm is not None and home_beds:
        wb, ws, bi = home_beds.pop(0)
        m = farm["meta"]
        spec = VillagerSpec(
            key="", profession="farmer", name=person_name(race, nrng, used_names),
            bed=wb, home_stand=ws, work_stand=world(farm, m["job_stand"]),
            jobsite=world(farm, m["jobsite"]), jobsite_symbol="Co")
        residents.append(spec)
        owners.setdefault(bi, []).append(spec)
    for wb, ws, bi in home_beds:
        spec = VillagerSpec(
            key="", profession="commoner", name=person_name(race, nrng, used_names),
            bed=wb, home_stand=ws, work_stand=None, jobsite=None, jobsite_symbol=None)
        residents.append(spec)
        owners.setdefault(bi, []).append(spec)

    # 8) Validate: every home/work spot must be reachable from the plaza.
    targets = set()
    for r in residents:
        targets.add(r.home_stand)
        if r.work_stand:
            targets.add(r.work_stand)
    start = (PLAZA[0] + 1, PLAZA[1] + 1)
    ok = _reachable(grid, objs, start, targets)
    residents = [r for r in residents
                 if r.home_stand in ok and (r.work_stand is None or r.work_stand in ok)]

    for i, r in enumerate(residents):
        r.key = f"{cx},{cy}#{i}"
    village.residents = residents

    # 9) Signs. Houses carry NO name signs (a Minecraft village has none); the only sign
    #    on a building is the one beside the BARRACKS door saying it is for guards.
    #    `legacy_signs` remembers where the old per-house name signs used to go, so the game
    #    can tidy them away in worlds generated before this change.
    legacy_titles = {"home": "Home of", "home_l": "Home of", "barracks": "Barracks",
                     "forge": "Smithy", "workshop": "Workshop",
                     "alchemist": "Alchemist", "minehouse": "Mine House", "library": "Library"}
    for bi, b in enumerate(placed):
        specs = [s for s in owners.get(bi, []) if any(s is r for r in residents)]
        if not specs:
            continue
        door = b["meta"]["door"]
        dxw, dyw = b["x"] + door[0], b["y"] + door[1]
        for sx in (dxw + 1, dxw - 1):        # the wall tile next to the door
            c = (sx, dyw)
            if objs.get(c) == WALL and c not in village.wall_torches:
                if b["kind"] == "barracks":
                    village.wall_torches[c] = "Sw"
                    village.house_signs[c] = list(BARRACKS_SIGN)
                    village.barracks_sign = c
                else:
                    title = legacy_titles.get(b["kind"], "House")
                    village.legacy_signs[c] = [title] + [s.name[:15] for s in specs[:3]]
                break
    village.buildings = [{"kind": b["kind"], "x": b["x"], "y": b["y"], "w": b["w"], "h": b["h"]}
                         for b in placed]

    # Guards walk a loop round the plaza and out to the road ends.
    village.patrol = [(px - 3, py - 3), (px + 3, py - 3), (px + 3, py + 3), (px - 3, py + 3),
                      (6, ROAD_Y), (px, 5), (33, ROAD_Y), (px, 23)]

    new_rows = ["".join(r) for r in grid]
    return new_rows, objs, village