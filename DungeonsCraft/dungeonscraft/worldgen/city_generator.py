"""
city_generator.py
-----------------
Human CITIES: WHERE they are, WHAT they look like and WHO lives in them.

A city is a 3 x 3 block of chunks (114 x 84 walkable tiles) -- nine times the footprint of a village.
Each of the nine chunks is one DISTRICT: it is generated on its own from (world seed, chunk), like
every other chunk, and comes out as an ordinary ``VillageData`` (``kind="city"``, ``race="human"``),
so every per-chunk village mechanism of the game (beds, doors, bell, guards, trading, standing...)
keeps working.  What ties the nine districts together is ``city_id`` (the centre chunk): the
player's standing is filed per CITY, and all nine share the city's name.

                 N edge (gate in the middle)
        +-------------+-------------+-------------+
        | residential |    noble    | residential |
   W    +-------------+-------------+-------------+    E
  gate  |    craft    |   CASTLE    |   market    |   gate
        +-------------+-------------+-------------+
        |    farm     |  military   | residential |
        +-------------+-------------+-------------+
                 S edge (gate in the middle)

* Houses: ordinary homes, elder homes, craft houses and farms are WOOD (``Ww``, like a village).  Noble mansions,
  the keep and the castle barracks are STONE (``Ws``, iron pickaxe) with the castle door (``Cd``, world/doors.py);
  the barracks of the military district are stone wall too (wooden doors).
* Walls: the outer ring of the 3 x 3 block is a two-tile stone wall (``Ws``: iron pickaxe to break)
  with corner towers, wall torches and an open gate where each avenue meets it.
* Avenues are 3 tiles wide and every district has the same plaza (4 torch pillars + the bell; no campfire, this is a city).
* Every district fills its eight building slots from its role's list (see _ROLE_KINDS): homes,
  ELDER homes, the four craft houses, farms, barracks (guards are born guards here) and, in the
  noble district, MANSIONS (nobles).
* The castle district holds the keep with the throne hall (red carpet, king's and queen's thrones),
  the royal chamber (king + queen), rooms for two nobles and two barracks (four guards).

Pure functions of the world seed; nothing here touches pygame.
"""
from __future__ import annotations

from dataclasses import dataclass

from dungeonscraft.worldgen.seed_generator import SeededRNG
from dungeonscraft.worldgen import village_generator as vg
from dungeonscraft.worldgen.village_generator import (
    VillageData, VillagerSpec, IX0, IX1, IY0, IY1, WALL, DOOR, BED, CHEST, TORCH, BELL,
    _make_building, _flip, _reachable, decorate_template, human_name, house_torch_spots)
from dungeonscraft.world import furniture as fu
from dungeonscraft.world import flags as wf
from dungeonscraft.world.doors import CASTLE_DOOR

# ── Where do cities go? ──────────────────────────────────────────────────
CITY_SPAN = 3                 # chunks per side
CITY_CHANCE = 0.035           # chance a chunk is a city CENTRE candidate (needs 9 grass chunks around it)
CITY_SPACING = 6              # no two city centres within this many chunks (Chebyshev)
CITY_MIN_RING = 3             # centre at least 3 chunks from the spawn chunk (footprint stays clear of it)

MANSION_LECTERN_CHANCE = 0.4  # share of noble mansions that keep a (decorative) lectern beside their library wall
HOME_OCCUPIED = 0.6           # share of plain homes that start lived in (keeps a city's population sane)
STONE_WALL = "Ws"             # city + castle walls (iron pickaxe)
BWALL = "Wm"                  # smooth stone: plaza pillars and lamp posts only
STREET = "O"                  # every street, yard and plaza of a city is STONE FLOOR (a village has dirt roads)
CITY_WALL_X = ("W", "E")      # edge letters
_ROLE_AT = {(0, 0): "castle", (0, -1): "noble", (-1, 0): "craft", (1, 0): "market",
            (-1, 1): "farm", (0, 1): "military"}

_CITY_PRE = ["Raven", "Lion", "Falcon", "Crown", "Iron", "Gold", "High", "Grand", "White", "Stone",
             "Royal", "Silver", "Oak", "Hawk", "Storm", "Bright"]
_CITY_SUF = ["hold", "gate", "ford", "burg", "minster", "stead", "haven", "crest", "wall", "bridge",
             "keep", "port"]


@dataclass(frozen=True)
class CityInfo:
    ccx: int
    ccy: int
    name: str
    flag: str = wf.ALL_ITEMS[0]       # the city's own flag (an item name from world/flags.py)

    @property
    def flag_symbol(self) -> str:
        return wf.SYMBOL_OF_ITEM[self.flag]

    @property
    def city_id(self) -> str:
        return f"{self.ccx},{self.ccy}"


