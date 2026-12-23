"""
save_manager.py — DungeonsCraft
--------------------------------
Robust Minecraft-style save system.

HOW IT WORKS (Minecraft approach):
  • The world is 100% procedural from a SEED — the seed is the world.
    We never need to store the terrain tiles because they are always
    regenerated identically from the same seed.

  • What we MUST save (state that diverges from pure generation):
      - seed           — which world this is
      - player position (wx, wy, depth)
      - player HP / max_hp
      - player hunger / max_hunger
      - player_spawn_point — bed spawn point, or null if none set
      - inventory
      - chunk_obj_cache — which chests are open, which doors moved, etc.
      - spawned_chunks  — which chunks have already had their monsters
                          spawned (so they don't respawn on reload)
      - nav_stack       — dungeon navigation stack (for depth transitions)
      - playtime        — real seconds played (never advanced by sleeping)
      - world_time      — day/night clock (sleeping skips it ahead)

SAVE FORMAT  saves/slot_N.json  (versioned JSON, atomic write via .tmp)
AUTOSAVE     saves/autosave.json — written every AUTO_SAVE_INTERVAL
             seconds (2s), AND immediately on every chunk crossing,
             stair use, furnace/chest close, and game exit — so nothing
             meaningful waits on the timer; the timer is just the
             safety net for whatever happens in between (combat,
             standing still crafting repeatedly, etc). A crash or
             Alt+F4 loses at most ~2 seconds of progress, and a clean
             exit (including Ctrl+C / an uncaught crash — see
             _emergency_flush) always does one last FULL save on the
             way out, not just a position update.

ATOMIC WRITES:
  Write to slot_N.json.tmp → rename → slot_N.json
  This prevents corruption if the game crashes mid-save.

BACKUP:
  Before overwriting a slot, the old file is copied to slot_N.bak
  so a single previous save is always recoverable.

ONE SAVE SLOT PER WORLD (as many as you like). The autosave writes INTO the active slot; there is no shared file.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Optional

from dungeonscraft.gameplay import books      # written books: their text is saved with the world
from dungeonscraft.gameplay import maps       # explorer maps + buried treasure: saved with the world

SAVE_VERSION   = 10         # bump when format changes (6: chest / placed-torch keys are WORLD coords; 7: wheat has 4 stages, ripe = "Wh4"; 8: placed minecarts are saved; 9: furniture item "table" renamed to "lectern"; 10: placed lectern object symbol "t" -> "Le")
THUMB_W        = 160        # world-list thumbnail width (px)
THUMB_INTERVAL = 30.0       # seconds between thumbnail refreshes while playing
AUTO_SAVE_INTERVAL  = 2.0    # seconds between full disk writes
POSITION_SAVE_INTERVAL = 0.0  # position tracked every frame (in memory)

DEPTH_NAMES = {0: "Overworld", 1: "Dungeon", 2: "Deep", 3: "Mine"}

# Tracks which slot was most recently active (for "Continue").  Written
# next to the slots, not inside any single slot file, so it survives
# independently of which slot is currently loaded.
_LAST_SLOT_FILENAME = "last_slot.json"


# ──────────────────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────────────────

def _slot_path(saves_dir: Path, slot: int) -> Path:
    return saves_dir / f"slot_{slot}.json"

_SLOT_FILE_RE = re.compile(r"^slot_(\d+)\.json$")


def _existing_slot_ids(saves_dir: Path) -> list:
    """Every slot number that has a save file on disk, ascending.  There is no fixed slot count:
    worlds are created on demand and the world list simply grows."""
    ids = []
    try:
        for f in saves_dir.iterdir():
            m = _SLOT_FILE_RE.match(f.name)
            if m:
                ids.append(int(m.group(1)))
    except OSError:
        pass
    return sorted(ids)

def _autosave_path(saves_dir: Path) -> Path:
    """Legacy global autosave — only used as a last-resort fallback when
    no slot is active yet (should not happen in normal play anymore)."""
    return saves_dir / "autosave.json"

def _backup_path(saves_dir: Path, slot: int) -> Path:
    return saves_dir / f"slot_{slot}.bak"

def _tmp_path(p: Path) -> Path:
    return p.parent / (p.name + ".tmp")

def _thumb_path(saves_dir: Path, slot: int) -> Path:
    return saves_dir / f"slot_{slot}.png"

def _slot_files(saves_dir: Path, slot: int) -> list:
    """EVERY file that belongs to a slot -- save, previous-save backup, thumbnail, temp files."""
    main = _slot_path(saves_dir, slot)
    return [main, _tmp_path(main), _backup_path(saves_dir, slot),
            _tmp_path(_backup_path(saves_dir, slot)), _thumb_path(saves_dir, slot)]

def _last_slot_path(saves_dir: Path) -> Path:
    return saves_dir / _LAST_SLOT_FILENAME


def _read_last_slot(saves_dir: Path) -> Optional[int]:
    """Which slot 'Continue' should resolve to — whichever slot was
    written to most recently."""
    path = _last_slot_path(saves_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        slot = int(data.get("slot", -1))
        if slot >= 0:
            return slot
    except Exception:
        pass
    return None


def _write_last_slot(saves_dir: Path, slot: int):
    path = _last_slot_path(saves_dir)
    try:
        tmp = _tmp_path(path)
        tmp.write_text(json.dumps({"slot": slot}), encoding="utf-8")
        tmp.replace(path)
    except Exception as e:
        print(f"[SaveManager] failed to record last-active slot: {e}")


def _atomic_write(path: Path, text: str):
    """Write text to path atomically via a temp file + rename."""
    tmp = _tmp_path(path)
    try:
        tmp.write_text(text, encoding="utf-8")
        if path.exists():
            shutil.copy2(path, _backup_path(path.parent,
                         int(path.stem.split("_")[-1]) if path.stem.startswith("slot_") else -1))
        tmp.replace(path)           # atomic on POSIX; best-effort on Windows
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass
        raise


# ──────────────────────────────────────────────────────────────────────────────
# Serialisation helpers
# ──────────────────────────────────────────────────────────────────────────────


def _sleeping_bed_world_tile(gp):
    """[wx, wy] stable world tile of the bed the player is asleep in, or
    None when not sleeping. While asleep the player's centre sits exactly
    on the bed's tile (see GamePanel._enter_sleep), so that tile IS the
    bed -- recorded explicitly because world_state's saved position can be
    a tile behind it."""
    p = getattr(gp, "player", None)
    if p is None or not getattr(p, "sleeping", False):
        return None
    ts = gp.tile_size
    wx, wy = gp._local_to_world(p.rect.centerx // ts, p.rect.centery // ts)
    return [int(wx), int(wy)]


def _player_lx(gp) -> int:
    """
    Chunk-local tile X (0-based, 0..IW-1).
    wx is now visual: wx = cx*IW + lx, so lx = wx % IW.
    """
    IW = getattr(gp, "_viewport_iw", 38)
    return gp.world_state.player_wx % IW


def _player_ly(gp) -> int:
    """Chunk-local tile Y (0-based, 0..IH-1)."""
    IH = getattr(gp, "_viewport_ih", 28)
    return gp.world_state.player_wy % IH


from dungeonscraft.gameplay.magic import Magic


def _serialise_game(game_panel) -> dict:
    """Extract all mutable state from game_panel into a plain dict."""
    gp = game_panel

    # chunk_obj_cache: keys are (cx, cy, depth) tuples → str keys
    chunk_obj_cache: dict = {}
    for (cx, cy, d), objs in gp._chunk_obj_cache.items():
        chunk_obj_cache[f"{cx},{cy},{d}"] = {
            f"{lx},{ly}": sym
            for (lx, ly), sym in objs.items()
        }

    # chunk_torch_cache: wall-mounted torches, same shape as
    # chunk_obj_cache but kept fully separate so a torch and the wall
    # it's mounted on are saved/restored independently of each other.
    chunk_torch_cache: dict = {}
    for (cx, cy, d), torches in getattr(gp, "_chunk_torch_cache", {}).items():
        chunk_torch_cache[f"{cx},{cy},{d}"] = {
            f"{lx},{ly}": sym
            for (lx, ly), sym in torches.items()
        }

    # chunk_sapling_cache: elapsed growth-time (float seconds) per planted
    # sapling. The sapling's PRESENCE ("Y" in chunk_obj_cache) already
    # round-trips through chunk_obj_cache above; this only carries the
    # timer value alongside it.
    chunk_sapling_cache: dict = {}
    for (cx, cy, d), saplings in getattr(gp, "_chunk_sapling_cache", {}).items():
        chunk_sapling_cache[f"{cx},{cy},{d}"] = {
            f"{lx},{ly}": elapsed
            for (lx, ly), elapsed in saplings.items()
        }

    # chunk_tile_cache: tile-character edits (broken walls -> dirt, etc.)
    # keys are (cx, cy, depth) tuples → str keys, same shape as chunk_obj_cache
    chunk_tile_cache: dict = {}
    for (cx, cy, d), edits in getattr(gp, "_chunk_tile_cache", {}).items():
        chunk_tile_cache[f"{cx},{cy},{d}"] = {
            f"{lx},{ly}": ch
            for (lx, ly), ch in edits.items()
        }

    # chest_inv_cache: ("chest_inv", tx, ty, depth) → 27-slot list
    chest_inv_cache: dict = {}
    for key, slots in getattr(gp, "_chest_inv_cache", {}).items():
        # key is ("chest_inv", tx, ty, depth)
        str_key = f"{key[1]},{key[2]},{key[3]}"
        chest_inv_cache[str_key] = [
            list(s) if s is not None else None for s in slots
        ]

    # buried_chests: (wx, wy, depth) → chest symbol under a refilled dirt tile.
    # Contents live in chest_inv_cache above; this only remembers that a chest
    # is hidden there so digging the dirt reveals it again.
    buried_chests: dict = {
        f"{wx},{wy},{d}": sym
        for (wx, wy, d), sym in getattr(gp, "_buried_chests", {}).items()
    }

    # bookshelf_inv_cache: ("bookshelf_inv", wx, wy, depth) → 6-slot list.
    # Same stable (wx, wy, depth) keying as chest_inv_cache above, written as
    # "wx,wy,depth"; the tuple tag is re-added on load.
    bookshelf_inv_cache: dict = {}
    for key, slots in getattr(gp, "_bookshelf_inv_cache", {}).items():
        str_key = f"{key[1]},{key[2]},{key[3]}"
        bookshelf_inv_cache[str_key] = [
            list(s) if s is not None else None for s in slots
        ]

    # furnace_state: keyed by (wx, wy, depth) via game_panel._wkey() — a
    # STABLE key already, unlike chunk_obj_cache above which is keyed
    # per-chunk with chunk-local tile offsets. A flat "wx,wy,depth"
    # string key is enough; no chunk-grouping needed for this one.
    # input/fuel/output are each (item_name, count) | None — same
    # tuple-to-list conversion as chest slots above, for JSON.
    # smelt_item is a plain string | None (or absent, on load, from a
    # save predating it — see the load side's own comment).
    furnace_state: dict = {}
    for (wx, wy, d), state in getattr(gp, "_furnace_state", {}).items():
        furnace_state[f"{wx},{wy},{d}"] = {
            "input":      list(state["input"])  if state["input"]  else None,
            "fuel":       list(state["fuel"])   if state["fuel"]   else None,
            "output":     list(state["output"]) if state["output"] else None,
            "smelt_t":    state["smelt_t"],
            "smelt_item": state.get("smelt_item"),
            "fuel_t":     state["fuel_t"],
            # Cauldron extras (absent for plain furnaces)
            "kind":       state.get("kind", "furnace"),
            "bottles":    list(state["bottles"]) if state.get("bottles") else None,
        }

    # lever_state: resting on/off per lever, same (wx, wy, depth) keying
    # as furnace_state. The brief toggle-transition animation itself
    # isn't saved — it's cosmetic (see _lever_frame), a reloaded lever
    # just resumes at its resting frame instead of mid-flip.
    lever_state: dict = {
        f"{wx},{wy},{d}": is_on
        for (wx, wy, d), is_on in getattr(gp, "_lever_is_on", {}).items()
    }

    # sign_text: saved lines per sign, same (wx, wy, depth) keying as
    # furnace_state/lever_state. Only signs that were actually given
    # non-blank text have an entry at all (see game_panel._sign_text's
    # own docstring) — a placed-but-never-edited sign simply isn't
    # present here, same "absence means empty/default" shape as every
    # other per-tile dict in this file. Which VARIANT the sign is
    # (free-standing vs wall-mounted) doesn't need saving here at all —
    # that's already fully recoverable from whether the tile shows up in
    # chunk_obj_cache ("Sg") or chunk_torch_cache ("Sw") once the chunk
    # reloads, so duplicating it here would just be a second source of
    # truth that could drift out of sync with the object itself.
    sign_text: dict = {
        f"{wx},{wy},{d}": list(lines)
        for (wx, wy, d), lines in getattr(gp, "_sign_text", {}).items()
    }

    # unlocked_recipes: which recipe-book entries (by output item name)
    # the player has discovered — a plain list, not (wx, wy, depth)
    # keyed like everything else in this section, since recipe
    # knowledge isn't tied to any location at all, same as it isn't in
    # real Minecraft (recipes stay unlocked across dimension changes,
    # deaths, everything). sorted() purely for a stable, diffable save
    # file — set iteration order isn't guaranteed otherwise, which
    # would make two saves of the identical unlocked set look
    # different on disk for no reason.
    unlocked_recipes: list = sorted(getattr(gp, "_unlocked_recipes", set()))

    # tool_uses_remaining: {hotbar_slot_index: [item_name, remaining]}
    # — a flat dict, slot-index keyed (0-8), NOT (wx, wy, depth) like
    # most of this section, since durability is carried BY THE PLAYER
    # in their hotbar, not tied to any world location at all. THIS WAS
    # PREVIOUSLY MISSING ENTIRELY — durability tracking existed only
    # as in-memory GamePanel state with no save/load path at all, so
    # every worn tool/weapon silently reset to full durability on
    # every single reload, which defeats the entire point of a
    # durability system. JSON object keys must be strings, so the int
    # slot index is stringified the same way every other numeric-
    # tuple key in this file already gets stringified (e.g.
    # "wx,wy,d") — here it's just a single number with no tuple to
    # join, so str(slot_idx) alone is the key. The stored value is a
    # plain [name, remaining] LIST (not the in-memory tuple — JSON has
    # no tuple type, everything round-trips as a list, converted back
    # to a tuple on load — see load_from_save below) since that's
    # exactly what json.dump would produce anyway; storing it that way
    # explicitly rather than relying on an implicit conversion keeps
    # this save-side code honest about what's actually on disk.
    tool_uses_remaining: dict = {
        str(slot_idx): [name, remaining]
        for slot_idx, (name, remaining) in getattr(gp, "_tool_uses_remaining", {}).items()
    }

    # armor_equipped_uses_remaining: {slot_name: [item_name, remaining]}
    # — durability for whatever armor is CURRENTLY EQUIPPED, one entry
    # per worn piece that's taken at least one hit (see game_panel.
    # _consume_armor_durability and _on_armor_equipped/_removed for how
    # this dict is populated and handed off). Keyed directly by slot
    # name ("helmet"/"chestplate"/"leggings"/"boots") rather than a
    # slot index — no stringification needed here, unlike
    # tool_uses_remaining above, since the key is already a string.
    # Without this, taking off a dented helmet, saving, and reloading
    # before ever taking it off again would come back full — the same
    # kind of gap tool_uses_remaining's own comment describes.
    armor_equipped_uses_remaining: dict = {
        slot_name: [name, remaining]
        for slot_name, (name, remaining) in getattr(gp, "_armor_equipped_uses_remaining", {}).items()
    }

    # torch_offhand_seconds_remaining: a single float (or None) — the
    # burn-down countdown of the torch EQUIPPED OFF-HAND RIGHT NOW,
    # same "previously not saved at all" gap as tool_uses_remaining
    # above. None (the common case — nothing equipped off-hand) is
    # saved as JSON null and restored as None on load, same as
    # everywhere else in this file that stores an Optional value.
    torch_offhand_seconds_remaining = getattr(gp, "_torch_offhand_seconds_remaining", None)

    # torch_seconds_remaining: {slot_index: [item_name, seconds_left]}
    # — burn-down for partially-used torches sitting in ordinary
    # inventory slots rather than equipped. Exactly the same shape,
    # stringified-int keys and list-not-tuple value as
    # tool_uses_remaining directly above (see its comment for why),
    # because it is the same kind of thing: per-slot wear on a
    # carried item. Saved separately from the single off-hand value
    # above because they answer different questions — that one is
    # "how much is left on the torch currently burning", this is "how
    # much is left on each torch being carried but not burning" — and
    # a given torch is only ever in one of the two at a time. Without
    # this, unequipping a half-used torch and saving would restore it
    # as good as new.
    torch_seconds_remaining: dict = {
        str(slot_idx): [name, seconds]
        for slot_idx, (name, seconds) in getattr(gp, "_torch_seconds_remaining", {}).items()
    }

    # placed_torch_seconds_remaining: {"tx,ty,depth": seconds_left} —
    # burn-down remembered against a WORLD position, for a torch that
    # was placed (wall-mounted or free-standing) while it still had
    # real tracked wear. A tuple key can't be a JSON object key (JSON
    # only allows strings there), so it's flattened to a comma-joined
    # string here and split back into a tuple of ints on load — same
    # workaround this file already uses for every other tuple-keyed
    # cache (chunk_obj_cache, chunk_torch_cache, and the rest below).
    # Without this, placing a used torch, saving, and reloading before
    # ever breaking it back up would forget its remaining time the
    # instant it's finally mined — the save file is the only place
    # that value could otherwise survive the gap.
    placed_torch_seconds_remaining: dict = {
        f"{tx},{ty},{depth}": seconds
        for (tx, ty, depth), seconds in getattr(gp, "_placed_torch_seconds_remaining", {}).items()
    }

    # object_hp: partial break-damage in progress (a wall/tree/rail hit
    # but not yet broken), same (wx, wy, depth) keying.
    object_hp: dict = {
        f"{wx},{wy},{d}": hp
        for (wx, wy, d), hp in getattr(gp, "_object_hp", {}).items()
    }

    # item_drops: every ground item currently lying around, on EVERY
    # depth — not just the one the player is standing on — so nothing
    # placed on a different floor quietly disappears from the save.
    #
    # Positions are stored in STABLE WORLD-TILE coordinates (tile +
    # exact sub-tile pixel fraction), converted via the same
    # _local_to_world() math game_panel._snapshot_drop_world_positions
    # already uses for the equivalent in-session problem (rebuilding a
    # depth's viewport out from under live drops without losing them).
    # drop.x/y are LOCAL screen-space coordinates — only stable until
    # the next chunk-viewport shift/rebuild (see _wkey's docstring for
    # the general version of this same rule) — so saving them directly
    # would put every drop in the wrong place, or nowhere at all, the
    # instant a freshly loaded save's viewport doesn't happen to be
    # centered exactly where the old one was.
    #
    # In-flight bounce/toss physics (velocity, bounces remaining, bob
    # phase, landing squash) is deliberately NOT preserved — a drop
    # resumes as already-settled on load, same "cosmetic animation
    # state resets, the actual persistent facts don't" precedent as
    # lever_state above (see its comment). A player is never actually
    # watching an item mid-bounce at the exact instant they quit, and
    # even if they were, snapping it to settled is a far smaller
    # discrepancy than the item being missing entirely.
    ts = gp.tile_size
    item_drops: list = []
    for drop in getattr(gp, "item_drops", None).drops if getattr(gp, "item_drops", None) else []:
        gx, gy = int(drop.x // ts), int(drop.y // ts)
        frac_x, frac_y = drop.x - gx * ts, drop.y - gy * ts
        wx, wy = gp._local_to_world(gx, gy)
        item_drops.append({
            "item_name": drop.item_name,
            "count":     drop.count,
            "depth":     drop.depth,
            "wx":        wx,
            "wy":        wy,
            "frac_x":    frac_x,
            "frac_y":    frac_y,
            # What a worn tool/armor piece or a burning torch still has
            # left, so it isn't repaired/relit by lying on the ground
            # across a save (null for an ordinary drop).
            "uses_remaining":          drop.uses_remaining,
            "torch_seconds_remaining": drop.torch_seconds_remaining,
            # Seconds this drop has already spent on its despawn clock
            # (item_drops.DESPAWN_SECONDS) -- Minecraft likewise stores an
            # item's Age, so a reload doesn't hand out a fresh 5 minutes.
            "despawn_age":             round(drop.life, 3),
        })

    # spawned_chunks: set of (cx, cy) tuples. One guard per loadable depth -- this is what
    # stops a chunk's baked monster_placements from spawning a fresh batch every time the
    # game is reopened. Nether (depth 4) must be here too: with it missing, each load put
    # the saved live mobs back AND re-spawned every visible Nether chunk's placements,
    # so reopening repeatedly built up an army at the same spots.
    spawned_chunks_ow = [list(k) for k in gp._spawned_chunks]
    spawned_chunks_d1 = [list(k) for k in getattr(gp, "_spawned_chunks_d1", set())]
    spawned_chunks_d2 = [list(k) for k in getattr(gp, "_spawned_chunks_d2", set())]
    spawned_chunks_d3 = [list(k) for k in getattr(gp, "_spawned_chunks_d3", set())]
    spawned_chunks_d4 = [list(k) for k in getattr(gp, "_spawned_chunks_d4", set())]

    # nav_stack: list of (depth, cx, cy, wx, wy) tuples
    nav_stack = [list(entry) for entry in gp._nav_stack]

    # Live monsters/sheep on the CURRENT depth, by stable world position, so
    # quitting and reopening doesn't wipe everything around the player.
    # Only the plain wild types are stored (exact class match): villagers
    # are rebuilt by the village manager from its own saved records.
    mobs = []
    try:
        from dungeonscraft.entities.monster_registry import MONSTER_CLASSES
        type_names = {cls: name for name, cls in MONSTER_CLASSES.items()}
        # Live mobs PLUS the ones frozen in unloaded chunks of this depth (Minecraft keeps
        # entities with their chunk; they must survive quitting too).
        for kind, mob, wx, wy, fx, fy in (list(gp._snapshot_mob_world_positions())
                                          + [e for e in gp._frozen_mob_entries(gp.current_depth)
                                             if not (e[1].is_dead() or e[1].is_dying())]):
            if kind == "sheep":
                # passive animals share one list; their SPECIES ("sheep" / "cow") tells them apart
                name = getattr(mob, "SPECIES", None)
            else:
                name = type_names.get(type(mob))
            if name is None:
                continue
            mobs.append({
                "kind": kind, "type": name,
                "wx": int(wx), "wy": int(wy),
                "frac_x": float(fx), "frac_y": float(fy),
                "hp": int(mob.hp),
                "leashed": bool(getattr(mob, "leashed", False)),     # animal on the player's lead
                "baby_t": float(getattr(mob, "baby_t", 0.0)),        # >0: still a baby (seconds to grow up)
                "breed_cd": float(getattr(mob, "breed_cd", 0.0)),    # breeding cooldown left
            })
    except Exception as exc:          # never let this block a save
        print(f"[SaveManager] WARNING: could not serialise mobs: {exc}")
    mobs_depth = gp.current_depth

    return {
        "version":     SAVE_VERSION,
        "name":        getattr(gp, "_world_name", ""),
        "seed":        gp.seed_manager.seed,
        # cx/cy are the center chunk.
        # lx/ly = player rect tile within that chunk — pure integers, no float drift.
        # wx/wy are recomputed from cx+lx so they're always consistent (menu display).
        "cx":          gp._cx,
        "cy":          gp._cy,
        "lx":          _player_lx(gp),
        "ly":          _player_ly(gp),
        "wx":          gp.world_state.player_wx,   # visual coords (continuous)
        "wy":          gp.world_state.player_wy,
        "depth":       gp.current_depth,
        "netherfall":  gp.netherfall_save(),     # Vearn defeated?, visited?  (skull gates live in chunk_tile_cache)
        "hp":          gp.player.hp if gp.player else 10,
        "max_hp":      gp.player.max_hp if gp.player else 10,
        "hunger":      gp.player.hunger if gp.player else 20,
        "magic":       gp.magic.to_save(),
        "max_hunger":  gp.player.max_hunger if gp.player else 20,
        "sleeping":    bool(gp.player and getattr(gp.player, "sleeping", False)),
        "sleeping_bed": _sleeping_bed_world_tile(gp),
        # Bed spawn point (see _interact_bed in game_panel.py) — stable
        # WORLD tile coords, or null if no bed has been set yet.
        "player_spawn_point": (list(gp.player_spawn_point)
                                if getattr(gp, "player_spawn_point", None) else None),
        "inventory":   dict(gp.inventory),
        "equipped":    dict(getattr(gp, "equipped", {})),
        # Slot list: each entry is [name, count] or null
        "slots":       [
            list(s) if s is not None else None
            for s in getattr(gp, "_slots", [])
        ],
        "chunk_obj_cache":    chunk_obj_cache,
        "chunk_torch_cache":  chunk_torch_cache,
        "chunk_sapling_cache": chunk_sapling_cache,
        "chunk_tile_cache":   chunk_tile_cache,
        "nf_floors_v2":       True,     # Netherfall's ground blocks are their own tile characters (netherfall/floors.py)
        "chest_inv_cache":    chest_inv_cache,
        "buried_chests":      buried_chests,
        "bookshelf_inv_cache": bookshelf_inv_cache,
        "furnace_state":      furnace_state,
        "effects":            {k: round(v, 2) for k, v in getattr(gp, "_effects", {}).items()},
        "lever_state":        lever_state,
        "sign_text":          sign_text,
        "written_books":      books.serialize(),   # text of every written book (items are written_book_<id>)
        "explorer_maps":      maps.serialize(),    # every explorer map's target + the still-buried chests
        # Elf villages: per-villager trade stock/xp/hp/position, village reputation.
        # (The villages themselves are rebuilt from the seed like any other chunk.)
        "villages":           gp.villages.serialize() if hasattr(gp, "villages") else {},
        "unlocked_recipes":   unlocked_recipes,
        "tool_uses_remaining": tool_uses_remaining,
        "armor_equipped_uses_remaining": armor_equipped_uses_remaining,
        "torch_offhand_seconds_remaining": torch_offhand_seconds_remaining,
        "torch_seconds_remaining": torch_seconds_remaining,
        "placed_torch_seconds_remaining": placed_torch_seconds_remaining,
        "object_hp":          object_hp,
        "item_drops":         item_drops,
        "spawned_chunks_ow":  spawned_chunks_ow,
        "spawned_chunks_d1":  spawned_chunks_d1,
        "spawned_chunks_d2":  spawned_chunks_d2,
        "spawned_chunks_d3":  spawned_chunks_d3,
        "spawned_chunks_d4":  spawned_chunks_d4,
        "nav_stack":          nav_stack,
        "mobs":               mobs,
        # Placed minecarts of every depth, as stable WORLD tiles + exact motion (+ "rider").
        "minecarts":          gp._cart_save_entries() if hasattr(gp, "_cart_save_entries") else [],
        "mobs_depth":         mobs_depth,
        "playtime":    getattr(gp, "_real_playtime", getattr(gp, "_playtime", 0.0)),
        "world_time":  getattr(gp, "_playtime", 0.0),   # day/night clock (sleep skips it ahead)
        "saved_at":    time.strftime("%Y-%m-%d %H:%M"),
    }


_VIEW_IW, _VIEW_IH, _VIEW_R = 38, 28, 1      # chunk interior size / load radius (same constants as _apply_save_data)
_CHEST_SYMBOLS = ("c", "C", "cm", "cs", "ct")


def _legacy_local_to_world(gx: int, gy: int, cx: int, cy: int) -> tuple:
    """GamePanel._local_to_world for a viewport centred on chunk (cx, cy)."""
    wx = (cx + (gx - 1) // _VIEW_IW - _VIEW_R) * _VIEW_IW + (gx - 1) % _VIEW_IW
    wy = (cy + (gy - 1) // _VIEW_IH - _VIEW_R) * _VIEW_IH + (gy - 1) % _VIEW_IH
    return wx, wy


def _migrate_local_keys(data: dict) -> None:
    """Saves older than v6 keyed chest contents and placed-torch timers by LOCAL viewport tile.

    That key moves every time the player crosses a chunk border, so those entries had already
    drifted away from their blocks.  Best-effort rescue: re-key the entries of the CURRENT depth
    with the viewport the save was written in, and drop any chest entry that lands on a tile the
    save knows is not a chest (it would otherwise hand someone else's contents to a random block).
    Entries of other depths cannot be placed (their viewport is unknown) and are dropped: the
    chest simply rolls its loot again, which is the lesser evil.
    """
    if int(data.get("version", 1) or 1) >= 6:
        return
    cx, cy, depth = int(data.get("cx", 0)), int(data.get("cy", 0)), int(data.get("depth", 0))
    objs = data.get("chunk_obj_cache", {}) or {}

    chests: dict = {}
    for key, slots in (data.get("chest_inv_cache", {}) or {}).items():
        try:
            tx, ty, d = (int(v) for v in key.split(","))
        except Exception:
            continue
        if d != depth:
            continue
        wx, wy = _legacy_local_to_world(tx, ty, cx, cy)
        chunk = objs.get(f"{wx // _VIEW_IW},{wy // _VIEW_IH},{d}")
        if chunk is not None and chunk.get(f"{wx % _VIEW_IW + 1},{wy % _VIEW_IH + 1}") not in _CHEST_SYMBOLS:
            continue
        chests[f"{wx},{wy},{d}"] = slots
    data["chest_inv_cache"] = chests

    torches: dict = {}
    for key, secs in (data.get("placed_torch_seconds_remaining", {}) or {}).items():
        try:
            tx, ty, d = (int(v) for v in key.split(","))
        except Exception:
            continue
        if d != depth:
            continue
        wx, wy = _legacy_local_to_world(tx, ty, cx, cy)
        torches[f"{wx},{wy},{d}"] = secs
    data["placed_torch_seconds_remaining"] = torches


def _migrate_wheat_stages(data: dict) -> None:
    """Saves older than v7 had 3 wheat stages where "Wh3" was the fully grown one.  Wheat now has
    4 stages and "Wh4" is fully grown, so a ripe "Wh3" from an old save is renamed to "Wh4"
    (otherwise every old field would drop back to the medium stage and have to regrow)."""
    if int(data.get("version", 1) or 1) >= 7:
        return
    for objs in (data.get("chunk_obj_cache", {}) or {}).values():
        for pos, sym in objs.items():
            if sym == "Wh3":
                objs[pos] = "Wh4"


def _migrate_table_to_lectern(data: dict) -> None:
    """Saves older than v9 called the furniture item "table"; it is now "lectern".

    Rename it everywhere a save can hold an ITEM NAME — inventory slots, the legacy
    inventory dict, equipped slots, chest / bookshelf contents, furnace + cauldron
    slots, ground drops, per-slot tool/torch wear, and unlocked recipe-book entries.
    The placed object's own symbol is handled separately by _migrate_lectern_symbol.
    """
    if int(data.get("version", 1) or 1) >= 9:
        return
    rename = {"table": "lectern"}

    def item_name(name):
        return rename.get(name, name) if isinstance(name, str) else name

    def fix_stack(stack):
        """Change the name of an in-place [name, count, ...] stack (JSON list)."""
        if isinstance(stack, list) and stack:
            stack[0] = item_name(stack[0])

    def fix_slot_list(slots):
        if isinstance(slots, list):
            for stack in slots:
                fix_stack(stack)

    # Hotbar + inventory slots, and container contents (chests / bookshelves).
    fix_slot_list(data.get("slots"))
    for key in ("chest_inv_cache", "bookshelf_inv_cache"):
        for slots in (data.get(key) or {}).values():
            fix_slot_list(slots)

    # Legacy inventory dict — merge counts in case both names are present.
    inv = data.get("inventory")
    if isinstance(inv, dict):
        merged: dict = {}
        for name, count in inv.items():
            new_name = item_name(name)
            merged[new_name] = merged.get(new_name, 0) + count
        data["inventory"] = merged

    equipped = data.get("equipped")
    if isinstance(equipped, dict):
        data["equipped"] = {slot: item_name(name) for slot, name in equipped.items()}

    # Furnace / cauldron slots (input, fuel, output, water bottles) + the
    # in-progress smelt's item name.
    for state in (data.get("furnace_state") or {}).values():
        if not isinstance(state, dict):
            continue
        for key in ("input", "fuel", "output", "bottles"):
            fix_stack(state.get(key))
        if isinstance(state.get("smelt_item"), str):
            state["smelt_item"] = item_name(state["smelt_item"])

    for entry in (data.get("item_drops") or []):
        if isinstance(entry, dict) and isinstance(entry.get("item_name"), str):
            entry["item_name"] = item_name(entry["item_name"])

    # Per-slot wear bookkeeping: {slot: [item_name, remaining]}.
    for key in ("tool_uses_remaining", "armor_equipped_uses_remaining",
                "torch_seconds_remaining"):
        mapping = data.get(key)
        if isinstance(mapping, dict):
            for stack in mapping.values():
                fix_stack(stack)

    # Recipe-book progress is stored by OUTPUT item name.
    recipes = data.get("unlocked_recipes")
    if isinstance(recipes, list):
        data["unlocked_recipes"] = [item_name(n) for n in recipes]


def _migrate_lectern_symbol(data: dict) -> None:
    """Saves older than v10 placed the lectern as object symbol "t"; it is now "Le".

    Only chunk_obj_cache stores object SYMBOLS; everything else about a placed object
    (partial-break HP, lever/sign state, container contents) is keyed by position, so
    nothing else needs rewriting. Old worlds keep their lecterns in place.
    """
    if int(data.get("version", 1) or 1) >= 10:
        return
    for objs in (data.get("chunk_obj_cache", {}) or {}).values():
        if not isinstance(objs, dict):
            continue
        for pos, sym in objs.items():
            if sym == "t":
                objs[pos] = "Le"


def _deserialise_into(data: dict, game_panel):
    """Apply a save-dict back onto a (just-restarted) game_panel."""
    gp = game_panel
    gp.magic = Magic(data.get("magic"))
    _migrate_local_keys(data)
    _migrate_wheat_stages(data)
    _migrate_table_to_lectern(data)
    _migrate_lectern_symbol(data)

    # chunk_obj_cache
    raw = data.get("chunk_obj_cache", {})
    chunk_obj_cache: dict = {}
    for key_str, objs in raw.items():
        parts = key_str.split(",")
        k = (int(parts[0]), int(parts[1]), int(parts[2]))
        chunk_obj_cache[k] = {
            (int(p.split(",")[0]), int(p.split(",")[1])): sym
            for p, sym in objs.items()
        }
    gp._chunk_obj_cache = chunk_obj_cache

    # chunk_torch_cache (wall-mounted torches — independent of the wall
    # they're mounted on, same shape/restore logic as chunk_obj_cache)
    raw_torches = data.get("chunk_torch_cache", {})
    chunk_torch_cache: dict = {}
    for key_str, torches in raw_torches.items():
        parts = key_str.split(",")
        k = (int(parts[0]), int(parts[1]), int(parts[2]))
        chunk_torch_cache[k] = {
            (int(p.split(",")[0]), int(p.split(",")[1])): sym
            for p, sym in torches.items()
        }
    gp._chunk_torch_cache = chunk_torch_cache

    # chunk_sapling_cache (elapsed growth-time per planted sapling — the
    # sapling's presence itself already round-trips via chunk_obj_cache,
    # this only restores the timer float alongside it)
    raw_saplings = data.get("chunk_sapling_cache", {})
    chunk_sapling_cache: dict = {}
    for key_str, saplings in raw_saplings.items():
        parts = key_str.split(",")
        k = (int(parts[0]), int(parts[1]), int(parts[2]))
        chunk_sapling_cache[k] = {
            (int(p.split(",")[0]), int(p.split(",")[1])): float(elapsed)
            for p, elapsed in saplings.items()
        }
    gp._chunk_sapling_cache = chunk_sapling_cache

    # chunk_tile_cache (tile-character edits — broken walls -> dirt, etc.)
    raw_tiles = data.get("chunk_tile_cache", {})
    chunk_tile_cache: dict = {}
    for key_str, edits in raw_tiles.items():
        parts = key_str.split(",")
        k = (int(parts[0]), int(parts[1]), int(parts[2]))
        chunk_tile_cache[k] = {
            (int(p.split(",")[0]), int(p.split(",")[1])): ch
            for p, ch in edits.items()
        }
        if k[2] == 4 and not data.get("nf_floors_v2"):
            # A save from before Netherfall had its own ground: every floor edit made there was a Netherfall
            # block drawn as a recoloured overworld one (dirt = netherrack, grass = nylium...).  Convert them.
            from dungeonscraft.netherfall import floors as _nf_floors
            chunk_tile_cache[k] = {pos: _nf_floors.to_nether(ch) if isinstance(ch, str) else ch
                                   for pos, ch in chunk_tile_cache[k].items()}
    gp._chunk_tile_cache = chunk_tile_cache

    # chest_inv_cache (player-edited chest contents)
    raw_chest = data.get("chest_inv_cache", {})
    chest_inv_cache: dict = {}
    for str_key, slots in raw_chest.items():
        parts = str_key.split(",")
        tx, ty, depth = int(parts[0]), int(parts[1]), int(parts[2])
        k = ("chest_inv", tx, ty, depth)
        chest_inv_cache[k] = [
            tuple(s) if s is not None else None for s in slots
        ]
    gp._chest_inv_cache = chest_inv_cache

    # buried_chests (absent in older saves -> no buried chests)
    buried_chests: dict = {}
    for key_str, sym in (data.get("buried_chests") or {}).items():
        try:
            parts = key_str.split(",")
            if len(parts) == 3:
                buried_chests[(int(parts[0]), int(parts[1]), int(parts[2]))] = str(sym)
        except (TypeError, ValueError):
            continue
    gp._buried_chests = buried_chests

    # bookshelf_inv_cache (player-edited shelf contents: 6 book slots)
    raw_shelf = data.get("bookshelf_inv_cache", {}) or {}
    bookshelf_inv_cache: dict = {}
    for str_key, slots in raw_shelf.items():
        parts = str_key.split(",")
        k = ("bookshelf_inv", int(parts[0]), int(parts[1]), int(parts[2]))
        bookshelf_inv_cache[k] = [
            tuple(s) if s is not None else None for s in slots
        ]
    gp._bookshelf_inv_cache = bookshelf_inv_cache

    # furnace_state (what's smelting, what fuel is loaded, how far
    # along) — keyed by (wx, wy, depth), same shape _wkey() produces at
    # runtime, so nothing needs re-deriving on load.
    raw_furnace = data.get("furnace_state", {})
    furnace_state: dict = {}
    for key_str, state in raw_furnace.items():
        parts = key_str.split(",")
        k = (int(parts[0]), int(parts[1]), int(parts[2]))
        input_val = tuple(state["input"]) if state.get("input") else None
        furnace_state[k] = {
            "input":   input_val,
            "fuel":    tuple(state["fuel"])   if state.get("fuel")   else None,
            "output":  tuple(state["output"]) if state.get("output") else None,
            "smelt_t": float(state.get("smelt_t", 0.0)),
            # A save from before smelt_item existed has no way to say
            # which item its smelt_t belonged to — defaulting to
            # whatever's CURRENTLY in the input slot (rather than to
            # None) means that in-progress smelt isn't lost the instant
            # _tick_furnaces' own reset check runs for the first time
            # after loading; None would read as "belongs to nothing"
            # and zero it out immediately. A save already written by
            # this version of the game always has a real value here
            # (possibly None, meaning genuinely nothing in progress),
            # so this fallback only ever matters for that one-time
            # migration.
            "smelt_item": state.get("smelt_item", input_val[0] if input_val else None),
            "fuel_t":  float(state.get("fuel_t", 0.0)),
        }
        if state.get("kind") == "cauldron":
            furnace_state[k]["kind"] = "cauldron"
            furnace_state[k]["bottles"] = tuple(state["bottles"]) if state.get("bottles") else None
    gp._furnace_state = furnace_state
    # Active potion effects (older saves have none)
    gp._effects = {str(k): float(v) for k, v in data.get("effects", {}).items() if float(v) > 0}

    # lever_state (resting on/off per lever)
    raw_lever = data.get("lever_state", {})
    lever_is_on: dict = {}
    for key_str, is_on in raw_lever.items():
        parts = key_str.split(",")
        lever_is_on[(int(parts[0]), int(parts[1]), int(parts[2]))] = bool(is_on)
    gp._lever_is_on = lever_is_on
    gp._lever_toggle_time = {}   # no in-progress transition to restore — see comment above

    # sign_text (saved lines per sign) — same (wx, wy, depth) keying.
    # tuple(...) is intentionally NOT used for the value the way
    # furnace_state's "input"/"fuel"/"output" tuples are above — those
    # need to be hashable/tuple-shaped to match runtime's own
    # (item_name, count) tuple convention elsewhere in this file, but a
    # sign's lines are just a plain list of strings both at runtime
    # (_sign_edit_lines/_sign_text's own type hints) and here, so this
    # stays a list on both sides rather than converting through a tuple
    # and back for no reason. list(...) still copies rather than
    # aliasing the JSON-parsed list directly, matching every other
    # loaded collection in this function.
    raw_sign = data.get("sign_text", {})
    sign_text: dict = {}
    for key_str, lines in raw_sign.items():
        parts = key_str.split(",")
        k = (int(parts[0]), int(parts[1]), int(parts[2]))
        sign_text[k] = list(lines)
    gp._sign_text = sign_text

    # Written books (absent in older saves -> no books). Always replaces the registry so a
    # previously played world's books can never leak into this one.
    books.load(data.get("written_books"))
    maps.load(data.get("explorer_maps"))        # absent in older saves -> no maps

    # Elf villages — registry of villager state + reputation (absent in older saves).
    if hasattr(gp, "villages"):
        gp.villages.deserialize(data.get("villages"))

    # unlocked_recipes (recipe-book progress) — a plain list on disk
    # (see the save-side comment on why this isn't (wx,wy,depth) keyed
    # at all), reconstructed back into a set here since that's what
    # _check_recipe_unlocks/_recipe_book_visible_recipes actually query
    # against at runtime (set membership, not list order — the sorted()
    # on the save side was only for a stable diff-friendly file, it
    # carries no meaning that needs preserving on load). A save with no
    # unlocked_recipes key at all (an older save from before this
    # feature existed) correctly yields an empty set here, matching
    # _unlocked_recipes' own fresh-game default in GamePanel.__init__ —
    # loading an old save just means nothing is unlocked yet, exactly
    # as if this were a brand new game, which is the only sensible
    # fallback since there's no way to retroactively know what an old
    # save's player would have already discovered.
    gp._unlocked_recipes = set(data.get("unlocked_recipes", []))

    # tool_uses_remaining / torch_offhand_seconds_remaining — see the
    # save-side comment for the full "this was previously missing
    # entirely" story. Slot-index keys were stringified for JSON on
    # save (JSON object keys are always strings), so int(...) converts
    # them back; each stored value is a plain [name, remaining] LIST
    # (JSON has no tuple type), converted back into the tuple
    # _consume_tool_durability/_hotbar_durability_lookup/etc. actually
    # expect at runtime. A save with no tool_uses_remaining key at all
    # (an older save from before this feature existed) correctly
    # yields an empty dict — every tool simply starts at full
    # durability, same as GamePanel.__init__'s own fresh-game default,
    # exactly the same "old save = nothing tracked yet" fallback
    # unlocked_recipes above already uses.
    raw_tool_uses = data.get("tool_uses_remaining", {})
    gp._tool_uses_remaining = {
        int(slot_idx_str): (name, remaining)
        for slot_idx_str, (name, remaining) in raw_tool_uses.items()
    }

    # armor_equipped_uses_remaining — already string-keyed by slot name,
    # no int conversion needed (contrast tool_uses_remaining just
    # above). Same "missing entirely = old save, nothing tracked yet"
    # fallback.
    raw_armor_uses = data.get("armor_equipped_uses_remaining", {})
    gp._armor_equipped_uses_remaining = {
        slot_name: (name, remaining)
        for slot_name, (name, remaining) in raw_armor_uses.items()
    }

    gp._torch_offhand_seconds_remaining = data.get("torch_offhand_seconds_remaining", None)

    # torch_seconds_remaining — per-slot burn-down for carried (not
    # equipped) torches; same stringified-int keys and list-to-tuple
    # conversion as tool_uses_remaining directly above. A save
    # predating this key yields an empty dict, meaning every carried
    # torch reads as fresh — the same "old save = nothing tracked yet"
    # fallback every other field here uses, and the forgiving
    # direction rather than marking untouched torches as worn.
    #
    # float() rather than int() on the value (unlike tool uses, which
    # are whole-number counts) because this is a real-seconds
    # countdown that is virtually always fractional.
    raw_torch_secs = data.get("torch_seconds_remaining", {})
    gp._torch_seconds_remaining = {
        int(slot_idx_str): (name, float(seconds))
        for slot_idx_str, (name, seconds) in raw_torch_secs.items()
    }

    # placed_torch_seconds_remaining — burn-down remembered against a
    # WORLD position rather than an inventory slot; see the save-side
    # comment above for what this is and why. Same "tx,ty,depth" comma
    # key as object_hp just below uses for its own 3-part position key,
    # parsed the same way. A save predating this key (or one from a
    # torch that was placed and broken entirely within a single session
    # that never got saved in between) yields an empty dict — every
    # placed torch simply has no remembered wear, the same forgiving
    # "old save = nothing tracked yet" fallback as everywhere else here.
    raw_placed_torch_secs = data.get("placed_torch_seconds_remaining", {})
    placed_torch_seconds_remaining: dict = {}
    for key_str, seconds in raw_placed_torch_secs.items():
        parts = key_str.split(",")
        placed_torch_seconds_remaining[(int(parts[0]), int(parts[1]), int(parts[2]))] = float(seconds)
    gp._placed_torch_seconds_remaining = placed_torch_seconds_remaining

    # object_hp (partial break-damage on walls/trees/rails not yet broken)
    raw_hp = data.get("object_hp", {})
    object_hp: dict = {}
    for key_str, hp in raw_hp.items():
        parts = key_str.split(",")
        object_hp[(int(parts[0]), int(parts[1]), int(parts[2]))] = float(hp)
    gp._object_hp = object_hp

    # item_drops — ground items, grouped by depth into _pending_drop_spawns
    # rather than spawned as live ItemDrop objects here directly. This
    # runs (via _deserialise_into) BEFORE any viewport is loaded, so
    # there is no correct self._cx/self._cy yet to convert world coords
    # into local ones — see _materialize_pending_drops' docstring for
    # the full reasoning. game_panel._apply_save_data calls that
    # function once right after loading the save's own depth; any
    # OTHER depths' drops just sit here harmlessly until the player
    # actually travels there and that depth's own viewport loader
    # calls it too.
    pending: dict[int, list[dict]] = {}
    for entry in data.get("item_drops", []):
        d = int(entry.get("depth", 0))
        pending.setdefault(d, []).append({
            "item_name": entry["item_name"],
            "count":     int(entry["count"]),
            "wx":        int(entry["wx"]),
            "wy":        int(entry["wy"]),
            "frac_x":    float(entry.get("frac_x", 0.0)),
            "frac_y":    float(entry.get("frac_y", 0.0)),
            "uses_remaining":          entry.get("uses_remaining"),
            "torch_seconds_remaining": entry.get("torch_seconds_remaining"),
            # Older saves have no clock: those drops start a fresh one.
            "despawn_age":             float(entry.get("despawn_age", 0.0) or 0.0),
        })
    gp._pending_drop_spawns = pending
    # Any drops still in item_drops.drops from BEFORE this load (e.g. a
    # "load slot" chosen from an already-running session's pause menu,
    # rather than a fresh process start) belong to the world state being
    # replaced — same reasoning new_seed_restart already applies to
    # monsters/objects. Without this, drops from the world you're
    # leaving would still be sitting in the list, appear on whichever
    # depth+coordinates their old local (x, y) happens to overlap with
    # the new world, and never match anything in this save file.
    gp.item_drops.drops = []

    # spawned_chunks (so monsters don't respawn in visited areas) — one set per depth,
    # including the Nether. A missing key (older saves) just leaves that depth's set
    # empty, which is the old behaviour for that one load; the next save records it.
    gp._spawned_chunks = {
        tuple(entry) for entry in data.get("spawned_chunks_ow", [])
    }
    gp._spawned_chunks_d1 = {
        tuple(entry) for entry in data.get("spawned_chunks_d1", [])
    }
    gp._spawned_chunks_d2 = {
        tuple(entry) for entry in data.get("spawned_chunks_d2", [])
    }
    gp._spawned_chunks_d3 = {
        tuple(entry) for entry in data.get("spawned_chunks_d3", [])
    }
    gp._spawned_chunks_d4 = {
        tuple(entry) for entry in data.get("spawned_chunks_d4", [])
    }
    # Monsters set aside by a death respawn belong to the world being left
    # (live monsters are never saved), so they must not carry into this one.
    gp._stashed_mobs = {}
    # Placed minecarts: parked by depth; the viewport loader of that depth puts them back
    # (GamePanel._restore_stashed_carts), the same route the monsters take.
    gp._cart_store = {}
    gp.minecarts = []
    for _e in data.get("minecarts", []) or []:
        try:
            gp._cart_store.setdefault(int(_e["depth"]), []).append(
                {**_e, "wx": int(_e["wx"]), "wy": int(_e["wy"])})
        except (KeyError, TypeError, ValueError):
            print(f"[SaveManager] skipped a damaged minecart entry: {_e!r}")
    gp._chunk_mobs = {}          # frozen mobs of the world being replaced

    # Re-create the monsters/sheep that were alive when the game was saved.
    # They go through the same stash the death-respawn uses, which the
    # viewport loader empties (positioned relative to the new viewport) as
    # soon as the saved depth's viewport is built. Older saves have no
    # "mobs" key and simply load with none, as before.
    try:
        from dungeonscraft.entities.monster_registry import MONSTER_CLASSES
        from dungeonscraft.entities.animal_registry import ANIMAL_CLASSES
        mobs_depth = int(data.get("mobs_depth", data.get("depth", 0)))
        monsters_dir = gp.project_dir / "assets" / "monster"
        animal_dir = gp.project_dir / "assets" / "animal"
        snapshot = []
        for e in data.get("mobs", []):
            if e.get("kind") == "sheep":
                animal_cls = ANIMAL_CLASSES.get(e.get("type"), ANIMAL_CLASSES["sheep"])   # unknown -> sheep, as before
                mob = animal_cls((0, 0), gp.tile_size, animal_dir, scale=gp.display_scale)
            else:
                cls = MONSTER_CLASSES.get(e.get("type"))
                if cls is None:
                    continue
                mob = cls((0, 0), gp.tile_size, monsters_dir, scale=gp.display_scale)
            mob.hp = max(1, min(mob.max_hp, int(e.get("hp", mob.max_hp))))
            if e.get("kind") == "sheep":
                mob.leashed = bool(e.get("leashed", False))   # (it snaps, and returns the lead, if you are far away)
                if float(e.get("baby_t", 0.0)) > 0:
                    mob.make_baby(float(e["baby_t"]))         # a baby stays a baby across save / load
                mob.breed_cd = float(e.get("breed_cd", 0.0))
            snapshot.append((e["kind"], mob, int(e["wx"]), int(e["wy"]),
                             float(e.get("frac_x", 0.0)), float(e.get("frac_y", 0.0))))
        if snapshot:
            gp._stashed_mobs[mobs_depth] = snapshot
    except Exception as exc:
        print(f"[SaveManager] WARNING: could not restore mobs: {exc}")

    # nav_stack
    gp._nav_stack = [tuple(entry) for entry in data.get("nav_stack", [])]

    # inventory — restore the full slot list first, then sync legacy dict
    from dungeonscraft.ui.ui import HOTBAR_SLOTS, INV_ROWS, INV_COLS
    total_slots = HOTBAR_SLOTS + INV_ROWS * INV_COLS
    saved_slots = data.get("slots", [])
    if saved_slots:
        # Restore slot list (entries are [name, count] or null)
        restored = [None] * total_slots
        for i, entry in enumerate(saved_slots[:total_slots]):
            if entry is not None:
                restored[i] = tuple(entry)  # [name, count] → (name, count)
        gp._slots = restored
        # Rebuild legacy dict from slots
        inv: dict = {}
        for s in gp._slots:
            if s is not None:
                inv[s[0]] = inv.get(s[0], 0) + s[1]
        gp.inventory = inv
    else:
        # Legacy save without slots — rebuild slots from inventory dict
        gp.inventory = dict(data.get("inventory", {}))
        gp._slots = [None] * total_slots
        i = 0
        for name, count in gp.inventory.items():
            if i >= total_slots:
                break
            gp._slots[i] = (name, count)
            i += 1

    # playtime
    # "world_time" is the day/night clock. Saves from before the split
    # have only "playtime", which was both at once, so fall back to it
    # for the clock (their old playtime stays inflated by past sleeps --
    # there is no way to recover the true figure).
    gp._real_playtime = data.get("playtime", 0.0)
    gp._playtime = data.get("world_time", gp._real_playtime)

    # equipped armor + off-hand — iterate the CURRENT slot set on gp.equipped
    # itself (already correctly initialized with every known slot name,
    # including "offhand", by GamePanel.__init__) rather than a hardcoded
    # tuple of slot names. A hardcoded list here would silently drop any
    # slot added after the list was last updated — which is exactly what
    # happened before this fix: the off-hand slot was correctly written
    # on save (see _serialise_game, which already saves the whole dict
    # generically) but silently never restored on load, since this loop
    # only ever knew about the original 4 armor slots.
    saved_equipped = data.get("equipped", {})
    for slot in gp.equipped:
        gp.equipped[slot] = saved_equipped.get(slot)

    # Off-hand torch countdown sanity, deliberately AFTER the equipped
    # dict above is restored (it's the thing being checked against, so
    # this cannot move earlier). _torch_offhand_seconds_remaining means
    # "time left on the torch burning in the off-hand slot RIGHT NOW",
    # so it is only meaningful while a torch is actually equipped
    # there — with nothing equipped it must be None.
    #
    # Saves written by the version of this game that had the off-hand
    # torch bug violate that: back then the countdown was only ever
    # cleared by a torch fully burning out, never by unequipping one,
    # so a save taken after taking a part-used torch OFF stored a
    # leftover number with an empty off-hand slot. That leftover was
    # the bug itself in stored form — the next torch equipped, however
    # fresh, silently resumed it instead of starting at full.
    #
    # Live play can no longer produce that state (see game_panel.
    # _on_offhand_torch_removed, which always clears the countdown on
    # unequip), and even a stale value now gets overwritten the moment
    # a torch is equipped (_on_offhand_torch_equipped), so this is
    # belt-and-braces rather than load-bearing. It's here so an
    # already-affected save is repaired on load instead of carrying
    # incoherent state around in memory until something happens to
    # overwrite it.
    if gp.equipped.get("offhand") != "torch":
        gp._torch_offhand_seconds_remaining = None
    # Equipped-wear map may also hold a spell tome under "offhand"; clear
    # it if the loaded off-hand item is not a tome (nothing/torch).
    _off = gp.equipped.get("offhand")
    if not (isinstance(_off, str) and _off.endswith("_tome")):
        gp._armor_equipped_uses_remaining.pop("offhand", None)


# ──────────────────────────────────────────────────────────────────────────────
# SaveSlotInfo  (lightweight — for menu display without loading full state)
# ──────────────────────────────────────────────────────────────────────────────

class SaveSlotInfo:
    def __init__(self, slot: int, exists: bool,
                 seed: int = 0, label: str = "",
                 name: str = "",
                 wx: int = 0, wy: int = 0, depth: int = 0,
                 playtime: float = 0.0,
                 saved_at: str = "",
                 hp: int = 0, max_hp: int = 0,
                 corrupt: bool = False, has_backup: bool = False,
                 version: int = 0, size_bytes: int = 0,
                 world_time: float = 0.0, thumb_path: Optional[Path] = None):
        self.slot      = slot
        self.exists    = exists          # a save file is there (readable OR corrupt)
        self.corrupt   = corrupt         # ...but it cannot be read
        self.has_backup = has_backup     # a slot_N.bak that parses
        self.seed      = seed
        self.name      = name
        self.label     = label
        self.wx        = wx
        self.wy        = wy
        self.depth     = depth
        self.playtime  = playtime
        self.saved_at  = saved_at
        self.hp        = hp
        self.max_hp    = max_hp
        self.version   = version
        self.size_bytes = size_bytes
        self.world_time = world_time
        self.thumb_path = thumb_path     # slot_N.png when there is one

    @property
    def playable(self) -> bool:
        return self.exists and not self.corrupt

    @property
    def display_name(self) -> str:
        return self.name or f"World {self.slot + 1}"

    def playtime_str(self) -> str:
        h = int(self.playtime // 3600)
        m = int((self.playtime % 3600) // 60)
        s = int(self.playtime % 60)
        return f"{h:02d}:{m:02d}:{s:02d}"

    def depth_name(self) -> str:
        return DEPTH_NAMES.get(self.depth, "???")

    def day_number(self) -> int:
        try:
            from dungeonscraft.rendering.lighting import DayNightClock
            return int(DayNightClock.day_number(self.world_time)) + 1
        except Exception:
            return 1

    def size_str(self) -> str:
        n = self.size_bytes
        return f"{n / 1024:.0f} KB" if n < 1024 * 1024 else f"{n / (1024 * 1024):.1f} MB"


def _slot_info_from_dict(slot: int, data: dict) -> SaveSlotInfo:
    depth = data.get("depth", 0)
    depth_name = DEPTH_NAMES.get(depth, "???")
    label = f"{depth_name}  X:{data.get('wx', 0)}  Y:{data.get('wy', 0)}"
    return SaveSlotInfo(
        slot=slot, exists=True,
        seed=data.get("seed", 0),
        name=data.get("name", ""),
        label=label,
        wx=data.get("wx", 0),
        wy=data.get("wy", 0),
        depth=depth,
        playtime=data.get("playtime", 0.0),
        saved_at=data.get("saved_at", ""),
        hp=data.get("hp", 0),
        max_hp=data.get("max_hp", 0),
        version=int(data.get("version", 1) or 1),
        world_time=float(data.get("world_time", data.get("playtime", 0.0)) or 0.0),
    )


class SaveManager:
    """
    Central save/load controller.

    Usage from game_panel:
        self.save_manager.set_active_slot(slot)  # once, when a game starts
        self.save_manager.autosave(self)         # call on chunk transitions
        self.save_manager.tick(dt, self)         # call every frame for timer
        self.save_manager.save(slot, self)       # manual save
        ok = self.save_manager.load(slot, self)

    IMPORTANT: autosave() / tick() write to whichever slot was most
    recently set via set_active_slot() (or passed into load()/save()).
    There is no longer a single shared autosave file that every slot
    funnels into — each slot owns its own progress once loaded.
    """

    def __init__(self, project_dir: Path):
        self._saves_dir = project_dir / "saves"
        self._saves_dir.mkdir(parents=True, exist_ok=True)
        self._autosave_timer: float = 0.0
        self._live: dict = {}        # in-memory position snapshot, updated every frame
        self._live_gp = None         # weak ref to game_panel for atexit
        self._active_slot: Optional[int] = None  # which slot autosave writes to
        # When the last successful disk write happened (time.monotonic(),
        # immune to system clock changes) and why it fired — lets the F3
        # overlay show real evidence of the event-driven writes (furnace
        # close, chunk crossing, ...) instead of only ever showing the
        # periodic timer, which made every write look like it was on a
        # dumb N-second poll even once the event-driven ones were added.
        self._last_write_at: float = 0.0
        self._last_write_reason: str = "none yet"
        # slot_info() cache: slot -> ((mtime_ns, size, bak_mtime_ns, thumb_mtime_ns), SaveSlotInfo).  The world
        # list asks for every slot on EVERY frame; without this each frame re-parsed up to NUM_SLOTS
        # multi-hundred-KB JSON files.
        self._info_cache: dict = {}
        self._last_thumb_at: float = 0.0
        self.last_error: str = ""        # why the last load()/create_world()/copy... failed (shown by the menu)
        self.last_notice: str = ""       # something worth telling the player that is NOT an error

        self._migrate_legacy_autosave()

        # Register emergency flush so even Ctrl+C or window-X saves position
        import atexit
        atexit.register(self._emergency_flush)

    def _migrate_legacy_autosave(self):
        """
        One-time migration for saves created before autosave became
        slot-aware: if an old shared autosave.json exists and there's no
        last-active-slot pointer yet, copy it into the first free slot
        (or slot 0 if all are occupied — matching the old behaviour where
        Continue always reflected the shared file) and point Continue at
        it. This runs once; after the pointer file exists it's a no-op.
        """
        legacy_path = _autosave_path(self._saves_dir)
        pointer_path = _last_slot_path(self._saves_dir)
        if pointer_path.exists() or not legacy_path.exists():
            return
        try:
            data = json.loads(legacy_path.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"[SaveManager] legacy autosave.json unreadable, skipping migration: {e}")
            return

        ids = _existing_slot_ids(self._saves_dir)
        target_slot = (ids[-1] + 1) if ids else 0

        try:
            text = json.dumps(data, indent=2)
            _atomic_write(_slot_path(self._saves_dir, target_slot), text)
            _write_last_slot(self._saves_dir, target_slot)
            # Move the legacy file out of the way (kept as .migrated, not
            # deleted) so menu.py's autosave_info() stops finding it and
            # routing Continue back to the old shared-file path.
            legacy_path.replace(legacy_path.with_suffix(".json.migrated"))
            print(f"[SaveManager] migrated legacy autosave.json -> slot_{target_slot}.json "
                  f"(seed={data.get('seed')}); Continue will resume this slot.")
        except Exception as e:
            print(f"[SaveManager] legacy autosave migration failed: {e}")

    # ── Active slot tracking ─────────────────────────────────────────

    def set_active_slot(self, slot: Optional[int]):
        """
        Call this once whenever a game session starts (new game, load
        slot, or resolved Continue) so autosave/tick/emergency-flush know
        which slot_N.json to keep writing to. Also records it as the
        "last active" slot so a future Continue resolves back here.
        """
        self._active_slot = slot
        if slot is not None:
            _write_last_slot(self._saves_dir, slot)

    def active_slot(self) -> Optional[int]:
        return self._active_slot

    def resolve_continue_slot(self) -> Optional[int]:
        """
        Which slot should "Continue" load? Prefers the slot most recently
        played. Falls back to the newest slot_N.json on disk (by mtime)
        if the pointer file is missing/stale, e.g. from an old save
        directory created before this tracking existed.
        """
        slot = _read_last_slot(self._saves_dir)
        if slot is not None and _slot_path(self._saves_dir, slot).exists():
            return slot

        # Fallback: newest slot file on disk by modification time.
        newest_slot, newest_mtime = None, -1.0
        for s in _existing_slot_ids(self._saves_dir):
            p = _slot_path(self._saves_dir, s)
            if p.exists():
                mtime = p.stat().st_mtime
                if mtime > newest_mtime:
                    newest_slot, newest_mtime = s, mtime
        return newest_slot

    # ── Slot info (for menu) ─────────────────────────────────────────

    def slot_info(self, slot: int) -> SaveSlotInfo:
        """Header info of one slot (cached until the file changes). Never raises."""
        path = _slot_path(self._saves_dir, slot)
        bak = _backup_path(self._saves_dir, slot)
        thumb = _thumb_path(self._saves_dir, slot)
        try:
            st = path.stat()
        except OSError:
            self._info_cache.pop(slot, None)
            return SaveSlotInfo(slot, exists=False)

        def _mt(pp):
            try:
                return pp.stat().st_mtime_ns
            except OSError:
                return 0
        sig = (st.st_mtime_ns, st.st_size, _mt(bak), _mt(thumb))
        hit = self._info_cache.get(slot)
        if hit is not None and hit[0] == sig:
            return hit[1]
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or "seed" not in data:
                raise ValueError("not a save file")
            info = _slot_info_from_dict(slot, data)
        except Exception:
            info = SaveSlotInfo(slot, exists=True, corrupt=True,
                                saved_at=time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime)))
        info.size_bytes = st.st_size
        info.has_backup = self._backup_is_valid(bak)
        info.thumb_path = thumb if thumb.exists() else None
        self._info_cache[slot] = (sig, info)
        return info

    @staticmethod
    def _backup_is_valid(bak: Path) -> bool:
        try:
            d = json.loads(bak.read_text(encoding="utf-8"))
            return isinstance(d, dict) and "seed" in d
        except Exception:
            return False

    def all_slots(self) -> list[SaveSlotInfo]:
        """The world list: every existing world (oldest first) plus ONE empty row at the end to
        create a new world in.  The list grows as worlds are added; there is no fixed limit."""
        ids = _existing_slot_ids(self._saves_dir)
        rows = [self.slot_info(s) for s in ids]
        rows.append(self.slot_info(self.first_free_slot()))
        return rows

    def first_free_slot(self) -> int:
        """Slot number for the next new world: one past the highest used, so it never fails."""
        ids = _existing_slot_ids(self._saves_dir)
        return (ids[-1] + 1) if ids else 0

    def autosave_info(self) -> Optional[SaveSlotInfo]:
        path = _autosave_path(self._saves_dir)
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return _slot_info_from_dict(-1, data)
        except Exception:
            return None

    # ── Save ────────────────────────────────────────────────────────

    def save(self, slot: int, game_panel) -> bool:
        """Manual save to a numbered slot.  Returns True on success."""
        try:
            # Flush the CURRENT chunk's live objects (placed doors,
            # chests, stations, etc.) into _chunk_obj_cache first —
            # otherwise anything placed since the last chunk transition
            # would be serialised from stale cache instead of the actual
            # live world state.
            if hasattr(game_panel, "_save_chunk_objects"):
                game_panel._save_chunk_objects()
            data = _serialise_game(game_panel)
            text = json.dumps(data, indent=2)
            path = _slot_path(self._saves_dir, slot)
            _atomic_write(path, text)
            # A manual save also makes this slot the active one, so
            # subsequent autosaves (and a future Continue) target it.
            self.set_active_slot(slot)
            self._last_write_at = time.monotonic()
            self._last_write_reason = "manual"
            print(f"[SaveManager] saved slot {slot}  "
                  f"seed={data['seed']}  "
                  f"wx={data['wx']} wy={data['wy']} depth={data['depth']}")
            return True
        except Exception as e:
            print(f"[SaveManager] save slot {slot} FAILED: {e}")
            return False

    def autosave(self, game_panel, reason: str = "periodic") -> bool:
        """
        Write the active slot's save file (slot_N.json).
        Called immediately on chunk transitions, stair use, and
        furnace/chest close, and periodically from tick() as a safety
        net for whatever happens in between those. Atomic write — never
        corrupts the file.

        `reason` is purely for visibility (the F3 debug overlay shows
        it) — pass a short description of what triggered this call so
        it's possible to SEE the event-driven writes actually firing,
        instead of only ever seeing the periodic timer and concluding
        saves only ever happen on a fixed poll.

        If no slot is active yet (shouldn't normally happen once a game
        is running — see game_panel.run()), falls back to the legacy
        shared autosave.json so progress is never silently dropped.
        """
        if getattr(game_panel, "_suppress_autosave", False):
            return False            # e.g. screens being closed by death: never save mid-death
        try:
            # Same reasoning as save() above — periodic autosave in
            # particular can fire while the player is just standing in a
            # chunk with no transition, so this is the ONLY thing that
            # would otherwise flush a freshly-placed object to the cache.
            if hasattr(game_panel, "_save_chunk_objects"):
                game_panel._save_chunk_objects()
            data = _serialise_game(game_panel)
            text = json.dumps(data)       # compact — no indent for speed

            if self._active_slot is None:
                # No session is running (e.g. we are in the main menu): there is NO slot this
                # state belongs to, and writing it anywhere is exactly how one world used to end
                # up overwriting another.  Do nothing.
                return False
            path = _slot_path(self._saves_dir, self._active_slot)

            tmp = _tmp_path(path)
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(path)
            self._last_write_at = time.monotonic()
            self._last_write_reason = reason
            if reason != "game exit":        # at exit the last frame is the pause menu: keep the older thumbnail
                self._maybe_thumbnail(game_panel, self._active_slot)
            return True
        except Exception as e:
            print(f"[SaveManager] autosave FAILED: {e}")
            return False

    def tick(self, dt: float, game_panel):
        """
        Called every frame.

        Two-layer save system:
        1. LIVE POSITION — tracked in memory every frame, zero disk I/O.
           Stored in self._live so it survives any unexpected quit via
           the atexit handler registered in __init__.
        2. FULL DISK WRITE — every AUTO_SAVE_INTERVAL seconds, writes the
           complete save file. Skipped during transitions to keep
           _cx/_cy and rect.x in sync.

        This is on top of the immediate autosave() calls already fired
        elsewhere on chunk transitions, stair use, and furnace/chest
        close — this timer is just the safety net for whatever changes
        in between those (combat, standing in place crafting, etc), so
        the gap before something meaningful is on disk is at most
        AUTO_SAVE_INTERVAL seconds, not however long the player goes
        without triggering one of the explicit hooks. If the process is
        killed cleanly (sys.exit, window close) or crashes, atexit's
        _emergency_flush does one last FULL save on the way out.
        """
        # ── Layer 1: live position snapshot (every frame, no disk) ──
        in_transition = getattr(game_panel, "_transition_cooldown", 0.0) > 0
        in_stair      = getattr(game_panel, "_stair_cooldown",      0.0) > 0
        if not in_transition and not in_stair and game_panel.player:
            self._live = {
                "wx":    game_panel.world_state.player_wx,
                "wy":    game_panel.world_state.player_wy,
                "depth": game_panel.current_depth,
                "cx":    game_panel._cx,
                "cy":    game_panel._cy,
                "hp":    game_panel.player.hp,
            }

        # ── Layer 2: full disk write every AUTO_SAVE_INTERVAL seconds ──
        self._autosave_timer += dt
        if self._autosave_timer >= AUTO_SAVE_INTERVAL:
            self._autosave_timer = 0.0
            if not in_transition and not in_stair:
                self.autosave(game_panel)

    def reset_timer(self):
        """Reset the autosave countdown (call after a manual save)."""
        self._autosave_timer = 0.0

    def attach(self, game_panel):
        """
        Attach game_panel so the atexit handler can flush on process exit.
        Call once after creating the game panel.
        """
        self._live_gp = game_panel

    def _emergency_flush(self):
        """
        Called by atexit on ANY process exit that didn't already go
        through run()'s own "autosave on exit" — Ctrl+C, an uncaught
        exception unwinding the stack, a forced window close that
        skips the normal loop break, etc.

        Always prefers a FRESH full serialize of the live game_panel
        over patching whatever the last save happened to contain.
        Patching stale data would silently wipe out anything that
        changed since that last write — a block placed, fuel dropped
        into a furnace, an item smelted — by overwriting the file with
        an old snapshot of everything else and only updating position.
        Only falls back to patching if the live game_panel reference
        somehow isn't available at all (shouldn't normally happen once
        attach() has been called at startup).
        """
        if not self._live and self._live_gp is None:
            return   # nothing to flush at all

        if self._active_slot is None:
            return          # no session (main menu / nothing started): nothing belongs anywhere
        path = _slot_path(self._saves_dir, self._active_slot)
        try:
            if self._live_gp is not None:
                if hasattr(self._live_gp, "_save_chunk_objects"):
                    self._live_gp._save_chunk_objects()
                data = _serialise_game(self._live_gp)
            elif path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
                data.update(self._live)
            else:
                return
            data["saved_at"] = time.strftime("%Y-%m-%d %H:%M")
            tmp = _tmp_path(path)
            tmp.write_text(json.dumps(data), encoding="utf-8")
            tmp.replace(path)
            self._last_write_at = time.monotonic()
            self._last_write_reason = "exit (atexit)"
        except Exception as e:
            print(f"[SaveManager] emergency flush failed: {e}")

    # ── Load ────────────────────────────────────────────────────────

    def load(self, slot: int, game_panel) -> bool:
        """Load a slot.  Returns True on success; on failure `self.last_error` says why.

        Strategy (Minecraft-style): parse the JSON, rebuild the world from the seed with
        new_seed_restart (which wipes every trace of the previous world), restore the
        mutable state, put the player back.  On success this slot becomes the active
        session slot: autosaves (and the next Continue) target it.

        A failed load NEVER touches the slot's file and never turns into a new game:
        the old code fell back to "new game in this slot", and its first autosave then
        overwrote a save that might simply have needed its backup.
        """
        self.last_error = ""
        self.last_notice = ""
        self.end_session()            # nothing may autosave while the world is half-loaded
        ok = self._load_from_path(_slot_path(self._saves_dir, slot), game_panel,
                                  backup=_backup_path(self._saves_dir, slot))
        if ok:
            self.set_active_slot(slot)
            try:
                game_panel._current_slot = slot
            except Exception:
                pass
        return ok

    def load_autosave(self, game_panel) -> bool:
        """Legacy path -- the old shared autosave.json (only if no slot holds it)."""
        self.last_error = ""
        return self._load_from_path(_autosave_path(self._saves_dir), game_panel, backup=None)

    def _load_from_path(self, path: Path, game_panel, backup: Optional[Path] = None) -> bool:
        if not path.exists():
            self.last_error = "The save file is missing."
            print(f"[SaveManager] file not found: {path}")
            return False
        data = None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or "seed" not in data:
                raise ValueError("not a DungeonsCraft save")
        except Exception as e:
            print(f"[SaveManager] {path.name} unreadable ({e})")
            data = None
            if backup is not None and self._backup_is_valid(backup):
                try:
                    data = json.loads(backup.read_text(encoding="utf-8"))
                    self.last_notice = "The save was damaged - loaded its backup instead."
                    print("[SaveManager] using the backup")
                except Exception as e2:
                    print(f"[SaveManager] backup also unreadable: {e2}")
            if data is None:
                self.last_error = "This save is damaged and cannot be read."
                return False
        try:
            ok = self._apply_save_data(data, game_panel)
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.last_error = f"Loading failed: {e}"
            ok = False
        if not ok and not self.last_error:
            self.last_error = "Loading failed."
        if not ok:
            # The panel may be half-built: put it back into a clean (unsaved, slot-less) state.
            try:
                game_panel.new_seed_restart()
            except Exception:
                pass
        return ok

    def _apply_save_data(self, data: dict, game_panel) -> bool:
        """
        Core load logic: rebuild world from seed, then restore mutable state.
        """
        gp = game_panel

        seed  = data["seed"]
        raw_wx = data["wx"]
        raw_wy = data["wy"]
        depth = data["depth"]
        hp    = data.get("hp", 10)
        hunger = data.get("hunger", 20)

        # Use stored cx/cy + lx/ly (chunk-local tile, exact integers).
        # Fall back to deriving from wx/wy for old save files that lack lx/ly.
        IW = 38   # CHUNK_W - 2 = interior tile width
        IH = 28   # CHUNK_H - 2 = interior tile height
        if "lx" in data and "ly" in data:
            cx = data["cx"]
            cy = data["cy"]
            lx = data["lx"]   # 0-based interior tile (0..IW-1)
            ly = data["ly"]
            # Visual coords: wx = cx*IW + lx
            wx = cx * IW + lx
            wy = cy * IH + ly

            # Sanity check: cx/cy and the raw wx/wy are written from the
            # same in-memory state, but _cx/_cy are only updated at chunk
            # transition points while player_wx/player_wy update every
            # frame — if a save lands mid-transition (or a bug elsewhere
            # lets them drift), cx/lx and the raw wx/wy disagree, and
            # trusting cx/lx blindly teleports the player to a stale
            # chunk (this is the "load puts me in a different map" bug).
            # The raw wx/wy come straight from world_state with no
            # derived math, so when they disagree by more than a
            # rounding tolerance, prefer raw wx/wy and re-derive
            # cx/cy/lx/ly from those instead.
            if abs(wx - raw_wx) > 1 or abs(wy - raw_wy) > 1:
                print(f"[SaveManager] WARNING: save has inconsistent position "
                      f"(cx/lx says {wx},{wy}  raw wx/wy says {raw_wx},{raw_wy}) "
                      f"— trusting raw wx/wy")
                wx, wy = raw_wx, raw_wy
                cx = wx // IW
                cy = wy // IH
                lx = wx % IW
                ly = wy % IH
        else:
            # Legacy save without lx/ly — derive from stored wx/wy
            # Old wx used CHUNK_W=40, new uses IW=38.
            # Best effort: strip and remap.
            wx, wy = raw_wx, raw_wy
            cx = wx // 40   # old CHUNK_W
            cy = wy // 30   # old CHUNK_H
            lx = max(0, min(IW - 1, (wx % 40) - 1))
            ly = max(0, min(IH - 1, (wy % 30) - 1))
            wx = cx * IW + lx
            wy = cy * IH + ly

        print(f"[SaveManager] loading  seed={seed}  wx={wx} wy={wy} depth={depth}")

        # ── Step 1: Rebuild world from seed ─────────────────────────
        # This resets everything to a clean slate (no monsters, no objects)
        # and regenerates terrain from the seed.
        gp.new_seed_restart(seed=seed)

        # ── Step 2: Restore mutable diverged state ───────────────────
        # MUST happen BEFORE loading the viewport so that chunk_obj_cache
        # is populated before chunks are rendered.
        _deserialise_into(data, gp)

        # new_seed_restart() above ran _init_world(), which spawned a full
        # set of monsters/sheep around the NEW world's origin chunks. Live
        # monsters are never saved, and _spawned_chunks was just restored
        # to the saved list, so none of those belong here. The viewport
        # loader deliberately KEEPS every existing monster, so without this
        # they were carried into the loaded position -- landing inside
        # villages, in torch light, and (for undead) in daytime.
        gp.monsters.clear()
        gp.sheep.clear()
        gp._world_monsters.clear()

        gp.netherfall_load(data.get("netherfall"))
        # ── Step 3: Navigate to saved position ──────────────────────
        gp.current_depth = depth
        gp._cx = cx
        gp._cy = cy
        gp.world_state.update_player_pos(wx, wy, depth)

        IW = 38   # CHUNK_W - 2
        IH = 28   # CHUNK_H - 2
        r  = 1  # LOAD_RADIUS

        if depth == 0:
            # lx/ly are 0-based interior tile coords (0..IW-1), (0..IH-1).
            # _load_overworld_viewport expects the same 0-based inner offset.
            inner_x = max(0, min(IW - 1, lx))
            inner_y = max(0, min(IH - 1, ly))
            gp._load_overworld_viewport(player_local=(inner_x, inner_y))
        else:
            # Dungeon/deep: place player at exact saved tile.
            gp._load_dungeon_at_tile(depth=depth, tile_lx=lx, tile_ly=ly)

        # ── Step 4: Restore HP ──────────────────────────────────────
        if gp.player:
            gp.player.hp = max(1, min(gp.player.max_hp, hp))
            gp.player.hunger = max(0, min(gp.player.max_hunger, hunger))

        # ── Step 4a: Resume sleeping if the player quit in bed ───────
        # Quitting while asleep saves the player's centre on the bed's own
        # solid tile. If the save says they were sleeping and that bed is
        # still there, go back to bed (same as clicking it: lying pose, and
        # the night->morning fast-forward if it's still night). Otherwise
        # make sure no stale sleep state survives and step them onto the
        # nearest free tile so they can't be stuck inside a solid tile.
        if gp.player:
            from dungeonscraft.rendering.lighting import DayNightClock
            gp.player.sleeping = False
            gp._sleep_transition_active = False
            bed = None
            raw_bed = data.get("sleeping_bed")
            if data.get("sleeping") and raw_bed and len(raw_bed) >= 2:
                cand = gp._world_to_local(int(raw_bed[0]), int(raw_bed[1]))
                if gp.world.objects.get(tuple(cand)) == "Bd":
                    bed = tuple(cand)
            if bed is not None:
                gp._enter_sleep(bed, start_time_skip=DayNightClock.is_night(gp._playtime))
            else:
                gp._nudge_player_off_blocked_tile()

        # ── Step 4b: Restore bed spawn point ─────────────────────────
        raw_spawn = data.get("player_spawn_point")
        if raw_spawn:
            # Old saves (from before beds worked at any depth) stored
            # just [wx, wy] with depth implicitly always 0 (overworld,
            # the only depth beds worked at then) — pad those out
            # rather than crash trying to unpack a 2-tuple as 3.
            if len(raw_spawn) >= 3:
                gp.player_spawn_point = (raw_spawn[0], raw_spawn[1], raw_spawn[2])
            else:
                gp.player_spawn_point = (raw_spawn[0], raw_spawn[1], 0)
        else:
            gp.player_spawn_point = None

        # ── Step 5: Restore world name ──────────────────────────────
        gp._world_name = data.get("name", "")

        # ── Step 6: Sync world-pixel pos ────────────────────────────
        # Make sure the camera and world-pixel position match.
        if hasattr(gp, "_sync_player_world_pos"):
            gp._sync_player_world_pos()

        self.reset_timer()
        print(f"[SaveManager] load OK  "
              f"wx={gp.world_state.player_wx} wy={gp.world_state.player_wy} "
              f"depth={gp.current_depth}  hp={gp.player.hp if gp.player else '?'}")
        return True

    # ── Delete ──────────────────────────────────────────────────────

    # ──────────────────────────────────────────────────────────────────
    # Sessions
    # ──────────────────────────────────────────────────────────────────

    def end_session(self):
        """The player left the game (main menu).  From now on NOTHING is written to any slot --
        not by the autosave timer and not by the exit handler -- until a world is created or
        loaded again.  (The in-memory game still holds the last world; flushing it into whichever
        slot happened to be 'active' is how a New Game could clobber another save.)"""
        self._active_slot = None
        self._live = {}

    # ──────────────────────────────────────────────────────────────────
    # Slot operations (all of them work on files only -- no game needed)
    # ──────────────────────────────────────────────────────────────────

    def _forget_slot(self, slot: int):
        self._info_cache.pop(slot, None)
        if _read_last_slot(self._saves_dir) == slot:
            try:
                _last_slot_path(self._saves_dir).unlink(missing_ok=True)
            except OSError:
                pass

    def delete_slot(self, slot: int) -> bool:
        """Erase a slot for good: save, backup, thumbnail and temp files.  True if nothing is left."""
        if self._active_slot == slot:
            self._active_slot = None
        ok = True
        for path in _slot_files(self._saves_dir, slot):
            try:
                path.unlink(missing_ok=True)
            except Exception as e:
                ok = False
                self.last_error = f"Could not delete {path.name}: {e}"
        self._forget_slot(slot)
        return ok

    # kept under its old name for any caller that still uses it
    delete = delete_slot

    def rename_slot(self, slot: int, new_name: str) -> bool:
        new_name = (new_name or "").strip()[:24]
        if not new_name:
            self.last_error = "The name cannot be empty."
            return False
        path = _slot_path(self._saves_dir, slot)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            data["name"] = new_name
            tmp = _tmp_path(path)
            tmp.write_text(json.dumps(data), encoding="utf-8")
            tmp.replace(path)
            self._info_cache.pop(slot, None)
            return True
        except Exception as e:
            self.last_error = f"Could not rename: {e}"
            return False

    def copy_slot(self, src: int, dst: Optional[int] = None) -> Optional[int]:
        """Duplicate a world into a free slot (named "<name> (copy)").  Returns the new slot or None."""
        if dst is None:
            dst = self.first_free_slot()
        if _slot_path(self._saves_dir, dst).exists():
            self.last_error = "That slot is not empty."
            return None
        try:
            data = json.loads(_slot_path(self._saves_dir, src).read_text(encoding="utf-8"))
            base = (data.get("name") or f"World {src + 1}")[:17]
            data["name"] = f"{base} (copy)"
            _atomic_write(_slot_path(self._saves_dir, dst), json.dumps(data))
            t = _thumb_path(self._saves_dir, src)
            if t.exists():
                shutil.copy2(t, _thumb_path(self._saves_dir, dst))
            self._info_cache.pop(dst, None)
            return dst
        except Exception as e:
            self.delete_slot(dst)
            self.last_error = f"Could not copy: {e}"
            return None

    def restore_backup(self, slot: int) -> bool:
        """Replace a damaged slot with its slot_N.bak (the save before the last manual save)."""
        bak = _backup_path(self._saves_dir, slot)
        if not self._backup_is_valid(bak):
            self.last_error = "There is no usable backup for this slot."
            return False
        try:
            path = _slot_path(self._saves_dir, slot)
            broken = path.with_suffix(".json.broken")
            if path.exists():
                shutil.copy2(path, broken)           # keep what was there, just in case
            tmp = _tmp_path(path)
            shutil.copy2(bak, tmp)
            tmp.replace(path)
            self._info_cache.pop(slot, None)
            return True
        except Exception as e:
            self.last_error = f"Could not restore the backup: {e}"
            return False

    # ──────────────────────────────────────────────────────────────────
    # New world
    # ──────────────────────────────────────────────────────────────────

    def create_world(self, slot: int, game_panel, name: str = "", seed=None) -> bool:
        """Start a brand-new world in `slot` and make it the active session.

        Order matters (each step fixes a way the old code could mix two worlds up):
          1. end the previous session first -- nothing may autosave into the OLD slot now;
          2. build the new world in memory (GamePanel.new_seed_restart -> reset_world_state wipes
             every trace of the previous one).  If that throws, the old slot file is untouched;
          3. only THEN erase the slot's old files (incl. its .bak: a stale backup of the previous
             world would otherwise be "recovered" later if the new save were ever damaged);
          4. activate the slot and write the first save immediately, so the world exists on disk
             before the first autosave tick.
        """
        from dungeonscraft.rendering.lighting import DayNightClock
        self.last_error = ""
        self.end_session()
        gp = game_panel
        try:
            gp.new_seed_restart(seed=seed)
            gp._playtime = DayNightClock.START_TIME
            gp._real_playtime = 0.0
            gp._world_name = (name or "").strip()[:24] or f"World {slot + 1}"
        except Exception as e:
            self.last_error = f"Could not create the world: {e}"
            print(f"[SaveManager] create_world failed: {e}")
            return False
        self.delete_slot(slot)
        self.set_active_slot(slot)
        gp._current_slot = slot
        ok = self.save(slot, gp)
        if ok:
            self._maybe_thumbnail(gp, slot, force=True)
        return ok

    # ──────────────────────────────────────────────────────────────────
    # Thumbnails (the little picture in the world list)
    # ──────────────────────────────────────────────────────────────────

    def _maybe_thumbnail(self, game_panel, slot: int, force: bool = False):
        now = time.monotonic()
        if not force and now - self._last_thumb_at < THUMB_INTERVAL:
            return
        self._last_thumb_at = now
        self.save_thumbnail(slot, getattr(game_panel, "screen", None))

    def save_thumbnail(self, slot: int, surface) -> bool:
        try:
            import pygame
            if surface is None:
                return False
            w, h = surface.get_size()
            if w < 8 or h < 8:
                return False
            tw = THUMB_W
            th = max(1, int(tw * h / w))
            small = pygame.transform.smoothscale(surface, (tw, th))
            path = _thumb_path(self._saves_dir, slot)
            tmp = path.with_name(path.stem + ".tmp.png")
            pygame.image.save(small, str(tmp))
            tmp.replace(path)
            return True
        except Exception:
            return False