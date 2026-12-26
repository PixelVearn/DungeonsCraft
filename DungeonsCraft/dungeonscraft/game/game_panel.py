"""
game_panel.py — DungeonsCraft
Infinite seamless world. Three bugs fixed:
  1. No chunk border lines — strip chunk borders when stitching
  2. No camera vibration — transition only when crossing chunk center, with cooldown
  3. Every stair leads to its own unique dungeon — keyed by world (wx,wy)
"""

from pathlib import Path
import math
import random
import time
import pygame

from dungeonscraft.entities.asset_setter import spawn_entities_from_layout, create_player
from dungeonscraft.core.camera import Camera
from dungeonscraft.core.spatial import window_items
from dungeonscraft.core.profiler import FrameProfiler, NULL_PROFILER
from dungeonscraft.core.key_handler    import KeyHandler
from dungeonscraft.core.input_manager  import InputManager
from dungeonscraft.ui.debug_overlay  import DebugOverlay
from dungeonscraft.world.object_registry import ObjectRegistry, RAIL_SYMBOLS
from dungeonscraft.world.breakables import (break_kind_for_symbol, BREAKABLE_HP, BREAK_DROPS,
                        is_ore_kind, can_mine_ore, is_station_kind, can_break_station,
                        is_floor_kind, can_dig_floor, is_wall_kind, can_break_wall,
                        mining_speed_multiplier, TOOL_DURABILITY, cobweb_drop,
                        HELD_TORCH_DURATION_SECONDS, BREAK_PROGRESS_RESET_MS)
from dungeonscraft.rendering.particles import ParticleSystem, FireParticleSystem
from dungeonscraft.world.plants import (is_plant_item, can_plant, PLANT_ITEM_TO_SYMBOL,
                    try_spread_mushroom, MUSHROOM_SPREAD_INTERVAL_S)
from dungeonscraft.gameplay.item_drops import ItemDropSystem
from dungeonscraft.entities.monster_registry import MONSTER_CLASSES
from dungeonscraft.entities.monster import PLAYER as PLAYER_TARGET, Monster
from dungeonscraft.rendering.lighting import DayNightClock, LightingSystem, LightKind
from dungeonscraft.gameplay.village_manager import VillageManager      # elf villages + villager trading
from dungeonscraft.ui.trade_ui import TradePanel
from dungeonscraft.ui.standing_ui import StandingPanel           # village-standing page (V)
from dungeonscraft.worldgen.seed_manager import SeedManager
from dungeonscraft.rendering.shadow import draw_shadow
from dungeonscraft.rendering import shadow as _shadow_mod
from dungeonscraft.rendering import combat_fx            # aim arrow + swing arcs (free-aim combat)
from dungeonscraft.core import combat                    # 360 degree aim / swing geometry
from dungeonscraft.core import skin as _skin_mod              # player skin colours (Player Skin screen)
from dungeonscraft.audio.sound_manager import SoundManager
from dungeonscraft.rendering.tileset import TileSet
from dungeonscraft.ui.ui import UI, CRAFT_TABLE_SIZE, CRAFT_ANVIL_SIZE, ITEM_NAMES, CHEST_ROWS, CHEST_COLS
from dungeonscraft.ui.enchant_ui import EnchantUI
from dungeonscraft.ui.book_ui import BookUI              # open-book screen (write at a lectern, read anywhere)
from dungeonscraft.gameplay import books                 # written-book registry
from dungeonscraft.gameplay import maps                  # explorer maps + buried treasure
from dungeonscraft.core import clipboard
from dungeonscraft.gameplay import magic
from dungeonscraft.ui.map_ui import MapUI                # the unrolled-map screen
from dungeonscraft.world.world_map import WorldMap
from dungeonscraft.world import doors as door_symbols
from dungeonscraft.world.world_state import (WorldState, CHUNK_W, CHUNK_H,
                         DEPTH_OVERWORLD, DEPTH_DUNGEON, DEPTH_DEEP, DEPTH_NETHER,
                         wall_type_for_depth)
from dungeonscraft.netherfall.dimension import NetherfallMixin   # Netherfall: second dimension, Vearn, skull gate
from dungeonscraft.netherfall import constants as NF
from dungeonscraft.netherfall import floors as nf_floors      # Netherfall's own ground blocks (netherrack, nylium...)
from dungeonscraft.worldgen.seed_generator import SeededRNG
from dungeonscraft.gameplay import anvil_repair
from dungeonscraft.liquids import water
from dungeonscraft.liquids import lava
from dungeonscraft.liquids import swim
from dungeonscraft.world import wheat_look
from dungeonscraft.world import furniture
from dungeonscraft.world import flags as wall_flags
from dungeonscraft.world import composting
from dungeonscraft.liquids import fragile as lava_fragile   # which objects water / lava wipe away
from dungeonscraft.gameplay import crafting
from dungeonscraft.gameplay import animal_breeding   # wheat magnet + sheep / cow / chicken breeding
from dungeonscraft.gameplay import ranged             # bow + thrown egg rules (see gameplay/ranged.py)
from dungeonscraft.gameplay import minecart_rules     # minecart movement along the rails
from dungeonscraft.entities.projectile import Projectile   # arrows and thrown eggs in flight
from dungeonscraft.entities import pathfinding
from dungeonscraft.gameplay import slot_rules

# Drop-item key repeat timing (holding it keeps dropping, like a held mouse
# button in most games) — a slightly longer pause before the FIRST repeat,
# then a faster steady interval, matching typical key-repeat feel.
DROP_REPEAT_INITIAL_DELAY = 0.4
DROP_REPEAT_INTERVAL      = 0.15

# Grass spread (Minecraft-style: dirt next to grass slowly turns to
# grass on its own). Deliberately slow — a long interval between ticks,
# only a handful of candidate tiles considered each time, and most of
# those still fail their own roll — so it reads as gradual creep over
# real playtime, not a visible wave the moment the timer fires.
GRASS_SPREAD_INTERVAL      = 20.0  # seconds between spread attempts (was 5.0)
GRASS_SPREAD_MAX_PER_TICK  = 3     # candidate dirt tiles sampled per attempt (was 6)
GRASS_SPREAD_CHANCE        = 0.08  # chance EACH sampled candidate actually converts (was 0.15)

# A planted sapling becomes a full tree after this many real seconds of
# play (only ticks while the overworld is loaded and unpaused — same
# gating as grass spread). ~15 minutes: slow enough to feel like actual
# growth, not instant, but well short of demanding an idle wait.
# Now 15 real minutes (was 3): slower than wheat (10 min), since a tree is
# a bigger, longer-term resource than a crop.
SAPLING_GROW_SECONDS = 900.0
# Wheat: planted -> growing little -> growing medium -> fully grown, a quarter of this per stage
# (see _tick_sapling_growth).
WHEAT_GROW_SECONDS = 600.0   # 10 real minutes on watered farmland (was ~3.3); dry soil is 0.4x speed
WHEAT_STAGES = ("Wh1", "Wh2", "Wh3", "Wh4")  # object symbols, young -> ripe (last = fully grown)
# Sugar cane: small -> tall.  Grows on grass/dirt/sand that touches water, overworld only.
SUGAR_STAGES = ("Sc1", "Sc2")
SUGAR_GROW_SECONDS = 300.0   # 5 real minutes per stalk
SUGAR_SOIL = (".", "M", "x")  # grass / dirt / sand, like Minecraft
FARMLAND = ("f", "w")                      # tile chars: dry farmland, farmland with water nearby
# Markers stored in _chunk_tile_cache for water / lava poured on bare FLOOR ("open" sources).
# They must NOT collide with a real tile char: "w" is watered farmland, and reusing it made
# every watered farm tile turn into water when the chunk was reloaded.
# An open WATER marker also remembers the floor it was poured onto: "<" + that tile char
# (e.g. "<." = water over grass), so scooping the source back up restores the grass/sand/etc.
# instead of always leaving dirt. Old saves' bare "<" still loads (falls back to dirt).
OPEN_WATER_MARK = "<"
OPEN_LAVA_MARK  = "a"
FARMLAND_TICK_S = 1.0                      # how often farmland re-checks its water
FARMLAND_WATER_RANGE = 4                   # Minecraft: water within 4 tiles hydrates farmland
FARMLAND_DRY_REVERT_CHANCE = 1.0 / 90.0    # per tick: dry farmland with NO crop turns back to dirt
CROP_DRY_GROWTH = 0.4                      # crops on dry farmland grow at this fraction of the speed

# ── Chunk viewport ────────────────────────────────────────────────────────
# We load a 3×3 grid of chunks and stitch them together into one big map.
# The player always spawns in the center chunk.
# When they walk into an adjacent chunk we slide the viewport.
LOAD_RADIUS = 1   # gives 3×3 chunks

# Transition margin: how close to the inner edge of the center chunk (in tiles)
# before we shift the viewport. Keep this well inside one chunk so we never
# retrigger immediately after shifting.
# Transition uses tile-based check — no margin constant needed


class GamePanel(NetherfallMixin):
    profiler = NULL_PROFILER      # a real FrameProfiler is created in __init__

    # Every item name that can be placed into the world via RMB (sandbox
    # mode). Single source of truth — referenced by the RMB dispatch
    # whitelist, _can_place_at()'s general-case fallback, and the
    # placement-preview highlight (_draw_placement_highlight), so all
    # three always agree on "is this even a placeable item" without
    # three separately-typed copies that could drift out of sync.
    # NOTE: "wood" (the log item) is deliberately NOT placeable -- it used to
    # spawn a tree. Trees are grown from "sapling" only.
    PLACEABLE_ITEMS = frozenset((
        "rock", "stone", "smooth_stone", "obsidian", "wood_block", "crimson_wall", "nether_rock", "fortress_wall", "smooth_nether_rock", "smooth_nether_fence", "rail",
    *nf_floors.KIND_ITEMS,
        "crafting_table", "furnace", "anvil", "enchanting_table", "chest", "torch",
        "door", "crimson_door", "fortress_door", "dungeon_door", "wood_floor", "stone_floor",
        "grass", "sand", "dirt", "sapling", "wheat_seeds", "fence", "stone_fence",
        "smooth_stone_fence", "crimson_fence", "fortress_fence", "lever", "campfire", "bed",
        "sign", "cauldron", "composter", "lectern", "bell",
        "bookshelf", "sugar_cane", "cobweb",
        # tables, chairs, thrones, carpets (see world/furniture.py)
        *furniture.ALL_ITEMS,
        # wall flags: hung on walls only, taken from the cities' walls (see world/flags.py)
        *wall_flags.ALL_ITEMS,
        # mushrooms + flowers (see plants.py)
        "mushroom_brown", "mushroom_red", "flower_dandelion",
        "flower_marigold", "flower_cornflower", "flower_poppy",
    ))

    def __init__(self, project_dir: Path,
                 screen: pygame.Surface | None = None,
                 settings=None,
                 save_manager=None,
                 clock: pygame.time.Clock | None = None):
        self.project_dir = project_dir
        pygame.init()

        # ── Settings ──────────────────────────────────────────────────
        if settings is None:
            from dungeonscraft.core.settings_manager import SettingsManager
            settings = SettingsManager(project_dir)
        self.settings = settings

        # ── Save manager ──────────────────────────────────────────────
        if save_manager is None:
            from dungeonscraft.game.save_manager import SaveManager
            save_manager = SaveManager(project_dir)
        self.save_manager = save_manager

        base_tile = 16
        self.base_tile = base_tile   # kept for apply_display_scale — see there
        self.display_scale = settings.display_scale
        self.tile_size = base_tile * self.display_scale

        self.screen_w = self.tile_size * 20
        self.screen_h = self.tile_size * 14

        if screen is not None:
            self.screen = screen
        else:
            flags = pygame.FULLSCREEN if settings.fullscreen else 0
            self.screen = pygame.display.set_mode(
                (self.screen_w, self.screen_h), flags)
        pygame.display.set_caption("DungeonsCraft")

        self.clock = clock if clock is not None else pygame.time.Clock()
        self.profiler = FrameProfiler()   # frame-time breakdown, shown in the F3 overlay
        self.ui = UI(tiles_dir=project_dir / "assets" / "tiles")

        # ── VILLAGES: elf villages, villager schedules/reputation and the trading
        # window. The manager owns all persistent villager state (saved with the
        # game); villagers themselves are ordinary VillagerElf entries in
        # self.monsters that it spawns/retires as villages enter/leave the viewport.
        self.villages = VillageManager(self)
        self.trade_open: bool = False
        self._trade_villager = None
        self.trade_panel = TradePanel(self)
        # Village-standing page (V): how each village you've been to sees you. Modal like the
        # trade window -- the world keeps running while it is open (only the pause menu freezes it).
        self.standing_open: bool = False
        self.standing_panel = StandingPanel(self)

        self.map_dir = project_dir / "saves" / "maps"
        self.map_dir.mkdir(parents=True, exist_ok=True)

        self.tileset = TileSet(project_dir / "assets" / "tiles", self.display_scale)
        self.object_registry = ObjectRegistry(project_dir, self.display_scale)
        self._nf_init()      # Netherfall state (see netherfall/dimension.py)

        self.seed_manager = SeedManager(project_dir)
        self.seed_manager.load_or_create_seed()

        self.sound = SoundManager(project_dir / "assets" / "sound",
                                    music_volume=settings.music_volume,
                                    sfx_volume=settings.sfx_volume)
        # NOTE: no play_music() here. Starting the overworld track at construction made
        # BlueBoyAdventure blip for a split second before the main menu's own theme took over
        # (the menu starts it later). main.py starts the right zone track once a game is chosen.

        self.camera = Camera(self.screen_w, self.screen_h)

        # ── Game state ────────────────────────────────────────────────
        self.game_over = False
        self.paused = False
        self._respawn_btn_rect = None
        self._world_name: str = ""   # Minecraft-style world name
        self._gameover_sfx_played = False
        self._death_drops_spawned = False   # guards _drop_inventory_on_death — see its docstring
        self._current_slot: int = 0            # which save slot this session uses
        self._save_toast_text: str | None = None
        self._save_toast_timer: float = 0.0    # counts down; toast shown while > 0
        self.inventory_open  = False
        # Stable WORLD tile coords (see _local_to_world/_world_to_local)
        # of the player's bed, or None if no bed has been slept in /
        # interacted with yet — see _interact_bed and
        # respawn_after_death. Overworld-only; see _interact_bed's
        # docstring for why.
        self.player_spawn_point: tuple[int, int, int] | None = None
        # Bed sleep: fast-forwarding _playtime smoothly to morning
        # rather than snapping it instantly — see _enter_sleep /
        # _tick_sleep_transition. Snapping used to cause a real bug
        # (not just a visual one): anything that stores a _playtime
        # snapshot and later compares against it (_lever_toggle_time is
        # one) would see a sudden multi-hundred-second gap the instant
        # you slept, since the jump could be most of DAY_LENGTH_SECONDS
        # in a single frame. A smooth fast-forward — still much faster
        # than real time, just not instant — never produces that kind
        # of one-frame discontinuity for anything reading _playtime.
        self.SLEEP_TRANSITION_REAL_SECONDS = 2.5
        self._sleep_transition_active = False
        self._sleep_transition_start_playtime = 0.0
        self._sleep_transition_target_playtime = 0.0
        self._sleep_transition_t = 0.0

        # ── "You may not rest now, there are monsters nearby" ────────
        # Same rule as vanilla Minecraft (a live hostile mob within a
        # handful of tiles of the bed blocks sleep outright), simplified
        # from Minecraft's separate 8-tile-horizontal/5-tile-vertical box
        # to one flat tile-radius check since this is a top-down game with
        # no vertical axis to split out. Checked once, in _interact_bed,
        # BEFORE _enter_sleep is ever called — a monster wandering into
        # range mid-sleep does NOT retroactively wake the player up or
        # interrupt anything already in progress (see _handle_sleep_click /
        # _tick_sleep_transition), same as vanilla only gates the initial
        # attempt to lie down, not the whole night.
        self.SLEEP_MONSTER_SAFE_RADIUS_TILES = 8.0

        # Chance (per tree break, one roll) that an apple drops alongside
        # the normal wood/sapling drops — see the "tree" branch in
        # _hit_breakable_objects for why this is one flat per-tree roll
        # rather than mirroring Minecraft's per-leaf-block rate. Set to
        # ~1/3 of tree breaks per the user's own call — noticeably more
        # generous than vanilla's per-leaf odds, since a single-object
        # tree here needs one roll to feel worthwhile instead of the
        # dozens Minecraft gets from individual leaf blocks.
        self.TREE_APPLE_DROP_CHANCE = 0.35
        # Swinging a hoe at a grass tile: chance that one swing shakes a wheat seed loose.
        self.GRASS_SEED_CHANCE = 0.2
        self._farm_t = 0.0          # countdown to the next farmland hydration check

        # Sign text editor limits — matches real Minecraft's original,
        # simplest sign limit exactly (4 lines, 15 characters each; later
        # Minecraft versions switched to a pixel-width-based limit instead
        # of a flat character count, but a flat count is the only
        # sensible choice here since this game's bitmap font doesn't
        # expose per-glyph pixel widths the way Minecraft's font renderer
        # does).
        self.SIGN_MAX_LINES = 4
        self.SIGN_MAX_LINE_CHARS = 15

        # How long the recipe-unlock toast stays visible once shown —
        # real Minecraft doesn't publish an exact number for this
        # (community reports cluster around ~5s; the wiki's own toast
        # article only says accessibility settings let a player adjust
        # toast duration generally, without giving the default), so
        # this is a reasonable estimate rather than a confirmed value.
        # Restarted (not accumulated) by _queue_recipe_toast each time
        # a NEW recipe gets added to the cycle queue, so a fresh unlock
        # arriving while a toast is already showing gets its own full
        # RECIPE_TOAST_SECONDS from that point, not whatever time was
        # left on the original toast.
        self.RECIPE_TOAST_SECONDS = 5.0
        # How long each icon in the toast's cycle is shown before
        # advancing to the next one when multiple recipes unlocked
        # together — the wiki's exact phrase is "cycles through the
        # inventory icons... until it disappears", without a specific
        # per-icon duration, so this is chosen to comfortably fit
        # several icons within RECIPE_TOAST_SECONDS rather than sourced
        # from a confirmed number.
        self.RECIPE_TOAST_ICON_SECONDS = 1.2

        # ── The player's own carried-item state (hotbar, main grid,
        # equipped armor/off-hand, basic 2x2 craft grid, drag state) —
        # see inventory.py's module docstring for the full design and
        # why chest/station/furnace state is NOT included here. gp.
        # _slots / gp.equipped / gp.inventory stay readable/writable as
        # before via forwarding properties (see "Inventory forwarding"
        # further down this file) — save_manager.py, key_handler.py,
        # and debug_overlay.py all read/write those names directly and
        # none of them needed to change for this.
        from dungeonscraft.gameplay.inventory import Inventory
        self.inv_system = Inventory(
            ui=self.ui,
            screen_size_fn=lambda: (self.screen.get_width(), self.screen.get_height()),
            toss_callback=self._toss_item_in_front,
            # _check_recipe_unlocks only takes item_name (count doesn't
            # affect whether a recipe unlocks — possessing 1 vs 50 of
            # something is the same trigger), but on_item_crafted is
            # called as (name, count) everywhere in inventory.py, same
            # shape as toss_callback right above — this lambda just
            # discards the count rather than changing
            # _check_recipe_unlocks's own signature, which is also
            # called elsewhere (from _add_item) with just a name.
            on_item_crafted=lambda name, count: self._check_recipe_unlocks(name),
            on_offhand_removed=self._on_offhand_torch_removed,
            on_offhand_equipped=self._on_offhand_torch_equipped,
            is_slot_locked=self._is_torch_slot_locked,
            on_item_relocated=self._on_torch_relocated,
            on_slots_swapped=self._on_torch_slots_swapped,
            get_tracked_seconds=self._torch_tracked_seconds,
            on_armor_removed=self._on_armor_removed,
            on_armor_equipped=self._on_armor_equipped,
            take_tracked_uses=self._take_cursor_wear,
        )
        self._drop_repeat_timer: float = 0.0   # counts down while drop-item key is held
        self._grass_spread_timer: float = 0.0  # counts UP toward GRASS_SPREAD_INTERVAL
        self._despawn_tick = 0.0   # Minecraft-style periodic despawn timer

        # ── Sandbox: break/place objects ──────────────────────────────────
        # Per-tile remaining HP for breakable objects (trees, walls, rails).
        # Keyed by stable (world_x, world_y, depth) coord via _wkey() —
        # NOT the raw local (tx, ty) the render loop/mouse click hand
        # you, which only stays valid until the next chunk-viewport
        # shift. An entry only exists while an object at that tile has
        # taken at least one hit; it's removed once the object breaks
        # (or if the object itself is gone for any reason).
        self._object_hp: dict[tuple[int, int, int], float] = {}
        # wkey -> pygame ticks of the last hit; damage heals if you stop
        # mining for BREAK_PROGRESS_RESET_MS (not saved - a loaded world
        # starts with every block healed back, like Minecraft).
        self._object_hit_ms: dict[tuple[int, int, int], int] = {}
        self.particles = ParticleSystem(scale=self.display_scale)
        self.fire_particles = FireParticleSystem(scale=self.display_scale)
        # Day/night darkness + light-source rendering. Deliberately NOT
        # reconstructed in the rescale block below (unlike particles/
        # fire_particles) — it takes tile_size fresh on every draw()
        # call rather than baking scale in at construction time, so a
        # display-scale change just produces a new, correctly-sized
        # cache entry on its own (see lighting.py's stamp cache) with
        # no reconstruction needed.
        self.lighting = LightingSystem()
        self.lighting.prewarm(self.tile_size)
        self.item_drops = ItemDropSystem()
        self._drop_anchor = (0, 0)   # the (_cx, _cy) every drop's local position is measured from
        # Save-file-loaded drops waiting for their OWN depth's viewport
        # to actually load before they can be placed at a correct local
        # position — see _materialize_pending_drops for why this can't
        # just happen immediately for every depth at once. dict[depth]
        # -> list of {item_name, count, wx, wy, frac_x, frac_y} dicts.
        # Empty outside of "a save was just loaded" — SaveManager is the
        # only thing that ever populates it.
        self._pending_drop_spawns: dict[int, list[dict]] = {}
        # Tiles that are valid to place a block on: open floor, plus a dug
        # hole "H" (an object placed over a hole first fills/hides the hole
        # with the base ground — see _place_block_inner), and not already
        # occupied by another object.
        # (a carpet is a floor too: chairs, tables, beds... can stand on one)
        self._sandbox_placeable_floor = {".", "M", "N", "O", "9", "x", "H"} | set(furniture.CARPET_CHARS) | set(nf_floors.CHARS)

        # ── Chest inventory ──────────────────────────────────────────────
        # When the player opens a chest, we load/generate its 27-slot
        # inventory here and show the split-screen UI.
        self.chest_open: bool = False
        self._open_chest_tile: tuple[int, int] | None = None
        self._open_chest_symbol: str | None = None   # which closed variant ('c'/'cm'/'cs') to restore on close
        self._chest_slots: list = []   # 27-slot list, (name,count)|None
        self._chest_container: str = "chest"   # "chest" | "bookshelf" (see _open_bookshelf)
        self._bookshelf_inv_cache: dict = {}   # ("bookshelf_inv", wx, wy, depth) -> 6 slots

        # ── Furnace smelting ─────────────────────────────────────────────
        # Per-furnace-tile state. Keyed by the STABLE (world_x, world_y,
        # depth) key from _wkey() — never the raw local (tx, ty) a click
        # or the render loop hands you, which only stays valid until the
        # next chunk-viewport shift (see _wkey's docstring for why that
        # distinction matters). Lives in its own flat dict for the whole
        # session rather than going through _chunk_obj_cache — matches
        # _tick_furnaces already simmering every furnace every frame
        # regardless of which chunk is currently loaded.
        self.furnace_open: bool = False
        # Active potion effects: {effect_key: seconds_remaining}. Keys are
        # the ones in crafting.POTION_EFFECTS ("speed", "strength", "night",
        # "regen"). Ticked by _tick_effects, saved/loaded by save_manager.
        self._effects: dict[str, float] = {}
        self._regen_acc: float = 0.0
        self._poison_acc: float = 0.0       # seconds since the last poison tick
        # Seconds left before another potion can be drunk (shared by every
        # potion type). Minecraft's drinking animation lasts 32 ticks = 1.6 s,
        # so that's the lockout; ticked in _tick_effects, shown as a sweep
        # over the potion slots in _draw_drink_cooldown.
        self._drink_cooldown: float = 0.0
        self._open_furnace_tile: tuple[int, int] | None = None
        self._furnace_state: dict[tuple[int, int, int], dict] = {}

        # ── Sapling growth ───────────────────────────────────────────────
        # Per-planted-sapling elapsed-growth-time. Unlike _furnace_state
        # above, this one IS keyed by raw LOCAL (tx, ty) on purpose — it
        # has to match world.objects' own "Y" symbol lifecycle 1:1 (see
        # the docstring below), so it rides along in the same local grid
        # space and gets explicitly re-keyed by _shift_viewport whenever
        # the viewport moves, instead of using _wkey(). Advanced every
        # frame by _tick_sapling_growth(); once a sapling's timer crosses
        # SAPLING_GROW_SECONDS it's replaced with a real tree.
        self._sapling_growth: dict[tuple[int, int], float] = {}
        # Minecraft-style water (see water.py): flooding holes, buckets, infinite sources.
        self.water = water.WaterSim(project_dir / "assets" / "animation" / "water")
        # Minecraft-style lava (see lava.py): pools, slow 3-tile flow, burning, light, obsidian.
        self.lava = lava.LavaSim()
        self._lava_pop_t = 0.0          # countdown to the next random bubble pop near lava
        # Countdown to the next sweep for saplings that exist in the world but have no
        # growth timer (see _tick_sapling_growth).
        self._sapling_adopt_t: float = 0.0
        # Countdown to the next mushroom-spread roll (see plants.try_spread_mushroom).
        self._mushroom_spread_t: float = MUSHROOM_SPREAD_INTERVAL_S

        # ── Lever state ──────────────────────────────────────────────────
        # A lever has exactly 2 resting positions (handle left = off,
        # handle right = on) plus a brief transition frame between them —
        # NOT a continuously looping flicker like torch/campfire, so it
        # can't just use the generic time-based animation cycling. Toggled
        # by _interact_lever; _lever_frame() below turns this state into
        # which of the 3 uploaded frames to actually show. Keyed via
        # _wkey() — same reasoning as _furnace_state above.
        self._lever_is_on: dict[tuple[int, int, int], bool] = {}       # resting state, default off
        self._lever_toggle_time: dict[tuple[int, int, int], float] = {} # _playtime when last toggled

        # ── Bell state ───────────────────────────────────────────────────
        # _playtime at which each bell was last rung, keyed via _wkey()
        # like the lever above. Purely cosmetic (drives the swing frames,
        # see _bell_frame) so it is NOT saved; the village ALARM lives in
        # VillageManager (see ring_bell / bell_alarm_for).
        self._bell_ring_time: dict[tuple[int, int, int], float] = {}

        # ── Sign text ────────────────────────────────────────────────────
        # Per-sign persistent content — a list of up to SIGN_MAX_LINES
        # strings (each up to SIGN_MAX_LINE_CHARS long). Keyed via
        # _wkey() exactly like _furnace_state/_lever_is_on above, since a
        # sign's text has to survive chunk-viewport shifts AND depth
        # changes the same way a furnace's contents do — a sign doesn't
        # stop being "the same sign" just because the player walked far
        # enough away that the 3x3 viewport re-centered.
        #
        # An entry only exists here once a sign has actually been given
        # non-blank text at least once; a freshly placed, never-edited
        # sign has NO entry (see _open_sign_editor), same "absent means
        # default/empty" pattern _furnace_state and _lever_is_on already
        # use rather than pre-populating every possible key up front.
        self._sign_text: dict[tuple[int, int, int], list[str]] = {}

        # Transient (never saved) sign-editor UI state — exists only
        # while sign_editor_open is True. Mirrors the shape of the one
        # other text-input field in this codebase (menu.py's world-name
        # box): a list of strings being typed, plus which line currently
        # has the text cursor. _editing_sign_tile is the LOCAL (tx, ty)
        # the editor is currently open for — used only to know where to
        # write back to on save/close, exactly like _open_furnace_tile /
        # _open_chest_tile track their own panels' target tile.
        self.sign_editor_open: bool = False
        # True while viewing a sign that already has confirmed text: the panel
        # shows it but nothing can be typed. To change a written sign you break
        # it and place a new one (see _interact_sign).
        self._sign_readonly: bool = False
        self._editing_sign_tile: tuple[int, int] | None = None
        self._editing_sign_is_wall: bool = False   # which dict to write back to on close
        self._sign_edit_lines: list[str] = []
        self._sign_edit_active_line: int = 0

        # Books: write at a lectern, read anywhere (see ui/book_ui.py, gameplay/books.py).
        self.book_ui = BookUI(self)
        self.enchant_ui = EnchantUI(self)
        # Explorer maps (the librarian sells them): RMB unrolls one (see ui/map_ui.py, gameplay/maps.py).
        self.map_ui = MapUI(self)

        # ── Recipe book (Minecraft-style unlock-by-possession) ─────────
        # Which recipes (by output item name) the player has unlocked
        # this save — persisted (see save_manager.py). A recipe unlocks
        # the moment the player possesses ANY ONE of its required
        # ingredients for the first time (checked in _check_recipe_
        # unlocks, called from _add_item — see that method's own
        # comment for why _add_item specifically is the one hook point
        # this needs), matching real Minecraft's own rule ("for most
        # recipes, one must hold a specific item"). This applies
        # uniformly to EVERY recipe the book lists, including the
        # basic-grid ones (stick, wood_plank, torch, etc.) — real
        # Minecraft doesn't grant those for free either; picking up
        # your first wood log is what actually unlocks the basic wood
        # recipes, same mechanism as everything else, not a special
        # case. all_book_recipes() already includes them (it's BASIC +
        # TABLE + ANVIL, deduplicated), so nothing extra is needed here
        # beyond starting this set empty.
        self._chest_inv_cache: dict = {}       # ("chest_inv", wx, wy, depth) -> 27 slots  (see _chest_key)
        self._buried_chests: dict = {}         # (wx, wy, depth) -> closed chest symbol under dirt
        self._unlocked_recipes: set[str] = set()

        # Recipe-unlock toast — SEPARATE from _save_toast_text/_timer
        # above (which is single-slot text, used for one-off messages
        # like "Spawn point set"). This needs to hold a QUEUE of
        # (item_name, count) results rather than one string, because
        # real Minecraft's own toast "cycles through the inventory
        # icons of all unlocked recipes until it disappears" when
        # several unlock in the same moment (e.g. picking up your
        # first iron ingot can unlock 9 recipes at once) — a single
        # text slot can't represent that, and showing 9 separate
        # stacked toasts would be a much bigger visual interruption
        # than the real game's one cycling toast.
        self._recipe_toast_queue: list[str] = []   # output item names, in unlock order
        self._recipe_toast_timer: float = 0.0      # counts down; toast shown while > 0
        self._recipe_toast_cycle_t: float = 0.0    # separate accumulator for which
                                                    # icon in the queue is showing now

        # ── Durability ───────────────────────────────────────────────
        # Remaining uses for a tool/weapon/sword IN A SPECIFIC HOTBAR
        # SLOT — keyed by slot INDEX (0-8), value is
        # (item_name_it_was_tracked_for, remaining_uses). The item name
        # is stored alongside the count specifically so a DIFFERENT
        # item landing in the same slot (swapped out, or even a same-
        # tier-different-type tool) is detected and correctly starts a
        # fresh count rather than inheriting whatever was left of the
        # previous occupant — see _consume_tool_durability for exactly
        # where that check happens. This is still a genuine, disclosed
        # simplification versus real Minecraft (where durability
        # follows the specific item stack wherever it moves — storage,
        # drag/drop, anywhere): this project's inventory slots only
        # ever hold a plain (item_name, count) tuple everywhere, with
        # no per-item identity concept anywhere in the whole codebase
        # to hang a "this specific axe has 41 uses left" fact on that
        # would survive the item moving to a DIFFERENT slot or a chest.
        # Reworking every slot everywhere to carry a durability field
        # would touch dozens of call sites across inventory.py and
        # game_panel.py for stacking, merging, splitting, drag-
        # painting, and crafting consumption — a much larger, more
        # invasive rewrite than this pass takes on. Instead, durability
        # lives here, tied to the SLOT — pull a used tool out and put
        # it back in the SAME slot and you'll see its number again
        # (the name check confirms it's still that same tool); move it
        # to a DIFFERENT slot and it starts reporting full durability
        # there instead (that slot has never tracked this item name
        # before). Absent from this dict entirely means "this slot's
        # current item has never been used yet — full durability."
        self._tool_uses_remaining: dict[int, tuple[str, int]] = {}

        # Armor durability while a piece is actually EQUIPPED — keyed by
        # equip slot name ("helmet"/"chestplate"/"leggings"/"boots")
        # rather than an absolute slot index, for the same reason the
        # off-hand torch needed its own separate field instead of just
        # reusing _tool_seconds_remaining directly: an equipped item
        # doesn't occupy any index in self._slots at all while worn (see
        # inventory.Inventory's own module docstring on self.equipped
        # being a wholly separate dict). An armor piece SITTING un-
        # equipped in an ordinary hotbar/grid slot, by contrast, is
        # tracked in _tool_uses_remaining above, exactly like a tool —
        # same shape, same slot-keyed reasoning, same display code (see
        # _hotbar_durability_lookup and friends) already applies to both
        # without needing a parallel dict for that half of the picture.
        #
        # Value shape matches _tool_uses_remaining exactly: (item_name,
        # remaining_uses). Populated/consumed by _on_armor_equipped/
        # _on_armor_removed (the equip-boundary handoff, mirroring
        # _on_offhand_torch_equipped/_removed) and by _consume_armor_
        # durability (actually wearing a piece down on a hit — see its
        # own docstring for the exact rule, taken from real Minecraft).
        # Absent entirely for a slot means "whatever's equipped there,
        # if anything, has never taken a hit yet — full durability",
        # same absence-means-fresh convention as every other durability
        # dict in this file.
        self._armor_equipped_uses_remaining: dict[str, tuple[str, int]] = {}

        # Off-hand torch burn-down — see breakables.HELD_TORCH_DURATION_
        # SECONDS and _active_light_sources' existing off-hand-torch
        # light source for the mechanic this hooks into. None = no
        # torch currently equipped off-hand right now. Ticks down in
        # real seconds while equipped; a torch placed in the WORLD
        # instead (world.objects/wall_torches) never touches this at
        # all and burns forever, exactly as it already did before this
        # feature existed.
        #
        # This is the LIVE value for whatever is equipped RIGHT NOW —
        # it does NOT by itself remember which physical torch it
        # belongs to. An earlier version left this untouched across
        # unequip/re-equip so taking a torch off and putting the same
        # one back on would resume correctly, but that meant equipping
        # ANY torch — including a completely fresh, never-used one —
        # silently resumed whatever countdown the PREVIOUS torch had
        # left, since nothing ever reset it back to None except a full
        # burn-out. That is the exact "shows just the last torch's
        # used durability" confusion reported against this feature.
        # Fixed by making equip/unequip always explicit instead of
        # implicit: _on_offhand_torch_equipped sets this to the right
        # starting value (resumed or full) the instant a torch is
        # equipped, and _on_offhand_torch_removed clears it back to
        # None the instant one is unequipped, banking its current
        # value into _torch_seconds_remaining below first if it was
        # genuinely used. Nothing else in this file assigns to this
        # field.
        self._torch_offhand_seconds_remaining: float | None = None

        # Remaining burn time for a torch sitting in a SPECIFIC
        # HOTBAR/GRID SLOT (absolute index across the whole self._slots
        # list, same convention as _tool_uses_remaining above, and
        # populated/consumed the same slot-keyed way) — value is
        # (item_name_it_was_tracked_for, remaining_seconds). Only ever
        # gets an entry for a torch that was equipped, used for a
        # while, then unequipped again (see _on_offhand_torch_removed,
        # the only place that writes here) — a torch that's never been
        # equipped, or one currently sitting off-hand and actively
        # ticking, has no entry. Consumed (popped) the instant that
        # same slot's torch is re-equipped (see
        # _on_offhand_torch_equipped), at which point its value moves
        # over to _torch_offhand_seconds_remaining above instead — a
        # torch's remaining time lives in exactly one of these two
        # places at a time, never both. Same disclosed slot-not-item
        # limitation as _tool_uses_remaining: move a used torch to a
        # DIFFERENT slot via an ordinary drag (not through the off-hand
        # slot) and it reports fresh/full again from its new slot,
        # exactly like a moved tool would.
        self._torch_seconds_remaining: dict[int, tuple[str, float]] = {}

        # Remaining burn time a torch had at the moment it was PLACED
        # in the world (wall-mounted or free-standing), keyed by
        # (tx, ty, depth) — depth included because tx/ty alone can
        # collide across the overworld and each dungeon depth, which
        # are separate coordinate spaces sharing the same numbers (see
        # the chest-loot cache's own ("chest_inv", tx, ty, depth) key
        # for the identical reasoning). Only ever has an entry for a
        # torch that was genuinely used before being placed — see
        # _place_block's torch branches, the only place this is
        # written. Consumed (popped) the instant that exact torch is
        # broken back up — see _hit_breakable_objects' two torch break
        # sites — at which point the value moves onto the freshly
        # spawned ItemDrop's own torch_seconds_remaining instead (see
        # ItemDrop's docstring in item_drops.py), so a used torch keeps
        # its real remaining time across a full place-then-break
        # round trip instead of quietly coming back fresh, which is
        # what a WORLD-placed torch's own total absence of any
        # durability concept (see _tick_torch_durability's own
        # docstring: "A torch PLACED in the world... never reaches
        # this method at all") would otherwise mean by default. A
        # torch placed BEFORE this feature existed, or one that was
        # never used to begin with, simply has no entry here and comes
        # back exactly as it always did — fresh, merging normally.
        #
        # Deliberately NOT cleared on death/respawn (see
        # respawn_after_death) — a placed torch lives in the WORLD,
        # not the player's inventory, so dying has no more business
        # touching this than it does the wall_torches dict itself. IS
        # cleared on new_seed_restart, since that discards the entire
        # world these coordinates were describing in the first place.
        self._placed_torch_seconds_remaining: dict[tuple[int, int, int], float] = {}

        # ── Crafting grids ────────────────────────────────────────────────
        # Table = 3x3, only while standing at an opened Crafting Table.
        # Anvil = 3x3, only while standing at an opened Anvil — this is the
        # ONLY station that can craft iron/gold tools and armor.
        # (The always-available basic 2x2 grid lives on self.inv_system —
        # see inventory.py — since it's part of the player's OWN inventory
        # screen, not a world-object station like these two.)
        self._craft_grid_table: list = [None] * 9                          # 3x3, row-major
        self._craft_grid_anvil: list = [None] * 9                          # 3x3, row-major
        self.crafting_table_open: bool = False
        self._open_table_tile: tuple[int, int] | None = None
        self.anvil_open: bool = False
        self._open_anvil_tile: tuple[int, int] | None = None
        # Anvil REPAIR support (see "Anvil repair" below): the remaining
        # durability of the tool/armor sitting in each anvil cell, and of the
        # one on the cursor. Wear is normally tracked per player SLOT, so an
        # item moved into the anvil would otherwise read as brand-new.
        # None = undamaged. Only meaningful while the anvil is open.
        self._anvil_grid_uses: list = [None] * 9
        self._table_grid_uses: list = [None] * 9   # wear (tool uses / torch seconds) of items in the crafting-table grid
        self._drag_uses: int | None = None
        # Wear of the item on the cursor WHILE A CHEST IS OPEN: remaining uses (tool/armor) or
        # burn seconds (torch); None = unworn. A chest slot stores its own wear as a 3rd tuple
        # element -- (name, count, wear) -- so a worn item keeps its durability inside the chest.
        self._drag_wear = None

        # Recipe book — a single shared panel toggled open ON TOP OF
        # whichever station (table or anvil) is currently open, same
        # spirit as real Minecraft's book "opening to the left" of
        # whatever crafting interface is active rather than being its
        # own separate screen. recipe_book_open tracks whether it's
        # currently showing; which station it applies to is simply
        # whichever of crafting_table_open/anvil_open is already True
        # (mutually exclusive by construction — see _open_crafting_
        # table/_open_anvil), so no separate "which station" flag is
        # needed here. Resets to the "All" tab and no scroll offset
        # every time it's opened (see _open_recipe_book) rather than
        # remembering the last tab across opens — simplest behavior,
        # and real Minecraft doesn't persist which tab was open either.
        self.recipe_book_open: bool = False
        # "Ghost" recipe preview (Minecraft-style): after clicking a recipe in
        # the book, a 9-entry row-major list of the ingredient names that
        # recipe needs. The station grid draws them faded in every EMPTY cell,
        # so you can see what to gather even when you own none of it.
        self._recipe_ghost: list | None = None
        self._recipe_book_category: str = "all"
        self._recipe_book_scroll: int = 0
        self._recipe_search: str = ""
        self.magic = magic.Magic()
        self._recipe_search_focus: bool = False

        # (Equipped armor/off-hand now lives on self.inv_system — see
        # inventory.py — reachable as gp.equipped via the forwarding
        # property further down this file.)

        # ── World ─────────────────────────────────────────────────────
        self._root_rng = SeededRNG(self.seed_manager.seed)
        self.world_state = WorldState(self._root_rng)

        self.current_depth = DEPTH_OVERWORLD
        self.wall_type = "rock"

        # Current center chunk in the 3×3 viewport
        self._cx = 0   # overworld chunk X
        self._cy = 0   # overworld chunk Y

        # Stack for going back up: list of (depth, cx, cy, stair_wx, stair_wy)
        self._nav_stack: list[tuple[int, int, int, int, int]] = []

        # (Stair→dungeon mapping removed — dungeon chunk coords are now derived
        #  directly from world coords: dcx = wx // CHUNK_W, dcy = wy // CHUNK_H)

        self.world: WorldMap | None = None
        self.player = None
        self.monsters = []
        self.sheep = []
        # Arrows / thrown eggs in flight (entities/projectile.py) and the bow's state machine.
        self.projectiles: list = []
        self._proj_scope = None            # (world id, depth) the projectiles belong to
        # Placed minecarts (gameplay/minecart_rules.Minecart) and the level they belong to.
        self.minecarts: list = []
        # Carts of OTHER levels (and carts set aside while the map is rebuilt), by depth, as stable
        # WORLD tiles: {depth: [record, ...]}. Saved with the game; see _stash_carts.
        self._cart_store: dict = {}
        self._bow = {"drawing": False, "t": 0.0, "release_t": 0.0, "cd": 0.0, "no_arrow_msg_t": 0.0}
        self._egg_throw_cd = 0.0
        self._world_monsters: dict[tuple[int,int], list] = {}
        self._spawned_chunks: set[tuple[int,int]] = set()
        # Depth-scoped monster spawn tracking for dungeon levels. Every depth that can be
        # loaded needs one of these: it is the one-time guard that stops a chunk's baked
        # monster_placements from spawning again after a save/load. Missing a depth here
        # (the Nether used to be missing) made its chunk monsters re-spawn on every load
        # while the saved live ones were restored too -- the population then grew by a
        # full wave each time the game was reopened. Keep in sync with save_manager.
        self._spawned_chunks_d1: set[tuple[int,int]] = set()
        self._spawned_chunks_d2: set[tuple[int,int]] = set()
        self._spawned_chunks_d3: set[tuple[int,int]] = set()
        self._spawned_chunks_d4: set[tuple[int,int]] = set()
        # Monsters/sheep that were alive on a depth when the player died on
        # it, kept by STABLE WORLD POSITION and put back the next time that
        # depth's viewport is built (see respawn_after_death and
        # _restore_stashed_mobs). {depth: [(kind, mob, wx, wy, fx, fy), ...]}
        self._stashed_mobs: dict[int, list] = {}
        # Minecraft chunk residency for monsters/sheep: a mob exists only while the chunk it
        # stands in is loaded. When that chunk leaves the 3x3 window the mob is FROZEN here, by
        # chunk, with its exact world position (and its HP, aggro, timers: the object itself is
        # kept), and it is put back at exactly that spot when the chunk loads again. Frozen mobs
        # do not tick, never despawn and do not count towards the spawn caps.
        # {(chunk_x, chunk_y, depth): [(kind, mob, wx, wy, fx, fy), ...]}  (same tuple as _stashed_mobs)
        self._chunk_mobs: dict[tuple[int, int, int], list] = {}

        # Object state saved per dungeon chunk
        self._chunk_obj_cache: dict[tuple[int, int, int], dict] = {}

        # Wall-mounted torch state saved per chunk — same shape and same
        # (ccx, ccy, depth) keying as _chunk_obj_cache, but kept as its
        # own dict so a torch and the wall it's mounted on are tracked,
        # placed, and broken completely independently of each other.
        self._chunk_torch_cache: dict[tuple[int, int, int], dict] = {}

        # Sapling growth-timer state saved per chunk — same (ccx, ccy,
        # depth) keying, values are {(local_lx, local_ly): elapsed_secs}.
        # The sapling's PRESENCE ("Y" in world.objects) already survives
        # via _chunk_obj_cache like any other object; this only carries
        # the elapsed-time float alongside it, since that's bookkeeping
        # _chunk_obj_cache has no room for (it only stores bare symbols).
        self._chunk_sapling_cache: dict[tuple[int, int, int], dict] = {}

        # Tile-character edits saved per chunk (e.g. a "#" wall broken into
        # "M" dirt). Sparse — only stores tiles that differ from what the
        # chunk would generate fresh. Keyed the same way as _chunk_obj_cache:
        # (ccx, ccy, depth) -> {(local_lx, local_ly): new_char}.
        # local_lx/local_ly use the SAME indexing as chunk.rows (i.e. the
        # raw per-chunk grid, border included at index 0).
        self._chunk_tile_cache: dict[tuple[int, int, int], dict] = {}

        # Viewport transition cooldown (seconds) — prevents re-triggering
        self._transition_cooldown = 0.0

        # Float world coords for smooth display (updated each frame)
        self._display_wx_f = 0.0
        self._display_wy_f = 0.0

        # Stair cooldown — prevents instantly re-entering a stair
        self._stair_cooldown = 0.0
        self._last_stair_tile = None   # (tx,ty) of stair currently occupied; None when off it

        self.key_handler  = KeyHandler(self)
        self.input_manager = InputManager(
            settings_data = self.settings.raw(),
            objects_dir   = project_dir / "assets" / "objects",
            scale         = self.display_scale,
        )
        self.debug = DebugOverlay(self.tile_size)
        # _playtime is the WORLD CLOCK (day/night, village schedules,
        # animations...). Sleeping fast-forwards it to morning, so it is
        # NOT real time played. _real_playtime is the true seconds spent
        # playing this save: only ever advanced by real frame time, never
        # touched by sleeping. Use it for anything the player reads as
        # "playtime" (F3 overlay, save-slot menu).
        self._playtime: float = DayNightClock.START_TIME   # new games start in the morning
        self._real_playtime: float = 0.0
        # Recurring live monster spawning — see _tick_monster_spawning.
        # Counts UP toward MONSTER_SPAWN_INTERVAL_S rather than down,
        # matching _playtime's own style of a monotonic accumulator
        # reset to 0 on trigger, not a countdown.
        self._monster_spawn_timer: float = 0.0
        self._sheep_spawn_timer: float = 0.0
        self._init_world()

    # ──────────────────────────────────────────────────────────────────
    # Inventory forwarding
    # ──────────────────────────────────────────────────────────────────
    # gp._slots / gp.equipped / gp.inventory are read and, in some
    # cases, ASSIGNED directly by code outside this class:
    #   save_manager.py  — reads all three when saving; assigns
    #                       gp._slots and gp.inventory when loading
    #   key_handler.py    — reads gp._slots (a quick-use-potion hotkey)
    #   debug_overlay.py  — reads gp.inventory (a debug item list)
    # Rather than track down and update every one of those call sites
    # to say gp.inv_system.slots instead, these three names stay valid
    # as properties that forward straight to the real storage on
    # self.inv_system — so every external file above keeps working
    # completely unmodified. equipped in particular MUST return the
    # SAME dict object every time (not a copy) since some callers
    # mutate it in place via gp.equipped[slot] = ... rather than
    # reassigning gp.equipped wholesale.
    #
    # The remaining properties below this (_dragging, _drag_src,
    # _drag_src_area, _selected_slot, _craft_grid_basic) have no
    # confirmed external-file dependency, but are still forwarded the
    # same way — see each one's own comment for why.

    @property
    def _slots(self):
        return self.inv_system.slots

    @_slots.setter
    def _slots(self, value):
        self.inv_system.slots = value

    @property
    def equipped(self):
        return self.inv_system.equipped

    @equipped.setter
    def equipped(self, value):
        self.inv_system.equipped = value

    @property
    def inventory(self):
        return self.inv_system.inventory

    @inventory.setter
    def inventory(self, value):
        self.inv_system.inventory = value

    # _dragging / _drag_src / _drag_src_area: no external file reads
    # these (unlike the three above), but they turned out to be
    # genuinely SHARED state rather than owned exclusively by the
    # player's own inventory screen — chest_open/crafting_table_open/
    # anvil_open/furnace_open click handlers (all staying in
    # game_panel.py; see inventory.py's module docstring for why) read
    # and write this SAME drag state, since dragging an item between
    # your hotbar and an open chest (or any other panel) is a single
    # continuous drag, not two separate ones. Forwarding properties
    # here are the accurate model of that, not just a compatibility
    # shim for external code.

    @property
    def _dragging(self):
        return self.inv_system.dragging

    @_dragging.setter
    def _dragging(self, value):
        self.inv_system.dragging = value

    @property
    def _drag_src(self):
        return self.inv_system.drag_src

    @_drag_src.setter
    def _drag_src(self, value):
        self.inv_system.drag_src = value

    @property
    def _drag_src_area(self):
        return self.inv_system.drag_src_area

    @_drag_src_area.setter
    def _drag_src_area(self, value):
        self.inv_system.drag_src_area = value

    # _drag_button / _drag_visited: the drag-PAINT bookkeeping (see
    # inventory.py's start_drag_paint/handle_drag_motion/end_drag_paint)
    # — same reasoning as _dragging/_drag_src/_drag_src_area just above:
    # a drag-paint gesture is a single continuous thing regardless of
    # which panel it's currently painting into (chest, a station grid,
    # or the plain inventory screen), so this needs to be the SAME
    # shared state those screens' own drag-motion handling in
    # game_panel.py reads, not a second, separately-tracked copy that
    # could disagree with inventory.py's about which button is dragging
    # or which slots were already painted this drag.
    @property
    def _drag_button(self):
        return self.inv_system._drag_button

    @_drag_button.setter
    def _drag_button(self, value):
        self.inv_system._drag_button = value

    @property
    def _drag_visited(self):
        return self.inv_system._drag_visited

    @_drag_visited.setter
    def _drag_visited(self, value):
        self.inv_system._drag_visited = value

    @property
    def _selected_slot(self):
        return self.inv_system.selected_slot

    @_selected_slot.setter
    def _selected_slot(self, value):
        self.inv_system.selected_slot = value

    @property
    def _craft_grid_basic(self):
        return self.inv_system.craft_grid_basic

    @_craft_grid_basic.setter
    def _craft_grid_basic(self, value):
        self.inv_system.craft_grid_basic = value

    # ──────────────────────────────────────────────────────────────────
    # Init / restart
    # ──────────────────────────────────────────────────────────────────

    def _init_world(self, spawn_world_tile: tuple[int, int] | None = None):
        # Villagers are re-spawned from the registry after a full viewport rebuild
        # (at their last known world position), not re-anchored like other monsters.
        self.villages.retire_all()
        self.trade_open = False
        self.standing_open = False
        self._trade_villager = None
        # See _snapshot_drop_world_positions' docstring — this is a full
        # viewport rebuild (fresh _cx/_cy), not a one-chunk slide, so any
        # existing OVERWORLD ground item drops (most notably: everything
        # respawn_after_death just scattered at the death location, if
        # the player died on the surface) need to be re-anchored around
        # it or their local position quietly stops matching the
        # physical spot they're sitting on. Explicitly DEPTH_OVERWORLD,
        # not self.current_depth — this always rebuilds the overworld
        # regardless of which depth was active when it was called (e.g.
        # respawning from a dungeon death), and drops left behind on
        # THAT depth are correctly untouched by this rebuild.
        _drop_snapshot = self._snapshot_drop_world_positions(DEPTH_OVERWORLD)

        if spawn_world_tile is not None:
            # Bed respawn (see respawn_after_death) — center the
            # viewport on the CHUNK containing the bed's stable world
            # tile, and hand _load_overworld_viewport the bed's
            # within-that-chunk local offset. This is exactly
            # _world_to_local's own dcx=dcy=0 case (see that method),
            # just computed ahead of time since _cx/_cy aren't set to
            # their new values yet at the point _world_to_local would
            # need to read them.
            wx, wy = spawn_world_tile
            IW = self._viewport_iw
            IH = self._viewport_ih
            self._cx = wx // IW
            self._cy = wy // IH
            player_local = (wx % IW, wy % IH)
        else:
            self._cx = 0
            self._cy = 0
            player_local = (4, 4)

        self.current_depth = DEPTH_OVERWORLD
        self.wall_type = "rock"
        self._nav_stack.clear()
        # Create the player exactly once — never recreated after this point.
        if self.player is None:
            self.player = create_player(
                self.project_dir, self.tile_size, self.display_scale, spawn_tile=(4, 4)
            )
        # Give player a reference to InputManager for rebindable movement
        self.player._input_manager = getattr(self, 'input_manager', None)
        self._load_overworld_viewport(player_local=player_local)
        if spawn_world_tile is not None:
            # The bed's own tile is solid (see world_map.blocking_objects)
            # so the player can't literally stand on it — nudge to the
            # nearest open tile now that the viewport around it is
            # actually loaded and can be checked.
            self._nudge_player_off_blocked_tile()
        else:
            # Fresh start: the default spawn tile (4, 4) is just a fixed
            # coordinate, and the generated world can have a tree, wall or
            # other solid object exactly there. Find the nearest spot
            # where the player's whole hitbox is actually free.
            self._nudge_player_off_blocked_tile(strict=True)
        # Initialise absolute world-pixel position for the player
        self._sync_player_world_pos()

        self._restore_drop_local_positions(_drop_snapshot)

    def _nudge_player_off_blocked_tile(self, strict: bool = False):
        """If the player's current tile is blocked (e.g. respawning or
        waking up right on top of a bed), move them to the nearest
        open tile found by an expanding ring search, so they don't end
        up stuck inside a solid object. No-op if the current tile is
        already open.

        Checks is_wall_tile (the RAW blocked set), not is_blocked_tile
        (the INFLATED one, padded 1 tile out from every wall/object for
        pathfinding clearance — see WorldMap.rebuild_blocked). Real
        player movement collision (colliders_for_rect) only ever cares
        about the raw set, so that's the one that actually answers "can
        the player physically stand here" — using the inflated one was
        the original bug: in a small enclosed room (a player's base is
        exactly this), the 1-tile padding around every wall can eat
        almost the entire interior, leaving the search nothing to find
        and silently failing, stuck exactly on the bed. is_wall_tile
        doesn't have that problem — it only excludes tiles that are
        actually, physically solid.
        """
        if self.player is None or self.world is None:
            return
        ts = self.tile_size
        tx = self.player.rect.centerx // ts
        ty = self.player.rect.centery // ts
        if strict:
            # Spawn mode: the player's WHOLE hitbox must be clear, not
            # just the tile under its centre (a free tile right next to a
            # tree can still overlap it). Searches farther out (forests
            # can be dense) and falls back to the lenient tile check below
            # if nothing fits.
            def _fits(cx_tile, cy_tile):
                r = self.player.rect.copy()
                r.center = (cx_tile * ts + ts // 2, cy_tile * ts + ts // 2)
                return not self.world.colliders_for_rect(r)
            if _fits(tx, ty):
                return
            for radius in range(1, 25):
                for dy in range(-radius, radius + 1):
                    for dx in range(-radius, radius + 1):
                        if max(abs(dx), abs(dy)) != radius:
                            continue
                        nx, ny = tx + dx, ty + dy
                        if (0 <= nx < self.world.w and 0 <= ny < self.world.h
                                and _fits(nx, ny)):
                            self.player.rect.center = (nx * ts + ts // 2, ny * ts + ts // 2)
                            self.player.pos.update(self.player.rect.topleft)
                            return
        if not self.world.is_wall_tile(tx, ty):
            return
        for radius in range(1, 9):
            for dy in range(-radius, radius + 1):
                for dx in range(-radius, radius + 1):
                    if max(abs(dx), abs(dy)) != radius:
                        continue
                    nx, ny = tx + dx, ty + dy
                    if (0 <= nx < self.world.w and 0 <= ny < self.world.h
                            and not self.world.is_wall_tile(nx, ny)):
                        self.player.rect.center = (nx * ts + ts // 2, ny * ts + ts // 2)
                        self.player.pos.update(self.player.rect.topleft)
                        return

    def _drop_inventory_on_death(self):
        """
        Minecraft-style death: everything the player is carrying —
        hotbar, main inventory grid, worn armor, and anything mid-drag
        in an open panel — scatters on the ground at the death location
        as real item drops (same physics-tossed pop as breaking a
        block; _spawn_item_drop with no direction already gives each
        one its own random toss angle/speed, so they naturally spread
        apart instead of piling on one pixel), then the inventory is
        emptied. Doesn't touch chest contents, placed objects, or tile
        edits — dying costs what you were carrying, not what you built
        (see respawn_after_death, which leaves the rest of the world
        exactly as it was).
        """
        if self.player is None:
            return
        cx, cy = self.player.rect.center

        # Everything that hits the ground takes its own state with it -- a
        # worn pickaxe/helmet its remaining uses, a torch its remaining burn
        # time -- so picking the gear back up after respawning gives back
        # the SAME gear, not a freshly repaired set (see ItemDrop, and
        # _add_worn_item for the pickup side).
        for idx, slot in enumerate(self._slots):
            if slot is None:
                continue
            name, count = slot
            if count > 0:
                self._spawn_item_drop(name, count, cx, cy,
                                      torch_seconds_remaining=self._torch_tracked_seconds(idx),
                                      uses_remaining=self._take_slot_wear(idx, name))
        self._slots = [None] * len(self._slots)

        for slot_name, item_name in self.equipped.items():
            if item_name:
                worn = self._armor_equipped_uses_remaining.get(slot_name)
                self._spawn_item_drop(
                    item_name, 1, cx, cy,
                    torch_seconds_remaining=(self._torch_offhand_seconds_remaining
                                             if slot_name == "offhand" else None),
                    uses_remaining=(worn[1] if worn is not None and worn[0] == item_name else None))
        self.equipped = {k: None for k in self.equipped}

        if self._dragging is not None:
            name, count = self._dragging
            if count > 0:
                src_secs = (self._torch_tracked_seconds(self._drag_src)
                            if self._drag_src_area == "player" and self._drag_src is not None else None)
                self._spawn_item_drop(name, count, cx, cy, torch_seconds_remaining=src_secs,
                                      uses_remaining=self._take_cursor_wear(
                                          self._drag_src_area, self._drag_src, name))
            self._dragging = None
            self._drag_src = None
            self._drag_src_area = None

        self.inventory.clear()

        # Every slot is now empty, so every slot-keyed durability
        # entry describes an item that no longer exists there. Left
        # behind, they'd be silently inherited by whatever the player
        # picks up into those same slots after respawning — a brand
        # new pickaxe reporting the dead one's remaining uses, a fresh
        # torch reporting the dead one's burn time. (The wear of
        # everything that was carried has just been handed to the
        # ground drops above, so none of it is lost; this clears only
        # the now-meaningless leftovers.)
        self._tool_uses_remaining.clear()
        self._torch_seconds_remaining.clear()
        self._torch_offhand_seconds_remaining = None
        # self.equipped is cleared above with everything else (armor
        # scatters to the ground same as any other item) — same
        # reasoning as the three clears just above applies equally
        # here: a dead set of armor's wear is meaningless once the
        # armor itself is gone, and leaving it behind risks a
        # DIFFERENT piece equipped after respawn inheriting a dead
        # one's durability purely because it landed in the same slot
        # name.
        self._armor_equipped_uses_remaining.clear()

    def _clear_player_status(self) -> None:
        """Death wipes EVERY status, like Minecraft: burning, potion / soup effects, poison and regen
        timers, lava / swim state, a half-drawn bow, a charging portal.  Called the moment you die
        (so nothing keeps burning or ticking over the death animation) and again on respawn."""
        self._clear_effects()                    # potions, regen, poison, invisibility, speed, stealth
        self._drink_cooldown = 0.0
        p = self.player
        if p is not None:
            for a in ("burn_t", "_burn_tick", "_flame_t", "_lava_hit_t", "_lava_t", "swim_t"):
                if hasattr(p, a):
                    setattr(p, a, 0.0)
            p.in_lava = False
            p.swimming = False
            p.swim_mult = 1.0
            p.swim_ring = None
        self._bow.update({"drawing": False, "t": 0.0, "release_t": 0.0, "cd": 0.0})
        self._nf_portal_t = 0.0
        try:
            self.particles.clear()               # leftover flame / smoke / ember bursts around the corpse
        except Exception:
            pass

    def respawn_after_death(self):
        """
        Minecraft-style respawn: reset the player (HP, hunger, and
        whatever inventory state is left — _drop_inventory_on_death
        already scattered it on the ground at the moment of death, this
        just catches any edge case defensively) and send them back to
        their bed's spawn point via _init_world if one's been set (see
        _interact_bed / self.player_spawn_point), otherwise the world's
        original default spawn.

        Deliberately does NOT clear _chunk_obj_cache / _chunk_tile_cache
        — those ARE the player's built world (placed furnaces, chests,
        doors, broken walls, tilled dirt, ...), and dying should never
        erase it, only cost you what you were carrying. This used to be
        called full_restart_game and cleared both, which meant dying
        anywhere near your base could wipe it.

        The world carries on without you, like Minecraft's does. Monsters
        and sheep stay exactly where they were (HP, who is hunting whom,
        everything) and so does the record of which chunks have already
        spawned theirs -- so the monsters that killed you are still there,
        the ones you killed stay dead, and nothing is re-rolled. They are
        held by stable world position across the viewport rebuild (see
        _stash_mobs / _restore_stashed_mobs). Only the PLAYER is reset:
        HP, hunger, and a few seconds of RESPAWN_GRACE_S protection so a
        monster standing next to your bed can't kill you before you've seen
        it. (If you respawn on a different depth than you died on, the dying
        depth's monsters wait for you there until you go back.)
        """
        self.inv_system.reset_for_new_game()
        # Defensive twin of the clear in _drop_inventory_on_death (see
        # there for why slot-keyed wear must never outlive the items
        # it describes) — that normally runs first at the moment of
        # death, but reset_for_new_game blanks every slot here too, so
        # this path must not be able to leave wear behind either.
        self._tool_uses_remaining.clear()
        self._torch_seconds_remaining.clear()
        self._torch_offhand_seconds_remaining = None
        self._armor_equipped_uses_remaining.clear()
        self._nav_stack.clear()
        self._world_monsters.clear()
        # NOT cleared either: self._chunk_mobs (frozen mobs belong to the same surviving world).
        # NOT cleared: _spawned_chunks / _spawned_chunks_d1 / _spawned_chunks_d2.
        # They record which chunks have already spawned their monsters, so
        # wiping them made every monster you had killed come back and every
        # monster still alive get re-rolled somewhere else. Instead the live
        # monsters/sheep are set aside by world position and put back once the
        # respawn viewport is built.
        self._stash_mobs(self.current_depth)
        self.chest_open = False
        self._open_chest_tile = None
        self._open_chest_symbol = None
        self._chest_slots = []
        # Reset player state but keep the same object
        if self.player is not None:
            self.player.reset_death()
            self._clear_player_status()
            self.player.hp = self.player.max_hp
            self.player.hunger = self.player.max_hunger
            self.player.restore_energy()
            self.player._protect_t = self.RESPAWN_GRACE_S
            self.player._knock_t = 0.0
            self.player._knock_vel.update(0, 0)
            self.player.attacking = False
            self.player.casting = False
            self.player._attack_t = 0.0
            self.player._attack_cd_t = 0.0
        # Bed respawn point, if one's been set (see _interact_bed) —
        # can now be at any depth (see _respawn_at_world_tile), not
        # just the overworld. Falls back to the world's default
        # overworld spawn when no bed's been set.
        if self.player_spawn_point is not None:
            wx, wy, depth = self.player_spawn_point
            self._respawn_at_world_tile(wx, wy, depth)
        else:
            self._init_world()

    def apply_display_scale(self, new_scale: int):
        """
        Live-apply a new display scale (1x-4x) to the CURRENTLY RUNNING
        session — no restart needed. Called right after either menu
        (main menu or the in-game pause menu's Settings screen) returns,
        whenever settings.display_scale no longer matches what's
        actually applied — see the matching check in main.py and in
        run() below, right after each menu.run_*_menu() call.

        tile_size is the single "pixels per tile" conversion factor
        everything visual is built from, so changing it means EVERY
        existing pixel-anchored thing — the player, every ground item
        drop, every pre-scaled sprite sheet — needs to move/resize by
        the same ratio at once, or things drift out of alignment with
        the (entirely tile/world-coordinate-based, and therefore
        scale-independent) world grid underneath them. This does NOT
        touch world.rows/objects, chunk caches, furnace/lever/break-
        damage state, inventory, or saved position — none of that is
        pixel-based to begin with, which is exactly why none of it
        needs touching here.

        Monsters are rescaled in place (same as the player) so they keep
        their current position and AI state when display scale changes.
        """
        new_scale = max(1, min(4, int(new_scale)))
        if new_scale == self.display_scale:
            return
        new_tile_size = self.base_tile * new_scale
        ratio = new_tile_size / self.tile_size

        # ── Rescale every existing pixel position first, while the
        #    ratio is on hand and self.tile_size still holds the OLD
        #    value (Player.rescale/rescale_positions take the ratio
        #    and/or new size explicitly rather than reading
        #    self.tile_size mid-change, to avoid exactly that
        #    before/after ambiguity) ──
        if self.player is not None:
            self.player.rescale(new_tile_size, new_scale)
        for m in self.monsters:
            if not m.is_dead():
                m.rescale(new_tile_size, new_scale)
        for s in self.sheep:
            if not s.is_dead():
                s.rescale(new_tile_size, new_scale)
        self.item_drops.rescale_positions(ratio, new_tile_size, new_scale)
        for _pr in self.projectiles:
            _pr.rescale(ratio, new_tile_size)
        self.magic.rescale(ratio)
        self._proj_img_cache = {}
        self._stuck_img_cache = {}

        # ── Now swap in the new scale itself ──────────────────────
        self.display_scale = new_scale
        self.tile_size = new_tile_size
        self.screen_w = new_tile_size * 20
        self.screen_h = new_tile_size * 14

        # ── Reload every pre-scaled visual asset system at the new
        #    scale. None of these hold state worth preserving across
        #    the reload (tileset/object_registry are pure lookup
        #    tables; particles are sub-second cosmetic effects;
        #    input_manager just re-reads the same settings/bindings) ──
        self.tileset = TileSet(self.project_dir / "assets" / "tiles", new_scale)
        self.object_registry = ObjectRegistry(self.project_dir, new_scale)
        self.display_scale = new_scale
        self._nf_reset_art()      # rebuild the Netherfall art at the new scale if we are in it
        self.particles = ParticleSystem(scale=new_scale)
        self.fire_particles = FireParticleSystem(scale=new_scale)
        self.lighting.prewarm(self.tile_size)
        self.input_manager = InputManager(
            settings_data=self.settings.raw(),
            objects_dir=self.project_dir / "assets" / "objects",
            scale=new_scale,
        )
        if self.player is not None:
            self.player._input_manager = self.input_manager
        self.debug.tile_size = new_tile_size

        # ── The world's own tile_size copy (pixel_width/height derive
        #    from it) — everything else on WorldMap is tile-index-based,
        #    not pixel-based, so nothing else about it needs touching ──
        if self.world is not None:
            self.world.tile_size = new_tile_size

        # Diagnostic pixel-position cache — see _sync_player_world_pos's
        # own docstring; stale the moment tile_size changes, cheap to redo.
        self._sync_player_world_pos()

    def reset_world_state(self):
        """Wipe EVERYTHING that belongs to the world / save currently loaded.

        This is the ONE place that knows what "a world's state" is.  The GamePanel object
        is created once and reused for every New Game / Load, so anything this misses
        silently carries over from whatever was played before -- and then gets written
        into the NEW slot's save file by the next autosave (which is how a brand-new
        world ended up with the old one's chest contents, recipe book, furnaces, signs,
        bed spawn point, hunger ...).  tests/test_save_slots.py fails if an attribute is
        added to the save format without being reset here.
        """
        # ── player's belongings & wear ──────────────────────────────────
        self.inv_system.reset_for_new_game()
        self._tool_uses_remaining.clear()
        self._torch_seconds_remaining.clear()
        self._torch_offhand_seconds_remaining = None
        self._armor_equipped_uses_remaining.clear()
        self._placed_torch_seconds_remaining.clear()
        self._effects.clear()
        self._drink_cooldown = 0.0
        self._regen_acc = 0.0
        self._poison_acc = 0.0

        # ── what the player knows / has built / has opened ────────────────
        self._unlocked_recipes = set()
        self._recipe_toast_queue = []
        self._recipe_toast_timer = 0.0
        self._recipe_toast_cycle_t = 0.0
        self._recipe_book_scroll = 0
        self._recipe_book_category = "all"
        self._recipe_ghost = None
        self._chest_inv_cache = {}
        self._buried_chests = {}
        self._furnace_state = {}
        self._lever_is_on = {}
        self._lever_toggle_time = {}
        self._bell_ring_time = {}
        self._sign_text = {}
        self._object_hp = {}
        self._object_hit_ms = {}
        self._sapling_growth = {}
        self.player_spawn_point = None            # a bed of the OLD world means nothing here

        # ── per-chunk edits of the old world ──────────────────────────────
        self._nav_stack.clear()
        self._chunk_obj_cache.clear()
        self._chunk_tile_cache.clear()
        # Wall-mounted torches (village houses/lamps/plaza) and sapling timers are cached per
        # chunk too. If these survive a new seed, the old world's (usually EMPTY) entry for a
        # chunk overrides the new village's torches.
        self._chunk_torch_cache.clear()
        self._chunk_sapling_cache.clear()

        # ── creatures, ground items, villages ────────────────────────────
        self._world_monsters.clear()
        self._stashed_mobs.clear()
        self._cart_store.clear()
        self.minecarts = []   # a NEW world must not inherit the old one's monsters
        self._chunk_mobs.clear()
        self._spawned_chunks.clear()
        self._spawned_chunks_d1.clear()
        self._spawned_chunks_d2.clear()
        self._spawned_chunks_d3.clear()
        self._spawned_chunks_d4.clear()
        self._nf_reset_for_new_world()
        self.monsters.clear()
        self.sheep.clear()
        self.item_drops.drops = []
        self._pending_drop_spawns = {}
        self.villages.reset_world()        # a brand-new world: no villager/reputation carry-over
        try:
            self.particles.clear()
            self.fire_particles.clear()
        except Exception:
            pass

        # ── every open window / half-finished interaction ─────────────────
        self.standing_open = False
        self.trade_open = False
        self._trade_villager = None
        self.chest_open = False
        self._open_chest_tile = None
        self._open_chest_symbol = None
        self._chest_slots = []
        self.inventory_open = False
        self.furnace_open = False
        self._open_furnace_tile = None
        self.crafting_table_open = False
        self._open_table_tile = None
        self.anvil_open = False
        self._open_anvil_tile = None
        self.recipe_book_open = False
        self.sign_editor_open = False
        self._sign_readonly = False
        self._editing_sign_tile = None
        self._sign_edit_lines = []
        self._sign_edit_active_line = 0
        self.book_ui.reset()
        self.enchant_ui.reset()
        books.clear()              # written books belong to the world / save
        self.map_ui.reset()
        maps.clear()               # explorer maps + still-buried chests belong to the world / save too
        self._craft_grid_table = [None] * 9
        self._craft_grid_anvil = [None] * 9
        self._anvil_grid_uses = [None] * 9
        self._table_grid_uses = [None] * 9
        self._drag_uses = None
        self._drag_wear = None
        self._sleep_transition_active = False

        # ── session flags & clocks ───────────────────────────────────────
        self.game_over = False
        self.paused = False
        self._respawn_btn_rect = None
        self._gameover_sfx_played = False
        self._death_drops_spawned = False
        self._suppress_autosave = False
        self._save_toast_text = None
        self._save_toast_timer = 0.0
        self._monster_spawn_timer = 0.0
        self._sheep_spawn_timer = 0.0
        self._transition_cooldown = 0.0
        self._stair_cooldown = 0.0
        self._last_stair_tile = None
        self._world_name = ""

        # ── the player: a brand-new character ─────────────────────────────
        if self.player is not None:
            self.player.reset_death()
            self.player.sleeping = False
            self.player.hp = self.player.max_hp
            self.player.hunger = self.player.max_hunger
            self.player.restore_energy()
            self.player._protect_t = 0.0
            self.player._knock_t = 0.0
            self.player._knock_vel.update(0, 0)
            self.player.attacking = False
            self.player.casting = False
            self.player._attack_t = 0.0
            self.player._attack_cd_t = 0.0

    def new_seed_restart(self, seed=None):
        self.reset_world_state()

        if seed is not None:
            self.seed_manager.set_seed(seed)
        else:
            self.seed_manager.set_seed(random.randint(0, 2**31 - 1))

        self._root_rng = SeededRNG(self.seed_manager.seed)
        self.world_state = WorldState(self._root_rng)
        self.magic = magic.Magic()              # no spells carried into a new world
        self._init_world()

    # ──────────────────────────────────────────────────────────────────
    # Overworld viewport — 3×3 stitched chunks, NO border walls between chunks
    # ──────────────────────────────────────────────────────────────────

    def _load_overworld_viewport(self, player_local: tuple[int, int] | None = None):
        """
        Stitch 3x3 chunks into one seamless WorldMap.
        Monsters are persistent world-space objects — they are NOT recreated
        on every viewport shift. Only newly seen chunks get fresh monsters.
        """
        r = LOAD_RADIUS
        CW, CH = CHUNK_W, CHUNK_H
        IW = CW - 2
        IH = CH - 2
        total_w = IW * (2*r+1) + 2
        total_h = IH * (2*r+1) + 2

        grid = [["." for _ in range(total_w)] for _ in range(total_h)]
        merged_objects: dict[tuple[int,int], str] = {}
        merged_wall_torches: dict[tuple[int,int], str] = {}
        merged_sapling_growth: dict[tuple[int,int], float] = {}

        # Chunks visible in this viewport
        visible_chunks: list[tuple[int,int,int,int]] = []  # (ccx, ccy, ox, oy)

        for dcy in range(-r, r+1):
            for dcx in range(-r, r+1):
                ccx, ccy = self._cx+dcx, self._cy+dcy
                chunk = self.world_state.get_chunk(ccx, ccy, DEPTH_OVERWORLD)
                key = (ccx, ccy, DEPTH_OVERWORLD)
                if key in self._chunk_obj_cache:
                    chunk.objects = dict(self._chunk_obj_cache[key])
                if key in self._chunk_torch_cache:
                    chunk.wall_torches = dict(self._chunk_torch_cache[key])
                if key in self._chunk_tile_cache:
                    self._apply_tile_cache_to_chunk(chunk, self._chunk_tile_cache[key])
                ox = 1 + (dcx+r) * IW
                oy = 1 + (dcy+r) * IH
                visible_chunks.append((ccx, ccy, ox, oy))

                for ly in range(IH):
                    for lx in range(IW):
                        grid[oy+ly][ox+lx] = chunk.rows[1+ly][1+lx]

                for (lx, ly), sym in chunk.objects.items():
                    if 1 <= lx <= CW-2 and 1 <= ly <= CH-2:
                        merged_objects[(ox+(lx-1), oy+(ly-1))] = sym

                for (lx, ly), sym in chunk.wall_torches.items():
                    if 1 <= lx <= CW-2 and 1 <= ly <= CH-2:
                        merged_wall_torches[(ox+(lx-1), oy+(ly-1))] = sym

                chunk_saplings = self._chunk_sapling_cache.get(key, {})
                for (lx, ly), elapsed in chunk_saplings.items():
                    if 1 <= lx <= CW-2 and 1 <= ly <= CH-2:
                        merged_sapling_growth[(ox+(lx-1), oy+(ly-1))] = elapsed

        # Overworld has no hard border — the viewport scrolls infinitely.
        # Leave the outer ring as "." (grass) so no wall tiles ever appear.
        for x in range(total_w):
            grid[0][x] = "."
            grid[total_h-1][x] = "."
        for y in range(total_h):
            grid[y][0] = "."
            grid[y][total_w-1] = "."

        rows = ["".join(row) for row in grid]

        # ── Player spawn ──────────────────────────────────────────────
        if player_local is None:
            player_local = (1 + r*IW + IW//2, 1 + r*IH + IH//2)
        else:
            plx, ply = player_local
            player_local = (1 + r*IW + plx, 1 + r*IH + ply)

        self.wall_type = "rock"
        saved_hp = self.player.hp if self.player else None

        # ── Save live monsters BEFORE _build_world clears self.monsters ──
        monsters_before_build = [m for m in self.monsters if not m.is_dead()]
        # Sheep get the same treatment as monsters just above — no
        # chunk-placement data of their own to spawn fresh from here
        # (see _tick_sheep_spawning, the sole source of new sheep), so
        # this call only ever needs to carry the existing ones through.
        sheep_before_build = [s for s in self.sheep if not s.is_dead()]

        self._build_world(rows, merged_objects, [], player_local, wall_torches=merged_wall_torches)
        self._sapling_growth = merged_sapling_growth
        if saved_hp:
            self.player.hp = max(1, min(self.player.max_hp, saved_hp))

        self._viewport_iw = IW
        self._viewport_ih = IH
        self._viewport_r = r
        self._sync_open_sources(settle=True)

        # ── Spawn monsters for NEW chunks only ────────────────────────
        monsters_dir = self.project_dir / "assets" / "monster"

        new_visible_chunks = {(ccx, ccy) for (ccx, ccy, ox, oy) in visible_chunks}

        # Water symbol — monsters must not spawn on it.
        # Flat retro tile model: water is always '~'.
        _WATER = {"~", "H"}

        new_monsters = []
        for (ccx, ccy, ox, oy) in visible_chunks:
            chunk_key = (ccx, ccy)
            if chunk_key not in self._spawned_chunks:
                self._spawned_chunks.add(chunk_key)
                chunk = self.world_state.get_chunk(ccx, ccy, DEPTH_OVERWORLD)
                chunk_rows = chunk.rows
                for (mtype, mtx, mty) in chunk.monster_placements:
                    if not (1 <= mtx <= CW-2 and 1 <= mty <= CH-2):
                        continue
                    # Skip if tile is water or solid
                    if chunk_rows and chunk_rows[mty][mtx] in _WATER:
                        continue
                    if chunk_rows and chunk_rows[mty][mtx] == "#":
                        continue
                    # Night-only undead / no spawns in villages or lit areas
                    if not self._may_place_chunk_monster(
                            mtype, ox + (mtx-1), oy + (mty-1), DEPTH_OVERWORLD):
                        continue
                    cpx = (ox + (mtx-1)) * self.tile_size
                    cpy = (oy + (mty-1)) * self.tile_size
                    cls = MONSTER_CLASSES.get(mtype)
                    if cls:
                        m = cls((cpx, cpy), self.tile_size, monsters_dir,
                                scale=self.display_scale)
                        m._world_px = float(cpx)
                        m._world_py = float(cpy)
                        new_monsters.append(m)

        # ── Keep ALL existing live monsters — their pos is already valid ──
        # Do not filter by chunk membership here. _shift_viewport handles
        # distance-based despawn correctly. Filtering here uses stale _world_px
        # values relative to the old viewport and wrongly drops nearby monsters.
        self.monsters = [m for m in monsters_before_build] + new_monsters
        self.sheep = [s for s in sheep_before_build]

        self._reanchor_drops()
        self._materialize_pending_drops(DEPTH_OVERWORLD)
        self._restore_stashed_mobs(DEPTH_OVERWORLD)
        self._thaw_window_mobs(DEPTH_OVERWORLD)

    def _composite_to_chunk_local(self, gx: int, gy: int):
        """
        Inverse of the per-chunk stitching loop used by _load_*_viewport:
        convert a composite/stitched grid coordinate (what self.world.rows
        actually uses) into (ccx, ccy, depth, local_lx, local_ly) — the
        chunk that owns this tile and its coordinate within chunk.rows
        (using the SAME indexing chunk.rows uses, border included at 0).

        Used to persist tile edits (e.g. a broken wall) back into the
        correct chunk's cache, since self.world.rows is just a temporary
        merged view rebuilt fresh every time chunks are stitched.
        """
        r  = self._viewport_r
        IW = self._viewport_iw
        IH = self._viewport_ih

        chunk_idx_x = (gx - 1) // IW
        dcx = chunk_idx_x - r
        local_lx = 1 + ((gx - 1) % IW)
        ccx = self._cx + dcx

        chunk_idx_y = (gy - 1) // IH
        dcy = chunk_idx_y - r
        local_ly = 1 + ((gy - 1) % IH)
        ccy = self._cy + dcy

        return ccx, ccy, local_lx, local_ly

    def _record_tile_edit(self, gx: int, gy: int, new_char: str):
        """
        Persist a tile-character edit (e.g. wall broken to dirt) into the
        owning chunk's cache so it survives leaving the area, saving, and
        reloading — mirrors how _chunk_obj_cache persists object edits.
        """
        ccx, ccy, local_lx, local_ly = self._composite_to_chunk_local(gx, gy)
        key = (ccx, ccy, self.current_depth)
        if key not in self._chunk_tile_cache:
            self._chunk_tile_cache[key] = {}
        self._chunk_tile_cache[key][(local_lx, local_ly)] = new_char
        if self.world is not None:
            self.world.liquid_src.discard((gx, gy))     # any ordinary edit ends an "open" source

    def _record_open_source(self, gx: int, gy: int, ch: str, ground: str | None = None):
        """A water ("~") / lava ("A") source the player poured on bare FLOOR.  Saved in the tile
        cache as "<" / "a" (applied back to "~" / "A" when the chunk loads) so it keeps flowing
        over floors after a save or a chunk change.  Sources poured into a dug hole are saved as
        plain "~" / "A" and stay contained in holes, exactly as before.

        For water, `ground` is the floor tile that was there before the pour; it is appended to
        the marker ("<." for grass) so scooping the source restores that floor instead of dirt."""
        ccx, ccy, local_lx, local_ly = self._composite_to_chunk_local(gx, gy)
        key = (ccx, ccy, self.current_depth)
        if ch == "~":
            mark = OPEN_WATER_MARK + (ground or "")
        else:
            mark = OPEN_LAVA_MARK
        self._chunk_tile_cache.setdefault(key, {})[(local_lx, local_ly)] = mark
        self._open_src_version = getattr(self, "_open_src_version", 0) + 1
        if self.world is not None:
            self.world.liquid_src.add((gx, gy))

    def _open_source_ground(self, gx: int, gy: int, default: str = "M") -> str:
        """The floor tile an open water source was poured onto, read back from its saved marker
        ("<." -> "."). Falls back to `default` for a hole-source or an old bare "<" marker."""
        ccx, ccy, local_lx, local_ly = self._composite_to_chunk_local(gx, gy)
        mark = self._chunk_tile_cache.get((ccx, ccy, self.current_depth), {}).get((local_lx, local_ly))
        if isinstance(mark, str) and mark.startswith(OPEN_WATER_MARK) and len(mark) > 1:
            return mark[1]
        return default

    def _sync_open_sources(self, settle: bool = False):
        """Rebuild world.liquid_src (the sources that flow over floors) from the tile cache
        whenever the world was re-stitched (a new WorldMap) or a source was poured.
        settle=True: the world was JUST rebuilt (_build_world already adopted it, but with an
        empty liquid_src because the viewport info is only known afterwards) -> re-settle the
        flow now, so puddles are there at once instead of vanishing and slowly re-growing."""
        world = self.world
        if world is None or not hasattr(self, "_viewport_r"):
            return
        stamp = (id(world.rows), getattr(self, "_open_src_version", 0), self.current_depth)
        if getattr(world, "_open_src_stamp", None) == stamp:
            return
        world._open_src_stamp = stamp
        r, IW, IH = self._viewport_r, self._viewport_iw, self._viewport_ih
        found = set()
        for (ccx, ccy, d), edits in self._chunk_tile_cache.items():
            if d != self.current_depth:
                continue
            ix, iy = ccx - self._cx + r, ccy - self._cy + r
            if not (0 <= ix <= 2 * r and 0 <= iy <= 2 * r):
                continue
            for (lx, ly), ch in edits.items():
                if (isinstance(ch, str) and ch.startswith(OPEN_WATER_MARK)) or ch == OPEN_LAVA_MARK:
                    gx, gy = 1 + ix * IW + (lx - 1), 1 + iy * IH + (ly - 1)
                    if 0 <= gx < world.w and 0 <= gy < world.h and world.rows[gy][gx] in "~A":
                        found.add((gx, gy))
        if found != world.liquid_src:
            changed = found ^ world.liquid_src
            world.liquid_src.clear()
            world.liquid_src.update(found)
            world.mark_water_dirty(list(changed))       # floor puddles lose / gain their shore look
            self.water.poke()
            self.lava.poke()
            if settle:
                self.water._hard_reset(world)
                self.lava._hard_reset(world)

    def _apply_tile_cache_to_chunk(self, chunk, tile_edits: dict):
        """
        Mutate chunk.rows in place to apply cached tile-character edits
        (e.g. a wall broken into dirt). Idempotent — re-applying the same
        edits to an already-edited chunk is a harmless no-op for those
        tiles, since the row is rebuilt from the same target characters.
        """
        rows = chunk.rows
        for (local_lx, local_ly), new_char in tile_edits.items():
            if not (0 <= local_ly < len(rows)):
                continue
            row = rows[local_ly]
            if not (0 <= local_lx < len(row)):
                continue
            if isinstance(new_char, str) and new_char.startswith(OPEN_WATER_MARK):
                new_char = "~"          # source poured on the FLOOR (marker may carry its old ground)
            elif new_char == OPEN_LAVA_MARK:
                new_char = "A"          # lava source poured on the FLOOR
            # NB: a plain "w" is watered FARMLAND and must stay as is (never turn it into water)
            if row[local_lx] == new_char:
                continue
            rows[local_ly] = row[:local_lx] + new_char + row[local_lx + 1:]

    def _local_to_world(self, gx: int, gy: int) -> tuple[int, int]:
        """Convert composite grid coords → VISUAL world tile coords.

        Visual coords are continuous — exactly 1 unit per tile, no gaps at
        chunk borders.  Border wall tiles (lx=0, lx=CHUNK_W-1 etc.) are never
        walkable so they are excluded from the coordinate space entirely.

        Formula:
          chunk_index = (gx-1) // IW
          dcx         = chunk_index - r
          lx_0based   = (gx-1) % IW          (0..IW-1)
          wx          = (_cx+dcx)*IW + lx_0based

        Chunk 0 → wx 0..IW-1, Chunk 1 → wx IW..2*IW-1, etc.
        Moving one tile always changes wx by exactly 1.
        """
        r  = self._viewport_r
        IW = self._viewport_iw
        IH = self._viewport_ih
        # X
        chunk_idx_x = (gx - 1) // IW
        dcx         = chunk_idx_x - r
        lx          = (gx - 1) % IW          # 0-based interior tile
        wx          = (self._cx + dcx) * IW + lx
        # Y
        chunk_idx_y = (gy - 1) // IH
        dcy         = chunk_idx_y - r
        ly          = (gy - 1) % IH
        wy          = (self._cy + dcy) * IH + ly
        return wx, wy

    def _world_to_local(self, wx: int, wy: int) -> tuple[int, int]:
        """
        Inverse of _local_to_world: stable world tile coords → composite
        grid coords in whatever viewport is CURRENTLY loaded (reads
        self._cx/self._cy at call time, same as the forward direction
        reads them). Only meaningful for a world tile that's actually
        within the currently-loaded 3x3 window — see
        _snapshot_drop_world_positions/_restore_drop_local_positions,
        the one place this is used, for why that's fine even when it
        isn't (the result is just off-screen, not invalid).
        """
        r  = self._viewport_r
        IW = self._viewport_iw
        IH = self._viewport_ih
        abs_chunk_x = wx // IW
        lx          = wx % IW
        dcx         = abs_chunk_x - self._cx
        gx          = (dcx + r) * IW + lx + 1
        abs_chunk_y = wy // IH
        ly          = wy % IH
        dcy         = abs_chunk_y - self._cy
        gy          = (dcy + r) * IH + ly + 1
        return gx, gy

    def _snapshot_drop_world_positions(self, depth: int):
        """
        Capture every ground item drop ON `depth` in stable WORLD pixel
        terms (world tile + the exact sub-tile pixel offset it had) —
        pair with _restore_drop_local_positions() around anything that
        rebuilds `depth`'s viewport from scratch with a new center
        (_cx/_cy jumping straight to a new value) rather than sliding by
        one chunk. _shift_viewport already keeps drops correctly
        anchored for an ordinary slide, by nudging every drop's local
        (x, y) by the same pixel delta the tiles themselves move by —
        see the comment there. A full rebuild isn't a slide, though:
        there's no single pixel delta that could keep every existing
        drop in the right place, since the new viewport is centered
        somewhere with no fixed relationship to the old one (respawn
        always re-centers the OVERWORLD on the world's original spawn
        chunk). Converting to world coordinates first sidesteps that —
        a world tile doesn't move just because the viewport re-centered
        around it.

        `depth` is explicit rather than reading self.current_depth,
        since the two can disagree at the exact moment this needs
        calling — respawning from a death in a dungeon rebuilds the
        OVERWORLD (see _init_world), while self.current_depth may still
        say otherwise until that rebuild actually sets it. Drops on any
        OTHER depth are left out entirely: they're not part of this
        rebuild, and reinterpreting their position against a viewport
        for a different depth would just be wrong (see item_drops.py's
        module docstring on why depth matters at all here).
        """
        ts = self.tile_size
        snapshot = []
        for drop in self.item_drops.drops:
            if drop.depth != depth:
                continue
            gx, gy = int(drop.x // ts), int(drop.y // ts)
            frac_x, frac_y = drop.x - gx * ts, drop.y - gy * ts
            wx, wy = self._local_to_world(gx, gy)
            snapshot.append((drop, wx, wy, frac_x, frac_y))
        return snapshot

    def _restore_drop_local_positions(self, snapshot):
        """Second half of _snapshot_drop_world_positions — call AFTER
        the viewport rebuild, once self._cx/self._cy point at the new
        center for that same depth. Mutates each drop's x/y in place;
        nothing else about it (depth, velocity, bounce phase, age,
        pickup-delay) is touched."""
        ts = self.tile_size
        for drop, wx, wy, frac_x, frac_y in snapshot:
            gx, gy = self._world_to_local(wx, wy)
            drop.x = gx * ts + frac_x
            drop.y = gy * ts + frac_y

    # ── Monsters/sheep across a re-centred viewport (death + respawn) ───────
    #
    # Monsters and sheep are live objects positioned in the CURRENT
    # viewport's screen space, so when a rebuild RE-CENTRES the viewport
    # (a bed in another chunk, the world spawn, another depth) their
    # positions stop meaning anything. Respawning used to dodge that by
    # throwing them all away -- together with the record of which chunks had
    # already spawned theirs -- so the whole population was re-rolled and the
    # monsters that had just killed you vanished. These keep them instead:
    # note each one's STABLE world position before the rebuild and put it
    # back relative to the rebuilt viewport afterwards (the same trick as the
    # item-drop pair above).

    def _snapshot_mob_world_positions(self) -> list:
        """[(kind, mob, wx, wy, frac_x, frac_y), ...] for every live monster
        and sheep on the CURRENT depth, as a stable world tile plus the pixel
        offset inside it. kind is "monster" or "sheep". Dead ones are left
        out, and so are ones still playing their death animation: the rebuild
        resets the "loot already dropped" bookkeeping, so carrying a dying
        creature across could pay out its loot a second time -- and it is
        about to vanish anyway."""
        ts = self.tile_size
        snapshot = []
        for kind, mobs in (("monster", self.monsters), ("sheep", self.sheep)):
            for mob in mobs:
                if mob.is_dead() or mob.is_dying():
                    continue
                gx, gy = int(mob.rect.centerx // ts), int(mob.rect.centery // ts)
                frac_x, frac_y = mob.rect.centerx - gx * ts, mob.rect.centery - gy * ts
                wx, wy = self._local_to_world(gx, gy)
                snapshot.append((kind, mob, wx, wy, frac_x, frac_y))
        return snapshot

    def _calm_mobs(self) -> None:
        """Make every mob, live or frozen in an unloaded chunk, forget who it was after.  It has
        to notice you again (close enough, with a clear line of sight)."""
        frozen = [entry[1] for entries in self._chunk_mobs.values() for entry in entries]
        for mob in [*self.monsters, *frozen]:
            if hasattr(mob, "_drop_target"):
                mob._drop_target()
                mob._lose_aggro()
                self._reset_mob_nav_cache(mob)

    def _stash_mobs(self, depth: int):
        """Take every live monster/sheep off the field and remember them as
        belonging to `depth`, by world position, until the viewport for that
        depth is next built (_restore_stashed_mobs). Nothing is lost: if the
        respawn is on the same depth they are back before the next frame."""
        self._calm_mobs()                  # you died or changed level: every chase is over
        self._stash_carts(depth)
        self._release_all_animal_leads()   # leads are not carried between levels: you get them back
        self.villages.retire_all()        # villagers freeze at their exact position (not in the stash)
        snapshot = self._snapshot_mob_world_positions()
        self.monsters.clear()
        self.sheep.clear()
        if snapshot:
            self._stashed_mobs[depth] = snapshot
        else:
            self._stashed_mobs.pop(depth, None)

    @staticmethod
    def _reset_mob_nav_cache(mob):
        """Forget whatever a monster/sheep remembers in the OLD viewport's
        tile coordinates (its path, wander target, stuck-check anchors).
        Meaningless once the viewport has been re-centred; they re-derive
        within a fraction of a second."""
        if hasattr(mob, "_path"):
            mob._path = []
        for attr in ("_wander_target", "_last_goal", "_unreachable_goal"):
            if hasattr(mob, attr):
                setattr(mob, attr, None)
        for attr in ("_last_pos", "_steer_anchor"):
            if hasattr(mob, attr):
                setattr(mob, attr, pygame.Vector2(mob.pos))

    def _restore_stashed_mobs(self, depth: int):
        """Put back the monsters/sheep stashed for `depth`, positioned
        relative to the viewport that has JUST been built. Called at the end
        of both viewport loaders (next to _materialize_pending_drops), once
        _cx/_cy and the player are final. A mob whose chunk is not inside the
        new window is not dropped and not left outside the grid: it is frozen
        in its own chunk (see _freeze_mob) until that chunk loads."""
        self._restore_stashed_carts(depth)
        snapshot = self._stashed_mobs.pop(depth, None)
        if not snapshot:
            return
        for kind, mob, wx, wy, frac_x, frac_y in snapshot:
            self._thaw_or_freeze(kind, mob, wx, wy, frac_x, frac_y, depth)
        self._sync_player_world_pos()

    # ── Chunk residency for monsters/sheep (Minecraft rules) ─────────────

    def _mob_tile_loaded(self, mob) -> bool:
        """Is the chunk this mob stands in part of the loaded window? Every world position
        inside a loaded chunk maps to composite tile 1..w-2; tile 0 / w-1 is the outer border,
        which belongs to a chunk that is NOT loaded."""
        ts = self.tile_size
        tx, ty = int(mob.rect.centerx) // ts, int(mob.rect.centery) // ts
        return 1 <= tx <= self.world.w - 2 and 1 <= ty <= self.world.h - 2

    def _mob_world_entry(self, kind, mob):
        ts = self.tile_size
        # Float centre from pos (not the int rect) so the sub-pixel position survives exactly.
        cx, cy = mob.pos.x + mob.rect.w / 2.0, mob.pos.y + mob.rect.h / 2.0
        gx, gy = int(cx // ts), int(cy // ts)
        fx, fy = cx - gx * ts, cy - gy * ts
        wx, wy = self._local_to_world(gx, gy)
        return (kind, mob, wx, wy, fx, fy)

    def _freeze_mob(self, kind, mob, depth: int | None = None) -> None:
        """Take a mob out of the live lists and keep it in the store of the chunk it stands
        in, at its exact world position. Valid straight after a viewport shift: the mob has
        been moved by the same exact pixel delta as the grid, so its position is still exact."""
        depth = self.current_depth if depth is None else depth
        entry = self._mob_world_entry(kind, mob)
        key = (entry[2] // self._viewport_iw, entry[3] // self._viewport_ih, depth)
        self._chunk_mobs.setdefault(key, []).append(entry)

    def _freeze_unloaded_mobs(self) -> None:
        """Freeze every monster/sheep whose chunk is no longer loaded. Run right after each
        viewport shift (before any AI can touch them) and every frame. Villagers are not
        handled here (VillageManager.freeze_outside does the same for them). Mobs that are
        playing their death animation just finish it."""
        if self.world is None or self.player is None:
            return
        for kind, lst in (("monster", self.monsters), ("sheep", self.sheep)):
            keep = []
            for mob in lst:
                if (getattr(mob, "is_villager", False) or mob.is_dying() or mob.is_dead()
                        or self._mob_tile_loaded(mob)):
                    keep.append(mob)
                else:
                    self._freeze_mob(kind, mob)
            lst[:] = keep

    def _thaw_or_freeze(self, kind, mob, wx, wy, frac_x, frac_y, depth: int) -> None:
        """Place a mob given by a stable world position into the CURRENT viewport if its chunk
        is loaded, otherwise (re)freeze it in its chunk's store. Brings the mob up to the
        current display scale first (it may have been frozen at another one)."""
        ts = self.tile_size
        old_ts = getattr(mob, "tile_size", ts)
        if old_ts != ts or getattr(mob, "scale", self.display_scale) != self.display_scale:
            k = ts / max(1, old_ts)
            frac_x, frac_y = frac_x * k, frac_y * k
            mob.rescale(ts, self.display_scale)
        gx, gy = self._world_to_local(wx, wy)
        if not (1 <= gx <= self.world.w - 2 and 1 <= gy <= self.world.h - 2):
            key = (wx // self._viewport_iw, wy // self._viewport_ih, depth)
            self._chunk_mobs.setdefault(key, []).append((kind, mob, wx, wy, frac_x, frac_y))
            return
        mob.pos.update(gx * ts + frac_x - mob.rect.w / 2.0, gy * ts + frac_y - mob.rect.h / 2.0)
        mob.rect.x, mob.rect.y = int(mob.pos.x), int(mob.pos.y)
        mob._world_px, mob._world_py = float(mob.pos.x), float(mob.pos.y)
        self._reset_mob_nav_cache(mob)
        if hasattr(mob, "on_thaw"):             # bosses drop spells that belong to the old view
            mob.on_thaw()
        (self.monsters if kind == "monster" else self.sheep).append(mob)

    def _thaw_chunks(self, chunk_keys, depth: int) -> None:
        """Bring back the frozen mobs of these chunks (called when chunks enter the window)."""
        for (ccx, ccy) in chunk_keys:
            entries = self._chunk_mobs.pop((ccx, ccy, depth), None)
            for kind, mob, wx, wy, fx, fy in entries or ():
                self._thaw_or_freeze(kind, mob, wx, wy, fx, fy, depth)

    def _thaw_window_mobs(self, depth: int) -> None:
        """After a full viewport (re)build: thaw every chunk of the new window."""
        r = self._viewport_r
        self._thaw_chunks([(self._cx + dx, self._cy + dy)
                           for dy in range(-r, r + 1) for dx in range(-r, r + 1)], depth)

    def _frozen_mob_entries(self, depth: int) -> list:
        """Frozen (kind, mob, wx, wy, fx, fy) tuples of one depth, for saving the game."""
        out = []
        for (kx, ky, d), entries in self._chunk_mobs.items():
            if d == depth:
                out.extend(entries)
        return out

    def _reanchor_drops(self) -> None:
        """Move EVERY drop (all depths) along when the viewport centre changes, whether it slid
        or was rebuilt (stairs, respawn).  Without this, loot lands whole chunks away."""
        ax, ay = self._drop_anchor
        dx = (ax - self._cx) * (CHUNK_W - 2) * self.tile_size
        dy = (ay - self._cy) * (CHUNK_H - 2) * self.tile_size
        if dx or dy:
            for drop in self.item_drops.drops:
                drop.x += dx
                drop.y += dy
        self._drop_anchor = (self._cx, self._cy)

    def _materialize_pending_drops(self, depth: int):
        """
        Spawn live ItemDrop objects for every drop a save file had on
        `depth`, once that depth's viewport is actually loaded and
        self._cx/self._cy are correct FOR THAT DEPTH — see
        _load_overworld_viewport/_load_dungeon_at_tile (both call this
        at the very end, after _build_world has settled _cx/_cy) and
        SaveManager._apply_save_data (which calls it once right after
        Step 3, for whichever depth the save itself was on).

        Why not just spawn everything at load time regardless of
        depth: self._cx/self._cy is ONE shared pair of instance
        attributes representing wherever the CURRENTLY ACTIVE depth's
        viewport is centered — it is not tracked per-depth. Converting
        a drop's stable (wx, wy) to local coordinates only produces a
        result that's actually correct once *that drop's own depth* is
        the one whose viewport last loaded (which is exactly when this
        function's caller sets _cx/_cy for it). Converting too early,
        against whatever depth happens to be active at that moment,
        would silently misplace it the same way saving raw local
        coordinates in the first place would have — see save_manager's
        item_drops serialisation comment for the general version of
        this problem.

        Safe to call unconditionally (including during completely
        ordinary gameplay, not just after a load) — self._pending_drop_spawns
        only ever has entries right after SaveManager populates it, and
        pop() with a default means every other call is a no-op dict
        lookup. Popping (not just reading) is what stops a depth's
        drops from being re-spawned every time the player revisits it
        later in the same session — one-shot per load, same pattern as
        _spawned_chunks tracking which chunks already had their
        monsters placed.
        """
        pending = getattr(self, "_pending_drop_spawns", None)
        if not pending:
            return
        entries = pending.pop(depth, None)
        if not entries:
            return
        ts = self.tile_size
        for entry in entries:
            gx, gy = self._world_to_local(entry["wx"], entry["wy"])
            drop = self.item_drops.spawn(
                entry["item_name"], entry["count"],
                gx * ts + entry["frac_x"], gy * ts + entry["frac_y"],
                toss=False,   # spawn already-settled — see save_manager's
                              # item_drops comment on why in-flight bounce
                              # physics is deliberately not preserved
                depth=depth, tile_size=ts, scale=self.display_scale,
                # Older saves have neither key: a plain, undamaged drop.
                torch_seconds_remaining=entry.get("torch_seconds_remaining"),
                uses_remaining=entry.get("uses_remaining"),
            )
            # toss=False already sets vx/vy/vz=0 and settled=True (see
            # ItemDrop.__init__) — just need can_pick_up to be
            # immediately True rather than waiting out PICKUP_DELAY as
            # if this were a brand new drop the player just made.
            drop.age = 999.0
            # Resume the despawn clock where the save left it (0 for older saves).
            drop.life = float(entry.get("despawn_age", 0.0) or 0.0)

    def _wkey(self, tile: tuple[int, int]) -> tuple[int, int, int]:
        """
        Convert a LOCAL viewport tile into the stable key used by
        per-tile state dicts that must survive both chunk-viewport
        shifts AND depth changes: _furnace_state, _lever_is_on /
        _lever_toggle_time, _object_hp, and _sign_text.

        world.objects (and therefore every (tx, ty) you get from it, or
        from a mouse click, or from the render loop) is keyed by LOCAL
        composite-grid coordinates — stable only until the next chunk
        transition re-centers the 3x3 viewport (see _shift_viewport),
        at which point the SAME physical tile maps to a different local
        (tx, ty). world.objects/wall_torches/_sapling_growth all get
        explicitly re-keyed when that happens (_shift_viewport step 2);
        a dict that ISN'T part of that shift silently "detaches" from
        its object the instant the player leaves its chunk — e.g. a
        furnace keeps smelting fine (_tick_furnaces iterates
        _furnace_state directly and never needed local coords), but a
        lookup keyed by the new local (tx, ty) now misses, so it
        renders as if it were never lit.

        _local_to_world's (wx, wy) doesn't move when the viewport
        shifts, so keying by that instead fixes it. Depth is folded in
        too since dungeon chunk coordinates are deliberately aligned
        1:1 with the overworld chunk directly above them (see
        _get_dungeon_coords_for_stair) — without it, a furnace at the
        surface and another one straight down in a mineshaft at the
        same (wx, wy) would collide on one dict entry.
        """
        wx, wy = self._local_to_world(*tile)
        return (wx, wy, self.current_depth)

    # ──────────────────────────────────────────────────────────────────
    # Dungeon loading
    # ──────────────────────────────────────────────────────────────────

    def _get_dungeon_coords_for_stair(self, wx: int, wy: int) -> tuple[int, int]:
        """
        Return the dungeon chunk (cx, cy) for an overworld stair at (wx, wy).

        3-D earth model: the dungeon chunk is DIRECTLY BELOW the overworld
        chunk that contains the stair.  Chunk coords are the same at all depths
        — only the depth level changes.  This makes wx/wy coords identical above
        and below every stair entrance.
        """
        # wx/wy are now visual coords: cx = wx // IW
        IW = self._viewport_iw
        IH = self._viewport_ih
        dcx = wx // IW
        dcy = wy // IH
        return dcx, dcy

    def _sync_player_world_pos(self):
        """
        Recompute absolute world-pixel positions for the player AND all monsters
        from the current viewport base offset.  Call this only when _cx/_cy and
        all pos values are fully settled (after _load_viewport + player teleport).
        Never call this mid-frame; use delta tracking for per-frame movement.
        """
        if self.player is None:
            return
        r   = self._viewport_r
        IW  = self._viewport_iw
        IH  = self._viewport_ih
        base_wx = (self._cx - r) * IW * self.tile_size - self.tile_size
        base_wy = (self._cy - r) * IH * self.tile_size - self.tile_size
        self.player._world_px = self.player.pos.x + base_wx
        self.player._world_py = self.player.pos.y + base_wy
        # Reset last-pos so the per-frame delta doesn't fire a huge jump next frame
        self._player_last_px = self.player.pos.x
        self._player_last_py = self.player.pos.y
        for m in self.monsters:
            m._world_px = m.pos.x + base_wx
            m._world_py = m.pos.y + base_wy
        for s in self.sheep:
            s._world_px = s.pos.x + base_wx
            s._world_py = s.pos.y + base_wy

    def _player_world_tile(self) -> tuple[float, float, int, int]:
        """
        Return (wx_f, wy_f, wx_i, wy_i) — the player's world tile position.

        Uses rect.x // tile_size for the integer tile — this is always exact
        because rect.x is always a multiple of tile_size when aligned to grid.
        float version uses center for smooth HUD display only.
        """
        r  = self._viewport_r
        IW = self._viewport_iw
        IH = self._viewport_ih
        ts = self.tile_size
        # Integer tile: use rect.x (topleft) // tile_size — exact, no rounding needed
        gx_i = self.player.rect.x // ts
        gy_i = self.player.rect.y // ts
        wx_i, wy_i = self._local_to_world(gx_i, gy_i)
        # Float version: use the exact integer tile + sub-tile fraction.
        # This is always consistent with _local_to_world regardless of IW vs CHUNK_W.
        sub_x = (self.player.rect.centerx % ts) / ts
        sub_y = (self.player.rect.centery % ts) / ts
        wx_f  = float(wx_i) + sub_x
        wy_f  = float(wy_i) + sub_y
        return wx_f, wy_f, wx_i, wy_i

    def _load_dungeon_viewport(self, spawn_stair: str = "u",
                               target_local: tuple[int, int] | None = None,
                               depth: int | None = None):
        """
        Stitch a 3×3 grid of dungeon chunks (exactly like _load_overworld_viewport)
        so the dungeon expands seamlessly with no hard borders.

        target_local — local (lx, ly) inside the CENTER chunk where the stair is.
        """
        if depth is None:
            depth = self.current_depth

        r = LOAD_RADIUS
        CW, CH = CHUNK_W, CHUNK_H
        IW = CW - 2
        IH = CH - 2
        total_w = IW * (2*r+1) + 2
        total_h = IH * (2*r+1) + 2

        grid = [["#" for _ in range(total_w)] for _ in range(total_h)]
        merged_objects: dict[tuple[int,int], str] = {}
        merged_wall_torches: dict[tuple[int,int], str] = {}
        visible_chunks_dungeon: list[tuple[int,int,int,int]] = []

        for dcy in range(-r, r+1):
            for dcx in range(-r, r+1):
                ccx, ccy = self._cx+dcx, self._cy+dcy
                chunk = self.world_state.get_chunk(ccx, ccy, depth)

                # Restore cached object state (chests opened, etc.)
                key = (ccx, ccy, depth)
                if key in self._chunk_obj_cache:
                    chunk.objects = dict(self._chunk_obj_cache[key])
                if key in self._chunk_torch_cache:
                    chunk.wall_torches = dict(self._chunk_torch_cache[key])

                # Restore cached tile edits (broken walls -> dirt, etc.)
                if key in self._chunk_tile_cache:
                    self._apply_tile_cache_to_chunk(chunk, self._chunk_tile_cache[key])

                ox = 1 + (dcx+r) * IW
                oy = 1 + (dcy+r) * IH

                for ly in range(IH):
                    for lx in range(IW):
                        grid[oy+ly][ox+lx] = chunk.rows[1+ly][1+lx]

                for (lx, ly), sym in chunk.objects.items():
                    if 1 <= lx <= CW-2 and 1 <= ly <= CH-2:
                        merged_objects[(ox+(lx-1), oy+(ly-1))] = sym

                for (lx, ly), sym in chunk.wall_torches.items():
                    if 1 <= lx <= CW-2 and 1 <= ly <= CH-2:
                        merged_wall_torches[(ox+(lx-1), oy+(ly-1))] = sym

                visible_chunks_dungeon.append((ccx, ccy, ox, oy))

        # Hard outer border
        for x in range(total_w):
            grid[0][x] = "#"
            grid[total_h-1][x] = "#"
        for y in range(total_h):
            grid[y][0] = "#"
            grid[y][total_w-1] = "#"

        rows = ["".join(row) for row in grid]

        # Find stair spawn in composite coords
        # target_local is in center-chunk local space → convert to composite
        if target_local is not None:
            tlx, tly = target_local
            comp_tlx = 1 + r*IW + (tlx - 1)
            comp_tly = 1 + r*IH + (tly - 1)
            spawn = self._find_stair_spawn_at(rows, merged_objects,
                                              spawn_stair, (comp_tlx, comp_tly))
        else:
            spawn = self._find_stair_spawn(rows, merged_objects, spawn_stair)

        if spawn is None:
            spawn = (1 + r*IW + IW//2, 1 + r*IH + IH//2)

        self.wall_type = wall_type_for_depth(depth)
        saved_hp = self.player.hp if self.player else None

        # Save live monsters before _build_world wipes self.monsters
        monsters_before_build = [m for m in self.monsters if not m.is_dead()]

        self._build_world(rows, merged_objects, [], spawn, spawn_tile=spawn, wall_torches=merged_wall_torches)
        # Dungeons never have saplings (overworld-only, see _place_block /
        # _tick_sapling_growth) — clear any stale overworld timers rather
        # than carry them into a scope where they can never matter.
        self._sapling_growth = {}
        if saved_hp:
            self.player.hp = max(1, min(self.player.max_hp, saved_hp))

        self._viewport_iw = IW
        self._viewport_ih = IH
        self._viewport_r  = r
        self._sync_open_sources(settle=True)

        # ── Spawn monsters for newly exposed strip chunk(s) ────────────

        # ── Spawn monsters for NEW dungeon chunks only ─────────────────
        # Mirrors _load_overworld_viewport exactly: track visible chunks,
        # spawn fresh monsters for unseen ones, translate existing ones.
        monsters_dir = self.project_dir / "assets" / "monster"

        # Use a depth-scoped spawned-chunks set so dungeon/deep are independent
        depth_spawn_key = f"_spawned_chunks_d{depth}"
        if not hasattr(self, depth_spawn_key):
            setattr(self, depth_spawn_key, set())
        spawned = getattr(self, depth_spawn_key)

        new_visible = {(ccx, ccy) for (ccx, ccy, ox, oy) in visible_chunks_dungeon}

        base_wx = (self._cx - r) * IW * self.tile_size - self.tile_size
        base_wy = (self._cy - r) * IH * self.tile_size - self.tile_size

        new_monsters = []
        for (ccx, ccy, ox, oy) in visible_chunks_dungeon:
            chunk_key = (ccx, ccy)
            if chunk_key not in spawned:
                spawned.add(chunk_key)
                chunk2 = self.world_state.get_chunk(ccx, ccy, depth)
                chunk_rows = chunk2.rows
                for (mtype, mtx, mty) in chunk2.monster_placements:
                    if not (1 <= mtx <= CW-2 and 1 <= mty <= CH-2):
                        continue
                    # Skip solid tiles (walls, water)
                    if chunk_rows and chunk_rows[mty][mtx] in ("#", "V"):
                        continue
                    cpx = (ox + (mtx-1)) * self.tile_size
                    cpy = (oy + (mty-1)) * self.tile_size
                    cls = MONSTER_CLASSES.get(mtype)
                    if cls:
                        m = cls((cpx, cpy), self.tile_size, monsters_dir,
                                scale=self.display_scale)
                        m._world_px = m.pos.x + base_wx
                        m._world_py = m.pos.y + base_wy
                        new_monsters.append(m)
                self._spawn_chunk_carts(chunk2, ox, oy)   # the mineshaft's default minecart

        # ── Keep ALL existing live monsters — pos is already valid ──────
        self.monsters = [m for m in monsters_before_build] + new_monsters
        self._refresh_cart_solids()

        # This loader is the one every staircase uses: bring back everything left on this level
        # (loot, parked carts, stashed and frozen monsters).
        self._reanchor_drops()
        self._materialize_pending_drops(depth)
        self._restore_stashed_mobs(depth)
        self._thaw_window_mobs(depth)

    def _load_dungeon(self, spawn_stair: str = "u", depth: int | None = None,
                      target_local: tuple[int, int] | None = None):
        """
        Load dungeon as a seamless 3×3 stitched viewport (same as overworld).
        target_local — local (lx, ly) inside the center chunk for the entry stair.
        """
        if depth is None:
            depth = self.current_depth
        self._load_dungeon_viewport(spawn_stair=spawn_stair,
                                    target_local=target_local,
                                    depth=depth)

    def _load_dungeon_at_tile(self, depth: int, tile_lx: int, tile_ly: int):
        """
        Load a dungeon/deep viewport and place the player at EXACTLY
        tile (tile_lx, tile_ly) inside the center chunk — no stair search.
        Used by save/load so the player always reappears at the precise
        tile they were standing on, even in the middle of a dungeon room.
        """
        r  = LOAD_RADIUS
        IW = CHUNK_W - 2
        IH = CHUNK_H - 2

        # tile_lx/ly are 0-based interior coords (0..IW-1, 0..IH-1) — visual coords.
        # Composite grid: center chunk inner origin = 1 + r*IW.
        # No -1 offset needed since tile_lx is already 0-based.
        comp_x = 1 + r * IW + max(0, min(IW - 1, tile_lx))
        comp_y = 1 + r * IH + max(0, min(IH - 1, tile_ly))

        self.current_depth = depth
        self.wall_type = wall_type_for_depth(depth)

        # Build the 3×3 stitched dungeon grid (same as _load_dungeon_viewport)
        total_w = IW * (2*r+1) + 2
        total_h = IH * (2*r+1) + 2
        grid = [["#" for _ in range(total_w)] for _ in range(total_h)]
        merged_objects: dict = {}
        merged_wall_torches: dict = {}
        visible_chunks: list = []

        for dcy in range(-r, r+1):
            for dcx in range(-r, r+1):
                ccx, ccy = self._cx + dcx, self._cy + dcy
                chunk = self.world_state.get_chunk(ccx, ccy, depth)
                key = (ccx, ccy, depth)
                if key in self._chunk_obj_cache:
                    chunk.objects = dict(self._chunk_obj_cache[key])
                if key in self._chunk_torch_cache:
                    chunk.wall_torches = dict(self._chunk_torch_cache[key])
                if key in self._chunk_tile_cache:
                    self._apply_tile_cache_to_chunk(chunk, self._chunk_tile_cache[key])
                ox = 1 + (dcx + r) * IW
                oy = 1 + (dcy + r) * IH
                for ly in range(IH):
                    for lx in range(IW):
                        grid[oy + ly][ox + lx] = chunk.rows[1 + ly][1 + lx]
                for (lx, ly), sym in chunk.objects.items():
                    if 1 <= lx <= CHUNK_W - 2 and 1 <= ly <= CHUNK_H - 2:
                        merged_objects[(ox + (lx - 1), oy + (ly - 1))] = sym
                for (lx, ly), sym in chunk.wall_torches.items():
                    if 1 <= lx <= CHUNK_W - 2 and 1 <= ly <= CHUNK_H - 2:
                        merged_wall_torches[(ox + (lx - 1), oy + (ly - 1))] = sym
                visible_chunks.append((ccx, ccy, ox, oy))

        # Hard outer border
        for x in range(total_w):
            grid[0][x] = "#"
            grid[total_h - 1][x] = "#"
        for y in range(total_h):
            grid[y][0] = "#"
            grid[y][total_w - 1] = "#"

        rows = ["".join(row) for row in grid]

        # If the saved tile is a wall (shouldn't happen, but defensive)
        # walk outward to find the nearest open floor tile
        spawn = (comp_x, comp_y)
        if 0 <= comp_y < len(rows) and 0 <= comp_x < len(rows[0]):
            if rows[comp_y][comp_x] == "#":
                for dist in range(1, 6):
                    found = False
                    for dy in range(-dist, dist + 1):
                        for dx in range(-dist, dist + 1):
                            nx, ny = comp_x + dx, comp_y + dy
                            if 0 <= ny < len(rows) and 0 <= nx < len(rows[0]):
                                if rows[ny][nx] != "#":
                                    spawn = (nx, ny)
                                    found = True
                                    break
                        if found:
                            break
                    if found:
                        break

        saved_hp = self.player.hp if self.player else None
        self._build_world(rows, merged_objects, [], spawn, spawn_tile=spawn, wall_torches=merged_wall_torches)
        # Dungeons never have saplings (overworld-only, see _place_block /
        # _tick_sapling_growth) — clear any stale overworld timers rather
        # than carry them into a scope where they can never matter.
        self._sapling_growth = {}
        if saved_hp:
            self.player.hp = max(1, min(self.player.max_hp, saved_hp))

        self._viewport_iw = IW
        self._viewport_ih = IH
        self._viewport_r  = r
        self._sync_open_sources(settle=True)

        # Spawn monsters for new chunks only
        monsters_dir = self.project_dir / "assets" / "monster"
        depth_attr = f"_spawned_chunks_d{depth}"
        spawn_set: set = getattr(self, depth_attr, set())
        new_monsters = []
        for (ccx, ccy, ox, oy) in visible_chunks:
            chunk_key = (ccx, ccy)
            if chunk_key not in spawn_set:
                spawn_set.add(chunk_key)
                chunk = self.world_state.get_chunk(ccx, ccy, depth)
                for (mtype, mtx, mty) in chunk.monster_placements:
                    if 1 <= mtx <= CHUNK_W - 2 and 1 <= mty <= CHUNK_H - 2:
                        cpx = (ox + (mtx - 1)) * self.tile_size
                        cpy = (oy + (mty - 1)) * self.tile_size
                        cls = MONSTER_CLASSES.get(mtype)
                        if cls:
                            m = cls((cpx, cpy), self.tile_size, monsters_dir,
                                    scale=self.display_scale)
                            m._world_px = float(cpx)
                            m._world_py = float(cpy)
                            new_monsters.append(m)
                self._spawn_chunk_carts(chunk, ox, oy)   # the mineshaft's default minecart
        setattr(self, depth_attr, spawn_set)
        self.monsters = new_monsters
        self._refresh_cart_solids()

        self._reanchor_drops()
        self._materialize_pending_drops(depth)
        self._restore_stashed_mobs(depth)
        self._thaw_window_mobs(depth)

    def _find_stair_spawn(self, rows, objects, stair_sym):
        """Find any stair matching stair_sym and return the stair tile itself."""
        for (tx, ty), sym in objects.items():
            if sym == stair_sym:
                return (tx, ty)
        return None

    def _find_stair_spawn_at(self, rows, objects, stair_sym,
                              target_local: tuple[int, int]):
        """
        Find the specific stair of type stair_sym closest to target_local (lx, ly)
        and return the stair tile itself so the player spawns exactly on it.
        The stair cooldown (1 s) prevents them from immediately re-triggering it.
        """
        tlx, tly = target_local

        best = None
        best_dist = float("inf")
        for (tx, ty), sym in objects.items():
            if sym == stair_sym:
                dist = abs(tx - tlx) + abs(ty - tly)
                if dist < best_dist:
                    best_dist = dist
                    best = (tx, ty)

        return best  # None if no stair found

    # ──────────────────────────────────────────────────────────────────
    # Stair navigation
    # ──────────────────────────────────────────────────────────────────

    def _park_overworld_monsters(self):
        """Take the overworld monsters/sheep/villagers off the field when the player
        goes underground, and KEEP them: they are stashed by world position
        (_stash_mobs) and put back by _restore_stashed_mobs when the overworld
        viewport is rebuilt on the way back up.

        This used to just throw the list away. Since the chunks stay marked as
        "already populated" (_spawned_chunks, so killed monsters don't re-roll),
        nothing ever re-placed them, and every monster and sheep around the stairs
        was gone for good after a trip to the dungeon.

        Must run BEFORE _cx/_cy change: the snapshot converts viewport-local tiles
        to world coordinates with the viewport you are leaving.
        """
        self._stash_mobs(DEPTH_OVERWORLD)

    def _go_down(self):
        tile = self._tile_under_player()
        if tile is None:
            return

        self._save_chunk_objects()
        # Park overworld monsters back into world registry before entering dungeon
        if self.current_depth == DEPTH_OVERWORLD:
            self._park_overworld_monsters()
        self._fade("out")
        # Depth-transition particle clear — covers BOTH branches below
        # in one place rather than duplicating it in each, same as how
        # play_cave_music() below is also a single post-branch call
        # rather than one per branch. _fade("out")/"in" never draw
        # particles at all (see _fade's own draw loop — it manually
        # redraws world/monsters/sheep/player/lighting for the
        # transition but has no self.particles.draw or
        # self.fire_particles.draw call), so a burst or continuous
        # flame still active from the depth being LEFT was never
        # actually hidden by the fade — it just kept sitting in
        # self.particles/self.fire_particles.particles, invisible for
        # the ~0.2s fade itself, then visibly drawn again the instant
        # the main _draw_frame loop resumed after fade-in, now against
        # the NEW depth's camera and world for whatever's left of each
        # particle's own lifetime (up to ~0.6s — the reported "leftover
        # fire for about a second"). Clearing here, before either
        # branch below touches self.current_depth or rebuilds the
        # world, removes that leftover state before it can ever be
        # drawn again, in both directions this method can go (down to
        # dungeon, or down to deep).
        self.particles.clear()
        self.fire_particles.clear()

        if self.current_depth == DEPTH_OVERWORLD:
            gx, gy = tile
            wx, wy = self._local_to_world(gx, gy)
            dcx, dcy = self._get_dungeon_coords_for_stair(wx, wy)

            # (No nav_stack push needed: dungeon->overworld return is computed
            #  directly from the u-stair position via the 3-D earth model.)
            self._cx = dcx
            self._cy = dcy
            self.current_depth = DEPTH_DUNGEON
            # Clear the VISIBLE monster list only — old-depth monster
            # rects must never leak into this depth's render/collision,
            # since dungeon/overworld/deep all share the same (wx, wy)
            # tile grid (see world_state.py's 3-D earth model), so an
            # overworld monster's coordinates could otherwise land
            # right on top of the player here.
            #
            # Deliberately NOT clearing _spawned_chunks_d1: that set is
            # the one-time "have I already walked this chunk's baked
            # monster_placements" guard. Chunk data (monster_placements
            # included) is cached forever and fully deterministic — see
            # WorldState.get_chunk / ChunkData's own docs — so clearing
            # this guard on every re-entry was re-running the exact
            # same placement list every time: same monster types at the
            # same local tile coordinates, session after session. That
            # produced the "always the same pattern" / "the same
            # monster is standing at the same place" behavior. Chunks
            # this dungeon depth has already placed monsters for should
            # stay placed (once, ever, per session) exactly like
            # overworld chunks already behave — see the "for NEW chunks
            # only" comment on _load_overworld_viewport. Repopulation
            # after that point comes ONLY from _tick_monster_spawning,
            # which already runs every frame at every depth (no
            # per-depth guard in that method), the same real source
            # that already restocks the overworld and that sheep rely
            # on exclusively — so dungeons still refill over time, just
            # via genuine random ambient spawns instead of respawning
            # the same static layout, and a monster you've actually
            # killed stays killed.
            self.villages.retire_all()        # freeze villagers at their exact position first
            self.monsters = []
            self.sheep = []
            self.world_state.update_player_pos(wx, wy, DEPTH_DUNGEON)
            IW = self._viewport_iw
            IH = self._viewport_ih
            entry_lx = wx % IW
            entry_ly = wy % IH
            self._load_dungeon(spawn_stair="u", target_local=(entry_lx, entry_ly))

        elif self.current_depth == DEPTH_DUNGEON:
            self._stash_mobs(DEPTH_DUNGEON)    # keep this level's mobs for when we come back up
            gx, gy = tile
            wx_d, wy_d = self._local_to_world(gx, gy)
            IW = self._viewport_iw
            IH = self._viewport_ih
            dcx2 = wx_d // IW
            dcy2 = wy_d // IH
            entry_lx = wx_d % IW
            entry_ly = wy_d % IH
            prev_wx = self.world_state.player_wx
            prev_wy = self.world_state.player_wy
            self._nav_stack.append((DEPTH_DUNGEON, self._cx, self._cy,
                                    prev_wx, prev_wy))
            self._cx = dcx2
            self._cy = dcy2
            self.current_depth = DEPTH_DEEP
            # Same reasoning as the overworld->dungeon branch above:
            # clear the visible list (cross-depth rect leakage), leave
            # _spawned_chunks_d2 alone (one-time placement guard, not a
            # per-visit reset — see that branch's comment for the full
            # explanation of why re-clearing it recreated the same
            # static monster layout every re-entry).
            self.monsters = []
            self.sheep = []
            self.world_state.update_player_pos(wx_d, wy_d, DEPTH_DEEP)
            self._load_dungeon(spawn_stair="u", target_local=(entry_lx, entry_ly))

        self._fade("in")
        self.sound.play_cave_music()
        self._stair_cooldown = 1.0
        self._last_stair_tile = "used"  # locked until cooldown clears + player leaves stair
        # ── Autosave on stair descent ──────────────────────────────
        self.save_manager.autosave(self, reason="stair descent")

    def _go_up(self):
        self._save_chunk_objects()
        self._fade("out")
        # Same depth-transition particle clear as _go_down, placed
        # identically (right after fade-out, before either branch) —
        # see that method's comment for the full reasoning on why
        # fade-out never actually hid these particles on its own.
        # Also runs on this method's two early-return bail-out paths
        # just below (no valid tile / empty nav_stack) — harmless: no
        # depth actually changes on those paths, so this is at most an
        # unnecessary clear on an already-rare edge case, not a
        # correctness issue.
        self.particles.clear()
        self.fire_particles.clear()

        tile = self._tile_under_player()
        if tile is None:
            self._fade("in")
            return

        gx_up, gy_up = tile   # composite grid tile the player is standing on

        if self.current_depth == DEPTH_DUNGEON:
            self._stash_mobs(DEPTH_DUNGEON)    # keep them, by world position (see _park_overworld_monsters)
            # Convert composite grid coords → world tile coords using _local_to_world.
            ret_wx, ret_wy = self._local_to_world(gx_up, gy_up)
            IW = self._viewport_iw
            IH = self._viewport_ih
            # Visual coords: cx = wx // IW
            prev_cx = ret_wx // IW
            prev_cy = ret_wy // IH
            self._cx = prev_cx
            self._cy = prev_cy
            self.current_depth = DEPTH_OVERWORLD
            # Same fix as _go_down: clear the visible list only (avoids
            # cross-depth rect leakage — see that method's comment for
            # the full reasoning), leave _spawned_chunks /
            # _spawned_chunks_d1 alone. This branch used to unconditionally
            # clear() both, which meant returning to an ALREADY-VISITED
            # overworld chunk re-ran that chunk's baked monster_placements
            # from scratch too — the exact same "always the same pattern,
            # killed monsters come back" bug, just on the overworld side
            # of the stair instead of the dungeon side. Genuinely new
            # overworld chunks still get their one-time placement pass
            # exactly as before, since _load_overworld_viewport's own
            # "for NEW chunks only" gate (keyed on chunk coordinate, not
            # on whether we came from underground) is untouched.
            self.monsters = []
            self.sheep = []
            self.world_state.update_player_pos(ret_wx, ret_wy, DEPTH_OVERWORLD)

            self._load_overworld_viewport()

            r  = self._viewport_r
            # lx/ly within chunk using visual coords (0-based, 0..IW-1)
            lx_stair = ret_wx % IW
            ly_stair = ret_wy % IH
            # Composite grid tile: 1-based, center chunk starts at 1+r*IW
            local_gx = 1 + r * IW + lx_stair
            local_gy = 1 + r * IH + ly_stair
            local_gx = max(1, min(self.world.w - 2, local_gx))
            local_gy = max(1, min(self.world.h - 2, local_gy))
            ts = self.tile_size
            self.player.rect.midbottom = (local_gx * ts + ts // 2, local_gy * ts + ts)
            self.player.pos.update(float(self.player.rect.left), float(self.player.rect.top))
            self._sync_player_world_pos()
            self.sound.play_music()

        elif self.current_depth == DEPTH_DEEP:
            # Return from deep to dungeon. Convert composite → world coords.
            if not self._nav_stack:
                self._fade("in")
                return
            self._stash_mobs(DEPTH_DEEP)       # keep them, by world position
            ret_wx_deep, ret_wy_deep = self._local_to_world(gx_up, gy_up)
            prev_depth, prev_cx, prev_cy, ret_wx, ret_wy = self._nav_stack.pop()
            IW = self._viewport_iw
            IH = self._viewport_ih
            self._cx = ret_wx_deep // IW
            self._cy = ret_wy_deep // IH
            self.current_depth = prev_depth
            # Same fix as the other three transition branches — see
            # _go_down's overworld->dungeon branch for the full
            # explanation. _spawned_chunks_d2 is intentionally left
            # alone; only the visible list is cleared.
            self.monsters = []
            self.sheep = []
            self.world_state.update_player_pos(ret_wx, ret_wy, prev_depth)
            entry_lx = ret_wx_deep % IW
            entry_ly = ret_wy_deep % IH
            self._load_dungeon(spawn_stair="d", target_local=(entry_lx, entry_ly))
            self.sound.play_cave_music()

        self._fade("in")
        self._stair_cooldown = 1.0
        self._last_stair_tile = "used"  # locked until cooldown clears + player leaves stair
        # ── Autosave on stair ascent ───────────────────────────────
        self.save_manager.autosave(self, reason="stair ascent")

    def _save_chunk_objects(self):
        if self.world is None:
            return
        # For all depths we now use 3×3 stitched viewports.
        # Extract each chunk's objects back out of the composite grid.
        r  = getattr(self, '_viewport_r', 1)
        IW = getattr(self, '_viewport_iw', CHUNK_W - 2)
        IH = getattr(self, '_viewport_ih', CHUNK_H - 2)
        depth = self.current_depth

        for dcy in range(-r, r+1):
            for dcx in range(-r, r+1):
                ccx, ccy = self._cx+dcx, self._cy+dcy
                ox = 1 + (dcx+r) * IW
                oy = 1 + (dcy+r) * IH
                # Extract objects that belong to this chunk
                chunk_objs: dict[tuple[int,int], str] = {}
                for (gx, gy), sym in self.world.objects.items():
                    lx = gx - ox + 1
                    ly = gy - oy + 1
                    if 1 <= lx <= CHUNK_W-2 and 1 <= ly <= CHUNK_H-2:
                        # Never persist a chest's transient "open" sprite
                        # ("C") as its saved state — if a save fires (autosave,
                        # or the game exiting) while a chest's UI just happens
                        # to be showing, this is the one place that write
                        # would actually reach disk. Substitute back whichever
                        # closed variant _open_chest remembered, so a save
                        # mid-chest always round-trips as closed — same as it
                        # would look the instant _close_chest ran. Without
                        # this, reloading such a save left "C" permanently in
                        # world.objects, which isn't one of the symbols the
                        # click handler recognizes as an openable chest, so
                        # the chest looked stuck / unresponsive forever.
                        if (self.chest_open and (gx, gy) == self._open_chest_tile
                                and sym == "C"):
                            sym = self._open_chest_symbol or "c"
                        chunk_objs[(lx, ly)] = sym
                self._chunk_obj_cache[(ccx, ccy, depth)] = chunk_objs

                # Extract wall-torches that belong to this chunk — same
                # extraction, separate dict, so torches never get mixed
                # back into chunk.objects on the next restore.
                chunk_torches: dict[tuple[int,int], str] = {}
                for (gx, gy), sym in self.world.wall_torches.items():
                    lx = gx - ox + 1
                    ly = gy - oy + 1
                    if 1 <= lx <= CHUNK_W-2 and 1 <= ly <= CHUNK_H-2:
                        chunk_torches[(lx, ly)] = sym
                self._chunk_torch_cache[(ccx, ccy, depth)] = chunk_torches

                # Extract sapling growth timers that belong to this chunk
                # — same extraction as objects/torches above. Only the
                # elapsed-time float lives here; the "Y" symbol itself
                # already round-trips through chunk_objs above.
                chunk_saplings: dict[tuple[int,int], float] = {}
                for (gx, gy), elapsed in self._sapling_growth.items():
                    lx = gx - ox + 1
                    ly = gy - oy + 1
                    if 1 <= lx <= CHUNK_W-2 and 1 <= ly <= CHUNK_H-2:
                        chunk_saplings[(lx, ly)] = elapsed
                self._chunk_sapling_cache[(ccx, ccy, depth)] = chunk_saplings

    # ──────────────────────────────────────────────────────────────────
    # Viewport scrolling — no vibration
    # ──────────────────────────────────────────────────────────────────

    # How many tiles from a chunk edge the player must be before we start
    # generating the chunks the NEXT border crossing will need.
    _PREFETCH_TILES = 10

    def _prefetch_chunks(self):
        """
        Generate the chunks a border crossing is about to need, ONE per frame,
        while the player is still walking toward the edge — so the crossing
        frame itself finds them already built instead of generating 3-5 chunks
        at once. Generation is deterministic per (cx, cy, depth) and cached in
        world_state, so doing it early changes nothing except *when* it happens.
        The set of chunks mirrors exactly what _shift_viewport stamps in.
        """
        if self.player is None or self.world is None:
            return
        if self.current_depth not in (DEPTH_OVERWORLD, DEPTH_DUNGEON, DEPTH_DEEP, DEPTH_NETHER):
            return

        r  = self._viewport_r
        IW = self._viewport_iw
        IH = self._viewport_ih
        ts = self.tile_size
        gx = self.player.rect.x // ts
        gy = self.player.rect.y // ts
        m  = self._PREFETCH_TILES

        near_x = -1 if gx < 1 + r * IW + m else (1 if gx >= 1 + (r + 1) * IW - m else 0)
        near_y = -1 if gy < 1 + r * IH + m else (1 if gy >= 1 + (r + 1) * IH - m else 0)
        if near_x == 0 and near_y == 0:
            return

        dirs = []
        if near_x:
            dirs.append((near_x, 0))
        if near_y:
            dirs.append((0, near_y))
        if near_x and near_y:
            dirs.append((near_x, near_y))

        depth = self.current_depth
        ws = self.world_state
        for dcx, dcy in dirs:
            for sdy in range(-r, r + 1):
                for sdx in range(-r, r + 1):
                    on_x_edge = dcx != 0 and sdx == r * dcx
                    on_y_edge = dcy != 0 and sdy == r * dcy
                    if not (on_x_edge or on_y_edge):
                        continue
                    ccx = self._cx + dcx + sdx
                    ccy = self._cy + dcy + sdy
                    if not ws.has_chunk(ccx, ccy, depth):
                        ws.get_chunk(ccx, ccy, depth)
                        return          # one chunk per frame keeps frames smooth

    def _check_chunk_transition(self, dt: float):
        """
        Minecraft-style viewport shift: when the player crosses into an
        adjacent chunk, shift _cx/_cy and call _shift_viewport() which
        mutates world.rows in-place — no rebuild, no visual glitch.
        """
        if self.player is None:
            return
        if self.current_depth not in (DEPTH_OVERWORLD, DEPTH_DUNGEON, DEPTH_DEEP, DEPTH_NETHER):
            return
        if self._transition_cooldown > 0:
            return

        r  = self._viewport_r
        IW = self._viewport_iw
        IH = self._viewport_ih

        # Use tile index of player.rect topleft to decide if they left the center chunk.
        # Tile-based trigger has ZERO oscillation: after shifting right by IW tiles,
        # the player lands at exactly gx=center_min — never inside the left trigger zone.
        # Margin-based triggers were firing early then re-triggering in reverse after shift.
        ts  = self.tile_size
        gx  = self.player.rect.x // ts
        gy  = self.player.rect.y // ts

        center_min_gx = 1 + r * IW        # first tile of center chunk (39 at r=1,IW=38)
        center_max_gx = 1 + (r+1) * IW    # first tile of RIGHT chunk  (77)
        center_min_gy = 1 + r * IH
        center_max_gy = 1 + (r+1) * IH

        dcx = -1 if gx < center_min_gx else (1 if gx >= center_max_gx else 0)
        dcy = -1 if gy < center_min_gy else (1 if gy >= center_max_gy else 0)

        if dcx == 0 and dcy == 0:
            return

        # Flush live objects into the per-chunk cache — the shift rebuilds the
        # grid from that cache, so this one is required.
        self._save_chunk_objects()

        # NOTE: no autosave here any more. A full serialise + disk write on the
        # exact frame of a border crossing caused a visible hitch (and grew with
        # how much of the world had been explored). It was redundant anyway:
        # SaveManager.tick() already does a full save every AUTO_SAVE_INTERVAL
        # seconds, and the exit/crash handler does a final one. The crossing
        # itself is atomic (_cx/_cy and the player's rect change in this same
        # frame), so the next timed save always sees consistent coordinates.

        self._cx += dcx
        self._cy += dcy

        self._shift_viewport(dcx, dcy)

        # Update world coords
        tx = self.player.rect.centerx // self.tile_size
        ty = self.player.rect.centery // self.tile_size
        wx, wy = self._local_to_world(tx, ty)
        self.world_state.update_player_pos(wx, wy, self.current_depth)

        self._transition_cooldown = 0.25

    # ──────────────────────────────────────────────────────────────────
    # World building
    # ──────────────────────────────────────────────────────────────────

    def _shift_viewport(self, dcx: int, dcy: int):
        """
        Shift the 3×3 tile grid by one chunk in direction (dcx, dcy).
        The grid is mutated in-place — no WorldMap rebuild.

        Player and monsters move by the exact same integer pixel delta so
        their position relative to every tile is unchanged.  No rounding,
        no float arithmetic — IW*ts and IH*ts are both exact integers.
        """
        if self.world is None or self.player is None:
            return

        r   = self._viewport_r
        IW  = self._viewport_iw
        IH  = self._viewport_ih
        CW, CH = CHUNK_W, CHUNK_H
        ts  = self.tile_size
        depth = self.current_depth

        # Exact integer pixel shift — no floats, no rounding error ever.
        px_shift = dcx * IW * ts   # e.g. 1 * 38 * 48 = 1824 exactly
        py_shift = dcy * IH * ts

        total_w = self.world.w
        total_h = self.world.h
        new_cx  = self._cx
        new_cy  = self._cy

        # ── 1. Shift world.rows by slicing ────────────────────────────
        shift_x = dcx * IW
        shift_y = dcy * IH

        rows_as_lists = [list(row) for row in self.world.rows]

        if shift_y > 0:
            rows_as_lists = rows_as_lists[shift_y:] + [list("." * total_w) for _ in range(shift_y)]
        elif shift_y < 0:
            rows_as_lists = [list("." * total_w) for _ in range(-shift_y)] + rows_as_lists[:shift_y]

        if shift_x > 0:
            rows_as_lists = [row[shift_x:] + list("." * shift_x) for row in rows_as_lists]
        elif shift_x < 0:
            rows_as_lists = [list("." * (-shift_x)) + row[:shift_x] for row in rows_as_lists]

        # ── 2. Shift world.objects ────────────────────────────────────
        new_objects: dict[tuple[int,int], str] = {}
        for (gx, gy), sym in self.world.objects.items():
            nx, ny = gx - shift_x, gy - shift_y
            if 0 <= nx < total_w and 0 <= ny < total_h:
                new_objects[(nx, ny)] = sym

        # ── 2b. Shift world.wall_torches — same delta, same rule ────────
        new_wall_torches: dict[tuple[int,int], str] = {}
        for (gx, gy), sym in self.world.wall_torches.items():
            nx, ny = gx - shift_x, gy - shift_y
            if 0 <= nx < total_w and 0 <= ny < total_h:
                new_wall_torches[(nx, ny)] = sym

        # ── 2c. Shift sapling growth timers — same delta, same rule ─────
        # (only ever populated at depth 0, but shifting unconditionally
        # keeps this function uniform rather than adding another branch;
        # it's a no-op dict at any other depth.)
        new_sapling_growth: dict[tuple[int,int], float] = {}
        for (gx, gy), elapsed in self._sapling_growth.items():
            nx, ny = gx - shift_x, gy - shift_y
            if 0 <= nx < total_w and 0 <= ny < total_h:
                new_sapling_growth[(nx, ny)] = elapsed

        # ── 3. Stamp newly exposed strip ──────────────────────────────
        for strip_dcy in range(-r, r+1):
            for strip_dcx in range(-r, r+1):
                on_x_edge = (dcx != 0 and strip_dcx == (r if dcx > 0 else -r))
                on_y_edge = (dcy != 0 and strip_dcy == (r if dcy > 0 else -r))
                if dcx != 0 and dcy != 0:
                    if not (on_x_edge or on_y_edge):
                        continue
                elif dcx != 0:
                    if not on_x_edge:
                        continue
                else:
                    if not on_y_edge:
                        continue

                ccx = new_cx + strip_dcx
                ccy = new_cy + strip_dcy
                ox  = 1 + (strip_dcx + r) * IW
                oy  = 1 + (strip_dcy + r) * IH

                chunk = self.world_state.get_chunk(ccx, ccy, depth)
                key = (ccx, ccy, depth)
                if key in self._chunk_obj_cache:
                    chunk.objects = dict(self._chunk_obj_cache[key])
                if key in self._chunk_torch_cache:
                    chunk.wall_torches = dict(self._chunk_torch_cache[key])
                if key in self._chunk_tile_cache:
                    self._apply_tile_cache_to_chunk(chunk, self._chunk_tile_cache[key])

                for ly in range(IH):
                    for lx in range(IW):
                        rows_as_lists[oy + ly][ox + lx] = chunk.rows[1 + ly][1 + lx]
                for (lx, ly), sym in chunk.objects.items():
                    if 1 <= lx <= CW-2 and 1 <= ly <= CH-2:
                        new_objects[(ox + (lx-1), oy + (ly-1))] = sym
                for (lx, ly), sym in chunk.wall_torches.items():
                    if 1 <= lx <= CW-2 and 1 <= ly <= CH-2:
                        new_wall_torches[(ox + (lx-1), oy + (ly-1))] = sym
                for (lx, ly), elapsed in self._chunk_sapling_cache.get(key, {}).items():
                    if 1 <= lx <= CW-2 and 1 <= ly <= CH-2:
                        new_sapling_growth[(ox + (lx-1), oy + (ly-1))] = elapsed

        # Outer border
        border_char = "." if depth == DEPTH_OVERWORLD else "#"
        for x in range(total_w):
            rows_as_lists[0][x] = border_char
            rows_as_lists[total_h-1][x] = border_char
        for y in range(total_h):
            rows_as_lists[y][0] = border_char
            rows_as_lists[y][total_w-1] = border_char

        # One collision rebuild for the whole shift. It used to run three times here (this call,
        # water.adopt, lava.adopt) and only the last result was used. Nothing in this block reads
        # the blocked sets (the liquid code only reads rows / objects / flow), see
        # WorldMap.batched_rebuild.
        with self.world.batched_rebuild():
            self.world.rows         = ["".join(row) for row in rows_as_lists]
            self.world.objects      = new_objects
            self.world.wall_torches = new_wall_torches
            self._sapling_growth    = new_sapling_growth
            self.world.rebuild_blocked()
            # The grid just slid: the water sim's flow is still in the OLD coordinates.
            # Recompute it now, before this frame is drawn, or the canals flash black
            # (and their ripples show up in the wrong place) until the next update().
            # Floor puddles: re-derive world.liquid_src for the NEW grid first.  It still holds the old
            # (slid) coordinates, and adopt() flows from it -- without this the puddles vanished on
            # every chunk crossing and slowly re-grew from nothing.
            self._sync_open_sources()
            self.water.adopt(self.world)
            self.lava.adopt(self.world)

        # ── 4. Move player by exact integer delta ─────────────────────
        # The grid slid left/up by px_shift pixels in tile-space, so the player
        # must also move left/up by the same amount to stay on the same tile.
        # Both px_shift values are exact multiples of tile_size — zero rounding.
        self.player.pos.x  -= px_shift
        self.player.pos.y  -= py_shift
        self.player.rect.x  = int(self.player.pos.x)
        self.player.rect.y  = int(self.player.pos.y)

        # ── Shift every ground-item drop by the same exact delta ──────
        # Drops live in this same sliding screen-space coordinate frame
        # as the player and monsters (see steps 4/5) — without this,
        # the instant the viewport shifts, every drop's remembered
        # position quietly stops matching the tile it's actually
        # sitting on relative to the new grid. It doesn't get deleted,
        # it just silently drifts to the wrong spot — usually far off
        # to one side, well outside where the player can see or reach
        # it — which is exactly why leaving the chunk and coming back
        # made dropped items look like they'd vanished.
        self._reanchor_drops()

        # ── ... and every arrow / egg, flying or stuck, by the same delta ─
        # Without this a stuck arrow was lost the moment you crossed a chunk. Like the drops they
        # keep their (now off-grid) coordinates, so they are exactly where you left them when the
        # window slides back; a stuck arrow only goes when its 60 s are up or it is picked up.
        for _pr in self.projectiles:
            _pr.shift(-px_shift, -py_shift)
        self.magic.shift(-px_shift, -py_shift)
        for _c in self.minecarts:                       # minecarts: same slide, counted in tiles
            _c.shift_cells(shift_x, shift_y)

        # ── Shift every live particle by the same delta ───────────────
        # Particles are in this sliding frame too.  They were never shifted, so for the rest of
        # their life (~0.1-0.6 s) the flames of torches/campfires (and any burst/smoke) were drawn
        # at their OLD position -- the fire "flashing" for a moment whenever you crossed a chunk.
        self.particles.shift(-px_shift, -py_shift)
        self.fire_particles.shift(-px_shift, -py_shift)

        # ── 5. Shift all monsters + distance-based despawn ────────────
        # Monsters live in screen-space only. Shift them by the same pixel
        # delta as the player. Then despawn anything > 128 tiles away.
        # _world_px/_world_py are NOT used here — screen-space is enough.
        DESPAWN_HARD_TILES = 128

        if depth == DEPTH_OVERWORLD:
            spawn_set = self._spawned_chunks
        else:
            depth_attr = f"_spawned_chunks_d{depth}"
            if not hasattr(self, depth_attr):
                setattr(self, depth_attr, set())
            spawn_set = getattr(self, depth_attr)

        kept = []
        for m in self.monsters:
            # Shift to new screen-space position first
            m.pos.x  -= px_shift
            m.pos.y  -= py_shift
            m.rect.x  = int(m.pos.x)
            m.rect.y  = int(m.pos.y)
            if hasattr(m, "shift_world"):       # bosses keep spells / an arena centre in this same frame
                m.shift_world(-px_shift, -py_shift)
            # Despawn only if farther than 128 tiles from player in screen space
            dist_tiles = max(
                abs(m.rect.centerx - self.player.rect.centerx) / ts,
                abs(m.rect.centery - self.player.rect.centery) / ts,
            )
            # Villagers are never just dropped here: they are frozen WITH their exact
            # position by VillageManager.freeze_outside() just below (chunk residency).
            # Persistent mobs (Vearn) are never dropped either -- a dropped boss would be respawned at
            # full health; _freeze_unloaded_mobs() below parks him in his chunk instead.
            if (dist_tiles > DESPAWN_HARD_TILES and not getattr(m, "is_villager", False)
                    and not getattr(m, "persistent", False)):
                continue
            kept.append(m)

        # Sheep get the exact same screen-space shift + despawn treatment
        # as monsters just above — without this they'd silently drift
        # out of sync with the world on the very next chunk-boundary
        # crossing, since their pos is otherwise untouched by a viewport
        # shift. No new-spawn step here though (unlike monsters just
        # below) — see _tick_sheep_spawning for the one and only place
        # new sheep come from.
        sheep_kept = []
        for s in self.sheep:
            s.pos.x -= px_shift
            s.pos.y -= py_shift
            s.rect.x = int(s.pos.x)
            s.rect.y = int(s.pos.y)
            dist_tiles = max(
                abs(s.rect.centerx - self.player.rect.centerx) / ts,
                abs(s.rect.centery - self.player.rect.centery) / ts,
            )
            if dist_tiles > DESPAWN_HARD_TILES:
                continue
            sheep_kept.append(s)

        # ── 6. Spawn monsters on newly exposed strip ──────────────────
        monsters_dir = self.project_dir / "assets" / "monster"
        new_monsters = []

        for strip_dcy in range(-r, r+1):
            for strip_dcx in range(-r, r+1):
                on_x_edge = (dcx != 0 and strip_dcx == (r if dcx > 0 else -r))
                on_y_edge = (dcy != 0 and strip_dcy == (r if dcy > 0 else -r))
                if dcx != 0 and dcy != 0:
                    if not (on_x_edge or on_y_edge):
                        continue
                elif dcx != 0:
                    if not on_x_edge:
                        continue
                else:
                    if not on_y_edge:
                        continue

                ccx = new_cx + strip_dcx
                ccy = new_cy + strip_dcy
                chunk_key = (ccx, ccy)
                if chunk_key in spawn_set:
                    continue
                spawn_set.add(chunk_key)

                ox  = 1 + (strip_dcx + r) * IW
                oy  = 1 + (strip_dcy + r) * IH
                chunk = self.world_state.get_chunk(ccx, ccy, depth)
                for (mtype, mtx, mty) in chunk.monster_placements:
                    if 1 <= mtx <= CW-2 and 1 <= mty <= CH-2:
                        if not self._may_place_chunk_monster(
                                mtype, ox + (mtx-1), oy + (mty-1), depth):
                            continue
                        cpx = (ox + (mtx-1)) * ts
                        cpy = (oy + (mty-1)) * ts
                        cls = MONSTER_CLASSES.get(mtype)
                        if cls:
                            m = cls((cpx, cpy), ts, monsters_dir,
                                    scale=self.display_scale)
                            m._world_px = float(cpx)
                            m._world_py = float(cpy)
                            new_monsters.append(m)
                self._spawn_chunk_carts(chunk, ox, oy)   # the mineshaft's default minecart

        self.monsters = kept + new_monsters
        self.sheep = sheep_kept
        self._refresh_cart_solids()

        # ── 6a. Chunk residency (Minecraft): freeze mobs whose chunk just left the window,
        # thaw the ones frozen in the chunks that just entered it -- each at its exact
        # world position. (The spawn guard above only ever places a chunk's baked monsters
        # ONCE; after that the chunk's mobs live in the store, never re-rolled.)
        self._freeze_unloaded_mobs()
        entered = [(new_cx + sdx, new_cy + sdy)
                   for sdy in range(-r, r + 1) for sdx in range(-r, r + 1)
                   if (dcx != 0 and sdx == (r if dcx > 0 else -r))
                   or (dcy != 0 and sdy == (r if dcy > 0 else -r))]
        self._thaw_chunks(entered, depth)

        # ── 6b. Villagers: unload the ones whose chunk just left the window ──
        # Their pixel position was shifted by the exact same delta as everything else, so
        # it is still exact -- freeze them NOW, before a single frame of villager AI (or the
        # old map-edge clamp) can move them, and put them back at that exact spot when their
        # chunk loads again. Then re-sync so villagers of newly loaded chunks appear.
        self.villages.freeze_outside()
        self.villages._sync_t = 0.0

        # ── 7. Snap camera ────────────────────────────────────────────
        self.camera.update(self.player.rect, self.world.pixel_width,
                           self.world.pixel_height, clamp=False)

    def _build_world(self, rows, objects, monster_placements,
                     player_spawn, spawn_tile=None, wall_torches=None):
        self._apply_dimension_art()      # Netherfall uses its own recoloured tile / object sheets
        cleaned_rows, spawn_pos, monsters, objs = spawn_entities_from_layout(
            project_dir=self.project_dir,
            rows=rows,
            objects=objects,
            tile_size=self.tile_size,
            display_scale=self.display_scale,
            player_spawn=player_spawn,
            monster_placements=monster_placements,
            spawn_tile=spawn_tile,
        )
        self.world = WorldMap(
            cleaned_rows, self.tile_size, self.tileset.solid_tiles,
            inflate_margin=1, objects=objs, wall_torches=wall_torches,
        )
        self.world.abs_pos_fn = self._local_to_world   # wall cracks look the same in every chunk
        self.water.adopt(self.world)   # flooded holes are water from the very first frame
        self.lava.adopt(self.world)    # ... and lava-flooded ones are lava
        # Reposition existing player — never recreate it.
        # Mirror the Player constructor: treat (tx, ty) as sprite top-left,
        # set rect.midbottom = (sprite_x + ts//2, sprite_y + ts), then sync
        # pos from rect.topleft.  Using pos.update(tx*ts, ty*ts) would set
        # rect.topleft directly and misplace the hitbox by ~half a tile.
        tx, ty = spawn_pos
        ts = self.tile_size
        self.player.rect.midbottom = (tx * ts + ts // 2, ty * ts + ts)
        self.player.pos.update(float(self.player.rect.left), float(self.player.rect.top))
        # ── Post-spawn wall sanitizer ──────────────────────────────────
        # After the world is fully built we have ground-truth solid data.
        # Any monster whose hitbox overlaps a solid tile or blocking object
        # gets nudged to the nearest open tile via BFS.  If no clear tile is
        # found within a small radius the monster is silently dropped —
        # like Minecraft refusing to spawn mobs inside blocks.
        ts = self.tile_size
        safe_monsters = []
        for m in monsters:
            if not hasattr(m, '_world_px'):
                m._world_px = float(m.pos.x)
                m._world_py = float(m.pos.y)

            # Check whether the current rect overlaps any solid collider.
            colliders = self.world.colliders_for_rect(m.rect)
            in_wall = any(m.rect.colliderect(c) for c in colliders)

            if not in_wall:
                safe_monsters.append(m)
                continue

            # BFS over tile coords to find the nearest open tile.
            start_tx = m.rect.centerx // ts
            start_ty = m.rect.centery // ts
            found = False
            visited = set()
            queue = [(start_tx, start_ty)]
            visited.add((start_tx, start_ty))
            for _ in range(64):          # search up to 64 candidate tiles
                if not queue:
                    break
                tx, ty = queue.pop(0)
                # Candidate: centre the hitbox on this tile
                candidate_rect = m.rect.copy()
                candidate_rect.center = (tx * ts + ts // 2, ty * ts + ts // 2)
                cands = self.world.colliders_for_rect(candidate_rect)
                if not any(candidate_rect.colliderect(c) for c in cands):
                    # Clear spot found — move the monster here
                    dx = candidate_rect.x - m.rect.x
                    dy = candidate_rect.y - m.rect.y
                    m.rect.x = candidate_rect.x
                    m.rect.y = candidate_rect.y
                    m.pos.x += dx
                    m.pos.y += dy
                    m._world_px = float(m.pos.x)
                    m._world_py = float(m.pos.y)
                    found = True
                    break
                for nx, ny in ((tx+1, ty), (tx-1, ty), (tx, ty+1), (tx, ty-1)):
                    if (nx, ny) not in visited:
                        visited.add((nx, ny))
                        queue.append((nx, ny))

            if found:
                safe_monsters.append(m)
            # else: monster silently dropped — no open tile found nearby

        self.monsters = safe_monsters
        self.sheep = []
        self.projectiles = []
        self._stow_minecarts()      # last resort: normal level changes stashed them already
        if self.player is not None:
            self.player.riding = False
        self.game_over = False
        self.paused = False
        self._gameover_sfx_played = False
        self._death_drops_spawned = False

    # ──────────────────────────────────────────────────────────────────
    # Helpers
    # ──────────────────────────────────────────────────────────────────

    def _tile_under_player(self):
        if not self.player or not self.world:
            return None
        tx = self.player.rect.centerx // self.tile_size
        ty = self.player.rect.centery // self.tile_size
        if 0 <= tx < self.world.w and 0 <= ty < self.world.h:
            return tx, ty
        return None

    def _tile_under_mouse(self):
        """Return the world tile (tx, ty) that the mouse cursor is hovering over, or None."""
        if not self.world or not self.camera:
            return None
        mx, my = self.input_manager.mouse_pos()
        # Screen → world pixel: add camera offset
        wx = mx + int(self.camera.offset.x)
        wy = my + int(self.camera.offset.y)
        tx = wx // self.tile_size
        ty = wy // self.tile_size
        if 0 <= tx < self.world.w and 0 <= ty < self.world.h:
            return tx, ty
        return None

    def _adjacent_object_tile(self, valid: set[str]):
        tile = self._tile_under_player()
        if tile is None:
            return None
        tx, ty = tile
        for nx, ny in ((tx,ty),(tx+1,ty),(tx-1,ty),(tx,ty+1),(tx,ty-1)):
            if 0 <= nx < self.world.w and 0 <= ny < self.world.h:
                if self.world.objects.get((nx,ny)) in valid:
                    return (nx, ny)
        return None

    def _update_stair_logic(self, dt: float):
        if self._stair_cooldown > 0:
            self._stair_cooldown -= dt
            return   # hard block during cooldown — nothing fires

        tile = self._tile_under_player()

        if tile is None:
            self._last_stair_tile = None
            return

        tx, ty = tile
        ch  = self.world.rows[ty][tx] if 0 <= ty < self.world.h and 0 <= tx < self.world.w else "."
        obj = self.world.objects.get((tx, ty))
        stair = obj if obj in ("u","d") else (ch if ch in ("u","d") else None)

        if stair is None:
            # Stepped off stair — clear the lock so next stair can fire
            self._last_stair_tile = None
            return

        # Guard: store the stair SYMBOL (not tile coords) so _shift_viewport
        # changing tile coords on chunk crossings cannot break the lock.
        if self._last_stair_tile is not None:
            return   # still on a stair we already used — wait until player leaves

        self._last_stair_tile = stair   # "u" or "d"
        if stair == "d":
            self._go_down()
        else:
            self._go_up()


    # ── Minecraft inventory helpers ───────────────────────────────────────────

    def _add_item(self, name: str, count: int = 1) -> int:
        """
        Add count of item to inventory. Thin forwarding wrapper — the
        real implementation now lives on self.inv_system (see
        inventory.Inventory.add_item for the full docstring covering
        stacking behaviour and the return value's meaning). Kept as a
        real GamePanel method (not just inlined at each call site)
        since self._add_item(...) is called from many places throughout
        this file — chest/furnace/station handlers, monster loot,
        block-break drops — and rewriting every one of those to say
        self.inv_system.add_item(...) instead would be a lot of
        mechanical churn for no real benefit over keeping one thin
        pass-through here.

        This is also THE single hook point for recipe-book unlocks (see
        _check_recipe_unlocks) — every single way an item can enter the
        player's inventory in this entire file funnels through this one
        method already (that's the whole reason its docstring lists so
        many callers above), so it's the correct, complete place to
        check "did the player just gain something that unlocks a new
        recipe" without needing to duplicate that check at each of
        those many call sites individually.
        """
        leftover = self.inv_system.add_item(name, count)
        if leftover < count:
            # At least SOME of it was actually added (a full inventory
            # returning leftover == count means nothing was gained, so
            # there's genuinely nothing new to check unlocks against).
            self._check_recipe_unlocks(name)
        return leftover

    def _check_recipe_unlocks(self, item_name: str):
        """
        The "unlock by possession" half of the recipe book — called
        right after `item_name` was actually added to the inventory
        (see _add_item). For every TABLE/ANVIL recipe not yet in
        self._unlocked_recipes, if `item_name` is one of its required
        ingredients, unlock it and queue a toast.

        Deliberately checks only recipes that use `item_name` specifically
        (via a linear scan of all_book_recipes() — 38 total recipes, so
        this is cheap even called on every single item pickup) rather
        than re-scanning the player's ENTIRE inventory against every
        recipe every time something is added — the newly-added item is
        the only thing that could possibly have just caused a NEW
        unlock; every other ingredient the player already possessed
        would have already triggered its own unlock the first time it
        was gained.

        A recipe unlocks once the player possesses at least one of EVERY
        distinct ingredient it needs (Recipe.ingredient_counts().keys()
        — an aggregate set, not the shaped grid). Quantity is not
        checked (one plank + one stick unlocks the wood sword), and the
        unlock is permanent. Locked recipes are hidden from the book
        entirely (see _recipe_book_visible_recipes).
        """
        for recipe in crafting.all_recipe_variants():      # every variant: crimson-wood versions count too
            if recipe.output in self._unlocked_recipes:
                continue
            needed = recipe.ingredient_counts()
            if item_name not in needed:
                continue
            # Unlock only once the player holds at least one of EVERY
            # distinct ingredient (quantity doesn't matter, and a recipe
            # stays unlocked for good once earned -- spending the items
            # later never re-locks it). The ingredient that was just
            # picked up is always the one that completes the set, so
            # checking only recipes that use `item_name` still catches
            # every possible new unlock.
            #
            # "Held" also covers the item that was JUST gained and any
            # stack sitting on the cursor: a freshly crafted result goes
            # onto the mouse cursor (dragging), not into a slot, so
            # count_item() alone can't see it yet and the recipe would
            # stay locked until the item was dropped and picked up again.
            cursor = [c for c in (self._dragging,
                                  getattr(self.inv_system, "dragging", None)) if c]
            cursor_names = {c[0] for c in cursor}

            def _held(ing):
                return (ing == item_name
                        or ing in cursor_names
                        or self.inv_system.count_item(ing) > 0)

            if all(_held(ing) for ing in needed):
                self._unlocked_recipes.add(recipe.output)
                self._queue_recipe_toast(recipe.output)

    def _refresh_recipe_unlocks(self):
        """Re-check everything the player is carrying against the recipe book.

        Unlocks normally fire only when an ingredient is PICKED UP, so a
        recipe added in an update (or an old save's inventory) would never
        unlock for someone who already holds its ingredients. Called when a
        crafting station opens so those recipes appear immediately.
        """
        seen = set()
        for slot in list(self._hotbar_list()) + list(self._inv_grid_list()):
            if slot and slot[0] not in seen:
                seen.add(slot[0])
                self._check_recipe_unlocks(slot[0])

    def _queue_recipe_toast(self, output_item: str):
        """Add one newly-unlocked recipe's result item to the toast
        cycle queue and (re)start its display timer. Called only from
        _check_recipe_unlocks. Appending to an already-nonempty queue
        (multiple unlocks in the same _add_item call, or several
        pickups in quick succession before the previous toast finished)
        naturally extends what _draw_recipe_book_toast has left to
        cycle through — see that method — rather than needing separate
        "is a toast already showing" branching here."""
        self._recipe_toast_queue.append(output_item)
        self._recipe_toast_timer = self.RECIPE_TOAST_SECONDS

    def _remove_item_from_slot(self, slot_idx: int, count: int = 1):
        """Remove count from a specific slot; clear slot if empty.
        Thin forwarding wrapper — see _add_item's docstring for why
        this stays a real GamePanel method rather than being inlined
        at each call site. Also called directly from key_handler.py
        (the quick-use-potion hotkey), so this name specifically MUST
        keep working as gp._remove_item_from_slot(...)."""
        self.inv_system.remove_item_from_slot(slot_idx, count)

    def _hotbar_list(self) -> list:
        """Return the 9-slot hotbar portion of the player's inventory.
        Thin forwarding wrapper — see _add_item's docstring for why."""
        return self.inv_system.hotbar_list()

    def _inv_grid_list(self) -> list:
        """Return the main-grid portion of the player's inventory.
        Thin forwarding wrapper — see _add_item's docstring for why."""
        return self.inv_system.inv_grid_list()

    def _hit_breakable_objects(self):
        """
        Check the single tile under the mouse cursor for something
        breakable — a placed object (tree, sandbox wall, rail) or a
        map-tile wall ("#", or an ore wall "g"/"i"/"b"). Only that one
        tile is ever affected, and only if it's within reach of the
        player (same adjacency rule as placing/interacting) — the attack
        swing hitbox is intentionally generous for hitting monsters, but
        breaking should always be precise: whatever's under the cursor,
        nothing else, even if the swing rect happens to clip a
        neighbouring tile too.

        Ore walls require a pickaxe of sufficient tier to take ANY
        damage — hitting one with the wrong tool (or no pickaxe) does
        nothing at all, same as real Minecraft refusing to drop ore
        without the right pickaxe.

        Applies 1 damage per attack, spawns a small particle burst and
        plays a hit sound on every hit, and on the final hit removes the
        wall/object, drops its item into the inventory, and spawns a
        bigger burst.

        Walls (including ore) always leave dirt ("M") behind once
        broken, instead of whatever floor happened to be under them —
        matching the idea that walls sit on a dirt base, not grass.
        """
        if self.world is None or self.player is None:
            return

        mouse_tile = self._tile_under_mouse()
        if mouse_tile is None:
            return
        tx, ty = mouse_tile

        # Must be within reach of the player — same rule as placing.
        player_tile = self._tile_under_player()
        if player_tile is None:
            return
        ptx, pty = player_tile
        if max(abs(tx - ptx), abs(ty - pty)) > 1:
            return

        pos = (tx, ty)

        # A wall-mounted decoration (torch or lever) always takes priority
        # over the wall it's sitting on — breaking it removes ONLY the
        # decoration and leaves the wall completely untouched. Uses the
        # same _object_hp/particle/sound/drop machinery as every other
        # breakable so it stays consistent. The kind is derived from
        # whichever symbol is actually there ("L" -> torch, "Lv" -> lever)
        # rather than assumed, since this dict can hold either.
        wall_symbol = self.world.wall_torches.get(pos)
        if wall_symbol is not None:
            wall_kind = break_kind_for_symbol(wall_symbol)
            wkey = self._wkey(pos)
            # A bell is RUNG by a hit, like Minecraft's — it is metal, so
            # only a pickaxe actually breaks it (see breakables.py "bell").
            if wall_kind == "bell" and self._held_pickaxe_tier() is None:
                self._ring_bell(pos)
                return
            current_hp = self._object_hp.get(wkey, BREAKABLE_HP[wall_kind])
            current_hp -= self._held_mining_damage(wall_kind)

            cx = tx * self.tile_size + self.tile_size // 2
            cy = ty * self.tile_size + self.tile_size // 2
            self.particles.spawn_burst(cx, cy, wall_kind, count=3)
            self.sound.play_break()

            if current_hp <= 0:
                del self.world.wall_torches[pos]
                self._object_hp.pop(wkey, None)
                self._bell_ring_time.pop(wkey, None)
                # Wall-mounted sign specifically: clear its saved text
                # so a NEW sign placed at this same wall tile later
                # starts blank rather than silently inheriting whatever
                # was written on the one just broken — same idea as
                # clearing _sapling_growth when a planted sapling breaks,
                # just below in the floor-object branch.
                if wall_kind == "sign":
                    self._sign_text.pop(wkey, None)
                    self.villages.release_sign(wkey)   # a village house sign: the player owns this spot now
                drop_name, drop_count = BREAK_DROPS[wall_kind]
                # Physical ground drop, same as every other breakable —
                # NOT self._add_item directly, which silently discards
                # the item when the inventory is full instead of leaving
                # it somewhere the player can still pick it up from.
                #
                # Spawns at the PLAYER's tile, not the wall's — unlike
                # every other breakable, breaking a wall-mounted decoration
                # leaves the wall itself still standing (that's the whole
                # point of the feature), so the decoration's own tile is
                # still solid and guaranteed to still be a wall. The
                # player's own tile is guaranteed open ground since
                # they're standing on it right now.
                drop_cx = ptx * self.tile_size + self.tile_size // 2
                drop_cy = pty * self.tile_size + self.tile_size // 2
                # If THIS torch was placed with real tracked burn-down
                # (see _placed_torch_seconds_remaining's own comment in
                # __init__), hand it to the ground drop so picking it
                # back up restores it instead of coming back fresh —
                # None for every other wall decoration (lever, sign)
                # and for a torch that never had any tracked wear, so
                # this is a no-op for them exactly as it always was.
                placed_secs = (self._placed_torch_seconds_remaining.pop(self._wkey((tx, ty)), None)
                               if drop_name == "torch" else None)
                self._spawn_item_drop(drop_name, drop_count, drop_cx, drop_cy,
                                     torch_seconds_remaining=placed_secs)
                self.particles.spawn_burst(cx, cy, wall_kind, count=7)
            else:
                self._object_hp[wkey] = current_hp
            return

        # Objects render on top of the floor, so they take priority
        # over a map-tile wall at the same position (shouldn't
        # normally overlap, but objects are the more specific case).
        symbol = self.world.objects.get(pos)
        is_map_wall = False
        if symbol is None:
            if not (0 <= ty < self.world.h and 0 <= tx < self.world.w):
                return
            map_char = self.world.rows[ty][tx]
            if map_char in ("#", "S", "g", "i", "b", "Q", "N", "O", ".", "x", "9", "M", "f", "w") \
                    or map_char in furniture.CARPET_CHARS or map_char in nf_floors.CHARS:
                symbol = map_char
                is_map_wall = True
            else:
                return

        if is_map_wall and symbol == "." and self._held_tool_type() == "hoe":
            self._hoe_grass(tx, ty)       # a hoe never digs grass up: it shakes seeds out of it
            return

        if is_map_wall and symbol == "#":
            wall_material = self.world._local_wall_type(tx, ty, self.wall_type)
            kind = break_kind_for_symbol(symbol, wall_material)
            if kind == "wall_rock" and self.current_depth == DEPTH_NETHER:
                kind = "wall_nether_rock"       # the red rock of Netherfall gives NETHER rock, not overworld rock
        elif is_map_wall and symbol == "S":
            # Explicit stone patch — always stone, regardless of the
            # chunk's default wall_type or wood-floor-adjacency blending
            # ("#" gets those; "S" is deliberately stone no matter what).
            kind = break_kind_for_symbol("#", "stone")
            if self.current_depth == DEPTH_NETHER:
                kind = "wall_fortress"          # a fortress wall gives a FORTRESS wall, not overworld stone
        else:
            kind = break_kind_for_symbol(symbol)
        if kind is None:
            return

        # Vearn's arena wall is sealed with magic until he is dead (netherfall/dimension.py)
        if is_map_wall and symbol == "Q" and self._nf_tile_sealed(tx, ty):
            self._nf_sealed_hit(tx, ty)
            return

        # Ore gating: need a pickaxe of sufficient tier equipped, or the
        # attack does nothing at all — no partial damage, no particles,
        # exactly like swinging at Minecraft stone with your bare hand.
        if is_ore_kind(kind):
            held_tier = self._held_pickaxe_tier()
            if not can_mine_ore(kind, held_tier):
                self._deny_break(tx, ty, kind)
                return
        # Furnace/Anvil gating: stone/metal stations need a pickaxe too
        # (the wooden Crafting Table doesn't — it's absent from
        # STATION_MIN_TIER, so can_break_station lets it through).
        elif is_station_kind(kind):
            held_tier = self._held_pickaxe_tier()
            if not can_break_station(kind, held_tier):
                self._deny_break(tx, ty, kind)
                return
        # Floor-tile gating: wood/stone floor, grass, sand, and road all
        # need a shovel to dig up at all — same "wrong tool = zero
        # damage, no partial progress, no particles" rule as ore needing
        # the right pickaxe. This is what keeps every sword-swing near
        # ordinary grass/sand from doing anything at all.
        elif is_floor_kind(kind):
            held_tier = self._held_shovel_tier()
            if not can_dig_floor(kind, held_tier):
                self._deny_break(tx, ty, kind)
                return
            # Digging dirt leaves a SOLID hole, so it must never open under
            # the player or any mob/animal/villager — they'd be stuck inside
            # a solid tile (same idea as _entity_blocks_placement).
            if kind in ("floor_dirt", "floor_netherrack") and self._entity_overlaps_tile(tx, ty):
                self._deny_break(tx, ty, kind)
                return
        # Generic wall gating (rock/stone, non-ore): needs a pickaxe of
        # ANY tier, or the attack does nothing at all — same "no
        # pickaxe, no progress" rule ore already had. THIS IS THE FIX
        # for the bug where a plain rock/stone wall had no tool
        # requirement at all and could be broken bare-handed — see
        # WALL_MIN_TIER's own comment in breakables.py for the full
        # story. Deliberately does NOT cover wall_wood (a wood wall is
        # axe-territory, matched further below alongside trees, not
        # pickaxe-territory — is_wall_kind only returns True for the
        # stone/rock entries in WALL_MIN_TIER).
        elif is_wall_kind(kind):
            held_tier = self._held_pickaxe_tier()
            if not can_break_wall(kind, held_tier):
                self._deny_break(tx, ty, kind)
                return

        tile_size = self.tile_size
        cx = tx * tile_size + tile_size // 2
        cy = ty * tile_size + tile_size // 2

        wkey = self._wkey(pos)
        now_ms = pygame.time.get_ticks()
        last_ms = self._object_hit_ms.get(wkey)
        if last_ms is not None and now_ms - last_ms > BREAK_PROGRESS_RESET_MS:
            self._object_hp.pop(wkey, None)          # you stopped mining: block heals
        self._object_hit_ms[wkey] = now_ms
        current_hp = self._object_hp.get(wkey, BREAKABLE_HP[kind])
        dmg = self._held_mining_damage(kind)
        if kind == "cobweb" and getattr(self.player, "in_web", False):
            dmg *= self.WEB_STUCK_BREAK_MULT        # tangled in it: cutting free takes much longer
        current_hp -= dmg
        # Durability consumed only for objects that DON'T naturally
        # break in a single hit — matches Minecraft's own stated rule
        # ("Breaking a block that naturally breaks instantly counts as
        # 0 uses") using this project's own BREAKABLE_HP[kind] == 1 as
        # the precise "instant break" signal, rather than guessing from
        # category (bed and floor_road are both 1 HP despite living in
        # this same general code path alongside genuinely multi-hit
        # things like ore/wall/tree, so checking the actual HP number
        # is what gets this right for every kind, not just the obvious
        # ones).
        if BREAKABLE_HP[kind] > 1:
            self._consume_tool_durability(self._selected_slot)

        # Small burst on every hit — a few chips flying out
        self.particles.spawn_burst(cx, cy, kind, count=3)
        self.sound.play_break()

        if current_hp <= 0:
            # A carpet comes up by hand and gives its floor back (world/furniture.py).
            if kind == furniture.KIND_CARPET and is_map_wall:
                self._break_carpet(tx, ty, symbol, cx, cy, wkey)
                return
            # A cloth table loses its CLOTH first; the plain table stays and is broken on its own.
            if kind == furniture.KIND_CLOTH_TABLE and not is_map_wall:
                self._strip_table_cloth(tx, ty, symbol, cx, cy, wkey)
                return
            # Broken! Drop the item, bigger burst, clear HP tracking.
            if kind in ("floor_wood", "floor_stone", "floor_grass", "floor_sand", "floor_road",
                        "floor_dirt", "floor_farmland", *nf_floors.KIND.values()):
                # Wood/stone floor sit ON TOP of dirt, so digging one up
                # reveals the depth's plain ground underneath — grass in
                # the overworld, dirt/dungeon-floor everywhere else.
                # Grass/sand/road are themselves the SURFACE layer (they
                # can only ever be placed on dirt in the first place —
                # see _place_block), so digging any of them up always
                # reveals dirt specifically, never cycles back to grass.
                if kind in ("floor_wood", "floor_stone"):
                    depth = getattr(self, "current_depth", 0)
                    new_floor = "." if depth == 0 else self._base_floor()
                elif kind in ("floor_dirt", "floor_netherrack"):
                    # Dirt has nothing underneath: dig it and you get a HOLE
                    # ("H" — solid, autotiled shores). A dirt item refills it
                    # (netherrack, in Netherfall).
                    new_floor = "H"
                else:
                    new_floor = self._base_floor()       # grass/sand/road: dirt; nylium/soul sand/...: netherrack
                self.world.set_tile(tx, ty, new_floor)
                self._record_tile_edit(tx, ty, new_floor)
                self._object_hp.pop(wkey, None)
                if kind in BREAK_DROPS:
                    # floor_road has no BREAK_DROPS entry on purpose —
                    # tilling it in the first place didn't consume an
                    # item, so untilling it doesn't return one either.
                    item_name, item_count = BREAK_DROPS[kind]
                    self._spawn_item_drop(item_name, item_count, cx, cy)
                self.particles.spawn_burst(cx, cy, kind, count=8)
                if new_floor == "H":
                    self._maybe_reveal_buried_chest(tx, ty)  # a player-buried chest?
                    self._maybe_reveal_treasure(tx, ty)      # a buried chest lies under this dirt?
                self.world.rebuild_blocked()
                return
            is_wall = kind.startswith("wall_") or is_ore_kind(kind)
            if is_map_wall:
                new_floor = self._base_floor() if is_wall else "."
                self.world.set_tile(tx, ty, new_floor)
                self._record_tile_edit(tx, ty, new_floor)
            else:
                del self.world.objects[pos]
                if is_wall and self.world.rows[ty][tx] in (".", nf_floors.NYLIUM):
                    _base = self._base_floor()
                    self.world.set_tile(tx, ty, _base)
                    self._record_tile_edit(tx, ty, _base)
            self._object_hp.pop(wkey, None)
            self._object_hit_ms.pop(wkey, None)
            # A torch/lever/sign mounted on this wall pops off with it — the
            # wall it hung on is gone (same rule lava already follows). This
            # also covers placed wall blocks ("Wm" stronghold posts), which
            # worldgen now uses for dungeon torches.
            if is_wall:
                self._drop_wall_mount(pos)
            # Breaking a furnace with something still inside gives all of
            # it back too — input, fuel, AND output — same as Minecraft
            # spilling a furnace's contents when it's mined. They pop out
            # as real bouncy drops now, not a teleport into the inventory.
            if kind == "station_furnace":
                leftover = self._furnace_state.pop(wkey, None)
                if leftover:
                    for slot_key in ("input", "fuel", "output"):
                        item = leftover.get(slot_key)
                        if item:
                            self._spawn_item_drop(item[0], item[1], cx, cy)
            # Breaking a cauldron spills its contents and leaves the
            # campfire it was sitting on (the cauldron item drops below).
            elif kind == "cauldron":
                self.world.objects[pos] = "K"
                leftover = self._furnace_state.pop(wkey, None)
                if leftover:
                    for slot_key in ("input", "bottles", "fuel", "output"):
                        item = leftover.get(slot_key)
                        if item:
                            self._spawn_item_drop(item[0], item[1], cx, cy)
            # Same idea for a chest — whatever loot is (or would be) inside
            # spills onto the ground rather than vanishing, and the cache
            # entry is cleared so a chest placed here later starts fresh.
            elif kind == "chest":
                cache_key = self._chest_key((tx, ty))
                if cache_key in self._chest_inv_cache:
                    contents = self._chest_inv_cache.pop(cache_key)
                else:
                    contents = self._fresh_chest_loot((tx, ty), self._chest_loot_kind(symbol))
                for item in contents:
                    if item:
                        wear = item[2] if len(item) > 2 else None
                        self._spawn_item_drop(
                            item[0], item[1], cx, cy,
                            torch_seconds_remaining=wear if item[0] == "torch" else None,
                            uses_remaining=wear if item[0] != "torch" else None)
            # A bookshelf spills every book it holds, then drops itself below.
            # A never-opened natural shelf rolls its deterministic contents first.
            elif kind == "bookshelf":
                cache_key = self._bookshelf_key((tx, ty))
                if cache_key in self._bookshelf_inv_cache:
                    contents = self._bookshelf_inv_cache.pop(cache_key)
                else:
                    contents = self._fresh_bookshelf_books((tx, ty))
                for item in contents:
                    if item:
                        self._spawn_item_drop(item[0], item[1], cx, cy)
            # A READY composter spills its bone meal when it breaks (a half-full one holds
            # nothing worth keeping), like Minecraft. The composter item itself drops below.
            elif kind == "composter" and composting.composter_level(symbol) == composting.COMPOSTER_MAX:
                self._spawn_item_drop("bone_meal", 1, cx, cy)
            # Breaking a still-growing sapling clears its timer — so if
            # another sapling is planted at this same tile later, it
            # starts a fresh 0-progress timer instead of silently
            # inheriting whatever progress the old one had made.
            elif kind in ("sapling_planted", "wheat_young", "wheat_ripe",
                          "sugar_young", "sugar_ripe"):
                self._sapling_growth.pop(pos, None)
            # Breaking your spawn bed clears the spawn point (falls back
            # to the world's default spawn) rather than leaving a
            # respawn pointed at a bed that no longer exists — same as
            # real Minecraft invalidating your spawn when the bed's
            # destroyed or obstructed.
            elif kind == "bed":
                broken_wx, broken_wy = self._local_to_world(tx, ty)
                if self.player_spawn_point == (broken_wx, broken_wy, self.current_depth):
                    self.player_spawn_point = None
            # Breaking a free-standing sign clears its saved text — same
            # "don't let a new object silently inherit the old one's
            # state" reasoning as the bed/sapling cases above/below, and
            # matches the wall-mounted sign's identical cleanup in the
            # wall_torches break branch earlier in this method.
            elif kind == "sign":
                self._sign_text.pop(wkey, None)
                if self.sign_editor_open and self._editing_sign_tile == pos:
                    # Extremely unlikely in practice (see this method's
                    # own call site — attacking is already blocked
                    # outright while the sign editor has focus), but if
                    # this ever changed, breaking the sign someone is
                    # actively editing must not let _close_sign_editor
                    # write their in-progress text back into a
                    # _sign_text entry for an object that no longer
                    # exists — hence save=False here specifically.
                    self._close_sign_editor(save=False)
            item_name, item_count = BREAK_DROPS[kind]
            if kind in ("tree", "tree_crimson"):
                # Trees drop a random amount of wood (1-3), not always
                # exactly the fixed count BREAK_DROPS holds — same
                # reasoning as the sapling drop just below: BREAK_DROPS
                # is shared by every breakable and only holds ONE fixed
                # item/count per kind, so a kind that needs a random
                # count gets special-cased right here at the call site
                # instead of changing the shared table for everyone.
                item_count = random.randint(1, 3)
            elif kind == "cobweb":
                # Cut down by hand / any tool it falls apart into STRING; only an IRON SWORD takes
                # it down whole and gives the cobweb back (see breakables.cobweb_drop).
                item_name, item_count = cobweb_drop(self._held_item_name())
            # Same restoration as the wall-mounted branch earlier in
            # this method, for a free-standing torch — see
            # _placed_torch_seconds_remaining's own comment in __init__.
            # None (a no-op) for every other breakable kind and for a
            # torch that never had tracked wear to begin with.
            placed_secs = (self._placed_torch_seconds_remaining.pop(self._wkey((tx, ty)), None)
                           if item_name == "torch" else None)
            self._spawn_item_drop(item_name, item_count, cx, cy,
                                 torch_seconds_remaining=placed_secs)
            extra = furniture.extra_drops(symbol)
            if extra:                              # a cloth table gives its carpet (its colour) back too
                self._spawn_item_drop(extra[0], extra[1], cx, cy)
            if kind == "wheat_ripe":
                # A harvest gives the wheat itself PLUS seeds to replant (BREAK_DROPS has the wheat).
                self._spawn_item_drop("wheat_seeds", random.randint(1, 3), cx, cy)
            if kind == "tree":
                # Trees also drop 1-3 saplings on top of their normal
                # wood drop — separate _spawn_item_drop call (not baked
                # into BREAK_DROPS, which only holds one fixed item/count
                # per kind) so every other breakable's single-drop shape
                # stays untouched.
                self._spawn_item_drop("sapling", random.randint(1, 3), cx, cy)
                # Real Minecraft rolls this per LEAF block (0.5% each,
                # dozens of leaves per tree) — this game has no separate
                # leaf blocks, a tree is one breakable object, so that
                # per-leaf rate would be unnoticeable here. TREE_APPLE_
                # DROP_CHANCE instead approximates the same "occasional,
                # not routine" whole-tree odds directly with one roll.
                if random.random() < self.TREE_APPLE_DROP_CHANCE:
                    self._spawn_item_drop("apple", random.randint(1, 3), cx, cy)
            self.particles.spawn_burst(cx, cy, kind, count=8)
            self.world.rebuild_blocked()
        else:
            self._object_hp[wkey] = current_hp

    def _deny_break(self, tx: int, ty: int, kind: str) -> None:
        """Feedback for a hit that is too weak to do anything (bare hand on
        stone, stone pickaxe on a stone wall...).  Like Minecraft you can
        still swing at it, but it just goes 'tink': one tiny spark, no
        damage, no durability used, no drop."""
        cx = tx * self.tile_size + self.tile_size // 2
        cy = ty * self.tile_size + self.tile_size // 2
        self.particles.spawn_burst(cx, cy, kind, count=1)

    def _held_pickaxe_tier(self) -> str | None:
        """Return the tier ('wood'/'stone'/'iron') of the pickaxe in the
        currently selected hotbar slot, or None if it's not a pickaxe."""
        name = self._held_item_name()
        if not name or not name.endswith("_pickaxe"):
            return None
        return name[: -len("_pickaxe")]

    def _held_shovel_tier(self) -> str | None:
        """Return the tier of the shovel in the currently selected hotbar
        slot, or None if it's not a shovel. Only 'iron_shovel' exists
        right now, but this stays forward-compatible if wood/stone
        shovel tiers ever get added."""
        name = self._held_item_name()
        if not name or not name.endswith("_shovel"):
            return None
        return name[: -len("_shovel")]

    def _held_axe_tier(self) -> str | None:
        """Return the tier of the axe in the currently selected hotbar
        slot, or None if it's not an axe. Same pattern as
        _held_pickaxe_tier/_held_shovel_tier above."""
        name = self._held_item_name()
        if not name or not name.endswith("_axe"):
            return None
        return name[: -len("_axe")]

    def _held_sword_tier(self) -> str | None:
        """Return the tier of the sword in the currently selected hotbar
        slot, or None if it's not a sword. Same pattern as the other
        _held_*_tier helpers above."""
        name = self._held_item_name()
        if not name or not name.endswith("_sword"):
            return None
        return name[: -len("_sword")]

    # Combat damage per hit, by weapon tier. Real Minecraft's own
    # numbers (fist=1, wood sword=4, stone=5, iron=6, and — genuinely,
    # confirmed directly from the wiki, not a guess — gold=4, the SAME
    # as wood, because a golden sword is deliberately weak despite
    # gold being an otherwise "better" crafting material) are scaled
    # down here to fit this game's much smaller monster HP pool (slime=3,
    # elf=4, sheep=4, undead=5 — see each monster's MAX_HP, and sheep.py's
    # max_hp values) while preserving the exact same RELATIVE ordering
    # and, specifically, preserving gold's real weakness rather than
    # smoothing it into "better than wood" the way a naive linear scale
    # would. A pickaxe or shovel used as a weapon deals the SAME as the
    # matching-tier axe — real Minecraft doesn't have a separate combat
    # value for every tool type, only sword/axe get dedicated combat
    # numbers, everything else (pickaxe, shovel, hoe) falls back to a
    # small flat value barely above fist.
    @property
    def UNARMED_DAMAGE(self) -> int:
        """Bare-hand damage per hit. Declared on the Player (player.attack_damage),
        like a monster's attack_damage; this just reads it."""
        return self.player.attack_damage if getattr(self, "player", None) else 1
    SWORD_DAMAGE = {"wood": 2, "stone": 3, "iron": 4, "gold": 2}
    # Axes hit HARDER than same-tier swords in current Minecraft (the
    # wiki's own attack-damage table has axes above swords at every
    # matching tier) but swing slower — see the attack_cooldown
    # handling right below where held_kind is set, which gives axes a
    # longer cooldown than swords for exactly this reason. Non-sword,
    # non-axe tools (pickaxe/shovel/hoe) use this SAME table when tier-
    # matched — real Minecraft doesn't give them their own dedicated
    # combat numbers either, they just deal minor damage close to fist.
    AXE_DAMAGE = {"wood": 3, "stone": 4, "iron": 5, "gold": 3}
    OTHER_TOOL_DAMAGE = {"wood": 1, "stone": 2, "iron": 2, "gold": 1}

    # What a hostile monster's touch deals to the PLAYER — the reverse
    # direction of the player-damage scaling explained just above, and
    # calibrated the same way: real Minecraft's zombie (its most
    # ordinary melee attacker) deals 2.5-3 out of a 20-point health
    # pool, roughly 12-15%. This project's player has a 10-point pool
    # (see player.py's max_hp=10), so a proportionally equivalent touch
    # would be a little over 1 — but 1 is unusable here regardless of
    # what real Minecraft's own ratio suggests: with crafting.
    # apply_armor_reduction's hard floor of 1 whenever pre-armor damage
    # is positive (see that function's own docstring for why the floor
    # itself has to exist), a base of 1 leaves NO room for armor to ever
    # show up as a different rounded integer — max(1, round(1 * x)) is
    # 1 for every x in armor's entire possible 20%-100%-remaining range,
    # so no amount of any armor could ever visibly do anything. That
    # was, one level up, the exact reported bug this whole change exists
    # to fix (a single iron helmet reduced the OLD flat-subtraction
    # damage to zero) — a value with no headroom for armor to matter is
    # just the same failure in the opposite direction. 2 is the smallest
    # value that actually leaves armor room to differ (a full iron set,
    # roughly 55-60% reduction against a hit this size, brings a 2-point
    # touch down to 1 — a real, felt difference) while still landing
    # close to the proportional Minecraft ratio above rather than
    # picking an arbitrary bigger number just to make the math easier.
    MONSTER_TOUCH_DAMAGE = 2

    def _spawn_hit_particles(self) -> None:
        """Turn every hit that landed since last frame into a burst of hit particles
        (Minecraft-style) -- this is the ONLY hit feedback on the creature itself: nothing
        blinks or fades. Every entity queues (amount, attacker) in `hit_fx` from take_damage(),
        so every source (a slime, a guard, lava, the player's sword...) looks the same, and the
        chips fly away from whoever hit it."""
        for ent in (self.player, *self.monsters, *self.sheep):
            queued = getattr(ent, "hit_fx", None)
            if not queued:
                continue
            events = list(queued)
            queued.clear()
            kind = getattr(ent, "HIT_PARTICLES", "hit")
            cx, cy = ent.rect.center
            for amount, attacker in events:
                src = None
                if attacker is PLAYER_TARGET:
                    src = self.player.rect.center
                elif attacker is not None and hasattr(attacker, "rect"):
                    src = attacker.rect.center
                away = None
                if src is not None and (cx, cy) != tuple(src):
                    away = (cx - src[0], cy - src[1])
                self.particles.spawn_hit(cx, cy, kind, amount, away, ground_y=ent.rect.bottom)

    # Seconds the player cannot be hurt right after respawning. Monsters now
    # stay where they were when you died (see respawn_after_death), and the
    # ones that killed you are often still standing next to your bed -- a
    # moment to get your bearings stops that being an instant death loop.
    # It is the player's explicit respawn protection (`_protect_t`; the sprite
    # flickers while it lasts) -- the game has no other invincibility.
    # Set to 0.0 for no protection at all.
    RESPAWN_GRACE_S = 3.0

    # Attack cooldown (seconds between swings) by weapon type — see the
    # held_kind-setting block further down for where this is actually
    # applied to self.player.attack_cooldown every frame. SWORD keeps
    # the project's original flat value exactly (0.25) since that's
    # what every pre-existing balance/feel decision in this game was
    # already made around; the other three are new, chosen to sit
    # around that same baseline in the same RELATIVE order real
    # Minecraft uses (fist fastest, sword next, axe slowest) rather
    # than imported as literal seconds from Minecraft's own numbers.
    SWORD_ATTACK_COOLDOWN = 0.25
    AXE_ATTACK_COOLDOWN = 0.40
    OTHER_TOOL_ATTACK_COOLDOWN = 0.35
    UNARMED_ATTACK_COOLDOWN = 0.15

    def _held_combat_damage(self) -> int:
        """
        How much damage the currently-held item deals in COMBAT
        (monsters/sheep) — the single place this is computed, used by
        the monster/sheep attack-damage block further down instead of
        that block's old hardcoded `1`. Checks sword first, then axe,
        then any other tool (pickaxe/shovel/hoe) at a minor flat value,
        then falls back to UNARMED_DAMAGE for a bare hand or anything
        that isn't a weapon/tool at all (blocks, food, etc. — you can
        still "attack" with a torch selected, it just does fist
        damage, matching how Minecraft doesn't refuse an attack input
        just because you're holding a non-weapon item).
        """
        sword_tier = self._held_sword_tier()
        if sword_tier is not None:
            return self.SWORD_DAMAGE.get(sword_tier, self.UNARMED_DAMAGE)
        axe_tier = self._held_axe_tier()
        if axe_tier is not None:
            return self.AXE_DAMAGE.get(axe_tier, self.UNARMED_DAMAGE)
        pickaxe_tier = self._held_pickaxe_tier()
        if pickaxe_tier is not None:
            return self.OTHER_TOOL_DAMAGE.get(pickaxe_tier, self.UNARMED_DAMAGE)
        shovel_tier = self._held_shovel_tier()
        if shovel_tier is not None:
            return self.OTHER_TOOL_DAMAGE.get(shovel_tier, self.UNARMED_DAMAGE)
        return self.UNARMED_DAMAGE

    def _held_tool_type(self) -> str | None:
        """Which TYPE of tool/weapon is held (\"pickaxe\"/\"axe\"/
        \"shovel\"/\"sword\"/\"hoe\"), or None for anything else
        (bare hands, a block, food, an empty slot). Feeds directly
        into breakables.mining_speed_multiplier's type-matching check
        — real Minecraft's own speed-bonus rule only cares about TYPE
        matching the block's category, not tier, for that first gate
        (see mining_speed_multiplier's own docstring)."""
        name = self._held_item_name()
        if not name:
            return None
        for suffix, kind in (("_pickaxe", "pickaxe"), ("_axe", "axe"),
                             ("_shovel", "shovel"), ("_sword", "sword"),
                             ("_hoe", "hoe")):
            if name.endswith(suffix):
                return kind
        return None

    def _held_mining_damage(self, target_kind: str) -> int:
        """
        How much HP a single swing removes from a BREAKABLE OBJECT
        (used by _hit_breakable_objects instead of that method's old
        hardcoded `current_hp -= 1`). Now uses the SAME real-Minecraft
        speed-multiplier mechanism (breakables.mining_speed_multiplier)
        for every gated kind — ore, generic walls, stations, AND
        trees — rather than treating trees as a one-off special case:
        confirmed directly from the wiki's own mining-speed formula
        that the entire "right tool type = faster, wrong type = same
        as bare hands" behavior is one single mechanism in vanilla,
        used everywhere, not something specific to wood. This replaces
        the previous version's separate, tree-only
        TREE_HAND_HP_MULTIPLIER special-case with the general
        mechanism it was actually approximating.

        Ore/wall/station targets are ALSO hard-gated by
        can_mine_ore/can_break_wall/can_break_station before this is
        ever called (see _hit_breakable_objects) — reaching here at
        all already means the tool passed that gate (right TYPE, right
        TIER). This function now ADDITIONALLY scales damage by the
        real tier speed multiplier on top of that gate: a wood pickaxe
        barely passing the gate on stone is still much slower than an
        iron pickaxe doing the same job, exactly matching vanilla's
        real relative speeds (wood=2x, stone=4x, iron=6x, gold=12x)
        rather than every tool that clears the gate feeling identical
        once past it.

        Tree targets are NOT hard-gated at all (confirmed from
        Minecraft's own wiki: logs "can be broken by hand, but using
        an axe is faster") — mining_speed_multiplier naturally returns
        1 (bare-hand baseline) for a non-axe or empty hand here, and
        the real per-tier multiplier for any axe, with no separate gate
        check needed since there's nothing to gate in the first place.

        BREAKABLE_HP itself is never changed by any of this — it
        stays the normal "how many bare-hand-equivalent hits" baseline
        every other piece of code that reads it already assumes (the
        debug overlay, save/load, anywhere else BREAKABLE_HP[kind] is
        read directly) — the multiplier is applied entirely on the
        DAMAGE side (more HP removed per hit with the right tool),
        never by inflating or shrinking the target's own HP pool,
        which is exactly why this whole system works without needing
        any fractional-damage state anywhere: HP counts are always
        whole numbers, and scaling the FAST case's damage up (rather
        than trying to make the slow case deal less than 1) is what
        keeps that true.
        """
        tool_type = self._held_tool_type()
        if tool_type == "pickaxe":
            tool_tier = self._held_pickaxe_tier()
        elif tool_type == "axe":
            tool_tier = self._held_axe_tier()
        elif tool_type == "shovel":
            tool_tier = self._held_shovel_tier()
        else:
            tool_tier = None
        return mining_speed_multiplier(target_kind, tool_type, tool_tier)



    def _tool_tier_for_durability(self, item_name: str | None) -> str | None:
        """Which tier (for TOOL_DURABILITY lookup) `item_name` is, or
        None if it isn't a tiered tool/weapon at all. Covers sword/axe/
        pickaxe/shovel/hoe — every tiered tool/weapon this project has —
        by checking the same suffixes the individual _held_*_tier
        helpers each check, rather than calling all five of those
        (which would mean five redundant _held_item_name calls for
        what's fundamentally one question: 'is this ANY tiered tool,
        and if so what tier'). Armor is NOT covered here — it has its
        own durability lookup, ARMOR_DURABILITY (by full item name
        directly, not by tier, since durability varies by SLOT even
        within one material — an iron chestplate and an iron boot don't
        share a number the way TOOL_DURABILITY's per-tier value already
        covers every tool of that tier). See _durability_max_for, which
        checks both this and ARMOR_DURABILITY so callers that just want
        "how much durability can this item ever have" don't need to
        know which of the two systems a given item belongs to."""
        if not item_name:
            return None
        if item_name in magic.SPELLS:
            TOOL_DURABILITY[item_name] = magic.SPELLS[item_name][4]
            return item_name
        if item_name == crafting.BOW:
            return "bow"                  # the bow wears out per arrow shot (TOOL_DURABILITY["bow"])
        for suffix in ("_sword", "_axe", "_pickaxe", "_shovel", "_hoe"):
            if item_name.endswith(suffix):
                return item_name[: -len(suffix)]
        return None

    def _durability_max_for(self, item_name: str | None) -> int | None:
        """Max durability (whole uses/hits before breaking) for
        `item_name` regardless of which system it belongs to — a tiered
        tool/weapon (via _tool_tier_for_durability + TOOL_DURABILITY) or
        an armor piece (via crafting.ARMOR_DURABILITY directly, since
        that table is already keyed by full item name). None if
        `item_name` is neither — a torch's own HELD_TORCH_DURATION_
        SECONDS is intentionally NOT folded in here despite also being
        a kind of durability, since it's measured in seconds rather
        than discrete uses and every one of this method's callers
        already handles the torch case on its own for exactly that
        reason (see _hotbar_durability_lookup and _item_tooltip_lines,
        both of which check for "torch" before ever reaching this)."""
        if not item_name:
            return None
        tier = self._tool_tier_for_durability(item_name)
        if tier is not None:
            return TOOL_DURABILITY.get(tier)
        return crafting.ARMOR_DURABILITY.get(item_name)

    def _consume_tool_durability(self, slot_idx: int):
        """
        Called once per meaningful use (a landed attack, or a mining
        hit that got past every gate — see the two call sites in the
        combat block and _hit_breakable_objects) of whatever tiered
        tool/weapon sits in hotbar slot `slot_idx`. Decrements that
        slot's tracked remaining uses (see _tool_uses_remaining's own
        docstring in __init__ for why this is SLOT-keyed, not item-
        identity-keyed), lazily starting from the full
        TOOL_DURABILITY[tier] the first time a given slot's tool is
        ever actually used rather than pre-populated for every
        possible tool up front.

        Breaks the tool (removes exactly 1 from the slot, clears this
        slot's durability tracking entirely) the instant uses reach 0
        — matching Minecraft's own "tool breaks after its last use,
        not before" timing: the swing/hit that empties it still counts
        and still lands, THEN it breaks, rather than refusing the
        final use outright.

        Does nothing at all for a non-durability item in that slot
        (blocks, food, potions, an empty slot, bare hands) — those
        have no tier suffix, _tool_tier_for_durability returns None,
        this returns immediately.
        """
        if slot_idx < 0 or slot_idx >= len(self._slots):
            return
        slot = self._slots[slot_idx]
        if slot is None:
            return
        item_name, _count = slot
        tier = self._tool_tier_for_durability(item_name)
        if tier is None:
            return

        max_uses = TOOL_DURABILITY.get(tier)
        if max_uses is None:
            return

        tracked = self._tool_uses_remaining.get(slot_idx)
        # tracked is (item_name_when_last_used, remaining) — if a
        # DIFFERENT item now occupies this slot (the player swapped out
        # a used tool for a fresh one, or even a fresh tool of the same
        # TIER but a different type, e.g. iron_pickaxe -> iron_axe),
        # the old count belongs to an item that isn't here anymore and
        # must NOT carry over onto whatever's here now — start fresh at
        # max_uses instead. This is what actually distinguishes "the
        # same physical slot still holds the same worn tool" (correctly
        # continues its count) from "a different tool just landed in
        # this slot" (correctly resets), which a bare int keyed only by
        # slot_idx could never tell apart on its own.
        if tracked is not None and tracked[0] == item_name:
            remaining = tracked[1]
        else:
            remaining = max_uses
        remaining -= 1

        if remaining <= 0:
            self._tool_uses_remaining.pop(slot_idx, None)
            self._remove_item_from_slot(slot_idx, 1)
            self.sound.play_item_break()
        else:
            self._tool_uses_remaining[slot_idx] = (item_name, remaining)

    def _tick_torch_durability(self, dt: float):
        """
        Called once per frame (see the main tick chain further down)
        to burn down an off-hand-equipped torch over real time — see
        breakables.HELD_TORCH_DURATION_SECONDS and the honesty note on
        that constant for why this mechanic doesn't correspond to
        anything in actual vanilla Minecraft. A torch PLACED in the
        world (world.objects/wall_torches) never reaches this method
        at all — this only ever looks at self.equipped["offhand"],
        exactly the same off-hand slot _active_light_sources already
        checks to decide whether the player is currently emitting
        light, so "does this player currently have working held-torch
        light" and "is this the torch this method burns down" are
        always asking about the exact same, single piece of state.

        Ticks self._torch_offhand_seconds_remaining down by real dt
        while a torch is equipped off-hand. Deciding what value that
        countdown STARTS at — full duration for a fresh torch, or a
        resumed value for one that was equipped before, used a while,
        taken off, and is now going back on — happens entirely in
        _on_offhand_torch_equipped, at the moment of equipping, not
        here. This method's own "if None: start at full" below is
        purely a defensive fallback (e.g. a save file loaded with a
        torch already equipped off-hand from a version of this code
        that didn't yet set this up correctly) — under normal play the
        equip hook has always already set the right starting value
        before this method's next tick ever runs.

        An earlier version of this mechanic left the countdown
        untouched across unequip/re-equip so the SAME torch would
        resume correctly, but had no way to tell that torch apart from
        a completely different, fresh one also being equipped — so
        putting on ANY torch silently resumed whatever countdown the
        PREVIOUS one had left. That's fixed now: _on_offhand_torch_
        removed banks a genuinely-used torch's remaining time into
        _torch_seconds_remaining (keyed to whatever slot it lands in),
        and _on_offhand_torch_equipped looks THAT up by slot before
        deciding whether to resume or start fresh — see either
        method's own docstring for the full mechanism.
        """
        # Sweep dead tracking entries first — deliberately ABOVE the
        # early return below, since stale entries need clearing
        # exactly when no torch is equipped (a torch dropped or moved
        # away leaves its banked time behind, and the off-hand slot is
        # empty in precisely that situation). See _prune_torch_
        # tracking.
        self._prune_torch_tracking()

        is_torch_equipped = self.equipped.get("offhand") == "torch"

        if not is_torch_equipped:
            return

        if self._torch_offhand_seconds_remaining is None:
            self._torch_offhand_seconds_remaining = HELD_TORCH_DURATION_SECONDS

        self._torch_offhand_seconds_remaining -= dt
        if self._torch_offhand_seconds_remaining <= 0:
            # Burned out — the torch is simply gone (no "burnt-out
            # torch" item exists in this project the way vanilla's own
            # April Fools' burnt-out-torch block does — see the
            # research this feature was built from), same as a broken
            # tool disappearing from _consume_tool_durability above.
            self.equipped["offhand"] = None
            self._torch_offhand_seconds_remaining = None
            self.sound.play_item_break()

    def _chest_item_tooltip_lines(self, item_name: str, wear):
        """Tooltip for an item sitting INSIDE a chest: its own wear (None = unworn = full)."""
        return self._item_tooltip_lines(item_name, None, wear=wear, explicit=True)

    def _chest_durability_lookup(self) -> dict:
        """{chest_slot: (remaining, max)} for worn items in the open chest (drives its bars)."""
        lookup = {}
        for i, item in enumerate(self._chest_slots):
            if item is None or len(item) < 3:
                continue
            name, wear = item[0], item[2]
            max_v = (HELD_TORCH_DURATION_SECONDS if name == "torch" else self._durability_max_for(name))
            if max_v is not None and wear is not None and wear < max_v:
                lookup[i] = (wear, max_v)
        return lookup

    def _item_tooltip_lines(self, item_name: str,
                            slot_idx: int | None = None,
                            wear=None, explicit: bool = False) -> list[str] | None:
        """
        Build a Minecraft-style multi-line tooltip for `item_name` —
        name, then (for a tool/weapon/torch) attack damage, attack
        speed, and durability, each its own line, matching the real
        game's own item tooltip layout precisely. Returns None for a
        plain item (a block, food, a potion) so the caller falls back
        to its existing single-line name-only tooltip instead — this
        function only ever adds VALUE for durability-tracked items,
        it doesn't replace the plain tooltip for everything.

        `slot_idx` is the ABSOLUTE index (hotbar 0-8, then the main
        grid) of the slot being hovered, supplied by ui.py's draw
        calls. It matters because durability is tracked per SLOT, not
        per item name: without it this can only report the first
        same-named item found anywhere, so hovering a pristine torch
        while a burned-down one sat in another slot used to show the
        burned-down one's remaining time. Optional, defaulting to
        None, so any caller that doesn't supply one still works (see
        _tooltip_slot_for for that fallback's own limits).

        This is a display-only computation — it does NOT consume
        durability, and can safely be called every single frame for
        whatever's currently hovered (which is exactly how it's used).
        The one thing it can mutate is pruning an entry that no longer
        describes anything real, via _torch_tracked_seconds — see
        there; that's cleanup of already-invalid state, never a change
        to a live item's wear.
        """
        display_name = ITEM_NAMES.get(item_name, item_name.replace("_", " ").title())
        lines = [display_name]

        tier = self._tool_tier_for_durability(item_name)
        tool_type = self._held_tool_type_for(item_name)

        if tool_type == "sword":
            dmg = self.SWORD_DAMAGE.get(tier, self.UNARMED_DAMAGE)
            lines.append(f"Attack Damage: {dmg}")
            lines.append(f"Attack Speed: {1 / self.SWORD_ATTACK_COOLDOWN:.1f}/s")
        elif tool_type == "axe":
            dmg = self.AXE_DAMAGE.get(tier, self.UNARMED_DAMAGE)
            lines.append(f"Attack Damage: {dmg}")
            lines.append(f"Attack Speed: {1 / self.AXE_ATTACK_COOLDOWN:.1f}/s")
        elif tool_type in ("pickaxe", "shovel", "hoe"):
            dmg = self.OTHER_TOOL_DAMAGE.get(tier, self.UNARMED_DAMAGE)
            lines.append(f"Attack Damage: {dmg}")
            lines.append(f"Attack Speed: {1 / self.OTHER_TOOL_ATTACK_COOLDOWN:.1f}/s")

        if item_name == crafting.BOW:
            lines.append(f"Arrow Damage: 1-{ranged.ARROW_DAMAGE_MAX} (by draw)")
            tool_type = "bow"                 # so the durability line below is shown for it too

        if tool_type is not None and tier is not None:
            max_uses = TOOL_DURABILITY.get(tier)
            if max_uses is not None:
                remaining = max_uses
                lookup_idx = None if explicit else self._tooltip_slot_for(item_name, slot_idx)
                if explicit:
                    if wear is not None:
                        remaining = wear      # an item inside a chest: its own recorded wear
                elif lookup_idx is not None:
                    tracked = self._tool_uses_remaining.get(lookup_idx)
                    if tracked is not None and tracked[0] == item_name:
                        remaining = tracked[1]
                lines.append(f"Durability: {remaining} / {max_uses}")

        if item_name == "torch":
            lines.append("Off-hand: provides light")
            # Always shows a number (unlike the durability BAR, which
            # only appears once actually used — see _hotbar_durability_
            # lookup) since that matches how the tool durability line
            # right above always shows too.
            remaining_secs = HELD_TORCH_DURATION_SECONDS
            lookup_idx = None if explicit else self._tooltip_slot_for("torch", slot_idx)
            if explicit and wear is not None:
                remaining_secs = wear
            elif lookup_idx is not None:
                tracked = self._torch_tracked_seconds(lookup_idx)
                if tracked is not None:
                    remaining_secs = tracked
            lines.append(f"Burns out in: {int(remaining_secs)}s")

        return lines if len(lines) > 1 else None

    def _tooltip_slot_for(self, item_name: str, slot_idx: int | None) -> int | None:
        """
        Which slot index _item_tooltip_lines should read durability
        from for a hover on `item_name`.

        Normally just `slot_idx` — the exact slot the cursor is over,
        passed in by ui.py — which is the whole point: durability is
        tracked per slot, so reading the hovered slot's own entry is
        the only way to describe the item actually under the cursor
        rather than some same-named one elsewhere.

        Falls back to searching for the first slot holding that name
        when slot_idx is None (a caller that doesn't supply one, or a
        hover somewhere with no slot identity at all). That fallback
        is the old, imprecise behaviour and is kept only so this stays
        correct-ish rather than crashing for such callers — it can
        report a different physical item's wear, which is exactly what
        passing a real slot_idx avoids. Returns None if even the
        fallback finds nothing, meaning "no tracked wear, show full".
        """
        if slot_idx is not None:
            if 0 <= slot_idx < len(self._slots):
                slot = self._slots[slot_idx]
                if slot is not None and slot[0] == item_name:
                    return slot_idx
            return None

        for idx, slot in enumerate(self._slots):
            if slot is not None and slot[0] == item_name:
                return idx
        return None

    def _held_tool_type_for(self, item_name: str | None) -> str | None:
        """Same suffix-matching idea as _held_tool_type, but for an
        ARBITRARY item name rather than specifically whatever's
        currently selected — _item_tooltip_lines needs to build a
        tooltip for whatever slot is being HOVERED, which usually
        isn't the selected slot at all."""
        if not item_name:
            return None
        for suffix, kind in (("_pickaxe", "pickaxe"), ("_axe", "axe"),
                             ("_shovel", "shovel"), ("_sword", "sword"),
                             ("_hoe", "hoe")):
            if item_name.endswith(suffix):
                return kind
        return None

    def _torch_entry_is_stale(self, slot_idx: int, tracked: tuple) -> bool:
        """
        Whether the banked burn-down entry `tracked` for ABSOLUTE slot
        `slot_idx` no longer describes anything real, and so must not
        be read or inherited. The single definition of that rule, so
        it can't drift between the reader (_torch_tracked_seconds) and
        the sweeper (_prune_torch_tracking).

        An entry is stale when the slot no longer holds exactly the
        one torch that was banked there:

          - the slot is empty, or holds a different item entirely (the
            player moved the used torch elsewhere by an ordinary drag,
            dropped it, or spent it). Left in place, this is precisely
            what would let a LATER, unrelated torch landing in the
            same slot silently inherit a dead torch's countdown — the
            same class of bug as the global-counter one this whole
            change exists to fix, just slower to show up.

          - the slot now holds MORE THAN ONE torch (the player merged
            fresh torches onto the used one). Nothing in this project
            can say which of the N torches in a stack is the worn one,
            since slots only ever hold (name, count) with no per-item
            identity, so continuing to report the banked time would
            claim knowledge that genuinely no longer exists. Resolved
            in the player's favour — the stack reads as fresh —
            because that's the predictable direction ("merging torches
            together resets them"), and because marking several
            untouched torches as worn would be a far more visible
            wrong answer than the reverse.

        The ONE exemption: the torch is currently on the cursor,
        having just been picked up out of this very slot. The slot is
        legitimately empty for as long as the player is mid-drag —
        typically many frames, since picking up and putting down are
        two separate clicks — so without this the entry would be swept
        away in between and every re-equip would wrongly restart at
        full. Detected from the drag state itself (source slot, source
        area, and a single torch in hand), not from a flag, so it
        can't be left set by a code path that forgot to clear it.

        The limitation this does NOT solve, identical in kind to
        _tool_uses_remaining's own (see its comment in __init__):
        burn time is tied to the SLOT, not the torch. Move a
        partially-burned torch to a different slot by ordinary drag
        and it reports full again from its new home. Fixing that
        properly needs real per-item identity in every inventory slot
        everywhere, the large invasive rewrite this codebase has
        deliberately not taken on. What matters is the DIRECTION of
        the remaining error: a torch can now only ever look fresher
        than it is, never wrongly inherit another torch's used-up
        countdown, which is what actually confused players.
        """
        if tracked[0] != "torch":
            return True

        inv = self.inv_system
        if (inv.drag_src_area == "player" and inv.drag_src == slot_idx
                and inv.dragging == ("torch", 1)):
            return False

        slot = self._slots[slot_idx] if 0 <= slot_idx < len(self._slots) else None
        if slot is None or slot[0] != "torch" or slot[1] != 1:
            return True
        return False

    def _prune_torch_tracking(self):
        """
        Drop every banked torch entry that no longer describes a real
        carried torch (see _torch_entry_is_stale for exactly when
        that's true). Called once per frame from
        _tick_torch_durability — BEFORE its own early return, since
        entries need sweeping precisely when no torch is equipped.

        Iterates the tracking dict rather than the slot list because
        the commonest stale case is a slot that has become EMPTY, and
        a slot-driven pass skips empty slots by construction — it
        would never see the very entries most in need of removal.
        """
        for slot_idx, tracked in list(self._torch_seconds_remaining.items()):
            if self._torch_entry_is_stale(slot_idx, tracked):
                del self._torch_seconds_remaining[slot_idx]

    def _torch_tracked_seconds(self, slot_idx: int) -> float | None:
        """
        Banked remaining burn time for the torch in ABSOLUTE slot
        `slot_idx`, or None if that slot has no valid tracked torch.
        The single place _torch_seconds_remaining is ever read for
        display, so the durability bars and the tooltip can never
        disagree about a given torch. Drops the entry if it turns out
        stale, so a read can't keep reporting something the next
        prune would have removed anyway.
        """
        tracked = self._torch_seconds_remaining.get(slot_idx)
        if tracked is None:
            return None
        if self._torch_entry_is_stale(slot_idx, tracked):
            self._torch_seconds_remaining.pop(slot_idx, None)
            return None
        return tracked[1]

    def _is_torch_slot_locked(self, slot_idx: int) -> bool:
        """
        Wired as Inventory's is_slot_locked callback (see its own
        docstring in inventory.Inventory.__init__ for the full
        contract — checked only for the hotbar/main-grid "player"
        area; the 2x2 craft grid and game_panel's separate chest
        handler don't consult this, an accepted, narrower scope than
        the player's own inventory since torches don't realistically
        spend meaningful time in either).

        True exactly when slot_idx holds a torch this file has real
        tracked burn-down for — delegates straight to
        _torch_tracked_seconds so "locked" can never disagree with
        "has a number to show": the same slot that displays a
        durability bar is the one that refuses to merge, and a stale
        entry can't lock a slot it no longer actually describes.

        This is the actual fix for a used torch being able to merge
        into a stack of virgin ones: Inventory calls this at every
        "player" area merge decision (see _blocks_merge there) and
        refuses the combine entirely when it's True, on either side.
        """
        return self._torch_tracked_seconds(slot_idx) is not None

    def _relocate_in_tracking_dict(self, tracking: dict, old_idx: int, new_idx: int) -> None:
        """Shared body for _on_torch_relocated: move tracking[old_idx]
        to tracking[new_idx] if present, leaving `tracking` untouched
        otherwise. Both self._torch_seconds_remaining and self.
        _tool_uses_remaining are {slot_idx: (item_name, remaining)}
        dicts of the exact same shape, so one implementation correctly
        serves both — see _on_torch_relocated for why it calls this
        once per dict rather than this method trying to guess which
        dict a given move is "about"."""
        tracked = tracking.pop(old_idx, None)
        if tracked is not None:
            tracking[new_idx] = tracked

    def _swap_in_tracking_dict(self, tracking: dict, idx_a: int, idx_b: int) -> None:
        """Shared body for _on_torch_slots_swapped — see there, and
        _relocate_in_tracking_dict just above, for why one
        implementation correctly serves both tracking dicts."""
        a = tracking.pop(idx_a, None)
        b = tracking.pop(idx_b, None)
        if b is not None:
            tracking[idx_a] = b
        if a is not None:
            tracking[idx_b] = a

    def _on_torch_relocated(self, old_slot_idx: int, new_slot_idx: int):
        """
        Wired as Inventory's on_item_relocated callback — fired for
        every whole-stack "player" area plain move into an EMPTY slot
        (NOT a swap — see _on_torch_slots_swapped for that), for any
        item at all; a no-op on whichever tracking dict doesn't have
        old_slot_idx in it; see on_item_relocated's own docstring in
        inventory.Inventory.__init__ for exactly which moves fire it
        and why a merge, a split, or a swap deliberately don't (a swap
        needs both sides read before either is written, which this
        single-pair signature can't do safely — seeing this method's
        own git history is a good reminder why: an earlier version
        wired this same callback to both directions of a swap, and the
        second call's "what's here now" saw the first call's own
        output rather than the genuine pre-swap content, silently
        moving a tracked torch straight back to where it started).

        Despite the name (kept for the sake of every other method and
        comment that already refers to this one, rather than churning
        all of them for a rename), this now carries BOTH tracking
        dicts along, not just torch burn-down: self._torch_seconds_
        remaining AND self._tool_uses_remaining are both slot-keyed
        the same way, and a tool relocated by ordinary dragging had
        exactly the same bug torches did — its durability bar simply
        vanished the moment it landed in a different slot, because
        nothing had ever told _tool_uses_remaining to follow it. Only
        one of the two dicts will ever actually have an entry for a
        given slot (a slot holds one item at a time), so calling both
        unconditionally is correct, not just convenient — whichever
        dict doesn't apply is simply a no-op pop.

        Carries a tracked item's durability along when the player
        reorganizes their inventory by ordinary dragging, so it keeps
        showing its real remaining durability wherever it ends up —
        hotbar or main grid — rather than reading as fresh again the
        instant it's moved. Before this, durability was tied to the
        slot rather than the item with no way at all to follow a move;
        this closes that for the one move shape where "the same
        physical item" is actually unambiguous — a clean relocation,
        old slot emptied, new slot exclusively holding it. A torch
        merge remains genuinely ambiguous by construction (see
        is_slot_locked above, which stops a tracked torch from ever
        reaching one) and still isn't, and can't be, carried forward —
        tools never face this particular question since they never
        stack in the first place (see crafting.stack_limit_for), so
        there is no tool equivalent of is_slot_locked to write.
        """
        self._relocate_in_tracking_dict(self._torch_seconds_remaining, old_slot_idx, new_slot_idx)
        self._relocate_in_tracking_dict(self._tool_uses_remaining, old_slot_idx, new_slot_idx)

    def _on_torch_slots_swapped(self, idx_a: int, idx_b: int):
        """
        Wired as Inventory's on_slots_swapped callback — fired once
        for the "different item, swap places" branch, covering BOTH
        directions atomically in one call. See on_slots_swapped's own
        docstring in inventory.Inventory.__init__ for why this has to
        be one call reading both sides rather than two separate
        on_item_relocated calls (the short version: the second of two
        sequential calls would see the first call's own output at the
        shared index instead of the genuine pre-swap content).

        Same name-is-now-narrower-than-scope note as _on_torch_
        relocated just above: this carries BOTH self._torch_seconds_
        remaining and self._tool_uses_remaining across the swap, not
        just torch burn-down — a worn tool swapped with something else
        (e.g. dragging a sword onto a slot holding a used pickaxe) had
        the exact same "durability silently reads as fresh at the new
        slot" bug torches did, for the same reason: nothing had ever
        told _tool_uses_remaining to follow a swap either.

        Reads both sides via pop BEFORE writing either, which is what
        makes this safe regardless of order: idx_a and idx_b are
        always different slots for a real swap (the swap branch is
        only reached when the destination holds a genuinely different
        item, which can't be true of a slot that's just been emptied
        by picking something up from it — see the swap branch's own
        comment), so the two pops can't interfere with each other.
        Exactly one side can be a tracked torch (a swap only happens
        between two DIFFERENT item names, and "torch" is the only name
        _torch_seconds_remaining tracks) and, separately, at most one
        side can be a tracked tool (same reasoning, for _tool_uses_
        remaining) — but a torch swap and a tool swap can't both be
        happening in the same call, since that would need BOTH sides
        to be tracked-worthy names at once, which a two-name swap
        can't produce. Either way this reads all of it rather than
        assuming which dict or which side applies, since that's what
        actually makes it correct rather than merely usually-correct.
        """
        self._swap_in_tracking_dict(self._torch_seconds_remaining, idx_a, idx_b)
        self._swap_in_tracking_dict(self._tool_uses_remaining, idx_a, idx_b)

    def _player_slot_merge_blocked(self, area: str, local_idx: int) -> bool:
        """
        The same question as inventory.Inventory._blocks_merge, for
        the handful of OTHER click handlers in this file — furnace,
        crafting table/anvil, chest, and the drag-paint helper they
        all share — that manipulate self._slots directly via
        crafting.merge_stack rather than going through
        Inventory.handle_click at all (see each handler's own
        docstring for why they stay separate; inventory.py's own
        module docstring covers the general split).

        True if a same-name merge into (area, local_idx) should be
        refused because that destination is a locked player slot, or
        because the item currently on the cursor (self._dragging) came
        from one. "player" here always means local_idx is an ABSOLUTE
        self._slots index — true of every one of these handlers'
        own "player" area, since none of them re-index it (chest,
        furnace, and station slots all use their own separate, non-
        overlapping local index spaces instead, so a locked PLAYER
        slot can never collide with one of those by index).

        Deliberately NOT consulted for a merge into a chest slot, a
        furnace input/fuel slot, or a crafting-grid cell — none of
        those are durability-tracked in the first place (only
        self._slots, hotbar and main grid, ever is), so a torch
        landing there was already going to read as fresh from then on
        regardless; there's nothing there for a merge to corrupt that
        moving it there hadn't already made ambiguous. See this
        project's durability system's own documented limitation for
        the general shape of that trade-off.
        """
        if (self.crafting_table_open or self.anvil_open) and self._drag_uses is not None:
            return True   # a worn item on the cursor can't be absorbed into a stack
        if area == "player" and self._is_torch_slot_locked(local_idx):
            return True
        if self._drag_src_area == "player" and self._drag_src is not None:
            return self._is_torch_slot_locked(self._drag_src)
        return False

    def _hotbar_durability_lookup(self) -> dict:
        """{slot_index: (remaining, max_uses)} for every hotbar slot
        CURRENTLY holding a tracked, partially-worn durability item —
        built fresh each frame from self._tool_uses_remaining and
        self._torch_seconds_remaining (already the authoritative
        sources) rather than kept as separate live state, since it's
        cheap (9 slots) and this guarantees the drawn bars can never
        drift out of sync with the real tracked values. A slot whose
        current item has never been used at all (no entry in either
        dict) is correctly absent here too — see _draw_item's own
        "unused items don't show a bar" rule, which this dict's
        absence-means-no-bar shape feeds directly.

        Torches are handled alongside tools (and, via _durability_max_
        for, armor) here rather than only in the off-hand slot: a
        partially-burned torch — or a dented iron helmet taken off and
        put back in the grid — put back into the inventory keeps
        showing its bar wherever it sits, exactly like a partially-worn
        pickaxe does. Units differ (seconds vs uses) but _draw_item's
        bar only ever cares about the RATIO between remaining and max,
        so all of them feed the identical parameter — see ui.
        draw_hotbar's own offhand_durability note, which already relies
        on that same units-agnostic property."""
        lookup = {}
        for slot_idx, slot in enumerate(self._slots[:9]):
            if slot is None:
                continue
            name, _count = slot
            if name == "torch":
                secs = self._torch_tracked_seconds(slot_idx)
                if secs is not None:
                    lookup[slot_idx] = (secs, HELD_TORCH_DURATION_SECONDS)
                continue
            max_uses = self._durability_max_for(name)
            if max_uses is None:
                continue
            tracked = self._tool_uses_remaining.get(slot_idx)
            if tracked is not None and tracked[0] == name:
                lookup[slot_idx] = (tracked[1], max_uses)
        return lookup

    def _inv_grid_durability_lookup(self) -> dict:
        """Same as _hotbar_durability_lookup — torches included, see
        there — but for the main inventory grid (slots 9 onward in
        self._slots). Indices in the returned dict are relative to the
        GRID (0-based from the grid's own start), matching how
        draw_inventory's own inv_grid parameter is already a
        separately-indexed list starting fresh at 0, not a
        continuation of hotbar's 0-8; both tracking dicts are keyed by
        ABSOLUTE slot index though, hence the 9 + grid_idx conversion
        before every lookup below."""
        lookup = {}
        for grid_idx, slot in enumerate(self._slots[9:]):
            if slot is None:
                continue
            name, _count = slot
            actual_slot_idx = 9 + grid_idx
            if name == "torch":
                secs = self._torch_tracked_seconds(actual_slot_idx)
                if secs is not None:
                    lookup[grid_idx] = (secs, HELD_TORCH_DURATION_SECONDS)
                continue
            max_uses = self._durability_max_for(name)
            if max_uses is None:
                continue
            tracked = self._tool_uses_remaining.get(actual_slot_idx)
            if tracked is not None and tracked[0] == name:
                lookup[grid_idx] = (tracked[1], max_uses)
        return lookup

    def _offhand_durability_display(self):
        """(remaining, max) for the off-hand item's durability bar: a
        torch's burn seconds, or a spell tome's remaining casts. None if
        nothing tracked is equipped off-hand (see _draw_item's
        "unused/absent = no bar" rule)."""
        off = self.equipped.get("offhand")
        if off == "torch":
            if self._torch_offhand_seconds_remaining is None:
                return None
            return (self._torch_offhand_seconds_remaining, HELD_TORCH_DURATION_SECONDS)
        if off in magic.SPELLS:
            tracked = self._armor_equipped_uses_remaining.get("offhand")
            if tracked is not None and tracked[0] == off:
                return (tracked[1], magic.SPELLS[off][4])
        return None

    def _consume_offhand_tome_durability(self, item_name: str):
        """One cast from the spell tome equipped in the off-hand wears
        that tome (tracked in _armor_equipped_uses_remaining["offhand"],
        the same equip-slot durability map armor uses). At 0 casts it
        breaks and the off-hand slot empties."""
        if self.equipped.get("offhand") != item_name:
            return
        max_uses = magic.SPELLS[item_name][4]
        tracked = self._armor_equipped_uses_remaining.get("offhand")
        remaining = tracked[1] if tracked is not None and tracked[0] == item_name else max_uses
        remaining -= 1
        if remaining <= 0:
            self._armor_equipped_uses_remaining.pop("offhand", None)
            self.equipped["offhand"] = None
            self.sound.play_item_break()
        else:
            self._armor_equipped_uses_remaining["offhand"] = (item_name, remaining)

    def _equipped_armor_durability(self, slot_name: str):
        """(remaining, max_uses) for the durability bar/tooltip of
        whatever's currently equipped in armor slot `slot_name`
        ("helmet"/"chestplate"/"leggings"/"boots"), or None if that
        slot is empty, holds something ARMOR_DURABILITY has no entry
        for, or simply hasn't taken a hit yet (see _draw_item's own
        "unused/absent = no bar" rule — matches _offhand_durability_
        display's identical shape for the torch case, just reading
        _armor_equipped_uses_remaining instead of the torch's single
        scalar, since more than one armor slot can be tracked at
        once)."""
        item_name = self.equipped.get(slot_name)
        if item_name is None:
            return None
        max_uses = crafting.ARMOR_DURABILITY.get(item_name)
        if max_uses is None:
            return None
        tracked = self._armor_equipped_uses_remaining.get(slot_name)
        if tracked is None or tracked[0] != item_name:
            return None
        return (tracked[1], max_uses)

    def _equip_durability_lookup(self) -> dict:
        """{slot_name: (remaining, max)} across all FIVE equip slots —
        the four armor ones via _equipped_armor_durability plus
        "offhand" via _offhand_durability_display, combined into the
        one dict ui.draw's equip_durability parameter expects. Built
        fresh each frame, same reasoning as _hotbar_durability_lookup's
        own docstring: cheap at this size (five slots), and guarantees
        the drawn bars can never drift out of sync with the real
        tracked values. A slot absent from the result (empty, or
        holding something with no tracked wear yet) correctly shows no
        bar at all — same convention as every other durability lookup
        in this file."""
        lookup = {}
        for slot_name in crafting.ARMOR_SLOTS:
            durability = self._equipped_armor_durability(slot_name)
            if durability is not None:
                lookup[slot_name] = durability
        offhand = self._offhand_durability_display()
        if offhand is not None:
            lookup["offhand"] = offhand
        return lookup

    def _add_tracked_torch(self, seconds_remaining: float) -> int:
        """
        Wired as ItemDropSystem.collect_near's add_tracked_torch_fn —
        called instead of the plain _add_item exactly once, the moment
        the player picks up a ground drop whose torch_seconds_remaining
        is set (see ItemDrop's own docstring in item_drops.py for
        when that is: a torch that broke with real tracked burn-down
        still on it, whether from the off-hand or, more commonly,
        from being placed and later mined back up — see
        _placed_torch_seconds_remaining's own comment in __init__).

        Same shape as _on_offhand_torch_removed's own pickup handling,
        for the same reason: an ordinary _add_item(name, count) call
        would happily merge this into any existing "torch" stack in
        the inventory, silently discarding exactly the burn-down value
        this whole mechanism exists to preserve. Routes through
        add_item_to_empty_slot_only instead, so it always lands
        isolated, then records its value at whichever slot it actually
        landed in — the same slot-keyed tracking every other torch
        durability display already reads from, so it shows a proper
        bar and a correct tooltip immediately, with no special-casing
        needed anywhere else.

        Returns 0 if it fit (an empty slot was available) or 1 if not
        — collect_near's own contract, matching add_item_fn's "how
        many did not fit" meaning — leaving the drop on the ground
        with its tracked value intact rather than destroying it when
        the inventory is completely full.
        """
        leftover, placed_slot = self.inv_system.add_item_to_empty_slot_only("torch", 1)
        if placed_slot is not None:
            self._torch_seconds_remaining[placed_slot] = ("torch", seconds_remaining)
        return leftover

    def _on_offhand_torch_removed(self, item_name: str, incoming_source_slot: int | None = None):
        """
        Wired as Inventory's on_offhand_removed callback (see
        inventory.Inventory.__init__'s own docstring for the full
        reasoning) — called the instant something is picked up out of
        the off-hand equip slot. Only acts when `item_name` is
        genuinely "torch"; anything else (armor, a future second
        off-hand item type) is ordinary and handled entirely by
        Inventory itself.

        Two things happen here for a torch, in this order:

        1. The live countdown is ENDED. self._torch_offhand_seconds_
           remaining always goes back to None — nothing is equipped
           off-hand any more, so there is nothing left to tick. This
           unconditional clear is the actual fix for the reported
           "every torch shows the last torch's durability" bug: the
           old code deliberately left the value in place hoping to
           resume it later, which meant the next torch equipped —
           fresh or not — silently inherited it.

        2. If that torch was GENUINELY USED (a tracked countdown
           strictly below the full duration), its remaining time is
           banked into self._torch_seconds_remaining, keyed to the
           slot it physically lands in, so it can be resumed when
           that specific torch is equipped again — see
           _on_offhand_torch_equipped for the other half. Landing it
           in a known, identifiable slot is why this also overrides
           whatever Inventory.handle_click just put on the cursor
           (self.inv_system.dragging, which by construction at this
           exact moment is always ("torch", 1) — see the pickup
           branch that calls this): the used torch goes straight into
           an EMPTY slot via add_item_to_empty_slot_only and the drag
           is cleared, so the player never gets a chance to manually
           merge it into a stack of fresh torches, which would make
           the two indistinguishable. If no empty slot exists at all,
           the leftover is tossed to the ground in front of the
           player (the same real-world fallback _toss_item_in_front
           already provides everywhere else in this file for "nowhere
           to put this") rather than silently vanishing — and with
           it goes its burn state, exactly as it should: a dropped
           item is gone.

        A torch that was equipped but never actually ticked (or one
        already at full duration) skips step 2 entirely — it IS
        genuinely fresh, so it merges into any existing torch stack
        like any ordinary item, and tracking nothing for it is
        correct rather than a missed case.
        """
        if item_name in magic.SPELLS:
            self._on_offhand_tome_removed(item_name, incoming_source_slot)
            return
        if item_name != "torch":
            return

        secs = self._torch_offhand_seconds_remaining
        # Step 1 — always, before any early return below. Nothing is
        # equipped off-hand now, so nothing should be counting down.
        self._torch_offhand_seconds_remaining = None

        if secs is None or secs >= HELD_TORCH_DURATION_SECONDS:
            return  # never actually used — ordinary merge is fine

        if self.inv_system.dragging != ("torch", 1):
            # Defensive — should be structurally impossible given this
            # is only ever called right after the pickup branch sets
            # exactly this value, but if that ever changes upstream,
            # silently doing nothing here is far safer than blindly
            # discarding whatever's actually being dragged.
            return

        leftover, placed_slot = self.inv_system.add_item_to_empty_slot_only("torch", 1)
        self.inv_system.dragging = None
        self.inv_system.drag_src = None
        self.inv_system.drag_src_area = None

        if placed_slot is not None:
            # Step 2 — bank the burn time against the exact slot the
            # torch just landed in, the same slot-keyed way
            # _tool_uses_remaining already tracks worn tools.
            self._torch_seconds_remaining[placed_slot] = ("torch", secs)

        if leftover > 0:
            # No empty slot anywhere — this used torch is being tossed
            # to the ground rather than kept, so its tracked burn-down
            # (secs, captured back at Step 1) goes with it instead of
            # being silently discarded — same principle as every other
            # exit point in _placed_torch_seconds_remaining's picture.
            self._toss_item_in_front("torch", leftover, torch_seconds_remaining=secs)

    def _on_offhand_tome_removed(self, item_name: str, incoming_source_slot: int | None = None):
        """A used spell tome just left the off-hand slot: bank its
        remaining casts into the slot it lands in (mirrors
        _on_armor_removed), so re-equipping resumes its wear instead of
        resetting to full."""
        tracked = self._armor_equipped_uses_remaining.pop("offhand", None)
        if tracked is None or tracked[0] != item_name:
            return
        inv = self.inv_system
        if inv.dragging != (item_name, 1):
            self._armor_equipped_uses_remaining["offhand"] = tracked
            return
        # Swap: lift the incoming off-hand item's own banked wear out
        # before placing this one, so it is not overwritten if it lands
        # in the same slot (same handling as _on_armor_removed).
        incoming_wear = None
        incoming_name = inv.equipped.get("offhand")
        if incoming_source_slot is not None and incoming_name is not None:
            entry = self._tool_uses_remaining.get(incoming_source_slot)
            if entry is not None and entry[0] == incoming_name:
                incoming_wear = self._tool_uses_remaining.pop(incoming_source_slot)
        leftover, placed_slot = inv.add_item_to_empty_slot_only(item_name, 1)
        inv.dragging = None
        inv.drag_src = None
        inv.drag_src_area = None
        if placed_slot is not None and leftover == 0:
            self._tool_uses_remaining[placed_slot] = tracked
        if leftover > 0:
            self._toss_item_in_front(item_name, leftover, uses_remaining=tracked[1])
        if incoming_wear is not None:
            self._armor_equipped_uses_remaining["offhand"] = incoming_wear

    def _on_offhand_tome_equipped(self, item_name: str, source_slot: int | None):
        """Resume a spell tome's banked wear (if any) when it enters the
        off-hand slot, and drop stale wear left by a different tome."""
        entry = self._armor_equipped_uses_remaining.get("offhand")
        if entry is not None and entry[0] != item_name:
            self._armor_equipped_uses_remaining.pop("offhand", None)
        if source_slot is not None:
            tracked = self._tool_uses_remaining.get(source_slot)
            if tracked is not None and tracked[0] == item_name:
                self._armor_equipped_uses_remaining["offhand"] = self._tool_uses_remaining.pop(source_slot)

    def _on_offhand_torch_equipped(self, item_name: str, source_slot: int | None):
        """
        Wired as Inventory's on_offhand_equipped callback — called the
        instant something is newly placed INTO the off-hand equip
        slot, with `source_slot` being the hotbar/grid slot it was
        dragged out of (or None if it came from somewhere with no slot
        identity, e.g. a crafting output).

        This is what decides whether the newly equipped torch RESUMES
        a partial countdown or starts a fresh full one — the single
        decision the old implementation never made at all, which is
        why every torch used to inherit the previous one's remaining
        time.

        The rule: resume only if THIS EXACT SLOT has banked burn time
        for a torch (put there by _on_offhand_torch_removed when that
        torch was last taken off). That entry is popped as it's read —
        a torch's remaining time lives in exactly one place at a time,
        either banked against a slot or live in
        _torch_offhand_seconds_remaining, never both, so there's no
        way for the two to drift apart or for a stale banked value to
        be reused later by a different item that happens to land in
        the same slot. Anything else — no banked entry, an entry for a
        different item name, or no source slot at all — is a genuinely
        fresh torch and correctly starts at the full duration.

        Note this deliberately resumes based on the slot the torch
        came FROM, not the off-hand slot itself: there is only ever
        one off-hand slot, so keying on it would be exactly the
        global-counter mistake this replaces.
        """
        if item_name in magic.SPELLS:
            self._on_offhand_tome_equipped(item_name, source_slot)
            return
        if item_name != "torch":
            return

        resumed = None
        if source_slot is not None:
            tracked = self._torch_seconds_remaining.pop(source_slot, None)
            if tracked is not None and tracked[0] == "torch":
                resumed = tracked[1]

        self._torch_offhand_seconds_remaining = (
            resumed if resumed is not None else HELD_TORCH_DURATION_SECONDS
        )

    def _on_armor_removed(self, slot_name: str, item_name: str,
                          incoming_source_slot: int | None = None):
        """
        Wired as Inventory's on_armor_removed callback — called the
        instant a piece is picked up OUT of an armor slot (or swapped
        out by dragging another piece straight onto it). Banks whatever
        durability that specific piece had left into _tool_uses_remaining,
        keyed to wherever add_item_to_empty_slot_only lands it (mirroring
        _on_offhand_torch_removed's own isolate-and-bank shape) — NOT
        left in _armor_equipped_uses_remaining, since that dict means
        "currently worn", which this piece, the instant it leaves the
        slot, no longer is.

        Unlike a removed torch, this never needs to force the item into
        an EMPTY slot specifically to dodge a merge: armor's own
        stack_limit_for entry is always 1 (see crafting.ARMOR_POINTS'
        membership check), so two armor pieces can never combine into
        one slot regardless of where this one lands — an ordinary
        add_item_to_empty_slot_only call is only used here because it's
        already the established way to place a single, freshly-detached
        item and learn which slot it landed in, not because merging is
        a risk that needs dodging the way it genuinely was for torches.

        By the time this runs Inventory has ALREADY put the piece on the
        cursor. So, exactly like _on_offhand_torch_removed, a piece that
        has wear to bank is taken OFF the cursor and placed straight into
        an empty slot: leaving it on the cursor as well as placing a copy
        in a slot duplicated every damaged piece taken off the body.

        incoming_source_slot is only given for a swap (another piece
        dragged onto this one): the slot that incoming piece came from.
        Its own wear is still banked there, and that emptied slot is the
        most likely place for THIS piece to land, so the incoming wear is
        lifted out first and handed straight to _armor_equipped_uses_
        remaining, where _on_armor_equipped would have put it anyway.

        If there is no empty slot to put the piece in, the whole unequip
        (or swap) is undone rather than dropping the armor on the ground:
        nothing is lost, nothing is duplicated, the player is told why.

        A piece with no tracked wear yet (never took a hit) has nothing
        to bank — it simply stays on the cursor as an ordinary, untracked
        item, exactly as it always did before this feature existed.
        """
        if slot_name not in crafting.ARMOR_SLOTS:
            return
        tracked = self._armor_equipped_uses_remaining.pop(slot_name, None)
        if tracked is None or tracked[0] != item_name:
            return   # fresh piece, nothing worn to carry over: it stays on the cursor

        inv = self.inv_system
        if inv.dragging != (item_name, 1):
            # Inventory just put exactly this piece on the cursor, so this
            # should be impossible. If the cursor holds anything else,
            # moving the piece would duplicate it -- do nothing instead
            # (the same defensive stance as _on_offhand_torch_removed).
            return

        # Swap: set the incoming piece's own banked wear aside first (only
        # if the entry really is that piece's; leave anything else alone).
        incoming_wear = None
        if incoming_source_slot is not None:
            entry = self._tool_uses_remaining.get(incoming_source_slot)
            if entry is not None and entry[0] == inv.equipped.get(slot_name):
                incoming_wear = self._tool_uses_remaining.pop(incoming_source_slot)

        leftover, placed_slot = inv.add_item_to_empty_slot_only(item_name, 1)
        if leftover > 0 or placed_slot is None:
            # No room: undo, so everything is exactly as it was.
            replacement = inv.equipped.get(slot_name)   # None = plain unequip; else the piece being swapped in
            inv.equipped[slot_name] = item_name
            self._armor_equipped_uses_remaining[slot_name] = tracked
            if replacement is None:
                inv.dragging = None
                inv.drag_src = None
                inv.drag_src_area = None
            else:
                inv.dragging = (replacement, 1)
                inv.drag_src = incoming_source_slot
                inv.drag_src_area = "player" if incoming_source_slot is not None else None
                if incoming_wear is not None:
                    self._tool_uses_remaining[incoming_source_slot] = incoming_wear
            self._save_toast_text = "No room in your inventory"
            self._save_toast_timer = 2.0
            return

        # The piece now lives in placed_slot, NOT on the cursor.
        inv.dragging = None
        inv.drag_src = None
        inv.drag_src_area = None
        self._tool_uses_remaining[placed_slot] = tracked
        if incoming_wear is not None:
            self._armor_equipped_uses_remaining[slot_name] = incoming_wear

    def _on_armor_equipped(self, slot_name: str, item_name: str, source_slot: int | None):
        """
        Wired as Inventory's on_armor_equipped callback — called the
        instant a piece is newly placed INTO an armor slot. Mirrors
        _on_offhand_torch_equipped: resumes this piece's own tracked
        wear if source_slot (wherever it was just dragged from) has an
        entry for it in _tool_uses_remaining, popping that entry since
        the piece's live state now belongs in _armor_equipped_uses_
        remaining instead — the same "lives in exactly one place at a
        time" invariant the torch version documents.

        Deliberately does NOT write an entry here at all for a piece
        with no prior tracked wear (a fresh one, or one whose source
        slot had nothing recorded): absence already means "full
        durability" everywhere this dict is read, so writing
        (item_name, max_uses) explicitly would just be a redundant,
        easier-to-drift-out-of-sync way of saying the same thing.
        _consume_armor_durability lazily creates the real entry itself
        the first time this piece actually takes a hit.
        """
        if slot_name not in crafting.ARMOR_SLOTS:
            return
        if self.inv_system.equipped.get(slot_name) != item_name:
            return   # the swap was refused and undone (see _on_armor_removed): nothing new is worn here

        tracked = None
        if source_slot is not None:
            # Take the entry only if it really is THIS piece's. Popping it
            # regardless could destroy the wear _on_armor_removed has just
            # banked there for the piece that was swapped out, which is
            # free to land in this very slot.
            entry = self._tool_uses_remaining.get(source_slot)
            if entry is not None and entry[0] == item_name:
                tracked = self._tool_uses_remaining.pop(source_slot)

        if tracked is not None:
            self._armor_equipped_uses_remaining[slot_name] = tracked

    def _consume_armor_durability(self, raw_damage: int):
        """
        Wears down every currently equipped armor piece after a hit
        that crafting.apply_armor_reduction was just asked to reduce —
        call this alongside that function, passing it the exact same
        raw_damage (the incoming damage BEFORE armor reduces it, not
        what actually got through), for every hit, not just ones armor
        happens to be equipped for (a bare call here with nothing
        equipped is simply a no-op, same cost either way).

        The wear rule is real Minecraft's own, unchanged: every
        equipped piece loses 1 durability point per 4 points of that
        raw incoming damage, rounded down, with a floor of 1 — see
        https://minecraft.wiki/w/Durability#Armor. ALL equipped pieces
        wear down together from the same hit (a helmet doesn't wear out
        slower than boots just because a monster's attack "hit" the
        player's torso, say — Minecraft doesn't model hit location at
        this level, and neither does this), each tracked and able to
        break independently in _armor_equipped_uses_remaining.

        A piece that reaches 0 breaks: unequipped and its tracked entry
        dropped, exactly like a tool reaching 0 uses already does
        elsewhere in this file, with the same break sound.
        """
        wear = max(1, raw_damage // 4)
        for slot_name in crafting.ARMOR_SLOTS:
            item_name = self.equipped.get(slot_name)
            if item_name is None:
                continue
            max_uses = crafting.ARMOR_DURABILITY.get(item_name)
            if max_uses is None:
                continue
            tracked = self._armor_equipped_uses_remaining.get(slot_name)
            remaining = tracked[1] if tracked is not None and tracked[0] == item_name else max_uses
            remaining -= wear
            if remaining <= 0:
                self._armor_equipped_uses_remaining.pop(slot_name, None)
                self.equipped[slot_name] = None
                self.sound.play_item_break()
            else:
                self._armor_equipped_uses_remaining[slot_name] = (item_name, remaining)

    def _held_item_name(self) -> str | None:
        """Return the item name in the currently selected hotbar slot,
        or None. Thin forwarding wrapper — see _add_item's docstring."""
        return self.inv_system.held_item_name()

    def _use_held_item(self):
        """
        Use the item currently in the selected hotbar slot (RMB action).
        Handles: potion (heal), sandbox blocks / crafting stations / torch
        / floor tiles (place on the tile under the cursor), and shovels
        (till grass/dirt into a road — a tool action that doesn't
        consume anything, unlike everything else in this function).
        """
        if self._nf_try_skull_interact():       # Cursed Skulls <-> skull-gate frames (works empty-handed too)
            return
        if self._selected_slot >= len(self._slots):
            return
        slot = self._slots[self._selected_slot]
        if slot is None:
            return
        name, count = slot

        if name == "potion":
            self._drink_health_potion(self._selected_slot)
        elif name in crafting.POTION_EFFECTS:
            self._drink_potion(name)
        elif name == "empty_bottle":
            self._fill_bottle()
        elif name == "bucket":
            tile = self._reachable_tile_under_mouse()
            if tile is not None and lava.is_source(self.world, tile[0], tile[1]):
                self._scoop_lava()
            else:
                self._scoop_water()
        elif name == "water_bucket":
            self._pour_water()
        elif name == "lava_bucket":
            self._pour_lava()
        elif name == "milk_bucket":
            self._drink_milk()
        elif name in ("raw_mutton", "cooked_mutton", "raw_beef", "cooked_beef",
                      "raw_chicken", "cooked_chicken", "apple", "bread"):
            self._eat_food(name)
        elif name in crafting.SOUP_ITEMS:
            self._eat_soup(name)
        elif name == "bone_meal":
            self._use_bone_meal()
        elif name == "egg":
            self._throw_egg()
        elif name == "minecart":
            self._place_minecart()
        elif name and name.endswith("_hoe"):
            self._till_with_hoe()
        elif name and name.endswith("_shovel"):
            self._till_with_shovel()
        elif books.is_book(name):
            self.book_ui.open_read(name)      # RMB with a written book in hand: read it, no lectern needed
        elif maps.is_map(name):
            self.map_ui.open_map(name)        # RMB with an explorer map in hand: unroll it
        elif name in self.PLACEABLE_ITEMS:
            self._place_block(name)

    def _cast_magic(self) -> bool:
        """Cast with the Space action: the spell tome in the main hand first,
        otherwise a spell tome equipped in the off-hand slot."""
        held = self._held_item_name()
        if held in magic.SPELLS:
            return self.magic.cast(self, held)
        item = self.equipped.get("offhand")
        if item in magic.SPELLS:
            return self.magic.cast(self, item, offhand=True)
        return False

    # ── Explorer maps + buried treasure (gameplay/maps.py, ui/map_ui.py) ──────────────

    def issue_explorer_map(self, template: str) -> str | None:
        """A librarian sold a map: pick a real target around the player and return the unique item
        name ("explorer_map_<id>"), or None when nothing worth mapping was found (nothing is paid)."""
        _fx, _fy, wx, wy = self._player_world_tile()
        return maps.issue(self.world_state, template, int(wx), int(wy))

    def _maybe_reveal_treasure(self, tx: int, ty: int) -> None:
        """The dirt at LOCAL tile (tx, ty) was just dug into a hole.  If a Treasure Map buried a chest
        here, it is down in the hole now: a chest appears (its loot table is "treasure")."""
        if self.current_depth != DEPTH_OVERWORLD:
            return
        ccx, ccy, lx, ly = self._composite_to_chunk_local(tx, ty)
        if maps.unbury(ccx, ccy, lx, ly) is None:
            return
        self.world.objects[(tx, ty)] = maps.BURIED_LOOT
        ts = self.tile_size
        cx, cy = tx * ts + ts // 2, ty * ts + ts // 2
        self.particles.spawn_burst(cx, cy, "floor_dirt", count=14)
        self.sound.play_treasure()
        self.villages._push_toast("You dug up buried treasure!", (255, 226, 140), key="treasure")

    def _interact_lectern(self, tile) -> bool:
        """RMB on a lectern. With a plain Book or ANY written book (signed or not) in hand this
        opens the writing screen, so a book can be added to whenever you like. Returns False when
        the held item has nothing to do with books, so the click falls through to the normal
        held-item handling exactly as before."""
        name = self._held_item_name()
        if name == "book" or books.is_book(name):
            self.book_ui.open_edit(name)
            return True
        return False

    # ── Composter + bone meal (Minecraft rules; see world/composting.py) ──────────────

    def _interact_composter(self, tile) -> bool:
        """RMB aimed at a composter. A READY one gives its bone meal (with any item in hand, or
        none); otherwise a compostable item in hand goes in: it is always used up, but only
        SOMETIMES raises the level. Returns True if it did something. False lets the normal RMB
        handling go on, so eating an apple or drinking a potion while aiming at one still works."""
        level = composting.composter_level(self.world.objects.get(tile))
        if level is None:
            return False
        ts = self.tile_size
        cx, cy = tile[0] * ts + ts // 2, tile[1] * ts + ts // 2
        if level >= composting.COMPOSTER_MAX:                       # ready: out comes bone meal
            self.world.objects[tile] = composting.composter_symbol(0)
            self._spawn_item_drop("bone_meal", 1, cx, cy)
            self.particles.spawn_burst(cx, cy, "fertilize", count=8)
            self.sound.play_place()
            self.player.start_placing()
            return True
        name = self._held_item_name()
        if name is None:
            return False
        new_level, used = composting.try_compost(level, name, random.random())
        if not used:                                                # not compostable
            return False
        self._remove_item_from_slot(self._selected_slot, 1)
        if new_level != level:
            self.world.objects[tile] = composting.composter_symbol(new_level)
        self.particles.spawn_burst(cx, cy, "compost", count=6 if new_level != level else 3)
        self.sound.play_place()
        self.player.start_placing()
        return True

    def _use_bone_meal(self):
        """RMB with bone meal on a crop or sapling, like Minecraft: young wheat jumps 1-2 growth
        stages; a sapling has a 45% chance to become a tree at once. It is used up whenever it
        is applied to a plant that can still grow (never wasted on ripe wheat or bare ground)."""
        pos = self._reachable_tile_under_mouse()
        if pos is None:
            return
        sym = self.world.objects.get(pos)
        ts = self.tile_size
        cx, cy = pos[0] * ts + ts // 2, pos[1] * ts + ts // 2
        if sym in WHEAT_STAGES[:-1]:
            n = len(WHEAT_STAGES)
            stage = composting.bonemeal_wheat_stage(
                WHEAT_STAGES.index(sym), random.randint(*composting.BONEMEAL_WHEAT_STEPS), n)
            self.world.objects[pos] = WHEAT_STAGES[stage]
            if stage == n - 1:
                self._sapling_growth.pop(pos, None)                 # ripe: nothing left to count
            else:                                                   # the timer resumes at the new stage
                self._sapling_growth[pos] = stage * WHEAT_GROW_SECONDS / n + 0.01   # +0.01: rounding can never drop it a stage
        elif sym == "Y":                                            # a sapling
            if random.random() < composting.BONEMEAL_SAPLING_CHANCE:
                self.world.objects[pos] = "T"
                self._sapling_growth.pop(pos, None)
                self._object_hp.pop(self._wkey(pos), None)
                self.world.rebuild_blocked()                        # a tree is solid
        else:
            return                                                  # nothing to fertilise: keep it
        self._remove_item_from_slot(self._selected_slot, 1)
        self.particles.spawn_burst(cx, cy, "fertilize", count=10)
        self.sound.play_place()
        self.player.start_placing()

    # ── Potions / effects ────────────────────────────────────────────────


    POTION_DRINK_COOLDOWN = 1.6   # seconds -- Minecraft's 32-tick drinking time

    def _start_drink(self):
        """A potion was just drunk (or food eaten): gulp sound + lock out further
        drinking AND eating for POTION_DRINK_COOLDOWN seconds."""
        self._drink_cooldown = self.POTION_DRINK_COOLDOWN
        self.sound.play_drink()

    def _drink_health_potion(self, slot_idx: int) -> bool:
        """Drink the plain healing potion in `slot_idx`. Does nothing (and
        consumes nothing) while the drink cooldown is running or if HP is
        already full. Returns True if it was actually drunk. Used by RMB and
        both quick-use (F) paths so they all share one cooldown."""
        if self._drink_cooldown > 0.0:
            return False
        if self.player.hp >= self.player.max_hp:
            return False
        self.player.hp = min(self.player.max_hp, self.player.hp + 2)
        self._remove_item_from_slot(slot_idx, 1)
        self._add_item("empty_bottle", 1)   # the glass bottle is kept
        self._start_drink()
        return True

    def _drink_potion(self, name: str):
        """RMB with an effect potion: start (or refresh) its timed effect,
        consume it, and give the empty bottle back, like Minecraft. Blocked
        while the drink cooldown is running."""
        if self._drink_cooldown > 0.0:
            return
        effect, duration = crafting.POTION_EFFECTS[name]
        self._effects[effect] = max(self._effects.get(effect, 0.0), duration)
        self._remove_item_from_slot(self._selected_slot, 1)
        self._add_item("empty_bottle", 1)
        self._start_drink()

    def _draw_drink_cooldown(self, sw: int, sh: int):
        """Minecraft-style item cooldown: a dark sweep over every potion in
        the hotbar that shrinks from top to bottom as the cooldown runs out."""
        if self._drink_cooldown <= 0.0 or self.game_over:
            return
        frac = min(1.0, self._drink_cooldown / self.POTION_DRINK_COOLDOWN)
        rects = self.ui.hotbar_rects(sw, sh)
        for i, rect in enumerate(rects):
            if i >= len(self._slots):
                break
            slot = self._slots[i]
            if not slot:
                continue
            nm = slot[0]
            if (nm != "potion" and nm not in crafting.POTION_EFFECTS
                    and nm not in ("raw_mutton", "cooked_mutton", "raw_beef", "cooked_beef",
                                   "raw_chicken", "cooked_chicken",
                                   "apple", "bread", "milk_bucket")
                    and nm not in crafting.SOUP_ITEMS):
                continue
            h = max(1, int(rect.height * frac))
            ov = pygame.Surface((rect.width, h), pygame.SRCALPHA)
            ov.fill((255, 255, 255, 110))
            self.screen.blit(ov, (rect.x, rect.bottom - h))

    def _fill_bottle(self):
        """RMB with an empty bottle aimed at an adjacent water tile fills it."""
        tile = self._reachable_tile_under_mouse()
        if tile is None:
            return
        tx, ty = tile
        if not water.is_water(self.world, tx, ty):
            return
        self._remove_item_from_slot(self._selected_slot, 1)
        self._add_item("water_bottle", 1)
        self.sound.play_place()
        self.player.start_placing()

    # ── Buckets (see water.py) ────────────────────────────────────────────

    # Natural map tiles a torch / lever / sign / bell can be mounted on (placed wall blocks
    # Wr/Ws/Ww/Wm/Wo are checked separately): rock "#", stone "S" and obsidian "Q" -- the tile
    # water leaves where it meets lava, which is drawn as an obsidian wall. It used to be missing
    # here, so natural obsidian walls refused everything the other walls accept.
    _WALL_MOUNT_TILES = ("#", "S", "Q")
    BUCKET_ITEMS = frozenset(("bucket", "water_bucket", "lava_bucket"))

    def _water_convert(self, x: int, y: int):
        """A hole turned into a water source (infinite-water rule): persist it."""
        self.world.set_tile(x, y, "~")
        self._record_tile_edit(x, y, "~")

    def _bucket_can_act(self, tx: int, ty: int, item_name: str) -> bool:
        """Would RMB with this bucket do something on tile (tx, ty)? Reach is
        checked by the caller (_can_place_at / _reachable_tile_under_mouse)."""
        if item_name == "bucket":
            return water.is_source(self.world, tx, ty) or lava.is_source(self.world, tx, ty)
        if item_name == "lava_bucket":
            return (lava.can_pour_into(self.world, tx, ty)
                    or water.can_pour_on_ground(self.world, tx, ty, lava_fragile.lava_destroys()))
        # water: into a hole, onto bare ground, or straight onto a lava source (-> obsidian)
        return (water.can_pour_into(self.world, tx, ty)
                or water.can_pour_on_ground(self.world, tx, ty)
                or lava.is_source(self.world, tx, ty))

    def _scoop_water(self):
        """RMB with an empty bucket on a water SOURCE: take the water. Flowing
        water can't be scooped (Minecraft). A source poured into a hole leaves a
        hole; one poured on the floor restores the ground it covered (grass,
        sand, ...), unless 2+ other sources touch it, in which case it refills
        at once (infinite water: a lake never runs dry)."""
        tile = self._reachable_tile_under_mouse()
        if tile is None:
            return
        tx, ty = tile
        if not water.is_source(self.world, tx, ty):
            return
        if water.count_sources(self.world, tx, ty) < 2:
            # A source poured on the floor remembers the ground it covered (grass, sand, ...);
            # a source poured into a dug hole leaves a hole behind.
            left = (self._open_source_ground(tx, ty)
                    if (tx, ty) in self.world.liquid_src else "H")
            self.world.set_tile(tx, ty, left)
            self._record_tile_edit(tx, ty, left)
            self.world.rebuild_blocked()
        self._remove_item_from_slot(self._selected_slot, 1)
        self._add_item("water_bucket", 1)
        self.water.poke()
        self.sound.play_splash()
        self.player.start_placing()

    def _pour_water(self):
        """RMB with a water bucket on a hole (dry or already flooded): the hole
        becomes a permanent water source, and the empty bucket comes back."""
        if self._nf_in_nether():                # Minecraft rule: water can't be placed in the Nether
            self._nf_evaporate_water()
            return
        tile = self._reachable_tile_under_mouse()
        if tile is None:
            return
        tx, ty = tile
        if lava.is_source(self.world, tx, ty):
            # Minecraft: water on a lava SOURCE -> obsidian (a hiss of steam)
            self._lava_convert(tx, ty, lava.OBSIDIAN)
            self.world.rebuild_blocked()
            self._lava_water_fx(tx, ty, "obsidian")
            self._remove_item_from_slot(self._selected_slot, 1)
            self._add_item("bucket", 1)
            self.lava.poke()
            self.player.start_placing()
            return
        if not (water.can_pour_into(self.world, tx, ty)
                or water.can_pour_on_ground(self.world, tx, ty)):
            return
        if (tx, ty) in self.world.objects:               # a torch / flower / campfire there: washed away
            self._liquid_destroy_object(tx, ty, "water")
        self.world.lava_flow.pop((tx, ty), None)       # water replaces flowing lava in this hole
        self.lava.poke()
        shown = water.is_flowing(self.world, tx, ty) and (tx, ty) not in self.water.hold
        # Bare ground was never a pit, so no "fill the hole" splash (it draws a pit for a moment)
        on_floor = water.can_pour_on_ground(self.world, tx, ty)
        ground = self.world.rows[ty][tx] if on_floor else None   # grass/sand/... under the puddle
        shown = shown or on_floor
        self._water_convert(tx, ty)
        if on_floor:                                   # poured on the floor: it flows over floors
            self._record_open_source(tx, ty, "~", ground)
        self.world.flow.pop((tx, ty), None)
        if not shown:     # a flooded hole already looks like water: no pit-flash
            self.water.splash(self.world, tx, ty)
        self.world.rebuild_blocked()
        self._remove_item_from_slot(self._selected_slot, 1)
        self._add_item("bucket", 1)
        self.water.poke()
        self.sound.play_splash()
        self.player.start_placing()

    # ── Liquids wipe things away (see liquids/fragile.py) ─────────────────
    def _water_wash(self, x: int, y: int, sym: str):
        """Flowing / poured water reached a torch, lever, rail, flower, sapling, campfire or cobweb."""
        self._liquid_destroy_object(x, y, "water")

    def _lava_destroy(self, x: int, y: int, sym: str):
        """Lava reached a torch, lever, rail, flower or sapling."""
        self._liquid_destroy_object(x, y, "lava")

    def _liquid_destroy_object(self, x: int, y: int, liquid: str):
        """Minecraft: water breaks torches, levers, rails, saplings, flowers... and they DROP as
        items (it also puts a campfire out); lava destroys them with a hiss and no drop."""
        world = self.world
        pos = (x, y)
        if world is None:
            return
        sym = world.objects.get(pos)
        if sym is None:
            return
        ts = self.tile_size
        cx, cy = x * ts + ts // 2, y * ts + ts // 2
        kind = break_kind_for_symbol(sym)
        del world.objects[pos]
        self._sapling_growth.pop(pos, None)              # a washed-away sapling / crop stops growing
        wkey = self._wkey(pos)
        self._object_hp.pop(wkey, None)
        self._object_hit_ms.pop(wkey, None)
        tracked = self._placed_torch_seconds_remaining.pop(wkey, None)
        if liquid == "water":
            drops = []
            if sym == "Ck":                              # cauldron on a campfire: both come loose
                drops = [("campfire", 1), ("cauldron", 1)]
            elif kind in BREAK_DROPS:
                drops = [BREAK_DROPS[kind]]
            for name, count in drops:
                self._spawn_item_drop(name, count, cx, cy,
                                      torch_seconds_remaining=tracked if name == "torch" else None)
            self.particles.spawn_burst(cx, cy, kind or "smoke", 4)
            self.sound.play_splash()
        else:
            self.particles.spawn_burst(cx, cy, "smoke", 10)
            self.sound.play_at("lava_hiss", cx, cy)
        world.rebuild_blocked()

    def _drop_wall_mount(self, pos: tuple):
        """The wall a torch / lever / sign / bell was mounted on is gone (burnt by lava): like
        Minecraft the decoration pops off as an item instead of floating on bare floor."""
        world = self.world
        sym = world.wall_torches.get(pos) if world is not None else None
        if sym is None:
            return
        kind = break_kind_for_symbol(sym)
        wkey = self._wkey(pos)
        del world.wall_torches[pos]
        self._object_hp.pop(wkey, None)
        self._bell_ring_time.pop(wkey, None)
        if kind == "sign":
            self._sign_text.pop(wkey, None)
            self.villages.release_sign(wkey)
        tracked = self._placed_torch_seconds_remaining.pop(wkey, None)
        if kind in BREAK_DROPS:
            name, count = BREAK_DROPS[kind]
            ts = self.tile_size
            self._spawn_item_drop(name, count, pos[0] * ts + ts // 2, pos[1] * ts + ts // 2,
                                  torch_seconds_remaining=tracked if name == "torch" else None)

    def _tick_water(self, dt: float):
        self._sync_open_sources()
        self.water.update(self.world, dt, self._water_convert, wash=self._water_wash)

    # ── Lava (see lava.py) ───────────────────────────────────────────────
    def _lava_convert(self, x: int, y: int, ch: str):
        """Water met lava: persist the new tile (obsidian "Q" / cobblestone "#")."""
        self.world.set_tile(x, y, ch)
        self._record_tile_edit(x, y, ch)

    def _lava_place_rock(self, x: int, y: int):
        """Cobblestone generator: lava met water in a hole, so a rock-wall block forms ON the
        hole.  The hole stays under it, so mining the block leaves a hole that still touches
        both liquids and a new block forms (see lava.py).  Objects persist like any placed wall."""
        self.world.objects[(x, y)] = "Wr"
        wkey = self._wkey((x, y))
        self._object_hp.pop(wkey, None)
        self._object_hit_ms.pop(wkey, None)

    def _lava_water_fx(self, tx: int, ty: int, kind: str):
        """Steam + hiss where water met lava."""
        ts = self.tile_size
        cx, cy = tx * ts + ts // 2, ty * ts + ts // 2
        self.sound.play_at("lava_hiss", cx, cy)
        self.particles.spawn_burst(cx, cy, "smoke", 14)
        if kind == "obsidian":
            self.particles.spawn_burst(cx, cy, "ore_obsidian", 6)

    def _scoop_lava(self):
        """RMB with an empty bucket on a lava SOURCE: take it. Unlike water there is no
        infinite-lava rule, so the pool really loses that tile (flowing lava cannot be scooped)."""
        tile = self._reachable_tile_under_mouse()
        if tile is None:
            return
        tx, ty = tile
        if not lava.is_source(self.world, tx, ty):
            return
        left = "M" if (tx, ty) in self.world.liquid_src else "H"       # floor pour -> dirt, hole -> hole
        self.world.set_tile(tx, ty, left)
        self._record_tile_edit(tx, ty, left)
        self.world.rebuild_blocked()
        self._remove_item_from_slot(self._selected_slot, 1)
        self._add_item("lava_bucket", 1)
        self.lava.poke()
        self.sound.play_lava_bucket()
        self.player.start_placing()

    def _pour_lava(self):
        """RMB with a lava bucket on a hole: it becomes a permanent lava source."""
        tile = self._reachable_tile_under_mouse()
        if tile is None:
            return
        tx, ty = tile
        soft = lava_fragile.lava_destroys()
        if not (lava.can_pour_into(self.world, tx, ty)
                or water.can_pour_on_ground(self.world, tx, ty, soft)):
            return
        on_floor = water.can_pour_on_ground(self.world, tx, ty, soft)
        if (tx, ty) in self.world.objects:               # a torch / flower there: lava destroys it
            self._liquid_destroy_object(tx, ty, "lava")
        self.world.set_tile(tx, ty, lava.LAVA)
        if on_floor:                                   # poured on the floor: it flows over floors
            self._record_open_source(tx, ty, lava.LAVA)
        else:
            self._record_tile_edit(tx, ty, lava.LAVA)
        self.world.lava_flow.pop((tx, ty), None)
        self.world.rebuild_blocked()
        self._remove_item_from_slot(self._selected_slot, 1)
        self._add_item("bucket", 1)
        self.lava.poke()
        ts = self.tile_size
        self.particles.spawn_burst(tx * ts + ts // 2, ty * ts + ts // 2, "lava_splash", 12)
        self.sound.play_lava_bucket()
        self.player.start_placing()

    def _avoid_liquid_tile(self, tx: int, ty: int) -> bool:
        """Idle wandering stays out of lakes AND lava."""
        return self.world.is_water_tile(tx, ty) or self.world.is_lava_tile(tx, ty)

    def _tick_lava(self, dt: float):
        """Everything lava does that is not about one entity: flow, water meeting lava,
        fire spreading to wood / plants, items burning up, bubbling sounds + embers."""
        world = self.world
        if world is None:
            return
        ts = self.tile_size
        for kind, x, y in self.lava.update(world, dt, self._lava_convert, self._lava_place_rock,
                                           destroy=self._lava_destroy):
            self._lava_water_fx(x, y, kind)

        # fire spread: lava sets neighbouring trees / doors / fences / plants alight
        for ev in self.lava.tick_fire(world, dt):
            kind, x, y, obj = ev
            cx, cy = x * ts + ts // 2, y * ts + ts // 2
            if kind == "ignite":
                self.particles.spawn_burst(cx, cy, "burn", 6)
                self.sound.play_at("lava_burn", cx, cy)
            elif kind == "scorch":                  # wood floor burns away / grass is scorched
                self._lava_convert(x, y, obj)       # obj = the new floor char; persisted
                self.particles.spawn_burst(cx, cy, "smoke", 6)
                self.sound.play_at("lava_burn", cx, cy)
            else:                                   # "burnt": it is gone
                pos = (x, y)
                world.objects.pop(pos, None)
                wkey = self._wkey(pos)
                self._object_hp.pop(wkey, None)
                self._object_hit_ms.pop(wkey, None)
                self._drop_wall_mount(pos)          # a torch / lever / sign on that wall pops off
                world.rebuild_blocked()
                self.particles.spawn_burst(cx, cy, "smoke", 12)
                self.sound.play_at("lava_hiss", cx, cy)
        for (x, y) in self.lava.burning:            # flames dance on whatever is burning
            if random.random() < dt * 14:
                self.particles.spawn_burst(x * ts + random.randint(4, ts - 4),
                                           y * ts + random.randint(ts // 4, ts - 4), "burn", 1)

        # dropped items that fall into lava burn up (Minecraft)
        if self.item_drops.drops:
            burned = [d for d in self.item_drops.drops
                      if d.depth == self.current_depth
                      and lava.is_lava(world, int(d.x // ts), int(d.y // ts))]
            if burned:
                self.item_drops.drops = [d for d in self.item_drops.drops if d not in burned]
                for d in burned:
                    self.particles.spawn_burst(d.x, d.y, "lava_splash", 6)
                    self.particles.spawn_burst(d.x, d.y, "smoke", 5)
                    self.sound.play_at("lava_burn", d.x, d.y)

        # ambience: the loop swells as you approach; random bubble pops + embers
        if self.player is None:
            return
        ptx, pty = self.player.rect.centerx // ts, self.player.rect.centery // ts
        near = self.lava.cells_near(world, ptx, pty, int(self.sound.LAVA_MAX_RANGE_TILES))
        if not near:
            self.sound.update_lava_ambience(dt, None)
            return
        bx, by = min(near, key=lambda c: (c[0] - ptx) ** 2 + (c[1] - pty) ** 2)
        self.sound.update_lava_ambience(dt, ((bx - ptx) ** 2 + (by - pty) ** 2) ** 0.5, bx - ptx)
        self._lava_pop_t -= dt
        if self._lava_pop_t <= 0.0:
            self._lava_pop_t = random.uniform(0.6, 2.4)
            px, py = random.choice(near)
            cx, cy = px * ts + ts // 2, py * ts + ts // 2
            self.sound.play_at("lava_pop", cx, cy)
            self.particles.spawn_burst(cx, cy, "lava_ember", 4)

    def _tick_lava_entity(self, ent, dt: float):
        """Lava pass for one entity: wading slows it, it hurts, and it sets you on fire."""
        immune = ent is self.player and self._effects.get("fire", 0.0) > 0.0   # Fire Resistance
        for ev in lava.update_entity(ent, self.world, dt, immune):
            self._lava_entity_fx(ent, ev)

    def _lava_entity_fx(self, ent, ev: str):
        ts = self.tile_size
        cx, cy = ent.rect.centerx, ent.rect.centery
        is_player = ent is self.player
        if ev == "enter":
            self.particles.spawn_burst(cx, ent.rect.bottom - ts // 4, "lava_splash", 12)
            if is_player:
                self.sound.play_lava_burn()
            else:
                self.sound.play_at("lava_burn", cx, cy)
        elif ev in ("hurt", "burn"):
            if is_player:
                self.sound.play_damage()
                if ev == "hurt":
                    self.sound.play_lava_burn()
            else:
                self.sound.play_at("hurt", cx, cy)
        elif ev == "flame":
            self.particles.spawn_burst(cx + random.randint(-ts // 4, ts // 4),
                                       cy + random.randint(-ts // 3, ts // 6), "burn", 1)
        elif ev == "extinguish":
            self.particles.spawn_burst(cx, cy, "smoke", 10)
            if is_player:
                self.sound.play_lava_hiss()
            else:
                self.sound.play_at("lava_hiss", cx, cy)

    # ── Swimming (see swim.py) ───────────────────────────────────────────
    def _item_flow_fn(self, x: float, y: float):
        """Drift (px/s) of an item floating at pixel (x, y), or None if it is on land / still water."""
        ts = self.tile_size
        dx, dy = water.flow_dir(self.world, int(x // ts), int(y // ts))
        if not (dx or dy):
            return None
        s = swim.CURRENT_PUSH * ts * 0.7
        return (dx * s, dy * s)

    def _rect_in_water(self, r) -> bool:
        """Is any part of the body rect (centre or a corner) in water, still or flowing?"""
        ts = self.tile_size
        for px, py in (r.center, r.topleft, (r.right - 1, r.top), (r.left, r.bottom - 1),
                       (r.right - 1, r.bottom - 1)):
            if (water.flow_level(self.world, int(px) // ts, int(py) // ts) > 0
                    or lava.is_lava(self.world, int(px) // ts, int(py) // ts)):
                return True
        return False

    def _ensure_dry_spawn(self, ent) -> bool:
        """Safety net for EVERY way a mob can come into being (ambient waves, the baked
        placements of chunks that scroll into view, dungeon loads, loaded saves): the first
        time a new mob is about to update, if its body is in / touching water, move it to the
        nearest dry spot (within 8 tiles) where it fits. Returns False when there is no such
        spot -- the caller then simply drops the mob (nothing spawns, like Minecraft, and no
        loot: it never really existed). Mobs that were already alive (thawed from a chunk)
        are not new and are never touched."""
        ent.spawn_dry_check = False
        if not self._rect_in_water(ent.rect):
            return True
        ts = self.tile_size
        cx, cy = ent.rect.centerx // ts, ent.rect.centery // ts
        here = pygame.Vector2(ent.rect.center)
        for r in range(1, 9):
            best, best_d = None, 1e18
            for oy in range(-r, r + 1):
                for ox in range(-r, r + 1):
                    if max(abs(ox), abs(oy)) != r:
                        continue
                    nx, ny = cx + ox, cy + oy
                    if not (1 <= nx < self.world.w - 1 and 1 <= ny < self.world.h - 1):
                        continue
                    probe = ent.rect.copy()
                    probe.center = (nx * ts + ts // 2, ny * ts + ts // 2)
                    if self._rect_in_water(probe) or self.world.colliders_for_rect(probe):
                        continue
                    d = here.distance_squared_to(probe.center)
                    if d < best_d:
                        best, best_d = probe.center, d
            if best is not None:
                old_x, old_y = ent.pos.x, ent.pos.y
                ent.rect.center = best
                ent.pos.update(float(ent.rect.x), float(ent.rect.y))
                if hasattr(ent, "_world_px"):            # keep the stable world position in step
                    ent._world_px += ent.pos.x - old_x
                    ent._world_py += ent.pos.y - old_y
                return True
        return False

    def _tick_swim(self, ent, dt: float, extra_rects=()):
        """Liquid pass for one entity: water first (swim.py), then lava (lava.py)."""
        if getattr(ent, "in_lava", False):
            ent.swimming = False        # lava re-sets it below; keeps swim.update from seeing a fake "exit"
        self._tick_swim_water(ent, dt, extra_rects)
        self._tick_lava_entity(ent, dt)
        self._tick_web(ent)

    # Cobweb: whoever's body overlaps a web tile moves at this share of normal speed (Minecraft's
    # web is ~x0.25), so it takes a real effort to get out. Shares the swim_mult channel the
    # player, mobs, villagers and animals already obey (water/lava use it too; the slowest wins).
    WEB_SPEED_MULT = 0.25
    # Cutting a web while you are tangled in it is slow: each swing does this share of normal damage
    # (a web has 2 HP, so ~6 swings instead of 2). Break it from outside and it is quick again.
    WEB_STUCK_BREAK_MULT = 0.34

    def _rect_in_web(self, rect) -> bool:
        ts = self.tile_size
        objs = self.world.objects
        for ty in range(rect.top // ts, (rect.bottom - 1) // ts + 1):
            for tx in range(rect.left // ts, (rect.right - 1) // ts + 1):
                sym = objs.get((tx, ty))
                if sym is not None and sym.startswith("Cw"):
                    return True
        return False

    def _tick_web(self, ent) -> None:
        """Called from _tick_swim (once per entity per frame, after water and lava)."""
        if self.world is None or getattr(ent, "ignores_webs", False) or getattr(ent, "dying", False):
            ent.in_web = False
            return
        ent.in_web = self._rect_in_web(ent.rect)
        if ent.in_web:
            ent.swim_mult = min(getattr(ent, "swim_mult", 1.0), self.WEB_SPEED_MULT)

    def _tick_swim_water(self, ent, dt: float, extra_rects=()):
        """Water pass for one entity: slows it, pushes it with the current, and
        splashes when it enters / leaves the water."""
        ent.avoid_water_fn = self._avoid_liquid_tile      # idle wandering stays out of lakes + lava
        ev = swim.update(ent, self.world, dt, extra_rects)
        if ev:
            ts = self.tile_size
            self.particles.spawn_burst(ent.rect.centerx, ent.rect.bottom - ts // 4,
                                       "water_splash", 10 if ev == "enter" else 5)
            if ent is self.player:
                self.sound.play_splash()
            elif self._playtime >= getattr(ent, "_splash_ok_t", 0.0):
                # one splash per entity at most every half second, so something bobbing in and out
                # at the shore (or in a current) is not a machine gun
                ent._splash_ok_t = self._playtime + 0.5
                self.sound.play_at("splash", ent.rect.centerx, ent.rect.bottom)

    def _shadow_fade(self, feet_x: float, feet_y: float) -> float:
        """shadow.draw_shadow hook: no entity shadow inside 3rd-stage / ripe wheat (see wheat_look.py)."""
        if self.world is None:
            return 1.0
        return wheat_look.shadow_factor(self.world.objects, feet_x, feet_y, self.tile_size)

    def _draw_wheat_cover(self):
        """Entities standing in 3rd-stage / ripe wheat are hidden from the waist down (less in 3rd stage) (wheat_look.py)."""
        if self.world is None or self.camera is None:
            return
        ents = list(self.monsters) + list(self.sheep)
        if self.player is not None:
            ents.append(self.player)
        wheat_look.draw_cover(self.screen, ents, self.world, self.object_registry,
                              int(self.camera.offset.x), int(self.camera.offset.y), self.tile_size)

    def _draw_player_sprite(self):
        """Player shadow + sprite (a swimming player has no shadow and sits in the water)."""
        if self.player.riding and not self.player.dying:
            cart = self._riding_cart()
            if cart is not None:
                self._draw_rider(cart)
                return
        px, py = self.player.get_draw_pos()
        pimg = self.player.get_draw_image()
        cam_x, cam_y = int(self.camera.offset.x), int(self.camera.offset.y)
        if self.player.swimming and not self.player.dying:
            if pimg:
                swim.draw_swimmer(self.screen, pimg, px, py, self.player, cam_x, cam_y)
            return
        draw_shadow(self.screen, self.player.rect.centerx, self.player.rect.bottom,
                    self.tile_size, self.camera.offset,
                    alpha=self.player.shadow_alpha())
        if pimg:
            self.screen.blit(pimg, (px - cam_x, py - cam_y))

    def _player_aim_screen_pos(self):
        """The player's torso (aim origin) in screen pixels."""
        o = self.player.aim_origin
        return (o.x - int(self.camera.offset.x), o.y - int(self.camera.offset.y))

    def _draw_player_swing_fx(self):
        """The crescent the player's swing leaves, aimed along the exact swing angle (the sprite
        only has 4 directions, so without this a diagonal swing would not read as one).

        Debug-only (F3 + F3+A, like the attack hitbox): it is the hit sector drawn as a white
        shape, which is too noisy to look at during normal play."""
        # Monsters' wind-up wedge / slash crescent follow the same debug switch.
        combat.SHOW_ENEMY_FX = bool(self.debug.active and self.debug.show_attack_box)
        if not (self.debug.active and self.debug.show_attack_box):
            return
        p = self.player
        if not p.attacking or p.dying:
            return
        _origin, angle, reach, arc = p.attack_sector()
        combat_fx.draw_swing_arc(self.screen, self._player_aim_screen_pos(), angle, reach, arc,
                                 p.attack_progress(), combat_fx.PLAYER_SWING_COLOR)

    def _draw_aim_arrow(self):
        """The arrow that circles the player and points at the mouse cursor (free aim). Hidden
        while any screen is open, while paused / dead / asleep, or when switched off in the
        settings ("show_aim_arrow"). Turns red while a swing is not possible (cooldown / no energy)."""
        p = self.player
        if (p is None or not self.settings.show_aim_arrow or self.paused or self.game_over
                or p.dying or p.sleeping or self._any_inventory_panel_open()):
            return
        kick = 1.0 - abs(2.0 * p.attack_progress() - 1.0) if p.attacking else 0.0
        combat_fx.draw_aim_arrow(self.screen, self._player_aim_screen_pos(), p.current_aim_angle(),
                                 self.tile_size, ready=p.ready_to_attack() or p.attacking, kick=kick)

    def _night_alpha(self, playtime, is_underground=False):
        """The world's darkness level. Night Vision no longer changes this:
        it used to lighten the WHOLE screen; now it only adds a small glow
        around the drinker (see _night_vision_light).

        The F3+B full-bright debug toggle short-circuits this to 0.0, so the
        lighting pass renders the world at plain daylight everywhere
        (overworld night and dungeon/deep included). Render-only: it never
        feeds spawn suppression or any other gameplay check."""
        debug = getattr(self, "debug", None)
        if debug is not None and getattr(debug, "full_bright", False):
            return 0.0
        return self._nf_night_alpha_cap(DayNightClock.night_alpha(playtime, is_underground=is_underground))

    def _night_vision_light(self) -> list:
        """Night Vision's glow: one small light centred on the local
        player while the effect is active, else nothing.

        Purely a client-side render effect, derived from this client's own
        `_effects`. It is intentionally NOT part of _active_light_sources():
        that list is the world's light (torches, campfires, furnaces) and
        also feeds _is_position_lit (monster-spawn suppression). Keeping
        this separate means the glow is never shared with the world or other
        players and never affects spawns -- in multiplayer each client
        renders only its own."""
        if self.player is None or self._effects.get("night", 0.0) <= 0:
            return []
        return [(self.player.rect.centerx, self.player.rect.centery,
                 LightKind.NIGHT_VISION)]

    def _lights_to_render(self) -> list:
        """World light sources + this client's personal Night Vision glow."""
        return self._active_light_sources() + self._night_vision_light()

    def _tick_effects(self, dt: float):
        """Count down active potion effects and apply per-frame ones.
        Speed is read by Player (speed_mult); Strength by the melee hit
        code; Night Vision by _night_alpha; Regeneration heals here."""
        if self._drink_cooldown > 0.0:
            self._drink_cooldown = max(0.0, self._drink_cooldown - dt)
        if not self._effects:
            self._regen_acc = 0.0
        for key in list(self._effects):
            self._effects[key] -= dt
            if self._effects[key] <= 0:
                del self._effects[key]
        # Invisibility: faint player sprite (Player.get_draw_image) + mobs lose track of
        # you unless you are close (Monster.player_stealth_px, shared by all mobs).
        invisible = "invis" in self._effects
        if self.player is not None:
            self.player.invisible = invisible
        Monster.player_stealth_px = (self.INVISIBLE_NOTICE_TILES * self.tile_size) if invisible else None
        self._tick_effect_particles(dt)
        if self.player is not None:
            self.player.speed_mult = 1.35 if "speed" in self._effects else 1.0
            if "regen" in self._effects and self.player.is_alive():
                self._regen_acc += dt
                while self._regen_acc >= 2.0:
                    self._regen_acc -= 2.0
                    if self.player.hp < self.player.max_hp:
                        self.player.hp += 1
            # Poison (Suspicious Stew only): -1 HP every 1.5s, like Minecraft it can
            # hurt you down to 1 HP but never kill you.
            if "poison" in self._effects and self.player.is_alive():
                self._poison_acc += dt
                while self._poison_acc >= 1.5:
                    self._poison_acc -= 1.5
                    if self.player.hp > 1:
                        self.player.hp -= 1
                        self.sound.play_damage()
            else:
                self._poison_acc = 0.0

    def _tick_effect_particles(self, dt: float):
        """Coloured motes drifting up around the player for every active potion
        effect (a different colour per effect; invisibility is a faint pale shimmer)."""
        if self.player is None or not self._effects or not self.player.is_alive():
            return
        cx, cy = self.player.rect.center
        for key in self._effects:
            color = self._EFFECT_AURA_COLORS.get(key)
            if color is None:
                continue
            faint = key == "invis"
            # viewer_is_self=True: this is the local player's own aura. A multiplayer
            # renderer spawns other players' auras with viewer_is_self=False.
            self.fire_particles.spawn_effect(cx, cy, dt, ("fx", key), color,
                                             rate=0.7 if faint else 9.0, faint=faint,
                                             viewer_is_self=True)

    def _eat_food(self, name: str):
        """
        RMB with raw/cooked mutton, beef, an apple or bread held: restore hunger and
        consume one from the stack, same shape as the potion branch
        above restoring HP. Real Minecraft's own values — cooked mutton
        (6 points/3 icons) restores exactly 3x what raw mutton does (2
        points/1 icon), which is most of the reason to actually use the
        furnace rather than eating it raw; an apple sits in between at
        4 points/2 icons, same as vanilla. Does nothing (and doesn't
        consume the item) if hunger's already full, same "can't
        overfill" guard as the potion branch.
        """
        if self._drink_cooldown > 0.0:      # same eating/drinking lockout as potions
            return
        if name == "cooked_mutton":
            restore = 6
        elif name == "cooked_beef":
            restore = 8
        elif name == "raw_beef":
            restore = 3
        elif name == "cooked_chicken":
            restore = 6                     # Minecraft: cooked chicken = 6 points / 3 icons
        elif name == "raw_chicken":
            restore = 2                     # Minecraft: raw chicken = 2 points / 1 icon
        elif name == "apple":
            restore = 4
        elif name == "bread":
            restore = 5                     # Minecraft: bread = 5 points / 2.5 icons
        else:
            restore = 2
        if self.player.eat(restore):
            self._remove_item_from_slot(self._selected_slot, 1)
            self._start_drink()             # gulp sound + cooldown, like a potion

    def _eat_soup(self, name: str):
        """RMB with a soup: restore hunger and get the empty bowl back (like
        Minecraft). A suspicious soup also gives one random effect. Does nothing
        (and keeps the soup) if hunger is already full, like every other food."""
        if self._drink_cooldown > 0.0:      # same eating/drinking lockout as potions
            return
        if not self.player.eat(crafting.SOUP_HUNGER):
            return
        self._remove_item_from_slot(self._selected_slot, 1)
        self._add_item("bowl", 1)
        if name == crafting.SUS_SOUP:
            if random.random() < crafting.SUS_SOUP_POISON_CHANCE:
                effect, duration = crafting.SUS_SOUP_POISON
            else:
                effect, duration = random.choice(crafting.SUS_SOUP_EFFECTS)
            self._effects[effect] = max(self._effects.get(effect, 0.0), duration)
        self._start_drink()                 # gulp sound + cooldown, like a potion

    # ── Milk (see cow.py) ───────────────────────────────────────────────────────────────

    COW_MILK_REACH_TILES = 1.8     # how close (in tiles) you must stand to milk a cow
    COW_SPAWN_CHANCE = 0.4         # share of the non-chicken animals that are cows (the rest are sheep)
    CHICKEN_SPAWN_CHANCE = 0.25    # share of ALL new passive animals that are chickens

    def _clear_effects(self):
        """Remove EVERY active potion / soup effect at once (milk). The per-frame
        side effects of an effect (speed boost, invisibility, mob stealth range,
        regen / poison timers) are reset right away too, instead of waiting for the
        next _tick_effects, so nothing lingers for a frame."""
        self._effects.clear()
        self._regen_acc = 0.0
        self._poison_acc = 0.0
        if self.player is not None:
            self.player.invisible = False
            self.player.speed_mult = 1.0
        Monster.player_stealth_px = None

    def _drink_milk(self):
        """RMB with a milk bucket: like Minecraft, it removes ALL active effects
        (good ones too, and poison), is used up even if there was nothing to remove,
        does not feed you, and gives the empty bucket back. Uses the same drinking
        lockout + gulp sound as potions."""
        if self._drink_cooldown > 0.0:
            return
        self._clear_effects()
        self._remove_item_from_slot(self._selected_slot, 1)
        self._add_item("bucket", 1)
        self._start_drink()

    def _cow_under_mouse(self):
        return self._animal_under_mouse("cow")

    def _animal_under_mouse(self, sound_kind=None):
        """The living passive animal (sheep / cow) the mouse cursor is on (the closest one
        if several overlap), or None; `sound_kind` ("cow" / "sheep") limits it to that
        kind. Same generous click box the villagers use, because the sprite is taller
        than its collision box."""
        if self.player is None or not self.camera:
            return None
        mx, my = self.input_manager.mouse_pos()
        wx = mx + int(self.camera.offset.x)
        wy = my + int(self.camera.offset.y)
        ts = self.tile_size
        best, best_d = None, 1e9
        for a in self.sheep:
            if (sound_kind is not None and getattr(a, "SOUND_KIND", None) != sound_kind) or a.is_dying():
                continue
            hit = a.hurt_rect.inflate(int(ts * 0.5), int(ts * 0.9)).move(0, -int(ts * 0.25))
            if hit.collidepoint(wx, wy):
                d = pygame.Vector2(a.rect.center).distance_to((wx, wy))
                if d < best_d:
                    best, best_d = a, d
        return best

    ANIMAL_LEAD_REACH_TILES = 2.5   # how close you must be to put a lead on / take it off

    def _try_animal_lead(self) -> bool:
        """RMB on a sheep / cow within reach. Holding a LEAD: leash it (the lead leaves
        your hand). On an animal that is already leashed: let go and the lead comes back
        -- unless you hold an empty bucket, which milks a leashed cow instead.
        Returns True if it did something, False to let the click fall through."""
        from dungeonscraft.gameplay import nomads
        if self.player is None or self.player.sleeping:
            return False
        held = self._held_item_name()
        if held != nomads.LEAD and not any(getattr(a, "leashed", False) for a in self.sheep):
            return False                                  # nothing to leash or unleash: skip the hit-test
        a = self._animal_under_mouse()
        if a is None:
            return False
        reach_px = self.ANIMAL_LEAD_REACH_TILES * self.tile_size
        if pygame.Vector2(self.player.rect.center).distance_to(a.rect.center) > reach_px:
            return False
        if a.leashed:
            if held == "bucket" and getattr(a, "SOUND_KIND", None) == "cow":
                return False                              # milk it (see _try_milk_cow)
            if animal_breeding.accepts(a, held):
                return False                              # feed it (see _try_feed_animal)
            self._release_animal_lead(a)
            return True
        if held == nomads.LEAD:
            self._remove_item_from_slot(self._selected_slot, 1)    # the lead is on it now
            a.leashed = True
            a.lead_snapped = False
            a._flee_t = 0.0
            self.player.start_placing()
            self.villages._push_toast("Leashed! Right-click it to let go.", (235, 220, 160), category="hints")
            return True
        return False

    def _release_animal_lead(self, a, snapped: bool = False) -> None:
        """Take the lead off an animal (you let go, it snapped, it died, or you left the level).
        The lead goes back to the player; with a full inventory it falls at the animal's feet."""
        from dungeonscraft.gameplay import nomads
        if not getattr(a, "leashed", False):
            return
        a.leashed = False
        a.lead_snapped = False
        if snapped:
            self.villages._push_toast("The lead snapped!", (240, 150, 130), category="hints")
        try:
            left = self._add_item(nomads.LEAD, 1)
        except Exception:
            left = 1
        if left:
            try:
                self.item_drops.spawn(nomads.LEAD, 1, a.rect.centerx, a.rect.centery,
                                      depth=self.current_depth, tile_size=self.tile_size,
                                      scale=self.display_scale)
            except Exception:
                pass

    def _release_all_animal_leads(self) -> None:
        for a in list(self.sheep):
            if getattr(a, "leashed", False):
                self._release_animal_lead(a)

    def _draw_animal_leads(self) -> None:
        """A rope from the player to every animal being led (same look as a leashed villager)."""
        off = self.camera.offset
        a0 = pygame.Vector2(self.player.rect.center) - off
        w = 2                                    # a thin rope: 2 px core, 3 px dark edge
        for a in self.sheep:
            if getattr(a, "leashed", False) and not a.is_dying():
                b = pygame.Vector2(a.rect.centerx, a.rect.centery - self.tile_size * 0.1) - off
                pygame.draw.line(self.screen, (58, 36, 20), a0, b, w + 1)
                pygame.draw.line(self.screen, (176, 128, 76), a0, b, w)

    def _try_feed_animal(self) -> bool:
        """RMB with WHEAT aimed at a sheep / cow within reach.  An adult goes in love
        (hearts; it looks for a mate of its own kind -- see gameplay/animal_breeding.py);
        a baby grows up faster.  One wheat is used only when it actually had an effect:
        an animal that is already in love, or still on its breeding cooldown, refuses.
        Returns True if it fed the animal, False to let the click fall through."""
        if self.player is None or self.player.sleeping:
            return False
        a = self._animal_under_mouse()
        if a is None:
            return False
        reach_px = animal_breeding.FEED_REACH_TILES * self.tile_size
        if pygame.Vector2(self.player.rect.center).distance_to(a.rect.center) > reach_px:
            return False
        if not animal_breeding.accepts(a, self._held_item_name()):
            return False                                # a cow does not eat seeds, a chicken not wheat
        result = animal_breeding.feed(a)
        if result is None:
            return False
        self._remove_item_from_slot(self._selected_slot, 1)
        self.particles.spawn_hearts(a.rect.centerx, a.rect.top, 5 if result == "love" else 2)
        a.wants_idle_sound = True                       # it answers with its own sound
        self.player.start_placing()
        return True

    def _try_milk_cow(self) -> bool:
        """RMB with an EMPTY bucket aimed at a cow within reach: the bucket becomes a
        milk bucket (one bucket from the stack, like Minecraft) and the cow moos.
        Returns True if it milked, False if there is no cow under the cursor / it is out
        of reach (so the click can fall through to the normal bucket action)."""
        if self.player is None or self.player.sleeping:
            return False
        cow = self._cow_under_mouse()
        if cow is None or cow.is_baby:                  # a calf can't be milked
            return False
        reach_px = self.COW_MILK_REACH_TILES * self.tile_size
        if pygame.Vector2(self.player.rect.center).distance_to(cow.rect.center) > reach_px:
            return False
        self._remove_item_from_slot(self._selected_slot, 1)
        self._add_item("milk_bucket", 1)
        cow.on_milked()                 # it moos (played by the animal update loop)
        self.sound.play_splash()        # liquid filling the bucket
        self.player.start_placing()
        return True

    def _reachable_tile_under_mouse(self) -> tuple[int, int] | None:
        """Return the (tx, ty) tile under the mouse cursor if it's within
        the player's reach (adjacent, not their own tile, in bounds) —
        same reach rule _place_block already enforces, factored out so
        other RMB tool actions (currently just shovel-tilling) can share
        it without duplicating the adjacency math."""
        mouse_tile = self._tile_under_mouse()
        if mouse_tile is None:
            return None
        tx, ty = mouse_tile
        player_tile = self._tile_under_player()
        if player_tile is None:
            return None
        ptx, pty = player_tile
        if max(abs(tx - ptx), abs(ty - pty)) > 1:
            return None
        if (tx, ty) == (ptx, pty):
            return None
        if tx < 0 or ty < 0 or ty >= self.world.h or tx >= self.world.w:
            return None
        return (tx, ty)

    def _till_with_shovel(self):
        """
        RMB with a shovel held: till grass or dirt directly into a road
        tile, Minecraft-hoe-style. This is a TOOL action, not placing a
        held item — nothing is consumed, and it only works on grass/dirt
        with nothing sitting on the tile. Any other ground (sand, an
        existing road, wood/stone floor, water) does nothing, same as
        swinging a hoe at stone.
        """
        tile = self._reachable_tile_under_mouse()
        if tile is None:
            return
        tx, ty = tile
        if (tx, ty) in self.world.objects:
            return  # can't till under something sitting there
        if self.world.rows[ty][tx] not in (".", "M"):
            return
        self.world.set_tile(tx, ty, "9")
        self._record_tile_edit(tx, ty, "9")
        self.world.rebuild_blocked()
        self._consume_tool_durability(self._selected_slot)      # making a road wears the shovel (1 use)

    def _till_with_hoe(self):
        """
        RMB with a hoe held: turn grass or dirt into FARMLAND ("f"), where wheat seeds can be
        planted.  A tool action like the shovel's: nothing is consumed, and it only works on
        grass/dirt with nothing standing on the tile.
        """
        tile = self._reachable_tile_under_mouse()
        if tile is None:
            return
        tx, ty = tile
        if (tx, ty) in self.world.objects:
            return
        if self.world.rows[ty][tx] not in (".", "M"):
            return
        self.world.set_tile(tx, ty, "f")
        self._record_tile_edit(tx, ty, "f")
        self.world.rebuild_blocked()
        self.sound.play_place()
        self._consume_tool_durability(self._selected_slot)      # tilling wears the hoe (1 use)
        self.particles.spawn_burst(tx * self.tile_size + self.tile_size // 2,
                                   ty * self.tile_size + self.tile_size // 2, "floor_farmland", count=6)
        if self.player is not None:
            self.player.start_placing()

    def _base_floor(self) -> str:
        """The layer under everything in this dimension: dirt ("M"), netherrack in Netherfall.  What digging
        up a surface block (or a wall) reveals."""
        return nf_floors.BASE if getattr(self, "current_depth", 0) == DEPTH_NETHER else "M"

    def _base_floors_for(self, item_name: str) -> tuple:
        """Tiles a ground-block item may be laid on: Netherfall's blocks only on netherrack; the overworld's
        (wood/stone floor, grass, sand) on dirt, or on netherrack too so a base can still be built there."""
        if item_name in nf_floors.KIND_ITEMS:
            return (nf_floors.BASE,)
        return ("M", nf_floors.BASE)

    def _hoe_grass(self, tx: int, ty: int):
        """LMB with a hoe on a grass tile: the grass is cleared (the tile becomes dirt, and grass slowly
        creeps back from its neighbours, see _tick_grass_spread) and the swing has a GRASS_SEED_CHANCE
        chance to shake a wheat seed loose, like breaking tall grass in Minecraft.  Instant-break, so it
        costs the hoe no durability."""
        cx = tx * self.tile_size + self.tile_size // 2
        cy = ty * self.tile_size + self.tile_size // 2
        self.world.set_tile(tx, ty, "M")
        self._record_tile_edit(tx, ty, "M")
        self.particles.spawn_burst(cx, cy, "floor_grass", count=5)
        self.sound.play_break()
        if random.random() < self.GRASS_SEED_CHANCE:
            self._spawn_item_drop("wheat_seeds", 1, cx, cy)
            self.particles.spawn_burst(cx, cy, "floor_grass", count=6)

    # The object each free-standing placeable becomes (see _place_block). Only the ones that end
    # up in world.blocking_objects are solid, and only those are refused over an entity.
    _PLACED_SYMBOL = {
        "rock": "Wr", "stone": "Ws", "smooth_stone": "Wm", "obsidian": "Wo", "wood_block": "Ww", "crafting_table": "Tc", "furnace": "Fu",
        "crimson_wall": "Wn", "nether_rock": "Wk", "fortress_wall": "Wf", "smooth_nether_rock": "Wq",
        "anvil": "An", "enchanting_table": "En", "chest": "c", "torch": "L", "fence": "F", "stone_fence": "Sf",
        "smooth_stone_fence": "Smf", "crimson_fence": "Nf", "fortress_fence": "Ff", "smooth_nether_fence": "Qf",
        "lever": "Lv", "campfire": "K",
        "composter": "Co", "lectern": "Le", "door": "|", "crimson_door": "Nd", "fortress_door": "Fd", "dungeon_door": "Id", "bed": "Bd", "sign": "Sg",
        "bookshelf": "Bk", "cobweb": "Cw0",     # (cobweb is not solid, so it never blocks placement)
        # furniture: all solid (a carpet is ground, not an object, so it is not listed)
        **furniture.ITEM_SYMBOL, "chair": furniture.CHAIR_BY_FACING["down"],
    }

    def _eject_entities_from_solids(self) -> None:
        """Every frame: any body (player, mob, villager, animal) that ended up overlapping a solid
        tile or object is pushed out to the nearest free spot (Entity.eject_from_solids). This is the
        catch-all behind the placement rule: whatever puts a solid on top of someone -- a placement
        the rule missed, a sapling growing into a tree, a door closing, a villager building a wall --
        they cannot stay clipped into it and walk through the wall."""
        if self.world is None:
            return
        colliders = self.world.colliders_for_rect
        # A rider is carried by the cart (_sync_rider), so it is never "stuck": without this skip,
        # driving into another cart made the rider fight the other cart's solid body every frame
        # (pushed out, snapped back, pushed out ...) until the two carts had passed each other.
        if self.player is not None and not self.player.dying and not self.player.riding:
            self.player.eject_from_solids(colliders)
        for lst in (self.monsters, self.sheep):
            for m in lst:
                if not m.is_dying():
                    m.eject_from_solids(colliders)

    def _entity_overlaps_tile(self, tx: int, ty: int) -> bool:
        """True if the player, a mob, a villager or an animal overlaps tile (tx, ty)."""
        ts = self.tile_size
        cell = pygame.Rect(tx * ts, ty * ts, ts, ts)
        if self.player is not None and cell.colliderect(self.player.rect):
            return True
        for lst in (self.monsters, self.sheep):      # monsters includes the villagers
            for m in lst:
                if not m.is_dying() and cell.colliderect(m.rect):
                    return True
        for c in self.minecarts:
            if not c.rider and cell.colliderect(self._cart_hit_rect(c)):
                return True
        return False

    def _entity_blocks_placement(self, tx: int, ty: int, item_name: str) -> bool:
        """Minecraft rule: a solid block cannot be placed where it would overlap a player, mob,
        villager or animal -- it would trap or crush them. Non-solid things (flowers, saplings,
        torches, levers, rails, floor tiles) can still go down under an entity, exactly like in
        Minecraft, and so can wall-mounted items (the wall is already solid)."""
        sym = self._PLACED_SYMBOL.get(item_name)
        if sym is None or sym not in self.world.blocking_objects:
            return False
        ts = self.tile_size
        cell = pygame.Rect(tx * ts, ty * ts, ts, ts)
        if self.player is not None and cell.colliderect(self.player.rect):
            return True
        for lst in (self.monsters, self.sheep):      # monsters includes the villagers
            for m in lst:
                if not m.is_dying() and cell.colliderect(m.rect):
                    return True
        return False

    def _can_place_at(self, tx: int, ty: int, item_name: str) -> bool:
        """
        Pure yes/no check: would _place_block(item_name) succeed at
        (tx, ty) right now? Mirrors _place_block's validity rules exactly
        (reach, bounds, self-tile, wall-mount for torch/lever, sapling's
        dirt/grass-only rule, the general ground-tile/sandbox-floor rule)
        but never mutates anything — safe to call every frame purely to
        answer "is this a legal tile" for the placement-preview highlight
        (see _draw_placement_highlight). If you change what counts as a
        legal placement, update both this function and _place_block —
        they're intentionally kept separate (not one calling the other)
        so the highlight can never accidentally trigger a real placement,
        and so a highlight-only bug can never break actual placement.
        """
        if self.player is None or self.world is None:
            return False

        player_tile = self._tile_under_player()
        if player_tile is None:
            return False
        ptx, pty = player_tile
        if max(abs(tx - ptx), abs(ty - pty)) > 1:
            return False
        if (tx, ty) == (ptx, pty):
            return False

        if tx < 0 or ty < 0 or ty >= self.world.h or tx >= self.world.w:
            return False

        if item_name in self.BUCKET_ITEMS:
            return self._bucket_can_act(tx, ty, item_name)

        if item_name in furniture.ALL_ITEMS:
            return self._can_place_furniture(item_name, tx, ty)

        if item_name == "cauldron":
            return self.world.objects.get((tx, ty)) == "K"

        if item_name in wall_flags.SYMBOL_OF_ITEM:
            # A flag is wall-mounted ONLY, exactly like the bell: a free wall tile, never open ground.
            is_natural_wall = self.world.rows[ty][tx] in self._WALL_MOUNT_TILES
            is_placed_wall  = self.world.objects.get((tx, ty)) in ("Wr", "Ws", "Ww", "Wm", "Wq", "Wo", "Wn", "Wk", "Wf")
            return (is_natural_wall or is_placed_wall) and (tx, ty) not in self.world.wall_torches

        if item_name == "bell":
            # Wall-mount ONLY (same mounting slot a wall torch uses): there
            # is no free-standing bell, so anything that isn't a free wall
            # tile is simply not a legal spot.
            is_natural_wall = self.world.rows[ty][tx] in self._WALL_MOUNT_TILES
            is_placed_wall  = self.world.objects.get((tx, ty)) in ("Wr", "Ws", "Ww", "Wm", "Wq", "Wo", "Wn", "Wk", "Wf")
            return (is_natural_wall or is_placed_wall) and (tx, ty) not in self.world.wall_torches

        if item_name in ("torch", "lever", "sign"):
            is_natural_wall = self.world.rows[ty][tx] in self._WALL_MOUNT_TILES
            is_placed_wall  = self.world.objects.get((tx, ty)) in ("Wr", "Ws", "Ww", "Wm", "Wq", "Wo", "Wn", "Wk", "Wf")
            if is_natural_wall or is_placed_wall:
                return (tx, ty) not in self.world.wall_torches
            # Not a wall — falls through to the general rule below,
            # exactly like _place_block does for the free-standing case.

        if item_name == "sapling":
            if self.current_depth != 0:
                return False
            if self.world.rows[ty][tx] not in (".", "M"):
                return False
            return (tx, ty) not in self.world.objects

        if item_name == "wheat_seeds":      # only on farmland, overworld only (needs daylight)
            return (self.current_depth == 0 and self.world.rows[ty][tx] in FARMLAND
                    and (tx, ty) not in self.world.objects)

        if item_name == "sugar_cane":
            # Same rule _place_block enforces: grass/dirt/sand touching fresh
            # water, overworld only (cane needs daylight), and an empty tile.
            return (self.current_depth == 0
                    and self.world.rows[ty][tx] in SUGAR_SOIL
                    and (tx, ty) not in self.world.objects
                    and self._touches_fresh_water(tx, ty))

        if is_plant_item(item_name):   # mushrooms / flowers
            return (can_plant(item_name, self.world.rows[ty][tx], self.current_depth)
                    and (tx, ty) not in self.world.objects)

        if item_name in ("dirt", "netherrack"):
            # Dirt (netherrack, in Netherfall) only ever goes into a hole (refilling it) — nowhere else.
            # It may also bury a chest sitting in that hole (see _bury_chest).
            _ch = self.world.rows[ty][tx]
            _obj = self.world.objects.get((tx, ty))
            return (_ch in ("H", "~", "A")
                    and ((tx, ty) not in self.world.objects
                         or (_ch == "H" and _obj in self._CHEST_SYMBOLS)))

        ground_tile_items = ("wood_floor", "stone_floor", "grass", "sand") + tuple(
            i for i in nf_floors.KIND_ITEMS if i != "netherrack")
        if item_name in ground_tile_items:
            if self.world.rows[ty][tx] not in self._base_floors_for(item_name):
                return False
        elif (self.world.rows[ty][tx] not in self._sandbox_placeable_floor
              and self.world.rows[ty][tx] not in FARMLAND):
            return False      # (farmland is fine: a solid block squashes it back to dirt)

        if (tx, ty) in self.world.objects:
            return False

        if self._entity_blocks_placement(tx, ty, item_name):
            return False

        # Every remaining branch in _place_block's elif-chain places
        # something once the shared checks above pass — none of them add
        # a FURTHER restriction beyond what's already been checked, so
        # reaching here for any recognized item name means "yes". Only
        # a genuinely unrecognized item_name is invalid (mirrors
        # _place_block's trailing `else: return`).
        #
        # Reuses PLACEABLE_ITEMS directly — this used to be a separate,
        # hand-typed tuple that had drifted out of sync with the actual
        # authoritative set (PLACEABLE_ITEMS is what _use_held_item
        # checks before ever calling _place_block at all), which is
        # exactly the failure mode the class-level comment on
        # PLACEABLE_ITEMS warns about: a new placeable item added ONLY
        # here would make the placement-preview highlight show green
        # for a tile that RMB would then silently do nothing on, since
        # _use_held_item's own gate never even reaches _place_block.
        # "sapling" is harmlessly included in PLACEABLE_ITEMS despite
        # never reaching this line (it returns earlier, above) — see
        # this method's own sapling branch.
        return item_name in self.PLACEABLE_ITEMS

    # ── Furniture: tables, chairs, thrones, carpets (see world/furniture.py) ──────────────

    def _furniture_look(self, ptx: int, pty: int, tx: int, ty: int) -> str:
        """Which way the player is LOOKING while placing at (tx, ty): up / down / left / right.
        Free aim (the mouse) first, else toward the tile being placed, else the sprite's facing."""
        ang = getattr(self.player, "aim_angle", None)
        if ang is not None:
            return combat.facing_from_angle(ang)
        return furniture.cardinal_from_delta(tx - ptx, ty - pty, getattr(self.player, "direction", "down"))

    def _clear_hole_liquid(self, tx: int, ty: int) -> None:
        """Remove any water/lava flow that had collected in a dug hole."""
        self.world.flow.pop((tx, ty), None)
        self.world.lava_flow.pop((tx, ty), None)
        self.water.hold.discard((tx, ty))
        self.water.poke()
        self.lava.poke()

    def _fill_dug_hole(self, tx: int, ty: int) -> str:
        """Fill a dug hole ("H") with this dimension's base ground so an object
        can sit on it instead of over a pit, clearing any liquid that flowed in."""
        _base = self._base_floor()
        self.world.set_tile(tx, ty, _base)
        self._record_tile_edit(tx, ty, _base)
        self._clear_hole_liquid(tx, ty)
        return _base

    def _bury_chest(self, tx: int, ty: int, symbol: str) -> None:
        """Cover a chest sitting in a hole with dirt: hide it from the world
        until that dirt is dug up again (its contents stay in _chest_inv_cache)."""
        if self.chest_open and self._open_chest_tile == (tx, ty):
            symbol = self._open_chest_symbol or "c"
            self._close_chest()
        elif symbol == "C":
            symbol = self._open_chest_symbol or "c"
        self._buried_chests[self._wkey((tx, ty))] = symbol
        self.world.objects.pop((tx, ty), None)
        self.world.rebuild_blocked()

    def _maybe_reveal_buried_chest(self, tx: int, ty: int) -> bool:
        """Dirt was just dug into a hole here: bring back any player-buried chest."""
        symbol = self._buried_chests.pop(self._wkey((tx, ty)), None)
        if symbol is None:
            return False
        self.world.objects[(tx, ty)] = symbol
        self.world.rebuild_blocked()
        ts = self.tile_size
        cx, cy = tx * ts + ts // 2, ty * ts + ts // 2
        self.particles.spawn_burst(cx, cy, "floor_dirt", count=8)
        self.sound.play_place()
        return True

    def _can_place_furniture(self, item_name: str, tx: int, ty: int) -> bool:
        """Pure validity check shared by the highlight and the real placement."""
        ch = self.world.rows[ty][tx]
        obj = self.world.objects.get((tx, ty))
        if furniture.is_carpet_item(item_name):
            # Carpets go ABOVE A FLOOR (wood / stone), never on a table, chair, bed... (those are
            # objects: the tile is taken) and never on another carpet or on bare ground.
            if furniture.can_cloth_table(item_name, obj):
                return True                         # a red carpet on a table = a tablecloth
            return furniture.can_lay_carpet(ch, obj) and (tx, ty) not in self.world.wall_torches
        if obj is not None or (tx, ty) in self.world.wall_torches:
            return False
        if ch not in self._sandbox_placeable_floor and ch not in FARMLAND:
            return False
        return not self._entity_blocks_placement(tx, ty, item_name)

    def _place_furniture(self, item_name: str, tx: int, ty: int, ptx: int, pty: int) -> None:
        if not self._can_place_furniture(item_name, tx, ty):
            return
        if furniture.can_cloth_table(item_name, self.world.objects.get((tx, ty))):
            self.world.objects[(tx, ty)] = furniture.cloth_symbol_for_item(item_name)   # the carpet becomes the cloth
        elif furniture.is_carpet_item(item_name):
            ch = furniture.carpet_char(furniture.carpet_color_of_item(item_name), self.world.rows[ty][tx])
            self.world.set_tile(tx, ty, ch)
            self._record_tile_edit(tx, ty, ch)
        else:
            if item_name == furniture.ITEM_CHAIR:
                # Like Minecraft: the chair FACES the player (look south -> it looks north at you).
                sym = furniture.chair_symbol_for_look(self._furniture_look(ptx, pty, tx, ty))
            else:
                sym = furniture.ITEM_SYMBOL[item_name]
            if self.world.rows[ty][tx] == "H":              # a hole is filled before the piece goes down
                self._fill_dug_hole(tx, ty)
            elif self.world.rows[ty][tx] in FARMLAND:       # a solid piece squashes farmland to dirt
                self.world.set_tile(tx, ty, "M")
                self._record_tile_edit(tx, ty, "M")
            self.world.objects[(tx, ty)] = sym
        self._remove_item_from_slot(self._selected_slot, 1)
        self.world.rebuild_blocked()
        self.sound.play_place()
        self.player.start_placing()

    def _break_carpet(self, tx: int, ty: int, ch: str, cx: int, cy: int, wkey) -> None:
        """A carpet tile is picked up: the floor it lay on comes back and the carpet drops."""
        floor = furniture.carpet_floor_under(ch)
        self.world.set_tile(tx, ty, floor)
        self._record_tile_edit(tx, ty, floor)
        self._object_hp.pop(wkey, None)
        self._object_hit_ms.pop(wkey, None)
        item = furniture.carpet_item_for_char(ch)
        if item:
            self._spawn_item_drop(item, 1, cx, cy)
        self.particles.spawn_burst(cx, cy, "carpet", count=8)

    def _strip_table_cloth(self, tx: int, ty: int, symbol: str, cx: int, cy: int, wkey) -> None:
        """The carpet laid over a table comes off (and drops, in its colour); the plain table stays."""
        self.world.objects[(tx, ty)] = furniture.TABLE
        self._object_hp.pop(wkey, None)
        self._object_hit_ms.pop(wkey, None)
        extra = furniture.extra_drops(symbol)
        if extra:
            self._spawn_item_drop(extra[0], extra[1], cx, cy)
        self.particles.spawn_burst(cx, cy, "carpet", count=8)
        self.world.rebuild_blocked()

    def _draw_starve_countdown(self, sw: int, sh: int) -> None:
        """Pulsing red warning with the seconds left while starving on 1 HP."""
        if self.player is None or self.game_over:
            return
        left = self.player.starve_countdown
        if left is None:
            return
        from dungeonscraft.core.fonts import pixel_font
        pulse = 0.5 + 0.5 * math.sin(time.time() * (4.0 + (6.0 if left < 5 else 0.0)))
        col = (255, int(60 + 80 * pulse), int(60 + 60 * pulse))
        title = pixel_font(max(18, sh // 22)).render("STARVING!", True, col)
        sub = pixel_font(max(14, sh // 30)).render(
            f"You will die in {int(math.ceil(left))}s - eat something!", True, (255, 220, 220))
        y = int(sh * 0.12)
        for surf in (title, sub):
            shadow = surf.copy()
            shadow.fill((0, 0, 0, 255), special_flags=pygame.BLEND_RGBA_MULT)
            r = surf.get_rect(midtop=(sw // 2, y))
            self.screen.blit(shadow, r.move(2, 2))
            self.screen.blit(surf, r)
            y = r.bottom + 4

    def _place_block(self, item_name: str):
        """Placing costs energy (walls double, see Player.place_energy_cost). Refused with the
        energy bar flashing when too tired; the energy is only paid if the item was really
        placed (a refused spot costs nothing)."""
        if self.player is None:
            return
        cost = self.player.place_energy_cost(item_name)
        if not self.player.can_afford_energy(cost):
            return
        slot = self._selected_slot
        before = self.inv_system.slots[slot]
        self._place_block_inner(item_name)
        if self.inv_system.slots[slot] != before:
            self.player.spend_energy(cost)

    def _place_block_inner(self, item_name: str):
        """
        Place a block at the tile under the mouse cursor (RMB, sandbox mode).
        Requires:
          - the tile is within reach of the player (adjacent, like breaking)
          - the tile is open floor (not solid, not water, not occupied)
          - the tile isn't the one the player is currently standing on
        On success: consumes 1 item, places the object, plays the empty-hand
        placing animation, and rebuilds collision.
        """
        if self.player is None or self.world is None:
            return
        mouse_tile = self._tile_under_mouse()
        if mouse_tile is None:
            return
        tx, ty = mouse_tile

        # Must be adjacent to the player (same reach rule as breaking/interacting)
        player_tile = self._tile_under_player()
        if player_tile is None:
            return
        ptx, pty = player_tile
        if max(abs(tx - ptx), abs(ty - pty)) > 1:
            return
        if (tx, ty) == (ptx, pty):
            return  # can't place inside yourself

        if tx < 0 or ty < 0 or ty >= self.world.h or tx >= self.world.w:
            return
        if self._nf_blocks_placement(item_name):      # no beds / crops in Netherfall
            return
        if self.world.rows[ty][tx] in NF.GATE_CHARS:  # the skull gate's floor tiles are fixed
            return

        # Tables, chairs, thrones and carpets (world/furniture.py).
        if item_name in furniture.ALL_ITEMS:
            self._place_furniture(item_name, tx, ty, ptx, pty)
            return

        # Cauldron: ONLY goes on top of an existing campfire ("K" -> "Ck").
        if item_name == "cauldron":
            if self.world.objects.get((tx, ty)) != "K":
                return
            self.world.objects[(tx, ty)] = "Ck"
            self._furnace_state[self._wkey((tx, ty))] = self._new_furnace_state("cauldron")
            self._remove_item_from_slot(self._selected_slot, 1)
            self.world.rebuild_blocked()
            self.sound.play_place()
            self.player.start_placing()
            return

        # ── Torch-on-wall: special-cased before the normal surface/occupied
        # checks below, since a wall is neither "open ground" nor the kind
        # of "occupied" that should block a torch — that's the whole point.
        # Natural dungeon walls ("#" in world.rows) and player-placed walls
        # (Wr/Ws/Ww in world.objects) both count as mountable walls, same
        # set breakables.py already treats as "wall_*" kinds.
        if item_name == "torch":
            is_natural_wall = self.world.rows[ty][tx] in self._WALL_MOUNT_TILES
            is_placed_wall  = self.world.objects.get((tx, ty)) in ("Wr", "Ws", "Ww", "Wm", "Wq", "Wo", "Wn", "Wk", "Wf")
            if is_natural_wall or is_placed_wall:
                if (tx, ty) in self.world.wall_torches:
                    return  # already has a torch — nothing to do
                self.world.wall_torches[(tx, ty)] = "L"
                # Remember this SPECIFIC torch's remaining burn time
                # (if it had any tracked — a fresh one simply has none,
                # same as always) against this exact tile+depth, BEFORE
                # the item leaves the slot below, so breaking this wall
                # torch back up later can hand it back — see
                # _placed_torch_seconds_remaining's own comment in
                # __init__ for the full mechanism, and this file's two
                # matching break sites in _hit_breakable_objects.
                secs = self._torch_tracked_seconds(self._selected_slot)
                if secs is not None:
                    self._placed_torch_seconds_remaining[self._wkey((tx, ty))] = secs
                self._remove_item_from_slot(self._selected_slot, 1)
                self.sound.play_place()
                if self.player.start_placing():
                    pass
                return
            # Not a wall tile — fall through to the normal free-standing
            # torch placement rules below (open ground, objects dict).

        # Lever can ALSO be mounted on a wall, same as torch — same dict
        # (wall_torches holds "Lv" here exactly the way it holds "L" for
        # a torch; nothing about that storage is torch-specific, see
        # world_map.py/world_state.py), same natural-or-placed-wall check.
        if item_name == "lever":
            is_natural_wall = self.world.rows[ty][tx] in self._WALL_MOUNT_TILES
            is_placed_wall  = self.world.objects.get((tx, ty)) in ("Wr", "Ws", "Ww", "Wm", "Wq", "Wo", "Wn", "Wk", "Wf")
            if is_natural_wall or is_placed_wall:
                if (tx, ty) in self.world.wall_torches:
                    return  # already has a torch or lever here
                self.world.wall_torches[(tx, ty)] = "Lv"
                self._remove_item_from_slot(self._selected_slot, 1)
                self.sound.play_place()
                if self.player.start_placing():
                    pass
                return
            # Not a wall tile — fall through to the normal free-standing
            # lever placement rules below (open ground, objects dict).

        # Flags — wall-mounted ONLY, like the bell: same wall_torches slot,
        # one symbol per flag (see world/flags.py), never on open ground.
        if item_name in wall_flags.SYMBOL_OF_ITEM:
            is_natural_wall = self.world.rows[ty][tx] in self._WALL_MOUNT_TILES
            is_placed_wall  = self.world.objects.get((tx, ty)) in ("Wr", "Ws", "Ww", "Wm", "Wq", "Wo", "Wn", "Wk", "Wf")
            if not (is_natural_wall or is_placed_wall):
                return
            if (tx, ty) in self.world.wall_torches:
                return  # already has a torch/lever/sign/bell/flag here
            # Like a chair: the flag FACES the player (placed looking up at a wall it hangs down, the
            # default; from the side it points at you). Aim with the mouse to choose the direction.
            facing = furniture.chair_facing_for_look(self._furniture_look(ptx, pty, tx, ty))
            self.world.wall_torches[(tx, ty)] = wall_flags.symbol_for_item(item_name, facing)
            self._remove_item_from_slot(self._selected_slot, 1)
            self.sound.play_place()
            self.player.start_placing()
            return

        # Bell — wall-mounted ONLY, in the same wall_torches slot a wall
        # torch uses (so it can sit on a village pillar, a house wall, a
        # dungeon wall or a player-built wall, and never on open ground).
        if item_name == "bell":
            is_natural_wall = self.world.rows[ty][tx] in self._WALL_MOUNT_TILES
            is_placed_wall  = self.world.objects.get((tx, ty)) in ("Wr", "Ws", "Ww", "Wm", "Wq", "Wo", "Wn", "Wk", "Wf")
            if not (is_natural_wall or is_placed_wall):
                return
            if (tx, ty) in self.world.wall_torches:
                return  # already has a torch/lever/sign/bell here
            self.world.wall_torches[(tx, ty)] = "Bl"
            self._remove_item_from_slot(self._selected_slot, 1)
            self.sound.play_place()
            self.player.start_placing()
            return

        # Sign — same wall-or-floor duality as torch/lever, but UNLIKE
        # them uses a DIFFERENT symbol for each form ("Sw" mounted vs
        # "Sg" free-standing below) rather than one shared symbol, since
        # the two need to render visibly different sprites (post vs.
        # no-pillar — see object_registry.py) rather than looking
        # identical either way. Immediately opens the text editor after
        # placing, same as real Minecraft opening its editor the instant
        # a sign is placed — the player doesn't have to separately RMB
        # it again just to start writing on a sign they just put down.
        if item_name == "sign":
            is_natural_wall = self.world.rows[ty][tx] in self._WALL_MOUNT_TILES
            is_placed_wall  = self.world.objects.get((tx, ty)) in ("Wr", "Ws", "Ww", "Wm", "Wq", "Wo", "Wn", "Wk", "Wf")
            if is_natural_wall or is_placed_wall:
                if (tx, ty) in self.world.wall_torches:
                    return  # already has a torch/lever/sign here
                self.world.wall_torches[(tx, ty)] = "Sw"
                self._remove_item_from_slot(self._selected_slot, 1)
                self.sound.play_place()
                if self.player.start_placing():
                    pass
                self._open_sign_editor((tx, ty), is_wall=True)
                return
            # Not a wall tile — fall through to the normal free-standing
            # sign placement rules below (open ground, objects dict) —
            # UNLIKE torch/lever, which just set self.world.objects[...]
            # directly in the shared elif-chain further down, sign needs
            # its own branch there too (to open the editor afterward), so
            # this fallthrough comment is really the only thing shared —
            # see the "sign" case in the elif-chain below.

        # ── Sapling: plants only on dirt ("M") or grass ("."), nothing
        # else — narrower than the general ground_tile_items/floor rule
        # below (which also allows road/sand/etc via _sandbox_placeable_
        # floor), since planting on sand or a wood floor doesn't make
        # sense. Overworld only — a dungeon has no daylight for it to
        # grow under (same reasoning as _tick_grass_spread), so it isn't
        # plantable there at all rather than sitting planted but stuck.
        # Starts a growth timer that _tick_sapling_growth() advances
        # every frame; once it completes the sapling becomes a real tree.
        if item_name == "sapling":
            if self.current_depth != 0:
                return
            if self.world.rows[ty][tx] not in (".", "M"):
                return
            if (tx, ty) in self.world.objects:
                return  # already occupied
            self.world.objects[(tx, ty)] = "Y"
            self._sapling_growth[(tx, ty)] = 0.0
            self._remove_item_from_slot(self._selected_slot, 1)
            self.sound.play_place()
            if self.player.start_placing():
                pass
            return

        # ── Wheat seeds: plant ONLY on farmland (tilled with a hoe), overworld only like the
        # sapling.  Starts a growth timer that _tick_sapling_growth advances through the four wheat
        # stages (the same timer dict saplings use, so saving/chunk scrolling already handle it).
        if item_name == "wheat_seeds":
            if self.current_depth != 0:
                return
            if self.world.rows[ty][tx] not in FARMLAND or (tx, ty) in self.world.objects:
                return
            self.world.objects[(tx, ty)] = WHEAT_STAGES[0]
            self._sapling_growth[(tx, ty)] = 0.0
            self._remove_item_from_slot(self._selected_slot, 1)
            self.sound.play_place()
            self.player.start_placing()
            return

        # ── Sugar cane: grass/dirt/sand that touches fresh water, overworld only
        # (it needs daylight).  Starts short ("Sc1") and the shared growth timer
        # below turns it tall ("Sc2") after SUGAR_GROW_SECONDS.
        if item_name == "sugar_cane":
            if self.current_depth != 0:
                return
            if self.world.rows[ty][tx] not in SUGAR_SOIL:
                return
            if (tx, ty) in self.world.objects:
                return
            if not self._touches_fresh_water(tx, ty):
                return
            self.world.objects[(tx, ty)] = SUGAR_STAGES[0]
            self._sapling_growth[(tx, ty)] = 0.0
            self._remove_item_from_slot(self._selected_slot, 1)
            self.sound.play_place()
            self.player.start_placing()
            return

        # ── Mushrooms / flowers: plant on grass or dirt (flowers overworld-only,
        # mushrooms anywhere). Non-solid, so no collision rebuild is needed.
        if is_plant_item(item_name):
            if not can_plant(item_name, self.world.rows[ty][tx], self.current_depth):
                return
            if (tx, ty) in self.world.objects:
                return
            self.world.objects[(tx, ty)] = PLANT_ITEM_TO_SYMBOL[item_name]
            self._remove_item_from_slot(self._selected_slot, 1)
            self.sound.play_place()
            self.player.start_placing()
            return

        # Dirt refills a hole ("H") back into plain dirt ("M") — the reverse
        # of digging dirt with a shovel. It goes nowhere else.  A chest
        # sitting in the hole is BURIED instead (hidden under the dirt, and
        # dug back up later when that dirt is dug into a hole again).
        if item_name in ("dirt", "netherrack"):
            # Fills a hole even when it holds water (flowing OR a poured source).
            _ch = self.world.rows[ty][tx]
            _obj = self.world.objects.get((tx, ty))
            _burying_chest = _ch == "H" and _obj in self._CHEST_SYMBOLS
            if _ch not in ("H", "~", "A") or ((tx, ty) in self.world.objects and not _burying_chest):
                return
            if _burying_chest:
                self._bury_chest(tx, ty, _obj)
            _fill = nf_floors.NETHERRACK if item_name == "netherrack" else "M"
            self.world.set_tile(tx, ty, _fill)
            self._record_tile_edit(tx, ty, _fill)
            self._clear_hole_liquid(tx, ty)
            self._remove_item_from_slot(self._selected_slot, 1)
            self.world.rebuild_blocked()
            self.sound.play_place()
            self.player.start_placing()
            return

        # Ground-tile items (wood/stone floor, grass, sand) follow a
        # stricter rule than every other placeable: they can ONLY go
        # down on plain dirt ("M"), never stacked on top of each other,
        # road, or water. Dig the existing surface back to dirt with a
        # shovel first if you want to change what's there. Everything
        # else (walls, stations, doors, etc.) keeps the older, looser
        # "any open ground" rule.
        ground_tile_items = ("wood_floor", "stone_floor", "grass", "sand") + tuple(
            i for i in nf_floors.KIND_ITEMS if i != "netherrack")
        if item_name in ground_tile_items:
            if self.world.rows[ty][tx] not in self._base_floors_for(item_name):
                return
        elif (self.world.rows[ty][tx] not in self._sandbox_placeable_floor
              and self.world.rows[ty][tx] not in FARMLAND):
            return            # (farmland is fine: a solid block squashes it back to dirt)
        if (tx, ty) in self.world.objects:
            return  # already occupied
        if self._entity_blocks_placement(tx, ty, item_name):
            return  # something is standing there: a solid block can't be placed inside it

        # Placing an object into a dug hole fills the hole with the base
        # ground first, so the object sits on solid ground.  The exception is
        # a CHEST: it sits down inside the hole like found buried treasure,
        # leaving the hole ("H") visible around it -- and can be buried under
        # dirt again later (see the dirt/refill branch above).
        if item_name in self.PLACEABLE_ITEMS and self.world.rows[ty][tx] == "H":
            if item_name == "chest":
                self._clear_hole_liquid(tx, ty)
            else:
                self._fill_dug_hole(tx, ty)

        if item_name in ("rock", "stone", "smooth_stone", "obsidian", "wood_block", "crimson_wall",
                         "nether_rock", "fortress_wall", "smooth_nether_rock"):
            wall_symbol = {"rock": "Wr", "stone": "Ws", "smooth_stone": "Wm", "obsidian": "Wo", "wood_block": "Ww",
                           "crimson_wall": "Wn", "nether_rock": "Wk", "fortress_wall": "Wf", "smooth_nether_rock": "Wq"}[item_name]
            self.world.objects[(tx, ty)] = wall_symbol
            # Walls sit on a dirt base, not grass — match what breaking leaves behind.
            if self.world.rows[ty][tx] in (".", nf_floors.NYLIUM):
                _base = self._base_floor()
                self.world.set_tile(tx, ty, _base)
                self._record_tile_edit(tx, ty, _base)
        elif item_name == "rail":
            self._place_rail_with_autotile(tx, ty)
        elif item_name == "crafting_table":
            self.world.objects[(tx, ty)] = "Tc"
        elif item_name == "furnace":
            self.world.objects[(tx, ty)] = "Fu"
            self._furnace_state.setdefault(self._wkey((tx, ty)), self._new_furnace_state())
        elif item_name == "enchanting_table":
            self.world.objects[(tx, ty)] = "En"
        elif item_name == "anvil":
            self.world.objects[(tx, ty)] = "An"
        elif item_name == "chest":
            self.world.objects[(tx, ty)] = "c"
            # A chest you crafted yourself starts EMPTY — only dungeon
            # chests get random loot. Seeding the cache now means
            # _open_chest finds it already there and skips
            # generate_chest_loot() the first time this one is opened.
            from dungeonscraft.world.chest_loot import CHEST_SIZE
            self._chest_inv_cache.setdefault(self._chest_key((tx, ty)), [None] * CHEST_SIZE)
        elif item_name == "bookshelf":
            self.world.objects[(tx, ty)] = "Bk"
            # Player-made shelves start empty (natural ones lazily roll books).
            self._bookshelf_inv_cache.setdefault(self._bookshelf_key((tx, ty)), [None] * 6)
        elif item_name == "torch":
            self.world.objects[(tx, ty)] = "L"
            # Same capture as the wall-mounted branch above, for the
            # free-standing case — see _placed_torch_seconds_remaining's
            # own comment in __init__. Safe to read _selected_slot here
            # too: the shared _remove_item_from_slot(self._selected_slot, 1)
            # call every branch in this elif-chain ends at (see further
            # down) hasn't run yet, so the torch being placed is still
            # sitting right there to check.
            secs = self._torch_tracked_seconds(self._selected_slot)
            if secs is not None:
                self._placed_torch_seconds_remaining[self._wkey((tx, ty))] = secs
        elif item_name == "fence":
            self.world.objects[(tx, ty)] = "F"
        elif item_name == "stone_fence":
            self.world.objects[(tx, ty)] = "Sf"
        elif item_name == "smooth_stone_fence":
            self.world.objects[(tx, ty)] = "Smf"
        elif item_name == "crimson_fence":
            self.world.objects[(tx, ty)] = "Nf"
        elif item_name == "fortress_fence":
            self.world.objects[(tx, ty)] = "Ff"
        elif item_name == "smooth_nether_fence":
            self.world.objects[(tx, ty)] = "Qf"
        elif item_name == "lever":
            # No state of its own to initialize — a lever doesn't store
            # anything; _interact_lever (triggered on click, same as a
            # door/chest) searches for the nearest iron door at the
            # moment it's used, rather than binding to one at place time.
            self.world.objects[(tx, ty)] = "Lv"
        elif item_name == "campfire":
            self.world.objects[(tx, ty)] = "K"
        elif item_name == "composter":
            self.world.objects[(tx, ty)] = "Co"
        elif item_name == "lectern":
            # Plain furniture lectern ("Le") -- solid decor, not a crafting station.
            self.world.objects[(tx, ty)] = "Le"
        elif item_name == "crimson_door":
            self.world.objects[(tx, ty)] = "Nd"
        elif item_name == "fortress_door":
            self.world.objects[(tx, ty)] = "Fd"
        elif item_name == "door":
            # Placed closed — RMB on it afterward toggles it exactly like
            # a dungeon-generated door (same "|"/"D" symbols, same
            # _toggle_door, nothing door-specific to wire up separately).
            self.world.objects[(tx, ty)] = "|"
        elif item_name == "dungeon_door":
            self.world.objects[(tx, ty)] = "Id"
        elif item_name == "bed":
            self.world.objects[(tx, ty)] = "Bd"
        elif item_name == "sign":
            self.world.objects[(tx, ty)] = "Sg"
        elif item_name == "cobweb":
            # One of the 4 flips, so a row of placed webs does not look stamped.
            self.world.objects[(tx, ty)] = random.choice(("Cw0", "Cw1", "Cw2", "Cw3"))
        elif item_name == "wood_floor":
            # Floors edit the base grid tile itself (world.rows), not the
            # objects dict — they ARE the ground, not something sitting
            # on top of it, same as how "N"/"O" already work for the
            # naturally-generated house/stronghold rooms.
            self.world.set_tile(tx, ty, "N")
            self._record_tile_edit(tx, ty, "N")
        elif item_name == "stone_floor":
            self.world.set_tile(tx, ty, "O")
            self._record_tile_edit(tx, ty, "O")
        elif item_name == "grass":
            self.world.set_tile(tx, ty, ".")
            self._record_tile_edit(tx, ty, ".")
        elif item_name == "sand":
            self.world.set_tile(tx, ty, "x")
            self._record_tile_edit(tx, ty, "x")
        elif item_name in nf_floors.CHAR_OF_ITEM:
            # Netherfall's own ground blocks: a real tile of their own, so they keep their look anywhere
            _ch = nf_floors.CHAR_OF_ITEM[item_name]
            self.world.set_tile(tx, ty, _ch)
            self._record_tile_edit(tx, ty, _ch)
        else:
            return

        self._remove_item_from_slot(self._selected_slot, 1)
        self.world.rebuild_blocked()
        self.sound.play_place()
        if self.player.start_placing():
            pass  # animation started; nothing else to do
        if item_name == "sign":
            # Opens AFTER rebuild_blocked()/play_place() above, not
            # instead of them — a freshly placed free-standing sign is
            # solid immediately (matches the wall-mount branch earlier
            # in this method, which doesn't need rebuild_blocked() at
            # all since a wall tile is already solid on its own).
            self._open_sign_editor((tx, ty), is_wall=False)

    def _place_rail_with_autotile(self, tx: int, ty: int):
        """
        Place a rail at (tx, ty) and re-tile it plus its 4 orthogonal
        neighbours so the connection art stays correct — same auto-tile
        logic used by the dungeon generator's mineshaft rails.

        Unlike the dungeon generator's random-walk rail placement, a
        deliberate 2x2 block placed here is allowed — that's the rail
        "crossing" shape (the circular corner art completing itself),
        and the player choosing to build it on purpose is exactly the
        sandbox-mode intent, unlike the generator accidentally producing
        the same shape with no straight runs attached.

        _rail_autotile only ever looks at a cell's 4 immediate orthogonal
        neighbours, so the candidate set it's checked against must
        include every existing rail in the world (not just the cells
        right next to the new one) — otherwise a neighbour that has its
        own further connection (e.g. extending a straight run) would get
        mis-tiled as an end cap.
        """
        from dungeonscraft.worldgen.dungeon_generator import _rail_autotile

        all_rails = {pos for pos, sym in self.world.objects.items() if sym in RAIL_SYMBOLS}
        all_rails.add((tx, ty))

        # Only the new cell and its direct neighbours can possibly change
        # shape from this single placement — re-tile just those.
        to_retile = {(tx, ty)}
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            npos = (tx + dx, ty + dy)
            if npos in all_rails:
                to_retile.add(npos)

        for (rx, ry) in to_retile:
            self.world.objects[(rx, ry)] = _rail_autotile(rx, ry, all_rails)

    # ── Chest inventory ───────────────────────────────────────────────────────

    # Which loot table each closed-chest symbol variant should roll from.
    _CHEST_LOOT_KIND = {"c": "house", "cm": "mineshaft", "cs": "stronghold", "ct": "treasure"}
    _CHEST_SYMBOLS = ("c", "C", "cm", "cs", "ct")

    def _chest_loot_kind(self, symbol: str) -> str:
        """Loot table of a chest symbol.  A stronghold-style chest inside a Netherfall FORTRESS rolls the
        fortress table (gold, coins, potions -- and no Cursed Skulls: those come from strongholds only)."""
        if symbol == "cs" and self.current_depth == DEPTH_NETHER:
            return "fortress"
        return self._CHEST_LOOT_KIND.get(symbol, "house")

    def _chest_key(self, tile: tuple[int, int]) -> tuple:
        """Stable cache key of the chest at LOCAL viewport `tile`: ("chest_inv", wx, wy, depth).

        This used to be ("chest_inv", local_tx, local_ty, depth).  Local coordinates only
        mean something until the next chunk transition re-centres the 3x3 viewport (see
        _wkey), so after walking one chunk a chest's contents were left behind on the old
        local tile and handed to whatever OTHER chest sat there now -- and, because the old
        dict was also never cleared by a new game, a brand-new world's village chests
        inherited the previous world's (usually already looted -> empty) contents.
        """
        wx, wy, depth = self._wkey(tile)
        return ("chest_inv", wx, wy, depth)

    def _bookshelf_key(self, tile: tuple[int, int]) -> tuple:
        """Stable cache key of the bookshelf at LOCAL viewport `tile`:
        ("bookshelf_inv", wx, wy, depth). Same world-key reasoning as _chest_key."""
        wx, wy, depth = self._wkey(tile)
        return ("bookshelf_inv", wx, wy, depth)

    def _bookshelf_seed(self, tile: tuple[int, int]) -> int:
        """A stable, cross-session seed for the shelf at `tile`."""
        wx, wy, depth = self._wkey(tile)
        world_seed = int(self.seed_manager.seed or 0)
        n = (world_seed * 0x9E3779B1) ^ (wx * 0x85EBCA6B) \
            ^ (wy * 0xC2B2AE35) ^ (depth * 0x27D4EB2F)
        return abs(n) & 0x7FFFFFFF

    def _fresh_bookshelf_books(self, tile: tuple[int, int]) -> list:
        """Natural stronghold shelves: 0..6 books, deterministic per world + tile.
        Player-placed shelves are pre-seeded with six empty slots instead."""
        rnd = random.Random(self._bookshelf_seed(tile))
        slots: list = [None] * 6
        for i in range(rnd.randint(0, 6)):
            slots[i] = ("book", 1)
        return slots

    def _bookshelf_slots_now(self, tile: tuple[int, int]) -> list:
        """The six slots of the shelf at `tile` as they are right now (cached, else the
        deterministic roll _open_bookshelf will seed)."""
        slots = self._bookshelf_inv_cache.get(self._bookshelf_key(tile))
        if slots is None:
            slots = self._fresh_bookshelf_books(tile)
        return list(slots)

    def _bookshelf_book_count(self, tile: tuple[int, int]) -> int:
        """How many books the shelf at `tile` should display right now."""
        return sum(1 for s in self._bookshelf_slots_now(tile) if s)

    def _bookshelf_book_mask(self, tile: tuple[int, int]) -> int:
        """Which slots of the shelf at `tile` hold a book (bit i = slot i, 0 = leftmost), so each
        book is drawn in the slot it was put in."""
        return sum(1 << i for i, s in enumerate(self._bookshelf_slots_now(tile)[:6]) if s)

    def _fresh_chest_loot(self, tile: tuple[int, int], loot_kind: str) -> list:
        """The untouched loot of the chest at local `tile`: deterministic per world seed + position."""
        from dungeonscraft.world.chest_loot import generate_chest_loot
        wx, wy, depth = self._wkey(tile)
        return generate_chest_loot(wx, wy, depth, loot_kind, world_seed=int(self.seed_manager.seed or 0))

    def _open_chest(self, tile: tuple[int, int]):
        """
        Open the chest at `tile`.
        - Temporarily flips symbol to 'C' (open sprite, universal across
          all three chest variants) while UI is showing.
        - _close_chest restores it back to whichever closed symbol it
          actually was ('c'/'cm'/'cs'), so a mineshaft or stronghold
          chest doesn't quietly turn into a plain house chest visually.
        - Loads or generates the chest's 27-slot inventory from
          _chest_inv_cache, using the loot table that matches which
          structure this specific chest was found in.
        """
        from dungeonscraft.world.chest_loot import generate_chest_loot, CHEST_SIZE

        self._chest_container = "chest"
        self.ui.chest_rows, self.ui.chest_cols = CHEST_ROWS, CHEST_COLS
        self.ui.chest_title = "Chest  (E to close)"

        original_symbol = self.world.objects.get(tile, "c")
        if original_symbol == "C":
            # Re-opening a chest that's already showing as open — either
            # someone (or a future second player — see the click-handler
            # comment) has it open right now and this just re-enters the
            # same state harmlessly, or this is a chest that got
            # persisted mid-open by an old save from before
            # _save_chunk_objects started correcting this (see there)
            # and got stuck. Either way "C" isn't a real closed variant
            # to remember — falling back to the common one self-heals
            # the stuck case the moment it's opened again, rather than
            # permanently forgetting it might have been a mineshaft/
            # stronghold chest right as we're trying to fix exactly
            # that kind of stuck state.
            original_symbol = "c"
        self._open_chest_symbol = original_symbol

        # Visual: show open-chest sprite while UI is active
        self.world.objects[tile] = "C"
        self.world.rebuild_blocked()
        self.sound.play_treasure()

        self._open_chest_tile = tile
        self._drag_wear = None

        cache_key = self._chest_key(tile)

        if cache_key in self._chest_inv_cache:
            self._chest_slots = list(self._chest_inv_cache[cache_key])
        else:
            self._chest_slots = self._fresh_chest_loot(
                tile, self._chest_loot_kind(original_symbol))

        self.chest_open = True
        self._close_inventory()   # returns craft-grid items / held drag first
        self.crafting_table_open = False
        self.anvil_open = False
        self.furnace_open = False

    def _open_bookshelf(self, tile: tuple[int, int]):
        """Open the bookshelf at `tile` as a 1x6 container (books only).

        Natural stronghold shelves lazily roll 0..6 books the first time they
        are opened; player-placed shelves were pre-seeded with six empty slots
        when placed, so they stay empty. The shelf's world sprite does not
        change while open (unlike a chest) — the UI dims the world anyway.
        """
        self._chest_container = "bookshelf"
        self.ui.chest_rows, self.ui.chest_cols = 1, 6
        self.ui.chest_title = "Bookshelf  (E to close)"
        self._open_chest_tile = tile
        self._open_chest_symbol = None
        self._drag_wear = None

        cache_key = self._bookshelf_key(tile)
        slots = self._bookshelf_inv_cache.get(cache_key)
        if slots is None:
            slots = self._fresh_bookshelf_books(tile)
        slots = self._normalize_bookshelf_slots(tile, slots)
        # Persist the normalized (one book per slot) layout right away so the
        # cached copy and what the shelf will spill on break agree.
        self._bookshelf_inv_cache[cache_key] = list(slots)
        self._chest_slots = list(slots)

        self.chest_open = True
        # No chest-opening fanfare here: a shelf is not treasure, and the
        # jingle made it feel like one even though it holds ordinary books.
        self._close_inventory()
        self.crafting_table_open = False
        self.anvil_open = False
        self.furnace_open = False

    def _chest_accepts(self, item_name: str) -> bool:
        """Whether a container slot may hold `item_name`: any item in a chest,
        books only on a bookshelf."""
        if self._chest_container == "bookshelf":
            return item_name == "book"
        return True

    def _chest_slot_cap(self, item_name: str) -> int:
        """How many of `item_name` one slot of the open container may hold.

        A chest uses the normal per-item stack limit; a bookshelf holds
        exactly ONE book per slot, because each slot is one visible book
        spine on the shelf (see structure_art.bookshelf_image)."""
        if self._chest_container == "bookshelf":
            return 1
        return crafting.stack_limit_for(item_name)

    def _normalize_bookshelf_slots(self, tile: tuple[int, int], slots: list) -> list:
        """Enforce one book per shelf slot, WITHOUT moving any book to another slot.

        A book stays exactly where it was put (a lone book in the middle slot stays in the
        middle, also after the shelf is closed and reopened). Only shelves written before the
        per-slot cap existed (older saves, or a cache filled by the previous build) may hold a
        whole book stack in a single slot: its first book keeps that slot, and the extras go to
        the nearest free slots; anything that no longer fits spills onto the ground at the shelf
        so nothing is lost.
        """
        normalized: list = [None] * 6
        extras: list = []
        for i, slot in enumerate(list(slots)[:6]):
            if not slot:
                continue
            name, count = slot[0], int(slot[1])
            wear = slot[2] if len(slot) > 2 else None
            single = (name, 1, wear) if wear is not None else (name, 1)
            normalized[i] = single
            extras.extend((i, single) for _ in range(max(1, count) - 1))
        leftover: list = []
        for origin, single in extras:
            free = [j for j in range(6) if normalized[j] is None]
            if not free:
                leftover.append(single)
                continue
            normalized[min(free, key=lambda j: (abs(j - origin), j))] = single
        if leftover:
            ts = self.tile_size
            cx = tile[0] * ts + ts // 2
            cy = tile[1] * ts + ts // 2
            for item in leftover:
                self._spawn_item_drop(item[0], 1, cx, cy)
        return normalized

    def _close_chest(self):
        """
        Close the chest UI and persist its contents to cache.
        Restores the tile symbol back to whichever closed variant it
        actually was ('c'/'cm'/'cs') so it can be reopened looking
        exactly as it did before, not always reset to a plain chest.
        Any dragged item is returned to the player inventory.
        """
        if self._dragging is not None:
            self._return_worn_item(self._dragging[0], self._dragging[1], self._drag_wear)
            self._dragging = None
            self._drag_src = None
            self._drag_src_area = None
        self._drag_wear = None

        # Persist chest / bookshelf contents to the right cache
        if self._open_chest_tile is not None:
            if self._chest_container == "bookshelf":
                self._bookshelf_inv_cache[self._bookshelf_key(self._open_chest_tile)] = \
                    list(self._chest_slots)
            else:
                self._chest_inv_cache[self._chest_key(self._open_chest_tile)] = list(self._chest_slots)

                # Restore closed-chest sprite so it is interactable again
                if self._open_chest_tile in self.world.objects:
                    self.world.objects[self._open_chest_tile] = getattr(self, "_open_chest_symbol", "c") or "c"
                    self.world.rebuild_blocked()

        self.chest_open = False
        self._chest_container = "chest"
        self._open_chest_tile = None
        self._open_chest_symbol = None
        self._chest_slots = []
        # ── Autosave on chest close ──────────────────────────────────
        # Same reasoning as _close_furnace above — don't make whatever
        # just got moved in/out wait for the next periodic tick.
        self.save_manager.autosave(self, reason="chest close")

    def _tile_is_occupied(self, tile: tuple[int, int]) -> bool:
        """
        True if the player's hitbox or any live monster's hitbox
        currently overlaps the given tile's pixel rect. Used before
        closing a door (see _toggle_door) so an entity standing in a
        doorway can't be sealed inside a tile that's about to become
        solid — normal movement collision only ever PREVENTS entering a
        solid tile, it has no mechanism to evict something already
        standing in one, so this has to be caught here, before the
        symbol flips, rather than after.
        """
        tx, ty = tile
        rect = pygame.Rect(tx * self.tile_size, ty * self.tile_size,
                            self.tile_size, self.tile_size)
        if self.player is not None and rect.colliderect(self.player.rect):
            return True
        for m in self.monsters:
            if rect.colliderect(m.rect):
                return True
        for s in self.sheep:
            if rect.colliderect(s.rect):
                return True
        return False

    def _toggle_door(self, tile: tuple[int, int]):
        """
        Open or close the door at `tile` — no key needed, just RMB while
        the cursor is over it (same trigger as chests). Doors persist
        their open/closed state through _chunk_obj_cache automatically,
        since that's just the object symbol at this tile like any other.
        Wood door: "|" = closed (solid), "D" = open (walkable).  Castle door: "Cd" / "Cdo", same
        rules (see world/doors.py for the closed -> open table every door-aware system shares).
        Dungeon door (iron bars): "Id" = closed (solid), "Io" = open.

        Iron doors are also reachable from _interact_lever below — a
        lever finds the nearest one and calls this exact same function,
        so both interaction paths share one source of truth for what
        "toggled" actually means. That matters here specifically: a
        lever can close an iron door from a distance, so the player
        might not be standing right next to it (or even looking at it)
        when the close happens — the occupancy check below is what
        makes that safe regardless of which path triggered the close.

        CLOSING is refused outright (door stays as it was, no sound)
        if the player or a monster is currently standing in the
        doorway — see _tile_is_occupied. OPENING is never gated: a
        tile going from solid to walkable can never trap anything, so
        there's nothing to guard against on that side.
        """
        symbol = self.world.objects.get(tile)
        if symbol in door_symbols.CLOSED_DOORS:
            for t in door_symbols.pair_tiles(self.world.objects, tile):     # a double door opens as one
                self.world.objects[t] = door_symbols.OPEN_OF[symbol]
        elif symbol in door_symbols.OPEN_DOORS:
            pair = door_symbols.pair_tiles(self.world.objects, tile)
            if any(self._tile_is_occupied(t) for t in pair):
                return
            for t in pair:
                self.world.objects[t] = door_symbols.CLOSED_OF[symbol]
        elif symbol == "Id":
            self.world.objects[tile] = "Io"
        elif symbol == "Io":
            if self._tile_is_occupied(tile):
                return
            self.world.objects[tile] = "Id"
        else:
            return
        self.world.rebuild_blocked()
        ts = self.tile_size
        self.sound.play_at("door", (tile[0] + 0.5) * ts, (tile[1] + 0.5) * ts)

    # Radius (in tiles, Chebyshev/"king-move" distance) a lever searches
    # for the nearest iron dungeon door. Wide enough to cover "lever
    # mounted on the wall beside a door" and "lever a step or two away",
    # narrow enough that unrelated doors elsewhere in a room don't
    # accidentally answer to it.
    LEVER_DOOR_SEARCH_RADIUS = 3

    def _interact_lever(self, lever_tile: tuple[int, int]):
        """
        Find the nearest iron dungeon door ("Id"/"Io") within
        LEVER_DOOR_SEARCH_RADIUS tiles of the lever and toggle it via the
        exact same _toggle_door used for direct door interaction. Iron
        doors no longer respond to being clicked directly (see the click
        dispatch in run()) — this is the only way to open one now,
        matching the brief: "iron doors use lever no more just click on
        them like other door."

        Nearest by real Euclidean distance, with (dx, dy) as a
        deterministic tie-breaker if two doors are exactly equidistant —
        same "don't let scan order silently pick a winner" principle the
        mouse-tile interaction lookup above already follows.

        The lever's own handle visually flips on EVERY click, whether or
        not a door was actually found in range — same as real Minecraft,
        where a lever flips regardless of whether anything is wired to
        it. See _lever_frame() for how this state becomes a frame index.
        """
        wtile = self._wkey(lever_tile)
        self._lever_is_on[wtile] = not self._lever_is_on.get(wtile, False)
        self._lever_toggle_time[wtile] = self._playtime

        lx, ly = lever_tile
        best_tile = None
        best_dist_sq = None
        r = self.LEVER_DOOR_SEARCH_RADIUS
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if dx == 0 and dy == 0:
                    continue
                tile = (lx + dx, ly + dy)
                symbol = self.world.objects.get(tile)
                if symbol not in ("Id", "Io"):
                    continue
                dist_sq = dx * dx + dy * dy
                if (best_dist_sq is None or dist_sq < best_dist_sq or
                        (dist_sq == best_dist_sq and tile < best_tile)):
                    best_dist_sq = dist_sq
                    best_tile = tile

        if best_tile is not None:
            self._toggle_door(best_tile)
        # No door in range — lever click does nothing (no sound, no
        # feedback beyond whatever the caller already shows), same as
        # clicking a lever in real Minecraft with nothing wired to it.

    def _monster_too_close_to_sleep(self) -> bool:
        """True if any live (non-dying) monster is within
        SLEEP_MONSTER_SAFE_RADIUS_TILES of the player right now — the
        "there are monsters nearby" gate for _interact_bed. Distance is
        measured from the PLAYER, not the bed tile: by the time this
        runs the player is already standing on/at the bed (RMB requires
        being adjacent to interact with it at all — see the caller's
        target_symbol resolution), so the two are close enough that
        checking either gives the same practical answer, and the player
        position is what's already on hand here without needing to
        convert bed_tile's local tile coords into world pixels first.
        Same distance idiom as the existing sheep-sound check elsewhere
        in this file (math.hypot in pixels, divided down to tiles) rather
        than a raw pixel-squared comparison, so this reads in the same
        units as SLEEP_MONSTER_SAFE_RADIUS_TILES instead of some
        tile-size-dependent pixel constant.

        Dying monsters (see Monster.is_dying) are excluded — a corpse
        mid-death-animation isn't a threat, same reasoning as the
        entity_rects collision filter and _tile_is_occupied elsewhere in
        this file. Sheep are never a threat and were never in scope for
        this check to begin with, so self.sheep isn't touched here."""
        px, py = self.player.rect.center
        radius_px = self.SLEEP_MONSTER_SAFE_RADIUS_TILES * self.tile_size
        for m in self.monsters:
            # A peaceful elf (see Monster.is_hostile) is no more of a threat
            # than a sheep; it only counts once something has angered it.
            if m.is_dying() or not m.is_hostile:
                continue
            if math.hypot(m.rect.centerx - px, m.rect.centery - py) <= radius_px:
                return True
        return False

    def _interact_bed(self, bed_tile: tuple[int, int]):
        """
        RMB on a placed bed, called only when NOT already sleeping —
        the event dispatch now short-circuits straight to
        _handle_sleep_click() on any RMB at all while sleeping, before target_symbol
        resolution even runs, since requiring the click to land
        precisely on "Bd" meant clicking exactly on the player's own
        sprite, which visually covers almost the whole bed tile once
        sleeping (see SLEEP_DRAW_Y_OFFSET_RATIO in player.py). The
        sleeping check below is dead code today because of that (kept
        as a defensive fallback, not the live path — don't rely on it
        being reached), not a second route to the same place.

        Works at ANY depth, including the dungeons: dungeon chunks are
        actually deterministically seeded from (chunk_x, chunk_y,
        depth) and your changes there persist via chunk_obj_cache
        exactly like the overworld (see world_state.get_chunk /
        save_manager's documented save fields) — there's no
        "regenerates differently each visit" issue that would make a
        dungeon spawn point meaningless, that was a wrong assumption in
        an earlier version of this feature.

        Blocked outright if a live monster is within
        SLEEP_MONSTER_SAFE_RADIUS_TILES of the player (see
        _monster_too_close_to_sleep) — same "there are monsters
        nearby" rule as vanilla Minecraft. That check happens first,
        before anything below; if it fires, nothing else in this
        method runs at all this call, not even the respawn point.

        Otherwise, always sets the bed as the respawn point (see
        respawn_after_death / _respawn_at_world_tile) AND always enters
        the resting pose (see _enter_sleep) — the two are no longer
        conditional on each other or on time of day. What DOES depend
        on time of day is what resting actually does once you're in
        it: whether it's currently night is checked WITHOUT the
        is_underground override, deliberately — that override exists
        for the LIGHTING system (night_alpha), which needs "always
        render it dark down here" regardless of the clock, but that's
        a different question from "is it actually night right now" on
        the one shared clock the whole world runs on. Being underground
        doesn't change what time it is; it just means you can't see
        the sky to tell. So the transition follows the real clock at
        any depth: if it's genuinely night, resting fast-forwards to
        morning same as before; if it's genuinely day (including in a
        dungeon at daytime hours), it's purely
        Player._tick_bed_rest_heal's accelerated HP-for-hunger
        recovery, no time skip. Either way you're locked in the pose
        until you RMB again to get up.
        """
        if self.player.sleeping:
            self._wake_up()
            return

        if self.villages.bed_occupied(bed_tile):
            # An elf villager is already tucked up in it.
            self._save_toast_text = "This bed is occupied"
            self._save_toast_timer = 2.0
            return

        if self._monster_too_close_to_sleep():
            # Blocks sleep entirely — no spawn point set, no
            # _enter_sleep, nothing else below runs. Matches vanilla:
            # a monster nearby refuses the whole interaction rather
            # than letting you lie down and only skipping the time
            # skip, and it doesn't quietly set the respawn point
            # either — that's part of "resting", not a separate step.
            self._save_toast_text = "You may not rest now, there are monsters nearby"
            self._save_toast_timer = 2.0
            return

        wx, wy = self._local_to_world(*bed_tile)
        self.player_spawn_point = (wx, wy, self.current_depth)
        self._save_toast_text = "Spawn point set"
        self._save_toast_timer = 2.0

        is_night_now = DayNightClock.is_night(self._playtime)
        self._enter_sleep(bed_tile, start_time_skip=is_night_now)

    def _respawn_at_world_tile(self, wx: int, wy: int, depth: int):
        """
        Reposition the player at an exact stable-world tile at a given
        depth — the bed-respawn equivalent of what save-loading does
        to restore your exact saved position (see
        save_manager._deserialise_into's Step 3), reusing the SAME two
        lower-level viewport loaders it uses: _init_world's
        spawn_world_tile path for the overworld (unchanged, still
        handles its own drop-position bookkeeping — see that
        function's docstring), _load_dungeon_at_tile for dungeon
        depths, which places the player at an exact tile directly with
        no stair search, exactly what a bed needs and exactly what
        save-loading already relies on for the same reason.

        Called from respawn_after_death when self.player_spawn_point
        is set. Only the dungeon branch is new code here — the
        overworld case is just delegated straight to _init_world,
        unchanged, since that path already does everything correctly
        and there's no reason to duplicate it.
        """
        if depth == DEPTH_OVERWORLD:
            self._init_world(spawn_world_tile=(wx, wy))
            return

        # Died on this same dungeon depth: the death loot is lying here in the
        # OLD viewport's coordinates, so re-anchor it around the rebuilt
        # viewport (the overworld path does this inside _init_world).
        drops_snapshot = (self._snapshot_drop_world_positions(depth)
                          if self.current_depth == depth else None)
        IW = CHUNK_W - 2
        IH = CHUNK_H - 2
        self._cx = wx // IW
        self._cy = wy // IH
        self.current_depth = depth
        self.wall_type = wall_type_for_depth(depth)
        self.world_state.update_player_pos(wx, wy, depth)
        self._load_dungeon_at_tile(depth=depth, tile_lx=wx % IW, tile_ly=wy % IH)
        if drops_snapshot is not None:
            self._restore_drop_local_positions(drops_snapshot)
        # _load_dungeon_at_tile's own built-in safety net only walks
        # off actual WALL tiles ("#" in the row grid) — it has no idea
        # about blocking OBJECTS like a bed, which live in a separate
        # dict, so without this a bed respawn would land the player
        # right back on the bed's own solid tile. Same helper
        # _init_world's overworld path already relies on for the exact
        # same reason.
        self._nudge_player_off_blocked_tile()
        self._sync_player_world_pos()

    def _enter_sleep(self, bed_tile: tuple[int, int], start_time_skip: bool):
        """Teleport the player onto the bed's own center tile and lock
        them into the lying-down pose (see Player.update's sleeping
        branch) — this part happens either way. start_time_skip
        additionally kicks off the smooth night->morning fast-forward
        (see _tick_sleep_transition) when True; when False (daytime
        rest), there's no time skip at all — just the pose, and
        Player._tick_bed_rest_heal quietly doing its accelerated
        HP-for-hunger recovery for as long as the player stays put.
        Only ever called from _interact_bed, once the player isn't
        already sleeping."""
        tx, ty = bed_tile
        ts = self.tile_size
        self.player.rect.center = (tx * ts + ts // 2, ty * ts + ts // 2)
        self.player.pos.update(self.player.rect.topleft)
        self.player.sleeping = True
        self.player.direction = "down"
        self.player._anim_i = 0

        if start_time_skip:
            # A whole night in the village's beds makes you a familiar face there.
            self.villages.on_player_slept(bed_tile)
            self._sleep_transition_start_playtime = self._playtime
            self._sleep_transition_target_playtime = DayNightClock.skip_to_morning(self._playtime)
            self._sleep_transition_t = 0.0
            self._sleep_transition_active = True

    def _tick_sleep_transition(self, dt: float):
        """Advance the night->morning fast-forward — call once per
        frame, unconditionally (no-ops immediately when no transition
        is running). Overwrites _playtime with the interpolated value
        for this frame; the ordinary `self._playtime += dt` earlier in
        the main loop still runs first, but gets fully replaced here
        rather than compounded with it, so this is the single source
        of truth for _playtime on any frame it's active. See
        _enter_sleep's docstring for why a smooth ramp instead of an
        instant jump matters beyond just looking nicer."""
        if not self._sleep_transition_active:
            return
        self._sleep_transition_t += dt
        frac = min(1.0, self._sleep_transition_t / self.SLEEP_TRANSITION_REAL_SECONDS)
        span = self._sleep_transition_target_playtime - self._sleep_transition_start_playtime
        self._playtime = self._sleep_transition_start_playtime + span * frac
        if frac >= 1.0:
            self._sleep_transition_active = False

    def _handle_sleep_click(self):
        """What an RMB click while sleeping actually does — called
        from the interact dispatch instead of _wake_up() directly,
        since it's one of two different things depending on timing:
        while the night is still fast-forwarding, the click SKIPS
        straight to morning instead of waking up (an escape hatch for
        anyone who doesn't want to sit through the animation — see
        _tick_sleep_transition); once the transition's already done,
        the same click instead wakes the player up (see _wake_up).
        Either way the player stays locked in place until they've
        explicitly done both — skip-if-transitioning, then wake-once-
        it's-day — so waking up is never accidentally instant on the
        very click that only meant to skip the animation."""
        if self._sleep_transition_active:
            self._playtime = self._sleep_transition_target_playtime
            self._sleep_transition_active = False
        else:
            self._wake_up()

    def _wake_up(self):
        """Exit the sleeping state — called from _handle_sleep_click
        once the night->morning transition has finished. The nudge-
        off-blocked-tile reuse below is the same helper _init_world
        uses for bed respawn — the player's rect is currently centered
        exactly on the bed's own solid tile (see _enter_sleep), so
        this steps them onto the nearest open tile rather than leaving
        them statically overlapping it until they next try to move."""
        self.player.sleeping = False
        self._nudge_player_off_blocked_tile()

    # How long the middle/transition frame holds before settling to the
    # new resting position. Short and snappy, like a real mechanical
    # switch — not a slow animated loop.
    LEVER_TRANSITION_SECONDS = 0.15

    def _lever_frame(self, pos: tuple[int, int]) -> int:
        """
        Which of the 3 uploaded lever frames to show at this position:
        0 = handle left (off, resting), 1 = transition (mid-flip),
        2 = handle right (on, resting). A lever that's never been
        clicked has no entry in _lever_toggle_time at all and simply
        rests at frame 0 — matching a freshly placed lever always
        starting in the "off" position.
        """
        wpos = self._wkey(pos)
        is_on = self._lever_is_on.get(wpos, False)
        toggle_t = self._lever_toggle_time.get(wpos)
        if toggle_t is not None and (self._playtime - toggle_t) < self.LEVER_TRANSITION_SECONDS:
            return 1
        return 2 if is_on else 0

    # How long one ring's swing animation plays. A bell can't be re-rung
    # while it is still swinging (so holding the attack button doesn't
    # stack a dozen overlapping ~3 s sounds).
    BELL_RING_SECONDS = 1.62   # 18 frames: the swing ends on a centre frame
    BELL_FRAME_SECONDS = 0.09

    def _bell_frame(self, pos: tuple[int, int]) -> int:
        """Which of the 4 bell frames (animation/bell/bell1..4.png) to show.
        bell2 and bell4 are the CENTRED bell (identical to the tiles1 sprite),
        bell1 is swung left and bell3 right, so the bell rests on index 1 and
        a ring cycles left -> centre -> right -> centre."""
        t0 = self._bell_ring_time.get(self._wkey(pos))
        if t0 is None:
            return 1
        elapsed = self._playtime - t0
        if elapsed < 0 or elapsed >= self.BELL_RING_SECONDS:
            return 1
        return int(elapsed / self.BELL_FRAME_SECONDS) % 4

    def _ring_bell(self, bell_tile: tuple[int, int]):
        """Ring the wall-mounted bell at `bell_tile` (RMB on it, or a hit
        that isn't a pickaxe). Starts the swing animation and hands the
        rest -- sound, village alarm, glowing monsters -- to
        VillageManager.ring_bell."""
        wkey = self._wkey(bell_tile)
        last = self._bell_ring_time.get(wkey)
        if last is not None and 0 <= self._playtime - last < self.BELL_RING_SECONDS:
            return                        # still swinging
        self._bell_ring_time[wkey] = self._playtime
        self.villages.ring_bell(bell_tile)

    def _furnace_render_symbol(self, tx: int, ty: int, symbol: str) -> str | None:
        """
        world_map.py's symbol_override_fn — swaps the idle furnace sprite
        ("Fu") for the burning variant ("Fu_burning") whenever that
        furnace currently has fuel actively burning (fuel_t > 0), exactly
        the same "is this furnace lit right now" signal _tick_furnaces
        itself uses. Returns None (render normally) for every other
        symbol, or for a furnace with no fuel burning.
        """
        if symbol in wheat_look.FIELD and self.world is not None:
            # 3rd-stage / ripe wheat joins up with neighbouring wheat (autotiling, see wheat_look.py)
            return wheat_look.variant_for(self.world.objects, tx, ty)
        if symbol == "Bk":
            # Generate "Bk#<seed>#<count>#<slot mask>" so the shelf shows its contents, each
            # book in the slot it sits in. Natural shelves have no cache entry yet: they use
            # the same deterministic roll _open_bookshelf would create.
            seed = self._bookshelf_seed((tx, ty))
            return (f"Bk#{seed}#{self._bookshelf_book_count((tx, ty))}"
                    f"#{self._bookshelf_book_mask((tx, ty))}")
        if symbol != "Fu":
            return None
        state = self._furnace_state.get(self._wkey((tx, ty)))
        if state is not None and state["fuel_t"] > 0:
            return "Fu_burning"
        return None

    # ── Furnace smelting ─────────────────────────────────────────────────

    def _new_furnace_state(self, kind: str = "furnace") -> dict:
        """Fresh state for a furnace (or, with kind="cauldron", a cauldron —
        it reuses the exact same state dict, tick loop, UI screen and
        save format as the furnace, with one extra "bottles" slot, so
        smelting and brewing share all the plumbing).
        """
        extra = {"kind": "cauldron", "bottles": None} if kind == "cauldron" else {}
        return {
            **extra,
            "input": None,       # (item_name, count) | None — ore/log to smelt
            "fuel": None,        # (item_name, count) | None — coal/charcoal/log
            "output": None,      # (item_name, count) | None — smelted result
            "smelt_t": 0.0,      # seconds progressed on the CURRENT item — see
                                 # _tick_furnaces' own docstring for why this
                                 # resets whenever smelt_item (below) changes
            "smelt_item": None,  # item_name smelt_t's progress belongs to, or
                                 # None — compared each tick against the input
                                 # slot's current item to decide whether that
                                 # progress is still valid or needs resetting
            "fuel_t": 0.0,       # seconds of burn time remaining from current fuel
        }

    def _open_furnace(self, tile: tuple[int, int]):
        """Open the furnace UI at `tile`. Smelting keeps progressing even
        while the UI is closed — opening just shows the current state."""
        wtile = self._wkey(tile)
        want = "cauldron" if self.world.objects.get(tile) == "Ck" else "furnace"
        have = self._furnace_state.get(wtile)
        if have is None or have.get("kind", "furnace") != want:
            self._furnace_state[wtile] = self._new_furnace_state(want)
        self._open_furnace_tile = tile
        self.furnace_open = True
        self._close_inventory()   # returns craft-grid items / held drag first
        self.chest_open = False
        self.crafting_table_open = False
        self.anvil_open = False

    def _close_furnace(self):
        """Close the furnace UI. Smelting keeps running in the background —
        nothing to persist here beyond what's already in _furnace_state."""
        if self._dragging is not None:
            self._add_item(self._dragging[0], self._dragging[1])
            self._dragging = None
            self._drag_src = None
            self._drag_src_area = None
        self.furnace_open = False
        self._open_furnace_tile = None
        # ── Autosave on furnace close ────────────────────────────────
        # Whatever fuel/input/output just changed shouldn't have to wait
        # for the next periodic tick to reach disk — closing the UI is
        # the natural "I'm done with this for now" moment.
        self.save_manager.autosave(self, reason="furnace close")

    def _open_sign_editor(self, tile: tuple[int, int], is_wall: bool, read_only: bool = False):
        """
        Open the sign text editor for the sign at `tile` — called both
        right after placing a brand-new sign (see _place_block) AND when
        RMB-ing an already-placed one (see _interact_sign). Either way
        this is the ONE place that populates _sign_edit_lines, so both
        entry points end up looking identical to the player.

        Loads whatever text is already saved for this sign (empty for a
        brand-new one — see _sign_text's own docstring on why a fresh
        sign has no entry at all rather than a pre-seeded blank one),
        padded/truncated to exactly SIGN_MAX_LINES lines so the editor
        always has a fixed number of lines to move the cursor between,
        regardless of whether this sign was ever given fewer lines
        before. Always starts the cursor on line 0 — simplest, most
        predictable behavior, and matches how re-opening a sign in
        Minecraft doesn't try to guess where you left off last time.
        """
        wkey = self._wkey(tile)
        existing = list(self._sign_text.get(wkey, []))
        # Pad with empty lines up to the fixed line count, or truncate
        # down to it — either way _sign_edit_lines always has EXACTLY
        # SIGN_MAX_LINES entries while the editor is open, so every
        # other piece of the editor (drawing, cursor movement, save)
        # can assume that length without re-checking it every time.
        while len(existing) < self.SIGN_MAX_LINES:
            existing.append("")
        existing = existing[: self.SIGN_MAX_LINES]

        self._sign_edit_lines = existing
        self._sign_edit_active_line = 0
        self._editing_sign_tile = tile
        self._editing_sign_is_wall = is_wall
        self._sign_readonly = read_only
        self.sign_editor_open = True

        # Mutual exclusion with every other modal — same pattern as
        # _open_chest/_open_furnace/_open_crafting_table, and for the
        # same reason: only one panel should ever be capturing
        # mouse/keyboard input at a time. _close_inventory() (not just
        # flipping inventory_open=False) so a dragged item or basic
        # craft-grid contents get returned properly, same as those
        # other _open_* methods already do.
        self._close_inventory()
        self.chest_open = False
        self.crafting_table_open = False
        self.anvil_open = False
        self.furnace_open = False

    def _close_sign_editor(self, save: bool = True):
        """
        Close the sign editor. Unlike chest/furnace (which have a
        concept of "return whatever's being dragged"), a sign editor has
        no drag state to return — closing it just means committing
        whatever text is currently typed, which is what `save=True`
        (the default, used by every real close path — E, ESC, clicking
        away) does. `save=False` exists only for _hit_breakable_objects
        to call when the sign being edited gets broken out from under
        the player mid-edit (see there) — in that case there's nothing
        left to write the text back onto, so committing would silently
        resurrect a _sign_text entry for a sign that no longer exists.

        A sign whose every line is blank after editing has its
        _sign_text entry REMOVED entirely rather than stored as a list
        of empty strings — same "absent means default/empty" pattern
        _sign_text's own docstring already establishes, and it means a
        sign nobody ever actually wrote on doesn't cost a dict entry or
        need special-casing everywhere text gets read back out.
        """
        if save and not self._sign_readonly and self._editing_sign_tile is not None:
            wkey = self._wkey(self._editing_sign_tile)
            # Trim trailing whitespace per line (typed spaces at the end
            # of a line the player didn't mean to keep), but preserve
            # intentional blank lines in the MIDDLE of a sign — e.g.
            # line 1 text, line 2 blank, line 3 text is a real, common
            # layout choice, not something to collapse away.
            trimmed = [ln.rstrip() for ln in self._sign_edit_lines]
            if any(ln for ln in trimmed):
                self._sign_text[wkey] = trimmed
            else:
                self._sign_text.pop(wkey, None)
            self.save_manager.autosave(self, reason="sign edit")

        self.sign_editor_open = False
        self._sign_readonly = False
        self._editing_sign_tile = None
        self._editing_sign_is_wall = False
        self._sign_edit_lines = []
        self._sign_edit_active_line = 0

    def _interact_sign(self, tile: tuple[int, int]):
        """
        RMB on an already-placed sign (either variant — see the
        target_symbol dispatch in the main loop, which already resolves
        BOTH "Sg" in world.objects and "Sw" in world.wall_torches down
        to this one call before it ever gets here) — reopens the editor
        with whatever text is currently saved, exactly like real
        Minecraft letting you re-edit a sign at any time (this
        implementation deliberately has no waxing/locking mechanic, so
        there's no "can't edit anymore" state to check here at all).
        """
        is_wall = tile in self.world.wall_torches
        # A sign that already carries confirmed text is READ-ONLY: it opens
        # so you can read it, but can't be edited. To change it, break it and
        # place a new sign. A sign nobody wrote on yet stays editable.
        written = bool(self._sign_text.get(self._wkey(tile)))
        self._open_sign_editor(tile, is_wall=is_wall, read_only=written)

    def _sign_editor_line_at(self, mouse_pos: tuple[int, int]) -> int | None:
        """Which sign-editor line (0-indexed) `mouse_pos` falls inside,
        or None if it's outside all of them — used by the
        MOUSEBUTTONDOWN handler above to let a click jump straight to a
        line. Rects are recomputed here from scratch rather than cached,
        matching how every other panel's *_rects() helper in ui.py
        already recomputes on demand instead of caching."""
        sw, sh = self.screen.get_width(), self.screen.get_height()
        layout = self._sign_editor_layout(sw, sh)
        for i, r in enumerate(layout["line_rects"]):
            if r.collidepoint(mouse_pos):
                return i
        return None

    def _sign_editor_layout(self, sw: int, sh: int) -> dict:
        """
        Shared layout math between _sign_editor_line_at (hit-testing)
        and _draw_sign_editor (actual drawing) — kept in exactly one
        place so a future tweak can't make clicking a line and drawing
        that line disagree about where it is.

        Returns the board rect and one click/cursor-anchor rect per
        text line — a plain wide board (no post beneath it), at a size
        where 4 lines of real text are actually legible, which is the
        entire point of Minecraft's own "magnified view of the sign"
        editor this is modeled on.
        """
        # Board width clamps to the screen so this never overflows on a
        # narrow window (e.g. a portrait/mobile-shaped viewport) — 420
        # was a fixed value that overflowed both edges below ~440px
        # wide, an actual bug this project's own mobile client could
        # hit. Height scales down proportionally with it so the board
        # doesn't end up a long thin strip on very narrow screens, and
        # both keep a sensible floor so text stays legible.
        board_w = max(260, min(420, sw - 40))
        board_h = max(200, int(board_w * 260 / 420))
        board_x = sw // 2 - board_w // 2
        board_y = sh // 2 - board_h // 2          # just the board, centred on screen
        board = pygame.Rect(board_x, board_y, board_w, board_h)

        # Lines sit inside the board with even margins top/bottom, no
        # per-line box — a real sign's text is just ink on the board,
        # not four separate stacked fields.
        margin_top = 36
        margin_bottom = 30
        usable_h = board_h - margin_top - margin_bottom
        line_h = usable_h // self.SIGN_MAX_LINES
        line_rects = []
        for i in range(self.SIGN_MAX_LINES):
            ly = board_y + margin_top + i * line_h
            line_rects.append(pygame.Rect(board_x + 24, ly, board_w - 48, line_h))

        return {"board": board, "line_rects": line_rects}

    def _draw_sign_editor(self, sw: int, sh: int):
        """
        Draw the sign text editor as one magnified sign board — the
        wiki's own description of the real Minecraft editor is "an
        editor interface resembling a magnified view of the sign", and
        the previous version of this method (a bordered dialog box with
        four separately-boxed, individually-highlighted text fields and
        a title bar reading "Edit Sign") looked like a generic settings
        panel instead, which is what prompted this rewrite. This version
        instead draws a single wide board (no post under it) with the four lines
        of text sitting directly on the board's wood grain, no boxes
        around them, only the active line getting a plain underline
        rather than a filled highlight rectangle.

        Colors are sampled directly from the actual "Sg" sprite pixels
        in DungeonsCraft_Tiles1.png (fill ~(181,122,80), outline
        ~(87,44,29), highlight ~(196,151,118)) rather than an
        approximate "brown" guess, so the editor's wood tone genuinely
        matches the in-world object rather than merely being
        brown-ish. Text is dark brown/near-black directly on the tan
        board, matching how real sign text reads dark-on-light rather
        than the previous version's light-on-dark scheme (which had no
        real-sign basis at all).

        Still a separate draw method from the big self.ui.draw(...)
        call in _draw_frame — see this method's own history for why a
        sign editor's state doesn't fit that call's shape.
        """
        overlay = pygame.Surface((sw, sh), pygame.SRCALPHA)
        overlay.fill((0, 0, 0, 140))   # lighter than the old 180 — the
        self.screen.blit(overlay, (0, 0))  # board itself now carries
                                            # most of the visual weight,
                                            # so the dim doesn't need to
                                            # do as much of the work

        layout = self._sign_editor_layout(sw, sh)
        board, line_rects = layout["board"], layout["line_rects"]

        # Wood palette sampled from the real sprite (see docstring) —
        # not a UI-panel palette, an actual wood palette.
        FILL      = (181, 122, 80)
        FILL_DARK = (154, 103, 68)    # subtle bottom-half shading, same
                                      # idea as the sprite's own darker
                                      # lower band
        OUTLINE   = (87, 44, 29)
        HIGHLIGHT = (196, 151, 118)
        TEXT_COLOR   = (58, 32, 20)
        TEXT_MUTED   = (120, 84, 60)  # inactive-line placeholder tint,
                                      # still readable as "board", not
                                      # "empty UI field"

        # Board: flat fill, a lighter band along the top edge (matches
        # the sprite's own highlight strip) and a much thinner shadow
        # band right at the BOTTOM edge only (not a third of the board
        # — an earlier version shaded the whole lower third and it read
        # as a visual glitch/stain cutting across the text rather than
        # subtle wood shading). Single clean outline — no rounded UI
        # corners, signs are rectangular.
        pygame.draw.rect(self.screen, FILL, board)
        top_band = pygame.Rect(board.x, board.y, board.width, 8)
        pygame.draw.rect(self.screen, HIGHLIGHT, top_band)
        bottom_band = pygame.Rect(board.x, board.bottom - 8, board.width, 8)
        pygame.draw.rect(self.screen, FILL_DARK, bottom_band)
        pygame.draw.rect(self.screen, OUTLINE, board, 4)

        font = self.ui.font
        cursor_visible = int(self._playtime * 2) % 2 == 0   # ~0.5s blink,
                                                             # driven by
                                                             # _playtime
                                                             # like every
                                                             # other
                                                             # anim_t use
                                                             # in this file

        for i, rect in enumerate(line_rects):
            active = (i == self._sign_edit_active_line) and not self._sign_readonly
            text = self._sign_edit_lines[i]

            if active:
                # Underline instead of a filled box — a cursor caret is
                # already part of the text itself below; the
                # underline's only job is showing WHICH line that caret
                # belongs to, not re-highlighting the whole line like a
                # form field.
                underline_y = rect.y + rect.height - 4
                pygame.draw.line(self.screen, OUTLINE,
                                  (rect.x, underline_y), (rect.right, underline_y), 2)
                if cursor_visible:
                    text = text + "|"
                color = TEXT_COLOR
            else:
                # Every INACTIVE line — blank or not — gets a faint dot
                # marker at its left edge, vertically centered. This is
                # the one piece of "chrome" this design keeps: without
                # it, an intentionally blank middle line (e.g. line 2
                # left empty to space out lines 1 and 3) is completely
                # invisible and looks like a layout mistake rather than
                # a deliberate blank — the dot makes "there is a line
                # slot here, and it's currently empty" legible at a
                # glance without drawing a box around the whole line.
                dot_y = rect.y + rect.height // 2
                if not self._sign_readonly:
                    pygame.draw.circle(self.screen, FILL_DARK, (rect.x + 4, dot_y), 2)
                color = TEXT_COLOR if text else TEXT_MUTED

            if text:
                text_surf = font.render(text, True, color)
                # Centered horizontally on the board, matching how
                # real sign text is centered rather than left-aligned
                # in a field.
                tx = rect.x + (rect.width - text_surf.get_width()) // 2
                ty = rect.y + (rect.height - text_surf.get_height()) // 2
                self.screen.blit(text_surf, (tx, ty))
            elif active and cursor_visible:
                # Blank active line still needs the caret visible even
                # with no text yet — draw just the "|" centered.
                caret_surf = font.render("|", True, TEXT_COLOR)
                self.screen.blit(caret_surf, (
                    rect.x + (rect.width - caret_surf.get_width()) // 2,
                    rect.y + (rect.height - caret_surf.get_height()) // 2,
                ))

        hint_text = ("Sealed sign  \u2022  break it to replace it  \u2022  Esc / click: close"
                     if self._sign_readonly else
                     "Type to edit  \u2022  Enter/click: next line  \u2022  Esc: done  (signs lock once written)")
        hint = self.ui.font_small.render(hint_text, True, (230, 230, 230))
        self.screen.blit(hint, (sw // 2 - hint.get_width() // 2, board.bottom + 10))

    def _draw_recipe_book(self, sw: int, sh: int, size: int):
        """Thin wrapper gathering the state self.ui.draw_recipe_book
        needs and calling it — the actual drawing lives in ui.py,
        matching where every other panel's drawing already lives; this
        just assembles game_panel-side state (which recipes are visible
        for the current tab, which are currently unlocked, which are
        fully craftable right now) the same way _draw_frame's own big
        self.ui.draw(...) call assembles its many keyword arguments
        from GamePanel state before handing off to ui.py."""
        recipes = self._recipe_book_visible_recipes()
        all_station = (crafting.CRAFTING_RECIPES_ANVIL if self.anvil_open
                       else crafting.CRAFTING_RECIPES_TABLE_FULL)
        outputs_shown = {r.output for r in recipes}
        craftable = {
            r.output for r in all_station          # every variant, not just the listed row
            if r.output in outputs_shown
            and all(self.inv_system.count_item(name) >= need
                    for name, need in r.ingredient_counts().items())
        }
        self.ui.draw_recipe_book(
            self.screen, sw, sh, size,
            crafting.BOOK_CATEGORIES, self._recipe_book_category,
            recipes, self._unlocked_recipes, self._recipe_book_scroll,
            craftable_outputs=craftable,
            search=self._recipe_search, search_focus=self._recipe_search_focus,
        )

    def _toast_dt(self, key: str) -> float:
        """Real seconds since this toast was last ticked (own clock per `key`).
        Toasts used to subtract a fixed 1/60 per drawn frame, which made them
        last half as long at 120 fps; this keeps them in real time at any
        frame rate. Clamped so a long gap (toast not shown for a while) can't
        eat the whole timer in one step."""
        clocks = self.__dict__.setdefault("_toast_clocks", {})
        now = time.perf_counter()
        last = clocks.get(key)
        clocks[key] = now
        return 1 / 60 if last is None else min(0.1, max(0.0, now - last))

    def _draw_recipe_toast(self, sw: int, sh: int):
        """
        "New recipe(s) unlocked" toast — cycles through whatever
        output-item icons are in self._recipe_toast_queue, matching the
        wiki's own description of the real behavior ("cycles through
        the inventory icons of all unlocked recipes until it
        disappears") rather than showing every unlocked item at once or
        only the first one. Positioned top-right, same corner Minecraft
        itself uses for this toast, so it never competes for space with
        the HUD elements this game already draws elsewhere (health/
        hunger top-left per draw_hud, hotbar bottom-center).

        Ticks down independently of pause/menu state, same "always
        real time, not sim time" choice as the existing save-toast
        right below this method's own call site — a toast about
        something that already happened shouldn't freeze mid-display
        just because the player opened a menu a moment later.
        """
        if not self.settings.notify_enabled("recipes"):
            self._recipe_toast_queue = []                   # switched off in Settings > Notifications
            self._recipe_toast_timer = 0.0
            return
        if self._recipe_toast_timer <= 0 or not self._recipe_toast_queue:
            return
        _tdt = self._toast_dt("recipe")
        self._recipe_toast_timer = max(0.0, self._recipe_toast_timer - _tdt)
        self._recipe_toast_cycle_t += _tdt

        idx = int(self._recipe_toast_cycle_t / self.RECIPE_TOAST_ICON_SECONDS)
        idx %= len(self._recipe_toast_queue)
        output_item = self._recipe_toast_queue[idx]

        pad = 10
        box_w, box_h = 220, 52
        box = pygame.Rect(sw - box_w - pad, pad, box_w, box_h)
        pygame.draw.rect(self.screen, (30, 30, 30), box, border_radius=6)
        pygame.draw.rect(self.screen, (200, 170, 90), box, 2, border_radius=6)

        icon_rect = pygame.Rect(box.x + 6, box.y + 6, box_h - 12, box_h - 12)
        self.ui._draw_item(self.screen, icon_rect, output_item, 1)

        label = self.ui.font_small.render("New recipe unlocked!", True, (230, 210, 150))
        name = self.ui.font_small.render(ITEM_NAMES.get(output_item, output_item.title()),
                                         True, (200, 200, 200))
        self.screen.blit(label, (icon_rect.right + 8, box.y + 8))
        self.screen.blit(name, (icon_rect.right + 8, box.y + 26))

        if self._recipe_toast_timer <= 0:
            self._recipe_toast_queue = []
            self._recipe_toast_cycle_t = 0.0

    def _tick_furnaces(self, dt: float):
        """
        Advance smelting progress for every furnace that has fuel and a
        valid input — runs every frame regardless of whether the furnace
        UI is open, same as real Minecraft (a furnace you walked away
        from keeps cooking).

        Two independent resources, tracked and reset on completely
        different terms, matching real Minecraft's own actual split
        between furnace-level burnTime and item-level cookTime:

        FUEL (fuel_t) belongs to the FURNACE. Once a piece is lit, it
        burns down every tick no matter what — see rule 1 below — and
        nothing about the input slot ever resets it early; pulling the
        input out just means that burn time goes to waste, exactly like
        real Minecraft.

        COOK PROGRESS (smelt_t) belongs to the SPECIFIC ITEM currently
        being smelted, tracked by name in smelt_item alongside it. The
        instant the input slot's item changes — pulled out entirely, or
        swapped for a different item in one motion — smelt_t resets to
        0 and smelt_item updates to match, so a fresh or different item
        always starts its OWN cook time from scratch rather than
        inheriting whatever partial progress belonged to something
        else. This is checked by NAME only, not the full (name, count)
        tuple: the count ticking down by one after each completed item
        in an otherwise-uninterrupted stack is not a change of item and
        must not reset progress mid-stack — only a genuine removal or
        swap counts. An earlier version of this method had no such
        check at all: smelt_t just sat wherever it was, so pulling a
        half-smelted item out and putting anything else in — including
        putting the SAME item back later — would silently keep whatever
        progress happened to already be sitting there, letting a
        freshly-inserted item finish smelting suspiciously early. Real
        Minecraft has no way to know "this new stack is secretly a
        continuation of the one I removed" either, and doesn't try to;
        neither does this.

        Fuel rules, unchanged in spirit from this method's own earlier
        pass, restated briefly since the docstring above now covers
        both resources together:

        1. Fuel that's ALREADY lit (fuel_t > 0) burns down every tick
           regardless of whether there's currently anything to cook —
           deliberately "wasteful", matching real Minecraft: smelt your
           last item with a piece of coal that had time to spare, and
           that leftover time ticks away and the furnace eventually
           goes dark on its own, rather than sitting lit forever. Add
           more input before that leftover time runs out and it's used
           normally, not wasted.

        2. A FRESH piece of fuel is only ever pulled from the fuel slot
           when there's actually something worth cooking (valid,
           smeltable input AND an output slot with room).

        Refuels atomically within this SAME call whenever the current
        piece of fuel runs out mid-smelt and another is available,
        rather than letting fuel_t sit at zero-or-negative until the
        NEXT call notices and tops it up. That one-frame gap used to be
        directly observable: _furnace_render_symbol, _tick_fire_
        particles, and _tick_fire_ambience all derive "is this furnace
        lit right now" straight from fuel_t > 0, live, every frame — so
        a furnace with plenty of fuel and something left to cook would
        still visibly (and audibly, via the fire-crackle ambience)
        flick off and back on for exactly one frame at every fuel
        changeover. Both of those methods run after this one every
        frame (see the main update loop), so leaving fuel_t correctly
        topped up by the time this method returns is sufficient —
        neither of them needs any change of its own for any of this.

        The while loop below (rather than a single top-up) is so an
        unusually large dt (a slow frame, or a big catch-up step) can
        still correctly burn through more than one piece of fuel in a
        single call rather than just the first. It adds each new
        piece's burn duration ON TOP of however far fuel_t already went
        negative, rather than resetting to it outright, so the
        fractional second "eaten" by dt overshooting the previous piece
        isn't silently lost at every changeover — over a long smelt
        this would otherwise add up to noticeably short-changing the
        player. Clamping fuel_t to exactly 0.0 the moment fuel is
        confirmed genuinely unavailable (rather than leaving it to
        drift further negative for every frame spent waiting) matters
        for the same reason whether input or fuel is what's missing: a
        furnace idle for a long stretch must not need to "pay off" an
        accumulated deficit before it can light up again the instant
        the player fixes whichever was missing.
        """
        from dungeonscraft.gameplay.crafting import SMELT_RECIPES, FUEL_BURN_SECONDS, is_valid_fuel, is_smeltable

        for tile, state in self._furnace_state.items():
            if state.get("kind") == "cauldron":
                self._tick_cauldron(state, dt)
                continue
            # Rule 1 — always, regardless of what's in the input slot.
            if state["fuel_t"] > 0:
                state["fuel_t"] -= dt
                if state["fuel_t"] < 0:
                    state["fuel_t"] = 0.0

            inp = state["input"]
            current_item = inp[0] if inp is not None else None

            # Cook progress reset — see this method's own docstring for
            # the full reasoning. Checked and applied BEFORE the
            # smeltability/output checks below on purpose: an input
            # slot that's empty, or holds something unsmeltable, or is
            # blocked by a full output, still needs its OWN change
            # noticed and reset the same way a valid one does — none of
            # those are reasons to let stale progress from a previous,
            # different item linger untouched.
            if current_item != state.get("smelt_item"):
                state["smelt_t"] = 0.0
                state["smelt_item"] = current_item

            if inp is None or not is_smeltable(inp[0]):
                continue   # nothing to cook — rule 1 already ran above;
                           # just don't ignite a fresh piece (rule 2)

            out_item, out_count, seconds_needed = SMELT_RECIPES[inp[0]]

            # Output slot must be empty or hold the same item we'd produce
            # (can't smelt into a full/mismatched output, same as Minecraft).
            out_slot = state["output"]
            if out_slot is not None and out_slot[0] != out_item:
                continue

            while state["fuel_t"] <= 0:
                fuel = state["fuel"]
                if fuel is None or not is_valid_fuel(fuel[0]):
                    state["fuel_t"] = 0.0
                    break
                burn_seconds = FUEL_BURN_SECONDS[fuel[0]]
                new_fuel_count = fuel[1] - 1
                state["fuel"] = (fuel[0], new_fuel_count) if new_fuel_count > 0 else None
                state["fuel_t"] += burn_seconds

            if state["fuel_t"] <= 0:
                continue   # confirmed genuinely out — smelting is paused

            state["smelt_t"] += dt

            if state["smelt_t"] >= seconds_needed:
                state["smelt_t"] -= seconds_needed
                new_in_count = inp[1] - 1
                state["input"] = (inp[0], new_in_count) if new_in_count > 0 else None
                if out_slot is None:
                    state["output"] = (out_item, out_count)
                else:
                    state["output"] = (out_item, out_slot[1] + out_count)

    def _tick_cauldron(self, state: dict, dt: float):
        """Brewing for one cauldron — same two-resource model as a furnace
        (fuel burn time vs. per-ingredient progress), with its own rules:

        * heat only comes from wood / planks / charcoal (CAULDRON_FUEL)
        * needs water_bottle(s) in the bottles slot AND a known ingredient
        * strictly 1:1 — one ingredient + one water bottle = one potion
        * output must be empty or the same potion, with room for the batch
        """
        from dungeonscraft.gameplay.crafting import (CAULDRON_FUEL, CAULDRON_RECIPES, CAULDRON_BATCH,
                              CAULDRON_ACCEPTS_BOTTLES, stack_limit_for)
        if state["fuel_t"] > 0:
            state["fuel_t"] = max(0.0, state["fuel_t"] - dt)

        ing = state["input"]
        cur = ing[0] if ing is not None else None
        if cur != state.get("smelt_item"):
            state["smelt_t"] = 0.0
            state["smelt_item"] = cur
        if ing is None or ing[0] not in CAULDRON_RECIPES:
            return
        bottles = state.get("bottles")
        if bottles is None or bottles[0] != CAULDRON_ACCEPTS_BOTTLES:
            return
        potion, seconds_needed = CAULDRON_RECIPES[ing[0]]
        batch = min(CAULDRON_BATCH, bottles[1])
        out = state["output"]
        if out is not None and (out[0] != potion or out[1] + batch > stack_limit_for(potion)):
            return

        while state["fuel_t"] <= 0:
            fuel = state["fuel"]
            if fuel is None or fuel[0] not in CAULDRON_FUEL:
                state["fuel_t"] = 0.0
                break
            state["fuel"] = (fuel[0], fuel[1] - 1) if fuel[1] > 1 else None
            state["fuel_t"] += CAULDRON_FUEL[fuel[0]]
        if state["fuel_t"] <= 0:
            return   # no heat: brewing is paused, progress is kept

        state["smelt_t"] += dt
        if state["smelt_t"] >= seconds_needed:
            state["smelt_t"] = 0.0
            state["input"] = (ing[0], ing[1] - 1) if ing[1] > 1 else None
            left = bottles[1] - batch
            state["bottles"] = (bottles[0], left) if left > 0 else None
            state["output"] = (potion, (out[1] if out else 0) + batch)

    def _tick_grass_spread(self, dt: float):
        """
        Minecraft-style slow grass spread: dirt tiles that touch a grass
        tile have a small periodic chance to turn to grass themselves.
        Overworld only — there's no grass to spread underground, and a
        dungeon's "M" dirt floor should never quietly turn green.

        Kept deliberately gradual: ticks only every GRASS_SPREAD_INTERVAL
        seconds, and even then only samples a handful of eligible dirt
        tiles (GRASS_SPREAD_MAX_PER_TICK), each rolling independently
        against GRASS_SPREAD_CHANCE — so a dirt patch creeps green over
        real playtime instead of flipping over in one visible wave.
        """
        if self.current_depth != 0:
            return
        self._grass_spread_timer += dt
        if self._grass_spread_timer < GRASS_SPREAD_INTERVAL:
            return
        self._grass_spread_timer = 0.0

        rows = self.world.rows
        h = self.world.h
        w = self.world.w

        candidates = []
        for y in range(h):
            row = rows[y]
            for x in range(w):
                if row[x] != "M":
                    continue
                touches_grass = (
                    (y > 0 and rows[y - 1][x] == ".") or
                    (y < h - 1 and rows[y + 1][x] == ".") or
                    (x > 0 and row[x - 1] == ".") or
                    (x < w - 1 and row[x + 1] == ".")
                )
                if touches_grass:
                    candidates.append((x, y))

        if not candidates:
            return

        sample_size = min(len(candidates), GRASS_SPREAD_MAX_PER_TICK)
        sample = random.sample(candidates, sample_size)
        changed = False
        for (x, y) in sample:
            if random.random() < GRASS_SPREAD_CHANCE:
                self.world.set_tile(x, y, ".")
                self._record_tile_edit(x, y, ".")
                changed = True
        if changed:
            self.world.rebuild_blocked()

    def _tick_mushroom_spread(self, dt: float):
        """Slowly spread mushrooms into free neighbouring tiles so they can be
        farmed. Works at every depth (they grow in caves too) and only on the
        currently loaded area. Crowd limits live in plants.py, so a patch fills
        up to its cap and then stops instead of taking over the map."""
        self._mushroom_spread_t -= dt
        if self._mushroom_spread_t > 0:
            return
        self._mushroom_spread_t = MUSHROOM_SPREAD_INTERVAL_S
        try_spread_mushroom(self.world.rows, self.world.objects, self.current_depth, random)

    def _touches_fresh_water(self, tx: int, ty: int) -> bool:
        """True if one of the four orthogonal neighbours is water (source or flow)."""
        if self.world is None:
            return False
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            if water.is_water(self.world, tx + dx, ty + dy):
                return True
        return False

    def _tick_sapling_growth(self, dt: float):
        """
        Advance every planted sapling's growth timer; once one crosses
        SAPLING_GROW_SECONDS it becomes a real tree ("T"), same symbol
        and behavior as any other tree in the game.

        Overworld only, same reasoning as _tick_grass_spread: a sapling
        needs daylight to grow, which a dungeon doesn't have. Placement
        itself is restricted the same way in _place_block, so this gate
        is mostly a safety net.

        Only advances timers for positions CURRENTLY present as "Y" in
        world.objects — a _sapling_growth entry can otherwise go stale
        (the sapling was broken, or its chunk has scrolled out of the
        currently-loaded composite view) without being cleaned up here;
        skipping those instead of acting on them avoids growing a tree
        no one can see or turning a broken sapling's old tile into one.
        Chunks that scroll back into view restore their own timers from
        _chunk_sapling_cache (see _save_chunk_objects), so growth still
        progresses correctly for saplings outside the current viewport —
        this function just isn't the one advancing those.
        """
        if self.current_depth != 0:
            return

        # Saplings that nobody planted -- the ones the village generator stamps into the
        # farm -- are plain "Y" tiles with no timer, and the loop below only advances
        # tiles that HAVE one, so they sat there forever. Once a second, give every
        # timerless "Y" a timer (staggered, so a whole farm doesn't turn into trees in
        # the same instant). It is saved with the chunk like any planted sapling's.
        self._sapling_adopt_t -= dt
        if self._sapling_adopt_t <= 0:
            self._sapling_adopt_t = 1.0
            for pos, sym in self.world.objects.items():
                if sym == "Y" and pos not in self._sapling_growth:
                    self._sapling_growth[pos] = random.uniform(0.0, 0.6 * SAPLING_GROW_SECONDS)
                elif sym in WHEAT_STAGES[:-1] and pos not in self._sapling_growth:
                    # a young crop that lost its timer (older save): resume at the start of its stage
                    self._sapling_growth[pos] = (WHEAT_STAGES.index(sym)
                                                 * WHEAT_GROW_SECONDS / len(WHEAT_STAGES))
                elif sym == SUGAR_STAGES[0] and pos not in self._sapling_growth:
                    # wild/withered cane that lost its timer: assume it just sprouted
                    self._sapling_growth[pos] = 0.0

        if not self._sapling_growth:
            return

        grown: list[tuple[int, int]] = []
        ripe: list[tuple[int, int]] = []
        uprooted: list[tuple[int, int]] = []
        for pos, elapsed in self._sapling_growth.items():
            sym = self.world.objects.get(pos)
            if sym in WHEAT_STAGES:
                # Wheat: planted -> little -> medium -> ripe, a quarter of WHEAT_GROW_SECONDS each.
                soil = self.world.rows[pos[1]][pos[0]]
                if soil not in FARMLAND:                 # the farmland under it is gone: it pops off
                    uprooted.append(pos)
                    continue
                elapsed += dt * (1.0 if soil == "w" else CROP_DRY_GROWTH)   # watered soil = full speed
                self._sapling_growth[pos] = elapsed
                stage = min(len(WHEAT_STAGES) - 1, int(elapsed / (WHEAT_GROW_SECONDS / len(WHEAT_STAGES))))
                self.world.objects[pos] = WHEAT_STAGES[stage]
                if stage == len(WHEAT_STAGES) - 1:
                    ripe.append(pos)
                continue
            if sym in SUGAR_STAGES:
                # Sugar cane needs its water: if the shoreline was dug away the
                # stalk pops off (and drops its cane) exactly like a crop losing
                # its farmland.  A tall stalk is done growing.
                if (self.world.rows[pos[1]][pos[0]] not in SUGAR_SOIL
                        or not self._touches_fresh_water(*pos)):
                    uprooted.append(pos)
                    continue
                if sym == SUGAR_STAGES[-1]:
                    ripe.append(pos)          # mature: nothing left to count
                    continue
                elapsed += dt
                self._sapling_growth[pos] = elapsed
                if elapsed >= SUGAR_GROW_SECONDS:
                    self.world.objects[pos] = SUGAR_STAGES[-1]
                    ripe.append(pos)
                continue
            if sym != "Y":
                continue   # stale entry — sapling broken or chunk scrolled out
            elapsed += dt
            self._sapling_growth[pos] = elapsed
            if elapsed >= SAPLING_GROW_SECONDS:
                grown.append(pos)

        for pos in ripe:                    # fully grown: nothing left to count
            self._sapling_growth.pop(pos, None)
        for pos in uprooted:                # a crop whose soil vanished drops its item, like Minecraft
            self._pop_crop(pos)
        if not grown:
            return
        for pos in grown:
            self.world.objects[pos] = "T"
            self._sapling_growth.pop(pos, None)
            self._object_hp.pop(self._wkey(pos), None)   # fresh tree, no partial-hit carryover
        self.world.rebuild_blocked()   # a tree is solid; the sapling it replaced wasn't

    def _pop_crop(self, pos: tuple):
        """A crop lost the farmland it stood on: it comes off as its item (a seed, or the wheat)."""
        sym = self.world.objects.pop(pos, None)
        self._sapling_growth.pop(pos, None)
        kind = break_kind_for_symbol(sym) if sym else None
        if kind in BREAK_DROPS:
            ts = self.tile_size
            name, count = BREAK_DROPS[kind]
            self._spawn_item_drop(name, count, pos[0] * ts + ts // 2, pos[1] * ts + ts // 2)
            self.particles.spawn_burst(pos[0] * ts + ts // 2, pos[1] * ts + ts // 2, kind, count=4)

    def _tick_farmland(self, dt: float):
        """
        Minecraft farmland rules, checked once a second on the loaded area:
          * water (a lake, a water-filled hole, a puddle) within FARMLAND_WATER_RANGE tiles in any
            direction WATERS the soil: it turns dark ("w") and crops on it grow at full speed;
          * dry soil ("f") grows crops slowly (CROP_DRY_GROWTH) and, if nothing is planted on it,
            slowly dries out and turns back into dirt;
          * a solid block built on top of farmland squashes it back to dirt.
        The classic farm works: dig a hole, pour a water bucket in, till the 9x9 around it.
        """
        self._farm_t -= dt
        if self._farm_t > 0 or self.world is None:
            return
        self._farm_t = FARMLAND_TICK_S
        world = self.world
        rows = world.rows
        farm = [(x, y, ch) for y, row in enumerate(rows) if "f" in row or "w" in row
                for x, ch in enumerate(row) if ch in FARMLAND]
        if not farm:
            return
        water = set(getattr(world, "flow", ()))               # flooded holes / puddles
        for y, row in enumerate(rows):
            if "~" in row:                                      # lakes + bucket sources
                water.update((x, y) for x, ch in enumerate(row) if ch == "~")
        rng = FARMLAND_WATER_RANGE
        changed = False
        for x, y, ch in farm:
            obj = world.objects.get((x, y))
            if obj is not None and obj in world.blocking_objects:
                new = "M"                                         # something solid sits on it
            elif any((x + dx, y + dy) in water
                     for dx in range(-rng, rng + 1) for dy in range(-rng, rng + 1)):
                new = "w"
            elif obj in WHEAT_STAGES or random.random() >= FARMLAND_DRY_REVERT_CHANCE:
                new = "f"                                         # dry, but a crop keeps it / not yet
            else:
                new = "M"                                         # dried out with nothing planted
            if new != ch:
                world.set_tile(x, y, new)
                self._record_tile_edit(x, y, new)
                changed = True
        if changed:
            world.rebuild_blocked()

    # How far past the visible screen edge (in tiles) to still spawn fire
    # particles — small buffer so a flame just off-screen doesn't visibly
    # "turn on" only once its tile is fully in view.
    FIRE_PARTICLE_MARGIN_TILES = 2

    def _tick_fire_particles(self, dt: float):
        """
        Find every currently active fire source — a burning furnace
        (fuel_t > 0, same signal _furnace_render_symbol uses), a
        campfire, or a torch (free-standing in world.objects OR wall-
        mounted in world.wall_torches) — within camera range, and hand
        them to FireParticleSystem.sync_sources, which spawns from each
        one and clears spawn-timing state for anything that dropped out
        since the last call (fuel ran out, the object was broken, or it
        scrolled off screen) — see that method for why this function no
        longer needs to track "was it active last frame" itself.

        Iterates world.objects/wall_torches directly (these dicts only
        hold placed/generated objects, not every tile) rather than
        scanning every visible tile character, since that's the cheaper
        way to find "which of these few things are fire sources" without
        re-deriving WorldMap.draw()'s whole tile loop a second time just
        for this. One pass over each dict — a source can be a campfire,
        a burning furnace, or a torch, never more than one of those at
        once, so there's no need to scan world.objects twice.
        """
        if self.world is None or self.camera is None:
            return

        sw, sh = self.screen.get_width(), self.screen.get_height()
        ox, oy = int(self.camera.offset.x), int(self.camera.offset.y)
        m = self.FIRE_PARTICLE_MARGIN_TILES
        start_tx = ox // self.tile_size - m
        end_tx   = (ox + sw) // self.tile_size + m
        start_ty = oy // self.tile_size - m
        end_ty   = (oy + sh) // self.tile_size + m

        def in_view(tx, ty):
            return start_tx <= tx <= end_tx and start_ty <= ty <= end_ty

        half = self.tile_size // 2
        # Flames sit in the upper-middle of these sprites, not dead
        # center — spawning particles a little above center reads as
        # coming from the flame itself rather than the sprite's feet.
        flame_y_offset = -half * 0.35

        active_sources: dict[tuple, tuple[float, float]] = {}

        # Only the tiles near the screen are looked at (a castle holds thousands of objects).
        for (tx, ty), symbol in window_items(self.world.objects, start_tx, end_tx, start_ty, end_ty):
            if not in_view(tx, ty):
                continue
            is_fire = False
            if symbol in ("K", "Ck"):   # campfire (Ck = cauldron on a campfire)
                is_fire = True
            elif symbol == "L":       # free-standing torch
                is_fire = True
            elif symbol == "Fu":      # furnace — only while actually burning
                state = self._furnace_state.get(self._wkey((tx, ty)))
                is_fire = state is not None and state["fuel_t"] > 0
            if not is_fire:
                continue
            cx = tx * self.tile_size + half
            cy = ty * self.tile_size + half + flame_y_offset
            if symbol == "Ck":
                # Cauldron on the fire: just a few small flame licks right at
                # the BOTTOM of the tile, leaving the space above the pot for
                # the brewing bubbles/steam.
                cy = ty * self.tile_size + self.tile_size * 0.86
                active_sources[(tx, ty)] = (cx, cy, 3.0)
            else:
                active_sources[(tx, ty)] = (cx, cy)

        for (tx, ty), symbol in window_items(self.world.wall_torches, start_tx, end_tx, start_ty, end_ty):
            if symbol != "L" or not in_view(tx, ty):
                continue
            cx = tx * self.tile_size + half
            cy = ty * self.tile_size + half + flame_y_offset
            # distinct key namespace from free-standing (tx, ty)
            active_sources[("wall", tx, ty)] = (cx, cy)

        self.fire_particles.sync_sources(dt, active_sources)
        self._tick_brew_particles(dt)

    # Liquid colour of the bubbles for each brewable potion.
    _BREW_COLORS = {
        "potion":          (172, 50, 50),
        "potion_speed":    (110, 206, 236),
        "potion_strength": (228, 132, 40),
        "potion_night":    (84, 70, 196),
        "potion_regen":    (238, 112, 192),
        "potion_invis":    (214, 220, 240),
        "potion_fire":     (240, 96, 30),
    }

    # Aura colour per ACTIVE effect (the motes that drift around the player).
    _EFFECT_AURA_COLORS = {
        "speed":    (110, 206, 236),
        "strength": (228, 132, 40),
        "night":    (84, 70, 196),
        "regen":    (238, 112, 192),
        "invis":    (214, 220, 240),
        "poison":   (96, 178, 56),
        "fire":     (240, 96, 30),
    }

    # Invisible player: mobs only notice them inside this many tiles.
    INVISIBLE_NOTICE_TILES = 2.0

    def _tick_brew_particles(self, dt: float):
        """Bubbles + steam above every cauldron that is ACTIVELY brewing
        (hot, has a valid ingredient + water bottles, progress running),
        tinted with the potion being made."""
        if self.world is None or self.player is None:
            return
        ts = self.tile_size
        px, py = self.player.rect.center
        for (wx, wy, depth), state in self._furnace_state.items():
            if state.get("kind") != "cauldron" or depth != self.current_depth:
                continue
            ing, bottles = state.get("input"), state.get("bottles")
            if (ing is None or bottles is None or state["fuel_t"] <= 0
                    or state.get("smelt_t", 0.0) <= 0.0
                    or ing[0] not in crafting.CAULDRON_RECIPES):
                continue
            gx, gy = self._world_to_local(wx, wy)
            cx = gx * ts + ts // 2
            cy = gy * ts + ts * 0.30
            if math.hypot(cx - px, cy - py) > 14 * ts:
                continue
            potion = crafting.CAULDRON_RECIPES[ing[0]][0]
            color = self._BREW_COLORS.get(potion, (120, 200, 120))
            self.fire_particles.spawn_brew(cx, cy, dt, ("brew", gx, gy), color)

    def _draw_sleep_zs(self):
        """The sleeping player's "Z z Z" — drawn EXACTLY like a sleeping
        villager's (villager_elf._draw_overlay): three letters in the UI
        font, pale blue, staggered to the right of the head, each rising a
        few pixels and fading over 2s on a 3s loop."""
        if self.player is None or not self.player.sleeping or not self.player.is_alive():
            return
        cam_x, cam_y = int(self.camera.offset.x), int(self.camera.offset.y)
        _, dy = self.player.get_draw_pos()
        sx = self.player.rect.centerx - cam_x
        y = dy - cam_y - 2
        font = self.ui.font_small
        phase = (self._playtime * 0.9) % 3.0
        for i in range(3):
            t = (phase - i) % 3.0
            if t < 2.0:
                a = int(255 * (1 - t / 2.0))
                z = font.render("z" if i % 2 else "Z", True, (200, 220, 255))
                z.set_alpha(a)
                self.screen.blit(z, (sx + 4 + i * 5, y - 6 - int(t * 7)))

    # Torches/campfires/furnaces are the only light sources today, and
    # CAMPFIRE (LightKind) is the largest radius among them at 5.5
    # tiles — this margin needs to comfortably exceed that so a light
    # doesn't visibly "turn off" the instant its own tile scrolls just
    # past the screen edge while its glow would still reach onto the
    # visible screen. Deliberately its own constant rather than reusing
    # FIRE_PARTICLE_MARGIN_TILES (2) — that one only needs to cover
    # where particles visibly spawn from, a much smaller concern than a
    # light's full reach, so they're allowed to drift independently
    # without one silently overriding the other's actual requirement.
    # Must exceed the single largest LightKind radius (CAMPFIRE, 6.5
    # tiles) — was previously 6, silently 0.5 tiles short of that after
    # CAMPFIRE got tuned up in a later session without this constant
    # being updated to match; bumped to 7 to restore real margin.
    LIGHT_SOURCE_MARGIN_TILES = 7

    # Same requirement as LIGHT_SOURCE_MARGIN_TILES above (must exceed
    # the largest LightKind radius) but for _is_position_lit's radius-
    # around-a-point bounds rather than a camera-view bounds — kept as
    # its own constant since the two check genuinely different regions
    # for genuinely different reasons, even though they currently need
    # the same value.
    MAX_LIGHT_CHECK_RADIUS_TILES = 7

    def _enumerate_fire_sources(self, in_bounds, window=None) -> list[tuple[float, float, tuple[float, int]]]:
        """
        Core torch/campfire/burning-furnace enumeration, factored out
        of _active_light_sources so it can be reused with a DIFFERENT
        bounds check — in_bounds(tx, ty) -> bool decides which
        candidate tiles are even worth considering, and the caller
        supplies it. _active_light_sources (rendering) bounds against
        the camera view; _is_position_lit (monster-spawn light check,
        see its own docstring) bounds against a radius around an
        arbitrary point instead, since a spawn candidate can be well
        outside the camera's current view. Keeping ONE enumeration
        with a pluggable bounds check — rather than two separate scans
        of world.objects/wall_torches — means a third fire type added
        later only needs to be taught here once, not twice.

        Off-hand torch (follows the player directly, not a fixed
        tile) is intentionally NOT included here — see
        _active_light_sources, which adds it separately after calling
        this, since a carried light doesn't need any bounds check at
        all (the player it follows is the reference point every
        caller already cares about).
        """
        if self.world is None:
            return []
        half = self.tile_size // 2
        sources: list[tuple[float, float, tuple[float, int]]] = []

        # `window` = (x0, x1, y0, y1) in tiles, the same area in_bounds accepts: it lets us look
        # only at those tiles instead of every object of the loaded map (core/spatial.py).
        if window is not None:
            objects_here = window_items(self.world.objects, *window)
            torches_here = window_items(self.world.wall_torches, *window)
        else:
            objects_here = self.world.objects.items()
            torches_here = self.world.wall_torches.items()

        for (tx, ty), symbol in objects_here:
            if not in_bounds(tx, ty):
                continue
            kind = None
            if symbol in ("K", "Ck"):   # campfire (Ck = cauldron on a campfire)
                kind = LightKind.CAMPFIRE
            elif symbol == "L":       # free-standing torch
                kind = LightKind.TORCH
            elif symbol == "Fu":      # furnace — only while actually burning
                state = self._furnace_state.get(self._wkey((tx, ty)))
                if state is not None and state["fuel_t"] > 0:
                    kind = LightKind.FURNACE
            if kind is None:
                continue
            cx = tx * self.tile_size + half
            cy = ty * self.tile_size + half
            sources.append((cx, cy, kind))

        for (tx, ty), symbol in torches_here:
            if symbol != "L" or not in_bounds(tx, ty):
                continue
            cx = tx * self.tile_size + half
            cy = ty * self.tile_size + half
            sources.append((cx, cy, LightKind.TORCH))

        # Lava glows (Minecraft: light level 15). One light per ~2 tiles of a pool, see
        # lava.LavaSim.lamps. Because _is_position_lit uses this same list, lava also stops
        # monsters from spawning next to it -- exactly like Minecraft.
        # (lamps are sorted by x: with a window only the lamps in its x-band are looked at, not every
        # lamp of a lava-rich map, ~1200 in Netherfall, on every frame / every spawn check)
        lamp_list = (self.lava.lamps_in_x(self.world, window[0], window[1]) if window is not None
                     else self.lava.lamps(self.world))
        for (tx, ty) in lamp_list:
            if in_bounds(tx, ty):
                sources.append((tx * self.tile_size + half, ty * self.tile_size + half,
                                LightKind.LAVA))

        return sources

    def _active_light_sources(self) -> list[tuple[float, float, tuple[float, int]]]:
        """
        Same fire-source enumeration as _tick_fire_particles above
        (torch — free-standing or wall-mounted, campfire, burning
        furnace) but returning (world_px_x, world_px_y, LightKind) for
        LightingSystem.draw() rather than feeding a particle spawner.
        Kept as a SEPARATE scan rather than sharing one pass with
        _tick_fire_particles — that function's in-view window only
        needs to be as wide as where particles visibly spawn from
        (FIRE_PARTICLE_MARGIN_TILES=2), noticeably tighter than how far
        a light needs to reach onto screen from just past its edge
        (LIGHT_SOURCE_MARGIN_TILES=7) — merging them would force one
        margin to serve both purposes, over-scanning for particles or
        under-scanning for light.
        """
        if self.world is None or self.camera is None:
            return []

        sw, sh = self.screen.get_width(), self.screen.get_height()
        ox, oy = int(self.camera.offset.x), int(self.camera.offset.y)
        m = self.LIGHT_SOURCE_MARGIN_TILES
        start_tx = ox // self.tile_size - m
        end_tx   = (ox + sw) // self.tile_size + m
        start_ty = oy // self.tile_size - m
        end_ty   = (oy + sh) // self.tile_size + m

        def in_view(tx, ty):
            return start_tx <= tx <= end_tx and start_ty <= ty <= end_ty

        sources = self._enumerate_fire_sources(in_view, (start_tx, end_tx, start_ty, end_ty))

        # Fire-bodied mobs (magma slimes) carry a small warm glow as they move. Culled to the
        # same in-view window as placed lights, and dying ones stop glowing (their fire aura
        # stops too). See Monster.LIGHT / MagmaSlime.LIGHT.
        if self.monsters:
            ts = self.tile_size
            for m in self.monsters:
                light = m.LIGHT
                if light is None or m.is_dying():
                    continue
                if in_view(m.rect.centerx // ts, m.rect.centery // ts):
                    sources.append((m.rect.centerx, m.rect.centery, light))

        # Off-hand torch — follows the PLAYER directly rather than a
        # fixed tile, so it's found via self.player.rect, not the
        # world.objects/wall_torches scans above. Not view-culled at
        # all (no in_view check): the camera always keeps the player
        # on screen by construction, so it would never usefully filter
        # anything out here, unlike the placed-torch case above where
        # in_view is what keeps this scan from walking every torch on
        # the whole map every frame.
        if self.player is not None and self.equipped.get("offhand") == "torch":
            sources.append((self.player.rect.centerx, self.player.rect.centery,
                            LightKind.TORCH))

        sources.extend(self._nf_light_sources(start_tx, end_tx, start_ty, end_ty))   # skull gates, Vearn

        # Daylight down the up stairs, so the way out shows without a torch.  Added here and not in
        # _enumerate_fire_sources: it is only for seeing, monster spawning is unchanged.
        if self.current_depth == DEPTH_DUNGEON:
            half = self.tile_size // 2
            for (tx, ty), symbol in window_items(self.world.objects, start_tx, end_tx, start_ty, end_ty):
                if symbol == "u" and in_view(tx, ty):
                    sources.append((tx * self.tile_size + half, ty * self.tile_size + half,
                                    LightKind.STAIR_DAYLIGHT))
        return sources

    def _is_position_lit(self, px: float, py: float) -> bool:
        """
        True if (px, py) — a world-pixel position, e.g. a candidate
        monster-spawn point — falls within any active light source's
        actual radius (see lighting.LightKind), the exact same radius
        that gets rendered on screen. Used by _tick_monster_spawning to
        suppress spawns in lit areas, Minecraft-style — deliberately
        reuses the RENDERED radius rather than a separate invisible
        threshold, so "if it looks lit, monsters won't spawn there" is
        literally true rather than an approximation the player can't
        see or reason about.

        Bounds the fire-source scan to a fixed radius around (px, py)
        rather than the camera view (_active_light_sources' bounds) —
        a spawn candidate is very often well outside the current
        screen, so camera-bounding would incorrectly miss a real
        nearby torch just because it isn't currently on screen.
        MAX_LIGHT_CHECK_RADIUS_TILES only needs to comfortably exceed
        the single largest LightKind radius (CAMPFIRE) — nothing
        farther than that could possibly light this point regardless
        of source type, so scanning past it would just waste time
        walking tiles that can't matter.
        """
        if self.world is None:
            return False
        ts = self.tile_size
        px_tx, px_ty = int(px // ts), int(py // ts)
        r = self.MAX_LIGHT_CHECK_RADIUS_TILES

        def in_radius(tx, ty):
            return abs(tx - px_tx) <= r and abs(ty - px_ty) <= r

        sources = self._enumerate_fire_sources(in_radius, (px_tx - r, px_tx + r, px_ty - r, px_ty + r))
        if self.player is not None and self.equipped.get("offhand") == "torch":
            sources.append((self.player.rect.centerx, self.player.rect.centery,
                            LightKind.TORCH))

        for sx, sy, kind in sources:
            radius_px = kind[0] * ts          # kind = (radius_tiles, strength[, tint])
            if (sx - px) ** 2 + (sy - py) ** 2 <= radius_px ** 2:
                return True
        return False

    def _may_place_chunk_monster(self, mtype: str, gtx: int, gty: int,
                                 depth: int) -> bool:
        """
        Spawn rules for the ONE-TIME placement of a chunk's baked monsters
        (the first time a chunk comes into view). Before this existed, those
        placements ignored every rule the ambient spawner follows, so
        undead appeared in broad daylight, and monsters appeared inside
        villages and right next to torches/campfires.

        (gtx, gty) is the composite (viewport) tile the monster would
        stand on. Underground (dungeon / deep dungeon) is left completely
        alone: monsters may be placed there at any time.

        Overworld:
          - undead only at night (same rule as the ambient spawner)
          - never inside / right around an elf village
          - never on a tile lit by a torch / campfire / burning furnace
        """
        if depth != DEPTH_OVERWORLD:
            return True
        if mtype == "undead" and not DayNightClock.is_night(self._playtime):
            return False
        if self.villages.protected_tile(gtx, gty):
            return False
        ts = self.tile_size
        if self._is_position_lit(gtx * ts + ts / 2, gty * ts + ts / 2):
            return False
        return True

    # ── Recurring live monster spawning ──────────────────────────────
    # Separate from the one-time spawn that places 2-4 monsters the
    # FIRST time a chunk becomes visible (see _load_overworld_viewport/
    # _load_dungeon_at_tile, gated by _spawned_chunks) — that placement
    # happens once, at chunk-generation time, and has no way to react
    # to anything the player builds afterward. This system runs
    # continuously during real gameplay instead, attempting new spawns
    # in a ring around the player every MONSTER_SPAWN_INTERVAL_S,
    # Minecraft-style: a torch lit AFTER a chunk was generated still
    # suppresses new spawns nearby, and a torch that later burns out
    # lets them resume — neither of which the one-time chunk placement
    # could ever express, since it never runs again.

    # Tuned DOWN (was 8 s / 6 attempts / cap 40 / 0.25): that spawned far too many monsters.
    MONSTER_SPAWN_INTERVAL_S = 20.0  # real seconds between spawn waves
    MONSTER_SPAWN_ATTEMPTS_PER_WAVE = 3   # candidate points tried per wave —
    # most attempts fail some check (blocked tile, too close to the
    # player/another monster, lit), so trying several per wave keeps
    # the ACTUAL spawn rate reasonable even though most individual
    # attempts don't produce a monster.
    MONSTER_SPAWN_POPULATION_CAP = 18   # hard ceiling on simultaneous
    # live monsters this system will spawn INTO — well above what a
    # freshly-generated 3x3 chunk viewport typically holds (2-4 per
    # chunk x 9 chunks, per world_generator.py, so already up to ~36
    # from initial generation alone before this system adds anything),
    # so it can meaningfully grow the population during a long session
    # without spawning unboundedly.

    # Spawn ring around the player: a FIXED number of tiles, the same at every display scale
    # and on every screen size. It used to be a multiple of the screen's half-diagonal in tiles,
    # which made the game easier the more you could see: the loaded map is only ~116x86 tiles,
    # so on a 1080p screen at x1 the ring (79-124 tiles out) lay entirely OUTSIDE it and 0% of
    # ambient monsters ever appeared near you (59% inside at x2, 95% at x3, 100% at x4; on a
    # 4K screen even x4 managed only 59%). 20-28 tiles is about "just past the edge of the
    # screen" at x4 on 1080p (the old tuning), and it is always inside the loaded map: the
    # player stands in the middle chunk, so there are always >= 28 tiles of map in every
    # direction.
    MONSTER_SPAWN_INNER_TILES = 20
    MONSTER_SPAWN_OUTER_TILES = 28

    # Fraction of daytime overworld waves that fire at full attempt
    # count vs. get skipped outright — the "monsters spawn less during
    # the day" rule. 0.25 means a wave during full daylight has only a
    # 25% chance to run at all this cycle, so over many waves the
    # overworld daytime spawn RATE averages out to roughly a quarter of
    # its nighttime rate, while any wave that does fire still uses the
    # full normal MONSTER_SPAWN_ATTEMPTS_PER_WAVE (a wave-skip
    # probability rather than shrinking attempts-per-wave, so a wave
    # that gets through still behaves completely normally rather than
    # being a weaker version of itself). Deliberately NOT zero: real
    # Minecraft hostile mobs can still spawn in daylight given the
    # right conditions (shade, structures) — always-zero would make
    # daytime perfectly safe, which is a stronger, more absolute rule
    # than "spawn less" actually asked for. Only ever consulted for the
    # OVERWORLD specifically; dungeon/deep dungeon call is_night with
    # is_underground=True, which is unconditionally True (see
    # DayNightClock.is_night) — this constant never applies underground,
    # matching how there's no sky/daylight down there to reduce against
    # in the first place.
    DAYTIME_SPAWN_WAVE_CHANCE = 0.15

    def _tick_monster_spawning(self, dt: float):
        """
        Periodically attempt to spawn new monsters in a ring around the
        player — checked every MONSTER_SPAWN_INTERVAL_S real seconds,
        MONSTER_SPAWN_ATTEMPTS_PER_WAVE candidates per wave. A
        candidate point is rejected (tried again next wave, not
        retried within the same wave) if:
          - the total live monster count is already at/over
            MONSTER_SPAWN_POPULATION_CAP (checked once per wave, not
            per attempt, so a wave that starts under the cap can still
            fill it up to the cap within that same wave rather than
            bailing out entirely the moment ANY check would exceed it)
          - the tile is blocked (wall/solid object) or water
          - the tile is currently lit (_is_position_lit) — THE actual
            feature this method exists to add: a well-lit area
            (torch/campfire/burning furnace within its real rendered
            radius) simply never receives a new spawn, exactly
            matching what the player can see with their own eyes
          - another monster is already standing very close to the
            candidate point (avoids spawning directly on top of an
            existing monster)

        Additionally, in the OVERWORLD ONLY, during actual flat
        daytime (DayNightClock.is_night(...) is False — this is
        already unconditionally True underground, so dungeon/deep
        dungeon waves are completely unaffected by any of this), the
        entire wave has only a DAYTIME_SPAWN_WAVE_CHANCE chance of
        running at all this cycle; see that constant's own comment for
        why a wave-skip probability was chosen over shrinking
        attempts-per-wave, and why it isn't simply zero.

        Picks a uniformly random point in the ring between
        MONSTER_SPAWN_INNER_TILES and MONSTER_SPAWN_OUTER_TILES tiles
        from the player: a FIXED ring that does not depend on the display
        scale or the screen size (see those constants' comment for why).

        Silently does nothing if self.world/self.player aren't ready
        yet (e.g. mid-transition) or dt somehow arrives negative/zero —
        matches how every other _tick_* method in this file treats an
        not-yet-ready world as a no-op rather than a special case to
        branch around at every call site.
        """
        if self.world is None or self.player is None:
            return
        self._monster_spawn_timer += dt
        if self._monster_spawn_timer < self.MONSTER_SPAWN_INTERVAL_S:
            return
        self._monster_spawn_timer = 0.0

        if self._ambient_monster_count() >= self.MONSTER_SPAWN_POPULATION_CAP:
            return

        # "Monsters spawn less during the day" — overworld only.
        # is_underground=True makes is_night unconditionally True (see
        # DayNightClock.is_night's own docstring, which names this
        # exact rule as its anticipated use), so this branch can never
        # fire for dungeon/deep dungeon waves — passing the real
        # underground flag here means this gate naturally disables
        # itself underground without needing its own separate depth
        # check on top of DayNightClock's.
        is_underground = self.current_depth != DEPTH_OVERWORLD
        if not DayNightClock.is_night(self._playtime, is_underground=is_underground):
            if random.random() > self.DAYTIME_SPAWN_WAVE_CHANCE:
                return

        ts = self.tile_size
        inner_px = self.MONSTER_SPAWN_INNER_TILES * ts       # a fixed ring in tiles: see the constants
        outer_px = self.MONSTER_SPAWN_OUTER_TILES * ts

        px, py = self.player.rect.center
        # Weighted by repetition.
        monster_types = ["slime", "slime", "undead", "undead"]
        if self.current_depth == DEPTH_NETHER:
            monster_types = ["magma_slime", "magma_slime", "undead"]
        # Undead are night creatures: on the overworld they never spawn
        # while it's day (or dawn/dusk). Underground is_night() is always
        # True, so dungeons keep spawning them at any time.
        if not DayNightClock.is_night(self._playtime, is_underground=is_underground):
            monster_types = [t for t in monster_types if t != "undead"]
        monsters_dir = self.project_dir / "assets" / "monster"

        # Water symbol — monsters must not spawn on it. Same flat
        # retro tile model / local-set pattern the one-time chunk
        # spawn (_load_overworld_viewport) already uses for this exact
        # check, kept local here for the same reason: it's a small,
        # cheap literal, not something enough call sites share to be
        # worth hoisting to module scope.
        _WATER = {"~", "H"}

        for _ in range(self.MONSTER_SPAWN_ATTEMPTS_PER_WAVE):
            if self._ambient_monster_count() >= self.MONSTER_SPAWN_POPULATION_CAP:
                break

            angle = random.uniform(0.0, math.tau)
            dist  = random.uniform(inner_px, outer_px)
            cand_x = px + math.cos(angle) * dist
            cand_y = py + math.sin(angle) * dist
            tx, ty = int(cand_x // ts), int(cand_y // ts)

            if self.world.is_blocked_tile(tx, ty):
                continue
            row = self.world.rows[ty] if 0 <= ty < len(self.world.rows) else ""
            if 0 <= tx < len(row) and row[tx] in _WATER:
                continue
            if self._is_position_lit(cand_x, cand_y):
                continue
            if self.villages.protected_tile(tx, ty):
                continue        # no ambient spawns inside / right around an elf village

            too_close_to_monster = False
            for m in self.monsters:
                if math.hypot(m.rect.centerx - cand_x, m.rect.centery - cand_y) < ts * 1.5:
                    too_close_to_monster = True
                    break
            if too_close_to_monster:
                continue

            mtype = random.choice(monster_types)
            cls = MONSTER_CLASSES[mtype]
            m = cls((cand_x, cand_y), ts, monsters_dir, scale=self.display_scale)
            m._world_px = float(cand_x)
            m._world_py = float(cand_y)
            self.monsters.append(m)

    # Same shape as the monster spawn constants just above, tuned down
    # for a passive animal that should read as "a few sheep dotted
    # around a field", not a full second monster population.
    SHEEP_SPAWN_INTERVAL_S = 10.0
    SHEEP_SPAWN_ATTEMPTS_PER_WAVE = 4
    SHEEP_SPAWN_POPULATION_CAP = 10
    SHEEP_SPAWN_INNER_TILES = 20          # a fixed ring in tiles, like the monsters' (see above)
    SHEEP_SPAWN_OUTER_TILES = 28

    def _tick_sheep_spawning(self, dt: float):
        """
        Same ring-around-the-player wave spawner as
        _tick_monster_spawning just above, with the differences that
        actually make it a passive overworld animal rather than a
        hostile mob:
          - overworld only — sheep never appear at any dungeon depth
            at all, checked via self.current_depth
          - grass tiles only (world_map's "." floor symbol)
          - NO light check — real Minecraft passive mobs spawn in
            broad daylight same as in the dark, unlike hostile mobs;
            _is_position_lit is deliberately not consulted here
          - its own, much lower population cap (SHEEP_SPAWN_POPULATION_CAP
            vs MONSTER_SPAWN_POPULATION_CAP) — a field with a handful of
            sheep reads right; forty of them would not

        Note on scope: this is the ONLY source of new sheep in the game
        — unlike monsters, sheep aren't part of a chunk's baked-in
        monster_placements from world generation, so a chunk you're
        seeing for the very first time won't already have sheep on it;
        they turn up gradually the longer you spend in the overworld.
        See the assistant's note on this choice if you'd rather have
        them baked into generation instead.
        """
        if self.world is None or self.player is None:
            return
        if self.current_depth != DEPTH_OVERWORLD:
            return
        self._sheep_spawn_timer += dt
        if self._sheep_spawn_timer < self.SHEEP_SPAWN_INTERVAL_S:
            return
        self._sheep_spawn_timer = 0.0

        if len(self.sheep) >= self.SHEEP_SPAWN_POPULATION_CAP:
            return

        ts = self.tile_size
        inner_px = self.SHEEP_SPAWN_INNER_TILES * ts
        outer_px = self.SHEEP_SPAWN_OUTER_TILES * ts

        px, py = self.player.rect.center
        animal_dir = self.project_dir / "assets" / "animal"
        from dungeonscraft.entities.animal_registry import ANIMAL_CLASSES   # sheep + cows: same list, same spawner
        Sheep, Cow, Chicken = ANIMAL_CLASSES["sheep"], ANIMAL_CLASSES["cow"], ANIMAL_CLASSES["chicken"]

        for _ in range(self.SHEEP_SPAWN_ATTEMPTS_PER_WAVE):
            if len(self.sheep) >= self.SHEEP_SPAWN_POPULATION_CAP:
                break

            angle = random.uniform(0.0, math.tau)
            dist  = random.uniform(inner_px, outer_px)
            cand_x = px + math.cos(angle) * dist
            cand_y = py + math.sin(angle) * dist
            tx, ty = int(cand_x // ts), int(cand_y // ts)

            if self.world.is_blocked_tile(tx, ty):
                continue
            row = self.world.rows[ty] if 0 <= ty < len(self.world.rows) else ""
            if not (0 <= tx < len(row)) or row[tx] != ".":
                continue

            too_close = False
            for s in self.sheep:
                if math.hypot(s.rect.centerx - cand_x, s.rect.centery - cand_y) < ts * 1.5:
                    too_close = True
                    break
            if too_close:
                continue

            if random.random() < self.CHICKEN_SPAWN_CHANCE:
                animal_cls = Chicken
            else:
                animal_cls = Cow if random.random() < self.COW_SPAWN_CHANCE else Sheep
            s = animal_cls((cand_x, cand_y), ts, animal_dir, scale=self.display_scale)
            s._world_px = float(cand_x)
            s._world_py = float(cand_y)
            self.sheep.append(s)

    # How far (in tiles) to scan for active fire sources when computing
    # ambient-sound distance. Must comfortably exceed
    # SoundManager.FIRE_MAX_RANGE_TILES so a fire doesn't briefly go
    # unheard for a frame right as the player crosses into range while
    # walking toward it — the actual audible falloff is still entirely
    # controlled by SoundManager, this is just "don't bother looking
    # farther than this, it can't possibly be audible from here."
    FIRE_SOUND_SCAN_MARGIN_TILES = 2

    def _tick_fire_ambience(self, dt: float):
        """
        Distance-attenuated looping crackle for campfires and burning
        furnaces — Minecraft-style: strong up close, fades with distance,
        silent past SoundManager.FIRE_MAX_RANGE_TILES. Deliberately does
        NOT include torches (only campfire/furnace were asked for).

        Finds the CLOSEST currently-active source (by straight-line
        distance in tiles) and hands that single distance to
        sound.update_fire_ambience() each frame — with multiple fires
        burning at once, the nearest one dominates perceived loudness,
        which is both the simplest model and a reasonable approximation
        of how it'd actually sound.

        Campfires live in world.objects, already keyed by LOCAL tile
        coords (same coordinate frame as player.rect) — no conversion
        needed, same as _tick_fire_particles above. Burning furnaces live
        in self._furnace_state, keyed by STABLE WORLD coords (see
        _wkey's docstring) since that dict must survive chunk-viewport
        shifts a furnace's on-screen local coords would not — so each
        candidate's (wx, wy) is converted back to local via
        _world_to_local before the distance check, exactly the reverse
        of how _wkey produces that key in the first place.
        """
        if self.world is None or self.player is None:
            self.sound.update_fire_ambience(dt, None)
            return

        ts = self.tile_size
        max_range_px = (self.sound.FIRE_MAX_RANGE_TILES +
                        self.FIRE_SOUND_SCAN_MARGIN_TILES) * ts
        px, py = self.player.rect.center

        nearest_px = None   # nearest distance found so far, in PIXELS
        nearest_dx = 0.0    # that source's horizontal offset from the player, in px (for panning)

        # ── Campfires (always active once placed — no fuel/on-off state) ──
        # Only the tiles within earshot are looked at, not every object of the loaded map.
        _r = int(max_range_px // ts) + 2
        _ptx, _pty = int(px // ts), int(py // ts)
        for (tx, ty), symbol in window_items(self.world.objects, _ptx - _r, _ptx + _r, _pty - _r, _pty + _r):
            if symbol not in ("K", "Ck"):
                continue
            cx = tx * ts + ts // 2
            cy = ty * ts + ts // 2
            d = math.hypot(cx - px, cy - py)
            if d <= max_range_px and (nearest_px is None or d < nearest_px):
                nearest_px = d
                nearest_dx = cx - px

        # ── Burning furnaces only (fuel_t > 0 — same signal the burning
        # sprite swap and fire-particle spawner both already use) ──
        for (wx, wy, depth), state in self._furnace_state.items():
            if depth != self.current_depth or state["fuel_t"] <= 0:
                continue
            gx, gy = self._world_to_local(wx, wy)
            cx = gx * ts + ts // 2
            cy = gy * ts + ts // 2
            d = math.hypot(cx - px, cy - py)
            if d <= max_range_px and (nearest_px is None or d < nearest_px):
                nearest_px = d
                nearest_dx = cx - px

        nearest_tiles = None if nearest_px is None else nearest_px / ts
        self.sound.update_fire_ambience(dt, nearest_tiles, nearest_dx / ts)

    def smelt_progress_fraction(self, tile: tuple[int, int]) -> float:
        """0.0-1.0 progress of the currently smelting item, for the UI's
        progress arrow. 0 if nothing is smelting."""
        state = self._furnace_state.get(self._wkey(tile))
        if not state or state["input"] is None:
            return 0.0
        from dungeonscraft.gameplay.crafting import SMELT_RECIPES, is_smeltable, CAULDRON_RECIPES
        inp = state["input"]
        if state.get("kind") == "cauldron":
            if inp[0] not in CAULDRON_RECIPES or state.get("bottles") is None:
                return 0.0
            return max(0.0, min(1.0, state["smelt_t"] / CAULDRON_RECIPES[inp[0]][1]))
        if not is_smeltable(inp[0]):
            return 0.0
        _, _, seconds_needed = SMELT_RECIPES[inp[0]]
        return max(0.0, min(1.0, state["smelt_t"] / seconds_needed))

    def fuel_fraction(self, tile: tuple[int, int]) -> float:
        """0.0-1.0 remaining burn time of the current fuel, for the UI's
        flame icon. 0 if nothing is burning."""
        state = self._furnace_state.get(self._wkey(tile))
        if not state or state["fuel_t"] <= 0:
            return 0.0
        from dungeonscraft.gameplay.crafting import FUEL_BURN_SECONDS, CAULDRON_FUEL
        # Approximate against the most recent fuel type if known, else coal.
        fuel = state["fuel"]
        if state.get("kind") == "cauldron":
            ref = CAULDRON_FUEL.get(fuel[0], 24.0) if fuel else 24.0
        else:
            ref = FUEL_BURN_SECONDS.get(fuel[0], 8.0) if fuel else 8.0
        return max(0.0, min(1.0, state["fuel_t"] / ref))

    def _furnace_routes(self, name: str, is_cauldron: bool) -> list:
        """The furnace/cauldron slots a shift-clicked item may go to, in
        priority order (empty list = it belongs in neither).

        Fuel comes FIRST for anything that can burn: wood and planks are
        there to be burned, and smelting wood into charcoal is the secondary
        use -- so a log only goes to the input slot when the fuel slot can't
        take it (e.g. it already holds coal). Everything else just goes to
        the one slot it fits."""
        if is_cauldron:
            if crafting.is_cauldron_ingredient(name):
                return ["input"]
            if name == crafting.CAULDRON_ACCEPTS_BOTTLES:
                return ["bottles"]
            if crafting.is_cauldron_fuel(name):
                return ["fuel"]
            return []
        routes = []
        if crafting.is_valid_fuel(name):
            routes.append("fuel")        # burning is the primary use
        if crafting.is_smeltable(name):
            routes.append("input")       # smelting (e.g. wood -> charcoal) is secondary
        return routes

    def _furnace_shift_from_player(self, state: dict, idx: int, is_cauldron: bool):
        item = self._slots[idx]
        if item is None:
            return
        name, cnt = item
        routes = self._furnace_routes(name, is_cauldron)
        if not routes:
            self.inv_system.quick_move_hotbar_main(idx)
            return
        cap = crafting.stack_limit_for(name)
        # First slot in priority order that takes at least some of the stack;
        # whatever it can't hold stays in the inventory slot (nothing is lost).
        for key in routes:
            cell = [state[key]]
            remaining, _t = slot_rules.move_item_stack_to(cell, [0], name, cnt, cap)
            if remaining < cnt:
                state[key] = cell[0]
                self._slots[idx] = (name, remaining) if remaining > 0 else None
                return

    def _furnace_shift_from_slot(self, state: dict, key: str):
        item = state[key]
        if item is None:
            return
        name, cnt = item
        leftover, _t = self.inv_system.deliver_to_player(name, cnt, reverse=(key == "output"))
        if leftover < cnt:
            self._check_recipe_unlocks(name)
        state[key] = (name, leftover) if leftover > 0 else None

    def _handle_furnace_click(self, mouse_pos: tuple, button: int):
        """
        Furnace slot interaction:
          input  — accepts any smeltable item
          fuel   — accepts any valid fuel item
          output — extraction only, nothing can be placed into it
        Same LMB (whole stack) / RMB (larger half) semantics as everywhere
        else, with an implicit reject if the item doesn't belong in the
        slot (the drag just doesn't drop, exactly like the anvil/table
        rejecting a non-matching craft).
        """
        from dungeonscraft.gameplay import crafting
        if self._open_furnace_tile is None:
            return
        state = self._furnace_state.setdefault(self._wkey(self._open_furnace_tile), self._new_furnace_state())

        sw = self.screen.get_width()
        sh = self.screen.get_height()
        is_cauldron = state.get("kind") == "cauldron"
        f_rects  = self.ui.furnace_rects(sw, sh, cauldron=is_cauldron)
        inv_rects = self.ui.inv_rects(sw, sh)
        hb_rects  = self.ui.hotbar_rects(sw, sh)

        shifted = bool(pygame.key.get_mods() & pygame.KMOD_SHIFT)

        key = None
        for k, rect in f_rects.items():
            if rect.collidepoint(mouse_pos):
                key = k
                break

        if key is not None:
            def accepts(name):
                if is_cauldron:
                    if key == "input":
                        return crafting.is_cauldron_ingredient(name)
                    if key == "bottles":
                        return name == crafting.CAULDRON_ACCEPTS_BOTTLES
                    if key == "fuel":
                        return crafting.is_cauldron_fuel(name)
                    return False
                if key == "input":
                    return crafting.is_smeltable(name)
                if key == "fuel":
                    return crafting.is_valid_fuel(name)
                return False  # output never accepts placement

            # Shift-click a furnace slot: straight to the inventory (the
            # result fills the hotbar right->left first, like Minecraft).
            if shifted and self._dragging is None:
                self._furnace_shift_from_slot(state, key)
                self._sync_slots_to_inv()
                return

            # Minecraft: you can't place into the result slot, but clicking it
            # with the SAME item in hand collects as much as fits onto the cursor.
            if key == "output" and self._dragging is not None:
                name, cnt = self._dragging
                target = state["output"]
                if target is not None and target[0] == name:
                    take = min(target[1], crafting.stack_limit_for(name) - cnt)
                    if take > 0:
                        self._dragging = (name, cnt + take)
                        state["output"] = (name, target[1] - take) if target[1] - take > 0 else None
                self._sync_slots_to_inv()
                return

            # RMB onto a DIFFERENT item while holding a stack swaps (like LMB).
            if button == 3 and self._dragging is not None:
                _t = state[key]
                if _t is not None and _t[0] != self._dragging[0]:
                    button = 1

            if button == 1:
                if self._dragging is None:
                    if state[key] is not None:
                        self._dragging      = state[key]
                        self._drag_src      = None
                        self._drag_src_area = f"furnace_{key}"
                        state[key] = None
                else:
                    name, cnt = self._dragging
                    target = state[key]
                    if key == "output":
                        return  # can't place into output
                    if not accepts(name):
                        return  # reject — leave item in hand
                    if target is None or target[0] == name:
                        new_target, leftover = crafting.merge_stack(target, name, cnt)
                        state[key] = new_target
                        self._dragging = (name, leftover) if leftover > 0 else None
                        if self._dragging is None:
                            self._drag_src      = None
                            self._drag_src_area = None
                    else:
                        state[key]      = self._dragging
                        self._dragging  = target
            elif button == 3:
                if self._dragging:
                    if key == "output" or not accepts(self._dragging[0]):
                        return
                    name, cnt = self._dragging
                    target = state[key]
                    if target is None or target[0] == name:
                        new_target, unplaced = crafting.merge_stack(target, name, 1)
                        if unplaced == 0:   # the single item actually fit
                            state[key] = new_target
                            remaining = cnt - 1
                            self._dragging = (name, remaining) if remaining > 0 else None
                            if self._dragging is None:
                                self._drag_src      = None
                                self._drag_src_area = None
                        # else: slot already at cap — reject, nothing changes
                else:
                    item = state[key]
                    if item is not None:
                        name, cnt = item
                        taken, left = slot_rules.half_split(cnt)   # larger half
                        self._dragging      = (name, taken)
                        self._drag_src      = None
                        self._drag_src_area = f"furnace_{key}"
                        state[key] = (name, left) if left > 0 else None
            self._sync_slots_to_inv()
            return

        # ── Player hotbar / grid (same generic logic as chest/table) ──
        all_rects = (
            [(r, "player", 9 + i) for i, r in enumerate(inv_rects)] +
            [(r, "player", i)     for i, r in enumerate(hb_rects)]
        )
        clicked_idx = None
        for rect, _area, idx in all_rects:
            if rect.collidepoint(mouse_pos):
                clicked_idx = idx
                break

        if clicked_idx is None:
            if not self.ui.furnace_panel_bounds(sw, sh, cauldron=is_cauldron).collidepoint(mouse_pos):
                self._throw_dragging_to_ground()
            return

        # Shift-click an inventory slot: Minecraft routes it to the right
        # furnace slot (smeltable -> input, fuel -> fuel); anything else moves
        # hotbar <-> main grid.
        if shifted and self._dragging is None:
            self._furnace_shift_from_player(state, clicked_idx, is_cauldron)
            self._sync_slots_to_inv()
            return
        if button == 3 and self._dragging is not None:
            _t = self._slots[clicked_idx]
            if _t is not None and _t[0] != self._dragging[0]:
                button = 1

        if button == 1:
            if self._dragging is None:
                if self._slots[clicked_idx] is not None:
                    self._dragging      = self._slots[clicked_idx]
                    self._drag_src      = clicked_idx
                    self._drag_src_area = "player"
                    self._slots[clicked_idx] = None
            else:
                target    = self._slots[clicked_idx]
                name, cnt = self._dragging
                if (target is not None and target[0] == name
                        and self._player_slot_merge_blocked("player", clicked_idx)):
                    pass  # locked on one side or the other — refuse
                elif target is None or target[0] == name:
                    was_empty = target is None
                    prior_src = self._drag_src if self._drag_src_area == "player" else None
                    new_target, leftover = crafting.merge_stack(target, name, cnt)
                    self._slots[clicked_idx] = new_target
                    self._dragging = (name, leftover) if leftover > 0 else None
                    if self._dragging is not None:
                        self._drag_src      = clicked_idx
                        self._drag_src_area = "player"
                    else:
                        if was_empty and prior_src is not None:
                            self._on_torch_relocated(prior_src, clicked_idx)
                        self._drag_src      = None
                        self._drag_src_area = None
                else:
                    self._slots[clicked_idx] = self._dragging
                    self._dragging = target
        elif button == 3:
            if self._dragging:
                target    = self._slots[clicked_idx]
                name, cnt = self._dragging
                if (target is not None and target[0] == name
                        and self._player_slot_merge_blocked("player", clicked_idx)):
                    pass  # locked on one side or the other — refuse
                elif target is None or target[0] == name:
                    was_empty = target is None
                    prior_src = self._drag_src if self._drag_src_area == "player" else None
                    new_target, unplaced = crafting.merge_stack(target, name, 1)
                    if unplaced == 0:
                        self._slots[clicked_idx] = new_target
                        remaining = cnt - 1
                        self._dragging = (name, remaining) if remaining > 0 else None
                        if self._dragging is None:
                            if was_empty and prior_src is not None:
                                self._on_torch_relocated(prior_src, clicked_idx)
                            self._drag_src      = None
                            self._drag_src_area = None
                    # else: slot at cap — reject, nothing changes
            else:
                item = self._slots[clicked_idx]
                if item is not None:
                    name, cnt = item
                    taken, left = slot_rules.half_split(cnt)   # larger half
                    self._dragging      = (name, taken)
                    self._drag_src      = clicked_idx
                    self._drag_src_area = "player"
                    self._slots[clicked_idx] = (name, left) if left > 0 else None

        self._sync_slots_to_inv()

    # ── Crafting table (3x3) ─────────────────────────────────────────────

    def _open_crafting_table(self, tile: tuple[int, int]):
        """Open the 3x3 crafting UI anchored at the table at `tile`."""
        self._open_table_tile = tile
        self.crafting_table_open = True
        self._refresh_recipe_unlocks()
        self._close_inventory()   # returns craft-grid items / held drag first
        self.chest_open = False
        self.furnace_open = False
        self.anvil_open = False
        self._table_grid_uses = [None] * 9
        self._drag_uses = None

    def _close_crafting_table(self):
        """Close the 3x3 crafting UI. Any items left in the grid are
        returned to the player inventory (nothing is lost)."""
        if self._dragging is not None:
            self._anvil_return_item(self._dragging[0], self._dragging[1], self._drag_uses)
            self._dragging = None
            self._drag_src = None
            self._drag_src_area = None
        self._drag_uses = None
        for i, slot in enumerate(self._craft_grid_table):
            if slot is not None:
                self._anvil_return_item(slot[0], slot[1], self._table_grid_uses[i])
                self._craft_grid_table[i] = None
        self._table_grid_uses = [None] * 9
        self.crafting_table_open = False
        self._open_table_tile = None
        self.recipe_book_open = False   # book can't outlive its station

    # ── Anvil (3x3, metal tools/armor only) ──────────────────────────────

    def _open_anvil(self, tile: tuple[int, int]):
        """Open the 3x3 anvil UI at the anvil placed at `tile`. Crafting:
        only recipes in crafting.CRAFTING_RECIPES_ANVIL (iron/gold tools and
        armor). Repairing: see "Anvil repair" below."""
        self._open_anvil_tile = tile
        self.anvil_open = True
        self._refresh_recipe_unlocks()
        self._close_inventory()   # returns craft-grid items / held drag first
        self.chest_open = False
        self.furnace_open = False
        self.crafting_table_open = False
        self._anvil_grid_uses = [None] * 9
        self._drag_uses = None

    def _close_anvil(self):
        """Close the anvil UI, returning any leftover grid contents and
        dragged item to the player inventory (a worn tool keeps its wear)."""
        if self._dragging is not None:
            self._anvil_return_item(self._dragging[0], self._dragging[1], self._drag_uses)
            self._dragging = None
            self._drag_src = None
            self._drag_src_area = None
        self._drag_uses = None
        for i, slot in enumerate(self._craft_grid_anvil):
            if slot is not None:
                self._anvil_return_item(slot[0], slot[1], self._anvil_grid_uses[i])
                self._craft_grid_anvil[i] = None
        self._anvil_grid_uses = [None] * 9
        self.anvil_open = False
        self._open_anvil_tile = None
        self.recipe_book_open = False   # book can't outlive its station

    # ── Anvil repair (the rules themselves live in anvil_repair.py) ──────
    #
    # Put a damaged iron/gold tool or armor piece in the anvil grid together
    # with its ingots (or a second copy of the same item) and the output slot
    # shows the repaired item, exactly like Minecraft's anvil. See
    # anvil_repair.py for what counts and how much gets restored.
    #
    # The catch is that this game tracks wear per player SLOT
    # (_tool_uses_remaining), not on the item, so a worn tool picked up and
    # dropped into the anvil would normally be forgotten and come out looking
    # brand-new -- there'd be nothing to repair. So while the anvil is open the
    # wear travels WITH the item, wherever it is:
    #     player slot   _tool_uses_remaining[slot]
    #     anvil cell    self._anvil_grid_uses[cell]
    #     cursor        self._drag_uses
    # _anvil_take_uses / _anvil_put_uses move it between those whenever an
    # item is picked up or set down on the anvil screen. None = undamaged.

    def _grid_uses(self, which: str) -> list:
        """The per-cell wear list of the crafting-table or anvil grid. Both
        stations carry an item's wear (tool uses, torch burn-down) along with
        it, so a used torch put in the table comes back just as used."""
        return self._anvil_grid_uses if which == "anvil" else self._table_grid_uses

    def _anvil_take_uses(self, area: str, idx: int, name: str):
        """Remove and return the wear of the tool/armor at (area, idx);
        None if it is undamaged."""
        if area == "player":
            return self._take_slot_wear(idx, name)
        if area in ("station_anvil", "station_table"):
            lst = self._grid_uses(area[len("station_"):])
            uses = lst[idx]
            lst[idx] = None
            return uses
        return None

    def _anvil_put_uses(self, area: str, idx: int, name: str, uses):
        """Record the wear of the tool/armor now at (area, idx). `uses` None
        means undamaged -- which also clears any stale entry left in that slot."""
        if area == "player":
            self._put_slot_wear(idx, name, uses)
        elif area in ("station_anvil", "station_table"):
            self._grid_uses(area[len("station_"):])[idx] = uses

    def _anvil_return_item(self, name: str, count: int, uses=None):
        """Give an item from the anvil screen back to the player. A tool or
        armor piece goes into its own slot with its wear recorded on that
        exact slot; anything that doesn't fit is tossed at the player's feet
        rather than lost."""
        if self._durability_max_for(name) is not None or uses is not None:
            for _ in range(count):
                leftover, slot = self.inv_system.add_item_to_empty_slot_only(name, 1)
                if slot is None or leftover:
                    if name == "torch":
                        self._toss_item_in_front(name, 1, torch_seconds_remaining=uses)
                    else:
                        self._toss_item_in_front(name, 1, uses_remaining=uses)
                else:
                    self._anvil_put_uses("player", slot, name, uses)
                    self._check_recipe_unlocks(name)
            return
        leftover = self._add_item(name, count)
        if leftover > 0:
            self._toss_item_in_front(name, leftover)

    def _anvil_uses_of_cell(self, cell: int):
        if self._craft_grid_anvil[cell] is None:
            return None
        return self._anvil_grid_uses[cell]

    def _anvil_repair_plan(self):
        """The repair the anvil grid currently describes, or None."""
        return anvil_repair.plan_repair(self._craft_grid_anvil, self._anvil_uses_of_cell)

    def _anvil_grid_durability_lookup(self) -> dict:
        """{cell: (remaining, max)} for worn gear in the anvil grid (drives the
        durability bars and tooltips there)."""
        lookup = {}
        for cell, slot in enumerate(self._craft_grid_anvil):
            if slot is None:
                continue
            max_uses = self._durability_max_for(slot[0])
            uses = self._anvil_grid_uses[cell]
            if max_uses is not None and uses is not None and uses < max_uses:
                lookup[cell] = (uses, max_uses)
        return lookup

    def _anvil_repair_tooltip(self, plan) -> list:
        """Hover text for the output slot when it shows a repair."""
        name = ITEM_NAMES.get(plan.item, plan.item.replace("_", " ").title())
        lines = [name, f"Repair: {plan.old_uses} -> {plan.new_uses} / {plan.max_uses}"]
        if plan.kind == "material":
            ingot = ITEM_NAMES.get(plan.material, plan.material.replace("_", " ").title())
            lines.append(f"Uses {plan.materials_used} {ingot}")
        else:
            lines.append("Combines both items (+12% bonus)")
        return lines

    def _take_anvil_repair(self, shifted: bool) -> bool:
        """Click on the anvil's output slot while it shows a repair: consume
        the inputs and hand over the repaired item (to the cursor, or -- with
        shift held -- straight into the inventory). Returns False, leaving
        everything untouched, if there is no repair or nowhere to put it."""
        plan = self._anvil_repair_plan()
        if plan is None:
            return False
        to_inventory = shifted and any(s is None for s in self._slots)
        if not to_inventory and self._dragging is not None:
            return False                       # the cursor must be empty to take it
        new_uses = None if plan.is_full else plan.new_uses

        grid = self._craft_grid_anvil
        for cell in plan.item_cells:           # the damaged item(s) are used up...
            grid[cell] = None
            self._anvil_grid_uses[cell] = None
        left = plan.materials_used             # ...and only as many ingots as were needed
        for cell in plan.material_cells:
            if left <= 0:
                break
            name, cnt = grid[cell]
            take = min(cnt, left)
            left -= take
            grid[cell] = (name, cnt - take) if cnt - take > 0 else None

        if to_inventory:
            leftover, slot = self.inv_system.add_item_to_empty_slot_only(plan.item, 1)
            if slot is not None and not leftover:
                self._anvil_put_uses("player", slot, plan.item, new_uses)
                return True
            # (should not happen -- a free slot was just confirmed -- but the
            # inputs are already spent, so never let the result be lost)
        if self._dragging is None:
            self._dragging      = (plan.item, 1)
            self._drag_src      = None
            self._drag_src_area = None
            self._drag_uses     = new_uses
        else:
            self._toss_item_in_front(plan.item, 1, uses_remaining=new_uses)
        return True

    # ── Shared "close whatever panel is open" — used by E and ESC alike ──

    def _any_inventory_panel_open(self) -> bool:
        """True if the plain inventory OR any station screen (chest,
        crafting table, anvil, furnace, sign editor) is currently open."""
        return (self.inventory_open or self.chest_open or self.crafting_table_open
                or self.anvil_open or self.furnace_open or self.sign_editor_open
                or self.book_ui.open or self.enchant_ui.open
                or self.trade_open or self.standing_open)

    def _close_inventory(self):
        """Close the plain inventory screen. Any item being dragged, and
        anything left sitting in the always-available 2x2 craft grid, is
        returned to the player's inventory first — mirrors
        _close_crafting_table()/_close_anvil() so the basic craft grid
        doesn't silently keep holding items across a close/reopen."""
        self.inv_system.close_inventory()
        self.inventory_open = False

    def _close_open_panel(self):
        """Close whichever inventory-like screen is currently open, via
        its own proper close method (so a dragged item or grid contents
        get returned rather than silently flipping a flag). Same
        priority order everywhere this matters — E and ESC both call
        this rather than duplicating the chain.

        Sign editor checked FIRST, ahead of even chest — while typing on
        a sign, E/ESC should always mean "I'm done editing this sign"
        and commit the text, never something else entirely (e.g. if a
        sign editor were somehow open at the same time as another panel,
        which shouldn't normally happen given _open_sign_editor's own
        mutual-exclusion closes, but this ordering makes that impossible
        to get wrong regardless)."""
        if self.enchant_ui.open:
            self.enchant_ui.close()
        elif self.book_ui.open:
            self.book_ui.close_saving()   # (typing/Esc are handled inside BookUI; this is the safety net)
        elif self.sign_editor_open:
            self._close_sign_editor(save=True)
        elif self.trade_open:
            self._close_trade()
        elif self.standing_open:
            self._close_standing()
        elif self.chest_open:
            self._close_chest()
        elif self.crafting_table_open:
            self._close_crafting_table()
        elif self.anvil_open:
            self._close_anvil()
        elif self.furnace_open:
            self._close_furnace()
        elif self.inventory_open:
            self._close_inventory()

    # ── Villager trading window ─────────────────────────────────────────

    def _open_trade(self, villager) -> None:
        """Open the trade window with an elf villager (called by
        VillageManager.interact once it has decided the villager will trade)."""
        if self._any_inventory_panel_open():
            self._close_open_panel()          # one panel at a time, like the stations
        self.recipe_book_open = False
        self.trade_open = True
        self._trade_villager = villager
        self.trade_panel.open()

    def _close_trade(self) -> None:
        self.trade_open = False
        self._trade_villager = None

    # ── Village-standing page (V) ───────────────────────────────────────

    def _open_standing(self) -> None:
        """Open the village-standing page. Only from plain gameplay: never on top of another
        screen, while asleep, paused or dead."""
        if (self._any_inventory_panel_open() or self.game_over or self.paused
                or (self.player is not None and self.player.sleeping)):
            return
        self.recipe_book_open = False
        self.standing_open = True
        self.standing_panel.open()
        self.sound.play_open_inventory()

    def _close_standing(self) -> None:
        self.standing_open = False

    def _ambient_monster_count(self) -> int:
        """Live monsters that count against the ambient-spawn population cap.
        Village residents (persistent) don't -- a busy village must not starve
        the night's spawns."""
        return sum(1 for m in self.monsters if not getattr(m, "persistent", False))

    def _handle_station_click(self, mouse_pos: tuple, button: int, which: str):
        """
        Shared click handler for the Crafting Table and Anvil screens —
        both are a 3x3 grid + output slot + player inventory/hotbar, the
        only difference being which recipe list feeds the output
        (CRAFTING_RECIPES_TABLE vs CRAFTING_RECIPES_ANVIL, so the anvil
        can only ever produce iron/gold tools and armor).
        """
        import pygame
        from dungeonscraft.gameplay.crafting import CRAFTING_RECIPES_TABLE_FULL, CRAFTING_RECIPES_ANVIL

        if which == "anvil":
            grid, size, recipes = self._craft_grid_anvil, 3, CRAFTING_RECIPES_ANVIL
        else:
            grid, size, recipes = self._craft_grid_table, 3, CRAFTING_RECIPES_TABLE_FULL

        sw = self.screen.get_width()
        sh = self.screen.get_height()
        grid_rects = self.ui.station_craft_rects(sw, sh, size)
        out_rect   = self.ui.station_output_rect(sw, sh, size)
        inv_rects  = self.ui.inv_rects(sw, sh)
        hb_rects   = self.ui.hotbar_rects(sw, sh)

        # Wear (tool uses / torch burn-down) travels with an item through BOTH
        # stations, so a used torch put in the table comes back just as used.
        gu = self._grid_uses(which)
        for _c in range(len(grid)):
            if grid[_c] is None:
                gu[_c] = None          # drop stale entries (e.g. cells a craft just emptied)

        mods    = pygame.key.get_mods()
        shifted = bool(mods & pygame.KMOD_SHIFT)

        # ── Output slot: craft (or, at the anvil, take a repair) ──
        # Minecraft: shift-click crafts everything that fits and sends each
        # batch to the inventory (hotbar right->left first). A plain click
        # takes one craft onto the cursor, or adds it to a matching stack on
        # the cursor -- but only if the combined stack still fits.
        if out_rect.collidepoint(mouse_pos):
            if which == "anvil" and self._anvil_repair_plan() is not None:
                self._take_anvil_repair(shifted)
                self._sync_slots_to_inv()
                return
            if shifted:
                self.inv_system.shift_craft_all(
                    grid, size, recipes, lambda n, c: self._check_recipe_unlocks(n))
            elif self._dragging is None:
                result = crafting.craft_consume(grid, size, recipes)
                if result:
                    self._dragging      = result
                    self._drag_src      = None
                    self._drag_src_area = None
                    self._check_recipe_unlocks(result[0])
            else:
                name, cnt = self._dragging
                preview = crafting.craft_preview(grid, size, recipes)
                if (preview and preview[0] == name
                        and cnt + preview[1] <= crafting.stack_limit_for(name)):
                    result = crafting.craft_consume(grid, size, recipes)
                    if result:
                        self._dragging = (name, cnt + result[1])
                        self._check_recipe_unlocks(name)
            self._sync_slots_to_inv()
            return

        # ── NxN grid cells: plain slots, any item allowed ──
        for i, rect in enumerate(grid_rects):
            if not rect.collidepoint(mouse_pos):
                continue
            # Minecraft: RMB onto a DIFFERENT item while holding a stack swaps.
            if button == 3 and self._dragging is not None:
                _t = grid[i]
                if _t is not None and _t[0] != self._dragging[0]:
                    button = 1
            if shifted and self._dragging is None:
                self._station_shift_from_grid(which, grid, i)
            elif button == 1:
                if self._dragging is None:
                    if grid[i] is not None:
                        self._dragging      = grid[i]
                        self._drag_src      = i
                        self._drag_src_area = f"station_{which}"
                        grid[i] = None
                        self._drag_uses = self._anvil_take_uses(f"station_{which}", i, self._dragging[0])
                else:
                    target    = grid[i]
                    name, cnt = self._dragging
                    if (target is not None and target[0] == name
                            and (self._drag_uses is not None or gu[i] is not None)):
                        pass  # a worn item can't be merged into a stack -- refuse
                    elif target is None or target[0] == name:
                        new_target, leftover = crafting.merge_stack(target, name, cnt)
                        grid[i] = new_target
                        self._dragging = (name, leftover) if leftover > 0 else None
                        if leftover == 0:
                            if target is None:
                                gu[i] = self._drag_uses
                            self._drag_uses = None
                        if self._dragging is not None:
                            self._drag_src      = i
                            self._drag_src_area = f"station_{which}"
                        else:
                            self._drag_src      = None
                            self._drag_src_area = None
                    else:
                        grid[i] = self._dragging
                        self._dragging = target
                        # swap the two items' wear along with them
                        self._drag_uses, gu[i] = gu[i], self._drag_uses
            elif button == 3:
                if self._dragging:
                    target    = grid[i]
                    name, cnt = self._dragging
                    if (target is not None and target[0] == name
                            and (self._drag_uses is not None or gu[i] is not None)):
                        pass  # a worn item can't be merged into a stack -- refuse
                    elif target is None or target[0] == name:
                        new_target, unplaced = crafting.merge_stack(target, name, 1)
                        if unplaced == 0:
                            grid[i] = new_target
                            remaining = cnt - 1
                            self._dragging = (name, remaining) if remaining > 0 else None
                            if target is None:
                                gu[i] = self._drag_uses
                            if remaining <= 0:
                                self._drag_uses = None
                            if self._dragging is None:
                                self._drag_src      = None
                                self._drag_src_area = None
                        # else: slot at cap — reject, nothing changes
                else:
                    item = grid[i]
                    if item is not None:
                        name, cnt = item
                        taken, left = slot_rules.half_split(cnt)   # larger half
                        self._dragging      = (name, taken)
                        self._drag_src      = i
                        self._drag_src_area = f"station_{which}"
                        grid[i] = (name, left) if left > 0 else None
                        if left <= 0:
                            self._drag_uses = self._anvil_take_uses(f"station_{which}", i, name)
            self._sync_slots_to_inv()
            return

        # ── Player hotbar / grid ──
        all_rects = (
            [(r, 9 + i) for i, r in enumerate(inv_rects)] +
            [(r, i)     for i, r in enumerate(hb_rects)]
        )
        clicked_idx = None
        for rect, idx in all_rects:
            if rect.collidepoint(mouse_pos):
                clicked_idx = idx
                break

        if clicked_idx is None:
            if not self.ui.station_panel_bounds(sw, sh, size).collidepoint(mouse_pos):
                self._throw_dragging_to_ground()
                self._drag_uses = None
            return

        # At the anvil, a tool's wear is carried along with it as it moves
        # between slots, the cursor and the anvil grid (see "Anvil repair").
        anvil = True   # wear is carried through BOTH stations (see gu above)

        # Shift-click an inventory slot: into the 3x3 grid first (Minecraft),
        # and only if the grid takes none of it, hotbar <-> main grid.
        if shifted and self._dragging is None:
            self._station_shift_from_player(which, clicked_idx)
            self._sync_slots_to_inv()
            return
        if button == 3 and self._dragging is not None:
            _t = self._slots[clicked_idx]
            if _t is not None and _t[0] != self._dragging[0]:
                button = 1

        if button == 1:
            if self._dragging is None:
                if self._slots[clicked_idx] is not None:
                    self._dragging      = self._slots[clicked_idx]
                    self._drag_src      = clicked_idx
                    self._drag_src_area = "player"
                    self._slots[clicked_idx] = None
                    if anvil:
                        self._drag_uses = self._anvil_take_uses("player", clicked_idx, self._dragging[0])
            else:
                target    = self._slots[clicked_idx]
                name, cnt = self._dragging
                if (target is not None and target[0] == name
                        and self._player_slot_merge_blocked("player", clicked_idx)):
                    pass  # locked on one side or the other — refuse
                elif target is None or target[0] == name:
                    was_empty = target is None
                    prior_src = self._drag_src if self._drag_src_area == "player" else None
                    new_target, leftover = crafting.merge_stack(target, name, cnt)
                    self._slots[clicked_idx] = new_target
                    self._dragging = (name, leftover) if leftover > 0 else None
                    if anvil and leftover == 0:
                        if was_empty:
                            self._anvil_put_uses("player", clicked_idx, name, self._drag_uses)
                        self._drag_uses = None
                    if self._dragging is not None:
                        self._drag_src      = clicked_idx
                        self._drag_src_area = "player"
                    else:
                        if was_empty and prior_src is not None:
                            self._on_torch_relocated(prior_src, clicked_idx)
                        self._drag_src      = None
                        self._drag_src_area = None
                else:
                    self._slots[clicked_idx] = self._dragging
                    self._dragging = target
                    if anvil:
                        # the item going in keeps its wear; the one coming out takes its own
                        carried = self._drag_uses
                        self._drag_uses = self._anvil_take_uses("player", clicked_idx, target[0])
                        self._anvil_put_uses("player", clicked_idx, name, carried)
        elif button == 3:
            if self._dragging:
                target    = self._slots[clicked_idx]
                name, cnt = self._dragging
                if (target is not None and target[0] == name
                        and self._player_slot_merge_blocked("player", clicked_idx)):
                    pass  # locked on one side or the other — refuse
                elif target is None or target[0] == name:
                    was_empty = target is None
                    prior_src = self._drag_src if self._drag_src_area == "player" else None
                    new_target, unplaced = crafting.merge_stack(target, name, 1)
                    if unplaced == 0:
                        self._slots[clicked_idx] = new_target
                        remaining = cnt - 1
                        self._dragging = (name, remaining) if remaining > 0 else None
                        if anvil:
                            if was_empty:
                                self._anvil_put_uses("player", clicked_idx, name, self._drag_uses)
                            if remaining <= 0:
                                self._drag_uses = None
                        if self._dragging is None:
                            if was_empty and prior_src is not None:
                                self._on_torch_relocated(prior_src, clicked_idx)
                            self._drag_src      = None
                            self._drag_src_area = None
                    # else: slot at cap — reject, nothing changes
            else:
                item = self._slots[clicked_idx]
                if item is not None:
                    name, cnt = item
                    taken, left = slot_rules.half_split(cnt)   # larger half
                    self._dragging      = (name, taken)
                    self._drag_src      = clicked_idx
                    self._drag_src_area = "player"
                    self._slots[clicked_idx] = (name, left) if left > 0 else None
                    if anvil and left <= 0:
                        self._drag_uses = self._anvil_take_uses("player", clicked_idx, name)

        self._sync_slots_to_inv()

    def _station_shift_from_grid(self, which: str, grid: list, i: int):
        """Shift-click a crafting-grid cell: send the stack to the inventory,
        main grid first then hotbar (Minecraft). What doesn't fit stays in the
        cell. A worn item (damaged tool, used torch) takes a slot of its own
        and its wear travels with it."""
        item = grid[i]
        if item is None:
            return
        name, cnt = item
        gu = self._grid_uses(which)
        uses = gu[i]
        if uses is not None or (which == "anvil" and self._durability_max_for(name) is not None):
            leftover, touched = self.inv_system.deliver_to_player(name, cnt, allow_merge=False)
            if not leftover and touched:
                self._anvil_put_uses("player", touched[-1][0], name, uses)
                grid[i] = None
                gu[i] = None
                self._check_recipe_unlocks(name)
            return
        leftover, _t = self.inv_system.deliver_to_player(name, cnt)
        if leftover < cnt:
            self._check_recipe_unlocks(name)
        grid[i] = (name, leftover) if leftover > 0 else None
        if grid[i] is None:
            gu[i] = None

    def _station_shift_from_player(self, which: str, idx: int):
        """Shift-click an inventory slot while a crafting table / anvil is
        open. Minecraft sends it into the 3x3 grid first (top up matching
        stacks, then the first empty cells); only if the grid takes none of it
        does it fall back to hotbar <-> main grid. A worn item (used torch,
        damaged tool) goes into an EMPTY cell and its wear goes with it."""
        item = self._slots[idx]
        if item is None:
            return
        name, cnt = item
        grid = self._craft_grid_anvil if which == "anvil" else self._craft_grid_table
        gu = self._grid_uses(which)
        worn = self._wear_peek("player", idx, item) is not None
        remaining, touched = slot_rules.move_item_stack_to(
            grid, range(len(grid)), name, cnt, crafting.stack_limit_for(name),
            can_merge=(lambda c: False) if worn else (lambda c: gu[c] is None))
        if remaining < cnt:
            if worn and remaining == 0 and touched:
                gu[touched[0][0]] = self._anvil_take_uses("player", idx, name)
            self._slots[idx] = (name, remaining) if remaining > 0 else None
            return
        self.inv_system.quick_move_hotbar_main(idx)

    def _apply_book_recipe_to_grid(self, output_item: str, which: str, fill_max: bool = False):
        """
        Click a recipe in the book: fill the currently-open station's
        3x3 grid with it — matches the wiki's own description exactly
        ("Clicking on an item in the list puts all available materials
        in the crafting grid"), including the "available" qualifier:
        this fills with however much of each ingredient the player
        actually HAS, even if that's less than the shape needs (the
        output slot then simply won't produce anything yet, same as if
        the player had manually placed a partial, incomplete set of
        ingredients — no special "insufficient materials" state to
        track separately here).

        Whatever's currently IN the grid (and anything being dragged)
        is returned to the player's inventory first, via the exact same
        _add_item calls _close_crafting_table/_close_anvil already use
        for the same purpose — so switching from one book recipe to
        another, or from a manual arrangement to a book recipe, never
        loses or duplicates anything.

        `which` is "table" or "anvil", same meaning as
        _handle_station_click's own `which` parameter — selects which
        of the two separate 3x3 grids and which recipe list to look the
        recipe up against. Silently does nothing if `output_item` isn't
        found in that station's own recipe list (e.g. the book somehow
        got out of sync, or a table recipe was clicked while the anvil
        screen is what's actually open) rather than raising, since a
        failed click here is a UI-only inconvenience, not a state
        corruption risk.

        `fill_max` (Shift+click, like Minecraft): instead of ONE set of ingredients, put in as
        many sets as the inventory can pay for (capped by the stack limit of each cell), so a
        following Shift+click on the result slot crafts the most that is possible.  If not even
        one full set is affordable it behaves like a normal click (places what is available).
        """
        if which == "anvil":
            grid, recipes = self._craft_grid_anvil, crafting.CRAFTING_RECIPES_ANVIL
        else:
            grid, recipes = self._craft_grid_table, crafting.CRAFTING_RECIPES_TABLE_FULL

        # Some outputs have several recipes (Suspicious Stew: one per flower). The book
        # lists them as ONE row; here we gather every variant of it.
        variants = [r for r in recipes if r.output == output_item]
        if not variants:
            return

        # Remember the full shape for the faded ghost preview. A cell where the variants
        # differ (the flower slot) gets a TUPLE of every option: the UI cycles through
        # them and its tooltip lists them all (like Minecraft's recipe book).
        ghost = [None] * 9
        for r in variants:
            for gy, grow in enumerate(r.shape):
                for gx, ing in enumerate(grow):
                    if ing is None or gy >= 3 or gx >= 3:
                        continue
                    cur = ghost[gy * 3 + gx]
                    if cur is None:
                        ghost[gy * 3 + gx] = ing
                    elif ing != cur and ing not in (cur if isinstance(cur, tuple) else (cur,)):
                        ghost[gy * 3 + gx] = (cur if isinstance(cur, tuple) else (cur,)) + (ing,)
        self._recipe_ghost = ghost

        # Return whatever's currently in play back to the player first
        # — identical to _close_crafting_table/_close_anvil's own
        # "nothing is lost" cleanup, just without actually closing the
        # station screen itself.
        anvil = True   # both stations hand worn items back with their wear intact
        gu = self._grid_uses(which)
        if self._dragging is not None:
            if anvil:
                self._anvil_return_item(self._dragging[0], self._dragging[1], self._drag_uses)
                self._drag_uses = None
            else:
                self._add_item(self._dragging[0], self._dragging[1])
            self._dragging = None
            self._drag_src = None
            self._drag_src_area = None
        for i, slot in enumerate(grid):
            if slot is not None:
                if anvil:
                    self._anvil_return_item(slot[0], slot[1], gu[i])
                    gu[i] = None
                else:
                    self._add_item(slot[0], slot[1])
                grid[i] = None

        # Pick the variant to fill in: the one using the most ingredients the player
        # actually HAS (so a stew is built with a flower from their inventory). If they
        # have none, the first variant is used and the ghost cycles through every flower.
        def _owned_cells(r):
            return sum(1 for row in r.shape for ing in row
                       if ing is not None and self.inv_system.count_item(ing) > 0)
        recipe = max(variants, key=_owned_cells)

        # How many full sets go into the grid: 1 normally; with Shift as many as the inventory
        # pays for.  Every cell of a shape holds exactly 1 per set, so a cell gets `sets` items
        # (and never more than its stack limit -- tools / full buckets / stews stay at 1).
        sets = 1
        if fill_max:
            need = recipe.ingredient_counts()             # items of each kind per set
            affordable = min(self.inv_system.count_item(ing) // cnt for ing, cnt in need.items())
            limit = min(crafting.stack_limit_for(ing) for ing in need)
            if affordable >= 1:
                sets = min(affordable, limit)

        # Place whatever's available, one recipe cell at a time — shape
        # rows/cols map directly onto the 3-wide grid's row-major index
        # (recipe.shape is at most 3x3, same grid size both stations
        # use, so no offset/centering math is needed the way
        # find_matching_recipe_and_offset needs it for a LARGER grid
        # than the shape — these are always the same size).
        for sy, row in enumerate(recipe.shape):
            for sx, ingredient in enumerate(row):
                if ingredient is None:
                    continue
                have = self.inv_system.count_item(ingredient)
                if have <= 0:
                    continue
                # A recipe never needs more than 1 of the same
                # ingredient in a single cell (this game's shapes are
                # always drawn with each cell needing exactly 1, same
                # as every existing Recipe(...) definition in
                # crafting.py) — so one SET is 1 per cell; Shift+click
                # asks for `sets` sets at once (see above).
                taken = self.inv_system.remove_items_by_name(ingredient, sets)
                if taken > 0:
                    idx = sy * 3 + sx
                    grid[idx] = (ingredient, taken)

        self._sync_slots_to_inv()

    def _paste_into_sign(self, text: str) -> None:
        """Fill the sign from the active line down; long text carries onto the next lines."""
        row = self._sign_edit_active_line
        for i, part in enumerate(text.strip("\n").split("\n")):
            if i:
                row += 1
            while part and row < self.SIGN_MAX_LINES:
                room = self.SIGN_MAX_LINE_CHARS - len(self._sign_edit_lines[row])
                self._sign_edit_lines[row] += part[:room]
                part = part[room:]
                if part:
                    row += 1
        self._sign_edit_active_line = min(row, self.SIGN_MAX_LINES - 1)

    def _toggle_recipe_book(self):
        """The book-icon button next to either station's grid — opens
        (resetting to the "All" tab and no scroll, per recipe_book_open's
        own init comment) or closes the book. Only ever called while
        crafting_table_open or anvil_open is already True (the button
        that calls this doesn't exist otherwise — see
        _draw_recipe_book_button in ui.py), so there's no separate
        "which station" bookkeeping needed here at all."""
        self.recipe_book_open = not self.recipe_book_open
        if self.recipe_book_open:
            self._recipe_book_category = "all"
            self._recipe_book_scroll = 0
        self._recipe_search = ""
        self._recipe_search_focus = False

    def _recipe_search_key(self, event) -> None:
        """A key pressed while the recipe book's search box has the cursor."""
        text = self._recipe_search
        if event.key == pygame.K_ESCAPE:
            text = ""
            self._recipe_search_focus = False
        elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self._recipe_search_focus = False
        elif clipboard.is_paste(event):
            text += clipboard.get_line()
        elif event.key == pygame.K_BACKSPACE:
            text = text[:-1]
        elif event.unicode and event.unicode.isprintable():
            text += event.unicode
        text = text[:24]
        if text != self._recipe_search:
            self._recipe_search = text
            self._recipe_book_scroll = 0

    def _recipe_book_visible_recipes(self) -> list:
        """Every recipe matching the current tab, filtered to whichever
        station is actually open (a table recipe list should never show
        up while the anvil book is open, and vice versa), unlocked ones
        first — real Minecraft doesn't reorder by unlocked/locked at all
        (it just doesn't SHOW locked ones), but this implementation
        shows locked recipes too, greyed out, as a deliberate difference
        (see draw_recipe_book's own docstring in ui.py for why), so
        ordering unlocked-first keeps the recipes the player can
        actually use from being scattered among ones they can't yet."""
        station_recipes = (
            crafting.CRAFTING_RECIPES_ANVIL if self.anvil_open
            else crafting.CRAFTING_RECIPES_TABLE_FULL
        )
        query = self._recipe_search.strip().lower()
        cat = "all" if query else self._recipe_book_category   # a search looks in every tab
        # Locked recipes are hidden completely (vanilla Minecraft
        # behaviour): you only ever see what you have discovered.
        # One row per output item: Suspicious Stew has one recipe per flower
        # (any flower works when crafting), but the book lists it only once.
        matching = []
        seen_outputs = set()
        for r in station_recipes:
            if (r.output in self._unlocked_recipes
                    and (cat == "all" or crafting.RECIPE_CATEGORY.get(r.output) == cat)
                    and r.output not in seen_outputs
                    and query in ITEM_NAMES.get(r.output, r.output.replace("_", " ")).lower()):
                seen_outputs.add(r.output)
                matching.append(r)
        return matching

    def _handle_recipe_book_click(self, mouse_pos: tuple) -> bool:
        """
        LMB only (the caller already restricts to button==1 — a
        catalog/book has no meaningful right-click action the way item
        slots do). Returns True if the click was actually consumed by
        the book's own UI (button, a tab, a recipe row, a scroll arrow,
        or empty space inside the panel bounds) so the caller knows to
        `continue` rather than also handing this same click to the
        station's own grid/inventory click handling underneath. Returns
        False for a click anywhere OUTSIDE the panel bounds entirely —
        that's genuinely not this book's click, and must fall through
        to normal station handling so the grid/inventory stay clickable
        while the book happens to be open.

        Uses self.ui.recipe_book_layout directly — same layout function
        draw_recipe_book/draw_recipe_book_button call — so a click and
        the pixels it's clicking on can never disagree about where
        anything is.
        """
        size = CRAFT_ANVIL_SIZE if self.anvil_open else CRAFT_TABLE_SIZE
        sw, sh = self.screen.get_width(), self.screen.get_height()
        num_categories = len(crafting.BOOK_CATEGORIES)
        recipes = self._recipe_book_visible_recipes() if self.recipe_book_open else []
        layout = self.ui.recipe_book_layout(sw, sh, size, num_categories, len(recipes))

        if layout["button"].collidepoint(mouse_pos):
            self._toggle_recipe_book()
            return True

        if not self.recipe_book_open:
            return False

        self._recipe_search_focus = layout["search"].collidepoint(mouse_pos)
        if self._recipe_search_focus:
            return True

        for (cat_id, _label), rect in zip(crafting.BOOK_CATEGORIES, layout["tabs"]):
            if rect.collidepoint(mouse_pos):
                if self._recipe_search:            # picking a tab ends the search
                    self._recipe_search = ""
                    self._recipe_book_scroll = 0
                if cat_id != self._recipe_book_category:
                    self._recipe_book_category = cat_id
                    self._recipe_book_scroll = 0   # new tab starts at the top,
                                                    # same reasoning as opening
                                                    # the book itself resetting
                                                    # scroll — a stale offset
                                                    # from a differently-sized
                                                    # previous tab could easily
                                                    # land past the new tab's
                                                    # own last page
                return True

        if len(recipes) > self.ui.RECIPE_BOOK_ROWS_VISIBLE:
            if layout["scroll_up"].collidepoint(mouse_pos):
                if self._recipe_book_scroll > 0:
                    self._recipe_book_scroll -= 1
                return True
            if layout["scroll_down"].collidepoint(mouse_pos):
                if self._recipe_book_scroll + self.ui.RECIPE_BOOK_ROWS_VISIBLE < len(recipes):
                    self._recipe_book_scroll += 1
                return True

        visible = recipes[self._recipe_book_scroll:
                          self._recipe_book_scroll + self.ui.RECIPE_BOOK_ROWS_VISIBLE]
        for i, rect in enumerate(layout["rows"]):
            if i >= len(visible):
                break
            if rect.collidepoint(mouse_pos):
                recipe = visible[i]
                if recipe.output in self._unlocked_recipes:
                    which = "anvil" if self.anvil_open else "table"
                    # Minecraft: Shift+click a recipe fills the grid with as many sets as the
                    # inventory allows (then Shift+click the result to craft them all).
                    shifted = bool(pygame.key.get_mods() & pygame.KMOD_SHIFT)
                    self._apply_book_recipe_to_grid(recipe.output, which, fill_max=shifted)
                # A click on a LOCKED row is still consumed (returns
                # True) rather than falling through — same reasoning as
                # empty panel space above: nothing should happen, but
                # nothing underneath should react to it either.
                return True

        # Anywhere else INSIDE the panel bounds (a gap between rows,
        # margins, etc.) — consumed as a no-op. Anywhere OUTSIDE the
        # panel — genuinely not the book's click at all, so this must
        # return False here, not True, or every click on the station's
        # own grid/inventory while the book happens to be open would be
        # silently swallowed by this method instead of ever reaching
        # _handle_station_click.
        return layout["panel"].collidepoint(mouse_pos)

    # ── Wear inside a chest ─────────────────────────────────────────────
    # A chest slot is (name, count) or, for a worn tool/armor piece or a burned-down torch,
    # (name, count, wear) -- wear = remaining uses (int) or burn seconds (torch). Worn items
    # never stack (tools hold 1; a worn torch always sits alone), so a 3-tuple is count 1 and
    # never merges. The player's own slots keep using the per-slot tracking dicts; the chest
    # screen moves wear between the two explicitly (pick up = take, set down = put), and
    # self._drag_wear carries it on the cursor in between.

    def _player_wear_put(self, idx: int, name: str, wear) -> None:
        """Record `wear` for the item now in player slot idx (None = unworn: clears both dicts)."""
        self._torch_seconds_remaining.pop(idx, None)
        self._tool_uses_remaining.pop(idx, None)
        if wear is None:
            return
        if name == "torch":
            self._torch_seconds_remaining[idx] = (name, wear)
        else:
            self._tool_uses_remaining[idx] = (name, wear)

    def _wear_peek(self, area: str, idx: int, item):
        """Wear of `item` at (area, idx) WITHOUT removing it; None = unworn."""
        if item is None:
            return None
        if area == "chest":
            return item[2] if len(item) > 2 else None
        if item[0] == "torch":
            return self._torch_tracked_seconds(idx)
        tracked = self._tool_uses_remaining.get(idx)
        return tracked[1] if tracked is not None and tracked[0] == item[0] else None

    def _wear_take(self, area: str, idx: int, item):
        """Wear of `item` at (area, idx), removing a player slot's entry; None = unworn."""
        wear = self._wear_peek(area, idx, item)
        if area != "chest":
            self._torch_seconds_remaining.pop(idx, None)
            self._tool_uses_remaining.pop(idx, None)
        return wear

    def _chest_merge_blocked(self, area: str, idx: int, target) -> bool:
        """Same-name merge refused because either side is worn (wear is per item, a stack can't hold it)."""
        if target is None:
            return False
        if self._drag_wear is not None:
            return True
        if area == "chest":
            return len(target) > 2
        return self._is_torch_slot_locked(idx)

    def _return_worn_item(self, name: str, count: int, wear) -> None:
        """Hand an item (possibly worn) back to the player: its wear is recorded on the slot it
        lands in; with no room it is tossed at the player's feet, wear intact."""
        if wear is None:
            leftover = self._add_item(name, count)
            if leftover:
                self._toss_item_in_front(name, leftover)
            return
        leftover, slot = self.inv_system.add_item_to_empty_slot_only(name, 1)
        if slot is None or leftover:
            self._toss_item_in_front(name, 1,
                                     torch_seconds_remaining=wear if name == "torch" else None,
                                     uses_remaining=wear if name != "torch" else None)
            return
        self._player_wear_put(slot, name, wear)
        self._check_recipe_unlocks(name)

    def _handle_chest_click(self, mouse_pos: tuple, button: int):
        """
        LMB drag-and-drop between chest slots and player inventory/hotbar.
        RMB: take the larger half / place one (same as regular inventory).
        Shift+click: quick-move to the other panel, Minecraft's order.

        Slot index encoding:
          0  .. CHEST_SIZE-1  = chest slots
          CHEST_SIZE ..       = player slots (same as _slots indices,
                                offset by CHEST_SIZE for hit-testing)

        Durability: a worn item keeps its wear everywhere it goes on this screen -- see
        "Wear inside a chest" above. Picking one up TAKES its wear onto the cursor
        (self._drag_wear); setting it down PUTS it on the destination slot.
        """
        from dungeonscraft.ui.ui import HOTBAR_SLOTS, INV_ROWS, INV_COLS
        CHEST_SIZE = self.ui.chest_rows * self.ui.chest_cols
        KEEP = object()                        # "leave this slot's wear alone"

        sw = self.screen.get_width()
        sh = self.screen.get_height()

        chest_rects = self.ui.chest_inv_rects(sw, sh)
        inv_rects   = self.ui.inv_rects(sw, sh)
        hb_rects    = self.ui.hotbar_rects(sw, sh)

        # Build unified hit-test list: (rect, area, local_idx)
        all_rects = (
            [(r, "chest",  i)                      for i, r in enumerate(chest_rects)] +
            [(r, "player", HOTBAR_SLOTS + i)        for i, r in enumerate(inv_rects)]  +
            [(r, "player", i)                       for i, r in enumerate(hb_rects)]
        )

        area = None
        local_idx = None
        for rect, a, li in all_rects:
            if rect.collidepoint(mouse_pos):
                area      = a
                local_idx = li
                break

        # ── Slot accessors ────────────────────────────────────────────
        def _get(a, i):
            if a == "chest":
                return self._chest_slots[i] if i < len(self._chest_slots) else None
            return self._slots[i]

        def _set(a, i, val, wear=KEEP):
            """Write a slot. `wear` (when given) is the wear of the item written there:
            None = unworn. A chest slot stores it in its tuple, a player slot in the tracking dicts."""
            if val is not None:
                val = (val[0], val[1])
            if a == "chest":
                if i < len(self._chest_slots):
                    if val is not None and wear is not KEEP and wear is not None:
                        val = (val[0], val[1], wear)
                    self._chest_slots[i] = val
            else:
                self._slots[i] = val
                if wear is not KEEP:
                    self._player_wear_put(i, val[0] if val else "", None if val is None else wear)
            self._sync_slots_to_inv()

        def _clear_cursor():
            self._dragging      = None
            self._drag_src      = None
            self._drag_src_area = None
            self._drag_wear     = None

        # ── Click outside: throw the dragged stack onto the ground ────
        if local_idx is None:
            if not self.ui.chest_panel_bounds(sw, sh).collidepoint(mouse_pos):
                if self._dragging is not None and self._drag_wear is not None:
                    name, cnt = self._dragging
                    wear = self._drag_wear
                    self._toss_item_in_front(name, cnt,
                                             torch_seconds_remaining=wear if name == "torch" else None,
                                             uses_remaining=wear if name != "torch" else None)
                    _clear_cursor()
                else:
                    self._throw_dragging_to_ground()
            return

        mods    = pygame.key.get_mods()
        shifted = bool(mods & pygame.KMOD_SHIFT)

        # A bookshelf only accepts books: refuse any placement/swap from the
        # cursor into its slots. Picking items UP out of it is still allowed.
        if (self._dragging is not None and area == "chest"
                and not self._chest_accepts(self._dragging[0])):
            return

        # ── Shift+click: quick-move to the other panel (Minecraft's rules) ──
        # chest -> player fills the hotbar right->left first, then the main
        # grid bottom-up; player -> chest fills the chest from its first slot.
        # Whatever doesn't fit stays where it was -- nothing is ever deleted.
        if shifted and self._dragging is None:
            item = _get(area, local_idx)
            if item is not None:
                name, cnt = item[0], item[1]
                wear = self._wear_peek(area, local_idx, item)
                dest_area = "player" if area == "chest" else "chest"
                if dest_area == "chest" and not self._chest_accepts(name):
                    return          # a bookshelf only takes books

                if dest_area == "player":
                    if wear is None:
                        leftover, _t = self.inv_system.deliver_to_player(name, cnt, reverse=True)
                        if leftover < cnt:
                            self._check_recipe_unlocks(name)
                        _set(area, local_idx, (name, leftover) if leftover > 0 else None, None)
                    else:
                        # A worn item needs a slot of its own to keep its wear
                        leftover, touched = self.inv_system.deliver_to_player(
                            name, 1, reverse=True, allow_merge=False)
                        if not leftover and touched:
                            self._player_wear_put(touched[-1][0], name, wear)
                            self._check_recipe_unlocks(name)
                            _set(area, local_idx, None, None)
                        # else: no room -- it stays in the chest
                else:
                    # Move into chest — find first available chest slot(s),
                    # capped per-slot same as _add_item, splitting across
                    # multiple chest slots if one alone can't hold it all.
                    if wear is not None:
                        for ci in range(len(self._chest_slots)):
                            if self._chest_slots[ci] is None:
                                self._chest_slots[ci] = (name, cnt, wear)
                                _set(area, local_idx, None, None)
                                break
                        # else: chest full -- leave the item where it is
                    else:
                        cap = self._chest_slot_cap(name)
                        remaining = cnt
                        for ci in range(len(self._chest_slots)):
                            if remaining <= 0:
                                break
                            s_ = self._chest_slots[ci]
                            if s_ is not None and s_[0] == name and len(s_) == 2:   # never merge into a worn one
                                space = cap - s_[1]
                                if space <= 0:
                                    continue
                                take = min(space, remaining)
                                self._chest_slots[ci] = (name, s_[1] + take)
                                remaining -= take
                        if remaining > 0:
                            for ci in range(len(self._chest_slots)):
                                if remaining <= 0:
                                    break
                                if self._chest_slots[ci] is None:
                                    take = min(cap, remaining)
                                    self._chest_slots[ci] = (name, take)
                                    remaining -= take
                        moved = cnt - remaining
                        if moved >= cnt:
                            _set(area, local_idx, None, None)
                        elif moved > 0:
                            _set(area, local_idx, (name, remaining), None)
                        # If chest is full (moved == 0), leave the item where it is
            self._sync_slots_to_inv()
            return

        # Minecraft: right-clicking a DIFFERENT item while holding a stack
        # swaps them, exactly like a left-click does.
        if button == 3 and self._dragging is not None:
            _t = _get(area, local_idx)
            if _t is not None and _t[0] != self._dragging[0]:
                button = 1

        # ── LMB: pick up / place / swap ───────────────────────────────
        if button == 1:
            if self._dragging is None:
                item = _get(area, local_idx)
                if item is not None:
                    self._drag_wear     = self._wear_take(area, local_idx, item)
                    self._dragging      = (item[0], item[1])
                    self._drag_src      = local_idx
                    self._drag_src_area = area
                    _set(area, local_idx, None, None)
            else:
                target     = _get(area, local_idx)
                name, cnt  = self._dragging
                if target is not None and target[0] == name and self._chest_merge_blocked(area, local_idx, target):
                    pass  # a worn item on either side never merges — refuse
                elif target is None or target[0] == name:
                    was_empty = target is None
                    # Merge stacks, respecting the per-item cap (and the
                    # shelf's one-book-per-slot cap when one is open)
                    new_target, leftover = crafting.merge_stack(
                        target, name, cnt,
                        cap=self._chest_slot_cap(name) if area == "chest" else None)
                    _set(area, local_idx, new_target, self._drag_wear if was_empty else None)
                    if leftover > 0:
                        self._dragging      = (name, leftover)
                        self._drag_src      = local_idx
                        self._drag_src_area = area
                        self._drag_wear     = None
                    else:
                        _clear_cursor()
                else:
                    # Swap: each item takes its own wear with it
                    target_wear = self._wear_take(area, local_idx, target)
                    _set(area, local_idx, self._dragging, self._drag_wear)
                    src_a, src_i = self._drag_src_area, self._drag_src
                    if (src_a in ("chest", "player") and src_i is not None
                            and (src_a, src_i) != (area, local_idx)
                            and _get(src_a, src_i) is None):
                        _set(src_a, src_i, target, target_wear)
                        _clear_cursor()
                    else:
                        # The source slot was refilled meanwhile: the other
                        # item goes on the cursor (Minecraft) instead of
                        # overwriting -- and deleting -- what's there.
                        self._dragging      = (target[0], target[1])
                        self._drag_wear     = target_wear
                        self._drag_src      = local_idx
                        self._drag_src_area = area

        # ── RMB: place one / pick up one ──────────────────────────────
        elif button == 3:
            if self._dragging:
                # Place exactly one from the held stack into this slot
                target    = _get(area, local_idx)
                name, cnt = self._dragging
                if target is not None and target[0] == name and self._chest_merge_blocked(area, local_idx, target):
                    pass  # a worn item on either side never merges — refuse
                elif target is None or target[0] == name:
                    was_empty = target is None
                    new_target, unplaced = crafting.merge_stack(
                        target, name, 1,
                        cap=self._chest_slot_cap(name) if area == "chest" else None)
                    if unplaced == 0:
                        _set(area, local_idx, new_target, self._drag_wear if was_empty else None)
                        remaining = cnt - 1
                        if remaining <= 0:
                            _clear_cursor()
                        else:
                            self._dragging = (name, remaining)
                    # else: slot at cap — reject, nothing changes
            else:
                # No item held — pick up ONE from this slot
                item = _get(area, local_idx)
                if item is not None:
                    name, cnt = item[0], item[1]
                    # A worn item is always a single one, so picking "one" takes its wear too
                    taken, left = slot_rules.half_split(cnt)   # Minecraft: the larger half
                    self._drag_wear     = self._wear_take(area, local_idx, item) if cnt == 1 else None
                    self._dragging      = (name, taken)
                    self._drag_src      = local_idx
                    self._drag_src_area = area
                    _set(area, local_idx, (name, left) if left > 0 else None, None)

        self._sync_slots_to_inv()

    def _handle_drag_motion(self, mouse_pos: tuple):
        """
        Called on every MOUSEMOTION while a drag-paint button is held
        (self._drag_button is not None — see inventory.py's
        start_drag_paint) and one of chest/table/anvil/plain-inventory
        is open. Routes to whichever screen is ACTUALLY open right now
        and paints one item into whatever NEW slot the cursor entered,
        via the exact same merge_stack-based single-item-placement
        rule the click handlers already use for a plain RMB click (see
        _place_one_during_drag below) — drag-painting can never do
        anything a single RMB click on that same slot couldn't already
        do, it's just doing several of them automatically.

        Plain inventory (self.inventory_open) delegates straight to
        inv_system.handle_drag_motion — that screen's slots (hotbar,
        main grid, the basic 2x2) all live on Inventory itself already,
        so there's no reason to re-implement hit-testing for them here
        too. Chest/table/anvil paint into GamePanel's OWN grids
        (_chest_slots, _craft_grid_table, _craft_grid_anvil) instead,
        which Inventory has no knowledge of at all — hence this
        separate method for those three specifically, sharing the same
        _drag_button/_drag_visited bookkeeping via the forwarding
        properties above (so a single drag gesture is tracked as ONE
        drag regardless of which of these four screens it's painting
        into, matching how _dragging/_drag_src/_drag_src_area are
        already shared the same way).
        """
        if self._drag_button is None or self._dragging is None:
            return

        if self.inventory_open:
            self.inv_system.handle_drag_motion(mouse_pos)
            return

        # Drag-painting is disabled while a bookshelf is open: its slots take
        # books only, and a drag gesture across the panel is too easy to misfire.
        if self.chest_open and self._chest_container != "chest":
            return

        sw, sh = self.screen.get_width(), self.screen.get_height()

        if self.chest_open:
            from dungeonscraft.ui.ui import HOTBAR_SLOTS
            chest_rects = self.ui.chest_inv_rects(sw, sh)
            inv_rects   = self.ui.inv_rects(sw, sh)
            hb_rects    = self.ui.hotbar_rects(sw, sh)
            all_rects = (
                [(r, "chest",  i)                for i, r in enumerate(chest_rects)] +
                [(r, "player", HOTBAR_SLOTS + i)  for i, r in enumerate(inv_rects)]  +
                [(r, "player", i)                 for i, r in enumerate(hb_rects)]
            )
        elif self.crafting_table_open or self.anvil_open:
            from dungeonscraft.ui.ui import HOTBAR_SLOTS
            which = "anvil" if self.anvil_open else "table"
            size = 3
            grid_rects = self.ui.station_craft_rects(sw, sh, size)
            inv_rects  = self.ui.inv_rects(sw, sh)
            hb_rects   = self.ui.hotbar_rects(sw, sh)
            all_rects = (
                [(r, f"station_{which}", i)      for i, r in enumerate(grid_rects)] +
                [(r, "player", 9 + i)             for i, r in enumerate(inv_rects)]  +
                [(r, "player", i)                 for i, r in enumerate(hb_rects)]
            )
        else:
            return

        for rect, area, idx in all_rects:
            if rect.collidepoint(mouse_pos):
                key = (area, idx)
                if key in self._drag_visited:
                    return
                self._drag_visited.add(key)
                self._place_one_during_drag(area, idx)
                return

    def _place_one_during_drag(self, area: str, idx: int):
        """
        The actual "put exactly one held item into this slot" operation
        for chest/station/plain-player-slot areas reached from
        _handle_drag_motion above — same rule, and the same rejection
        behavior (different item already there, or slot at stack cap),
        as a plain single RMB click on that slot already has, just
        factored out so drag-painting and a single click can't drift
        into two different rules over time.

        Deliberately does NOT handle area == "craft" (the basic 2x2
        grid) — that one lives entirely on Inventory and is handled by
        inv_system.handle_drag_motion instead (see _handle_drag_motion
        above); this method only covers the three area kinds that
        exist on GamePanel's own state (_chest_slots, _craft_grid_table,
        _craft_grid_anvil, _slots via "player").
        """
        if self._dragging is None:
            return
        name, cnt = self._dragging
        if area == "chest" and not self._chest_accepts(name):
            return          # a bookshelf only takes books

        if area == "chest":
            grid, i = self._chest_slots, idx
        elif area == "station_table":
            grid, i = self._craft_grid_table, idx
        elif area == "station_anvil":
            grid, i = self._craft_grid_anvil, idx
        elif area == "player":
            grid, i = self._slots, idx
        else:
            return

        target = grid[i]
        if target is not None and target[0] != name:
            return
        if self.chest_open and area in ("chest", "player"):
            if target is not None and self._chest_merge_blocked(area, i, target):
                return
        elif target is not None and self._player_slot_merge_blocked(area, i):
            return  # locked on one side or the other — refuse, same as
                     # the "different item" and "slot at cap" rejections
                     # just above/below
        was_empty = target is None
        prior_src = (self._drag_src if self._drag_src_area == "player"
                     and area == "player" else None)
        new_target, unplaced = crafting.merge_stack(
            target, name, 1,
            cap=self._chest_slot_cap(name) if area == "chest" else None)
        if unplaced != 0:
            return
        grid[i] = new_target
        remaining = cnt - 1
        chest_screen = self.chest_open and area in ("chest", "player")
        if chest_screen:
            # a worn item dragged across the chest screen keeps its wear
            wear = self._drag_wear if was_empty else None
            if area == "chest":
                if wear is not None:
                    grid[i] = (new_target[0], new_target[1], wear)
            else:
                self._player_wear_put(i, name, wear)
            if remaining <= 0:
                self._drag_wear = None
        if (self.anvil_open or self.crafting_table_open) and area in ("station_anvil", "station_table", "player"):
            # a worn tool dragged across the anvil screen keeps its wear
            if was_empty:
                self._anvil_put_uses(area, i, name, self._drag_uses)
            if remaining <= 0:
                self._drag_uses = None
        if remaining <= 0:
            if was_empty and prior_src is not None and not chest_screen:
                self._on_torch_relocated(prior_src, i)
            self._dragging      = None
            self._drag_src      = None
            self._drag_src_area = None
            self._drag_button   = None   # nothing left to paint with —
                                         # end the drag early, matching
                                         # inventory.py's own
                                         # _place_one_during_drag
        else:
            self._dragging = (name, remaining)
        self._sync_slots_to_inv()

    def _sync_slots_to_inv(self):
        """Rebuild the legacy self.inventory dict from self._slots.
        Thin forwarding wrapper — see _add_item's docstring for why
        this stays a real GamePanel method."""
        self.inv_system.sync_slots_to_inv()

    def _guard_player_in_wall(self) -> None:
        """Safety net run once per frame after everything that can move the player
        (walking, knockback, being pushed by mobs). If the player somehow ended the frame
        inside a solid tile/object after a clear frame, put it back where it last was
        clear -- so no combination of pushes can leave the player in or beyond a wall.
        Only acts on a SMALL jump (< 1.5 tiles): bigger changes are legitimate
        teleports (stairs, respawn, the viewport sliding to a new chunk) and are left
        alone, and it never runs while sleeping in a bed or dying."""
        p = self.player
        if p is None or p.dying or p.sleeping:
            self._player_safe_topleft = None
            return
        if p.riding:
            # A rider is carried by the cart (_sync_rider), so it can't "walk into" a wall. Another
            # cart counts as a solid body: without this skip the guard pulled the rider back to its
            # last clear spot every frame while two carts overlapped (the crossing glitch).
            self._player_safe_topleft = None
            return
        r = p.rect
        if not self.world.colliders_for_rect(r):
            self._player_safe_topleft = r.topleft
            return
        safe = getattr(self, "_player_safe_topleft", None)
        if safe is None:
            return
        if math.hypot(safe[0] - r.x, safe[1] - r.y) > self.tile_size * 1.5:
            self._player_safe_topleft = None          # a teleport / chunk shift, not a push
            return
        back = r.copy()
        back.topleft = safe
        if self.world.colliders_for_rect(back):
            return                                     # the old spot got built over: leave it
        p.rect.topleft = safe
        p.pos.update(float(safe[0]), float(safe[1]))
        p._knock_vel.update(0, 0)

    def _push_entity_by_rect(self, rect, dx: float, dy: float) -> float:
        """The player is walking into the entity that owns `rect`: shove it by
        (dx, dy) if it can go there. Works on any monster / elf / villager / sheep,
        like they already push the player. It only moves if the spot is free of
        walls, solid objects and other creatures (so nothing gets squeezed into a
        wall or another body); otherwise it stays put and the player is blocked
        exactly as before. A creature that is dying or reeling from a hit isn't
        pushed. Returns the distance it actually moved (0.0 if not)."""
        if dx == 0.0 and dy == 0.0:
            return 0.0
        owner = None
        for e in self.monsters:
            if e.rect is rect:
                owner = e
                break
        if owner is None:
            for e in self.sheep:
                if e.rect is rect:
                    owner = e
                    break
        if owner is None or owner.is_dying() or getattr(owner, "_knock_t", 0.0) > 0:
            return 0.0
        old_x, old_y = owner.pos.x, owner.pos.y
        cand = owner.rect.copy()
        cand.x = int(old_x + dx)
        cand.y = int(old_y + dy)
        if cand.topleft == owner.rect.topleft:
            # Sub-pixel shove: keep accumulating in pos so a slow push still adds up.
            owner.pos.x, owner.pos.y = old_x + dx, old_y + dy
            owner.rect.x, owner.rect.y = int(owner.pos.x), int(owner.pos.y)
            moved = math.hypot(dx, dy)
        else:
            if any(cand.colliderect(c) for c in self.world.colliders_for_rect(cand)):
                return 0.0
            for o in self.monsters:
                if o is not owner and not o.is_dying() and cand.colliderect(o.rect):
                    return 0.0
            for o in self.sheep:
                if o is not owner and not o.is_dying() and cand.colliderect(o.rect):
                    return 0.0
            owner.pos.x, owner.pos.y = old_x + dx, old_y + dy
            owner.rect.x, owner.rect.y = int(owner.pos.x), int(owner.pos.y)
            moved = math.hypot(dx, dy)
        if hasattr(owner, "_world_px"):          # keep the world-pixel tracking in step
            owner._world_px += owner.pos.x - old_x
            owner._world_py += owner.pos.y - old_y
        return moved

    def _collect_pickups_under_player(self, dt: float):
        """Tick every ground-item-drop's bounce physics, then auto-collect
        any that are close enough to the player and have cleared their
        short pickup delay (see item_drops.PICKUP_DELAY)."""
        is_wall_fn = self.world.is_wall_tile if self.world is not None else None
        # Matches the base_size formula at the actual draw call below —
        # kept identical on purpose so a drop's collision footprint and
        # its rendered sprite size never drift apart.
        drop_base_size = max(14, int(self.tile_size * 0.45))
        # "Loaded area" for the despawn clock = the active 3x3 chunk window, in
        # the same local pixel space the drops live in. Drops outside it are
        # frozen, like items in unloaded chunks in Minecraft.
        loaded_rect = None
        if self.world is not None:
            loaded_rect = (0.0, 0.0, float(self.world.w * self.tile_size), float(self.world.h * self.tile_size))
        self.item_drops.update(dt, self.current_depth, is_wall_fn=is_wall_fn, tile_size=self.tile_size,
                               sprite_size=drop_base_size, loaded_rect=loaded_rect,
                               flow_fn=self._item_flow_fn if self.world is not None else None)
        if self.player is None:
            return
        px, py = self.player.rect.center
        self.item_drops.collect_near(px, py, self.current_depth, self._add_item,
                                     on_collect=self.sound.play_pickup,
                                     add_tracked_torch_fn=self._add_tracked_torch,
                                     add_worn_item_fn=self._add_worn_item)

    def _spawn_item_drop(self, item_name: str, count: int, cx: float, cy: float,
                         direction: tuple[float, float] | None = None,
                         torch_seconds_remaining: float | None = None,
                         uses_remaining: int | None = None,
                         toss_scale: float = 1.0):
        """Spawn a physical, bouncy ground-item drop at pixel position
        (cx, cy) — mined blocks, monster kills, chest/furnace contents,
        and manual drops all funnel through here instead of teleporting
        straight into the inventory. Tagged with the CURRENT depth (see
        item_drops.py's module docstring) so it only shows up again on
        whichever depth it was actually dropped on.

        torch_seconds_remaining — see ItemDrop's own docstring for this
        same parameter; passed straight through. Optional, defaults to
        None (an ordinary drop). The two call sites in
        _hit_breakable_objects that break a torch with a recorded
        _placed_torch_seconds_remaining entry are the only callers that
        ever pass this.

        uses_remaining — the same idea for a worn TOOL or ARMOR PIECE:
        the durability it has left, so it is still worn when picked back
        up (see ItemDrop and _add_worn_item). Optional, defaults to None
        (an undamaged item). Passed by everything that puts a player's
        own gear on the ground: dying, the drop key, throwing an item out
        of the inventory window."""
        # tile_size/scale MUST be the live ones: a drop that believes it is on the default
        # 16 px grid computes a wrong ratio when the display scale changes (see
        # ItemDropSystem.rescale_positions) and ends up teleported far from where it was.
        self.item_drops.spawn(item_name, count, cx, cy, direction=direction, depth=self.current_depth,
                              tile_size=self.tile_size, scale=self.display_scale,
                              torch_seconds_remaining=torch_seconds_remaining,
                              uses_remaining=uses_remaining,
                              toss_scale=toss_scale)

    def _facing_vector(self) -> tuple[float, float]:
        return {"up": (0, -1), "down": (0, 1),
                "left": (-1, 0), "right": (1, 0)}.get(self.player.direction, (0, 1))

    def _toss_item_in_front(self, name: str, count: int, torch_seconds_remaining: float | None = None,
                            uses_remaining: int | None = None):
        """Spawn a bouncy ground-item drop just in front of the player,
        tossed toward wherever they're currently facing.

        uses_remaining — the remaining durability of a worn tool/armor
        piece being tossed (see _spawn_item_drop); None for anything else.

        torch_seconds_remaining — see ItemDrop's own docstring for this
        same parameter; passed straight through. Optional, defaults to
        None (an ordinary toss). Every caller that tosses a torch which
        might have real tracked burn-down passes it — see
        _perform_drop_item's own two branches and _on_offhand_torch_
        removed's overflow case, the actual places a torch can end up
        here (this method isn't itself torch-specific — it tosses
        anything — those callers are just the ones that ever need this
        particular argument)."""
        dir_vec = self._facing_vector()
        px, py = self.player.rect.center
        spawn_x = px + dir_vec[0] * self.tile_size * 0.5
        spawn_y = py + dir_vec[1] * self.tile_size * 0.5
        self._spawn_item_drop(name, count, spawn_x, spawn_y, direction=dir_vec,
                              torch_seconds_remaining=torch_seconds_remaining,
                              uses_remaining=uses_remaining)

    # ── Durability of items that leave / re-enter the player's slots ────────
    #
    # Wear is recorded per player SLOT (_tool_uses_remaining), so an item that
    # goes anywhere that can't be keyed by slot -- the ground -- has to take
    # its wear with it, and put it back where it lands when it is picked up.
    # These four helpers are that handoff.

    def _take_slot_wear(self, idx: int, name: str):
        """Remove and return the wear recorded for the tool/armor piece in
        player slot `idx` (None = undamaged). The slot is about to be empty,
        so any entry left there is cleared either way."""
        if name == "torch":
            # A torch's burn-down lives in its own dict (and is validated by
            # _torch_tracked_seconds); lift it out so it travels with the item.
            return self._wear_take("player", idx, (name, 1))
        tracked = self._tool_uses_remaining.pop(idx, None)
        if tracked is not None and tracked[0] == name:
            return tracked[1]
        return None

    def _put_slot_wear(self, idx: int, name: str, uses):
        """Record the wear of the tool/armor piece now in player slot `idx`.
        `uses` None = undamaged, which also clears any stale entry there."""
        self._player_wear_put(idx, name, uses)   # handles tools AND torches

    def _take_cursor_wear(self, area, src, name):
        """Inventory's take_tracked_uses callback: the wear of the item on
        the cursor, wherever that is recorded -- on the cursor itself while
        the anvil is open, otherwise still keyed to the slot it was picked up
        from."""
        if (self.anvil_open or self.crafting_table_open) and self._drag_uses is not None:
            uses, self._drag_uses = self._drag_uses, None
            return uses
        if area == "player" and src is not None:
            return self._take_slot_wear(src, name)
        return None

    def _add_worn_item(self, name: str, uses: int) -> int:
        """collect_near's add_worn_item_fn: pick a worn tool/armor piece up off
        the ground into its own empty slot, with its wear recorded on that slot.
        Returns how many of the 1 did NOT fit (the drop then stays on the
        ground, still worn)."""
        leftover, slot = self.inv_system.add_item_to_empty_slot_only(name, 1)
        if slot is None or leftover:
            return 1
        self._put_slot_wear(slot, name, max(1, int(uses)))
        self._check_recipe_unlocks(name)
        return 0

    def _perform_drop_item(self):
        """One 'drop' action: the WHOLE stack from a hovered slot if any
        inventory-like panel is open, otherwise ONE item from the
        selected hotbar slot. Called on the initial key-press AND
        repeatedly while the drop key is held (see DROP_REPEAT_*).

        Either branch hands the dropped torch's tracked burn-down (if
        any) straight to the ground drop — see _toss_item_in_front and,
        beyond it, ItemDrop's own docstring in item_drops.py — so
        dropping a used torch this way no longer quietly comes back
        fresh, matching every other way a tracked torch can leave the
        inventory (see _placed_torch_seconds_remaining's own comment in
        __init__ for the fuller picture this is one piece of)."""
        if self._any_inventory_panel_open():
            get_fn, clear_fn, tracked = self._hovered_slot_accessor(self.input_manager.mouse_pos())
            if get_fn is not None:
                item = get_fn()
                if item is not None:
                    name, count = item
                    uses = clear_fn()          # a worn tool/armor piece hands back its wear
                    self._sync_slots_to_inv()
                    self._toss_item_in_front(name, count, torch_seconds_remaining=tracked,
                                             uses_remaining=uses)
        else:
            held = self._slots[self._selected_slot]
            if held is not None:
                name, count = held
                # Captured BEFORE the slot is mutated below — a locked
                # slot (see is_slot_locked) always holds exactly 1, so
                # dropping "1" here always means the whole tracked item
                # leaves, never a partial stack.
                tracked = self._torch_tracked_seconds(self._selected_slot)
                remaining = count - 1
                uses = (self._take_slot_wear(self._selected_slot, name)
                        if remaining <= 0 else None)    # tools never stack: this is the whole item
                self._slots[self._selected_slot] = (name, remaining) if remaining > 0 else None
                self._sync_slots_to_inv()
                self._toss_item_in_front(name, 1, torch_seconds_remaining=tracked,
                                         uses_remaining=uses)

    def _throw_dragging_to_ground(self):
        """Clicking outside every recognized slot while holding a
        dragged stack THROWS the whole stack onto the ground. Thin
        forwarding wrapper — see _add_item's docstring for why this
        stays a real GamePanel method. Drag state is shared globally
        across every panel (you can pick something up while the chest/
        furnace/a station is open and place it in your own hotbar, or
        vice versa), which is why chest/station/furnace click handlers
        — all staying in game_panel.py — call this exact method too,
        not just the player's own inventory screen."""
        d = self.inv_system.dragging
        if (d is not None and d[0] == "torch" and self._drag_uses is not None
                and (self.crafting_table_open or self.anvil_open)):
            # A used torch carried across a station screen: its burn time is on
            # the cursor, so hand it to the toss or it would land fresh.
            self._toss_item_in_front(d[0], d[1], torch_seconds_remaining=self._drag_uses)
            self._drag_uses = None
            self.inv_system.dragging = None
            self.inv_system.drag_src = None
            self.inv_system.drag_src_area = None
            return
        self.inv_system.throw_dragging_to_ground()

    def _hovered_slot_accessor(self, mouse_pos: tuple):
        """
        If an inventory-like panel is open and the mouse is hovering a
        slot that can hold an item, return (get_fn, clear_fn, tracked):
          get_fn()   -> current (name, count) or None
          clear_fn() -> empties that slot
          tracked    -> the hovered slot's tracked torch burn-down (see
                        _torch_tracked_seconds), or None — always None
                        for a non-player slot (chest, equip, a craft
                        grid, furnace), since none of those are ever
                        durability-tracked in the first place, exactly
                        like every other torch durability question in
                        this file.
        Returns (None, None, None) if no panel is open, or the mouse
        isn't over any recognized slot. Used by the drop-item key for
        Minecraft-style "hover a slot + press drop = toss the whole
        stack from wherever you're pointing", covering every screen:
        plain inventory, chest, crafting table, anvil, and furnace.

        tracked exists so _perform_drop_item can hand a torch's real
        burn-down to the ground drop it tosses, the same way every
        other exit from the inventory now does — see
        _placed_torch_seconds_remaining's own comment in __init__ for
        the fuller picture this is one piece of. Computed here, at
        accessor-construction time, rather than left for the caller to
        re-derive, since this function already knows exactly which
        slot (if any) is a real player slot and every other caller
        would otherwise have to rediscover that same fact.
        """
        sw = self.screen.get_width()
        sh = self.screen.get_height()

        # Each clear() empties its slot AND returns the durability of the
        # tool/armor piece that was in it (None = undamaged / not a tool),
        # so _perform_drop_item can hand it to the ground drop.
        def player_accessor(idx):
            def get(): return self._slots[idx]
            def clear():
                item = self._slots[idx]
                uses = self._take_slot_wear(idx, item[0]) if item else None
                self._slots[idx] = None
                self._sync_slots_to_inv()
                return uses
            return get, clear, self._torch_tracked_seconds(idx)

        def list_accessor(lst, idx):
            def get(): return lst[idx]
            def clear():
                item = lst[idx]
                uses = None
                if lst is self._craft_grid_anvil and item:
                    uses = self._anvil_take_uses("station_anvil", idx, item[0])
                lst[idx] = None
                return uses
            return get, clear, None

        def equip_accessor(slot_name):
            def get():
                name = self.equipped.get(slot_name)
                return (name, 1) if name else None
            def clear():
                name = self.equipped.get(slot_name)
                tracked = self._armor_equipped_uses_remaining.pop(slot_name, None)
                self.equipped[slot_name] = None
                if slot_name == "offhand":
                    # Nothing is equipped off-hand any more, so its live countdown ends
                    # (same as step 1 of _on_offhand_torch_removed). The burn time itself
                    # was already read into `torch_secs` below and rides on the drop.
                    self._torch_offhand_seconds_remaining = None
                return tracked[1] if tracked is not None and tracked[0] == name else None
            # A torch burning in the off-hand slot is the one equipped item with its own
            # wear (a countdown). Hand it to the ground drop -- but only if it was really
            # used; an unused one is an ordinary fresh torch, like in
            # _on_offhand_torch_removed. Without this a used torch dropped straight from
            # the hand came back FULL when picked up.
            torch_secs = None
            if slot_name == "offhand" and self.equipped.get("offhand") == "torch":
                live = self._torch_offhand_seconds_remaining
                if live is not None and live < HELD_TORCH_DURATION_SECONDS:
                    torch_secs = live
            return get, clear, torch_secs

        def chest_accessor(idx):
            def raw(): return self._chest_slots[idx] if idx < len(self._chest_slots) else None
            def get():
                x = raw()
                return None if x is None else (x[0], x[1])
            def clear():
                x = raw()
                if idx < len(self._chest_slots):
                    self._chest_slots[idx] = None
                # a worn tool/armor piece hands its wear to the ground drop (a torch's goes via `tracked`)
                return x[2] if x is not None and len(x) > 2 and x[0] != "torch" else None
            cur = raw()
            tracked = cur[2] if cur is not None and len(cur) > 2 and cur[0] == "torch" else None
            return get, clear, tracked

        def furnace_accessor(tile, key):
            wtile = self._wkey(tile)
            def get(): return self._furnace_state.get(wtile, {}).get(key)
            def clear():
                if wtile in self._furnace_state:
                    self._furnace_state[wtile][key] = None
            return get, clear, None

        # Every screen shows the player hotbar + main grid in the same spot
        def _check_player_common():
            for i, r in enumerate(self.ui.hotbar_rects(sw, sh)):
                if r.collidepoint(mouse_pos):
                    return player_accessor(i)
            for i, r in enumerate(self.ui.inv_rects(sw, sh)):
                if r.collidepoint(mouse_pos):
                    return player_accessor(9 + i)
            return None, None, None

        if self.inventory_open:
            get_fn, clear_fn, tracked = _check_player_common()
            if get_fn is not None:
                return get_fn, clear_fn, tracked
            from dungeonscraft.ui.ui import EQUIP_SLOTS
            for i, r in enumerate(self.ui.equip_rects(sw, sh)):
                if r.collidepoint(mouse_pos):
                    return equip_accessor(EQUIP_SLOTS[i])
            for i, r in enumerate(self.ui.craft_basic_rects(sw, sh)):
                if r.collidepoint(mouse_pos):
                    return list_accessor(self._craft_grid_basic, i)
            return None, None, None

        if self.chest_open:
            get_fn, clear_fn, tracked = _check_player_common()
            if get_fn is not None:
                return get_fn, clear_fn, tracked
            for i, r in enumerate(self.ui.chest_inv_rects(sw, sh)):
                if r.collidepoint(mouse_pos):
                    return chest_accessor(i)
            return None, None, None

        if self.crafting_table_open or self.anvil_open:
            get_fn, clear_fn, tracked = _check_player_common()
            if get_fn is not None:
                return get_fn, clear_fn, tracked
            grid = self._craft_grid_anvil if self.anvil_open else self._craft_grid_table
            for i, r in enumerate(self.ui.station_craft_rects(sw, sh, 3)):
                if r.collidepoint(mouse_pos):
                    return list_accessor(grid, i)
            return None, None, None

        if self.furnace_open:
            get_fn, clear_fn, tracked = _check_player_common()
            if get_fn is not None:
                return get_fn, clear_fn, tracked
            _fs = self._furnace_state.get(self._wkey(self._open_furnace_tile), {})
            f_r = self.ui.furnace_rects(sw, sh, cauldron=_fs.get("kind") == "cauldron")
            for key in f_r:
                if f_r[key].collidepoint(mouse_pos):
                    return furnace_accessor(self._open_furnace_tile, key)
            return None, None, None

        return None, None, None

    def _try_spawn_monster_drops(self):
        for m in self.monsters:
            # Per-instance flag, NOT id(m): a dead mob is dropped from self.monsters and
            # garbage-collected, and Python reuses its memory address for the next spawned
            # mob. A stale id set then silently skips the new mob's loot ("drops nothing").
            if getattr(m, "_loot_dropped", False) or not m.is_dead():
                continue
            m._loot_dropped = True
            if getattr(m, "is_villager", False):
                # Elf villagers drop nothing (no coin-farming by murder).
                continue
            self.villages.on_monster_killed(m)      # nearby villages appreciate it
            cx, cy = m.rect.center
            # The usual coin-or-potion drop: always for most monsters, only sometimes for the
            # undead (Monster.LOOT_CHANCE), whose main loot is their own DROPS below.
            loot_chance = getattr(m, "LOOT_CHANCE", 1.0)
            if loot_chance >= 1.0 or random.random() < loot_chance:
                item_name = "coin" if random.random() < 0.7 else "potion"
                self._spawn_item_drop(item_name, 1, cx, cy)
            # This kind of monster's own loot: bones from the undead, slime balls from slimes.
            for loot_name, lo, hi in getattr(m, "DROPS", ()):
                loot_count = random.randint(lo, hi)
                if loot_count > 0:
                    self._spawn_item_drop(loot_name, loot_count, cx, cy)

    # ── Bow, arrows, thrown eggs and egg laying ───────────────────────────────────────────
    # Rules and numbers: gameplay/ranged.py. Flight: entities/projectile.py. Hold the attack
    # button with a bow selected to draw it (bow_<dir>1..4 frames), let go to shoot along the
    # EXACT mouse angle (360 degrees); the bow art only has 4 facings, the arrow does not.

    BOW_ARROW_MUZZLE_TILES = 0.45          # an arrow starts this far from the torso, along the aim
    _FACING_ANGLE = {"right": 0.0, "down": math.pi / 2, "left": math.pi, "up": -math.pi / 2}

    def _arrow_count(self) -> int:
        return self.inv_system.count_item(crafting.ARROW)

    def _player_aim_angle(self) -> float:
        """The free-aim angle in radians (0 = right, pi/2 = down); the sprite's facing before the
        mouse has ever been moved."""
        p = self.player
        if p.aim_angle is not None:
            return p.aim_angle
        return self._FACING_ANGLE.get(p.direction, math.pi / 2)

    def _bow_clear_pose(self) -> None:
        p = self.player
        if p is not None:
            p.bow_dir = None
            p.bow_frame = 0
            p.bow_move_mult = 1.0

    def _bow_cancel(self) -> None:
        """Lower the bow without shooting (slot changed, a screen opened, died, ...)."""
        b = self._bow
        b["drawing"] = False
        b["t"] = 0.0
        b["release_t"] = 0.0
        self._bow_clear_pose()

    def _bow_set_pose(self, aim: float, frame: int, slow: bool = True) -> None:
        """Show the bow: frame 0..3 = drawing (4 = released). `slow` = walking is slowed (only
        while the bow is actually drawn; holding it ready costs no speed)."""
        p = self.player
        p.bow_dir = combat.facing_from_angle(aim, p.bow_dir or p.direction, 1.2)   # hysteresis: no flicker on a diagonal
        p.direction = p.bow_dir
        p.bow_frame = frame
        p.bow_move_mult = ranged.DRAW_MOVE_MULT if slow else 1.0

    def _bow_update(self, dt: float, pressed: bool) -> bool:
        """Run the bow's draw / release state machine for this frame. `pressed` = the attack
        button went down this frame. Returns True when a bow is in hand, i.e. the bow owns the
        attack button and no melee swing may start."""
        p, b = self.player, self._bow
        for k in ("cd", "no_arrow_msg_t"):
            if b[k] > 0.0:
                b[k] = max(0.0, b[k] - dt)
        holding_bow = (self._held_item_name() == crafting.BOW)
        if not holding_bow or p.sleeping or p.dying:
            if b["drawing"] or b["release_t"] > 0.0 or p.bow_dir is not None:
                self._bow_cancel()
            return False

        if b["release_t"] > 0.0:                         # the "string let go" frame runs out
            b["release_t"] -= dt

        if b["drawing"] and (p.attacking or p.casting or self._arrow_count() <= 0):
            self._bow_cancel()                            # ran out of arrows while drawing

        aim = self._player_aim_angle()
        if not b["drawing"]:
            if b["release_t"] <= 0.0:
                # Bow in hand but not drawn: the "ready" pose (bow idle / bowwalk_ready_* when moving).
                self._bow_set_pose(aim, 0, slow=False)
            if pressed and b["cd"] <= 0.0 and b["release_t"] <= 0.0 and not p.attacking and not p.casting and not p.placing:
                if self._arrow_count() > 0:
                    b["drawing"] = True
                    b["t"] = 0.0
                    self._bow_set_pose(aim, 0)
                elif b["no_arrow_msg_t"] <= 0.0:
                    b["no_arrow_msg_t"] = 1.5
                    self.villages._push_toast("No arrows!", (235, 200, 140), key="no_arrows", category="hints")
            return True

        b["t"] += dt
        self._bow_set_pose(aim, ranged.draw_frame_index(b["t"]))
        if not self.input_manager.attack_held():
            self._bow_release(aim)
        return True

    def _bow_release(self, aim: float) -> None:
        """The button was let go: shoot if the bow was drawn long enough, else just lower it."""
        p, b = self.player, self._bow
        power = ranged.draw_power(b["t"])
        b["drawing"] = False
        b["t"] = 0.0
        if power <= 0.0 or self.inv_system.remove_items_by_name(crafting.ARROW, 1) < 1:
            self._bow_clear_pose()
            return
        self._fire_projectile("arrow", aim, power)
        p.bow_frame = 4                                  # bow_<dir>5: the string let go
        p.bow_move_mult = 1.0
        b["release_t"] = ranged.RELEASE_ANIM_S
        b["cd"] = ranged.COOLDOWN_S
        self.sound.play_bow_shoot()
        self._consume_tool_durability(self._selected_slot)

    def _fire_projectile(self, kind: str, angle: float, power: float = 1.0) -> None:
        """Launch an arrow / egg from the player's torso along `angle`."""
        ts = self.tile_size
        o = self.player.aim_origin
        x = o.x + math.cos(angle) * ts * self.BOW_ARROW_MUZZLE_TILES
        y = o.y + math.sin(angle) * ts * self.BOW_ARROW_MUZZLE_TILES
        probe = pygame.Rect(0, 0, 4, 4)
        probe.center = (int(x), int(y))
        if self._projectile_colliders(probe):            # standing against a wall: start inside the player
            x, y = o.x, o.y
        if kind == "arrow":
            strength = 1.5 if "strength" in self._effects else 1.0
            pr = Projectile("arrow", x, y, angle, ranged.arrow_speed_tiles(power) * ts,
                            ranged.arrow_range_tiles(power) * ts, ts,
                            damage=ranged.arrow_damage(power, strength), power=power)
        else:
            pr = Projectile("egg", x, y, angle, ranged.EGG_SPEED_TILES * ts,
                            ranged.EGG_RANGE_TILES * ts, ts)
        self.projectiles.append(pr)

    def _throw_egg(self) -> None:
        """RMB with an egg: throw it along the aim. It may hatch a chick where it lands."""
        if self.player is None or self.player.sleeping or self._egg_throw_cd > 0.0:
            return
        self._remove_item_from_slot(self._selected_slot, 1)
        self._fire_projectile("egg", self._player_aim_angle())
        self._egg_throw_cd = ranged.EGG_THROW_COOLDOWN_S
        self.player.start_placing()
        self.sound.play_swing()

    def _update_projectiles(self, dt: float) -> None:
        if self.world is None:
            return
        if self._egg_throw_cd > 0.0:
            self._egg_throw_cd = max(0.0, self._egg_throw_cd - dt)
        scope = (id(self.world), self.current_depth)
        if scope != self._proj_scope:                    # another level / world: nothing carries over
            self._proj_scope = scope
            self.projectiles.clear()
            return
        if not self.projectiles:
            return
        targets = [m for m in self.monsters if not m.is_dead()]
        targets += [s for s in self.sheep if not s.is_dead()]
        for pr in self.projectiles:
            if pr.stuck:                                  # a stuck arrow: ages, may be picked up
                pr.update(dt, self._projectile_colliders)
                if pr.alive:
                    self._tend_stuck_arrow(pr)
                continue
            pr.update(dt, self._projectile_colliders, targets)
            if not pr.alive:
                if pr.kind == "arrow":
                    self._arrow_landed(pr)               # may leave it stuck (alive again)
                else:
                    self._egg_landed(pr)
        self.projectiles = [pr for pr in self.projectiles if pr.alive]

    # ── Minecarts ────────────────────────────────────────────────────────────────────────
    # Movement rules live in gameplay/minecart_rules.py. Here: placing one on a rail (RMB with the
    # item), getting in / out (RMB on it / RMB again), a LEVER next to the track acting as a
    # powered rail (ON boosts, OFF brakes), breaking it (hit it) and drawing it with the rider
    # sunk into it.

    MINECART_REACH_TILES = 1.8      # how close you must be to climb in

    def _rail_at(self, tx: int, ty: int):
        sym = self.world.objects.get((tx, ty))
        return sym if sym in RAIL_SYMBOLS else None

    def _cart_in_grid(self, c) -> bool:
        # Only the INTERIOR is real map: the outer ring of the window belongs to chunks that are
        # not loaded, so a cart there waits (it must not be judged 'rail gone' and break).
        return 1 <= c.tx < self.world.w - 1 and 1 <= c.ty < self.world.h - 1

    def _cart_center_px(self, c) -> tuple[float, float]:
        x, y = c.center_tiles()
        return x * self.tile_size, y * self.tile_size

    def _cart_hit_rect(self, c) -> pygame.Rect:
        cx, cy = self._cart_center_px(c)
        s = int(self.tile_size * 0.8)
        r = pygame.Rect(0, 0, s, s)
        r.center = (int(cx), int(cy))
        return r

    def _riding_cart(self):
        for c in self.minecarts:
            if c.rider:
                return c
        return None

    def _spawn_chunk_carts(self, chunk, ox: int, oy: int) -> None:
        """Turn a chunk's baked cart spots (chunk.cart_placements, from the mineshaft
        generator) into rideable carts in the loaded grid. Only called for chunks the
        depth's _spawned_chunks set has not seen yet, so a cart the player broke stays
        broken -- it is never re-rolled on a later visit or save/reload."""
        if self.world is None:
            return
        for (ctx, cty) in getattr(chunk, "cart_placements", ()):
            if not (1 <= ctx <= CHUNK_W - 2 and 1 <= cty <= CHUNK_H - 2):
                continue
            tx, ty = ox + (ctx - 1), oy + (cty - 1)
            if self._rail_at(tx, ty) is None:
                continue                    # the rail was edited away before this chunk loaded
            if any(c.nearest_cell() == (tx, ty) for c in self.minecarts):
                continue                    # a restored cart already sits here
            self.minecarts.append(minecart_rules.Minecart(tx, ty))

    def _place_minecart(self) -> None:
        """RMB with a minecart: set it on the rail under the cursor (within two tiles of you)."""
        if self.player is None or self.world is None or self.player.sleeping:
            return
        mouse_tile = self._tile_under_mouse()
        player_tile = self._tile_under_player()
        if mouse_tile is None or player_tile is None:
            return
        tx, ty = mouse_tile
        if max(abs(tx - player_tile[0]), abs(ty - player_tile[1])) > 2:
            return
        if self._rail_at(tx, ty) is None:
            self.villages._push_toast("A minecart goes on a rail", (235, 200, 140), key="cart_rail", category="hints")
            return
        if any(c.nearest_cell() == (tx, ty) for c in self.minecarts):
            return
        self.minecarts.append(minecart_rules.Minecart(tx, ty))
        self._refresh_cart_solids()
        self._remove_item_from_slot(self._selected_slot, 1)
        self.sound.play_place()
        self.player.start_placing()

    def _try_minecart_click(self) -> bool:
        """RMB: gets you into the cart under the cursor (if you are close enough). While riding it
        does nothing here, so the click goes on to levers / doors / held items; the dismount key
        (Ctrl) gets you out. True when the click was used."""
        p = self.player
        if p is None or not self.camera:
            return False
        if self._riding_cart() is not None:
            return False        # RMB is free while riding (lever, door, item ...): Ctrl gets you out
        if not self.minecarts:
            return False
        mx, my = self.input_manager.mouse_pos()
        wx, wy = mx + int(self.camera.offset.x), my + int(self.camera.offset.y)
        ts = self.tile_size
        for c in self.minecarts:
            if not self._cart_in_grid(c):
                continue
            if not self._cart_hit_rect(c).inflate(ts // 4, ts // 4).collidepoint(wx, wy):
                continue
            cx, cy = self._cart_center_px(c)
            if math.hypot(p.rect.centerx - cx, p.rect.centery - cy) > ts * self.MINECART_REACH_TILES:
                continue
            self._mount_minecart(c)
            return True
        return False

    def _mount_minecart(self, c) -> None:
        if self.player.swimming or self.player.dying:
            return
        c.rider = True
        self.player.riding = True
        self._sync_rider(c)
        self._refresh_cart_solids()
        key = self.input_manager.get_key_name("dismount")
        self.villages._push_toast(f"Press {key} to get out", (235, 235, 235), key="cart_out", category="hints")

    def _dismount_minecart(self) -> None:
        riding = self._riding_cart()
        for c in self.minecarts:
            c.rider = False
        if self.player is not None:
            self.player.riding = False
            if riding is not None and self.world is not None:
                self._place_player_beside_cart(riding)      # the cart is solid now: step out beside it
        self._refresh_cart_solids()

    def _handle_dismount_key(self) -> None:
        """Ctrl: get out of the minecart you ride or out of the bed you sleep in."""
        p = self.player
        if p is None or p.dying or self.game_over:
            return
        if p.sleeping:
            self._handle_sleep_click()          # same two steps as the RMB-on-bed route
        elif self._riding_cart() is not None:
            self._dismount_minecart()

    def _place_player_beside_cart(self, c) -> None:
        p, ts = self.player, self.tile_size
        cx, cy = self._cart_center_px(c)
        flat = (c.dir or c.last_dir) in ("E", "W")
        sides = [(0, -1), (0, 1), (-1, 0), (1, 0)] if flat else [(-1, 0), (1, 0), (0, -1), (0, 1)]
        sides += [(-1, -1), (1, -1), (-1, 1), (1, 1)]
        body = self._cart_hit_rect(c)
        for ox, oy in sides:
            r = p.rect.copy()
            r.center = (int(cx + ox * ts * 0.9), int(cy + oy * ts * 0.9))
            if r.colliderect(body) or self.world.colliders_for_rect(r):
                continue
            p.rect.center = r.center
            p.pos.update(p.rect.topleft)
            return

    def _sync_rider(self, c) -> None:
        """Keep the rider sitting in the middle of the cart."""
        cx, cy = self._cart_center_px(c)
        p = self.player
        p.rect.center = (int(cx), int(cy))
        p.pos.update(p.rect.topleft)

    def _cart_power(self, c):
        """Levers act as powered rails: a lever within reach of the cart that is ON boosts it,
        one that is OFF brakes it, none nearby = it just coasts. Looks at levers standing on the
        floor (world.objects) and wall-mounted ones (world.wall_torches)."""
        r = minecart_rules.LEVER_POWER_RADIUS
        on = off = False
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if dx * dx + dy * dy > r * r:
                    continue
                tile = (c.tx + dx, c.ty + dy)
                if self.world.objects.get(tile) == "Lv" or self.world.wall_torches.get(tile) == "Lv":
                    if self._lever_is_on.get(self._wkey(tile), False):
                        on = True
                    else:
                        off = True
        return "boost" if on else ("brake" if off else None)

    def _update_minecarts(self, dt: float) -> None:
        if self.world is None:
            return
        try:
            self._step_minecarts(dt)
        finally:
            self._refresh_cart_solids()                     # entities see the cart where it is NOW

    def _step_minecarts(self, dt: float) -> None:
        if self._cart_store.get(self.current_depth):
            # Safety net: carts are parked for the level we are standing in (a loader did not
            # restore them, e.g. a new kind of teleport). Put them back -- never leave them lost.
            self._restore_stashed_carts(self.current_depth)
        if not self.minecarts:
            if self.player is not None:
                self.player.riding = False
            return
        p = self.player
        push = None
        if (p is not None and p.riding and not self.paused
                and not self._any_inventory_panel_open()):
            dx, dy, _run = self.input_manager.movement()
            if dx or dy:
                push = (("E" if dx > 0 else "W") if abs(dx) >= abs(dy) else ("S" if dy > 0 else "N"))
        bodies = [m.rect for lst in (self.monsters, self.sheep) for m in lst if not m.is_dying()]
        for c in list(self.minecarts):
            if not self._cart_in_grid(c):
                continue                                    # outside the loaded map: it waits
            if c.rider and (p is None or p.dying or p.sleeping or self.game_over):
                self._dismount_minecart()
            if c.rider and push is not None:
                c.push(push, self._rail_at)                 # a rider's gentle push along the rail
            before, before_rect = c.snapshot(), self._cart_hit_rect(c)
            c.step(dt, self._rail_at, self._cart_power(c))
            if c.snapshot() != before:
                after = self._cart_hit_rect(c)
                blockers = bodies + ([p.rect] if p is not None and not c.rider else [])
                if any(after.colliderect(b) and not before_rect.colliderect(b) for b in blockers):
                    c.restore(before)                       # solid body in the way: the cart stops
                    c.speed = 0.0
            if c.dir is None and c.t == 0.0 and self._rail_at(c.tx, c.ty) is None:
                self._break_minecart(c)                     # the rail it sat on is gone
                continue
            if c.rider:
                self._sync_rider(c)

    def _cart_solid_rects(self) -> list:
        return [self._cart_hit_rect(c) for c in self.minecarts
                if not c.rider and self._cart_in_grid(c)]

    def _refresh_cart_solids(self) -> None:
        """Publish the carts' bodies to the world: that makes them solid for the player, monsters,
        villagers and animals alike (they all move through world.colliders_for_rect)."""
        if self.world is not None:
            self.world.dynamic_solids = self._cart_solid_rects()

    def _tick_minecart_ambience(self, dt: float) -> None:
        """Drive the rolling loop (minecart1.wav): the cart that sounds loudest to the player."""
        best = None
        if self.player is not None:
            ts = self.tile_size
            px, py = self.player.rect.center
            for c in self.minecarts:
                if c.dir is None or c.speed <= 0.3 or not self._cart_in_grid(c):
                    continue
                ratio = c.speed / minecart_rules.MAX_SPEED
                if c.rider:
                    dist, dx = 0.0, 0.0
                else:
                    cx, cy = self._cart_center_px(c)
                    dx = (cx - px) / ts
                    dist = math.hypot(dx, (cy - py) / ts)
                loud = self.sound.cart_loudness(dist, ratio)
                if best is None or loud > best[0]:
                    best = (loud, dist, dx, ratio)
        if best is None:
            self.sound.update_minecart_ambience(dt, None)
        else:
            self.sound.update_minecart_ambience(dt, best[1], best[2], best[3])

    def _break_minecart(self, c) -> None:
        """Hit / left without track: the cart breaks and drops the minecart item."""
        if c.rider:
            self._dismount_minecart()
        cx, cy = self._cart_center_px(c)
        if c in self.minecarts:
            self.minecarts.remove(c)
        self._refresh_cart_solids()
        self._spawn_item_drop("minecart", 1, cx, cy)
        self.particles.spawn_burst(cx, cy, "rail", 6)
        self.sound.play_at("break", cx, cy)                 # the break sound, not the mob-hit one

    def _stow_minecarts(self) -> None:
        """LAST RESORT only (carts are saved and kept per level now): if a cart is ever still
        around when its map is thrown away, it goes back into the bag instead of vanishing."""
        if self.minecarts and self.player is not None:
            self._dismount_minecart()
            for _c in self.minecarts:
                if self._add_item("minecart", 1) > 0:
                    self._spawn_item_drop("minecart", 1, self.player.rect.centerx, self.player.rect.centery)
        self.minecarts = []

    # -- keeping carts across levels and saves -----------------------------------------------
    def _cart_world_entry(self, c, keep_rider: bool = False) -> dict:
        """A cart as a stable record: its cell as a WORLD tile (local tile numbers change whenever
        the map window slides, world tiles never do) plus its exact motion."""
        wx, wy = self._local_to_world(c.tx, c.ty)
        entry = {"wx": int(wx), "wy": int(wy), "rider": bool(c.rider and keep_rider)}
        entry.update(c.to_dict())
        return entry

    def _stash_carts(self, depth: int) -> None:
        """Leaving `depth` (stairs, death ...): set its carts aside where they stand. Called from
        _stash_mobs, i.e. BEFORE the viewport origin changes, exactly like the monsters."""
        if self.world is None:
            return
        entries = [self._cart_world_entry(c) for c in self.minecarts]
        if self.player is not None:
            self.player.riding = False
        self.minecarts = []
        if entries:
            self._cart_store.setdefault(depth, []).extend(entries)

    def _restore_stashed_carts(self, depth: int) -> None:
        """The viewport of `depth` is built: put its carts back where they were left / saved."""
        entries = self._cart_store.pop(depth, None)
        if not entries or self.world is None:
            return
        mounted = False
        for e in entries:
            try:
                tx, ty = self._world_to_local(int(e["wx"]), int(e["wy"]))
            except (KeyError, TypeError, ValueError):
                continue
            c = minecart_rules.Minecart(tx, ty)
            c.apply_dict(e)
            self.minecarts.append(c)
            if (e.get("rider") and not mounted and self.player is not None
                    and not self.player.dying):
                mounted = True
                c.rider = True
                self.player.riding = True
                self._sync_rider(c)
        if mounted:
            self._sync_player_world_pos()
        self._refresh_cart_solids()

    def _cart_save_entries(self) -> list:
        """Every placed cart of every level, for the save file."""
        out = [dict(e, depth=int(d)) for d, es in self._cart_store.items() for e in es]
        if self.world is not None:
            out += [dict(self._cart_world_entry(c, keep_rider=True), depth=int(self.current_depth))
                    for c in self.minecarts]
        return out

    def _minecart_frames(self) -> list:
        """The 4 frames of assets/objects/minecart_sheet_16x16.png at the current tile size:
        0 end-on (up / down), 1 side-on (left / right), 2-3 inclined (corners)."""
        cache = getattr(self, "_cart_frames_cache", None)
        if cache is None:
            cache = self._cart_frames_cache = {}
        ts = self.tile_size
        frames = cache.get(ts)
        if frames is None:
            from dungeonscraft.core.image_loader import load_image
            sheet = load_image(self.project_dir / "assets" / "objects" / "minecart_sheet_16x16.png")
            try:
                frames = [pygame.transform.scale(sheet.subsurface(pygame.Rect(i * 16, 0, 16, 16)), (ts, ts))
                          for i in range(4)]
            except (ValueError, pygame.error):
                frames = [pygame.transform.scale(sheet, (ts, ts))] * 4
            cache[ts] = frames
        return frames

    def _draw_minecarts(self) -> None:
        """Every empty cart (the one you ride is drawn together with you, in _draw_rider)."""
        if not self.minecarts:
            return
        frames = self._minecart_frames()
        off = self.camera.offset
        for c in self.minecarts:
            if c.rider or not self._cart_in_grid(c):
                continue
            img = frames[c.frame_index(self._rail_at)]
            cx, cy = self._cart_center_px(c)
            self.screen.blit(img, img.get_rect(center=(int(cx - off.x), int(cy - off.y))))

    # Row (in the 16-px cart art) where the FRONT wall starts, per frame of minecart_sheet: above
    # it is the open mouth of the cart, below it planks and wheels. The rider is only drawn above.
    _CART_FRONT_WALL_ROW = {0: 5, 1: 4, 2: 5, 3: 5}
    _RIDER_SIDE_EXTRA = 2      # art px lower the body-hiding line sits for left / right poses
    _RIDER_RISE = 5            # art px the standing sprite is lifted so head + chest fill the mouth

    def _draw_rider(self, c) -> None:
        """The player sitting IN the cart: the cart is drawn first, then the player's real sprite
        (so swings, the bow pose, held tools and armour all show while riding) sunk into its
        mouth and cut off at the cart's front wall -- head and chest above the rim, legs hidden
        inside. Blinking after a hit / invisibility are honoured like for a walking player."""
        ts = self.tile_size
        s = max(1, ts // 16)                                       # one art pixel in screen pixels
        off = self.camera.offset
        cx, cy = self._cart_center_px(c)
        sx, sy = int(cx - off.x), int(cy - off.y)
        frame = c.frame_index(self._rail_at)
        cart_img = self._minecart_frames()[frame]
        cart_rect = cart_img.get_rect(center=(sx, sy))
        self.screen.blit(cart_img, cart_rect)

        p = self.player
        pimg = p.get_draw_image()
        if pimg is None:
            return                                                 # blinking / invisible: cart only
        px, py = p.get_draw_pos()
        standing_top = p.rect.bottom - 16 * s - int(off.y)         # where a standing sprite's top is (screen px)
        lift = standing_top - (cart_rect.top - self._RIDER_RISE * s)
        front_y = cart_rect.top + self._CART_FRONT_WALL_ROW.get(frame, 5) * s
        pos = (int(px - off.x), int(py - off.y) - lift)
        if p.attacking or p.casting or p.placing or p._bow_pose_active():
            facing = p.attack_dir if (p.attacking or p.casting or p.placing) else (p.bow_dir or p.direction)
            if facing in ("left", "right"):
                # side poses sit a little lower than the idle one: keep the whole face (eyes!) above
                # the line that hides his body, and hide only what is below the chin
                front_y += self._RIDER_SIDE_EXTRA * s
        old = self.screen.get_clip()
        wall_clip = pygame.Rect(-20000, -20000, 40000, 20000 + front_y).clip(old)
        parts = None
        if p.attacking or p.casting or p.placing or p._bow_pose_active():
            parts = self._rider_pose_parts(pimg, px, py, front_y - pos[1])
        if parts is None:
            self.screen.set_clip(wall_clip)                        # idle: all of him sits behind the wall
            self.screen.blit(pimg, pos)
        else:
            body, extras = parts                                   # swinging / aiming:
            self.screen.set_clip(wall_clip)
            self.screen.blit(body, pos)                            # the body (legs!) stays behind the wall,
            self.screen.set_clip(old)
            self.screen.blit(extras, pos)                          # arm, blade, bow and arrow come out in front
        self.screen.set_clip(old)

    # Colours that belong to the hand / weapon even though the face uses them too (skin, white).
    _RIDER_KEEP_COLORS = ((213, 164, 164), (255, 255, 255))

    def _rider_body_palette(self):
        """Packed RGB of every colour the plain standing sprite uses (all four directions), minus
        skin and white -- those also paint the hand and the bowstring / arrow. What is left is
        'body': armour greys, black outline, clothes, boots. Blade, hilt and bow are NOT in it."""
        pal = self.__dict__.get("_rider_palette_cache")
        if pal is None:
            import numpy as np
            keep = {(r << 16) | (g << 8) | b for r, g, b in self._RIDER_KEEP_COLORS}
            found = set()
            for d in ("down", "up", "left", "right"):
                img = self.player.frames[d][0]
                rgb = pygame.surfarray.array3d(img).astype(np.int64)
                al = pygame.surfarray.array_alpha(img) > 0
                found |= set(np.unique(((rgb[..., 0] << 16) | (rgb[..., 1] << 8) | rgb[..., 2])[al]).tolist())
            pal = self._rider_palette_cache = np.array(sorted(found - keep), dtype=np.int64)
        return pal

    def _rider_pose_parts(self, pimg, px: int, py: int, wall_local: int):
        """Split a swing / bow frame into (body, extras) for a rider sitting behind the cart wall.

        `wall_local` = row of `pimg` (screen px) where the cart's front wall starts. Above it
        nothing is hidden. Below it only what is NOT a body colour (blade, hilt, bow, arrow, the
        hand -- every wood / stone / iron / gold tier uses colours the body never does) is drawn
        in front of the wall; the body itself -- back, torso, legs, outline -- stays hidden behind
        it, whatever pose he is in.
        Returns None if it cannot be split (the caller then simply clips the whole sprite)."""
        p = self.player
        key = (id(pimg), wall_local)
        cache = self.__dict__.setdefault("_rider_split_cache", {})
        hit = cache.get(key)
        if hit is not None:
            return hit
        try:
            import numpy as np
            if pimg.get_alpha() not in (None, 255):
                return None
            w, h = pimg.get_size()
            rgb = pygame.surfarray.array3d(pimg).astype(np.int64)
            packed = (rgb[..., 0] << 16) | (rgb[..., 1] << 8) | rgb[..., 2]
            opaque = pygame.surfarray.array_alpha(pimg) > 0
            yy = np.broadcast_to(np.arange(h), (w, h))
            body_colored = np.isin(packed, self._rider_body_palette())
            below = yy >= wall_local
            in_front = below & opaque & ~body_colored
            body_alpha = opaque & ~in_front
            body = pimg.copy().convert_alpha()
            extras = pimg.copy().convert_alpha()
            ba = pygame.surfarray.pixels_alpha(body)
            ea = pygame.surfarray.pixels_alpha(extras)
            ba[~body_alpha] = 0
            ea[~in_front] = 0
            del ba, ea
            if len(cache) > 256:
                cache.clear()
            cache[key] = (body, extras)
            return cache[key]
        except Exception:
            return None

    def _projectile_colliders(self, r) -> list:
        """The rects under `r` that stop an arrow / egg: only walls, doors and trees (see
        ranged.arrow_blocks). Chests, stations, fences, beds ... are flown over. A tree is only its
        small TRUNK in the middle of the tile, so an arrow past its edges or corners goes on."""
        w = self.world
        ts = w.tile_size
        out = []
        for ty in range(max(0, r.top // ts), min(w.h - 1, (r.bottom - 1) // ts) + 1):
            for tx in range(max(0, r.left // ts), min(w.w - 1, (r.right - 1) // ts) + 1):
                ch, obj = w.rows[ty][tx], w.objects.get((tx, ty))
                if not ranged.arrow_blocks(ch, obj):
                    continue
                if obj in ranged.ARROW_TREE_OBJECTS and ch not in ranged.ARROW_BLOCK_TILES:
                    left, top, side = ranged.tree_trunk_box(tx, ty, ts)     # only the trunk, mid-tile
                    trunk = pygame.Rect(left, top, side, side)
                    if trunk.colliderect(r):
                        out.append(trunk)
                else:
                    out.append(pygame.Rect(tx * ts, ty * ts, ts, ts))
        return out

    def _arrow_landed(self, pr) -> None:
        """An arrow stopped: damage what it hit (same rules as a sword blow), and maybe leave the
        arrow on the ground to pick up again."""
        x, y = pr.end_pos.x, pr.end_pos.y
        t = pr.hit_target
        if pr.end_reason == "hit" and t is not None:
            push = combat.hit_push_direction(pr.pos, pr.angle, t.rect.center)
            kb = (ranged.ARROW_KNOCKBACK, combat.MOB_KNOCKBACK[1])
            if t in self.sheep:
                if t.take_damage(pr.damage):
                    t.apply_knockback(push, *kb)
                    dist_tiles = math.hypot(t.rect.centerx - self.player.rect.centerx,
                                            t.rect.centery - self.player.rect.centery) / self.tile_size
                    self.sound.play_animal_hurt(
                        t.SOUND_KIND, dist_tiles,
                        (t.rect.centerx - self.player.rect.centerx) / self.tile_size)
            elif t.take_damage(pr.damage, attacker=PLAYER_TARGET):
                t.apply_knockback(push, *kb)
                self.sound.play_at("hit", t.rect.centerx, t.rect.centery)
            chance = ranged.ARROW_PICKUP_CHANCE_HIT
        else:
            # Hit something solid (wall / tree / door / fence ...) or fell at the end of its range:
            # the arrow STAYS there, stuck, and can be picked up again (_tend_stuck_arrow).
            in_wall = (pr.end_reason == "wall")
            if in_wall:
                self.sound.play_at("place", x, y)        # a dull thunk
            embed = 0.0
            if in_wall:
                # Bury it to the CENTRE of the block it hit: the hidden-head cut sits there, so it
                # looks stuck in the middle of the wall / tree / door and not on its edge.
                ts = self.tile_size
                hr = pr.hit_rect
                if hr is not None:
                    depth = ((hr.centerx - pr.pos.x) * pr.dir.x
                             + (hr.centery - pr.pos.y) * pr.dir.y)     # surface point -> block centre, along the shot
                    depth = max(0.1 * ts, min(0.7 * ts, depth))
                else:
                    depth = ranged.ARROW_EMBED_TILES * ts
                # the visible end of the cut arrow sits (HIDDEN-1) art px behind the drawn tip
                embed = depth + (ranged.ARROW_HEAD_HIDDEN_ART_PX - 1) / 16.0 * ts
            pr.stick(ranged.ARROW_STUCK_LIFETIME_S, embed_px=embed, in_solid=in_wall)
            stuck = [p for p in self.projectiles if p.stuck]
            stuck.append(pr)                              # pr itself is still being processed
            if len(stuck) > ranged.ARROW_STUCK_MAX:       # too many lying around: the oldest vanish
                stuck.sort(key=lambda p: p.stuck_t, reverse=True)
                for old in stuck[:len(stuck) - ranged.ARROW_STUCK_MAX]:
                    old.alive = False
            return
        if random.random() < ranged.ARROW_PICKUP_CHANCE_HIT:
            self._spawn_item_drop("arrow", 1, x, y)

    def _tend_stuck_arrow(self, pr) -> None:
        """One frame of a stuck arrow's life: if the wall it was stuck in is gone it falls to the
        ground; if the player walks up to it they pick it up -- 50 % chance to get the arrow back
        (otherwise it breaks)."""
        ts = self.tile_size
        # (only judge the block while it is inside the loaded grid; outside it there are no tiles
        # to look at, which must not be mistaken for "the block was broken")
        if pr.stuck_in_solid:
            probe = pygame.Rect(0, 0, 4, 4)
            probe.center = (int(pr.pos.x + pr.dir.x * ts * 0.2), int(pr.pos.y + pr.dir.y * ts * 0.2))
            in_grid = (0 <= probe.centerx // ts < self.world.w and 0 <= probe.centery // ts < self.world.h)
            if in_grid and not self._projectile_colliders(probe):  # the block was broken: it drops
                pr.stuck_in_solid = False
                pr.stuck_embed = 0.0
        if self.player is None or self.player.dying or self.player.sleeping:
            return
        pc = self.player.rect.center
        if math.hypot(pc[0] - pr.pos.x, pc[1] - pr.pos.y) > ranged.ARROW_PICKUP_RADIUS_TILES * ts:
            return
        if random.random() < ranged.ARROW_RECOVER_CHANCE:
            if self._add_item(crafting.ARROW, 1) > 0:
                return                                   # inventory full: leave it where it is
            self.sound.play_pickup()
        else:
            self.particles.spawn_burst(pr.pos.x, pr.pos.y, "hit", 3)   # it snapped
        pr.alive = False

    def _egg_landed(self, pr) -> None:
        """A thrown egg broke: usually nothing, 1 time in 8 a baby chick (1 in 32 of those: four)."""
        x = pr.end_pos.x - pr.dir.x * self.tile_size * 0.3     # a little back from the wall / target
        y = pr.end_pos.y - pr.dir.y * self.tile_size * 0.3
        self.particles.spawn_burst(x, y, "hit", 4)
        for i in range(ranged.egg_hatch_count(random.random(), random.random())):
            self._spawn_baby_chick(x + (i % 2) * 6 - 3, y + (i // 2) * 6 - 3)

    def _spawn_baby_chick(self, x: float, y: float) -> None:
        if len(self.sheep) >= animal_breeding.BREED_POPULATION_CAP:
            return
        from dungeonscraft.entities.animal_registry import ANIMAL_CLASSES
        ts = self.tile_size
        chick = ANIMAL_CLASSES["chicken"]((x - ts // 2, y - ts // 2), ts,
                                          self.project_dir / "assets" / "animal",
                                          scale=self.display_scale)
        chick.make_baby(animal_breeding.BABY_GROW_S)
        chick.rect.center = (int(x), int(y))
        chick.pos.update(chick.rect.topleft)
        chick._world_px, chick._world_py = float(chick.pos.x), float(chick.pos.y)
        self.sheep.append(chick)

    def _lay_egg(self, chicken) -> None:
        """A chicken's egg timer ran out: an egg item drops at its feet and it goes "plop"."""
        cx, cy = chicken.rect.center
        self._spawn_item_drop("egg", 1, cx, cy)
        self.sound.play_at("egg_plop", cx, cy)

    def _projectile_image(self, pr):
        """The sprite of a flying arrow (rotated at draw time) or egg, scaled to the tile size."""
        cache = getattr(self, "_proj_img_cache", None)
        if cache is None:
            cache = self._proj_img_cache = {}
        ts = self.tile_size
        key = (pr.kind, ts)
        img = cache.get(key)
        if img is None:
            if pr.kind == "arrow":
                from dungeonscraft.core.image_loader import load_image
                img = load_image(self.project_dir / "assets" / "player" / "bow" / "arrow_right.png",
                                 (ts, ts))
            else:
                img = self.ui.get_world_item_icon("egg", max(8, int(ts * 0.4)))
            cache[key] = img
        return img

    def _stuck_arrow_image(self, base, angle: float):
        """The sprite of an arrow stuck in a wall / tree / door: the last pixels of the head are
        left out (they are "inside" the thing it hit) and one thin black strip sits where the
        head disappears, so it looks like the arrow really went in. Rotated to its angle."""
        cache = getattr(self, "_stuck_img_cache", None)
        if cache is None:
            cache = self._stuck_img_cache = {}
        deg = int(round(math.degrees(angle))) % 360
        key = (self.tile_size, deg)
        out = cache.get(key)
        if out is None:
            cut = cache.get(("cut", self.tile_size))
            if cut is None:
                cut = base.copy()
                w, h = cut.get_size()
                k = max(1, w // 16)                              # pixels per art pixel
                tip = max((x for x in range(w) for y in range(h) if cut.get_at((x, y))[3] > 0),
                          default=w - 1) + 1                     # right edge of the arrowhead (art points right)
                start = tip - ranged.ARROW_HEAD_HIDDEN_ART_PX * k
                for x in range(max(0, start), w):
                    for y in range(h):
                        if cut.get_at((x, y))[3] > 0:
                            cut.set_at((x, y), (18, 14, 22, 255) if x < start + k else (0, 0, 0, 0))
                cache[("cut", self.tile_size)] = cut
            out = cache[key] = pygame.transform.rotate(cut, -deg)
        return out

    def _draw_projectiles(self) -> None:
        if not self.projectiles:
            return
        off = self.camera.offset
        ts = self.tile_size
        for pr in self.projectiles:
            img = self._projectile_image(pr)
            if img is None:
                continue
            if pr.kind == "arrow":
                tip_x = pr.pos.x + pr.dir.x * pr.stuck_embed     # a stuck arrow sits a bit INSIDE the wall
                tip_y = pr.pos.y + pr.dir.y * pr.stuck_embed
                if pr.stuck and pr.stuck_in_solid:
                    img = self._stuck_arrow_image(img, pr.angle)  # head goes INTO the wall (hidden tip + dark strip)
                elif pr.stuck:
                    img = pygame.transform.rotate(img, -math.degrees(pr.angle))   # lying on the ground
                else:
                    img = pygame.transform.rotate(img, -math.degrees(pr.angle))   # screen y points down
                cx = tip_x - pr.dir.x * ts * 0.375         # pos is the TIP; the art's centre sits behind it
                cy = tip_y - pr.dir.y * ts * 0.375
            else:
                cx, cy = pr.pos.x, pr.pos.y
            self.screen.blit(img, img.get_rect(center=(int(cx - off.x), int(cy - off.y))))

    # Adult animals always drop BOTH their meat and their secondary item, and all
    # of it is tossed only a short distance so the corpse's whole loot pile sits
    # inside one pickup radius (a wide burst could leave the wool/feather/leather
    # behind while the player auto-collects just the meat).
    ANIMAL_KILL_DROP_TOSS_SCALE = 0.55

    def _try_spawn_sheep_drops(self):
        """
        Same fire-once-per-corpse pattern as _try_spawn_monster_drops
        just above (a dying sheep sits in self.sheep for dying_time
        before is_dead() goes True, so this has to be a separate tick
        rather than firing straight from the combat hit, or a sheep
        hit multiple times while already dying would drop loot per hit
        instead of once per death).

        Drop counts follow Minecraft's kill-drop amounts: 1 wool + 1-2 raw
        mutton for a sheep, 1-3 raw beef + 1-2 leather for a cow, 1 raw
        chicken + 1-2 feathers for a chicken. The secondary drop is always
        rolled at least once so an adult kill can never give meat alone.
        """
        for s in self.sheep:
            # Per-instance flag, not id(s) -- see _try_spawn_monster_drops:
            # reused object addresses used to make freshly spawned animals
            # look like corpses that had already dropped their loot.
            if getattr(s, "_loot_dropped", False) or not s.is_dead():
                continue
            s._loot_dropped = True
            if getattr(s, "is_baby", False):            # babies drop nothing
                continue
            cx, cy = s.rect.center
            toss = self.ANIMAL_KILL_DROP_TOSS_SCALE
            if getattr(s, "SOUND_KIND", "sheep") == "chicken":
                # Like Minecraft: 1 raw chicken and feathers (Minecraft drops 0-2; here always at
                # least one, so a chicken is never killed for nothing). Cook the meat in a
                # furnace or on a campfire.
                self._spawn_item_drop("raw_chicken", 1, cx, cy, toss_scale=toss)
                self._spawn_item_drop("feather", random.randint(1, 2), cx, cy, toss_scale=toss)
            elif getattr(s, "SOUND_KIND", "sheep") == "cow":
                self._spawn_item_drop("raw_beef", random.randint(1, 3), cx, cy, toss_scale=toss)
                self._spawn_item_drop("leather", random.randint(1, 2), cx, cy, toss_scale=toss)
            else:
                self._spawn_item_drop("wool", 1, cx, cy, toss_scale=toss)
                self._spawn_item_drop("raw_mutton", random.randint(1, 2), cx, cy, toss_scale=toss)

    def _fade(self, mode: str, duration: float = 0.2):
        overlay = pygame.Surface((self.screen.get_width(), self.screen.get_height()))
        overlay.fill((0,0,0))
        t = 0.0
        while t < duration:
            dt = min(self.clock.tick(60) / 1000.0, 1/30)
            t += dt
            # Keep player animation ticking during the fade
            if self.player:
                self.player._anim_t += dt
                fi = 0.12 / 1.5 if getattr(self.player, '_is_running', False) else 0.12
                if self.player._anim_t >= fi:
                    self.player._anim_t %= fi
                    self.player._anim_i = (self.player._anim_i + 1) % len(
                        self.player.frames[self.player.direction])
            a = min(255, int(255 * (t/duration)))
            if mode == "in":
                a = 255 - a
            overlay.set_alpha(a)
            self.screen.fill((0,0,0))
            if self.world:
                _shadow_mod.set_ground_fade(self._shadow_fade)
                self.world.draw(self.screen, self.camera.offset, self.tileset,
                                object_registry=self.object_registry, wall_type=self.wall_type,
                                anim_t=self._playtime,
                                lever_frame_fn=lambda tx, ty: self._lever_frame((tx, ty)),
                                symbol_override_fn=self._furnace_render_symbol,
                                bell_frame_fn=lambda tx, ty: self._bell_frame((tx, ty)))
                for m in self.monsters:
                    m.draw(self.screen, self.camera.offset)
                for s in self.sheep:
                    s.draw(self.screen, self.camera.offset)
                if self.player:
                    self._draw_player_sprite()
                self._draw_wheat_cover()
                # Same darkness/lighting pass _draw_frame does every
                # normal frame — without this, a depth transition (the
                # ONLY time this separate render path runs) would show
                # the world at full, undarkened brightness for the
                # entire fade, however dark it's actually supposed to
                # be (night, or an always-dark dungeon/deep depth),
                # then have darkness "snap on" abruptly the moment
                # _draw_frame takes back over once the fade ends. This
                # was reported as exactly that: a brief but clearly
                # visible bright flash on every overworld<->dungeon
                # transition, regardless of how fast/pre-warmed the
                # lighting system itself is — this code path simply
                # never called it at all, so no amount of lighting-side
                # performance work could have touched it.
                self.lighting.draw(self.screen,
                                   self._night_alpha(self._playtime,
                                       is_underground=self.current_depth != DEPTH_OVERWORLD),
                                   self._lights_to_render(), self.tile_size, self.camera.offset)
            self.screen.blit(overlay, (0,0))
            pygame.display.flip()

    # ──────────────────────────────────────────────────────────────────
    # Main loop
    # ──────────────────────────────────────────────────────────────────

    def run(self, menu=None, current_slot: int = 0) -> str:
        """
        Main game loop.  Returns "quit" or "main_menu".
        menu     — Menu instance for pause/save UI (optional)
        current_slot — save slot currently in use. main.py already calls
            save_manager.set_active_slot() before invoking run(), so this
            is stored purely so in-game code (e.g. the pause menu's Save
            option) knows which slot number to show/save into.
        """
        self._current_slot = current_slot
        self._menu_ref = menu          # Netherfall: the credits roll after Vearn (see dimension.py)
        running = True
        loop_result = "quit"

        while running:
            # A skin saved on the main menu (or anywhere) is applied to the hero at once.
            if _skin_mod.consume_changed() and self.player is not None:
                self.player.apply_skin()
            # Frame cap comes from Settings (0 = unlimited). The 1 ms floor keeps dt from
            # ever being exactly 0 when the cap is off and a frame finishes in < 1 ms.
            dt = max(0.001, min(self.clock.tick(self.settings.fps_limit) / 1000.0, 1/30))
            self.profiler.mark("idle")      # time spent waiting for the fps cap
            self._playtime += dt
            self._real_playtime += dt   # true time played; sleep never changes it
            self._tick_sleep_transition(dt)
            # ── Periodic autosave (every AUTO_SAVE_INTERVAL seconds) ──
            self.save_manager.tick(dt, self)

            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    running = False
                    loop_result = "quit"

                # ── Respawn button click (game over screen) ──
                # While the game-over screen is up, mouse clicks belong to the
                # screen ONLY. The click that presses Respawn must not fall
                # through to the world: respawn_after_death() clears game_over,
                # so without this `continue` the very same event was then
                # handled as an attack/break/interact on whatever tile was
                # under the button (e.g. your bed).
                if self.game_over and event.type == pygame.MOUSEBUTTONDOWN:
                    if event.button == 1:
                        btn = getattr(self, '_respawn_btn_rect', None)
                        if btn and btn.collidepoint(event.pos):
                            self.respawn_after_death()
                    continue

                # Chest inventory click (drag-and-drop) while chest is open
                if (self.chest_open and event.type == pygame.MOUSEBUTTONDOWN
                        and event.button in (1, 3)):
                    self._handle_chest_click(event.pos, event.button)
                    # Arms drag-painting for any FOLLOWING MOUSEMOTION
                    # while this button stays held — see
                    # inventory.Inventory.start_drag_paint. Called AFTER
                    # the click above, not before: the very first
                    # press's own pick-up/place/swap is handled
                    # normally by _handle_chest_click; drag-painting
                    # only ever adds MORE slots on top of that as the
                    # cursor keeps moving, matching real Minecraft where
                    # the initial click and the drag are the same
                    # gesture but the drag doesn't "double up" on the
                    # slot the click already touched.
                    self.inv_system.start_drag_paint(event.button)
                    continue

                # Recipe book click — button (always live while a
                # station is open) and, if open, tabs/rows/scroll
                # arrows. Checked BEFORE the station's own click
                # handling just below, and `continue`s when it actually
                # handles something, so clicking the book's UI never
                # ALSO registers as a click on whatever station slot
                # happens to be underneath it on screen.
                if ((self.crafting_table_open or self.anvil_open)
                        and event.type == pygame.MOUSEBUTTONDOWN and event.button == 1):
                    if self._handle_recipe_book_click(event.pos):
                        continue

                # Crafting table click (drag-and-drop + craft) while open
                if (self.crafting_table_open and event.type == pygame.MOUSEBUTTONDOWN
                        and event.button in (1, 3)):
                    self._handle_station_click(event.pos, event.button, "table")
                    self.inv_system.start_drag_paint(event.button)
                    continue

                # Anvil click (drag-and-drop + craft, metal gear only) while open
                if (self.anvil_open and event.type == pygame.MOUSEBUTTONDOWN
                        and event.button in (1, 3)):
                    self._handle_station_click(event.pos, event.button, "anvil")
                    self.inv_system.start_drag_paint(event.button)
                    continue

                # Furnace click (drag-and-drop) while open
                if (self.furnace_open and event.type == pygame.MOUSEBUTTONDOWN
                        and event.button in (1, 3)):
                    self._handle_furnace_click(event.pos, event.button)
                    continue

                # Inventory click (drag-and-drop) while open
                if (self.inventory_open and event.type == pygame.MOUSEBUTTONDOWN
                        and event.button in (1, 3)):
                    shifted = bool(pygame.key.get_mods() & pygame.KMOD_SHIFT)
                    self.inv_system.handle_click(event.pos, event.button, shifted)
                    self.inv_system.start_drag_paint(event.button)
                    continue  # don't also fire interact/attack

                # ── Villager trade window: clicks / wheel are captured while open ──
                if self.trade_open:
                    if event.type == pygame.MOUSEBUTTONDOWN and event.button in (1, 3):
                        shifted = bool(pygame.key.get_mods() & pygame.KMOD_SHIFT)
                        if self.trade_panel.handle_click(event.pos, event.button,
                                                         self._trade_villager, shifted) == "close":
                            self._close_trade()
                        continue
                    if event.type == pygame.MOUSEWHEEL:
                        self.trade_panel.handle_wheel(event.y, self._trade_villager)
                        continue

                # ── Village-standing page: clicks / wheel are captured while open ──
                if self.standing_open:
                    if event.type == pygame.MOUSEBUTTONDOWN and event.button in (1, 3):
                        if self.standing_panel.handle_click(event.pos, event.button) == "close":
                            self._close_standing()
                        continue
                    if event.type == pygame.MOUSEWHEEL:
                        self.standing_panel.handle_wheel(event.y)
                        continue

                # ── Drag-painting: MOUSEMOTION while a drag-paint button
                # is held, and MOUSEBUTTONUP to end it. Deliberately
                # NOT gated to `continue` after MOUSEMOTION — motion
                # events don't fire attack/interact/anything else this
                # main loop cares about, so there's nothing to protect
                # against double-firing here, unlike the MOUSEBUTTONDOWN
                # branches above.
                if event.type == pygame.MOUSEMOTION:
                    self._handle_drag_motion(event.pos)
                elif event.type == pygame.MOUSEBUTTONUP and event.button in (1, 3):
                    self.inv_system.end_drag_paint()

                # ── Book screen (write at a lectern / read a written book) ──────
                # Captured before InputManager sees anything, same reason as the
                # sign editor below: typed letters must never leak into key bindings.
                if self.book_ui.open and self.book_ui.handle_event(event):
                    continue
                if self.enchant_ui.open and self.enchant_ui.handle_event(event):
                    continue
                if self.map_ui.open and self.map_ui.handle_event(event):
                    continue

                # Recipe search box: typed letters must not reach the key bindings (E would
                # close the table, Q would drop items).
                if (self.recipe_book_open and self._recipe_search_focus
                        and event.type == pygame.KEYDOWN):
                    self._recipe_search_key(event)
                    continue

                # ── Sign editor keyboard/mouse capture, while open ──────
                # Intercepted HERE, before process_event/debug even see
                # the event, and unconditionally `continue`s — a
                # keystroke typed into a sign must NEVER also reach
                # InputManager (which would otherwise, e.g., set the
                # "interact" or "drop_item" flag from a letter key that
                # happens to share a binding — see the long investigation
                # in this method's own git history/PR notes for why that
                # matters: those flags are "set on KEYDOWN, read-and-
                # cleared later", so one leaking through would fire a
                # stale, unintended action the moment the editor closes
                # and normal input consumption resumes).
                #
                # Deliberately mirrors menu.py's ONE existing text-input
                # field (world name entry) rather than inventing a new
                # input style: backspace deletes the last character,
                # printable characters append via event.unicode, Enter/
                # arrow keys move between the fixed SIGN_MAX_LINES lines
                # instead of confirming (a sign has several lines to
                # fill, unlike that single-line field), Escape closes
                # AND saves (see _close_sign_editor — there's no
                # "cancel without saving" concept, matching how real
                # Minecraft has no cancel button on its sign editor
                # either). No mid-line cursor position is tracked, same
                # simplicity as that existing field — typing always
                # appends to the end of the active line, backspace
                # always removes from the end.
                if self.sign_editor_open and event.type == pygame.KEYDOWN:
                    if self._sign_readonly:
                        # Written sign: view only. Esc / Enter / E close it;
                        # every other key is ignored.
                        if event.key in (pygame.K_ESCAPE, pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_e):
                            self._close_sign_editor(save=False)
                        continue
                    if event.key == pygame.K_ESCAPE:
                        self._close_sign_editor(save=True)
                    elif clipboard.is_paste(event):
                        self._paste_into_sign(clipboard.get_text())
                    elif event.key == pygame.K_BACKSPACE:
                        line = self._sign_edit_lines[self._sign_edit_active_line]
                        self._sign_edit_lines[self._sign_edit_active_line] = line[:-1]
                    elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_DOWN, pygame.K_TAB):
                        # Move to the next line, wrapping back to the
                        # first — never closes the editor. A sign
                        # editor has no single "confirm" line the way
                        # the one-line world-name field does, so Enter
                        # here means "next line", not "submit".
                        self._sign_edit_active_line = (
                            (self._sign_edit_active_line + 1) % self.SIGN_MAX_LINES
                        )
                    elif event.key == pygame.K_UP:
                        self._sign_edit_active_line = (
                            (self._sign_edit_active_line - 1) % self.SIGN_MAX_LINES
                        )
                    elif event.unicode and event.unicode.isprintable():
                        line = self._sign_edit_lines[self._sign_edit_active_line]
                        if len(line) < self.SIGN_MAX_LINE_CHARS:
                            self._sign_edit_lines[self._sign_edit_active_line] = line + event.unicode
                    continue
                if self.sign_editor_open and event.type == pygame.MOUSEBUTTONDOWN:
                    if self._sign_readonly:
                        self._close_sign_editor(save=False)   # any click closes a read-only sign
                        continue
                    # Clicking a specific line while the editor is open
                    # moves the active line to whichever one was clicked
                    # (see _draw_sign_editor for the matching rects), so
                    # the player doesn't have to cycle through Enter/
                    # Down/Up to reach a line they can already see and
                    # point at. Clicking anywhere else (including
                    # outside the panel) closes+saves, same "click away
                    # to close" convenience chest/furnace/etc. don't
                    # currently have but a focused text editor benefits
                    # from more, since there's no drag state to worry
                    # about accidentally dropping.
                    clicked_line = self._sign_editor_line_at(event.pos)
                    if clicked_line is not None:
                        self._sign_edit_active_line = clicked_line
                    else:
                        self._close_sign_editor(save=True)
                    continue

                # ── Recipe book scroll wheel, while open ────────────────
                # Intercepted here for the same reason the sign editor's
                # keyboard/mouse capture is intercepted above: InputManager's
                # own MOUSEWHEEL handling (see input_manager.py) is
                # unconditionally repurposed as hotbar-slot cycling with
                # no awareness of any panel being open, and hotbar
                # cycling is ALREADY unreachable while the book is open
                # anyway (it lives inside the same chest/table/anvil/
                # sign-editor gate as pause/interact/attack — see that
                # gate further down), so without this the wheel
                # currently does NOTHING AT ALL while the book is open,
                # rather than scrolling the book OR cycling the hotbar.
                # This makes it scroll the book specifically instead of
                # continuing to silently do nothing.
                if self.recipe_book_open and event.type == pygame.MOUSEWHEEL:
                    recipes = self._recipe_book_visible_recipes()
                    if len(recipes) > self.ui.RECIPE_BOOK_ROWS_VISIBLE:
                        max_scroll = len(recipes) - self.ui.RECIPE_BOOK_ROWS_VISIBLE
                        # event.y > 0 is a scroll UP (matches
                        # InputManager's own "scroll down (y<0) -> next"
                        # comment, inverted since here scrolling UP
                        # should move the list UP, i.e. DECREASE the
                        # scroll offset — same natural direction as
                        # scrolling up a normal document).
                        self._recipe_book_scroll = max(
                            0, min(max_scroll, self._recipe_book_scroll - event.y)
                        )
                    continue

                # ── Feed InputManager first (mouse + rebindable keys) ──
                self.input_manager.process_event(event)
                # ── Feed debug overlay (F3 / F3+key combos) ──
                self.debug.handle_event(event)

                # ── ESC / pause via old key_handler (ESC is never rebound) ──
                if event.type == pygame.KEYDOWN:
                    # key_handler only handles ESC (pause/quit) now.
                    # Everything else (attack, interact, inventory, potion)
                    # goes through InputManager to avoid double-fire.
                    if event.key == pygame.K_ESCAPE:
                        # Minecraft-style: ESC closes whatever inventory-like
                        # screen is open (returning any dragged item/grid
                        # contents properly) INSTEAD of opening the pause
                        # menu. Only reaches pause/quit when nothing was open.
                        if self._any_inventory_panel_open():
                            self._close_open_panel()
                        else:
                            result = self.key_handler.handle_keydown(event.key)
                            if result is True:
                                running = False
                                loop_result = "quit"
                            elif result == "pause" and menu is not None:
                                self._draw_frame()
                                pygame.display.flip()
                                pause_result = self._run_pause_menu(menu)
                                running, new_loop_result = self._handle_pause_result(pause_result, menu)
                                if new_loop_result is not None:
                                    loop_result = new_loop_result
                            elif result == "pause":
                                self.paused = not self.paused

            # ── Consume InputManager flags (once per frame, outside event loop) ──

            # Inventory toggle works whether open OR closed — must be outside the guard
            if not self.game_over and not self.paused:
                if self.input_manager.consume_inventory_toggle():
                    if self._any_inventory_panel_open():
                        self._close_open_panel()
                    else:
                        self.inventory_open = True
                        self.sound.play_open_inventory()

                # Village-standing page (V): opens from plain gameplay, closes itself.
                if self.input_manager.consume_standing_toggle():
                    if self.standing_open:
                        self._close_standing()
                    else:
                        self._open_standing()

                # Dismount key (Ctrl): climb out of a minecart / get out of bed, like Minecraft's
                # sneak. Keeps RMB free for levers, doors, items ... while riding.
                if self.input_manager.consume_dismount():
                    self._handle_dismount_key()

                # Drop-item key: the WHOLE stack drops ONLY when the mouse
                # is actually hovering an item slot (any screen: inventory,
                # chest, crafting table, anvil, furnace). With no panel
                # open — nothing to hover — pressing drop just tosses ONE
                # item from the selected hotbar slot, same as Minecraft's
                # plain Q in the normal gameplay view.
                #
                # Holding the key down keeps dropping: one immediately on
                # press, then repeating every DROP_REPEAT_INTERVAL for as
                # long as it's held, instead of needing a fresh press each time.
                if self.input_manager.consume_drop_item():
                    self._perform_drop_item()
                    self._drop_repeat_timer = DROP_REPEAT_INITIAL_DELAY

                if self.input_manager.is_drop_item_held():
                    self._drop_repeat_timer -= dt
                    if self._drop_repeat_timer <= 0:
                        self._perform_drop_item()
                        self._drop_repeat_timer = DROP_REPEAT_INTERVAL
                else:
                    self._drop_repeat_timer = 0.0

            # A drawn bow is lowered (no shot) the moment a screen opens or the game stops.
            if self._bow["drawing"] and (self.game_over or self.paused or self._any_inventory_panel_open()):
                self._bow_cancel()

            if (not self.game_over and not self.paused and not self.inventory_open
                    and not self.chest_open and not self.crafting_table_open
                    and not self.anvil_open and not self.furnace_open
                    and not self.sign_editor_open and not self.book_ui.open and not self.enchant_ui.open and not self.trade_open
                    and not self.standing_open):
                # Pause from InputManager
                if self.input_manager.consume_pause():
                    if menu is not None:
                        self._draw_frame()
                        pygame.display.flip()
                        pause_result = self._run_pause_menu(menu)
                        running, new_loop_result = self._handle_pause_result(pause_result, menu)
                        if new_loop_result is not None:
                            loop_result = new_loop_result
                    else:
                        self.paused = not self.paused

                # Mouse-driven FREE AIM: the exact angle from the player's torso to the cursor, in
                # any direction (the aim arrow drawn round the player follows it). A swing locks the
                # angle it starts at (Player.start_attack) and hits everything inside a cone around
                # it -- diagonals included. The 4-way sprite just shows the nearest direction.
                if self.player and not self.player.dying:
                    origin = self.player.aim_origin
                    aim = self.input_manager.mouse_aim_angle(
                        (origin.x - int(self.camera.offset.x), origin.y - int(self.camera.offset.y)))
                    if aim is not None:
                        self.player.aim_angle = aim
                        if not self.player.attacking:
                            self.player.direction = combat.facing_from_angle(
                                aim, self.player.direction, 1.2)

                # Keep the player's swing animation matching whatever's
                # actually in the selected hotbar slot — any "*_axe" plays
                # the axe swing, any "*_pickaxe" plays the pickaxe swing
                # (player/main_pickaxe_*.png), any "*_sword" plays the
                # sword swing, anything else (including empty) plays the
                # empty-hand swing.
                if self.player:
                    held = self._held_item_name()
                    self.player.held_tier = held.split("_")[0] if held else "iron"   # wood_/stone_/iron_ ...
                    if held and held.endswith("_sword"):
                        self.player.held_kind = "sword"
                    elif held and held.endswith("_axe"):
                        self.player.held_kind = "axe"
                    elif held and held.endswith("_pickaxe"):
                        self.player.held_kind = "pickaxe"
                    else:
                        self.player.held_kind = "empty"
                    # The swing's SHAPE (reach / arc) follows the weapon too, shovel and hoe
                    # included -- see core/combat.WEAPON_HITBOXES.
                    self.player.weapon_kind = self._held_tool_type() or "fist"

                    # Attack cooldown now varies by weapon type, same
                    # spirit as real Minecraft's per-weapon attack speed
                    # (sword ~1.6/s, axe ~0.8-1.0/s — noticeably slower
                    # — fist ~4/s — noticeably faster) even though this
                    # project's numbers are its own scale, not literal
                    # imported seconds, chosen to sit around the
                    # pre-existing flat 0.25s baseline rather than
                    # import Minecraft's raw numbers wholesale against
                    # a game already tuned around 0.25. Sword keeps the
                    # ORIGINAL 0.25 exactly — every save/build before
                    # this change already assumed that value for combat
                    # feel, and sword is the most common weapon choice,
                    # so it's the one tier that shouldn't visibly shift.
                    if held and held.endswith("_sword"):
                        self.player.attack_cooldown = self.SWORD_ATTACK_COOLDOWN
                    elif held and held.endswith("_axe"):
                        self.player.attack_cooldown = self.AXE_ATTACK_COOLDOWN
                    elif held and (held.endswith("_pickaxe") or held.endswith("_shovel")
                                    or held.endswith("_hoe")):
                        self.player.attack_cooldown = self.OTHER_TOOL_ATTACK_COOLDOWN
                    else:
                        self.player.attack_cooldown = self.UNARMED_ATTACK_COOLDOWN

                # Attack (LMB or space) — direction already set from mouse.
                # Blocked while sleeping, same as everything else that
                # isn't "RMB the bed to wake up" — see the interact
                # block's own sleeping gate just below for the fuller
                # explanation.
                attack_pressed = self.input_manager.consume_attack()
                if self.player and self._bow_update(dt, attack_pressed):
                    pass        # a bow is in hand: the attack button draws / shoots it (no melee swing)
                elif attack_pressed and not self.player.sleeping:
                    if self.player and self.player.start_attack():
                        self.sound.play_swing()

                # Cast magic (Space by default): main-hand tome, else off-hand tome.
                if (self.input_manager.consume_cast_magic() and self.player
                        and not self.player.sleeping and not self.player.dying):
                    self._cast_magic()

                # RMB = smart interact:
                #   1. If adjacent to closed chest AND mouse is over that chest → open chest UI
                #   2. If adjacent to door (open or closed) AND mouse is over it → toggle it
                #   3. If adjacent to a furnace AND mouse is over it → open furnace UI
                #   4. If adjacent to a crafting table AND mouse is over it → open 3x3 crafting UI
                #   5. If adjacent to an anvil AND mouse is over it → open anvil UI (metal gear only)
                #   6. Otherwise → use the held item in the active hotbar slot
                if self.input_manager.consume_interact():
                    mouse_tile = self._tile_under_mouse()
                    target_symbol = None
                    if mouse_tile is not None:
                        player_tile = self._tile_under_player()
                        if player_tile is not None:
                            ptx, pty = player_tile
                            mtx, mty = mouse_tile
                            # Same reach _adjacent_object_tile always used —
                            # player's own tile plus the 4 orthogonal
                            # neighbors, deliberately NOT diagonal. The key
                            # difference from before: this looks up EXACTLY
                            # the tile the mouse is aimed at, rather than
                            # separately asking "is there ANY chest/door/
                            # furnace/table/anvil somewhere adjacent" and
                            # assuming it must be the one being aimed at.
                            # That assumption broke the moment two of the
                            # same interactable type sat next to each other
                            # (e.g. two doors in a row) — whichever one a
                            # fixed scan order found first always won,
                            # silently ignoring the other regardless of
                            # where the mouse actually pointed.
                            if (mtx, mty) in ((ptx, pty), (ptx + 1, pty), (ptx - 1, pty),
                                              (ptx, pty + 1), (ptx, pty - 1)):
                                # Wall-mounted decorations (torch, lever) —
                                # see world_map.wall_torches — take priority
                                # over the wall tile they're mounted on,
                                # same as breaking already does. Checking
                                # objects FIRST here would be wrong: a wall
                                # always has a real symbol in objects, so it
                                # would always win and a wall-mounted lever
                                # could never actually be clicked.
                                target_symbol = self.world.wall_torches.get(mouse_tile)
                                if target_symbol is None:
                                    target_symbol = self.world.objects.get(mouse_tile)

                    # Sleeping locks out every OTHER interaction, and
                    # ANY RMB click at all — not just one aimed
                    # precisely at the bed tile — wakes you up. It used
                    # to require target_symbol == "Bd" specifically,
                    # but since the player's own sprite now visually
                    # covers almost the entire bed tile (see
                    # SLEEP_DRAW_Y_OFFSET_RATIO in player.py), that
                    # meant clicking exactly on yourself to wake up —
                    # not obvious. Nothing else CAN happen while
                    # sleeping anyway (every branch below is skipped
                    # regardless), so there's no downside to not
                    # requiring precise aim here.
                    if self.player.sleeping:
                        self._handle_sleep_click()
                    elif self._try_minecart_click():
                        pass     # RMB on a minecart: climb in (or, if riding, climb out)
                    elif self.villages.hovered is not None:
                        # Right-clicked an elf villager: talk to them / open the trade window.
                        self.villages.interact(self.villages.hovered)
                    elif self._try_animal_lead():
                        pass     # RMB with a lead on a sheep / cow (or on one already leashed)
                    elif animal_breeding.is_food(self._held_item_name()) and self._try_feed_animal():
                        pass     # RMB with wheat (or seeds, for chickens) on an animal: breed it (or speed up a baby)
                    elif self._held_item_name() == "bucket" and self._try_milk_cow():
                        pass     # RMB with an empty bucket on a cow: milked (see _try_milk_cow)
                    elif (target_symbol in composting.COMPOSTER_SYMBOLS
                          and self._interact_composter(mouse_tile)):
                        pass     # RMB on a composter: take its bone meal / put a compostable item in
                    elif target_symbol in ("c", "cm", "cs", "ct", "C"):
                        # "C" (already showing open) is included on purpose,
                        # not just "c"/"cm"/"cs" — a chest should be openable
                        # even while it's showing as open, the same way
                        # Minecraft lets more than one player look into the
                        # same chest at once. Right now there's only ever
                        # one player, so this mainly matters as a safety net
                        # (self-heals a chest that got persisted mid-open —
                        # see _open_chest/_save_chunk_objects) — but it also
                        # means this won't need revisiting if/when a second
                        # viewer becomes possible later.
                        #
                        # Exception: holding dirt over a chest sitting in a
                        # hole means BURY it (see _bury_chest), not open it.
                        _held = self._held_item_name()
                        if (_held in ("dirt", "netherrack") and mouse_tile is not None
                                and self._can_place_at(mouse_tile[0], mouse_tile[1], _held)):
                            self._use_held_item()
                        else:
                            self._open_chest(mouse_tile)
                    elif target_symbol == "Bk":
                        self._open_bookshelf(mouse_tile)
                    elif target_symbol in door_symbols.ALL_DOORS:
                        # Wood and castle doors still open by hand. Iron doors ("Id"/
                        # "Io") are deliberately excluded here — they no
                        # longer respond to a direct click at all, only to
                        # the nearest lever (see _interact_lever below).
                        self._toggle_door(mouse_tile)
                    elif target_symbol == "Lv":
                        self._interact_lever(mouse_tile)
                    elif target_symbol == "Bl":
                        self._ring_bell(mouse_tile)
                    elif target_symbol in ("Fu", "Ck"):
                        self._open_furnace(mouse_tile)
                    elif target_symbol == "Tc":
                        self._open_crafting_table(mouse_tile)
                    elif target_symbol == "En":
                        self.enchant_ui.open_table()
                    elif target_symbol == "An":
                        self._open_anvil(mouse_tile)
                    elif target_symbol == "Bd":
                        self._interact_bed(mouse_tile)
                    elif target_symbol in ("Sg", "Sw"):
                        self._interact_sign(mouse_tile)
                    elif target_symbol == "Le" and self._interact_lectern(mouse_tile):
                        pass     # RMB on a lectern holding a book: write in it (or read it)
                    else:
                        self._use_held_item()


                # Legacy: F key quick-use potion
                if self.input_manager.consume_use_potion() and not self.player.sleeping:
                    # Find potion in hotbar/inventory and use it
                    from dungeonscraft.ui.ui import HOTBAR_SLOTS, INV_ROWS, INV_COLS
                    for i in range(HOTBAR_SLOTS + INV_ROWS * INV_COLS):
                        if self._slots[i] and self._slots[i][0] == "potion":
                            self._drink_health_potion(i)
                            break

                # Hotbar scroll (mouse wheel)
                scroll = self.input_manager.consume_scroll()
                if scroll:
                    from dungeonscraft.ui.ui import HOTBAR_SLOTS
                    self._selected_slot = (self._selected_slot + scroll) % HOTBAR_SLOTS

                # Hotbar 1-9 key slot selection
                for slot_idx in self.input_manager.consume_hotbar_slot_keys():
                    from dungeonscraft.ui.ui import HOTBAR_SLOTS
                    if slot_idx < HOTBAR_SLOTS:
                        self._selected_slot = slot_idx

            self.sound.update(dt)
            if self.paused or self.game_over:
                self.sound.stop_minecart_ambience()
                self.sound.stop_portal_ambience()
            if self.player is not None:
                # Where "the ears" are, for every positional sound this frame.
                self.sound.set_listener(self.player.rect.centerx,
                                        self.player.rect.centery, self.tile_size)
            if self.game_over and self.player is not None:
                # The world is frozen on game over, but the player's death
                # animation still has to advance (frames, then fade).
                self.player.update_death(dt)
            if not self.game_over and not self.paused:
                self._tick_furnaces(dt)
                self._tick_effects(dt)
                self._tick_grass_spread(dt)
                self._tick_sapling_growth(dt)
                self._tick_farmland(dt)
                self._tick_water(dt)
                self._tick_lava(dt)
                self._tick_mushroom_spread(dt)
                self._tick_torch_durability(dt)

            # ── VILLAGES: trade-window upkeep. Runs even though the open window freezes
            # the world: closes it if the villager dies / is scared / is left behind.
            if self.trade_open:
                _tv = self._trade_villager
                if (_tv is None or _tv.is_dying() or _tv not in self.monsters
                        or _tv.panic_t > 0 or _tv.provoked or self.game_over or self.paused
                        or self.villages.player_dist_tiles(_tv) > 4.5):
                    self._close_trade()
                else:
                    self.trade_panel.tick(dt)

            # Like Minecraft singleplayer, ONLY the pause menu stops the world. Opening the
            # inventory / a chest / a station / the trade window / the standing page leaves
            # monsters, villagers, day-night, hunger and everything else running; the player
            # just stands still (input_blocked) and can't attack or interact until it closes.
            if self.player is not None:
                self.player.input_blocked = self._any_inventory_panel_open()
            if not self.game_over and not self.paused:
                self._eject_entities_from_solids()
                entity_rects = ([m.rect for m in self.monsters if not m.is_dying()]
                                 + [s.rect for s in self.sheep if not s.is_dying()])
                self.player.update(dt, self.world.colliders_for_rect, entity_rects=entity_rects,
                                   push_fn=self._push_entity_by_rect)
                self._tick_swim(self.player, dt, entity_rects)
                if self.player._just_starved:
                    self.player._just_starved = False
                    self.sound.play_damage()

                clamp_cam = False  # all depths now use infinite stitched viewports
                self.camera.update(self.player.rect, self.world.pixel_width,
                                   self.world.pixel_height, clamp=clamp_cam,
                                   screen_w=self.screen.get_width(),
                                   screen_h=self.screen.get_height())
                self._collect_pickups_under_player(dt)
                self._update_stair_logic(dt)
                self._prefetch_chunks()
                self._check_chunk_transition(dt)
                if self._transition_cooldown > 0:
                    self._transition_cooldown = max(0, self._transition_cooldown - dt)

                pathfinding.set_see_through(self.world.see_through)   # fences: see through, can't cross
                # Performance: the rects of every living monster are gathered ONCE per frame
                # (they are the live Rect objects, moved in place, so they stay current) instead
                # of rebuilding the whole list for each monster -- which cost n*n work and made
                # crowded cities / the castle crawl.  Each monster still gets "everyone but me".
                _pool_rects = []
                _pool_idx = {}
                for _o in self.monsters:
                    if not _o.is_dying():
                        _pool_idx[id(_o)] = len(_pool_rects)
                        _pool_rects.append(_o.rect)
                _traffic = getattr(self.villages, "traffic", None)
                if _traffic is not None:
                    _traffic.begin_frame(self.monsters, self.tile_size)   # villagers indexed by area
                self.magic.update(dt, self)
                for m in self.monsters:
                    if m.spawn_dry_check:
                        if getattr(m, "is_villager", False):
                            m.spawn_dry_check = False
                        elif not m.is_dying() and not self._ensure_dry_spawn(m):
                            m._cull = True            # no dry spot nearby: it just does not spawn
                            continue
                    if getattr(m, "magic_frozen", 0) > 0 and not m.is_dying():     # Frost Tome holds it still
                        m.magic_frozen -= dt
                        continue
                    old_px, old_py = m.pos.x, m.pos.y
                    # Player included alongside other monsters here —
                    # move_and_collide (see entity.py) doesn't care where
                    # a rect came from, so this is what makes the player
                    # solid from the MONSTER's side of the interaction.
                    # Player.update's own entity_rects (see its call
                    # site) is the other half — that's what makes
                    # monsters/sheep solid from the PLAYER's side. Both
                    # halves were needed; only having one is exactly why
                    # sheep could walk straight through the player
                    # before this.
                    _k = _pool_idx.get(id(m))
                    other_rects = (list(_pool_rects) if _k is None
                                   else _pool_rects[:_k] + _pool_rects[_k + 1:])
                    other_rects.append(self.player.rect)
                    m.update(dt, self.magic.lure(self, m, self.player.rect), self.world.colliders_for_rect,
                             self.world.w, self.world.h, self.world.is_wall_tile,
                             other_monster_rects=other_rects,
                             reachable_check=self.world.same_component,
                             other_monsters=self.monsters)
                    self._tick_swim(m, dt, other_rects)
                    if hasattr(m, '_world_px'):
                        m._world_px += m.pos.x - old_px
                        m._world_py += m.pos.y - old_py

                if _traffic is not None:
                    _traffic.end_frame()
                # ── VILLAGES: residents, doors, restocks, reputation, hover ──
                self.villages.update(dt)

                # Wheat magnet + mate-seeking: set where each animal wants to walk this frame.
                animal_breeding.prepare(
                    self.sheep, self.player.rect.center,
                    holding_food=(None if self.player.sleeping else self._held_item_name()),
                    ts=self.tile_size)

                for s in self.sheep:
                    if getattr(s, "magic_frozen", 0) > 0 and not s.is_dying():
                        s.magic_frozen -= dt
                        continue
                    if s.spawn_dry_check and not s.is_dying() and not self._ensure_dry_spawn(s):
                        s._cull = True
                        continue
                    old_px, old_py = s.pos.x, s.pos.y
                    other_sheep_rects = [o.rect for o in self.sheep if o is not s and not o.is_dying()]
                    other_sheep_rects.append(self.player.rect)
                    s.update(dt, self.player.rect, self.world.colliders_for_rect,
                             self.world.w, self.world.h, self.world.is_wall_tile,
                             other_sheep_rects=other_sheep_rects)
                    self._tick_swim(s, dt, other_sheep_rects)
                    if hasattr(s, '_world_px'):
                        s._world_px += s.pos.x - old_px
                        s._world_py += s.pos.y - old_py
                    if s.leashed and (s.lead_snapped or s.is_dying()):
                        self._release_animal_lead(s, snapped=s.lead_snapped)
                    if getattr(s, "wants_to_lay", False):       # a chicken's egg timer ran out
                        s.wants_to_lay = False
                        if not s.is_dying():
                            self._lay_egg(s)
                    if s.wants_idle_sound:
                        s.wants_idle_sound = False
                        dist_tiles = math.hypot(s.rect.centerx - self.player.rect.centerx,
                                                 s.rect.centery - self.player.rect.centery) / self.tile_size
                        self.sound.play_animal_idle(
                            s.SOUND_KIND, dist_tiles,
                            (s.rect.centerx - self.player.rect.centerx) / self.tile_size)

                self._update_projectiles(dt)        # arrows / thrown eggs in flight
                self._update_minecarts(dt)          # carts on the rails (levers, riders)
                self._tick_minecart_ambience(dt)    # minecart1.wav rolling loop

                # Breeding: in-love pairs that met make a baby (and hearts drift off the lovers).
                for parent_a, parent_b in animal_breeding.resolve(
                        self.sheep, self.tile_size, dt, particles=self.particles):
                    self.sheep.append(animal_breeding.make_baby_like(parent_a, parent_b))
                    self.particles.spawn_hearts(parent_a.rect.centerx, parent_a.rect.top, 7)

                if any(getattr(m, "_cull", False) for m in self.monsters):
                    self.monsters = [m for m in self.monsters if not getattr(m, "_cull", False)]
                if any(getattr(s, "_cull", False) for s in self.sheep):
                    self.sheep = [s for s in self.sheep if not getattr(s, "_cull", False)]
                self._freeze_unloaded_mobs()     # chunk residency: nothing lives outside the loaded chunks
                self._spawn_hit_particles()
                self.particles.update(dt)
                self._tick_fire_particles(dt)
                self.fire_particles.update(dt)
                self._tick_fire_ambience(dt)
                self._tick_monster_spawning(dt)
                self._tick_sheep_spawning(dt)
                self._nf_tick(dt)               # Netherfall: gate, Vearn, music, fire auras

                # Update player world-px by delta each frame
                if hasattr(self.player, '_world_px'):
                    self.player._world_px += self.player.pos.x - getattr(self, '_player_last_px', self.player.pos.x)
                    self.player._world_py += self.player.pos.y - getattr(self, '_player_last_py', self.player.pos.y)
                self._player_last_px = self.player.pos.x
                self._player_last_py = self.player.pos.y

                # ── Minecraft despawn rules (Mob.checkDespawn), once a second ──
                #   * farther than 128 tiles from the player: removed at once;
                #   * farther than 32 tiles for 30+ s with nobody close: 1/800 chance per
                #     game tick (20 ticks/s) to be removed -> ~2.5% per second;
                #   * within 32 tiles (or just hurt): the idle timer restarts.
                # Village residents are persistent and never despawn. Sheep (passive animals)
                # never despawn at all, like every Minecraft Animal. Mobs in UNLOADED chunks are
                # frozen in self._chunk_mobs, so none of this ever applies to them.
                self._despawn_tick += dt
                if self._despawn_tick >= 1.0:
                    elapsed = self._despawn_tick
                    self._despawn_tick = 0.0
                    ts_ = self.tile_size
                    pcx, pcy = self.player.rect.center
                    p_per_s = 1.0 - (1.0 - 1.0 / 800.0) ** 20
                    survivors = []
                    for m in self.monsters:
                        if m.is_dying() or getattr(m, "persistent", False):
                            survivors.append(m)    # dying, or a village resident: never despawned
                            continue
                        dist_tiles = math.hypot(m.rect.centerx - pcx, m.rect.centery - pcy) / ts_
                        if dist_tiles > 128:
                            continue
                        if dist_tiles > 32 and getattr(m, "_hit_t", 0.0) <= 0:
                            m._despawn_idle = getattr(m, "_despawn_idle", 0.0) + elapsed
                            if m._despawn_idle > 30.0 and random.random() < p_per_s:
                                continue
                        else:
                            m._despawn_idle = 0.0
                        survivors.append(m)
                    self.monsters = survivors

                # Coords — use float pixel-based calculation for ALL depths so the
                # display always shows sub-tile precision (same style as overworld).
                # Skip recomputing on the first frame after a chunk transition
                # (_transition_cooldown just set to 0.25) — the rect/pos haven't
                # fully settled yet and the coord would flicker by ±1 tile.
                _just_transitioned = self._transition_cooldown >= 0.24
                if not _just_transitioned:
                    # All depths now use the same IW-based viewport formula.
                    # Using CHUNK_W instead of IW would cause ±2 tile jumps on
                    # every chunk transition (the same bug that was fixed for overworld).
                    wx_f, wy_f, wx, wy = self._player_world_tile()
                    wx_f = round(wx_f, 2)
                    wy_f = round(wy_f, 2)
                    self.world_state.update_player_pos(wx, wy, self.current_depth)
                    self._display_wx_f = wx_f
                    self._display_wy_f = wy_f

                for m in self.monsters:
                    if m.is_dying() or getattr(m, "magic_frozen", 0) > 0:     # frozen: can't attack
                        continue
                    # Weapon-swing sound, once per swing, from wherever the
                    # swinger is (hostile mobs and guard villagers alike).
                    if getattr(m, "attacking", False):
                        if not getattr(m, "_swing_snd_done", False):
                            m._swing_snd_done = True
                            self.sound.play_at("swing", m.rect.centerx, m.rect.centery)
                    else:
                        m._swing_snd_done = False
                    # A hostile mob that picked an ELF as its target (see
                    # Monster.TARGETS_ELVES) fights that elf, not the player.
                    elf_target = getattr(m, "target", None)
                    if elf_target is not None and elf_target is not PLAYER_TARGET:
                        if elf_target.is_dying():
                            continue
                        if m.deals_touch_damage:
                            # The mob's own cooldown starts when it STRIKES (touch_strike_ready),
                            # whether or not the victim takes it: nothing has invincibility.
                            if m.touch_strike_ready(pygame.Vector2(m.rect.center).distance_to(
                                    elf_target.rect.center) <= self.tile_size * 0.75):
                                if elf_target.take_damage(self.MONSTER_TOUCH_DAMAGE, attacker=m):
                                    self.sound.play_at("hurt", elf_target.rect.centerx, elf_target.rect.centery)
                                    elf_target.apply_knockback(
                                        pygame.Vector2(elf_target.rect.center) - pygame.Vector2(m.rect.center),
                                        *combat.MOB_KNOCKBACK)
                        elif m.consume_melee_hit(elf_target.rect):
                            if elf_target.take_damage(m.attack_damage, attacker=m):
                                self.sound.play_at("hurt", elf_target.rect.centerx, elf_target.rect.centery)
                                elf_target.apply_knockback(
                                    combat.hit_push_direction(m.rect.center, m.attack_angle,
                                                              elf_target.rect.center),
                                    *combat.MOB_KNOCKBACK)
                        continue
                    if not m.deals_touch_damage:
                        # Melee mobs (undead, angry elves) don't hurt by touch:
                        # only a swing that actually lands, once per swing,
                        # on its strike frame -- see MeleeMonster.consume_melee_hit.
                        if m.consume_melee_hit(self.player.rect):
                            raw_hit = m.attack_damage
                            dmg = crafting.apply_armor_reduction(raw_hit, self.equipped)
                            if self.player.take_damage(dmg, attacker=m):
                                self._consume_armor_durability(raw_hit)
                                self.sound.play_damage()
                                push = combat.hit_push_direction(m.rect.center, m.attack_angle,
                                                                 self.player.rect.center)
                                self.player.apply_knockback(push, *combat.PLAYER_KNOCKBACK)
                                self.player.hit_stun()
                                if getattr(m, "IGNITE_SECONDS", 0) and self._effects.get("fire", 0.0) <= 0.0:
                                    self.player.burn_t = max(getattr(self.player, "burn_t", 0.0),
                                                             m.IGNITE_SECONDS)
                        continue
                    # Minecraft-zombie style: a touch mob lands ONE hit, then has to
                    # wait its attack cooldown (TOUCH_ATTACK_COOLDOWN) before it can hit
                    # again. The cooldown belongs to the MOB and starts when it strikes
                    # (touch_strike_ready) -- the player has no post-hit invincibility.
                    if m.touch_strike_ready(
                            pygame.Vector2(m.rect.center).distance_to(self.player.rect.center) <= self.tile_size * 0.75):
                        # See crafting.apply_armor_reduction's own docstring
                        # for the full formula and why it replaced a flat
                        # per-piece subtraction (that old approach was
                        # exactly the reported bug: any single armor piece
                        # worth >= this hit's own 1-point size reduced it
                        # straight to zero, making the player immune).
                        _touch = getattr(m, "TOUCH_DAMAGE", self.MONSTER_TOUCH_DAMAGE)   # magma slime hits harder
                        dmg = crafting.apply_armor_reduction(_touch, self.equipped)
                        if self.player.take_damage(dmg, attacker=m):
                            if getattr(m, "IGNITE_SECONDS", 0) and self._effects.get("fire", 0.0) <= 0.0:
                                self.player.burn_t = max(getattr(self.player, "burn_t", 0.0), m.IGNITE_SECONDS)
                            # Same raw (pre-reduction) value the reduction
                            # above used — see _consume_armor_durability's
                            # own docstring for why it needs the raw hit
                            # size, not what actually got through.
                            self._consume_armor_durability(self.MONSTER_TOUCH_DAMAGE)
                            self.sound.play_damage()
                            push = pygame.Vector2(self.player.rect.center) - pygame.Vector2(m.rect.center)
                            self.player.apply_knockback(push, *combat.PLAYER_KNOCKBACK)
                            self.player.hit_stun()

                # Monster-player separation: push apart along the vector between centers.
                # While the player is invincible, ONLY push the monster — never the player.
                #
                # BUG FIX: previously used int() for the wall-check move, which rounds
                # sub-pixel nudges to 0 — the wall check always passed but the player's
                # float pos kept accumulating tiny additions every frame, making the rect
                # cross integer boundaries unpredictably (visible coord jitter).
                # Fix: use round() so the wall check tests an actually-moved rect, and
                # snap pos back from rect after any move to kill float drift entirely.
                player_invuln = self.player._protect_t > 0
                for m in self.monsters:
                    if m.is_dying():
                        continue
                    if not self.player.rect.colliderect(m.rect):
                        continue
                    ov = pygame.Vector2(self.player.rect.center) - pygame.Vector2(m.rect.center)
                    if ov.length_squared() == 0:
                        ov = pygame.Vector2(1, 0)
                    dist = ov.length()
                    min_dist = (self.player.rect.width + m.rect.width) / 2.0
                    push = min_dist - dist
                    if push <= 0:
                        continue
                    nudge = ov.normalize() * push
                    # Round to nearest pixel so the wall-check rect actually moves and
                    # sub-pixel pushes don't ghost-accumulate in player.pos.
                    inx = int(round(nudge.x))
                    iny = int(round(nudge.y))
                    if inx == 0 and iny == 0:
                        # Sub-pixel overlap — skip entirely; prevents infinite float drift.
                        continue
                    if not player_invuln:
                        # Try pushing player; if wall-blocked, push monster instead
                        new_rect = self.player.rect.move(inx, iny)
                        if not any(new_rect.colliderect(c) for c in self.world.colliders_for_rect(new_rect)):
                            self.player.rect.topleft = (new_rect.x, new_rect.y)
                            # Snap pos to rect so there is zero float drift after this move.
                            self.player.pos.x = float(self.player.rect.x)
                            self.player.pos.y = float(self.player.rect.y)
                            continue
                    # Invincible (or player wall-blocked): push monster the full amount
                    mon_cand = m.rect.move(-inx, -iny)
                    if not any(mon_cand.colliderect(c) for c in self.world.colliders_for_rect(mon_cand)):
                        m.rect.topleft = (mon_cand.x, mon_cand.y)
                        # Snap monster pos to rect for the same reason.
                        m.pos.x = float(m.rect.x)
                        m.pos.y = float(m.rect.y)

                # Monster-monster separation: push overlapping monsters apart along the
                # vector between their centers. Full overlap resolved each frame so they
                # never stay stuck oscillating between axes.
                # Skip pairs where either monster is in knockback — _move_and_collide handles that.
                # Performance: only monsters in the same / a neighbouring 3-tile cell can touch, so
                # each one is tested against those instead of against ALL later monsters (n*n pair
                # tests in a crowded city).  Candidates are tried in the same order as before.
                _mons = self.monsters
                _cell = max(1, int(self.tile_size * 3))
                _cells = {}
                for _i, _mm in enumerate(_mons):
                    _cx, _cy = _mm.rect.center
                    _cells.setdefault((_cx // _cell, _cy // _cell), []).append(_i)
                for i in range(len(_mons)):
                    ma = _mons[i]
                    if ma.is_dying() or ma._knock_t > 0:
                        continue
                    _gx, _gy = ma.rect.centerx // _cell, ma.rect.centery // _cell
                    _near = []
                    for _ax in (_gx - 1, _gx, _gx + 1):
                        for _ay in (_gy - 1, _gy, _gy + 1):
                            _lst = _cells.get((_ax, _ay))
                            if _lst:
                                _near.extend(_j for _j in _lst if _j > i)
                    _near.sort()
                    for j in _near:
                        mb = _mons[j]
                        if mb.is_dying() or mb._knock_t > 0:
                            continue
                        # A villager that has been stuck behind another for too long may walk
                        # through it for a moment (traffic.py, last resort).
                        if getattr(ma, "ghosting", False) or getattr(mb, "ghosting", False):
                            continue
                        if not ma.rect.colliderect(mb.rect):
                            continue
                        ov = pygame.Vector2(ma.rect.center) - pygame.Vector2(mb.rect.center)
                        if ov.length_squared() == 0:
                            ov = pygame.Vector2(1, 0)
                        # Minimum separation distance = sum of half-widths along push direction
                        dist = ov.length()
                        min_dist = (ma.rect.width + mb.rect.width) / 2.0
                        push = (min_dist - dist) / 2.0
                        if push <= 0:
                            continue
                        nudge = ov.normalize() * push
                        # Move each monster half the push, wall-check each independently.
                        # Use round() so sub-pixel nudges don't ghost-accumulate in pos.
                        inx = int(round(nudge.x))
                        iny = int(round(nudge.y))
                        if inx == 0 and iny == 0:
                            continue
                        cand_a = ma.rect.move(inx, iny)
                        if not any(cand_a.colliderect(c) for c in self.world.colliders_for_rect(cand_a)):
                            ma.rect.topleft = (cand_a.x, cand_a.y)
                            ma.pos.x = float(ma.rect.x); ma.pos.y = float(ma.rect.y)
                        cand_b = mb.rect.move(-inx, -iny)
                        if not any(cand_b.colliderect(c) for c in self.world.colliders_for_rect(cand_b)):
                            mb.rect.topleft = (cand_b.x, cand_b.y)
                            mb.pos.x = float(mb.rect.x); mb.pos.y = float(mb.rect.y)

                self._guard_player_in_wall()

                if not self.player.is_alive():
                    self.game_over = True
                    self.paused = False
                    self.player.start_death()   # idempotent; plays the death frames, then fades
                    # The world no longer freezes behind an open screen, so you can die with a
                    # chest/inventory/trade window open: close it properly first (anything on the
                    # cursor goes back to the inventory so the death drop includes it). No
                    # autosave -- those closes would otherwise write the pre-death inventory.
                    if self._any_inventory_panel_open():
                        self._suppress_autosave = True
                        try:
                            for _ in range(5):
                                if not self._any_inventory_panel_open():
                                    break
                                self._close_open_panel()
                        finally:
                            self._suppress_autosave = False
                    if not self._death_drops_spawned:
                        self._drop_inventory_on_death()
                        self._death_drops_spawned = True
                        self._clear_player_status()      # no burning / potion effects over the corpse
                    if not self._gameover_sfx_played:
                        self.sound.stop_music()
                        self.sound.stop_fire_ambience()
                        self.sound.stop_lava_ambience()
                        self.sound.stop_portal_ambience()
                        self.sound.play_gameover()
                        self._gameover_sfx_played = True

            self._try_spawn_monster_drops()
            self._try_spawn_sheep_drops()

            if (not self.game_over and not self.paused and not self.inventory_open
                    and not self.chest_open and not self.crafting_table_open
                    and not self.anvil_open and not self.furnace_open
                    and not self.sign_editor_open and not self.book_ui.open and not self.enchant_ui.open and not self.trade_open
                    and not self.standing_open
                    and self.player.attack_hitbox_active()
                    and not self.player.attack_damage_applied):
                dmg = self._held_combat_damage()
                if "strength" in self._effects:
                    dmg = int(round(dmg * 1.5)) if isinstance(dmg, int) else dmg * 1.5
                for m in self.monsters:
                    if self.player.attack_hits_rect(m.hurt_rect):   # the taller "can be struck" box, inside the cone
                        if m.take_damage(dmg, attacker=PLAYER_TARGET):
                            m.apply_knockback(
                                combat.hit_push_direction(self.player.aim_origin, self.player.attack_angle,
                                                          m.rect.center),
                                *combat.MOB_KNOCKBACK)
                            self.sound.play_at("hit", m.rect.centerx, m.rect.centery)
                            # Durability consumed PER TARGET HIT, not
                            # once per swing — matches Minecraft's own
                            # accounting ("hitting a mob counts as 2
                            # uses" is stated per-mob on the durability
                            # wiki page, not per-swing), so a single
                            # swing that happens to connect with
                            # multiple targets costs durability for
                            # each one it actually lands on.
                            self._consume_tool_durability(self._selected_slot)
                for s in self.sheep:
                    if self.player.attack_hits_rect(s.hurt_rect):
                        # take_damage() itself starts the flee timer (see
                        # sheep.py) — nothing extra to trigger here.
                        if s.take_damage(dmg):
                            s.apply_knockback(
                                combat.hit_push_direction(self.player.aim_origin, self.player.attack_angle,
                                                          s.rect.center),
                                *combat.MOB_KNOCKBACK)
                            dist_tiles = math.hypot(s.rect.centerx - self.player.rect.centerx,
                                                     s.rect.centery - self.player.rect.centery) / self.tile_size
                            self.sound.play_animal_hurt(
                                s.SOUND_KIND, dist_tiles,
                                (s.rect.centerx - self.player.rect.centerx) / self.tile_size)
                            self._consume_tool_durability(self._selected_slot)
                for _cart in list(self.minecarts):
                    if not _cart.rider and self.player.attack_hits_rect(self._cart_hit_rect(_cart)):
                        self._break_minecart(_cart)         # hit a minecart: it breaks, the item drops
                self._hit_breakable_objects()
                self.player.attack_damage_applied = True

            if not self.paused:
                self.monsters = [m for m in self.monsters if not m.is_dead()]
                self.sheep = [s for s in self.sheep if not s.is_dead()]

            self.profiler.mark("update")    # input + all game logic of this frame
            self._draw_frame()
            pygame.display.flip()
            self.profiler.mark("flip")

        # ── Leaving the game loop (menu / quit): silence everything ──
        # _handle_pause_result() stops sounds, but the rest of that final
        # frame can restart them (fire ambience, sheep...), so stop here,
        # after the loop has actually finished.
        self.sound.stop_fire_ambience()
        self.sound.stop_lava_ambience()
        self.sound.stop_minecart_ambience()
        self.sound.stop_portal_ambience()
        pygame.mixer.stop()   # leftover sfx channels (does not touch mixer.music)

        # ── Autosave on exit — always, every time ─────────────────────
        # Anything still sitting in the anvil (a tool mid-repair + its ingots)
        # or on the cursor isn't part of the save -- put it back first so
        # closing the window can't eat it.
        if self.anvil_open:
            self._close_anvil()
        self._save_chunk_objects()          # placed carts are saved with the game now (not stowed)
        self.save_manager.autosave(self, reason="game exit")
        return loop_result

    def _run_pause_menu(self, menu) -> dict:
        """Open the ESC pause menu with every sound effect frozen.

        The menu runs its own blocking loop, so without this the minecart / fire loops and any
        one-shot still playing would keep sounding behind the menu. pygame.mixer.pause() freezes
        every channel that is playing right now (music is separate and untouched; the menu's own
        click sounds use new channels, so they still work). Resume continues them."""
        try:
            self.sound.stop_minecart_ambience()      # cart rumble: gone for good, restarts if it still rolls
            self.sound.stop_portal_ambience()        # gate hum: likewise
            pygame.mixer.pause()
        except Exception:
            pass
        try:
            result = menu.run_pause_menu()
        finally:
            try:
                pygame.mixer.unpause()
            except Exception:
                pass
        # The Player Skin screen (pause menu) saved new colours: rebuild the player's sprites now.
        try:
            from dungeonscraft.core import skin as _skin
            if _skin.consume_changed() and self.player is not None:
                self.player.apply_skin()
        except Exception:
            pass
        return result

    def _handle_pause_result(self, pause_result: dict, menu=None):
        """
        Shared handler for whatever the pause menu returns, used by both
        call sites (ESC-via-key_handler and InputManager's pause action)
        so they can't drift out of sync.

        Returns (running, loop_result) — same shape both call sites need
        to assign back onto their local loop variables.
        """
        # The Settings screen (reachable from here) can change display
        # scale — apply it now regardless of which pause-menu action was
        # ultimately chosen, since the scale change itself doesn't
        # depend on what the player did afterward (Resume, Save, ...).
        if self.settings.display_scale != self.display_scale:
            self.apply_display_scale(self.settings.display_scale)
            if menu is not None:
                menu.set_input_manager(self.input_manager)   # a new InputManager was just built above

        action = pause_result.get("action")

        if action == "quit":
            return False, "quit"

        elif action == "main_menu":
            self.sound.stop_music()
            self.sound.stop_fire_ambience()
            self.sound.stop_lava_ambience()
            self.sound.stop_minecart_ambience()
            self.sound.stop_portal_ambience()
            return False, "main_menu"

        elif action == "save":
            # Manual save into whichever slot this session is using.
            slot = getattr(self, "_current_slot", 0)
            ok = self.save_manager.save(slot, self)
            self._show_save_toast(ok, slot)

        # "resume" (or anything else) — nothing to do, loop continues.
        return True, None

    def _show_save_toast(self, ok: bool, slot: int):
        """Brief on-screen confirmation after a manual save from the pause menu."""
        self._save_toast_text = (
            f"Game saved (Slot {slot + 1})" if ok else "Save failed — see console"
        )
        self._save_toast_timer = 2.0

    def _draw_placement_highlight(self):
        """
        While the player is holding a placeable item (see
        PLACEABLE_ITEMS) and no inventory-like screen is covering the
        view, draw a translucent square over the tile the mouse is
        aiming at: green if _place_block would actually succeed there
        right now, red if it wouldn't (out of reach, occupied, wrong
        surface, etc. — see _can_place_at for the exact rules, which
        this reuses directly rather than re-deriving). Purely visual —
        never changes game state, and can be turned off entirely via
        Settings > Placement Highlight.
        """
        if not self.settings.placement_highlight:
            return
        if self.world is None or self.player is None:
            return
        if (self.inventory_open or self.chest_open or self.crafting_table_open
                or self.anvil_open or self.furnace_open or self.sign_editor_open
                or self.book_ui.open or self.enchant_ui.open
                or self.trade_open or self.standing_open or self.paused or self.game_over):
            return

        held = self._slots[self._selected_slot] if self._slots else None
        if held is None:
            return
        item_name = held[0]
        if item_name not in self.PLACEABLE_ITEMS and item_name not in self.BUCKET_ITEMS:
            return

        mouse_tile = self._tile_under_mouse()
        if mouse_tile is None:
            return
        tx, ty = mouse_tile

        valid = self._can_place_at(tx, ty, item_name)
        color = (80, 220, 90, 90) if valid else (220, 70, 70, 90)
        border_color = (110, 250, 120, 200) if valid else (250, 90, 90, 200)

        sx = tx * self.tile_size - int(self.camera.offset.x)
        sy = ty * self.tile_size - int(self.camera.offset.y)
        highlight = pygame.Surface((self.tile_size, self.tile_size), pygame.SRCALPHA)
        highlight.fill(color)
        pygame.draw.rect(highlight, border_color, highlight.get_rect(), 2)
        self.screen.blit(highlight, (sx, sy))

    def _draw_frame(self):
        """Render one complete game frame to self.screen (no flip)."""
        if self.world is None or self.player is None:
            self.screen.fill((0, 0, 0))
            return
        sw = self.screen.get_width()
        sh = self.screen.get_height()
        self.screen.fill((0, 0, 0))
        _shadow_mod.set_ground_fade(self._shadow_fade)
        self.world.draw(self.screen, self.camera.offset, self.tileset,
                        object_registry=self.object_registry, wall_type=self.wall_type,
                        anim_t=self._playtime,
                        lever_frame_fn=lambda tx, ty: self._lever_frame((tx, ty)),
                        symbol_override_fn=self._furnace_render_symbol,
                                bell_frame_fn=lambda tx, ty: self._bell_frame((tx, ty)))
        self.water.draw_flow(self.screen, self.camera.offset, self.tile_size, self.world, self.tileset)
        self.lava.draw(self.screen, self.camera.offset, self.tile_size, self.world, self.tileset)
        self.water.draw_fx(self.screen, self.camera.offset, self.tile_size)
        self._nf_draw_world_fx()        # open skull gates (animated) + Vearn's ground telegraphs
        self.profiler.mark("world")
        self.item_drops.draw(self.screen, int(self.camera.offset.x), int(self.camera.offset.y),
                             self.current_depth,
                             icon_fn=self.ui.get_world_item_icon, font=self.ui.font_small,
                             base_size=max(8, int(self.tile_size * 0.45)))
        # Performance: the loaded map is several screens big and every villager in it used to be
        # drawn every frame (sprite, shadow, badge, ...), on screen or not.  Anything farther than a
        # generous margin outside the screen is skipped (drawing has no side effects).  A leashed
        # one is always drawn: its rope runs from the player to it.
        _pad = max(256, int(self.tile_size * 5))
        _view = pygame.Rect(int(self.camera.offset.x) - _pad, int(self.camera.offset.y) - _pad,
                            sw + 2 * _pad, sh + 2 * _pad)
        for m in self.monsters:
            if _view.colliderect(m.rect) or getattr(m, "leashed", False):
                m.draw(self.screen, self.camera.offset)
        for s in self.sheep:
            if _view.colliderect(s.rect) or getattr(s, "leashed", False):
                s.draw(self.screen, self.camera.offset)
        self._nf_draw_air_fx()          # Vearn's orbs, pillars, shockwave
        self._draw_minecarts()
        self._draw_animal_leads()
        self.magic.draw_under(self, self.screen)
        self._draw_player_sprite()
        self._draw_projectiles()
        self.magic.draw_world(self, self.screen)
        self._draw_player_swing_fx()
        self._draw_wheat_cover()
        self.particles.draw(self.screen, int(self.camera.offset.x), int(self.camera.offset.y))
        self.fire_particles.draw(self.screen, int(self.camera.offset.x), int(self.camera.offset.y))
        self._draw_sleep_zs()
        self.profiler.mark("entities")
        _night_a = self._night_alpha(self._playtime,
                                     is_underground=self.current_depth != DEPTH_OVERWORLD)
        # In full daylight lighting.draw() returns at once and never looks at the light list, so
        # don't walk every object in the loaded world looking for torches / campfires / lava
        # just to throw the answer away (it used to do that on every frame).
        _lights = self._lights_to_render() if _night_a > 0 else []
        self._prof_info = (_night_a, len(_lights))      # shown in the F3 profiler dump
        self.profiler.mark("lightlist")
        self.lighting.draw(self.screen, _night_a, _lights, self.tile_size, self.camera.offset)
        self.profiler.mark("lighting")
        self._draw_aim_arrow()
        self._draw_placement_highlight()
        self.ui.draw_effects(self.screen, sw, self._effects)
        if not (self.crafting_table_open or self.anvil_open):
            self._recipe_ghost = None           # a ghost never outlives its station
        self.ui.station_ghost = self._recipe_ghost
        anvil_plan = self._anvil_repair_plan() if self.anvil_open else None
        _ui_result = self.ui.draw(
            self.screen, sw, sh,
            player_hp=self.player.hp,
            player_max_hp=self.player.max_hp,
            player_hunger=self.player.hunger,
            player_max_hunger=self.player.max_hunger,
            player_energy=self.player.energy,
            player_max_energy=self.player.max_energy,
            player_energy_denied=self.player.energy_denied_t > 0,
            paused=self.paused,
            # The "You died" screen waits for the death animation to finish.
            game_over=self.game_over and self.player.death_anim_finished,
            inventory_open=self.inventory_open,
            hotbar=self._hotbar_list(),
            inv_grid=self._inv_grid_list(),
            selected_slot=self._selected_slot,
            dragging=self._dragging,
            seed_display=self.seed_manager.seed_display(),
            depth=self.current_depth,
            coords=self.world_state.coords_display(self._display_wx_f, self._display_wy_f),
            chest_open=self.chest_open,
            chest_slots=self._chest_slots if self.chest_open else None,
            drag_src_area=self._drag_src_area,
            equipped=self.equipped,
            craft_grid_basic=self._craft_grid_basic,
            craft_result_basic=crafting.craft_preview(self._craft_grid_basic, 2, crafting.CRAFTING_RECIPES_BASIC),
            crafting_table_open=self.crafting_table_open,
            craft_grid_table=self._craft_grid_table,
            craft_result_table=crafting.craft_preview(self._craft_grid_table, 3, crafting.CRAFTING_RECIPES_TABLE_FULL) if self.crafting_table_open else None,
            anvil_open=self.anvil_open,
            craft_grid_anvil=self._craft_grid_anvil,
            craft_result_anvil=(((anvil_plan.item, 1) if anvil_plan is not None else
                                 crafting.craft_preview(self._craft_grid_anvil, 3, crafting.CRAFTING_RECIPES_ANVIL))
                                if self.anvil_open else None),
            anvil_grid_durability=self._anvil_grid_durability_lookup() if self.anvil_open else None,
            anvil_result_durability=((anvil_plan.new_uses, anvil_plan.max_uses)
                                     if anvil_plan is not None and not anvil_plan.is_full else None),
            anvil_result_tooltip=self._anvil_repair_tooltip(anvil_plan) if anvil_plan is not None else None,
            anvil_hint=("Repair: damaged iron/gold gear + ingots, or two of the same item"
                        if self.anvil_open and not self.recipe_book_open else None),
            furnace_open=self.furnace_open,
            furnace_state=self._furnace_state.get(self._wkey(self._open_furnace_tile)) if self.furnace_open and self._open_furnace_tile else None,
            smelt_fraction=self.smelt_progress_fraction(self._open_furnace_tile) if self.furnace_open and self._open_furnace_tile else 0.0,
            fuel_fraction=self.fuel_fraction(self._open_furnace_tile) if self.furnace_open and self._open_furnace_tile else 0.0,
            hotbar_durability=self._hotbar_durability_lookup(),
            inv_durability=self._inv_grid_durability_lookup(),
            item_stat_lines=self._item_tooltip_lines,
            chest_durability=self._chest_durability_lookup() if self.chest_open else None,
            chest_stat_lines=self._chest_item_tooltip_lines,
            offhand_durability=self._offhand_durability_display(),
            equip_durability=self._equip_durability_lookup(),
        )
        # Debug overlay — drawn above game, below cursor
        self.profiler.mark("hud")
        if hasattr(self, 'debug'):
            try:
                self.debug.draw(self.screen, self)
            except Exception:
                # The F3 overlay is a developer aid: if it ever breaks, print the error and
                # switch it off instead of taking the whole game down with it.
                import traceback
                traceback.print_exc()
                self.debug.active = False
        self.profiler.mark("debug")
        # Store respawn button rect (returned by ui.draw when game_over)
        self._respawn_btn_rect = _ui_result
        self._draw_drink_cooldown(sw, sh)
        self._draw_starve_countdown(sw, sh)

        # ── Sign text editor (own dedicated draw, not threaded through
        # the big self.ui.draw(...) call above) — see _draw_sign_editor
        # for why this is a separate method rather than yet another
        # keyword argument on that already-large call.
        if self.sign_editor_open:
            self._draw_sign_editor(sw, sh)
        if self.book_ui.open:
            self.book_ui.draw(self.screen, sw, sh)
        if self.enchant_ui.open:
            self.enchant_ui.draw(self.screen, sw, sh)
        if self.map_ui.open:
            self.map_ui.draw(self.screen, sw, sh)

        # ── Villages: trade window + "Entering <village>" banner / toasts ──
        if self.trade_open and self._trade_villager is not None:
            self.trade_panel.draw(self.screen, self._trade_villager, self.input_manager.mouse_pos())
        if self.standing_open:
            self.standing_panel.draw(self.screen, self.input_manager.get_key_name("village_standing"))
        else:
            self.villages.draw_feedback(self.screen)     # (would draw on top of the page's rows)

        # ── Recipe book — button always shown while a station screen is
        # open (matches real Minecraft always showing the book icon on
        # a crafting screen), panel only when actually toggled open.
        # Same "separate draw method, not threaded through the big
        # self.ui.draw(...) call" reasoning as the sign editor above —
        # this has its own transient state (current tab, scroll offset)
        # that doesn't fit that call's fixed keyword-argument shape.
        if self.crafting_table_open or self.anvil_open:
            size = CRAFT_ANVIL_SIZE if self.anvil_open else CRAFT_TABLE_SIZE
            self.ui.draw_recipe_book_button(self.screen, sw, sh, size, self.recipe_book_open)
            if self.recipe_book_open:
                self._draw_recipe_book(sw, sh, size)

        self._draw_recipe_toast(sw, sh)

        # ── Save confirmation toast (from pause-menu "Save Game") ──────
        if not self.settings.notify_enabled("status"):
            self._save_toast_timer = 0.0                    # switched off in Settings > Notifications
        if self._save_toast_timer > 0 and self._save_toast_text:
            self._save_toast_timer = max(0.0, self._save_toast_timer - self._toast_dt("save"))
            font = self.ui.font_small
            txt_surf = font.render(self._save_toast_text, True, (255, 255, 255))
            pad_x, pad_y = 14, 8
            box_w = txt_surf.get_width() + pad_x * 2
            box_h = txt_surf.get_height() + pad_y * 2
            box_x = sw // 2 - box_w // 2
            box_y = 14 + self._nf_boss_bar_offset()      # sits under Vearn's bar while it is on screen
            box = pygame.Surface((box_w, box_h), pygame.SRCALPHA)
            box.fill((20, 20, 30, 210))
            pygame.draw.rect(box, (90, 200, 120, 255), box.get_rect(), 2, border_radius=6)
            self.screen.blit(box, (box_x, box_y))
            self.screen.blit(txt_surf, (box_x + pad_x, box_y + pad_y))

        self._nf_draw_hud()             # Vearn's boss bar -- on top of the lighting pass and the HUD

        # Draw custom cursor last so it's always on top of everything
        if hasattr(self, 'input_manager'):
            self.input_manager.draw_cursor(self.screen, scaled=True)   # gameplay: follows display scale
        self.profiler.mark("hud")