class CityPlanner:
    """Decides, deterministically, which 3 x 3 chunk blocks are cities."""

    def __init__(self, root_rng: SeededRNG, biome_fn):
        self.root_rng = root_rng
        self._biome_fn = biome_fn
        self._raw: dict[tuple[int, int], bool] = {}
        self._center: dict[tuple[int, int], bool] = {}
        self._score_cache: dict[tuple[int, int], float] = {}
        self._info: dict[tuple[int, int], CityInfo] = {}

    def _score(self, ccx: int, ccy: int) -> float:
        k = (ccx, ccy)
        if k not in self._score_cache:
            self._score_cache[k] = self.root_rng.branch(f"city_roll_{ccx}_{ccy}").random()
        return self._score_cache[k]

    def _grass_block(self, ccx: int, ccy: int) -> bool:
        return all(self._biome_fn(ccx + dx, ccy + dy) == "grass" for dx in (-1, 0, 1) for dy in (-1, 0, 1))

    def _raw_candidate(self, ccx: int, ccy: int) -> bool:
        k = (ccx, ccy)
        if k not in self._raw:
            self._raw[k] = (max(abs(ccx), abs(ccy)) >= CITY_MIN_RING
                            and self._score(ccx, ccy) < CITY_CHANCE
                            and self._grass_block(ccx, ccy))
        return self._raw[k]

    def is_city_center(self, ccx: int, ccy: int) -> bool:
        k = (ccx, ccy)
        if k in self._center:
            return self._center[k]
        res = self._raw_candidate(ccx, ccy)
        if res:
            mine = (self._score(ccx, ccy), ccx, ccy)
            for dy in range(-CITY_SPACING, CITY_SPACING + 1):
                for dx in range(-CITY_SPACING, CITY_SPACING + 1):
                    if (dx or dy) and self._raw_candidate(ccx + dx, ccy + dy) \
                            and (self._score(ccx + dx, ccy + dy), ccx + dx, ccy + dy) < mine:
                        res = False
                        break
                if not res:
                    break
        self._center[k] = res
        return res

    def center_of(self, cx: int, cy: int):
        """(ccx, ccy) of the city whose 3 x 3 block contains chunk (cx, cy), or None."""
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if self.is_city_center(cx + dx, cy + dy):
                    return (cx + dx, cy + dy)
        return None

    def near_city(self, cx: int, cy: int, margin: int = 1) -> bool:
        """True if chunk (cx, cy) is inside a city block or within `margin` chunks of one."""
        r = 1 + margin
        return any(self.is_city_center(cx + dx, cy + dy)
                   for dy in range(-r, r + 1) for dx in range(-r, r + 1))

    def info(self, ccx: int, ccy: int) -> CityInfo:
        k = (ccx, ccy)
        if k not in self._info:
            rng = self.root_rng.branch(f"city_name_{ccx}_{ccy}")
            # The flag has its OWN branch, so the city's name (above) is exactly what it always was.
            flag = wf.flag_for_city(self.root_rng.branch(f"city_flag_{ccx}_{ccy}"))
            self._info[k] = CityInfo(ccx, ccy, rng.choice(_CITY_PRE) + rng.choice(_CITY_SUF), flag)
        return self._info[k]

    def all_centers(self, radius: int):
        """Every city centre within `radius` chunks of the origin (tests / debugging)."""
        return [(x, y) for y in range(-radius, radius + 1) for x in range(-radius, radius + 1)
                if self.is_city_center(x, y)]


def district_role(dcx: int, dcy: int) -> str:
    return _ROLE_AT.get((dcx, dcy), "residential")


def district_edges(dcx: int, dcy: int) -> set:
    """Which sides of this district are on the city's outer wall: subset of {"W","E","N","S"}."""
    e = set()
    if dcx == -1:
        e.add("W")
    if dcx == 1:
        e.add("E")
    if dcy == -1:
        e.add("N")
    if dcy == 1:
        e.add("S")
    return e


# ── Building kinds ───────────────────────────────────────────────────────
vg._SIZES.setdefault("mansion", (12, 7))
_SIZES = vg._SIZES
_ROLE_KINDS = {
    "residential": ["home_l", "home_l", "home", "home", "home", "elder_home", "elder_home", "home"],
    # "library" = the librarian's house (bookshelves + the lectern he works at): one in the craft quarter
    # and one in the market, so a city always has two librarians.
    "craft": ["forge", "workshop", "alchemist", "minehouse", "home", "library", "elder_home", "home_l"],
    "market": ["workshop", "alchemist", "forge", "home_l", "home", "library", "elder_home", "home"],
    "farm": ["farm", "farm", "home_l", "home", "home", "elder_home", "home", "home"],
    "military": ["barracks", "barracks", "forge", "home_l", "home", "elder_home", "home", "home"],
}
# the noble district: four mansions in four big slots
_NOBLE_SLOTS = {"NW": (4, 3, 17, 10, "N"), "NE": (22, 3, 35, 10, "N"),
                "SW": (4, 18, 17, 25, "S"), "SE": (22, 18, 35, 25, "S")}


