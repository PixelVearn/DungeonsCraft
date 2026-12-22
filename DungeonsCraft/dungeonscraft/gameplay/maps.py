"""
maps.py  --  explorer maps and buried treasure (the librarian sells them).

Two kinds of map, both unique items ("explorer_map_<id>", like a written book: the data lives in a
registry that is saved with the world, see game/save_manager.py):

  treasure    A chest is BURIED under one ordinary overworld tile a few chunks from where the map was
              bought.  The map marks that tile with an X.  Nothing is placed in the world until it is
              dug: dig the grass up (dirt), dig the dirt (a hole) and the chest is down there.
  stronghold  Marks a stronghold in the deep layer.  Strongholds lie directly below the overworld chunk
              they are in, so the X shows where to go down.  With a LOW chance (PORTAL_CHANCE) it is a
              stronghold whose vault holds the Cursed-Skull gate to Netherfall.

The librarian's trade table only holds the TEMPLATE items ("treasure_map" / "stronghold_map"); when a
trade goes through, issue() picks a real target and the player receives a unique map instead.

Coordinates: "visual" world tiles (wx, wy), 1 unit per tile, chunk (cx, cy) covering wx in
[cx*IW, cx*IW+IW) -- the same numbers the HUD shows -- plus the chunk-local (lx, ly) tile of
ChunkData.rows (1-based inside the border), which is what edits and objects are keyed by.
"""
from __future__ import annotations

import zlib

from dungeonscraft.worldgen.seed_generator import SeededRNG

PREFIX = "explorer_map_"

TEMPLATE_TREASURE = "treasure_map"       # what the trade table sells (replaced by a unique map)
TEMPLATE_STRONGHOLD = "stronghold_map"
TEMPLATES = (TEMPLATE_TREASURE, TEMPLATE_STRONGHOLD)

KIND_TREASURE = "treasure"
KIND_STRONGHOLD = "stronghold"
KIND_PORTAL = "portal"                   # a stronghold with a skull gate (shown as a plain stronghold map)

IW, IH = 38, 28                          # chunk interior, same constants as GamePanel's viewport

PORTAL_CHANCE = 0.12                     # a Stronghold Map leads to a PORTAL stronghold this often
TREASURE_MIN_CHUNKS, TREASURE_MAX_CHUNKS = 3, 8      # how far from the buyer the chest is buried
STRONGHOLD_MIN_CHUNKS, STRONGHOLD_MAX_CHUNKS = 2, 12

BURIED_LOOT = "ct"                       # object symbol of a buried treasure chest once it is dug up
_DIGGABLE = (".", "M")                   # grass / dirt: the ground a treasure may lie under

REGISTRY: dict[int, dict] = {}
BURIED: dict[tuple[int, int, int, int], int] = {}      # (cx, cy, lx, ly) -> map id
_next_id = 1


# ── coordinates ─────────────────────────────────────────────────────────────

def visual(cx: int, cy: int, lx: int, ly: int) -> tuple[int, int]:
    """Chunk + chunk-local tile -> visual world tile."""
    return cx * IW + (lx - 1), cy * IH + (ly - 1)


def chunk_local(wx: int, wy: int) -> tuple[int, int, int, int]:
    """Visual world tile -> (cx, cy, lx, ly)."""
    return wx // IW, wy // IH, wx % IW + 1, wy % IH + 1


# ── item names ──────────────────────────────────────────────────────────────

def is_map(name) -> bool:
    return isinstance(name, str) and name.startswith(PREFIX)


def is_template(name) -> bool:
    return name in TEMPLATES


def item_name(mid: int) -> str:
    return f"{PREFIX}{mid}"


def map_id(name: str) -> int | None:
    if not is_map(name):
        return None
    try:
        return int(name[len(PREFIX):])
    except ValueError:
        return None


def get(name: str) -> dict | None:
    mid = map_id(name)
    return REGISTRY.get(mid) if mid is not None else None


def title_for(kind: str) -> str:
    return "Treasure Map" if kind == KIND_TREASURE else "Stronghold Map"


