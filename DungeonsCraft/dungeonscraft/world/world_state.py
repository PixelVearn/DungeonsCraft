"""
world_state.py
--------------
Single source of truth for the infinite world.

Coordinate system
-----------------
  World tile  (wx, wy, wl) where wl = depth level (0=overworld, 1=dungeon, 2=deep)
  Chunk       (cx, cy)     — each chunk is CHUNK_W x CHUNK_H tiles
  Local tile  (lx, ly)     — tile within a chunk

3-D earth model
---------------
The world is a stack of layers, like the real earth:

  L=0 Overworld  chunk (cx, cy) covers world tiles cx*40 .. (cx+1)*40-1
  L=1 Dungeon    chunk (cx, cy) is directly *below* overworld (cx, cy)
  L=2 Deep       chunk (cx, cy) is directly below dungeon (cx, cy)

A down-stair at overworld tile (wx, wy) leads to dungeon tile (wx, wy, L=1).
The dungeon chunk is therefore cx = wx // CHUNK_W, cy = wy // CHUNK_H, and the
up-stair inside that chunk is placed at local (lx, ly) = (wx % CHUNK_W, wy % CHUNK_H).
This guarantees:
  • X and Y coords are identical above and below the stair.
  • Every down-stair connects to exactly one up-stair (no sharing).
  • Two overworld stairs in the same chunk each get their own up-stair at
    their own local position — they co-exist in the same dungeon chunk.

Mineshaft biome patches appear INSIDE dungeon levels as carved zones.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from dungeonscraft.worldgen.seed_generator import SeededRNG

CHUNK_W = 40

# ── World-level macro biomes ──────────────────────────────────────────
# Assigned per-chunk via a seeded Voronoi map.
# Chunks in the same biome region share consistent terrain rules.
WB_GRASS   = "grass"      # normal green world (default)
WB_DESERT  = "desert"     # sandy/arid — no lakes, sparse trees, sand tiles
WB_SEA_N   = "sea_N"      # open ocean covering this chunk, coast faces North
WB_SEA_S   = "sea_S"
WB_SEA_E   = "sea_E"
WB_SEA_W   = "sea_W"
WB_SEA_MID = "sea_mid"    # full-ocean chunk (no coast — deep interior sea)
WB_COAST_N = "coast_N"    # land chunk adjacent to sea on the North side
WB_COAST_S = "coast_S"
WB_COAST_E = "coast_E"
WB_COAST_W = "coast_W"

# Macro biome region size in chunks
BIOME_REGION_W = 4   # each region covers 4 chunks horizontally
BIOME_REGION_H = 3   # and 3 chunks vertically
CHUNK_H = 30

# Depth constants
DEPTH_OVERWORLD = 0
DEPTH_DUNGEON   = 1
DEPTH_DEEP      = 2
DEPTH_MINE      = 3   # biome patch only, not a full level
DEPTH_NETHER    = 4   # Netherfall: a separate dimension reached through a skull gate (see netherfall/)

_WALL_FOR_DEPTH = {
    DEPTH_OVERWORLD: "rock",
    DEPTH_DUNGEON:   "rock",
    DEPTH_DEEP:      "rock",  # primarily rock — _sprinkle_stone_patches adds occasional stone variety
    DEPTH_MINE:      "wood",
    DEPTH_NETHER:    "rock",   # drawn with the recoloured Netherfall sheet (dark nether rock)
}


def wall_type_for_depth(depth: int) -> str:
    return _WALL_FOR_DEPTH.get(depth, "rock")


@dataclass
class StairLink:
    """Maps an overworld stair position to its dungeon data."""
    overworld_wx: int
    overworld_wy: int
    cave_seed_tag: str          # unique tag used to branch the dungeon RNG


@dataclass
class ChunkData:
    rows: list[str]
    objects: dict[tuple[int, int], str] = field(default_factory=dict)
    monster_placements: list[tuple[str, int, int]] = field(default_factory=list)
    # Local (lx, ly) rail cells that should hold a rideable minecart when the
    # chunk is first loaded -- currently the default cart left in a mineshaft
    # (see worldgen/structures.carve_mineshaft).  Spawned once per chunk, the
    # same way monster_placements is, so breaking the cart is permanent.
    cart_placements: list[tuple[int, int]] = field(default_factory=list)
    # Torches mounted on a wall tile — kept fully separate from `objects`
    # so a wall and its torch can coexist at the same (x, y) and be
    # placed/broken independently. Free-standing torches (placed on open
    # ground, no wall underneath) still use `objects` as before; this
    # dict is ONLY for the wall-mounted case.
    wall_torches: dict[tuple[int, int], str] = field(default_factory=dict)
    # Elf village that occupies this (overworld) chunk, or None. A
    # village_generator.VillageData -- residents, beds, job sites, the plaza.
    # Not saved: it is rebuilt from the seed like everything else here.
    village: object | None = None


class WorldState:
    """
    Manages all generated chunks across all levels.

    Chunks are generated lazily on first access.
    The same (cx, cy, depth) always produces the same chunk (deterministic).
    """

    def __init__(self, root_rng: SeededRNG):
        self.root_rng = root_rng

        # Cache: (cx, cy, depth) → ChunkData
        self._chunks: dict[tuple[int, int, int], ChunkData] = {}

        # World biome map cache: (rx, ry) → macro-biome string
        # rx = cx // BIOME_REGION_W, ry = cy // BIOME_REGION_H
        self._biome_map: dict[tuple[int, int], str] = {}

        # Stair registry: overworld (wx, wy) → StairLink
        self._stair_links: dict[tuple[int, int], StairLink] = {}

        # Decides which overworld chunks hold an elf village (see village_generator).
        from dungeonscraft.worldgen.village_generator import VillagePlanner
        from dungeonscraft.worldgen.city_generator import CityPlanner
        # Human CITIES: 3 x 3 chunk blocks (see city_generator). No village may sit in or next to one.
        self.city_planner = CityPlanner(root_rng, self.get_chunk_biome)
        self.village_planner = VillagePlanner(root_rng, self.get_chunk_biome,
                                              exclude_fn=self.city_planner.near_city)

        # Current player world position
        self.player_wx: int = 4
        self.player_wy: int = 4
        self.player_depth: int = DEPTH_OVERWORLD

    # ------------------------------------------------------------------
    # Coordinate helpers
    # ------------------------------------------------------------------

    def world_to_chunk(self, wx: int, wy: int) -> tuple[int, int, int, int]:
        """Convert world tile (wx, wy) → (cx, cy, lx, ly)."""
        cx = wx // CHUNK_W
        cy = wy // CHUNK_H
        lx = wx % CHUNK_W
        ly = wy % CHUNK_H
        return cx, cy, lx, ly

    def chunk_to_world(self, cx: int, cy: int, lx: int = 0, ly: int = 0) -> tuple[int, int]:
        return cx * CHUNK_W + lx, cy * CHUNK_H + ly

    # ------------------------------------------------------------------
    # Chunk access
    # ------------------------------------------------------------------

    def get_chunk(self, cx: int, cy: int, depth: int) -> ChunkData:
        key = (cx, cy, depth)
        if key not in self._chunks:
            self._chunks[key] = self._generate_chunk(cx, cy, depth)
        return self._chunks[key]

    def has_chunk(self, cx: int, cy: int, depth: int) -> bool:
        """True if this chunk is already generated (no generation is triggered)."""
        return (cx, cy, depth) in self._chunks

    def get_village(self, cx: int, cy: int):
        """The VillageData for overworld chunk (cx, cy), or None if it has none.
        Cheap for non-village chunks: the planner answers without generating."""
        if not (self.village_planner.is_village_chunk(cx, cy)
                or self.city_planner.center_of(cx, cy) is not None):
            return None
        return self.get_chunk(cx, cy, DEPTH_OVERWORLD).village

    def get_stair_link(self, wx: int, wy: int) -> StairLink:
        key = (wx, wy)
        if key not in self._stair_links:
            self._stair_links[key] = StairLink(
                overworld_wx=wx,
                overworld_wy=wy,
                cave_seed_tag=f"cave_{wx}_{wy}",
            )
        return self._stair_links[key]

    def update_player_pos(self, wx: int, wy: int, depth: int):
        self.player_wx = wx
        self.player_wy = wy
        self.player_depth = depth

    def coords_display(self, wx_f: float = None, wy_f: float = None) -> str:
        def fmt(v, fallback):
            if v is None:
                return str(fallback)
            return str(int(v)) if v == int(v) else f"{v:.2f}"
        x = fmt(wx_f, self.player_wx)
        y = fmt(wy_f, self.player_wy)
        return f"X:{x}  L:{self.player_depth}  Y:{y}"

    # ------------------------------------------------------------------
    # Stair entry positions
    # ------------------------------------------------------------------

    def get_dungeon_entry_positions(self, cx: int, cy: int) -> list[tuple[int, int]]:
        """
        Return the local (lx, ly) positions of all overworld down-stairs
        in chunk (cx, cy).  These become the up-stair positions in the
        dungeon chunk directly below.

        The overworld chunk is generated first (always, because the player
        must walk over it before descending), so its stair objects are
        already in the chunk cache by the time this is called.
        """
        ow_chunk = self.get_chunk(cx, cy, DEPTH_OVERWORLD)
        positions = [
            (lx, ly)
            for (lx, ly), sym in ow_chunk.objects.items()
            if sym == "d"
        ]
        return positions

    # ------------------------------------------------------------------
    # Chunk generation
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # World biome map
    # ------------------------------------------------------------------

    def _get_region_biome(self, rx: int, ry: int) -> str:
        """
        Return the macro-biome for region (rx, ry).
        Uses a seeded Voronoi-like approach: scatter biome seeds across
        region space, each chunk region picks its nearest seed's biome.
        Biomes:
          - 50% GRASSLAND
          - 20% DESERT  (large arid zones)
          - 15% SEA     (ocean regions, 3-5 regions wide)
          -  5% COAST   (auto-derived from SEA borders)
        """
        if (rx, ry) in self._biome_map:
            return self._biome_map[(rx, ry)]

        rng = self.root_rng.branch(f"biome_region_{rx}_{ry}")

        # Sample ~20 seed points in a large neighbourhood and pick nearest
        seeds = []
        for sry in range(ry - 4, ry + 5):
            for srx in range(rx - 4, rx + 5):
                srng = self.root_rng.branch(f"biome_seed_{srx}_{sry}")
                # Each region has a fixed seed point (slightly offset)
                sx = srx + srng.uniform(-0.4, 0.4)
                sy = sry + srng.uniform(-0.4, 0.4)
                # Assign biome to this seed
                br = srng.uniform(0, 1)
                if br < 0.50:
                    biome = WB_GRASS
                elif br < 0.70:
                    biome = WB_DESERT
                else:
                    biome = "sea"   # resolved to directional below
                seeds.append((sx, sy, biome))

        # Find nearest seed
        best_dist = float("inf")
        best_biome = WB_GRASS
        for (sx, sy, biome) in seeds:
            d = (rx - sx)**2 + (ry - sy)**2
            if d < best_dist:
                best_dist = d
                best_biome = biome

        self._biome_map[(rx, ry)] = best_biome
        return best_biome

    def get_chunk_biome(self, cx: int, cy: int) -> str:
        """
        Return the world biome for chunk (cx, cy), resolving sea/coast
        directions based on neighbouring region biomes.
        """
        rx = cx // BIOME_REGION_W
        ry = cy // BIOME_REGION_H
        biome = self._get_region_biome(rx, ry)

        if biome == WB_GRASS or biome == WB_DESERT:
            # Check if this chunk is adjacent to a sea region → make it a coast
            n_biome = self._get_region_biome(rx,   ry - 1)
            s_biome = self._get_region_biome(rx,   ry + 1)
            e_biome = self._get_region_biome(rx + 1, ry)
            w_biome = self._get_region_biome(rx - 1, ry)

            # Only mark as coast if directly on the region edge facing the sea
            ry_local = cy % BIOME_REGION_H
            rx_local = cx % BIOME_REGION_W

            if n_biome == "sea" and ry_local == 0:
                return WB_COAST_N
            if s_biome == "sea" and ry_local == BIOME_REGION_H - 1:
                return WB_COAST_S
            if e_biome == "sea" and rx_local == BIOME_REGION_W - 1:
                return WB_COAST_E
            if w_biome == "sea" and rx_local == 0:
                return WB_COAST_W
            return biome

        if biome == "sea":
            # Determine which edge of the sea faces land
            n_biome = self._get_region_biome(rx,   ry - 1)
            s_biome = self._get_region_biome(rx,   ry + 1)
            e_biome = self._get_region_biome(rx + 1, ry)
            w_biome = self._get_region_biome(rx - 1, ry)
            ry_local = cy % BIOME_REGION_H
            rx_local = cx % BIOME_REGION_W

            land = {WB_GRASS, WB_DESERT}
            if n_biome in land and ry_local == 0:
                return WB_SEA_N   # land is to our north
            if s_biome in land and ry_local == BIOME_REGION_H - 1:
                return WB_SEA_S
            if e_biome in land and rx_local == BIOME_REGION_W - 1:
                return WB_SEA_E
            if w_biome in land and rx_local == 0:
                return WB_SEA_W
            return WB_SEA_MID   # deep ocean, no coast in this chunk

        return WB_GRASS   # fallback

    def _generate_chunk(self, cx: int, cy: int, depth: int) -> ChunkData:
        from dungeonscraft.worldgen.dungeon_generator import generate_dungeon_chunk, generate_deep_chunk

        rng = self.root_rng.branch(f"chunk_{cx}_{cy}_d{depth}")

        if depth == DEPTH_OVERWORLD:
            return self._gen_overworld_chunk(cx, cy, rng)

        elif depth == DEPTH_DUNGEON:
            # Pass overworld entry positions so up-stairs land at exactly
            # the same (lx, ly) as the down-stairs above.
            entry_positions = self.get_dungeon_entry_positions(cx, cy)
            return generate_dungeon_chunk(rng, cx, cy, CHUNK_W, CHUNK_H,
                                          entry_positions=entry_positions,
                                          world_seed=self.root_rng.seed)

        elif depth == DEPTH_DEEP:
            # Deep level: up-stairs go back to the dungeon chunk above.
            # Mirror the dungeon chunk's down-stair positions (if any).
            dun_chunk = self.get_chunk(cx, cy, DEPTH_DUNGEON)
            deep_entries = [
                (lx, ly)
                for (lx, ly), sym in dun_chunk.objects.items()
                if sym == "d"
            ]
            self._ensure_portal_anchors()
            return generate_deep_chunk(rng, cx, cy, CHUNK_W, CHUNK_H,
                                       entry_positions=deep_entries,
                                       world_seed=self.root_rng.seed)

        elif depth == DEPTH_NETHER:
            from dungeonscraft.netherfall.nether_gen import generate_nether_chunk
            return generate_nether_chunk(rng, cx, cy, CHUNK_W, CHUNK_H,
                                         world_seed=self.root_rng.seed)

        else:
            # Fallback
            rows = ["#" * CHUNK_W] + [("#" + "M" * (CHUNK_W - 2) + "#") for _ in range(CHUNK_H - 2)] + ["#" * CHUNK_W]
            return ChunkData(rows=rows, objects={}, monster_placements=[])

    def _ensure_portal_anchors(self) -> None:
        """Pick the 3 strongholds nearest the origin that REALLY built a skull gate (about 4 in 10
        stronghold attempts fail on their own), so a gate is always findable close to spawn."""
        from dungeonscraft.worldgen import dungeon_generator as dg
        seed = self.root_rng.seed
        if dg.has_portal_anchors(seed):
            return
        dg.set_portal_anchors(seed, ())             # guard against re-entry while probing
        found = []
        for (cx, cy) in dg.portal_candidates(seed):
            dun = self.get_chunk(cx, cy, DEPTH_DUNGEON)
            entries = [p for p, sym in dun.objects.items() if sym == "d"]
            probe = dg.generate_deep_chunk(self.root_rng.branch(f"chunk_{cx}_{cy}_d{DEPTH_DEEP}"), cx, cy,
                                           CHUNK_W, CHUNK_H, entry_positions=entries,
                                           world_seed=seed, force_portal=True)
            if any(("\u03a9" in row or "\u03a8" in row) for row in probe.rows):
                found.append((cx, cy))
                if len(found) >= dg.PORTAL_ANCHORS:
                    break
        dg.set_portal_anchors(seed, found)

    def _gen_overworld_chunk(self, cx: int, cy: int, rng: SeededRNG) -> ChunkData:
        from dungeonscraft.worldgen.map_generator import generate_outdoor_map
        from dungeonscraft.worldgen.world_generator import generate_world_layout

        chunk_biome = self.get_chunk_biome(cx, cy)
        rows, tree_objects = generate_outdoor_map(rng, CHUNK_W, CHUNK_H,
                                                  chunk_biome=chunk_biome)

        # Elf village? Rewrites a big part of the chunk (houses, roads, plaza, farm)
        # BEFORE the layout pass so nothing is generated on top of it.
        village = None
        if self.village_planner.is_village_chunk(cx, cy):
            from dungeonscraft.worldgen.village_generator import stamp_village
            rows, tree_objects, village = stamp_village(
                rng.branch("village"), rows, tree_objects, cx, cy,
                race=self.village_planner.race_of(cx, cy))
        elif self.city_planner.center_of(cx, cy) is not None:
            # One of the nine chunks (districts) of a human city.
            from dungeonscraft.worldgen.city_generator import stamp_city_district
            center = self.city_planner.center_of(cx, cy)
            rows, tree_objects, village = stamp_city_district(
                rng.branch("city"), rows, tree_objects, cx, cy, center, self.city_planner.info(*center))

        layout_rng = rng.branch("layout")
        layout = generate_world_layout(layout_rng, rows, existing_objects=tree_objects)

        if village is not None:
            # No dungeon stairs / wild monsters / stray objects inside the village.
            vx0, vy0, vx1, vy1 = village.rect

            def _in_village(x, y):
                return vx0 - 1 <= x <= vx1 + 1 and vy0 - 1 <= y <= vy1 + 1
            layout.dungeon_stair_tiles = [t for t in layout.dungeon_stair_tiles if not _in_village(*t)]
            layout.objects = {p: sym for p, sym in layout.objects.items() if not _in_village(*p)}
            layout.monster_placements = [m for m in layout.monster_placements
                                         if not _in_village(m[1], m[2])]

        objects = dict(layout.objects)
        for pos, sym in tree_objects.items():
            if pos not in objects:
                objects[pos] = sym

        # Mushrooms + flowers (grass chunks only). Uses its own RNG branch so
        # it never shifts any other generation, and stays out of villages.
        if chunk_biome == "grass":
            from dungeonscraft.world.plants import scatter_plants
            scatter_plants(rows, objects, rng.branch("plants"),
                           skip_rect=village.rect if village is not None else None)

        # Wild sugar cane along the water's edge (own RNG branch). Runs for
        # every overworld biome that can have fresh water -- it simply finds
        # no water-adjacent soil in a dry chunk. Villages stay clean.
        from dungeonscraft.world.plants import scatter_sugar_cane
        scatter_sugar_cane(rows, objects, rng.branch("sugar"),
                           skip_rect=village.rect if village is not None else None)

        # Rare lava pool, DESERT chunks only (never villages). Own RNG branch + runs after
        # everything else, so no other generation shifts. See lava_gen.py.
        if chunk_biome == "desert" and village is None:
            from dungeonscraft.worldgen.lava_gen import add_desert_lava
            add_desert_lava(rows, objects, rng.branch("lava"), layout.monster_placements)

        # Stamp dungeon stair objects and register each stair link
        for (sx, sy) in layout.dungeon_stair_tiles:
            wx, wy = self.chunk_to_world(cx, cy, sx, sy)
            self.get_stair_link(wx, wy)
            objects[(sx, sy)] = "d"

        # Remove monsters that landed on an object tile
        clean_placements = [
            (mtype, mx, my)
            for (mtype, mx, my) in layout.monster_placements
            if (mx, my) not in objects
        ]

        return ChunkData(
            rows=rows,
            objects=objects,
            monster_placements=clean_placements,
            wall_torches=dict(village.wall_torches) if village is not None else {},
            village=village,
        )