def _base_kind(kind: str) -> str:
    return "home" if kind == "elder_home" else kind


def _make_mansion(door_dx: int, lectern: bool = False):
    """A noble's mansion, 12 x 7, door on the BOTTOM wall: a library wall, two beds in the far
    corners and a long cloth-covered dining table (4 tables in a row, chairs both sides) on a rug.
    `lectern`: some mansions also keep a lectern beside the library wall (a noble's reading desk)."""
    w, h = _SIZES["mansion"]
    t = {}
    for dx in range(w):
        for dy in range(h):
            edge = dx in (0, w - 1) or dy in (0, h - 1)
            t[(dx, dy)] = (".", STONE_WALL) if edge else ("N", None)
    door = (door_dx, h - 1)
    t[door] = ("N", CASTLE_DOOR)
    beds = [(1, 1), (w - 2, 1)]
    for b in beds:
        t[b] = ("N", BED)
    t[(2, 1)] = ("N", CHEST)
    t[(w - 3, 1)] = ("N", CHEST)
    for x in range(4, 8):                                    # the library
        t[(x, 1)] = ("N", "Bk")
    if lectern:
        t[(3, 1)] = ("N", vg.LECTERN)                        # between the chest and the first shelf
    rug = fu.carpet_char("purple", "N")
    for x in range(3, 9):
        for y in range(2, 5):
            t[(x, y)] = (rug, None)
    for x in range(4, 8):
        t[(x, 3)] = (rug, fu.CLOTH_TABLE_BY_COLOR["purple"])      # the cloth matches the rug
        t[(x, 2)] = (rug, fu.CHAIR_BY_FACING["down"])
        t[(x, 4)] = (rug, fu.CHAIR_BY_FACING["up"])
    meta = {"kind": "mansion", "w": w, "h": h, "beds": beds, "jobsite": None, "job_stand": None,
            "door": door, "wall_torches": house_torch_spots(w, h)}
    return t, meta


# ── The stamping toolbox ─────────────────────────────────────────────────

class _Canvas:
    """A chunk being rewritten: ground grid + object dict + wall torches, with small helpers."""

    def __init__(self, rows, objects):
        self.grid = [list(r) for r in rows]
        self.objs = dict(objects)
        self.torches: dict[tuple[int, int], str] = {}

    def ground(self, x, y, ch):
        if IX0 <= x <= IX1 and IY0 <= y <= IY1:
            self.grid[y][x] = ch

    def put(self, x, y, ground=None, obj=None, clear=True):
        if not (IX0 <= x <= IX1 and IY0 <= y <= IY1):
            return
        if ground is not None:
            self.grid[y][x] = ground
        if obj is not None:
            self.objs[(x, y)] = obj
        elif clear:
            self.objs.pop((x, y), None)

    def fill(self, x0, y0, x1, y1, ground, clear=True):
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                self.put(x, y, ground, None, clear)

    def wall(self, x, y, obj=STONE_WALL, ground="M"):
        self.put(x, y, ground, obj)

    def wall_rect(self, x0, y0, x1, y1, obj=STONE_WALL, ground="M"):
        for x in range(x0, x1 + 1):
            self.wall(x, y0, obj, ground)
            self.wall(x, y1, obj, ground)
        for y in range(y0, y1 + 1):
            self.wall(x0, y, obj, ground)
            self.wall(x1, y, obj, ground)

    def torch(self, x, y):
        if self.objs.get((x, y)) in (STONE_WALL, BWALL, WALL):
            self.torches[(x, y)] = TORCH

    def flag(self, x, y, symbol):
        """Hang a city flag (wall-mounted, like a torch) -- only ever on a wall tile."""
        if self.objs.get((x, y)) in (STONE_WALL, BWALL, WALL):
            self.torches[(x, y)] = symbol

    def rows(self):
        return ["".join(r) for r in self.grid]


def _pave(cv: _Canvas, x0, y0, x1, y1):
    cv.fill(x0, y0, x1, y1, STREET)


def _plaza(cv: _Canvas, village: VillageData, px: int, py: int, half_w=3, half_h=2, bell_dx=-2, flag=None):
    """Stone plaza: 4 torch pillars at its corners, the bell pillar and (given `flag`, the city's flag
    symbol) a flag pillar facing it across the north edge (no campfire: this is a city)."""
    _pave(cv, px - half_w, py - half_h, px + half_w, py + half_h)
    for tx, ty in ((px - half_w, py - half_h), (px + half_w, py - half_h),
                   (px - half_w, py + half_h), (px + half_w, py + half_h)):
        cv.put(tx, ty, STREET, BWALL)
        village.wall_torches[(tx, ty)] = TORCH
    village.bell_tile = (px + bell_dx, py - half_h)
    cv.put(*village.bell_tile, STREET, BWALL)
    village.wall_torches[village.bell_tile] = BELL
    if flag:
        flag_tile = (px - bell_dx, py - half_h)         # mirrors the bell
        cv.put(*flag_tile, STREET, BWALL)
        village.wall_torches[flag_tile] = flag
    village.sign_tile = (px - half_w - 2, py - half_h)
    cv.put(*village.sign_tile, STREET, "Sg")


