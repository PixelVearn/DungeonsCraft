"""
item_drops.py
-------------
Physical, bouncy ground-item drops — the little icon that pops up and
bounces when you mine a block, kill a monster, break open a chest or
furnace, or manually drop an item with the drop-item key.
"""
from __future__ import annotations

import math
import random

import pygame

from dungeonscraft.entities.entity import Entity
from dungeonscraft.rendering.shadow import draw_shadow
from dungeonscraft.gameplay import crafting

GRAVITY          = 900.0   # px/s^2, pulls the drop back down
GROUND_FRICTION  = 4.0     # per-second damping factor on horizontal velocity
BOUNCE_DAMPING   = 0.42    # fraction of vertical speed kept after a bounce
BOUNCE_MIN_SPEED = 30.0    # below this, a "bounce" just settles instead
MAX_BOUNCES      = 2

# Every pixel value below (and in the physics) was tuned for a 48 px tile, i.e. display
# scale 3. They are multiplied by tile_size / REF_TILE (ItemDrop.px_scale), so the toss
# distance, bounce, pickup/merge radius and bob stay the same size RELATIVE TO THE TILE at
# every display scale. Scale 3 behaves exactly as before. (Fixed pixels made drops fly a
# long way and be re-collected instantly at scale 1, because the drop spawns half a tile in
# front of the player = 8 px at scale 1, already inside a 22 px pickup radius.)
REF_TILE = 48

PICKUP_RADIUS  = 22.0   # px at REF_TILE, distance from player center to auto-collect
PICKUP_DELAY   = 0.4    # seconds before a fresh drop can be picked up

# How close two SETTLED, same-item, same-depth drops need to be before
# they merge into one stack — see ItemDropSystem._merge_nearby_drops.
# Deliberately its OWN constant rather than reusing PICKUP_RADIUS: that
# one is a player-to-item distance for a completely different purpose
# (auto-collecting into the inventory) and tying the two together
# would make merge behavior silently shift if pickup range ever gets
# retuned for unrelated reasons. Sized similarly (a small, "clearly
# the same little pile" distance) but independently.
MERGE_RADIUS = 20.0   # px

BOB_AMPLITUDE = 3.0     # px, gentle idle bob once settled
BOB_SPEED     = 3.0     # radians/sec

SQUASH_DECAY = 8.0       # how fast the landing squash relaxes back to normal

# ── Despawning (modelled on Minecraft's item entities) ──────────────────────
# Minecraft removes a dropped item once its Age reaches 6000 game ticks
# (= 5 minutes at 20 ticks/s). Details taken from the Minecraft Wiki
# ("Item (entity)"):
#   * Age only ticks up while the item is in a LOADED chunk. An item that is
#     far away (or in another dimension) is frozen, and is still there, with
#     the same time left, when you come back.
#   * When two stacks merge, the merged stack keeps the timer of whichever
#     one had MORE time remaining.
#   * Age is written to the world file, so quitting and reloading does not
#     reset it.
# Here, "loaded" = inside the active 3x3 chunk window on the active depth
# (see ItemDropSystem.update's loaded_rect).
DESPAWN_SECONDS = 300.0

# The wiki describes no visual warning before an item vanishes, so by default
# there is none. Set this to e.g. 10.0 and a drop will blink during its last
# 10 seconds. 0 = no blinking (like Minecraft).
DESPAWN_BLINK_SECONDS = 0.0

# Used to deterministically spread multiple items dropped at the same
# point/moment (see ItemDrop's burst_index) so they land at visually
# distinct angles instead of relying on independent random rolls that
# can coincide. ~137.5° — the same angle used for evenly distributing
# points on a circle (phyllotaxis/sunflower-seed spiral) — keeps each
# successive item well-separated from every prior one in the same
# burst regardless of how many items the burst ends up containing.
_GOLDEN_ANGLE = math.pi * (3 - math.sqrt(5))