def display_name(name: str) -> str:
    m = get(name)
    if m is None:
        return "Faded Map"
    return title_for(m["kind"]) + (" (done)" if m.get("found") else "")


def use_hint(name: str) -> str:
    return "RMB: Unroll the map"


# ── registry ────────────────────────────────────────────────────────────────

def clear() -> None:
    global _next_id
    REGISTRY.clear()
    BURIED.clear()
    _next_id = 1


def serialize() -> dict:
    return {
        "next_id": _next_id,
        "maps": {str(i): dict(m) for i, m in REGISTRY.items()},
        "buried": [[cx, cy, lx, ly, mid] for (cx, cy, lx, ly), mid in BURIED.items()],
    }


def load(data) -> None:
    """Replace everything with saved data. Missing / garbled data = no maps (never raises)."""
    global _next_id
    clear()
    if not isinstance(data, dict):
        return
    try:
        for k, m in (data.get("maps") or {}).items():
            REGISTRY[int(k)] = {
                "kind": str(m["kind"]), "cx": int(m["cx"]), "cy": int(m["cy"]),
                "lx": int(m["lx"]), "ly": int(m["ly"]), "wx": int(m["wx"]), "wy": int(m["wy"]),
                "ox": int(m.get("ox", m["wx"])), "oy": int(m.get("oy", m["wy"])),
                "found": bool(m.get("found", False)),
            }
        for cx, cy, lx, ly, mid in data.get("buried") or []:
            BURIED[(int(cx), int(cy), int(lx), int(ly))] = int(mid)
        _next_id = max(int(data.get("next_id", 1)), max(REGISTRY, default=0) + 1)
    except (KeyError, TypeError, ValueError):
        clear()


def _create(kind: str, cx: int, cy: int, lx: int, ly: int, origin: tuple[int, int]) -> str:
    global _next_id
    mid = _next_id
    _next_id += 1
    wx, wy = visual(cx, cy, lx, ly)
    REGISTRY[mid] = {"kind": kind, "cx": cx, "cy": cy, "lx": lx, "ly": ly, "wx": wx, "wy": wy,
                     "ox": int(origin[0]), "oy": int(origin[1]), "found": False}
    if kind == KIND_TREASURE:
        BURIED[(cx, cy, lx, ly)] = mid
    return item_name(mid)


# ── buried treasure ─────────────────────────────────────────────────────────

def buried_at(cx: int, cy: int, lx: int, ly: int) -> int | None:
    return BURIED.get((cx, cy, lx, ly))


def unbury(cx: int, cy: int, lx: int, ly: int) -> int | None:
    """The chest at this tile was dug up: forget the buried spot, mark its map as done."""
    mid = BURIED.pop((cx, cy, lx, ly), None)
    if mid is not None and mid in REGISTRY:
        REGISTRY[mid]["found"] = True
    return mid


# ── choosing a target ───────────────────────────────────────────────────────

def _rng(world_seed: int, kind: str, mid: int) -> SeededRNG:
    return SeededRNG(zlib.crc32(f"map|{world_seed}|{kind}|{mid}".encode()) & 0xFFFFFFFF)


def _ring(ocx: int, ocy: int, lo: int, hi: int) -> list[tuple[int, int]]:
    return [(ocx + dx, ocy + dy) for dy in range(-hi, hi + 1) for dx in range(-hi, hi + 1)
            if lo <= max(abs(dx), abs(dy)) <= hi]


def _treasure_tile(chunk, rng: SeededRNG, avoid: set) -> tuple[int, int] | None:
    """A tile of this overworld chunk fit to bury a chest under: plain grass / dirt with nothing
    (tree, rock, water, wall, building) on it or right next to it."""
    rows, objs = chunk.rows, chunk.objects
    spots = []
    for ly in range(4, IH - 2):
        for lx in range(4, IW - 2):
            if rows[ly][lx] not in _DIGGABLE:
                continue
            ok = True
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    x, y = lx + dx, ly + dy
                    if rows[y][x] not in _DIGGABLE or (x, y) in objs or (x, y) in chunk.wall_torches:
                        ok = False
            if ok and (lx, ly) not in avoid:
                spots.append((lx, ly))
    return rng.choice(spots) if spots else None