def _city_ring_and_edges(cv: _Canvas, edges: set, village: VillageData, flag=None):
    """The two-tile outer wall on the city's outer sides: gate (3 wide) where the avenue meets it,
    corner towers, torches."""
    gate_rows = range(13, 16)
    gate_cols = range(18, 21)
    if "W" in edges:
        for y in range(IY0, IY1 + 1):
            if y not in gate_rows:
                for x in (1, 2):
                    cv.wall(x, y)
    if "E" in edges:
        for y in range(IY0, IY1 + 1):
            if y not in gate_rows:
                for x in (37, 38):
                    cv.wall(x, y)
    if "N" in edges:
        for x in range(IX0, IX1 + 1):
            if x not in gate_cols:
                for y in (1, 2):
                    cv.wall(x, y)
    if "S" in edges:
        for x in range(IX0, IX1 + 1):
            if x not in gate_cols:
                for y in (27, 28):
                    cv.wall(x, y)
    corners = {("N", "W"): (1, 1), ("N", "E"): (36, 1), ("S", "W"): (1, 26), ("S", "E"): (36, 26)}
    for (a, b), (x0, y0) in corners.items():
        if a in edges and b in edges:
            for x in range(x0, x0 + 3):
                for y in range(y0, y0 + 3):
                    cv.wall(x, y)
    # torches along the inside face of the wall, and at the gate posts
    for k in range(5, 38, 6):
        if "W" in edges:
            cv.torch(2, k - 1 if k - 1 not in gate_rows else k - 3)
        if "E" in edges:
            cv.torch(37, k - 1 if k - 1 not in gate_rows else k - 3)
        if "N" in edges:
            cv.torch(k, 2) if k not in gate_cols else None
        if "S" in edges:
            cv.torch(k, 27) if k not in gate_cols else None
    for edge, tiles in (("W", [(2, 12), (2, 16)]), ("E", [(37, 12), (37, 16)]),
                        ("N", [(17, 2), (21, 2)]), ("S", [(17, 27), (21, 27)])):
        if edge in edges:
            for t in tiles:
                cv.torch(*t)
    # the city's flag, on the OUTSIDE face of the wall on both sides of every gate (the torches
    # are on the inside face), so it is the first thing you see when you walk up to the city
    if flag:
        item = wf.item_for_symbol(flag)
        # each flag faces OUT, away from the city (the way a visitor sees it), like a placed chair
        # faces whoever is looking at it: west wall -> left, east -> right, north -> up, south -> down
        for edge, facing, tiles in (("W", "left", [(1, 12), (1, 16)]), ("E", "right", [(38, 12), (38, 16)]),
                                    ("N", "up", [(17, 1), (21, 1)]), ("S", "down", [(17, 28), (21, 28)])):
            if edge in edges:
                for t in tiles:
                    cv.flag(*t, wf.symbol_for_item(item, facing))
    village.wall_torches.update(cv.torches)


def _place_building(cv: _Canvas, village: VillageData, b: dict, ring_ys):
    """Stamp one building dict {kind, x, y, w, h, tiles, meta, side} and carve its door path to the
    avenue band."""
    bx, by = b["x"], b["y"]
    for (dx, dy), (ground, obj) in b["tiles"].items():
        cv.put(bx + dx, by + dy, ground, obj)
    for (tdx, tdy) in b["meta"].get("wall_torches", []):
        village.wall_torches[(bx + tdx, by + tdy)] = TORCH
    door = b["meta"]["door"]
    dxw, dyw = bx + door[0], by + door[1]
    if b["kind"] != "farm":
        village.doors.append((dxw, dyw))
    ys = range(dyw + 1, 13) if b["side"] == "N" else range(dyw - 1, 17, -1)
    for y in ys:
        if cv.grid[y][dxw] != "N":
            cv.grid[y][dxw] = STREET
        if cv.objs.get((dxw, y)) == "T":
            cv.objs.pop((dxw, y), None)
    return dxw, dyw


def _restyle(tiles: dict, wall: str | None = None, door: str | None = None) -> dict:
    """Swap the wooden wall and/or the wooden door of a village template for another material.
    Left alone (no argument), a building stays what a village builds: wood.  Fences etc. never change."""
    def swap(o):
        if wall and o == WALL:
            return wall
        if door and o == DOOR:
            return door
        return o
    return {p: (g, swap(o)) for p, (g, o) in tiles.items()}