class ItemDrop(Entity):
    """One bouncy ground item (Minecraft-style dropped item entity)."""

    entity_kind: str = "item"

    def __init__(self, item_name: str, count: int, x: float, y: float,
                 direction: tuple[float, float] | None = None,
                 toss: bool = True, depth: int = 0, tile_size: int = 16, scale: int = 1,
                 burst_angle: float | None = None, burst_sibling_index: int = 0,
                 torch_seconds_remaining: float | None = None,
                 uses_remaining: int | None = None, toss_scale: float = 1.0):
        super().__init__(x, y, tile_size, scale)
        self.item_name = item_name
        self.count = count
        self.z = 0.0   # height above ground, visual only
        self.depth = depth
        # Non-None only for a torch that had real tracked burn-down
        # (see game_panel._torch_seconds_remaining) at the moment it
        # broke — a torch placed fresh, or dug up from before this
        # feature existed, is None here exactly like every other item,
        # and behaves exactly as it always has (merges freely, picked
        # up with the plain add_item_fn). See _merge_nearby_drops and
        # collect_near for the two places this actually changes
        # anything: a tracked drop never merges with another (same
        # is_slot_locked reasoning as the inventory side — there is no
        # way to represent "this pile has two different burn times"),
        # and picking one up routes through add_tracked_torch_fn
        # instead of the plain add_item_fn so it lands back in the
        # inventory still isolated and still tracked, rather than
        # merging into whatever "torch" stack happens to be on hand.
        self.torch_seconds_remaining = torch_seconds_remaining
        # Non-None only for a TOOL or ARMOR PIECE that has taken wear (see
        # game_panel._tool_uses_remaining / _armor_equipped_uses_remaining):
        # the uses it has left. Without this a worn pickaxe or helmet that
        # hit the ground -- dropped with the drop key, thrown out of the
        # inventory, or scattered when the player dies -- came back fully
        # repaired the moment it was picked up. An undamaged item is None
        # here and behaves exactly as before. Same shape as
        # torch_seconds_remaining above: picking one up routes through
        # collect_near's add_worn_item_fn (so it lands in its own slot with
        # its wear recorded) instead of the plain add_item_fn, and a worn
        # drop never merges with another.
        self.uses_remaining = uses_remaining

        if toss:
            extra_speed = 0.0
            if direction is not None and (direction[0] or direction[1]):
                base_angle = math.atan2(direction[1], direction[0])
                angle = base_angle + random.uniform(-0.5, 0.5)
            elif burst_angle is not None:
                # 2nd+ item in a detected burst — see
                # ItemDropSystem.spawn's docstring, which owns all the
                # bookkeeping and hands this constructor a fully
                # resolved angle: the first item's own (randomly
                # rolled) direction, plus this item's share of a
                # golden-angle (~137.5°) spread around the circle.
                # Deterministic BY DESIGN — a fully independent random
                # roll per item is exactly what let two different
                # items coincide often enough to visually stack on top
                # of each other (roughly half the time at base display
                # scale, measured); the golden-angle spread guarantees
                # separation instead of leaving it to chance, while
                # still varying burst-to-burst since it's anchored to
                # the first item's own random angle rather than a
                # fixed compass heading.
                angle = burst_angle + random.uniform(-0.15, 0.15)  # small
                # jitter so a burst still looks organic — much smaller
                # than the ~137.5° spacing, so it can never cancel out
                # the separation the spread exists to guarantee.
                #
                # Angle spacing alone only works up to a handful of
                # items — beyond that, every item still settles at
                # roughly the SAME radius from the spawn point (a
                # ring's circumference is finite, so enough points on
                # it must eventually crowd no matter how evenly the
                # angles are chosen — measured: >40% of trials had an
                # overlapping pair at just 3 items with angle-only
                # spacing, ~100% at 8+). This extra push grows with
                # sqrt(sibling index) — the same radius-vs-index
                # relationship a sunflower seed head actually uses — so
                # later items in a big burst (a full death-inventory
                # scatter, say) land on a progressively larger ring
                # instead of all cramming onto one.
                #
                # 24.0 was chosen by directly measuring pairwise overlap
                # rates across burst sizes 2-12: it keeps 2-3 item
                # bursts (furnace/chest/monster drops — the large
                # majority of real gameplay) at 0% overlap, with 5-item
                # bursts still mostly clean (~23% overlap) and larger
                # ones (death-scatter territory) meaningfully improved
                # though not fully solved — packing a dozen+ icons into
                # a few dozen pixels of screen space with zero overlap
                # isn't really achievable without spacing them out far
                # enough to look unnatural, so this trades some residual
                # crowding in that rare case for keeping the common case
                # clean rather than over-correcting everything.
                extra_speed = 24.0 * math.sqrt(burst_sibling_index)
            else:
                # No burst detected (a genuinely isolated single drop —
                # breaking one rock, one ore) — same fully random angle
                # as always.
                angle = random.uniform(0, math.tau)
            k = tile_size / REF_TILE
            speed = (random.uniform(30, 60) + extra_speed) * k * toss_scale
            self.vx = math.cos(angle) * speed
            self.vy = math.sin(angle) * speed
            self.vz = random.uniform(160, 220) * k
        else:
            self.vx = self.vy = self.vz = 0.0

        self.age = 0.0
        # Despawn clock, in seconds (see DESPAWN_SECONDS). Deliberately NOT
        # `age`: `age` only gates the pickup delay, and drops restored from a
        # save are given age = 999 so they can be picked up immediately --
        # reusing it here would make every loaded drop despawn at once.
        self.life = 0.0
        self.bounces_left = MAX_BOUNCES
        self.settled = not toss
        self.bob_phase = random.uniform(0, math.tau)
        self.squash = 0.0

    def _escape_solid_tile(self, is_wall_fn, tile_size: int) -> bool:
        """If this drop's tile is solid, move it to the centre of the nearest
        free tile (random pick among equally near ones, so a burst of items
        spreads around the block instead of piling on one side). Returns True
        if it was moved."""
        tx = int(self.x // tile_size)
        ty = int(self.y // tile_size)
        if not is_wall_fn(tx, ty):
            return False
        best, best_d = [], None
        for r in range(1, 4):
            for dy in range(-r, r + 1):
                for dx in range(-r, r + 1):
                    if max(abs(dx), abs(dy)) != r or is_wall_fn(tx + dx, ty + dy):
                        continue
                    d = dx * dx + dy * dy
                    if best_d is None or d < best_d:
                        best, best_d = [(tx + dx, ty + dy)], d
                    elif d == best_d:
                        best.append((tx + dx, ty + dy))
            if best:
                break
        if not best:
            return False          # walled in on every side nearby: nothing sensible to do
        nx, ny = random.choice(best)
        self.x = (nx + 0.5) * tile_size
        self.y = (ny + 0.5) * tile_size
        return True

    @property
    def x(self) -> float:
        return self.pos.x

    @x.setter
    def x(self, value: float) -> None:
        self.pos.x = value

    @property
    def y(self) -> float:
        return self.pos.y

    @y.setter
    def y(self, value: float) -> None:
        self.pos.y = value

    def _on_rescale(self, new_tile_size: int, new_scale: int, ratio: float) -> None:
        self.z *= ratio
        self.vx *= ratio
        self.vy *= ratio
        self.vz *= ratio

    def shift_screen_pos(self, dx: float, dy: float) -> None:
        super().shift_screen_pos(dx, dy)

    def update(self, dt: float, is_wall_fn=None, tile_size: int = 32, sprite_size: float = 0.0,
               flow_fn=None):
        """
        is_wall_fn(tx, ty) -> bool, tile_size — optional wall-collision
        check. When given, the drop's x/y motion is axis-separated and
        snapped back the moment it would land inside a wall tile (same
        approach player.py's knockback already uses), so a tossed item
        stops cleanly at a wall's edge instead of tunneling inside it.
        Vertical bounce height (z) is unaffected — this only ever clips
        the horizontal x/y toss, never blocks a drop from landing.

        sprite_size — the drop's on-screen sprite size in px (item_drops.py
        draws icons sprite_size wide/tall using (x, y) as the TOP-LEFT
        corner, not centered). The wall check tests the LEADING EDGE of
        that sprite in the direction of travel: x+sprite_size when moving
        right/down (the far edge), or x itself when moving left/up (the
        near edge is already the leading edge, so no offset is needed).
        Without this, the tracked (x, y) point can stop just short of a
        wall while the rendered sprite, which has real width, still
        visually overlaps into it. Pass 0 (the default) for point-only
        collision.
        """
        self.age += dt

        # A drop that is INSIDE a solid tile can never leave it (every move
        # is blocked by that same tile) and the player can't get close enough
        # to pick it up. That happens when a block that stays solid is left
        # behind where the drop spawns -- breaking a cauldron puts the
        # campfire back and spills its contents on that very tile -- or when
        # a block is placed on top of a settled drop. Move it out first.
        if is_wall_fn is not None:
            self._escape_solid_tile(is_wall_fn, tile_size)

        if not self.settled:
            if is_wall_fn is not None:
                # X axis — move, then snap back if the LEADING edge (far
                # edge when moving right, near edge — i.e. x itself —
                # when moving left) of the sprite would land in a wall.
                new_x = self.x + self.vx * dt
                edge_x = new_x + sprite_size if self.vx >= 0 else new_x
                tx = int(edge_x // tile_size)
                ty = int(self.y // tile_size)
                if is_wall_fn(tx, ty):
                    self.vx = 0.0
                else:
                    self.x = new_x

                # Y axis — same idea, independently, so sliding along a
                # wall on one axis still works instead of stopping dead.
                new_y = self.y + self.vy * dt
                edge_y = new_y + sprite_size if self.vy >= 0 else new_y
                tx = int(self.x // tile_size)
                ty = int(edge_y // tile_size)
                if is_wall_fn(tx, ty):
                    self.vy = 0.0
                else:
                    self.y = new_y
            else:
                self.x += self.vx * dt
                self.y += self.vy * dt

            damping = max(0.0, 1.0 - GROUND_FRICTION * dt)
            self.vx *= damping
            self.vy *= damping

            k = self.px_scale
            self.vz -= GRAVITY * k * dt
            self.z += self.vz * dt
            if self.z <= 0.0:
                self.z = 0.0
                if self.bounces_left > 0 and abs(self.vz) > BOUNCE_MIN_SPEED * k:
                    self.vz = -self.vz * BOUNCE_DAMPING
                    self.bounces_left -= 1
                    self.squash = 1.0   # land -> squash, relaxes over time
                else:
                    self.vz = 0.0
                    self.settled = True
                    self.squash = 1.0

        # Floating in flowing water: drift downstream (flow_fn(x, y) -> (vx, vy) px/s or None).
        if flow_fn is not None and self.settled:
            v = flow_fn(self.x, self.y)
            if v:
                nx, ny = self.x + v[0] * dt, self.y + v[1] * dt
                if is_wall_fn is None or not is_wall_fn(int(nx // tile_size), int(ny // tile_size)):
                    self.x, self.y = nx, ny

        self.bob_phase += dt * BOB_SPEED
        if self.squash > 0.0:
            self.squash = max(0.0, self.squash - SQUASH_DECAY * dt)

    @property
    def px_scale(self) -> float:
        """Multiplier for every fixed-pixel drop value (tile_size relative to REF_TILE)."""
        return self.tile_size / REF_TILE

    @property
    def can_pick_up(self) -> bool:
        return self.age >= PICKUP_DELAY

    @property
    def time_left(self) -> float:
        """Seconds until this drop despawns (counted only while loaded)."""
        return DESPAWN_SECONDS - self.life

    @property
    def blink_hidden(self) -> bool:
        """True during the 'off' half of the blink cycle in the last
        DESPAWN_BLINK_SECONDS of this drop's life. Always False when
        blinking is disabled (the default)."""
        if DESPAWN_BLINK_SECONDS <= 0.0 or self.time_left > DESPAWN_BLINK_SECONDS:
            return False
        return int(self.life * 4.0) % 2 == 1

    @property
    def draw_y_offset(self) -> float:
        """Visual Y offset (world px, negative = up): the bounce arc while
        airborne, or a gentle idle bob once settled."""
        if not self.settled:
            return -self.z
        return -abs(math.sin(self.bob_phase)) * BOB_AMPLITUDE * self.px_scale

    @property
    def squash_scale(self) -> tuple[float, float]:
        """(x_scale, y_scale) for a brief squash-on-landing effect."""
        s = self.squash
        return (1.0 + 0.25 * s, 1.0 - 0.25 * s)


class ItemDropSystem:
    """Holds all active ground-item drops and updates/draws them each
    frame — same shape as breakables.ParticleSystem so it plugs into the
    existing update/draw pipeline the same way."""

    # How close two consecutive spawn() calls' (x, y) need to be to
    # count as "the same burst" for the deterministic angle spread
    # below — see spawn()'s docstring. A few pixels, not a whole tile:
    # every real multi-drop call site (furnace leftovers, chest loot,
    # death-inventory scatter, a monster's loot table) passes the exact
    # same cx, cy for every item in the batch, so this only needs to
    # absorb float rounding between calls, not genuine distance.
    _BURST_PROXIMITY_PX = 4.0

    def __init__(self):
        self.drops: list[ItemDrop] = []
        # Burst-spread state — see spawn()'s docstring. Reset the
        # moment a spawn() call lands somewhere else entirely, so two
        # unrelated breaks happening close together in real time don't
        # get incorrectly treated as one burst just because they're
        # adjacent in the call sequence.
        self._last_spawn_pos: tuple[float, float] | None = None
        self._burst_first_angle: float = 0.0   # the 1st item's own random angle
        self._burst_sibling_count: int = 0     # how many items have followed it so far

    def spawn(self, item_name: str, count: int, x: float, y: float,
              direction: tuple[float, float] | None = None, depth: int = 0,
              tile_size: int = 16, scale: int = 1, toss: bool = True,
              torch_seconds_remaining: float | None = None,
              uses_remaining: int | None = None, toss_scale: float = 1.0) -> ItemDrop:
        """
        Spawn one ground-item drop. Consecutive calls landing at
        (approximately) the same (x, y) — a chest or furnace spilling
        several slots, a monster's loot table, the full inventory
        scattering on death — are automatically treated as one
        "burst": the first item gets a normal random toss angle (same
        as always), and every item after it is handed a burst_angle
        (this system's job to compute, not ItemDrop's) that spreads it
        deterministically around the first item's angle using the
        golden angle (~137.5° per step) instead of independently
        rolling another fully random direction that can coincidentally
        collide with a sibling and visually stack two different items
        on top of each other. No call-site changes needed — this is
        purely position-based bookkeeping inside ItemDropSystem itself,
        so every existing and future caller benefits automatically.

        torch_seconds_remaining — see ItemDrop's own docstring for this
        same parameter. Optional, defaults to None (an ordinary drop,
        exactly as before this existed). Passed straight through with
        no burst-related handling of its own — a tracked torch is
        always dropped alone (see game_panel's two break sites, which
        never batch one with anything else), so it's never the item
        this method's burst-spread logic above needs to reason about.

        uses_remaining -- see ItemDrop's own docstring for this
        parameter: the remaining durability of a worn tool/armor piece.
        Optional, defaults to None (an undamaged item). Passed straight
        through; a worn piece is always a single item, so burst spreading
        treats it like any other.
        """
        if (self._last_spawn_pos is not None and
                abs(x - self._last_spawn_pos[0]) <= self._BURST_PROXIMITY_PX and
                abs(y - self._last_spawn_pos[1]) <= self._BURST_PROXIMITY_PX):
            self._burst_sibling_count += 1
            burst_angle = (self._burst_first_angle +
                           self._burst_sibling_count * _GOLDEN_ANGLE) % math.tau
        else:
            burst_angle = None   # this is a fresh/isolated spawn — ItemDrop
                                  # rolls a normal random angle for it
            self._burst_sibling_count = 0
        self._last_spawn_pos = (x, y)

        drop = ItemDrop(item_name, count, x, y, direction=direction, toss=toss,
                        depth=depth, tile_size=tile_size, scale=scale,
                        burst_angle=burst_angle,
                        burst_sibling_index=self._burst_sibling_count,
                        torch_seconds_remaining=torch_seconds_remaining,
                        uses_remaining=uses_remaining, toss_scale=toss_scale)

        if burst_angle is None:
            # This spawn just became the new burst anchor — remember
            # its actual rolled angle so the NEXT call (if it lands at
            # the same point) can offset from it. Reading it back off
            # vx/vy rather than re-deriving it keeps this in perfect
            # sync with whatever ItemDrop.__init__ actually rolled,
            # including the toss=False / no-motion case (atan2(0, 0)
            # is a harmless 0.0 in that case — burst spread only
            # matters for tossed, moving drops in the first place).
            self._burst_first_angle = math.atan2(drop.vy, drop.vx)

        self.drops.append(drop)
        return drop

    def rescale_positions(self, ratio: float, new_tile_size: int, new_scale: int):
        """Rescale every drop in place when display scale changes.

        `ratio` is the TRUE new/old tile-size ratio. Each drop's own tile_size is
        pinned to the old live value first: a drop spawned without tile_size/scale
        carries the default 16/1, and Entity.rescale would then derive a wrong ratio
        from it (e.g. 3x -> 2x scale gave x2 instead of x0.67, flinging the item
        far away so it looked like it vanished).
        """
        old_tile_size = int(round(new_tile_size / ratio)) if ratio else new_tile_size
        for drop in self.drops:
            drop.tile_size = old_tile_size
            drop.rescale(new_tile_size, new_scale)

    def update(self, dt: float, current_depth: int, is_wall_fn=None,
               tile_size: int = 32, sprite_size: float = 0.0, loaded_rect=None, flow_fn=None):
        """loaded_rect = (x0, y0, x1, y1) in the same local pixel space as
        drop.x / drop.y: only drops inside it have their despawn clock
        advanced -- Minecraft's "items only age in loaded chunks". A drop
        outside it (or on another depth) is frozen and keeps its time left.
        None = treat every drop on the active depth as loaded."""
        expired = False
        for drop in self.drops:
            if drop.depth != current_depth:
                continue   # not on the active depth right now — sits inert (and doesn't age)
            drop.update(dt, is_wall_fn=is_wall_fn, tile_size=tile_size, sprite_size=sprite_size,
                        flow_fn=flow_fn)
            if (loaded_rect is None
                    or (loaded_rect[0] <= drop.x < loaded_rect[2]
                        and loaded_rect[1] <= drop.y < loaded_rect[3])):
                drop.life += dt
                if drop.life >= DESPAWN_SECONDS:
                    expired = True
        self._merge_nearby_drops(current_depth)
        if expired:
            # Checked AFTER merging: a stack that just merged into a fresher
            # one has taken over the fresher timer and so survives.
            self.drops = [d for d in self.drops if d.life < DESPAWN_SECONDS]

    def _merge_nearby_drops(self, current_depth: int):
        """
        Minecraft-style stack merging: two SETTLED drops of the same
        item, on the active depth, within MERGE_RADIUS of each other,
        combine into one stack — respecting crafting.stack_limit_for
        so e.g. wood still caps at 64 and tools/armor (cap 1) never
        merge at all. Only depth-active drops are considered, matching
        every other per-frame drop operation in this class (update,
        collect_near) — an inactive-depth drop just sits inert until
        its depth is active again, merging included.

        Only SETTLED drops merge (never mid-bounce): two stacks that
        are still visibly flying apart from a burst-spread (see
        ItemDropSystem.spawn's docstring) merging back together
        mid-air would undo the whole point of that spread and look
        like a glitch, not a feature. Once both have landed and
        stopped moving, merging them is what actually reads as "these
        are obviously one little pile" — the same moment a player
        would expect it to happen.

        Overflow-safe: if combining two stacks would exceed the item's
        stack cap, only the cap's worth moves over and the source
        keeps whatever's left rather than the excess being silently
        discarded — so merging can never destroy items, only
        consolidate them.

        A drop with torch_seconds_remaining set (a torch that broke
        with real tracked burn-down still on it — see ItemDrop's own
        docstring) never merges into or absorbs anything, on either
        side of the pair: exactly the is_slot_locked reasoning from
        the inventory side, restated here because ground drops are a
        completely separate collection with no shared code path to
        inherit that guard from. There's no way to represent "this
        pile has one worn torch and N fresh ones" with a single count,
        so the only correct move is refusing the merge outright rather
        than quietly picking a wrong number.

        Neighbour search uses a spatial hash (cells of MERGE_RADIUS, keyed by
        item name) instead of comparing every pair: a drop only looks at
        same-item drops in its own and the 8 surrounding cells. Locked drops
        (torch_seconds_remaining / uses_remaining set) never take part at all,
        so they are simply left out of the hash. Candidates are visited in
        their original list order, so the result is IDENTICAL to the old
        all-pairs loop (which stopped scaling once a world had hundreds of
        drops lying around: 380 drops cost ~16 ms per frame, a whole 60 fps
        frame budget).
        """
        active = [d for d in self.drops if d.depth == current_depth and d.settled]
        if len(active) < 2:
            return
        removed: set[int] = set()   # indices into `active` of drops fully absorbed this pass

        cell = MERGE_RADIUS * max(d.px_scale for d in active)   # >= every drop's own radius
        grid: dict[tuple, list[int]] = {}
        for idx, d in enumerate(active):
            if d.torch_seconds_remaining is not None or d.uses_remaining is not None:
                continue   # locked -- never absorbs and is never absorbed
            p = d.pos
            grid.setdefault((d.item_name, int(p.x // cell), int(p.y // cell)), []).append(idx)

        for idx, dst in enumerate(active):
            if idx in removed:
                continue
            if dst.torch_seconds_remaining is not None or dst.uses_remaining is not None:
                continue   # locked -- never absorbs anything into itself
            dp = dst.pos
            cx, cy = int(dp.x // cell), int(dp.y // cell)
            cand: list[int] = []
            for gx in (cx - 1, cx, cx + 1):
                for gy in (cy - 1, cy, cy + 1):
                    bucket = grid.get((dst.item_name, gx, gy))
                    if bucket:
                        cand.extend(j for j in bucket if j > idx)
            if not cand:
                continue
            cand.sort()                       # original list order decides who gets absorbed first
            merge_r = MERGE_RADIUS * dst.px_scale
            cap = crafting.stack_limit_for(dst.item_name)
            for j in cand:
                if j in removed:
                    continue
                src = active[j]
                sp = src.pos
                if math.hypot(sp.x - dp.x, sp.y - dp.y) > merge_r:
                    continue
                space = cap - dst.count
                if space <= 0:
                    break   # dst at cap: every later candidate would be refused too
                take = min(space, src.count)
                dst.count += take
                src.count -= take
                # Minecraft: the merged stack keeps the despawn timer of
                # whichever stack had MORE time remaining.
                if take > 0 and src.time_left > dst.time_left:
                    dst.life = src.life
                if src.count <= 0:
                    removed.add(j)

        if removed:
            gone = {id(active[j]) for j in removed}
            self.drops = [d for d in self.drops if id(d) not in gone]

    def collect_near(self, px: float, py: float, current_depth: int, add_item_fn, on_collect=None,
                      add_tracked_torch_fn=None, add_worn_item_fn=None):
        """Collect every drop within PICKUP_RADIUS of (px, py) ON THE
        ACTIVE DEPTH that has cleared its pickup delay — a drop on a
        different depth is left completely alone, not just visually
        skipped, so it's still exactly where it was once that depth is
        active again. `add_item_fn(name, count)` is called for each one
        collected and is expected to return how many of `count` did NOT
        fit in the inventory (0 = fully absorbed) — `game_panel._add_item`
        follows this contract. If the inventory can't take it all, the
        drop shrinks to whatever's left over and stays on the ground
        instead of disappearing; `on_collect()` only fires for the
        portion that actually made it into the inventory.

        A drop with torch_seconds_remaining set (see ItemDrop's own
        docstring) is NEVER handed to add_item_fn — that call's plain
        (name, count) contract has no way to say "and don't merge this
        one," so using it here would silently re-introduce the exact
        bug this whole mechanism exists to prevent, the instant it
        picked up next to any other torch. Routed to
        add_tracked_torch_fn(seconds_remaining) instead, which is
        expected to isolate it into its own inventory slot and record
        its tracked wear there (see game_panel._add_tracked_torch),
        returning the same "how many of the 1 did NOT fit" contract as
        add_item_fn (always 0 or 1, since a tracked drop's count is
        always exactly 1). If add_tracked_torch_fn is None (a caller
        that hasn't wired it up), such a drop is simply left on the
        ground untouched rather than falling back to add_item_fn and
        silently losing its tracked wear on pickup.

        A drop with uses_remaining set (a worn tool/armor piece) is
        handled the same way: routed to add_worn_item_fn(name, uses) --
        expected to put it in its own slot with that wear recorded
        (game_panel._add_worn_item) and return how many of the 1 did NOT
        fit -- and left untouched on the ground if add_worn_item_fn is
        None, rather than being picked up through add_item_fn and quietly
        coming back fully repaired."""
        remaining = []
        for drop in self.drops:
            if drop.depth != current_depth:
                remaining.append(drop)
                continue
            if drop.can_pick_up:
                dist = math.hypot(drop.x - px, drop.y - py)
                if dist <= PICKUP_RADIUS * drop.px_scale:
                    if drop.torch_seconds_remaining is not None:
                        if add_tracked_torch_fn is None:
                            remaining.append(drop)
                            continue
                        leftover = add_tracked_torch_fn(drop.torch_seconds_remaining)
                    elif drop.uses_remaining is not None:
                        if add_worn_item_fn is None:
                            remaining.append(drop)
                            continue
                        leftover = add_worn_item_fn(drop.item_name, drop.uses_remaining)
                    else:
                        leftover = add_item_fn(drop.item_name, drop.count)
                    leftover = leftover or 0
                    if leftover < drop.count and on_collect:
                        on_collect()   # picked up at least some of it
                    if leftover > 0:
                        drop.count = leftover
                        remaining.append(drop)   # partial — stays on the ground
                    continue
            remaining.append(drop)
        self.drops = remaining

    def draw(self, screen, camera_offset_x: int, camera_offset_y: int, current_depth: int, icon_fn,
             font=None, base_size: int = 22):
        """
        icon_fn(item_name, size_px) -> pygame.Surface, used to fetch the
        (cached) item icon at the requested pixel size — same lookup the
        inventory UI uses, so a dropped item looks identical to how it's
        drawn in your hotbar/inventory. base_size should scale with the
        game's actual tile size so drops look consistent across display
        scales/zoom levels. Only draws drops on `current_depth` — see
        update()/collect_near() for why a plain local (x, y) alone isn't
        enough to know whether a drop belongs on screen right now.
        """
        import pygame
        for drop in self.drops:
            if drop.depth != current_depth:
                continue
            if drop.blink_hidden:
                continue   # "off" half of the last-seconds blink (disabled by default)
            sx = int(drop.x - camera_offset_x)
            sy = int(drop.y - camera_offset_y + drop.draw_y_offset)

            icon = icon_fn(drop.item_name, base_size)
            if icon is None:
                continue

            xscale, yscale = drop.squash_scale
            if abs(xscale - 1.0) > 0.01 or abs(yscale - 1.0) > 0.01:
                w = max(1, int(base_size * xscale))
                h = max(1, int(base_size * yscale))
                icon = pygame.transform.scale(icon, (w, h))
            else:
                w = h = base_size

            # Soft ground shadow — shrinks while airborne, full size once
            # settled. Anchored to drop.y (true ground position, ignoring
            # the bounce/bob arc) so it stays pinned to the ground while
            # the icon moves above it. Pushed down by half the icon's
            # height so it sits under the icon's FEET, not centered on the
            # icon's middle — drop.y is the icon's center point, so without
            # this offset the icon visually overlaps/swallows its own
            # shadow once it lands instead of clearly standing on it.
            shadow_scale = 1.0 if drop.settled else max(0.35, 1.0 - drop.z / (140.0 * drop.px_scale))
            draw_shadow(screen, drop.x, drop.y, base_size,
                        pygame.Vector2(camera_offset_x, camera_offset_y),
                        width_ratio=0.7, height_ratio=0.28,
                        y_offset=base_size * 0.42, scale=shadow_scale)

            screen.blit(icon, (sx - w // 2, sy - h // 2))

            if drop.count > 1 and font is not None:
                label = font.render(str(drop.count), True, (255, 255, 255))
                shadow_label = font.render(str(drop.count), True, (0, 0, 0))
                lx = sx + w // 2 - label.get_width() - 1
                ly = sy + h // 2 - label.get_height()
                screen.blit(shadow_label, (lx + 1, ly + 1))
                screen.blit(label, (lx, ly))