def pick_treasure(ws, rng: SeededRNG, origin_wx: int, origin_wy: int):
    """(cx, cy, lx, ly) of a buried-treasure tile a few chunks away, or None."""
    ocx, ocy = origin_wx // IW, origin_wy // IH
    cands = _ring(ocx, ocy, TREASURE_MIN_CHUNKS, TREASURE_MAX_CHUNKS)
    rng.shuffle(cands)
    taken = {(c[0], c[1]): (c[2], c[3]) for c in BURIED}
    tries = 0
    for cx, cy in cands:
        if ws.get_chunk_biome(cx, cy).startswith(("sea", "desert")):
            continue
        if ws.village_planner.is_village_chunk(cx, cy) or ws.city_planner.center_of(cx, cy) is not None:
            continue
        chunk = ws.get_chunk(cx, cy, 0)
        tries += 1
        avoid = {taken[(cx, cy)]} if (cx, cy) in taken else set()
        spot = _treasure_tile(chunk, rng, avoid)
        if spot is not None:
            return cx, cy, spot[0], spot[1]
        if tries >= 14:
            break
    return None


_PORTAL_GLYPHS = ("\u03a9", "\u03a8")        # skull-gate frame tiles (empty / holding a skull)


def _stronghold_marker(chunk) -> tuple[bool, tuple[int, int] | None]:
    """(is_portal_stronghold, tile to mark) of a deep chunk, or (False, None) if no stronghold was built."""
    for ly, row in enumerate(chunk.rows):
        for g in _PORTAL_GLYPHS:
            lx = row.find(g)
            if lx >= 0:
                return True, (lx, ly)
    chests = sorted(p for p, s in chunk.objects.items() if s == "cs")
    return (False, chests[0]) if chests else (False, None)


def pick_stronghold(ws, rng: SeededRNG, origin_wx: int, origin_wy: int, portal: bool):
    """(cx, cy, lx, ly) of a stronghold in the deep layer (one with a skull gate if `portal`)."""
    from dungeonscraft.worldgen import dungeon_generator as dg
    seed = ws.root_rng.seed
    ocx, ocy = origin_wx // IW, origin_wy // IH
    cands = [c for c in _ring(ocx, ocy, STRONGHOLD_MIN_CHUNKS, STRONGHOLD_MAX_CHUNKS)
             if dg._structure_slot(c[0], c[1], seed, dg._SALT_STRONGHOLD, dg.STRONGHOLD_SPACING)]
    cands.sort(key=lambda c: (max(abs(c[0] - ocx), abs(c[1] - ocy)), c))
    good = []
    for cx, cy in cands:
        if portal and not dg.is_portal_stronghold(cx, cy, seed):
            continue
        is_portal, spot = _stronghold_marker(ws.get_chunk(cx, cy, 2))
        if spot is None or is_portal != portal:
            continue
        good.append((cx, cy, spot[0], spot[1]))
        if len(good) >= 3:
            break
    return rng.choice(good) if good else None


def issue(ws, template: str, origin_wx: int, origin_wy: int) -> str | None:
    """Turn a template into a unique map with a real target.  None = nothing worth mapping nearby
    (the trade is then refused before the player pays anything)."""
    seed = ws.root_rng.seed
    rng = _rng(seed, template, _next_id)
    origin = (origin_wx, origin_wy)
    if template == TEMPLATE_TREASURE:
        spot = pick_treasure(ws, rng, origin_wx, origin_wy)
        return None if spot is None else _create(KIND_TREASURE, *spot, origin)
    if template == TEMPLATE_STRONGHOLD:
        for portal in ((True, False) if rng.random() < PORTAL_CHANCE else (False, True)):
            spot = pick_stronghold(ws, rng, origin_wx, origin_wy, portal)
            if spot is not None:
                return _create(KIND_PORTAL if portal else KIND_STRONGHOLD, *spot, origin)
    return None