def _assign_slots(kinds, slots, brng, placed_cap=8):
    """Give each building kind a free slot it fits in (wide kinds first).  slots: name -> rect+side."""
    free = list(slots)
    out = []
    for kind in sorted(kinds, key=lambda k: -_SIZES[_base_kind(k)][0]):
        w, h = _SIZES[_base_kind(kind)]
        fit = [s for s in free if slots[s][2] - slots[s][0] + 1 >= w and slots[s][3] - slots[s][1] + 1 >= h]
        if not fit:
            continue
        s = brng.choice(fit)
        free.remove(s)
        out.append((kind, s))
    return out


def _clamp_slots(slots: dict, edges: set) -> dict:
    """Keep buildings clear of the outer wall (and its corner towers)."""
    out = {}
    for name, (x0, y0, x1, y1, side) in slots.items():
        if "W" in edges:
            x0 = max(x0, 4)
        if "E" in edges:
            x1 = min(x1, 35)
        if "N" in edges:
            y0 = max(y0, 4)
        if "S" in edges:
            y1 = min(y1, 25)
        out[name] = (x0, y0, x1, y1, side)
    return out


# ── A regular district ───────────────────────────────────────────────────

def _stamp_regular_district(rng: SeededRNG, rows, objects, cx, cy, info: CityInfo, role: str, edges: set):
    cv = _Canvas(rows, objects)
    cv.fill(IX0, IY0, IX1, IY1, ".")
    village = VillageData(
        cx=cx, cy=cy, name=info.name, plaza=(19, 14), sign_tile=(14, 12),
        rect=(IX0, IY0, IX1, IY1), race="human", kind="city", city_id=info.city_id, district=role)

    # streets: the avenue band (rows 11..17 are paved yards + the 3-wide avenue), the N-S avenue,
    # and the ring street along the chunk border (3 wide with the neighbour's tile).
    _pave(cv, IX0, 11, IX1, 17)
    _pave(cv, 18, IY0, 20, IY1)
    _pave(cv, 1, 1, 2, IY1)
    _pave(cv, 38, 1, 38, IY1)
    _pave(cv, 1, 1, IX1, 2)
    _pave(cv, 1, 28, IX1, 28)
    _plaza(cv, village, 19, 14, flag=info.flag_symbol)

    brng = rng.branch("buildings")
    drng = rng.branch("decor")
    lrng = rng.branch("mansion_lectern")        # its own dice: the layout of everything else is untouched
    placed: list[dict] = []
    if role == "noble":
        slots = _clamp_slots(_NOBLE_SLOTS, edges)
        assigned = _assign_slots(["mansion"] * 4, slots, brng)
    else:
        slots = _clamp_slots(dict(vg._SLOTS), edges)
        kinds = list(_ROLE_KINDS[role])
        brng.shuffle(kinds)
        assigned = _assign_slots(kinds, slots, brng)
    for kind, slot in assigned:
        bkind = _base_kind(kind)
        w, h = _SIZES[bkind]
        x0s, y0s, x1s, y1s, side = slots[slot]
        bx = x0s + brng.randint(0, (x1s - x0s + 1) - w)
        if side == "N":
            by = max(y1s - h + 1 - brng.randint(0, 1), y0s)
        else:
            by = min(y0s + brng.randint(0, 1), y1s - h + 1)
        if bkind == "farm":
            door_dx = 3
        else:
            door_dx = brng.choice([w // 2 - 1, w // 2])
            door_dx = max(2, min(w - 3, door_dx))
        if bkind == "mansion":
            tiles, meta = _make_mansion(door_dx, lectern=lrng.random() < MANSION_LECTERN_CHANCE)
        else:
            tiles, meta = _make_building(bkind, door_dx)
            decorate_template(bkind, w, tiles, drng.choice(vg._RUG_COLORS))
        if bkind == "barracks":                  # houses stay wood; mansions are built stone already
            tiles = _restyle(tiles, wall=STONE_WALL)
        if side == "S":
            tiles, meta = _flip(tiles, meta, h)
        placed.append({"kind": bkind, "orig": kind, "slot": slot, "side": side, "x": bx, "y": by,
                       "w": w, "h": h, "tiles": tiles, "meta": meta})

    for b in placed:
        _place_building(cv, village, b, None)

    # outer wall (after buildings: slots are already clamped clear of it)
    _city_ring_and_edges(cv, edges, village, info.flag_symbol)

    # street lamps along the avenue band, never on a door path
    door_cols = {d[0] for d in village.doors}
    for x in (6, 12, 26, 32):
        if all(abs(x - dc) > 1 for dc in door_cols) and (x, 12) not in cv.objs and cv.grid[12][x] == STREET:
            cv.put(x, 12, STREET, BWALL)
            village.wall_torches[(x, 12)] = TORCH
    for x in (9, 15, 29, 35):
        if all(abs(x - dc) > 1 for dc in door_cols) and (x, 16) not in cv.objs and cv.grid[16][x] == STREET:
            cv.put(x, 16, STREET, BWALL)
            village.wall_torches[(x, 16)] = TORCH

    # a few trees on the grass between buildings
    keep_clear = {(b["x"] + dx, b["y"] + dy) for b in placed
                  for dx in range(-1, b["w"] + 1) for dy in range(-1, b["h"] + 1)}
    trng = rng.branch("trees")
    for y in range(4, 26):
        for x in range(4, 36):
            if (x, y) in keep_clear or (x, y) in cv.objs or cv.grid[y][x] != ".":
                continue
            if trng.random() < 0.04:
                cv.objs[(x, y)] = "T"

    # residents
    nrng = rng.branch("names")
    used: set = set()
    residents, owners = _residents_for(placed, nrng, used, village)
    _validate_and_finish(cv, village, residents, cx, cy, placed, owners)

    px, py = 19, 14
    village.patrol = [(px - 4, py - 3), (px + 4, py - 3), (px + 4, py + 3), (px - 4, py + 3),
                      (6, py), (px, 6), (33, py), (px, 22)]
    return cv.rows(), cv.objs, village


def _bed_stand(b, bed):
    step = 1 if b["side"] == "N" else -1
    return (bed[0], bed[1] + step)


def _residents_for(placed, nrng, used, village):
    """The people of a district's buildings.  Returns (specs, owners)."""
    def world(b, p):
        return (b["x"] + p[0], b["y"] + p[1])
    residents: list[VillagerSpec] = []
    owners: dict[int, list[VillagerSpec]] = {}
    home_beds = []
    for bi, b in enumerate(placed):
        m, kind = b["meta"], b["kind"]
        if kind == "farm":
            continue
        for bed in m["beds"]:
            wb = world(b, bed)
            ws = world(b, _bed_stand(b, bed))
            prof = vg._KIND_PROFESSION.get(kind)
            if prof and bed == m["beds"][0]:
                spec = VillagerSpec("", prof, human_name(nrng, used), wb, ws, world(b, m["job_stand"]),
                                    world(b, m["jobsite"]), m["jobsite_symbol"])
            elif kind == "barracks":
                # cities post REAL guards from the start (full iron armour, see VillagerHuman)
                spec = VillagerSpec("", "guard", human_name(nrng, used), wb, ws, None, None, None)
            elif kind == "mansion":
                spec = VillagerSpec("", "noble", human_name(nrng, used), wb, ws, None, None, None)
            elif b["orig"] == "elder_home":
                # elders sit out in the street in front of their door and doze
                door = m["door"]
                dxw, dyw = world(b, door)
                step = 1 if b["side"] == "N" else -1
                spec = VillagerSpec("", "elder", human_name(nrng, used), wb, ws, (dxw, dyw + 2 * step),
                                    None, None)
            else:
                home_beds.append((wb, ws, bi))
                continue
            residents.append(spec)
            owners.setdefault(bi, []).append(spec)
    for farm in [b for b in placed if b["kind"] == "farm"]:
        if not home_beds:
            break
        wb, ws, bi = home_beds.pop(0)
        m = farm["meta"]
        spec = VillagerSpec("", "farmer", human_name(nrng, used), wb, ws, (farm["x"] + m["job_stand"][0], farm["y"] + m["job_stand"][1]),
                            (farm["x"] + m["jobsite"][0], farm["y"] + m["jobsite"][1]), "Co")
        residents.append(spec)
        owners.setdefault(bi, []).append(spec)
    for wb, ws, bi in home_beds:
        if nrng.random() > HOME_OCCUPIED:        # an empty home: a free bed for births / the player
            continue
        spec = VillagerSpec("", "commoner", human_name(nrng, used), wb, ws, None, None, None)
        residents.append(spec)
        owners.setdefault(bi, []).append(spec)
    return residents, owners


def _validate_and_finish(cv, village, residents, cx, cy, placed, owners, start=(20, 15)):
    targets = set()
    for r in residents:
        targets.add(r.home_stand)
        if r.work_stand:
            targets.add(r.work_stand)
    ok = _reachable(cv.grid, cv.objs, start, targets)
    residents = [r for r in residents if r.home_stand in ok and (r.work_stand is None or r.work_stand in ok)]
    for i, r in enumerate(residents):
        r.key = f"{cx},{cy}#{i}"
    village.residents = residents
    village.buildings = [{"kind": b["kind"], "x": b["x"], "y": b["y"], "w": b["w"], "h": b["h"]} for b in placed]
    # the barracks sign (beside the barracks door), like a village's
    for bi, b in enumerate(placed):
        if b["kind"] != "barracks" or not owners.get(bi):
            continue
        door = b["meta"]["door"]
        dxw, dyw = b["x"] + door[0], b["y"] + door[1]
        for sx in (dxw + 1, dxw - 1):
            c = (sx, dyw)
            if cv.objs.get(c) in (BWALL, STONE_WALL, WALL) and c not in village.wall_torches:
                village.wall_torches[c] = "Sw"
                village.house_signs[c] = list(vg.BARRACKS_SIGN)
                village.barracks_sign = c
                break
    village.wall_torches.update({k: v for k, v in cv.torches.items() if k not in village.wall_torches})


# ── The castle district ──────────────────────────────────────────────────
# Compound coordinates (0..31 x 0..20); chunk-local = compound + (4, 2).
_OX, _OY = 4, 2


def _stamp_castle_district(rng: SeededRNG, rows, objects, cx, cy, info: CityInfo):
    cv = _Canvas(rows, objects)
    cv.fill(IX0, IY0, IX1, IY1, ".")
    village = VillageData(
        cx=cx, cy=cy, name=info.name, plaza=(19, 25), sign_tile=(13, 23),
        rect=(IX0, IY0, IX1, IY1), race="human", kind="city", city_id=info.city_id, district="castle")
    drng = rng.branch("decor")
    nrng = rng.branch("names")
    used: set = set()

    def C(x, y):                      # compound -> chunk
        return x + _OX, y + _OY

    def cput(x, y, ground=None, obj=None):
        cv.put(*C(x, y), ground, obj)

    def cfill(x0, y0, x1, y1, ground):
        cv.fill(*C(x0, y0), *C(x1, y1), ground)

    def cwall_rect(x0, y0, x1, y1):
        cv.wall_rect(*C(x0, y0), *C(x1, y1))

    def ctorch(x, y):
        cv.torch(*C(x, y))

    # streets round the compound, the south avenue + plaza in front of the gate
    _pave(cv, 1, 1, 3, IY1)
    _pave(cv, 36, 1, 38, IY1)
    _pave(cv, 1, 1, IX1, 1)
    _pave(cv, 1, 28, IX1, 28)
    _pave(cv, IX0, 24, IX1, 26)              # E-W avenue (3 wide)
    _pave(cv, 18, 23, 21, IY1)               # N-S avenue to the south district
    _plaza(cv, village, 19, 25, half_w=5, half_h=2, bell_dx=-3, flag=info.flag_symbol)

    # ── compound: grass courtyard, cobbles in front, the stone-floor carpet strip ──
    cfill(1, 1, 30, 19, ".")
    cfill(3, 18, 28, 19, STREET)
    red_o = fu.carpet_char("red", "O")
    # outer wall + gate + corner towers
    cwall_rect(0, 0, 31, 20)
    for x in range(14, 18):
        cput(x, 20, STREET if x in (14, 17) else red_o, None)
    for (x0, y0) in ((0, 0), (29, 0), (0, 18), (29, 18)):
        for x in range(x0, x0 + 3):
            for y in range(y0, y0 + 3):
                cv.wall(*C(x, y))
    for x in (7, 13, 18, 24):
        ctorch(x, 0)
    for x in (12, 19):
        ctorch(x, 20)
    # ── the keep ──
    cfill(6, 2, 25, 10, "O")
    cwall_rect(5, 1, 26, 11)
    for y in range(2, 11):                                   # partitions: hall | wings
        cv.wall(*C(11, y), STONE_WALL, "O")
        cv.wall(*C(20, y), STONE_WALL, "O")
    for (x, y) in ((11, 8), (20, 8)):
        cput(x, y, "O", CASTLE_DOOR)
        village.doors.append(C(x, y))
    for x in (15, 16):
        village.doors.append(C(x, 11))
    for y in range(3, 21):                  # the red carpet: throne -> keep door -> courtyard -> gate
        cput(15, y, red_o)
        cput(16, y, red_o)
    for x in (15, 16):                      # the keep's main doors stand ON the carpet.  They go in AFTER it:
        cput(x, 11, red_o, CASTLE_DOOR)     # cput() clears the tile's object, which used to erase them
    for x in (8, 13, 18, 23):
        ctorch(x, 1)
    # the city's flag: behind the thrones, either side of the keep's main doors, and either side of the
    # compound gate
    for (x, y) in ((14, 1), (17, 1), (14, 11), (17, 11), (13, 20), (18, 20)):
        cv.flag(*C(x, y), info.flag_symbol)
    for y in (4, 9):
        ctorch(5, y)
        ctorch(26, y)
    # throne hall: carpet strip (above), the two thrones, two long dining tables
    cput(15, 3, red_o, fu.THRONE_KING)
    cput(16, 3, red_o, fu.THRONE_QUEEN)
    # a low smooth-stone railing either side of the throne dais (dressed
    # stone for the royal keep, where a wooden fence would look out of place)
    cput(14, 3, "O", "Smf")
    cput(17, 3, "O", "Smf")
    for x in (12, 13, 14, 17, 18, 19):
        cput(x, 6, "O", fu.TABLE)
        cput(x, 5, "O", fu.CHAIR_BY_FACING["down"])
        cput(x, 7, "O", fu.CHAIR_BY_FACING["up"])
    # west wing: the royal chamber
    cfill(6, 2, 10, 10, "N")
    cput(7, 3, "N", BED)
    cput(9, 3, "N", BED)
    cput(6, 2, "N", CHEST)
    cput(10, 2, "N", CHEST)
    cput(6, 4, "N", "Bk")
    cput(10, 4, "N", "Bk")
    pur = fu.carpet_char("purple", "N")
    for x in range(7, 10):
        for y in range(6, 9):
            cput(x, y, pur)
    cput(8, 7, pur, fu.CLOTH_TABLE)
    cput(7, 7, pur, fu.CHAIR_BY_FACING["right"])
    cput(9, 7, pur, fu.CHAIR_BY_FACING["left"])
    # east wing: two nobles' rooms
    cfill(21, 2, 25, 10, "N")
    cput(22, 3, "N", BED)
    cput(24, 3, "N", BED)
    cput(21, 2, "N", CHEST)
    cput(25, 2, "N", CHEST)
    cput(25, 4, "N", "Bk")
    grn = fu.carpet_char("green", "N")
    for x in range(22, 25):
        for y in range(6, 9):
            cput(x, y, grn)
    cput(23, 7, grn, fu.TABLE)
    cput(22, 7, grn, fu.CHAIR_BY_FACING["right"])
    cput(24, 7, grn, fu.CHAIR_BY_FACING["left"])
    # courtyard: two barracks (4 guards), lamp posts, a few trees in the gardens
    placed = []
    bw, bh = _SIZES["barracks"]
    for (bx, by, ddx) in ((2, 19 - bh, 4), (22, 19 - bh, 3)):   # door row 18, on the cobbles
        tiles, meta = _make_building("barracks", ddx)
        decorate_template("barracks", bw, tiles, drng.choice(vg._RUG_COLORS))
        tiles = _restyle(tiles, wall=STONE_WALL, door=CASTLE_DOOR)
        cb = C(bx, by)
        b = {"kind": "barracks", "orig": "barracks", "side": "N", "x": cb[0], "y": cb[1], "w": bw, "h": bh,
             "tiles": tiles, "meta": meta, "slot": ""}
        for (dx, dy), (ground, obj) in tiles.items():
            cv.put(cb[0] + dx, cb[1] + dy, ground, obj)
        for (tdx, tdy) in meta["wall_torches"]:
            village.wall_torches[(cb[0] + tdx, cb[1] + tdy)] = TORCH
        village.doors.append((cb[0] + meta["door"][0], cb[1] + meta["door"][1]))
        placed.append(b)
    for (x, y) in ((13, 13), (18, 13), (13, 16), (18, 16)):
        cput(x, y, ".", BWALL)
        village.wall_torches[C(x, y)] = TORCH
    trng = rng.branch("trees")
    for (x0, y0, x1, y1) in ((1, 2, 4, 10), (27, 2, 30, 10), (11, 12, 14, 12), (17, 12, 20, 12)):
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                c = C(x, y)
                if cv.grid[c[1]][c[0]] == "." and c not in cv.objs and trng.random() < 0.18:
                    cv.objs[c] = "T"

    # ── people ──
    residents: list[VillagerSpec] = []
    kn, qn = human_name(nrng, used), human_name(nrng, used)
    residents.append(VillagerSpec("", "king", "King " + kn, C(7, 3), C(7, 4), C(15, 4), None, None))
    residents.append(VillagerSpec("", "queen", "Queen " + qn, C(9, 3), C(9, 4), C(16, 4), None, None))
    for bed in ((22, 3), (24, 3)):
        residents.append(VillagerSpec("", "noble", human_name(nrng, used), C(*bed), C(bed[0], bed[1] + 1), None, None, None))
    owners: dict[int, list[VillagerSpec]] = {}
    for bi, b in enumerate(placed):
        for bed in b["meta"]["beds"]:
            wb = (b["x"] + bed[0], b["y"] + bed[1])
            spec = VillagerSpec("", "guard", human_name(nrng, used), wb, (wb[0], wb[1] + 1), None, None, None)
            residents.append(spec)
            owners.setdefault(bi, []).append(spec)
    _validate_and_finish(cv, village, residents, cx, cy, placed, owners, start=(20, 25))
    village.patrol = [(13, 23), (25, 23), (25, 27), (13, 27), (19, 19), (19, 15), (8, 25), (31, 25)]
    return cv.rows(), cv.objs, village


# ── Entry point ──────────────────────────────────────────────────────────

def stamp_city_district(rng: SeededRNG, rows: list[str], objects: dict, cx: int, cy: int,
                        center: tuple[int, int], info: CityInfo):
    """Rewrite overworld chunk (cx, cy), one of the nine chunks of the city centred on `center`,
    into its district.  Returns (new_rows, new_objects, VillageData)."""
    dcx, dcy = cx - center[0], cy - center[1]
    role = district_role(dcx, dcy)
    if role == "castle":
        return _stamp_castle_district(rng, rows, objects, cx, cy, info)
    return _stamp_regular_district(rng, rows, objects, cx, cy, info, role, district_edges(dcx, dcy))